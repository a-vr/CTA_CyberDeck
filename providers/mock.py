"""Fake-but-realistic CTA data, so the whole app works with no API keys.

It returns dicts shaped like the real CTA JSON (same field names, strings where
CTA uses strings, "DUE", delay flags, empty results), so the real parsing code
is exercised in mock mode too.

Everything is computed from the clock, so countdowns tick down and vehicles
glide along their routes. No randomness: the same moment gives the same data.
"""
from __future__ import annotations

import math
import re
import time
from datetime import datetime, timedelta

from parsing import CHICAGO
from providers.base import RawSource
from stops import SAMPLE_FILE, StopCatalog

# How the Train Tracker API spells each line in its "rt" field.
API_ROUTE_CODE = {"Red": "Red", "Blue": "Blue", "Brown": "Brn", "Green": "G",
                  "Orange": "Org", "Purple": "P", "Pink": "Pink", "Yellow": "Y"}
DEFAULT_HEADWAY_MIN = 10   # for routes we have no specific frequency for (real stop lists have ~130)

# Minutes between vehicles, per route.
HEADWAY_MIN = {"Red": 7, "Blue": 9, "Brown": 8, "22": 8, "36": 12, "151": 10}

# Rough paths (lat, lon) vehicles travel along. Not exact street geometry.
ROUTE_PATHS = {
    "red": [(42.0190, -87.6730), (41.9398, -87.6534), (41.9253, -87.6530), (41.8968, -87.6280),
            (41.8741, -87.6270), (41.8670, -87.6270), (41.7225, -87.6246)],
    "blue": [(41.9786, -87.9048), (41.9702, -87.7603), (41.9295, -87.7077),
             (41.8857, -87.6310), (41.8743, -87.8170)],
    "brn": [(41.9679, -87.7133), (41.9396, -87.6535), (41.8883, -87.6355), (41.8857, -87.6310)],
    "22": [(42.0198, -87.6735), (41.9340, -87.6440), (41.9040, -87.6310), (41.8780, -87.6309)],
    "36": [(41.9980, -87.6590), (41.9400, -87.6470), (41.9040, -87.6360), (41.8780, -87.6300)],
    "151": [(41.9900, -87.6560), (41.9400, -87.6360), (41.8950, -87.6240), (41.8800, -87.6240)],
}
VEHICLES_PER_ROUTE = {"red": 6, "blue": 6, "brn": 4, "22": 4, "36": 3, "151": 3}
LOOP_SECONDS = 50 * 60  # one end-to-end-and-back trip


def _route_number(route: str) -> int:
    """A stable number for any route name, including "X9" or "J14"."""
    return int(route) if route.isdigit() else sum(map(ord, route))


