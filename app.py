"""The Flask web server. Thin on purpose: it only wires URLs to the real logic.

Run it with:  python app.py
"""

from __future__ import annotations
from flask import Flask, jsonify, render_template, request

import db
from stops import CatalogMissing, default_catalog
from config import Config
from parsing import ProviderError
from providers.cta import CtaSource
from providers.mock import MockSource
from service import TransitService


def create_app(config: Config | None = None, source=None) -> Flask:
    config = config or Config.from_env()
    # Which stops exist: the real list if built (always in live mode), else a small sample.
    stop_catalog, catalog_name = default_catalog(config.mock_mode)
    if source is None:
        source = (MockSource(catalog=stop_catalog) if config.mock_mode
                  else CtaSource(config.train_key, config.bus_key))
    service = TransitService(source, cache_ttl=config.cache_ttl)

    app = Flask(__name__)

    def fail(message, status):
        return jsonify({"error": message}), status

    @app.get("/")
    def home():
        return render_template("index.html")

    @app.get("/api/health")
    def health():
        return jsonify({"ok": True, "mock_mode": config.mock_mode, "stop_list": catalog_name})

    @app.get("/api/stops/search")
    def search():
        query = request.args.get("q", "").strip()
        stop_type = request.args.get("type")
        try:
            if query:
                results = stop_catalog.search(query, stop_type)
                return jsonify({"stops": results, "total": len(results)})
            results, total = stop_catalog.browse(stop_type)   # nothing typed: list everything
            return jsonify({"stops": results, "total": total})
        except CatalogMissing as exc:
            return fail(str(exc), 503)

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

    def safe_find(stop_type, stop_id):
        try:
            return stop_catalog.find(stop_type, stop_id)
        except CatalogMissing:
            return None

    def favorites_with_coords():
        """Favorites saved before the map existed have no coordinates; borrow them from the catalog."""
        favorites = db.list_favorites(config.db_path)
        for fav in favorites:
            if fav["lat"] is None:
                stop = safe_find(fav["type"], fav["stop_id"])
                if stop:
                    fav["lat"], fav["lon"] = stop["lat"], stop["lon"]
        return favorites

    @app.get("/api/favorites")
    def get_favorites():
        return jsonify({"favorites": favorites_with_coords()})

    @app.post("/api/favorites")
    def add_favorite():
        data = request.get_json(silent=True) or {}
        stop = safe_find(data.get("type"), data.get("stop_id", ""))
        name = data.get("stop_name") or (stop["name"] if stop else "")
        routes = data.get("routes") or ((stop.get("routes") or [stop["route"]]) if stop else [])
        try:
            favorite = db.add_favorite(
                config.db_path, data.get("type"), data.get("stop_id", ""), name, routes,
                lat=data.get("lat", stop["lat"] if stop else None),
                lon=data.get("lon", stop["lon"] if stop else None))
        except ValueError as exc:
            return fail(str(exc), 400)
        return jsonify(favorite), 201

    @app.put("/api/favorites/order")
    def reorder_favorites():
        """Body: {"ids": [3, 1, 2]}, the favorites' ids in the order you want them."""
        ids = (request.get_json(silent=True) or {}).get("ids")
        if not isinstance(ids, list):
            return fail('Send {"ids": [..]} with the favorite ids in the new order', 400)
        try:
            db.reorder_favorites(config.db_path, ids)
        except ValueError as exc:
            return fail(str(exc), 400)
        return jsonify({"favorites": favorites_with_coords()})

    @app.delete("/api/favorites/<int:favorite_id>")
    def delete_favorite(favorite_id):
        if not db.remove_favorite(config.db_path, favorite_id):
            return fail("No such favorite", 404)
        return jsonify({"ok": True})

    @app.get("/api/favorites/arrivals")
    def favorites_arrivals():
        """Everything the dashboard needs in one call. One bad stop doesn't break the rest."""
        result = []
        for fav in favorites_with_coords():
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
