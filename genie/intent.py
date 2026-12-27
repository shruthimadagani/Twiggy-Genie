"""Deterministic reading of the things that must not depend on the model: limits and consent."""
import re

from twiggy.guardrails import ALLERGEN_ALIASES, allergens

YES = re.compile(r"(yes|y|yeah|yep|yup|sure|ok|okay|confirm|confirmed|go ahead|place (it|the order)|"
                 r"order it|do it|haan|haa|han|ha ji|theek hai|kar do|order kar do)"
                 r"( (please|pls|go ahead|place (it|the order)|confirm|kar do))*", re.I)
NO = re.compile(r"(no|n|nope|nah|no thanks|cancel|cancel it|stop|don'?t|don'?t order|not now|nahi|mat karo)", re.I)


def normalise(text: str) -> str:
    return " ".join(re.sub(r"[,.!]+", " ", text).split()).lower()


def is_yes(text: str) -> bool:
    """The whole message must be agreement: 'yes but make it two' is an edit, not consent."""
    return bool(YES.fullmatch(normalise(text)))


def is_no(text: str) -> bool:
    return bool(NO.fullmatch(normalise(text)))


_MONEY = r"(?:₹|rs\.?\s*|inr\s*)"
_NAMES = "|".join(sorted(map(re.escape, [*ALLERGEN_ALIASES, "nuts", "nut"]), key=len, reverse=True))


def constraints(text: str) -> dict:
    """Limits stated in a message, ready to be passed to the tools."""
    t = text.lower()
    out: dict = {}
    budget = (re.search(rf"(?:under|below|within|less than|max|upto|up to|budget(?: of| is)?)\s*{_MONEY}?(\d[\d,]*)"
                        rf"(?!\s*(?:min|km|\d))", t)
              or re.search(rf"{_MONEY}?(\d[\d,]*)\s*(?:ke andar|ke under|tak\b|or less)", t))
    if budget:
        out["max_total"] = int(budget.group(1).replace(",", ""))
    eta = re.search(r"(?:in|within|under)\s*(\d+)\s*min", t)
    if eta:
        out["max_eta_min"] = int(eta.group(1))
    found = []
    item = rf"(?:{_NAMES})\b"
    group = rf"{item}(?:\s*(?:,|and|or|&)\s*{item})*"
    for pattern in (rf"(?:no|without|allergic to|allergy to|avoid)\s+({group})",
                    rf"({item})[- ](?:free|allergy)", rf"({item}) (?:nahi|mat)\b"):
        for match in re.finditer(pattern, t):
            found += re.findall(item, match.group(1))
    if found:
        out["exclude_allergens"] = sorted(allergens(found))
    diet = re.search(r"\b(?:i'?m|i am|we'?re|we are)\s+(?:a\s+|strictly\s+)?(vegetarian|veg|jain|eggetarian|vegan)\b", t)
    if diet:
        word = diet.group(1)
        out["diet"] = {"vegetarian": "veg", "vegan": "veg"}.get(word, word)
        if word == "vegan":  # the data has no vegan flag
            out["exclude_allergens"] = sorted(set(out.get("exclude_allergens", [])) | {"dairy", "egg"})
    return out


_DANGLING = re.compile(r"(please )?(make (it|that|those|them) (double|two|three|four|\d+)|double (it|that)|"
                       r"same again|one more|do kar do)( please)?")
_FILLER = set("order get me us some something anything food nice good tasty yummy to eat i want would like "
              "am hungry please a an the for now surprise whatever can you kuch bhi khana accha acha chahiye mangwa do".split())
_CLAIM = re.compile(r"\b(i've|i have|i)\s+(added|picked|selected|chosen|swapped|put)\b|^\s*(added|swapped)\b|"
                    r"\badd kar di", re.I)


def needs_question(text: str) -> str | None:
    """With an empty cart, some requests carry nothing to act on."""
    t = normalise(text)
    if _DANGLING.fullmatch(t):
        return "Which dish do you mean? Your cart is empty, so tell me what you'd like."
    words = t.replace("?", "").split()
    if words and all(w in _FILLER for w in words):
        return "What are you in the mood for, such as a dish, a cuisine or a budget?"
    return None


def claims_cart_change(reply: str) -> bool:
    return bool(_CLAIM.search(reply))


_DISHES = set("biryani rice dosa curry chicken mutton prawn fish paneer egg noodles manchurian idli vada paratha "
              "khichdi thali burger pizza roll sandwich salad soup brownie jamun rasmalai custard".split())


def unmatched(text: str, item_names: list[str]) -> list[str]:
    """Dish words the user asked for that appear in nothing now in the cart."""
    t = re.sub(r"\b(no|without|allergic to)\s+\w+", " ", text.lower())
    names = " ".join(item_names).lower()
    return [w for w in dict.fromkeys(re.findall(r"[a-z]+", t))
            if (w in _DISHES or w.rstrip("s") in _DISHES) and w.rstrip("s") not in names]
