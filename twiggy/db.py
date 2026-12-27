"""SQLite schema and connection. One process, one connection, one lock."""
import json
import sqlite3
import threading
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, email TEXT UNIQUE, password_hash TEXT,
  city TEXT NOT NULL, address TEXT NOT NULL DEFAULT '', lat REAL, lng REAL,
  diet TEXT NOT NULL CHECK(diet IN ('veg','jain','eggetarian','nonveg')),
  allergens TEXT NOT NULL DEFAULT '[]', budget INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS tokens(
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
  kind TEXT NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS restaurants(
  id TEXT PRIMARY KEY, name TEXT, city TEXT, cuisines TEXT, veg_only INTEGER,
  rating REAL, lat REAL, lng REAL, prep_min INTEGER, is_open INTEGER,
  opens TEXT, closes TEXT, description TEXT);
CREATE TABLE IF NOT EXISTS dishes(
  id TEXT PRIMARY KEY, restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
  name TEXT, cuisine TEXT, price INTEGER, prep_min INTEGER, rating REAL,
  food_type TEXT CHECK(food_type IN ('veg','egg','nonveg')), jain INTEGER,
  spice INTEGER, allergens TEXT);  -- NULL allergens means unknown
CREATE INDEX IF NOT EXISTS dishes_rest ON dishes(restaurant_id);
CREATE TABLE IF NOT EXISTS carts(
  user_id INTEGER PRIMARY KEY REFERENCES users(id), restaurant_id TEXT,
  constraints TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS cart_items(
  user_id INTEGER NOT NULL REFERENCES users(id), dish_id TEXT NOT NULL REFERENCES dishes(id),
  quantity INTEGER NOT NULL CHECK(quantity > 0), PRIMARY KEY(user_id, dish_id));
CREATE TABLE IF NOT EXISTS confirmations(
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
  cart_hash TEXT NOT NULL, total INTEGER NOT NULL, expires_at REAL NOT NULL,
  used INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS orders(
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
  restaurant_id TEXT NOT NULL, items TEXT NOT NULL, total INTEGER NOT NULL,
  status TEXT NOT NULL, eta_min INTEGER NOT NULL, created_at REAL NOT NULL,
  updated_at REAL NOT NULL);
"""


class DB:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.lock = threading.RLock()

    def all(self, sql, *args) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args)]

    def one(self, sql, *args) -> dict | None:
        rows = self.all(sql, *args)
        return rows[0] if rows else None

    def run(self, sql, *args) -> int:
        with self.lock:
            return self.conn.execute(sql, args).rowcount

    @contextmanager
    def tx(self):
        """Serialized write transaction, so check-then-act is atomic."""
        with self.lock:
            if self.conn.in_transaction:
                yield
                return
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise


def loads(value, default=None):
    return default if value is None else json.loads(value)
