"""Builds data/stops_live.json: every real CTA stop, with routes and directions.

Pure logic lives here so it can be tested without a network. The command-line wrapper
is scripts/build_stops.py.

Where the facts come from:
  * CTA's official GTFS data (stops.txt): every stop's ID, name and coordinates.
      bus stops:      stop_id below 30000   (this ID is exactly the Bus Tracker "stpid")
      train platforms: 30000-39999          (this is the Train Tracker "stpid")
      train stations:  40000-49999          (the "mapid": a station, with several platforms)
  * Bus Tracker (getroutes -> getdirections -> getstops): which routes/directions use each stop.
  * Train Tracker (ttarrivals per station): which line and direction each platform serves.
"""
from __future__ import annotations

import csv
import io
import re
import time
import zipfile

from parsing import TRAIN_LINES, ProviderError, _as_list, _to_int, bus_error, train_error

BUS_MAX = 30000
TRAIN_PLATFORM = range(30000, 40000)
TRAIN_STATION = range(40000, 50000)
_NO_DATA = ("no data", "no service", "no arrival", "no results")


def read_gtfs_stops(zip_path) -> list[dict]:
    """Read just stops.txt out of CTA's big GTFS zip."""
    with zipfile.ZipFile(zip_path) as archive:
        with archive.open("stops.txt") as raw:
            return list(csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig")))


def _route_sort_key(route: str):
    """Plain numbers first, in numeric order (8, 22, 151), then lettered routes (J14, X9)."""
    return (0, int(route), "") if route.isdigit() else (1, 0, route)


def _toward(description: str | None) -> str:
    """'Service toward Kimball' -> 'toward Kimball'."""
    text = (description or "").strip()
    return re.sub(r"^service\s+", "", text, flags=re.I)


def build_catalog(gtfs_rows: list[dict], bus_info: dict | None = None,
                  train_info: dict | None = None) -> list[dict]:
    """bus_info:   {stpid: {route: direction}}
       train_info: {stpId: {"lines": {"Red", ...}, "toward": "Service toward Howard"}}"""
    bus_info, train_info = bus_info or {}, train_info or {}
    rows = []
    for row in gtfs_rows:
        try:
            rows.append((int(row["stop_id"]), row))
        except (KeyError, ValueError):
            continue          # a few non-numeric rows exist; they aren't stops we can query

    # Lines per station, so a platform CTA had no trains for still gets its station's lines.
    station_lines: dict[str, set] = {}
    for stop_id, row in rows:
        if stop_id in TRAIN_PLATFORM:
            station_lines.setdefault(row["parent_station"], set()).update(
                train_info.get(str(stop_id), {}).get("lines", ()))

    stops = []
    for stop_id, row in rows:
        sid, name = str(stop_id), row["stop_name"].strip()
        lat, lon = float(row["stop_lat"]), float(row["stop_lon"])

        if stop_id < BUS_MAX:
            per_route = bus_info.get(sid, {})
            routes = sorted(per_route, key=_route_sort_key)
            directions = sorted(set(per_route.values()))
            label = "/".join(directions) if directions else f"#{sid}"
            stops.append({"type": "bus", "id": sid, "name": f"{name} ({label})",
                          "route": routes[0] if routes else "", "routes": routes,
                          "directions": directions, "destination": "", "lat": lat, "lon": lon})

        elif stop_id in TRAIN_PLATFORM:
            info = train_info.get(sid, {})
            codes = set(info.get("lines") or station_lines.get(row["parent_station"], ()))
            lines = sorted({TRAIN_LINES.get(c.lower(), c) for c in codes})
            toward = _toward(info.get("toward"))
            if lines:
                detail = f"{'/'.join(lines)} Line" + (f", {toward}" if toward else "")
            else:
                detail = f"platform {sid}"
            stops.append({"type": "train", "id": sid, "name": f"{name} ({detail})",
                          "route": lines[0] if lines else "", "routes": lines,
                          "destination": toward, "station": row["parent_station"],
                          "lat": lat, "lon": lon})

    stops.sort(key=lambda s: (s["type"], s["name"], s["id"]))
    return stops


# ---------- network enrichment (uses providers.cta.CtaSource so keys never leak) ----------

def _bus_items(body: dict, key: str) -> list:
    inner = (body or {}).get("bustime-response")
    if not isinstance(inner, dict):
        raise ProviderError("Unexpected Bus Tracker reply.")
    items = _as_list(inner.get(key))
    if not items:
        real = [e for e in _as_list(inner.get("error"))
                if not any(h in (e.get("msg") or "").lower() for h in _NO_DATA)]
        if real:
            raise bus_error(real[0].get("msg"))
    return items


def fetch_bus_info(source, log=print, pause: float = 0.05) -> dict:
    """{stpid: {route: direction}} for every stop on every route (~400 requests, once)."""
    info: dict[str, dict] = {}
    routes = [r["rt"] for r in _bus_items(source._bus("getroutes"), "routes")]
    skipped = 0
    for number, route in enumerate(routes, 1):
        try:
            directions = [d["id"] for d in _bus_items(source._bus("getdirections", rt=route), "directions")]
            for direction in directions:
                for stop in _bus_items(source._bus("getstops", rt=route, dir=direction), "stops"):
                    info.setdefault(str(stop["stpid"]), {})[route] = direction
                time.sleep(pause)
        except ProviderError as exc:
            skipped += 1
            log(f"  skipped route {route}: {exc}")
        if number % 20 == 0:
            log(f"  bus routes {number}/{len(routes)}")
    if skipped:
        log(f"  ({skipped} routes skipped; re-run later to fill them in)")
    return info


def _train_etas(source, station_ids: list[str]) -> list[dict]:
    body = source._train("ttarrivals", mapid=",".join(station_ids), max=100)
    ctatt = (body or {}).get("ctatt")
    if not isinstance(ctatt, dict):
        raise ProviderError("Unexpected Train Tracker reply.")
    if _to_int(ctatt.get("errCd")) != 0:
        if any(h in (ctatt.get("errNm") or "").lower() for h in _NO_DATA):
            return []
        raise train_error(ctatt.get("errCd"), ctatt.get("errNm"))
    return _as_list(ctatt.get("eta"))


def fetch_train_info(source, station_ids: list[str], log=print, pause: float = 0.05) -> dict:
    """{stpId: {"lines": {...}, "toward": "..."}} from live arrivals (4 stations per request).
    Platforms with no trains at this moment stay unlabeled; build again later to fill them in."""
    info: dict[str, dict] = {}

    def absorb(etas):
        for eta in etas:
            entry = info.setdefault(str(eta.get("stpId")), {"lines": set(), "toward": eta.get("stpDe")})
            if eta.get("rt"):
                entry["lines"].add(eta["rt"])

    for start in range(0, len(station_ids), 4):
        batch = station_ids[start:start + 4]
        try:
            absorb(_train_etas(source, batch))
        except ProviderError:
            for station in batch:            # one bad station shouldn't sink its batch
                try:
                    absorb(_train_etas(source, [station]))
                except ProviderError as exc:
                    log(f"  skipped train station {station}: {exc}")
        time.sleep(pause)
    return info
