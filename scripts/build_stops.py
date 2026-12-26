#!/usr/bin/env python3
"""Build data/stops_live.json: the real CTA stop list used for searching in live mode.

Run once from the project folder (and again if CTA adds stops):

    python3 scripts/build_stops.py

It downloads CTA's public GTFS data (~100 MB, only the stop list is kept), then uses your
API keys from .env for roughly 400 small requests to learn which routes use each stop.
Keys are read from .env and never printed.
"""
import argparse
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import json                                                       # noqa: E402

import requests                                                   # noqa: E402

from catalog_build import (TRAIN_STATION, build_catalog, fetch_bus_info,   # noqa: E402
                           fetch_train_info, read_gtfs_stops)
from config import Config                                         # noqa: E402
from parsing import ProviderError                                 # noqa: E402
from providers.cta import CtaSource                               # noqa: E402

GTFS_URL = "https://www.transitchicago.com/downloads/sch_data/google_transit.zip"


def download(url: str, destination: Path) -> None:
    print(f"Downloading CTA stop data (~100 MB) ...")
    with requests.get(url, stream=True, timeout=60) as response:
        response.raise_for_status()
        done = 0
        with open(destination, "wb") as out:
            for chunk in response.iter_content(1 << 20):
                out.write(chunk)
                done += len(chunk)
                print(f"\r  {done >> 20} MB", end="", flush=True)
    print()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=str(ROOT / "data" / "stops_live.json"))
    parser.add_argument("--gtfs-zip", help="use an already-downloaded google_transit.zip")
    parser.add_argument("--no-enrich", action="store_true",
                        help="skip the API requests (search works, but without routes/directions)")
    args = parser.parse_args()
    config = Config.from_env()

    try:
        with tempfile.TemporaryDirectory() as tmp:
            zip_path = args.gtfs_zip or str(Path(tmp) / "gtfs.zip")
            if not args.gtfs_zip:
                download(GTFS_URL, Path(zip_path))
            rows = read_gtfs_stops(zip_path)
    except requests.RequestException:
        print("Couldn't download CTA's stop data. Check your internet connection and try again.")
        return 1
    print(f"Read {len(rows)} stops.")

    bus_info = train_info = None
    if not args.no_enrich:
        source = CtaSource(config.train_key, config.bus_key)
        try:
            print("Asking Bus Tracker which routes use each stop ...")
            bus_info = fetch_bus_info(source)
            print("Asking Train Tracker which line each platform serves ...")
            stations = [r["stop_id"] for r in rows
                        if r["stop_id"].isdigit() and int(r["stop_id"]) in TRAIN_STATION]
            train_info = fetch_train_info(source, stations)
        except ProviderError as exc:
            print(f"\nStopped: {exc}")
            print("Fix that and re-run, or use --no-enrich to build the list without routes.")
            return 1

    stops = build_catalog(rows, bus_info, train_info)
    out = Path(args.out)
    out.write_text(json.dumps({"stops": stops}, separators=(",", ":")))
    trains = sum(s["type"] == "train" for s in stops)
    unlabeled = sum(1 for s in stops if s["type"] == "train" and not s["routes"])
    print(f"Wrote {out} ({len(stops) - trains} bus stops, {trains} train platforms).")
    if unlabeled:
        print(f"Note: {unlabeled} train platforms have no line info yet (no trains running "
              "at the moment?). Re-run later to fill them in.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
