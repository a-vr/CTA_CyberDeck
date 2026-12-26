"""Real CTA clients (Train Tracker + Bus Tracker v3). Same interface as the mock.

Rules this file follows:
  * Only the backend talks to CTA, and only through here.
  * API keys are sent as URL parameters (that's how CTA works) but are NEVER put in an
    error message, so a failure can't leak a key into the UI or logs.
  * Request sizes respect CTA's documented limits: Train Tracker takes up to 4 routes per
    request; Bus Tracker takes up to 10 stops (predictions) or 10 routes (vehicles).
"""
import requests

from parsing import ProviderError
from providers.base import RawSource

TRAIN_BASE = "https://lapi.transitchicago.com/api/1.0"
BUS_BASE = "https://www.ctabustracker.com/bustime/api/v3"

TRAIN_ROUTES_PER_REQUEST = 4
BUS_STOPS_PER_REQUEST = 10
BUS_ROUTES_PER_REQUEST = 10

# How the Train Tracker API spells each line (from its error text: "Red", "Blue", "Brn", ...).
TRAIN_API_ROUTE = {"red": "Red", "blue": "Blue", "brn": "Brn", "g": "G",
                   "org": "Org", "p": "P", "pink": "Pink", "y": "Y"}


def _chunks(items, size):
    items = list(items)
    for start in range(0, len(items), size):
        yield items[start:start + size]


class CtaSource(RawSource):
    def __init__(self, train_key: str, bus_key: str, session=None, timeout: float = 10):
        self.train_key = (train_key or "").strip()
        self.bus_key = (bus_key or "").strip()
        self.session = session or requests.Session()
        self.timeout = timeout

    # ----- one HTTP call -------------------------------------------------

    def _get(self, url: str, params: dict) -> dict:
        try:
            response = self.session.get(url, params=params, timeout=self.timeout)
            response.raise_for_status()
            return response.json()
        except requests.Timeout:
            raise ProviderError("CTA took too long to answer.") from None
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else "?"
            raise ProviderError(f"CTA returned HTTP {status}.") from None
        except requests.RequestException:
            raise ProviderError("Couldn't reach CTA (network problem).") from None
        except ValueError:
            raise ProviderError("CTA sent a reply that wasn't valid JSON.") from None

    def _train(self, endpoint: str, **params) -> dict:
        if not self.train_key:
            raise ProviderError("CTA_TRAIN_API_KEY isn't set. Add it to your .env file.")
        return self._get(f"{TRAIN_BASE}/{endpoint}.aspx",
                         {"key": self.train_key, "outputType": "JSON", **params})

    def _bus(self, endpoint: str, **params) -> dict:
        if not self.bus_key:
            raise ProviderError("CTA_BUS_API_KEY isn't set. Add it to your .env file.")
        return self._get(f"{BUS_BASE}/{endpoint}",
                         {"key": self.bus_key, "format": "json", **params})

    # ----- the RawSource interface ----------------------------------------

    def train_arrivals(self, stop_id):
        return self._train("ttarrivals", stpid=str(stop_id))

    def bus_predictions(self, stop_ids):
        merged = {"prd": [], "error": []}
        for batch in _chunks(stop_ids, BUS_STOPS_PER_REQUEST):
            body = self._bus("getpredictions", stpid=",".join(batch), tmres="s")
            _merge_bus(merged, body, "prd")
        return {"bustime-response": {k: v for k, v in merged.items() if v}}

    def train_positions(self, line_codes):
        routes = []
        for batch in _chunks(line_codes, TRAIN_ROUTES_PER_REQUEST):
            api_names = ",".join(TRAIN_API_ROUTE.get(c.lower(), c) for c in batch)
            body = self._train("ttpositions", rt=api_names)
            ctatt = body.get("ctatt", {}) if isinstance(body, dict) else {}
            if str(ctatt.get("errCd", "0")) != "0":
                return body          # let the parser turn the error into a clear message
            routes += ctatt.get("route") or []
        return {"ctatt": {"tmst": None, "errCd": "0", "errNm": None, "route": routes}}

    def bus_vehicles(self, routes):
        merged = {"vehicle": [], "error": []}
        for batch in _chunks(routes, BUS_ROUTES_PER_REQUEST):
            body = self._bus("getvehicles", rt=",".join(batch), tmres="s")
            _merge_bus(merged, body, "vehicle")
        return {"bustime-response": {k: v for k, v in merged.items() if v}}


def _merge_bus(merged: dict, body: dict, item_key: str) -> None:
    """Combine several Bus Tracker replies (one per batch) into one."""
    inner = body.get("bustime-response") if isinstance(body, dict) else None
    if not isinstance(inner, dict):
        raise ProviderError("Unexpected Bus Tracker reply.")
    for key in (item_key, "error"):
        value = inner.get(key)
        if value is None:
            continue
        merged[key] += value if isinstance(value, list) else [value]
