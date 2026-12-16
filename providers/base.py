"""The one interface every data source implements (mock or real CTA).

Each method returns the RAW, CTA-shaped dict. Turning that into clean data is
parsing.py's job, and it's the same for mock and real. So switching from fake
to real data only changes which class is used.
"""
from abc import ABC, abstractmethod


class RawSource(ABC):
    @abstractmethod
    def train_arrivals(self, stop_id: str) -> dict:
        """Train Tracker ttarrivals for ONE stop (CTA allows one stop per request)."""

    @abstractmethod
    def bus_predictions(self, stop_ids: list[str]) -> dict:
        """Bus Tracker getpredictions for one or more stops."""

    @abstractmethod
    def train_positions(self, line_codes: list[str]) -> dict:
        """Train Tracker ttpositions for lines like ["red", "blue"]."""

    @abstractmethod
    def bus_vehicles(self, routes: list[str]) -> dict:
        """Bus Tracker getvehicles for routes like ["22", "36"]."""
