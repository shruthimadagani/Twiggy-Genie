import hashlib
import hmac
import json
import os
import secrets
import time

from .db import DB
from .guardrails import DIETS, allergens

DAY = 86400


def _hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}:{digest.hex()}"


def _check_password(password: str, stored: str) -> bool:
    salt = bytes.fromhex(stored.split(":")[0])
    return hmac.compare_digest(_hash_password(password, salt), stored)


def create_user(db: DB, *, diet, city, budget, allergen_list=(), email=None, password=None,
                address="", lat=None, lng=None) -> int:
    if diet not in DIETS:
        raise ValueError(f"diet must be one of {', '.join(DIETS)}")
    if not isinstance(budget, int) or budget <= 0:
        raise ValueError("budget must be a positive integer")
    if not isinstance(allergen_list, (list, tuple)) or not all(isinstance(a, str) for a in allergen_list):
        raise ValueError("allergens must be a list of strings")
    centre = db.one("SELECT city, AVG(lat) lat, AVG(lng) lng FROM restaurants "
                    "WHERE lower(city)=lower(?) GROUP BY lower(city)", str(city))
    if not centre:
        cities = [r["city"] for r in db.all("SELECT DISTINCT city FROM restaurants ORDER BY city")]
        raise ValueError(f"city must be one of: {', '.join(cities)}")
    with db.tx():
        if email and db.one("SELECT 1 FROM users WHERE email=?", email.lower()):
            raise ValueError("that email is already registered")
        db.run("INSERT INTO users(email,password_hash,city,address,lat,lng,diet,allergens,budget) "
               "VALUES(?,?,?,?,?,?,?,?,?)",
               email.lower() if email else None, _hash_password(password) if password else None,
               centre["city"], address, lat if lat is not None else centre["lat"],
               lng if lng is not None else centre["lng"], diet,
               json.dumps(sorted(allergens(allergen_list))), budget)
        return db.one("SELECT last_insert_rowid() id")["id"]


def login(db: DB, email: str, password: str) -> int | None:
    user = db.one("SELECT id,password_hash FROM users WHERE email=?", email.lower())
    if not user:
        _hash_password(password)  # keep timing similar for unknown emails
        return None
    return user["id"] if _check_password(password, user["password_hash"]) else None


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(db: DB, user_id: int, kind: str = "mcp", days: int = 30) -> str:
    token = secrets.token_urlsafe(32)
    db.run("INSERT INTO tokens VALUES(?,?,?,?)", _digest(token), user_id, kind, time.time() + days * DAY)
    return token


def user_for_token(db: DB, token: str, kind: str = "mcp") -> int | None:
    row = db.one("SELECT user_id FROM tokens WHERE token_hash=? AND kind=? AND expires_at>?",
                 _digest(token), kind, time.time())
    return row["user_id"] if row else None
