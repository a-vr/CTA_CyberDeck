"""Stop catalog + search by name (the CTA APIs only understand numeric IDs)."""

from __future__ import annotations
import json
from pathlib import Path

_STOPS_FILE = Path(__file__).parent / "data" / "stops.json"
_cache = None


def load_stops() -> list[dict]:
    global _cache
    if _cache is None:
        _cache = json.loads(_STOPS_FILE.read_text())["stops"]
    return _cache


def find_stop(stop_type: str, stop_id: str):
    for stop in load_stops():
        if stop["type"] == stop_type and stop["id"] == str(stop_id):
            return stop
    return None


def search_stops(query: str, stop_type: str | None = None, limit: int = 20) -> list[dict]:
    """Every word typed must appear in the stop name (or route). Case-insensitive."""
    words = query.lower().split()
    results = []
    for stop in load_stops():
        if stop_type and stop["type"] != stop_type:
            continue
        haystack = f"{stop['name']} {stop['route']} {stop['id']}".lower()
        if all(word in haystack for word in words):
            results.append(stop)
    return results[:limit]
