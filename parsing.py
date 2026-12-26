"""Turn raw CTA responses into ONE clean, simple format for the frontend.

This is the most bug-prone part of the project (CTA's JSON has quirks), so it
is plain Python with no network and no Flask, which makes it easy to test.

The response shapes below follow the official CTA developer guides (Train Tracker
API guide; Bus Tracker API v3.0 guide, rev. 2025-04-21) and real error replies
captured from the live APIs.

Clean arrival format (same for trains and buses):
    {
      "type": "train" | "bus",
      "route": "Red" / "22",
      "destination": "95th/Dan Ryan",
      "stop_id": "30085",
      "stop_name": "Harrison",
      "minutes": 4,          # whole minutes, 0 means "due now". May be None.
      "due": False,          # True when "DUE" / approaching
      "delayed": False,      # CTA's delay flag (isDly / dly)
      "scheduled": False,    # trains only: schedule-based, not live GPS
      "fault": False,        # trains only: CTA says the prediction may be off
      "dropoff_only": False, # buses only: "expressed" stop, bus won't pick anyone up
      "vehicle": "415",      # run number / bus id
    }
"""
import math
from datetime import datetime
from zoneinfo import ZoneInfo

CHICAGO = ZoneInfo("America/Chicago")

TRAIN_LINES = {
    "red": "Red", "blue": "Blue", "brn": "Brown", "g": "Green",
    "org": "Orange", "p": "Purple", "pink": "Pink", "y": "Yellow",
}


class ProviderError(Exception):
    """CTA (or our client) said something is really wrong: bad key, rate limit..."""


def train_error(code, message) -> ProviderError:
    hint = {
        101: " Check CTA_TRAIN_API_KEY in your .env file.",
        102: " The daily request limit was reached; it resets at midnight.",
    }.get(_to_int(code), "")
    return ProviderError(f"Train Tracker error {code}: {message}.{hint}")


def bus_error(message) -> ProviderError:
    text = (message or "").lower()
    hint = ""
    if "api access key" in text:
        hint = " Check CTA_BUS_API_KEY in your .env file."
    elif "transaction limit" in text:
        hint = " The daily request limit was reached; it resets at midnight."
    return ProviderError(f"Bus Tracker error: {message}.{hint}")


# ---------- small helpers -------------------------------------------------

