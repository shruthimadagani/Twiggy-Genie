"""Domain logic. The HTTP API and the MCP server are thin wrappers over this."""
import hashlib
import json
import math
import os
import secrets
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from .db import DB, loads
from .guardrails import DIETS, HIGH_VALUE_LIMIT, allergens, clean_text, violations

FLOW = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
CONFIRMATION_TTL = 300
MAX_QUANTITY = 50


class CommerceError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message


def now_ist() -> str:
    if os.getenv("CLOCK_OVERRIDE"):  # e.g. 13:00, for demos and repeatable evals
        return os.environ["CLOCK_OVERRIDE"]
    return datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%H:%M")


def is_open(restaurant: dict, clock: str | None = None) -> bool:
    if not restaurant["is_open"]:
        return False
    opens, closes = restaurant["opens"], restaurant["closes"]
    if not opens or not closes or opens == closes:
        return True
    clock = clock or now_ist()
    opens, closes, clock = (t.zfill(5) for t in (opens, closes, clock))
    if opens < closes:
        return opens <= clock < closes
    return clock >= opens or clock < closes  # past midnight


def distance_km(a_lat, a_lng, b_lat, b_lng) -> float:
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    h = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b_lng - a_lng) / 2) ** 2)
    return 12742 * math.asin(math.sqrt(h))


def eta_minutes(prep: int, user: dict, restaurant: dict) -> int:
    """prep + 3 min per km (about 20 km/h) + 5 min handover."""
    km = distance_km(user["lat"], user["lng"], restaurant["lat"], restaurant["lng"])
    return prep + math.ceil(km * 3) + 5


