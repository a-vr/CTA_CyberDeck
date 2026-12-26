"""Stop catalog + search by name (the CTA APIs only understand numeric IDs).

Two catalogs exist:
  * data/stops.json       small made-up sample, used in mock mode
  * data/stops_live.json  every real CTA stop, built by scripts/build_stops.py (live mode)
"""
from __future__ import annotations

import json
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"
SAMPLE_FILE = DATA_DIR / "stops.json"
LIVE_FILE = DATA_DIR / "stops_live.json"


class CatalogMissing(Exception):
    """The real stop list hasn't been built yet."""


class StopCatalog:
    def __init__(self, path: Path = SAMPLE_FILE):
        self.path = Path(path)
        self._stops = None

    def load(self) -> list[dict]:
        if self._stops is None:
            if not self.path.exists():
                raise CatalogMissing(
                    f"{self.path.name} not found. Run:  python3 scripts/build_stops.py")
            self._stops = json.loads(self.path.read_text())["stops"]
        return self._stops

    def find(self, stop_type: str, stop_id: str):
        for stop in self.load():
            if stop["type"] == stop_type and stop["id"] == str(stop_id):
                return stop
        return None

    def search(self, query: str, stop_type: str | None = None, limit: int = 20) -> list[dict]:
        """Every word typed must appear in the stop's name, routes, direction or id.

        Best matches first: train platforms before bus stops (there are far fewer of them,
        and they'd otherwise be buried), then names that start with what you typed."""
        words = query.lower().split()
        matches = []
        for stop in self.load():
            if stop_type and stop["type"] != stop_type:
                continue
            routes = " ".join(stop.get("routes") or [stop.get("route", "")])
            haystack = f"{stop['name']} {routes} {stop['id']}".lower()
            if all(word in haystack for word in words):
                starts = stop["name"].lower().startswith(words[0]) if words else False
                matches.append(((stop["type"] != "train", not starts), stop))
        matches.sort(key=lambda pair: pair[0])      # stable: keeps catalog order within a rank
        return [stop for _, stop in matches[:limit]]


    def browse(self, stop_type: str | None = None, limit: int = 500) -> tuple[list[dict], int]:
        """The whole list, for when nothing has been typed yet: trains first, then buses,
        alphabetical within each. Returns (first `limit` stops, total number of stops)."""
        stops = [s for s in self.load() if not stop_type or s["type"] == stop_type]
        stops.sort(key=lambda s: (s["type"] != "train", s["name"].lower(), s["id"]))
        return stops[:limit], len(stops)


def default_catalog(mock_mode: bool, live_file: Path | None = None,
                    sample_file: Path | None = None) -> tuple[StopCatalog, str]:
    """Which stop list to use, plus a label for it ("live" or "sample").

    Live mode always uses the real list. Mock mode uses the real list too when you've built
    it (so you can test the UI against ~11,000 real stops), and the small sample otherwise.
    """
    live_file, sample_file = live_file or LIVE_FILE, sample_file or SAMPLE_FILE
    if not mock_mode or live_file.exists():
        return StopCatalog(live_file), "live"
    return StopCatalog(sample_file), "sample"


# The sample catalog, used by the mock data and by simple callers/tests.
_sample = StopCatalog(SAMPLE_FILE)
load_stops = _sample.load
find_stop = _sample.find
search_stops = _sample.search