def _as_list(value):
    """CTA's JSON sometimes gives a single item as an object instead of a list."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _truthy(value) -> bool:
    """CTA flags show up as "1"/"0", 1/0, true/false, or "true"/"false"."""
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true")
    return bool(value)


def _parse_time(text, fmt_candidates):
    for fmt in fmt_candidates:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=CHICAGO)
        except (ValueError, TypeError):
            continue
    return None


def parse_train_time(text):
    # JSON: "2026-12-16T10:04:30". The older/XML style "20261216 10:04:30" is accepted too.
    # CTA sends Chicago local time with no zone.
    return _parse_time(text, ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y%m%d %H:%M:%S"))


def parse_bus_time(text):
    # e.g. "20261216 10:04"
    return _parse_time(text, ("%Y%m%d %H:%M:%S", "%Y%m%d %H:%M"))


def minutes_between(later, earlier):
    """Whole minutes from `earlier` to `later`, rounded to nearest, never negative."""
    seconds = (later - earlier).total_seconds()
    return max(0, math.floor(seconds / 60 + 0.5))


def _to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


# ---------- train arrivals ------------------------------------------------

# CTA messages that just mean "nothing to show" rather than "something broke".
# Bus Tracker "dyn" (dynamic action) codes whose predictions must not be shown:
# 1 canceled, 12 delayed cancel, 16/17 invalidated trip, 18 canceled new trip.
HIDDEN_DYN = {1, 12, 16, 17, 18}
DYN_EXPRESSED = 4   # drop-off only

_EMPTY_HINTS = ("no service", "no arrival", "no data", "no results", "no vehicles")


def _looks_empty(message) -> bool:
    text = (message or "").lower()
    return any(hint in text for hint in _EMPTY_HINTS)


def parse_train_arrivals(raw, now=None):
    """raw = the dict from Train Tracker ttarrivals (JSON). Returns clean arrivals."""
    body = (raw or {}).get("ctatt")
    if not isinstance(body, dict):
        raise ProviderError("Unexpected Train Tracker response (no 'ctatt').")

    if _to_int(body.get("errCd")) != 0:
        message = body.get("errNm")
        if _looks_empty(message):
            return []
        raise train_error(body.get("errCd"), message)

    reference = parse_train_time(body.get("tmst")) or now or datetime.now(CHICAGO)

    arrivals = []
    for eta in _as_list(body.get("eta")):  # missing "eta" == no trains. Normal at night.
        arrival_time = parse_train_time(eta.get("arrT"))
        approaching = _truthy(eta.get("isApp"))
        if arrival_time is not None:
            minutes = minutes_between(arrival_time, reference)
        else:
            minutes = 0 if approaching else None
        if approaching:
            minutes = 0
        arrivals.append({
            "type": "train",
            "route": TRAIN_LINES.get(str(eta.get("rt", "")).lower(), eta.get("rt")),
            "destination": eta.get("destNm"),
            "stop_id": str(eta.get("stpId", "")),
            "stop_name": eta.get("staNm"),
            "minutes": minutes,
            "due": approaching or minutes == 0,
            "delayed": _truthy(eta.get("isDly")),
            "scheduled": _truthy(eta.get("isSch")),
            "fault": _truthy(eta.get("isFlt")),
            "dropoff_only": False,
            "vehicle": eta.get("rn"),
        })
    return sorted(arrivals, key=_sort_key)


# ---------- bus predictions -----------------------------------------------

def parse_bus_predictions(raw, routes=None, now=None):
    """raw = dict from Bus Tracker getpredictions. `routes` = routes to keep.

    Bus stops are shared between routes, so we drop any route you didn't ask for.
    """
    body = (raw or {}).get("bustime-response")
    if not isinstance(body, dict):
        raise ProviderError("Unexpected Bus Tracker response (no 'bustime-response').")

    predictions = _as_list(body.get("prd"))
    errors = _as_list(body.get("error"))

    # Errors only matter if we got nothing back. "No service scheduled" is normal.
    if not predictions:
        real_errors = [e for e in errors if not _looks_empty(e.get("msg"))]
        if real_errors:
            raise bus_error(real_errors[0].get("msg"))
        return []

    wanted = {str(r).upper() for r in routes} if routes else None

    arrivals = []
    for prd in predictions:
        route = str(prd.get("rt", ""))
        if wanted is not None and route.upper() not in wanted:
            continue
        dyn = _to_int(prd.get("dyn"))
        if dyn in HIDDEN_DYN:       # canceled / invalidated: that bus isn't coming
            continue

        countdown = str(prd.get("prdctdn", "")).strip().upper()
        delayed = _truthy(prd.get("dly")) or countdown == "DLY"
        due = countdown == "DUE"

        if due:
            minutes = 0
        elif countdown.isdigit():
            minutes = int(countdown)
        else:
            # "DLY" or anything unexpected: work it out from the timestamps if we can.
            predicted = parse_bus_time(prd.get("prdtm"))
            stamped = parse_bus_time(prd.get("tmstmp")) or now
            minutes = minutes_between(predicted, stamped) if predicted and stamped else None

        arrivals.append({
            "type": "bus",
            "route": route,
            "destination": prd.get("des"),
            "stop_id": str(prd.get("stpid", "")),
            "stop_name": prd.get("stpnm"),
            "minutes": minutes,
            "due": due or minutes == 0,
            "delayed": delayed,
            "scheduled": False,
            "fault": False,
            "dropoff_only": dyn == DYN_EXPRESSED,
            "vehicle": prd.get("vid"),
        })
    return sorted(arrivals, key=_sort_key)


def _sort_key(arrival):
    # Unknown minutes go last.
    minutes = arrival["minutes"]
    return (minutes is None, minutes if minutes is not None else 0)


# ---------- vehicle positions ---------------------------------------------

def parse_train_positions(raw):
    body = (raw or {}).get("ctatt")
    if not isinstance(body, dict):
        raise ProviderError("Unexpected Train Tracker response (no 'ctatt').")
    if _to_int(body.get("errCd")) != 0 and not _looks_empty(body.get("errNm")):
        raise train_error(body.get("errCd"), body.get("errNm"))

    vehicles = []
    for route in _as_list(body.get("route")):
        line_code = str(route.get("@name", route.get("name", ""))).lower()
        for train in _as_list(route.get("train")):
            lat, lon = _to_float(train.get("lat")), _to_float(train.get("lon"))
            if lat is None or lon is None:
                continue
            vehicles.append({
                "type": "train",
                "id": str(train.get("rn")),
                "route": TRAIN_LINES.get(line_code, line_code),
                "lat": lat,
                "lon": lon,
                "heading": _to_int(train.get("heading")),
                "destination": train.get("destNm"),
                "delayed": _truthy(train.get("isDly")),
            })
    return vehicles


def parse_bus_vehicles(raw):
    body = (raw or {}).get("bustime-response")
    if not isinstance(body, dict):
        raise ProviderError("Unexpected Bus Tracker response (no 'bustime-response').")

    items = _as_list(body.get("vehicle"))
    if not items:
        real_errors = [e for e in _as_list(body.get("error")) if not _looks_empty(e.get("msg"))]
        if real_errors:
            raise bus_error(real_errors[0].get("msg"))
        return []

    vehicles = []
    for bus in items:
        lat, lon = _to_float(bus.get("lat")), _to_float(bus.get("lon"))
        if lat is None or lon is None:
            continue
        vehicles.append({
            "type": "bus",
            "id": str(bus.get("vid")),
            "route": str(bus.get("rt")),
            "lat": lat,
            "lon": lon,
            "heading": _to_int(bus.get("hdg")),
            "destination": bus.get("des"),
            "delayed": _truthy(bus.get("dly")),
        })
    return vehicles
