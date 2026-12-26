"""Favorites, stored in a small local SQLite file (no accounts, no cloud)."""
import sqlite3
from contextlib import closing

SCHEMA = """
CREATE TABLE IF NOT EXISTS favorites (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    type      TEXT NOT NULL CHECK (type IN ('train', 'bus')),
    stop_id   TEXT NOT NULL,
    stop_name TEXT NOT NULL,
    routes    TEXT NOT NULL DEFAULT '',   -- comma-separated, e.g. '22,36'
    lat       REAL,                       -- stop location, for the map pins
    lon       REAL,
    position  INTEGER,                    -- display order (you can drag favorites around)
    UNIQUE (type, stop_id)
)
"""


# Dragged order first. Favorites with no position yet (older databases) keep their creation order.
_ORDERED = "SELECT * FROM favorites ORDER BY COALESCE(position, id), id"


def _connect(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute(SCHEMA)
    # Databases created before the map existed lack lat/lon. Add them in place.
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(favorites)")}
    for name, kind in (("lat", "REAL"), ("lon", "REAL"), ("position", "INTEGER")):
        if name not in columns:
            conn.execute(f"ALTER TABLE favorites ADD COLUMN {name} {kind}")
    return conn


def _row(row) -> dict:
    return {"id": row["id"], "type": row["type"], "stop_id": row["stop_id"],
            "stop_name": row["stop_name"], "lat": row["lat"], "lon": row["lon"],
            "routes": [r for r in row["routes"].split(",") if r]}


def list_favorites(path) -> list[dict]:
    with closing(_connect(path)) as conn:
        return [_row(r) for r in conn.execute(_ORDERED)]


def add_favorite(path, stop_type, stop_id, stop_name, routes=(), lat=None, lon=None) -> dict:
    """Adds a favorite. Adding the same stop again just updates its name/routes."""
    if stop_type not in ("train", "bus"):
        raise ValueError("type must be 'train' or 'bus'")
    stop_id = str(stop_id).strip()
    if not stop_id:
        raise ValueError("stop_id is required")
    with closing(_connect(path)) as conn:
        with conn:
            conn.execute(
                """INSERT INTO favorites (type, stop_id, stop_name, routes, lat, lon, position)
                   VALUES (?, ?, ?, ?, ?, ?,
                           (SELECT COALESCE(MAX(COALESCE(position, id)), 0) + 1 FROM favorites))
                   ON CONFLICT (type, stop_id) DO UPDATE SET
                       stop_name = excluded.stop_name, routes = excluded.routes,
                       lat = COALESCE(excluded.lat, lat), lon = COALESCE(excluded.lon, lon)""",
                (stop_type, stop_id, stop_name or stop_id, ",".join(str(r) for r in routes),
                 lat, lon))
        row = conn.execute("SELECT * FROM favorites WHERE type = ? AND stop_id = ?",
                           (stop_type, stop_id)).fetchone()
        return _row(row)


def remove_favorite(path, favorite_id) -> bool:
    with closing(_connect(path)) as conn:
        with conn:
            cursor = conn.execute("DELETE FROM favorites WHERE id = ?", (favorite_id,))
        return cursor.rowcount > 0


def reorder_favorites(path, ids) -> list[dict]:
    """Put favorites in the given order. Favorites not mentioned keep their relative order, after
    the listed ones; ids that don't exist are ignored. Returns the new list."""
    wanted = []
    for item in ids:
        if isinstance(item, bool) or not isinstance(item, int):
            raise ValueError("ids must be a list of whole numbers")
        if item not in wanted:
            wanted.append(item)
    with closing(_connect(path)) as conn:
        existing = [row["id"] for row in conn.execute(_ORDERED)]
        known = set(existing)
        order = [i for i in wanted if i in known] + [i for i in existing if i not in wanted]
        with conn:
            conn.executemany("UPDATE favorites SET position = ? WHERE id = ?",
                             [(position, fav_id) for position, fav_id in enumerate(order)])
        return [_row(r) for r in conn.execute(_ORDERED)]
