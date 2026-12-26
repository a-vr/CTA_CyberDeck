"""Settings, read from environment variables (and a .env file if present)."""

from __future__ import annotations
import os
from dataclasses import dataclass

from dotenv import load_dotenv

MIN_CACHE_SECONDS = 30  # CTA data refreshes ~every 30s; polling faster is pointless


def _flag(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Config:
    mock_mode: bool = True
    train_key: str = ""
    bus_key: str = ""
    cache_ttl: int = 30
    db_path: str = "favorites.sqlite3"
    host: str = "127.0.0.1"
    port: int = 5000

    @classmethod
    def from_env(cls) -> "Config":
        load_dotenv()
        ttl = int(os.getenv("CACHE_TTL_SECONDS", "30") or 30)
        mock_mode = _flag(os.getenv("MOCK_MODE"), True)
        # Demo favorites use made-up stop IDs, so live mode keeps its own favorites file
        # unless you set DB_PATH yourself.
        default_db = "favorites.sqlite3" if mock_mode else "favorites-live.sqlite3"
        return cls(
            mock_mode=mock_mode,
            train_key=os.getenv("CTA_TRAIN_API_KEY", ""),
            bus_key=os.getenv("CTA_BUS_API_KEY", ""),
            cache_ttl=max(ttl, MIN_CACHE_SECONDS),
            db_path=os.getenv("DB_PATH") or default_db,
            host=os.getenv("HOST", "127.0.0.1"),
            port=int(os.getenv("PORT", "5000")),
        )
