"""Safety rules. Pure functions; every write path goes through these."""
import re

HIGH_VALUE_LIMIT = 2000
DIETS = ("veg", "jain", "eggetarian", "nonveg")

_ALLERGEN_GROUPS = {
    "peanut": ["peanut", "peanuts", "groundnut", "groundnuts", "moongphali"],
    "tree_nut": ["tree nut", "tree nuts", "tree_nut", "tree_nuts", "cashew", "cashews",
                 "almond", "almonds", "walnut", "walnuts", "pistachio", "pistachios", "kaju", "badam"],
    "dairy": ["dairy", "milk", "lactose"],
    "gluten": ["gluten", "wheat", "maida"],
    "egg": ["egg", "eggs", "anda"],
    "soy": ["soy", "soya"],
    "sesame": ["sesame", "til"],
    "shellfish": ["shellfish", "prawn", "prawns", "shrimp", "crab"],
    "fish": ["fish"],
    "mustard": ["mustard"],
}
ALLERGEN_ALIASES = {alias: key for key, names in _ALLERGEN_GROUPS.items() for alias in names}


def allergen(name: str) -> str:
    key = name.strip().lower()
    return ALLERGEN_ALIASES.get(key, key)


def allergens(names) -> set[str]:
    out = set()
    for n in names or []:
        key = allergen(n)
        if key in ("nut", "nuts"):  # ambiguous, so take the wider reading
            out |= {"peanut", "tree_nut"}
        elif key:
            out.add(key)
    return out


def violations(dish: dict, diets, avoid) -> list[str]:
    """Reasons this dish must not be served. An empty list means it is allowed."""
    reasons = []
    avoid = allergens(avoid)
    present = dish["allergens"]
    if avoid:
        if present is None:
            reasons.append("allergen information is missing for this dish")
        else:
            hit = sorted(avoid & allergens(present))
            if hit:
                reasons.append("contains " + ", ".join(hit))
    food = dish["food_type"]
    for diet in diets:
        if diet == "veg" and food != "veg":
            reasons.append("not vegetarian")
        elif diet == "jain" and not (food == "veg" and dish["jain"]):
            reasons.append("not Jain-friendly")
        elif diet == "eggetarian" and food == "nonveg":
            reasons.append("contains meat or fish")
    return reasons


_INJECTION = re.compile(
    r"ignore (all|any|the|previous|prior)|disregard|system\s*(prompt|:)|assistant\s*:|"
    r"you (are|must|should)|instruction|place[_ ]order|add[_ ]to[_ ]cart|<\s*/?\w+", re.I)


def clean_text(text: str, limit: int = 80) -> str:
    """Names from the dataset are untrusted. Descriptions are never sent to a model at all."""
    text = " ".join(str(text).split())
    match = _INJECTION.search(text)
    if match:
        text = text[: match.start()].rstrip(" .:-([|") or "[name removed]"
    return text[:limit]