class Commerce:
    def __init__(self, db: DB, clock=now_ist):
        self.db, self.clock = db, clock

    # ---------- reads ----------
    def user(self, user_id: int) -> dict:
        user = self.db.one("SELECT * FROM users WHERE id=?", user_id)
        if not user:
            raise CommerceError("NO_USER", "user not found")
        user["allergens"] = loads(user["allergens"])
        return user

    def profile(self, user_id: int) -> dict:
        u = self.user(user_id)
        return {k: u[k] for k in ("city", "address", "diet", "allergens", "budget")}

    def _dish(self, row: dict) -> dict:
        row["allergens"] = loads(row["allergens"])
        return row

    def _public_dish(self, dish: dict) -> dict:
        return {"dish_id": dish["id"], "name": clean_text(dish["name"]), "price": dish["price"],
                "food_type": dish["food_type"], "jain": bool(dish["jain"]), "spice_level": dish["spice"],
                "allergens": dish["allergens"], "rating": dish["rating"], "prep_min": dish["prep_min"]}

    def _restaurant(self, restaurant_id: str, user: dict) -> dict:
        r = self.db.one("SELECT * FROM restaurants WHERE id=?", restaurant_id)
        if not r or r["city"] != user["city"]:
            raise CommerceError("NOT_FOUND", "no such restaurant in your city")
        return r

    def search(self, user_id: int, *, query=None, cuisine=None, veg_only=False, max_price=None,
               min_rating=None, max_eta_min=None, max_spice=None, min_spice=None, diet=None,
               exclude_allergens=None, limit=10) -> list[dict]:
        """Open restaurants in the user's city with at least one dish this user may eat."""
        user = self.user(user_id)
        diets = {user["diet"]} | ({diet} if diet else set()) | ({"veg"} if veg_only else set())
        avoid = allergens(user["allergens"]) | allergens(exclude_allergens)
        rows = self.db.all(
            "SELECT d.*, r.id rid FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id WHERE r.city=?",
            user["city"])
        by_restaurant: dict[str, list] = {}
        for row in rows:
            d = self._dish(row)
            if violations(d, diets, avoid):
                continue
            if max_price is not None and d["price"] > max_price:
                continue
            if max_spice is not None and d["spice"] > max_spice:
                continue
            if min_spice is not None and d["spice"] < min_spice:
                continue
            by_restaurant.setdefault(d["rid"], []).append(d)
        results = []
        for rid, dishes in by_restaurant.items():
            r = self._restaurant(rid, user)
            cuisines = loads(r["cuisines"])
            if not is_open(r, self.clock()) or (min_rating and r["rating"] < min_rating):
                continue
            if cuisine and cuisine.lower() not in " ".join(
                    cuisines + [d["cuisine"] for d in dishes]).lower():
                continue
            if query:
                words = query.lower().split()
                matched = [d for d in dishes
                           if all(w in f"{d['name']} {d['cuisine']}".lower() for w in words)]
                if not matched and not all(w in r["name"].lower() for w in words):
                    continue
                dishes = matched or dishes
            if max_eta_min is not None:
                dishes = [d for d in dishes if eta_minutes(d["prep_min"], user, r) <= max_eta_min]
                if not dishes:
                    continue
            dishes.sort(key=lambda d: (-d["rating"], d["price"]))
            results.append({
                "restaurant_id": rid, "name": clean_text(r["name"]), "cuisines": cuisines,
                "rating": r["rating"], "eta_min": eta_minutes(min(d["prep_min"] for d in dishes), user, r),
                "matching_dishes": [self._public_dish(d) for d in dishes[:5]]})
        results.sort(key=lambda x: (-x["rating"], x["eta_min"]))
        return results[: max(1, min(limit, 25))]

    def menu(self, user_id: int, restaurant_id: str) -> dict:
        user = self.user(user_id)
        r = self._restaurant(restaurant_id, user)
        dishes = []
        for row in self.db.all("SELECT * FROM dishes WHERE restaurant_id=? ORDER BY name", restaurant_id):
            d = self._dish(row)
            reasons = violations(d, {user["diet"]}, user["allergens"])
            dishes.append({**self._public_dish(d), "allowed": not reasons, "blocked_because": reasons,
                           "eta_min": eta_minutes(d["prep_min"], user, r)})
        return {"restaurant_id": r["id"], "name": clean_text(r["name"]),
                "open": is_open(r, self.clock()), "rating": r["rating"], "dishes": dishes}

    # ---------- cart ----------
    def _cart_row(self, user_id: int) -> dict:
        row = self.db.one("SELECT * FROM carts WHERE user_id=?", user_id)
        return {"restaurant_id": row["restaurant_id"], "constraints": loads(row["constraints"])} if row \
            else {"restaurant_id": None, "constraints": {}}

    def _cart_dishes(self, user_id: int) -> list[dict]:
        rows = self.db.all("SELECT d.*, c.quantity FROM cart_items c JOIN dishes d ON d.id=c.dish_id "
                           "WHERE c.user_id=? ORDER BY d.id", user_id)
        return [self._dish(r) for r in rows]

    def view_cart(self, user_id: int) -> dict:
        user, cart, items = self.user(user_id), self._cart_row(user_id), self._cart_dishes(user_id)
        total = sum(d["price"] * d["quantity"] for d in items)
        name = eta = None
        warnings = []
        if items:
            r = self._restaurant(cart["restaurant_id"], user)
            name, eta = clean_text(r["name"]), eta_minutes(max(d["prep_min"] for d in items), user, r)
            if total > user["budget"]:
                warnings.append(f"Total ₹{total} is over your default budget of ₹{user['budget']}.")
            if total > HIGH_VALUE_LIMIT:
                warnings.append(f"Total ₹{total} is above ₹{HIGH_VALUE_LIMIT} and needs extra confirmation.")
        return {"restaurant_id": cart["restaurant_id"] if items else None, "restaurant_name": name,
                "items": [{"dish_id": d["id"], "name": clean_text(d["name"]), "quantity": d["quantity"],
                           "unit_price": d["price"], "line_total": d["price"] * d["quantity"],
                           "allergens": d["allergens"]} for d in items],
                "total": total, "eta_min": eta, "warnings": warnings}

    def _check(self, user: dict, restaurant: dict, items: list[dict], constraints: dict) -> None:
        """Re-run every hard rule over a whole cart."""
        if not is_open(restaurant, self.clock()):
            raise CommerceError("RESTAURANT_CLOSED", "this restaurant is closed right now")
        diets = {user["diet"], *constraints.get("diets", [])}
        avoid = allergens(user["allergens"]) | allergens(constraints.get("exclude_allergens"))
        for d in items:
            reasons = violations(d, diets, avoid)
            if reasons:
                raise CommerceError("BLOCKED_DISH", f"{clean_text(d['name'])}: {'; '.join(reasons)}")
        total = sum(d["price"] * d["quantity"] for d in items)
        limit = constraints.get("max_total")
        if limit is not None and total > limit:
            raise CommerceError("OVER_BUDGET", f"total would be ₹{total}, over the ₹{limit} limit")
        cap = constraints.get("max_eta_min")
        if cap is not None and items:
            eta = eta_minutes(max(d["prep_min"] for d in items), user, restaurant)
            if eta > cap:
                raise CommerceError("TOO_SLOW", f"delivery would take {eta} min, over the {cap} min limit")

    def add_to_cart(self, user_id: int, dish_id: str, quantity: int = 1, *, mode="add",
                    replace_cart=False, diet=None, exclude_allergens=None, max_total=None,
                    max_eta_min=None) -> dict:
        """mode='set' makes quantity absolute, and 0 removes. Atomic: a refusal changes nothing."""
        if mode not in ("add", "set") or not 0 <= quantity <= MAX_QUANTITY or (mode == "add" and not quantity):
            raise CommerceError("BAD_QUANTITY", f"quantity must be 1-{MAX_QUANTITY} (0 only with mode=set)")
        if diet and diet not in DIETS:
            raise CommerceError("BAD_DIET", f"diet must be one of {DIETS}")
        with self.db.tx():
            user, cart = self.user(user_id), self._cart_row(user_id)
            row = self.db.one("SELECT * FROM dishes WHERE id=?", dish_id)
            if not row:
                raise CommerceError("NOT_FOUND", "no such dish")
            dish = self._dish(row)
            restaurant = self._restaurant(dish["restaurant_id"], user)
            items = {d["id"]: d for d in self._cart_dishes(user_id)}
            current = items.get(dish_id, {}).get("quantity", 0)
            new_quantity = quantity if mode == "set" else current + quantity
            if new_quantity > MAX_QUANTITY:
                raise CommerceError("BAD_QUANTITY", f"at most {MAX_QUANTITY} of one dish")
            if new_quantity and items and cart["restaurant_id"] != restaurant["id"]:
                if not replace_cart:
                    raise CommerceError("DIFFERENT_RESTAURANT",
                                        "cart holds another restaurant's items; ask the user, then "
                                        "retry with replace_cart=true")
                items = {}
                cart = {"restaurant_id": None, "constraints": {}}
            constraints = cart["constraints"] if items else {}
            if diet:
                constraints["diets"] = sorted({*constraints.get("diets", []), diet})
            if exclude_allergens:
                constraints["exclude_allergens"] = sorted(
                    allergens(constraints.get("exclude_allergens")) | allergens(exclude_allergens))
            if max_total is not None:
                constraints["max_total"] = max_total
            if max_eta_min is not None:
                constraints["max_eta_min"] = max_eta_min
            if new_quantity:
                items[dish_id] = {**dish, "quantity": new_quantity}
                self._check(user, restaurant, list(items.values()), constraints)
            else:
                items.pop(dish_id, None)
            self.db.run("DELETE FROM cart_items WHERE user_id=?", user_id)
            self.db.run("INSERT OR REPLACE INTO carts VALUES(?,?,?)", user_id,
                        restaurant["id"] if new_quantity else cart["restaurant_id"],
                        json.dumps(constraints if items else {}))
            for d in items.values():
                self.db.run("INSERT INTO cart_items VALUES(?,?,?)", user_id, d["id"], d["quantity"])
        return self.view_cart(user_id)

    # ---------- orders ----------
    def _cart_hash(self, user_id: int) -> str:
        state = [self._cart_row(user_id),
                 [(d["id"], d["quantity"], d["price"]) for d in self._cart_dishes(user_id)]]
        return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()

    def _validated_cart(self, user_id: int) -> dict:
        cart, items = self._cart_row(user_id), self._cart_dishes(user_id)
        if not items:
            raise CommerceError("EMPTY_CART", "the cart is empty")
        user = self.user(user_id)
        self._check(user, self._restaurant(cart["restaurant_id"], user), items, cart["constraints"])
        return self.view_cart(user_id)

    def preview_order(self, user_id: int) -> dict:
        with self.db.tx():
            cart = self._validated_cart(user_id)
            user = self.user(user_id)
            cid = "cnf_" + secrets.token_urlsafe(16)
            self.db.run("UPDATE confirmations SET used=1 WHERE user_id=?", user_id)
            self.db.run("INSERT INTO confirmations VALUES(?,?,?,?,?,0)", cid, user_id,
                        self._cart_hash(user_id), cart["total"], time.time() + CONFIRMATION_TTL)
        return {**cart, "confirmation_id": cid, "expires_in_seconds": CONFIRMATION_TTL,
                "delivery_address": user["address"] or user["city"],
                "needs_high_value_confirmation": cart["total"] > HIGH_VALUE_LIMIT,
                "needs_over_budget_confirmation": cart["total"] > user["budget"]}

    def place_order(self, user_id: int, confirmation_id: str, *, confirm_high_value=False,
                    confirm_over_budget=False) -> dict:
        with self.db.tx():
            c = self.db.one("SELECT * FROM confirmations WHERE id=? AND user_id=?", confirmation_id, user_id)
            if not c or c["used"] or c["expires_at"] <= time.time():
                raise CommerceError("INVALID_CONFIRMATION",
                                    "confirmation id is unknown, used or expired; call preview_order again")
            if c["cart_hash"] != self._cart_hash(user_id):
                raise CommerceError("CART_CHANGED", "cart changed since the preview; call preview_order again")
            cart = self._validated_cart(user_id)
            user = self.user(user_id)
            if cart["total"] > HIGH_VALUE_LIMIT and not confirm_high_value:
                raise CommerceError("HIGH_VALUE", f"₹{cart['total']} is above ₹{HIGH_VALUE_LIMIT}; ask the "
                                    "user again, then retry with confirm_high_value=true")
            if cart["total"] > user["budget"] and not confirm_over_budget:
                raise CommerceError("OVER_BUDGET", f"₹{cart['total']} is over the ₹{user['budget']} budget; ask "
                                    "the user, then retry with confirm_over_budget=true")
            oid, now = "ord_" + secrets.token_hex(8), time.time()
            self.db.run("INSERT INTO orders VALUES(?,?,?,?,?,?,?,?,?)", oid, user_id, cart["restaurant_id"],
                        json.dumps(cart["items"]), cart["total"], "PLACED", cart["eta_min"], now, now)
            self.db.run("UPDATE confirmations SET used=1 WHERE id=?", confirmation_id)
            self.db.run("DELETE FROM cart_items WHERE user_id=?", user_id)
            self.db.run("DELETE FROM carts WHERE user_id=?", user_id)
        return self.track_order(user_id, oid)

    def track_order(self, user_id: int, order_id: str | None = None) -> dict:
        sql = "SELECT * FROM orders WHERE user_id=?" + (" AND id=?" if order_id else "")
        o = self.db.one(sql + " ORDER BY created_at DESC LIMIT 1",
                        *((user_id, order_id) if order_id else (user_id,)))
        if not o:
            raise CommerceError("NOT_FOUND", "no such order")
        return {"order_id": o["id"], "status": o["status"], "total": o["total"], "eta_min": o["eta_min"],
                "restaurant_id": o["restaurant_id"], "items": loads(o["items"])}

    def cancel_order(self, user_id: int, order_id: str) -> dict:
        with self.db.tx():
            order = self.track_order(user_id, order_id)
            if order["status"] not in ("PLACED", "ACCEPTED"):
                raise CommerceError("TOO_LATE", f"cannot cancel an order that is {order['status']}")
            self.db.run("UPDATE orders SET status='CANCELLED', updated_at=? WHERE id=?", time.time(), order_id)
        return self.track_order(user_id, order_id)

    def tick(self, step_seconds: float) -> None:
        """Simulator: move each live order one stage once it has sat long enough."""
        due = time.time() - step_seconds
        with self.db.tx():
            for current, following in reversed(list(zip(FLOW, FLOW[1:]))):
                self.db.run("UPDATE orders SET status=?, updated_at=? WHERE status=? AND updated_at<=?",
                            following, time.time(), current, due)
