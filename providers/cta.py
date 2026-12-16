"""Real CTA clients. Filled in during Phase 4, once you have API keys.

Until then, asking for real data gives a clear message instead of crashing.
"""
from parsing import ProviderError
from providers.base import RawSource


class CtaSource(RawSource):
    def __init__(self, train_key: str, bus_key: str):
        self.train_key = train_key
        self.bus_key = bus_key

    def _todo(self):
        raise ProviderError("Real CTA mode isn't built yet (Phase 4). Set MOCK_MODE=true.")

    def train_arrivals(self, stop_id):
        self._todo()

    def bus_predictions(self, stop_ids):
        self._todo()

    def train_positions(self, line_codes):
        self._todo()

    def bus_vehicles(self, routes):
        self._todo()
