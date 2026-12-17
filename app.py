"""The Flask web server. Thin on purpose: it only wires URLs to the real logic.

Run it with:  python app.py
"""

from __future__ import annotations
from flask import Flask, jsonify, request

import db
import stops as stop_catalog
from config import Config
from parsing import ProviderError
from providers.cta import CtaSource
from providers.mock import MockSource
from service import TransitService


def create_app(config: Config | None = None, source=None) -> Flask:
    config = config or Config.from_env()
    if source is None:
        source = MockSource() if config.mock_mode else CtaSource(config.train_key, config.bus_key)
    service = TransitService(source, cache_ttl=config.cache_ttl)

    app = Flask(__name__)

    def fail(message, status):
        return jsonify({"error": message}), status

    @app.get("/")
    def home():
        mode = "MOCK MODE (fake data)" if config.mock_mode else "LIVE CTA data"
        return (f"<h1>Cyberdeck backend is running</h1><p>{mode}. The touchscreen UI arrives in "
                "Phase 2.</p><p>Try <a href='/api/health'>/api/health</a>.</p>")

    @app.get("/api/health")
    def health():
        return jsonify({"ok": True, "mock_mode": config.mock_mode})

    @app.get("/api/stops/search")
    def search():
        query = request.args.get("q", "").strip()
        results = stop_catalog.search_stops(query, request.args.get("type")) if query else []
        return jsonify({"stops": results})

    @app.get("/api/arrivals")
    def arrivals():
        stop_type, stop_id = request.args.get("type", ""), request.args.get("stop", "")
        if stop_type not in ("train", "bus") or not stop_id:
            return fail("Need ?type=train|bus&stop=<id>", 400)
        routes = [r for r in request.args.get("routes", "").split(",") if r] or None
        try:
            return jsonify(service.arrivals(stop_type, stop_id, routes))
        except (ProviderError, OSError) as exc:  # includes network errors
            return fail(f"Could not get arrivals: {exc}", 502)

    @app.get("/api/favorites")
    def get_favorites():
        return jsonify({"favorites": db.list_favorites(config.db_path)})

    @app.post("/api/favorites")
    def add_favorite():
        data = request.get_json(silent=True) or {}
        stop = stop_catalog.find_stop(data.get("type"), data.get("stop_id", ""))
        name = data.get("stop_name") or (stop["name"] if stop else "")
        routes = data.get("routes") or (stop.get("routes") or [stop["route"]] if stop else [])
        try:
            favorite = db.add_favorite(config.db_path, data.get("type"), data.get("stop_id", ""),
                                       name, routes)
        except ValueError as exc:
            return fail(str(exc), 400)
        return jsonify(favorite), 201

    @app.delete("/api/favorites/<int:favorite_id>")
    def delete_favorite(favorite_id):
        if not db.remove_favorite(config.db_path, favorite_id):
            return fail("No such favorite", 404)
        return jsonify({"ok": True})

    @app.get("/api/favorites/arrivals")
    def favorites_arrivals():
        """Everything the dashboard needs in one call. One bad stop doesn't break the rest."""
        result = []
        for fav in db.list_favorites(config.db_path):
            entry = dict(fav)
            try:
                entry.update(service.arrivals(fav["type"], fav["stop_id"], fav["routes"] or None))
            except (ProviderError, OSError) as exc:
                entry.update({"arrivals": [], "error": str(exc)})
            result.append(entry)
        return jsonify({"favorites": result})

    @app.get("/api/vehicles")
    def vehicles():
        """?routes=train:Red,bus:22  (defaults to the routes of your favorites)."""
        wanted = []
        param = request.args.get("routes", "")
        if param:
            for item in param.split(","):
                kind, _, route = item.partition(":")
                if kind not in ("train", "bus") or not route:
                    return fail("routes must look like train:Red,bus:22", 400)
                wanted.append((kind, route))
        else:
            for fav in db.list_favorites(config.db_path):
                wanted += [(fav["type"], r) for r in fav["routes"]]
        try:
            return jsonify(service.vehicles(sorted(set(wanted))) if wanted
                           else {"vehicles": [], "stale": False, "updated": None})
        except (ProviderError, OSError) as exc:
            return fail(f"Could not get vehicles: {exc}", 502)

    return app


if __name__ == "__main__":
    cfg = Config.from_env()
    create_app(cfg).run(host=cfg.host, port=cfg.port, debug=False)
