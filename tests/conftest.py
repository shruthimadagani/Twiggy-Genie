import pytest

from twiggy.auth import create_user
from twiggy.commerce import Commerce
from twiggy.dataset import seed
from twiggy.db import DB


@pytest.fixture
def commerce():
    db = DB(":memory:")
    seed(db, "data/sample")
    return Commerce(db)


@pytest.fixture
def user(commerce):
    def make(diet="veg", allergens=(), budget=500):
        return create_user(commerce.db, diet=diet, city="Bengaluru", budget=budget, allergen_list=list(allergens))
    return make
