"""The only file that knows dataset field names. Adjust ALIASES to match the real data."""
import json
from pathlib import Path

from .db import DB
from .guardrails import allergen

ALIASES = {
    "id": ["id", "restaurant_id", "dish_id", "_id"],
    "dish_id": ["dish_id", "id", "_id"],
    "restaurant_id": ["restaurant_id", "restaurantId", "restaurant"],
    "name": ["name", "title", "dish_name", "restaurant_name"],
    "cuisines": ["cuisines", "cuisine"],
    "rating": ["rating", "avg_rating"],
    "lat": ["lat", "latitude"],
    "lng": ["lng", "lon", "long", "longitude"],
    "prep_min": ["prep_minutes", "prep_time_min", "prep_time", "prep_min", "prep_time_mins"],
    "price": ["price", "price_inr"],
    "spice": ["spice_level", "spice"],
    "jain": ["jain_friendly", "is_jain", "jain"],
    "veg": ["veg_type", "veg", "is_veg", "veg_or_nonveg", "diet", "type"],
}
SPICE = {"none": 0, "mild": 1, "low": 1, "medium": 2, "spicy": 3, "hot": 3, "high": 3, "extra hot": 4}


def pick(row: dict, key: str, default=None):
    location = row.get("location") if isinstance(row.get("location"), dict) else {}
    for name in ALIASES.get(key, [key]):
        for source in (row, location):
            if source.get(name) not in (None, ""):
                return source[name]
    return default


def as_list(value) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = value.replace(";", ",").split(",")
    return [v.strip() for v in value if v.strip() and v.strip().lower() != "none"]


def food_type(row: dict) -> str:
    value = pick(row, "veg")
    if value is None:
        raise ValueError(f"no veg/non-veg field in dish: {row}")
    text = str(value).strip().lower()
    if text in ("true", "1", "veg", "vegetarian"):
        return "veg"
    return "egg" if text in ("egg", "eggetarian") else "nonveg"


def truthy(value) -> bool:
    return str(value).lower() in ("true", "1", "yes")


def read(folder: Path, stem: str) -> list[dict]:
    path = next(folder.rglob(f"{stem}*.json"), None)
    if not path:
        raise FileNotFoundError(f"{stem}.json not found under {folder}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return data[stem] if isinstance(data, dict) else data


def seed(db: DB, folder: str) -> None:
    folder = Path(folder)
    with db.tx():
        for r in read(folder, "restaurants"):
            opens, _, closes = str(r.get("open_hours", "")).partition("-")
            db.run("INSERT OR REPLACE INTO restaurants VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   str(pick(r, "id")), pick(r, "name"), pick(r, "city"),
                   json.dumps(as_list(pick(r, "cuisines")) or []),
                   truthy(r.get("veg_only", r.get("pure_veg"))), float(pick(r, "rating", 0)),
                   float(pick(r, "lat")), float(pick(r, "lng")), int(pick(r, "prep_min", 20)),
                   truthy(r.get("is_open", r.get("open", True))),
                   opens.strip() or None, closes.strip() or None,
                   r.get("description", ""))
        for d in read(folder, "dishes"):
            found = as_list(d.get("allergens"))
            spice = pick(d, "spice", 0)
            db.run("INSERT OR REPLACE INTO dishes VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   str(pick(d, "dish_id")), str(pick(d, "restaurant_id")), pick(d, "name"),
                   ", ".join(as_list(pick(d, "cuisines")) or []), int(pick(d, "price")),
                   int(pick(d, "prep_min", 20)), float(pick(d, "rating", 0)), food_type(d),
                   truthy(pick(d, "jain", False)),
                   SPICE.get(str(spice).lower(), int(spice) if str(spice).isdigit() else 0),
                   None if found is None else json.dumps([allergen(a) for a in found]))