def _fmt_train(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def _fmt_bus(dt: datetime) -> str:
    return dt.strftime("%Y%m%d %H:%M")


def _upcoming_seconds(headway_min: int, offset_min: int, now_epoch: float, count: int = 4):
    """Seconds from now until each of the next `count` vehicles."""
    period = headway_min * 60
    phase = (now_epoch - offset_min * 60) % period
    first = period - phase
    return [first + k * period for k in range(count)]


def _is_delayed(stop_id: str, now_epoch: float) -> bool:
    # Flips on and off every 10 minutes so you can see the delayed styling.
    return (int(stop_id) + int(now_epoch // 600)) % 5 == 0


class MockSource(RawSource):
    def __init__(self, clock=time.time, catalog: StopCatalog | None = None):
        self._clock = clock
        # Which stops exist. Usually the small sample list, but it can be the real stop list.
        self.catalog = catalog or StopCatalog(SAMPLE_FILE)

    def _now(self):
        epoch = self._clock()
        return epoch, datetime.fromtimestamp(epoch, CHICAGO)

    # ----- arrivals -------------------------------------------------------

    def train_arrivals(self, stop_id):
        epoch, now = self._now()
        stop = self.catalog.find("train", stop_id)
        body = {"tmst": _fmt_train(now), "errCd": "0", "errNm": None}
        if stop is None or not stop.get("route"):     # unknown stop, or a platform with no line info
            body["errCd"] = "502"
            body["errNm"] = "No data found for that stop"  # looks "empty" to the parser
            return {"ctatt": body}

        etas = []
        headway = HEADWAY_MIN.get(stop["route"], DEFAULT_HEADWAY_MIN)
        offset = int(stop_id) % headway
        destination = re.sub(r"^toward\s+", "", stop.get("destination") or "") or "Terminal"
        for i, secs in enumerate(_upcoming_seconds(headway, offset, epoch)):
            arrive = now + timedelta(seconds=secs)
            etas.append({
                "staId": "40000", "stpId": stop["id"], "staNm": stop["name"].split(" (")[0],
                "stpDe": "Service " + (stop.get("destination") or "toward " + destination), "rn": str(400 + i * 7 + offset),
                "rt": API_ROUTE_CODE.get(stop["route"], stop["route"]),
                "destSt": "30001", "destNm": destination, "trDr": "5",
                "prdt": _fmt_train(now), "arrT": _fmt_train(arrive),
                "isApp": "1" if secs <= 60 else "0",
                "isSch": "0", "isFlt": "0",
                "isDly": "1" if (i == 0 and _is_delayed(stop_id, epoch)) else "0",
                "flags": None,
            })
        if len(etas) == 1:
            body["eta"] = etas[0]  # CTA-style quirk: a single item may not be a list
        else:
            body["eta"] = etas
        return {"ctatt": body}

    def bus_predictions(self, stop_ids):
        epoch, now = self._now()
        predictions, errors = [], []
        for stop_id in stop_ids:
            stop = self.catalog.find("bus", stop_id)
            if stop is None or stop_id == "99999" or not stop.get("routes"):
                errors.append({"stpid": stop_id, "msg": "No service scheduled"})
                continue
            for route in stop["routes"]:
                headway = HEADWAY_MIN.get(route, DEFAULT_HEADWAY_MIN)
                offset = (int(stop_id) + _route_number(route)) % headway
                direction = (stop.get("directions") or ["Southbound"])[0]
                destination = stop.get("destination") or direction
                for i, secs in enumerate(_upcoming_seconds(headway, offset, epoch, count=3)):
                    delayed = i == 0 and _is_delayed(stop_id, epoch)
                    predictions.append({
                        "tmstmp": _fmt_bus(now), "typ": "A", "stpnm": stop["name"],
                        "stpid": stop_id, "vid": str(1800 + _route_number(route) % 100 * 10 + i),
                        "dstp": 1000 + i * 900, "rt": route, "rtdd": route, "rtdir": direction,
                        "des": destination,
                        "prdtm": _fmt_bus(now + timedelta(seconds=secs)),
                        "tablockid": f"{route} -101", "tatripid": str(100000 + i), "dly": delayed,
                        # CTA sends minutes as a STRING, and "DUE" when under ~1 minute.
                        "prdctdn": "DUE" if secs < 60 else str(round(secs / 60)),
                        "zone": "",
                    })
        body = {}
        if predictions:
            body["prd"] = predictions
        if errors:
            body["error"] = errors
        return {"bustime-response": body}

    # ----- vehicle positions ----------------------------------------------

    def _vehicles_on(self, path_key, epoch):
        path = ROUTE_PATHS.get(path_key)
        if not path:
            return []
        count = VEHICLES_PER_ROUTE[path_key]
        result = []
        for i in range(count):
            # progress goes 0..1 out, then 1..0 back.
            f = ((epoch / LOOP_SECONDS) + i / count) % 1.0
            t = f * 2 if f < 0.5 else (1 - f) * 2
            forward = f < 0.5
            lat, lon, bearing = _point_along(path, t, forward)
            result.append((i, lat, lon, bearing))
        return result

    def train_positions(self, line_codes):
        epoch, now = self._now()
        routes = []
        for code in line_codes:
            trains = [{
                "rn": str(400 + i * 7), "destSt": "30001", "destNm": "Terminal",
                "trDr": "1", "nextStaId": "40000", "nextStpId": "30000", "nextStaNm": "Next Station",
                "prdt": _fmt_train(now), "arrT": _fmt_train(now + timedelta(minutes=2)),
                "isApp": "0", "isDly": "0", "flags": None,
                "lat": f"{lat:.5f}", "lon": f"{lon:.5f}", "heading": str(round(bearing)),
            } for i, lat, lon, bearing in self._vehicles_on(code.lower(), epoch)]
            route = {"@name": code.lower()}
            if trains:  # a line with no trains has no "train" key at all
                route["train"] = trains
            routes.append(route)
        return {"ctatt": {"tmst": _fmt_train(now), "errCd": "0", "errNm": None, "route": routes}}

    def bus_vehicles(self, routes):
        epoch, now = self._now()
        vehicles = []
        for route in routes:
            for i, lat, lon, bearing in self._vehicles_on(route, epoch):
                vehicles.append({
                    "vid": str(1800 + _route_number(route) % 100 * 10 + i), "tmstmp": _fmt_bus(now),
                    "lat": f"{lat:.5f}", "lon": f"{lon:.5f}", "hdg": str(round(bearing)),
                    "pid": 1000 + i, "rt": route, "des": "Downtown", "pdist": 5000,
                    "dly": False, "tatripid": str(100000 + i), "tablockid": f"{route} -101",
                    "zone": "",
                })
        if not vehicles:
            return {"bustime-response": {"error": [{"msg": "No data found for parameter"}]}}
        return {"bustime-response": {"vehicle": vehicles}}


def _bearing(a, b) -> float:
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    dlon = math.radians(b[1] - a[1])
    x = math.sin(dlon) * math.cos(lat2)
    y = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dlon)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def _point_along(path, t, forward):
    """Point at fraction t (0..1) of the way along a polyline, plus travel bearing."""
    segments = []
    total = 0.0
    for a, b in zip(path, path[1:]):
        length = math.hypot(b[0] - a[0], (b[1] - a[1]) * 0.74)  # crude lon scaling at 42°N
        segments.append((a, b, length))
        total += length
    target = t * total
    for a, b, length in segments:
        if target <= length or (a, b, length) == segments[-1]:
            frac = min(1.0, target / length) if length else 0.0
            lat = a[0] + (b[0] - a[0]) * frac
            lon = a[1] + (b[1] - a[1]) * frac
            bearing = _bearing(a, b) if forward else _bearing(b, a)
            return lat, lon, bearing
        target -= length
