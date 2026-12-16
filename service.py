"""Glue: ask a source for raw data, cache it, parse it into clean data.

The frontend only ever talks to this (via app.py), never to CTA directly.
"""
from datetime import datetime

import requests

from cache import TTLCache
from parsing import (CHICAGO, TRAIN_LINES, ProviderError, parse_bus_predictions,
                     parse_bus_vehicles, parse_train_arrivals, parse_train_positions)

# Display name -> code the Train Tracker positions API wants ("Brown" -> "brn").
TRAIN_CODE_BY_NAME = {name.lower(): code for code, name in TRAIN_LINES.items()}


class TransitService:
    def __init__(self, source, cache_ttl: float = 30, clock=None):
        self.source = source
        self.cache = TTLCache(cache_ttl, **({"clock": clock} if clock else {}))

    def _fetch(self, key, fetch_fn):
        """Return (raw, stale). Reuse fresh cache; on failure fall back to old data."""
        cached, fresh = self.cache.get(key)
        if fresh:
            return cached, False
        try:
            raw = fetch_fn()
        except (ProviderError, requests.RequestException):
            if cached is not None:
                return cached, True  # Wi-Fi blip? Show last known data, flagged stale.
            raise
        self.cache.set(key, raw)
        return raw, False

    def arrivals(self, stop_type: str, stop_id: str, routes=None) -> dict:
        stop_id = str(stop_id)
        if stop_type == "train":
            raw, stale = self._fetch(("train", stop_id), lambda: self.source.train_arrivals(stop_id))
            items = parse_train_arrivals(raw)
        elif stop_type == "bus":
            raw, stale = self._fetch(("bus", stop_id), lambda: self.source.bus_predictions([stop_id]))
            items = parse_bus_predictions(raw, routes=routes)
        else:
            raise ValueError(f"Unknown stop type: {stop_type!r}")
        return {"arrivals": items, "stale": stale, "updated": datetime.now(CHICAGO).isoformat()}

    def vehicles(self, wanted) -> dict:
        """wanted = list of (type, route), e.g. [("train", "Red"), ("bus", "22")]."""
        train_codes = sorted({TRAIN_CODE_BY_NAME.get(r.lower(), r.lower()) for t, r in wanted if t == "train"})
        bus_routes = sorted({str(r) for t, r in wanted if t == "bus"})
        vehicles, stale = [], False
        if train_codes:
            raw, s = self._fetch(("tpos", tuple(train_codes)), lambda: self.source.train_positions(train_codes))
            vehicles += parse_train_positions(raw)
            stale = stale or s
        if bus_routes:
            raw, s = self._fetch(("bpos", tuple(bus_routes)), lambda: self.source.bus_vehicles(bus_routes))
            vehicles += parse_bus_vehicles(raw)
            stale = stale or s
        return {"vehicles": vehicles, "stale": stale, "updated": datetime.now(CHICAGO).isoformat()}
