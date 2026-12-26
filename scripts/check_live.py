#!/usr/bin/env python3
"""Smoke test for the real CTA APIs, using the keys in your .env.

    python3 scripts/check_live.py
    python3 scripts/check_live.py --train-stop 30285 --bus-stop 1850 --bus-route 22

Prints real arrivals and a few vehicle positions so you can see everything works.
Your keys are used but never printed. An empty result is normal (e.g. no service at night).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import Config                                                  # noqa: E402
from parsing import (ProviderError, parse_bus_predictions, parse_bus_vehicles,   # noqa: E402
                     parse_train_arrivals, parse_train_positions)
from providers.cta import CtaSource                                        # noqa: E402


def step(title, fn):
    print(f"\n{title}")
    try:
        return fn()
    except ProviderError as exc:
        print(f"  FAILED: {exc}")
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--train-stop", default="30285", help="train platform stop ID (default: Harrison, toward 95th)")
    ap.add_argument("--bus-stop", default="1850", help="bus stop ID")
    ap.add_argument("--bus-route", default="22", help="bus route for vehicle positions")
    ap.add_argument("--line", default="red", help="train line for positions (red, blue, brn, g, org, p, pink, y)")
    args = ap.parse_args()

    config = Config.from_env()
    print(f"Train key: {'set' if config.train_key else 'MISSING'}   Bus key: {'set' if config.bus_key else 'MISSING'}")
    source = CtaSource(config.train_key, config.bus_key)
    failures = 0

    def trains():
        items = parse_train_arrivals(source.train_arrivals(args.train_stop))
        print(f"  {len(items)} arrivals at train stop {args.train_stop}")
        for a in items[:3]:
            print(f"   - {a['route']:6} to {a['destination']}: {a['minutes']} min"
                  f"{'  DUE' if a['due'] else ''}{'  DELAYED' if a['delayed'] else ''}{'  (scheduled)' if a['scheduled'] else ''}")
        return items
    failures += step("Train Tracker arrivals", trains) is None

    def buses():
        items = parse_bus_predictions(source.bus_predictions([args.bus_stop]))
        print(f"  {len(items)} predictions at bus stop {args.bus_stop}")
        for a in items[:3]:
            print(f"   - route {a['route']:5} to {a['destination']}: {a['minutes']} min"
                  f"{'  DUE' if a['due'] else ''}{'  DELAYED' if a['delayed'] else ''}")
        return items
    failures += step("Bus Tracker predictions", buses) is None

    def train_positions():
        items = parse_train_positions(source.train_positions([args.line]))
        print(f"  {len(items)} {args.line} line trains on the map")
        for v in items[:2]:
            print(f"   - run {v['id']} at {v['lat']:.4f}, {v['lon']:.4f} heading {v['heading']}")
        return items
    failures += step("Train positions", train_positions) is None

    def bus_positions():
        items = parse_bus_vehicles(source.bus_vehicles([args.bus_route]))
        print(f"  {len(items)} route {args.bus_route} buses on the map")
        for v in items[:2]:
            print(f"   - bus {v['id']} at {v['lat']:.4f}, {v['lon']:.4f} heading {v['heading']}")
        return items
    failures += step("Bus positions", bus_positions) is None

    print("\nAll four calls worked." if not failures else f"\n{failures} of 4 calls failed (see above).")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
