"""Cache, mock data, favorites, and (if Flask is installed) the HTTP endpoints."""
import pytest

import db
from cache import TTLCache
from parsing import (ProviderError, parse_bus_predictions, parse_bus_vehicles,
                     parse_train_arrivals, parse_train_positions)
from providers.base import RawSource
from providers.mock import MockSource
from service import TransitService
from stops import search_stops


# ----- cache -----

def test_cache_expires_after_ttl():
    now = [0.0]
    cache = TTLCache(30, clock=lambda: now[0])
    cache.set("k", "v")
    assert cache.get("k") == ("v", True)
    now[0] = 31
    assert cache.get("k") == ("v", False)
    assert cache.get("missing") == (None, False)


class CountingSource(RawSource):
    def __init__(self, inner):
        self.inner, self.calls, self.fail = inner, 0, False

    def _go(self, fn, *args):
        self.calls += 1
        if self.fail:
            raise ProviderError("CTA is down")
        return fn(*args)

    def train_arrivals(self, stop_id): return self._go(self.inner.train_arrivals, stop_id)
    def bus_predictions(self, ids): return self._go(self.inner.bus_predictions, ids)
    def train_positions(self, codes): return self._go(self.inner.train_positions, codes)
    def bus_vehicles(self, routes): return self._go(self.inner.bus_vehicles, routes)


def test_service_caches_so_frontend_never_hammers_cta():
    source = CountingSource(MockSource())
    service = TransitService(source, cache_ttl=30)
    for _ in range(5):
        service.arrivals("train", "30085")
    assert source.calls == 1


def test_service_serves_stale_data_when_cta_fails():
    now = [0.0]
    source = CountingSource(MockSource())
    service = TransitService(source, cache_ttl=30, clock=lambda: now[0])
    first = service.arrivals("bus", "14786")
    assert first["stale"] is False
    now[0] = 100
    source.fail = True
    again = service.arrivals("bus", "14786")
    assert again["stale"] is True and again["arrivals"]


def test_service_raises_when_cta_fails_and_nothing_cached():
    source = CountingSource(MockSource())
    source.fail = True
    with pytest.raises(ProviderError):
        TransitService(source).arrivals("train", "30085")


def test_bus_route_filter_does_not_split_the_cache():
    source = CountingSource(MockSource())
    service = TransitService(source)
    both = service.arrivals("bus", "14786")["arrivals"]
    only22 = service.arrivals("bus", "14786", routes=["22"])["arrivals"]
    assert {a["route"] for a in both} == {"22", "36"}
    assert {a["route"] for a in only22} == {"22"}
    assert source.calls == 1


# ----- mock data goes through the REAL parsers -----

def test_mock_train_arrivals_parse():
    items = parse_train_arrivals(MockSource().train_arrivals("30085"))
    assert items and all(isinstance(a["minutes"], int) for a in items)


def test_mock_bus_arrivals_parse_and_empty_stop_is_friendly():
    mock = MockSource()
    assert parse_bus_predictions(mock.bus_predictions(["14786"]))
    assert parse_bus_predictions(mock.bus_predictions(["99999"])) == []


def test_mock_unknown_train_stop_is_empty_not_a_crash():
    assert parse_train_arrivals(MockSource().train_arrivals("12345")) == []


def test_mock_due_shows_up_when_bus_is_seconds_away():
    # Pick a moment when the first 22 bus at stop 14786 is ~30s out.
    base = 1_800_000_000
    period = 8 * 60
    offset = (14786 + 22) % 8
    first_arrival = base - ((base - offset * 60) % period) + period
    mock = MockSource(clock=lambda: first_arrival - 30)
    soonest = parse_bus_predictions(mock.bus_predictions(["14786"]), routes=["22"])[0]
    assert soonest["due"] is True and soonest["minutes"] == 0


def test_mock_vehicles_move_over_time():
    first = parse_bus_vehicles(MockSource(clock=lambda: 1_800_000_000).bus_vehicles(["22"]))
    later = parse_bus_vehicles(MockSource(clock=lambda: 1_800_000_030).bus_vehicles(["22"]))
    assert first and first[0]["lat"] != later[0]["lat"]


def test_mock_train_positions_parse():
    assert parse_train_positions(MockSource().train_positions(["red", "blue"]))


# ----- stop search -----

def test_stop_search_by_name_words_any_case():
    assert [s["id"] for s in search_stops("HARRISON red")] == ["30085", "30084"]
    assert search_stops("clark", stop_type="bus")[0]["type"] == "bus"
    assert search_stops("zzzz") == []


# ----- favorites -----

def test_favorites_add_list_remove(tmp_path):
    path = str(tmp_path / "f.sqlite3")
    fav = db.add_favorite(path, "bus", "14786", "Clark & Division", ["22", "36"])
    assert fav["routes"] == ["22", "36"]
    db.add_favorite(path, "bus", "14786", "Clark & Division", ["22"])  # same stop: updates
    assert len(db.list_favorites(path)) == 1
    assert db.list_favorites(path)[0]["routes"] == ["22"]
    assert db.remove_favorite(path, fav["id"]) is True
    assert db.remove_favorite(path, fav["id"]) is False
    assert db.list_favorites(path) == []


def test_favorites_reject_bad_input(tmp_path):
    path = str(tmp_path / "f.sqlite3")
    with pytest.raises(ValueError):
        db.add_favorite(path, "ferry", "1", "x")
    with pytest.raises(ValueError):
        db.add_favorite(path, "bus", "  ", "x")


# ----- HTTP endpoints (skipped automatically if Flask isn't installed) -----

@pytest.fixture
def client(tmp_path, monkeypatch):
    pytest.importorskip("flask")
    import stops
    monkeypatch.setattr(stops, "LIVE_FILE", tmp_path / "no-live-list.json")   # ignore YOUR real stop list
    from app import create_app
    from config import Config
    return create_app(Config(mock_mode=True, db_path=str(tmp_path / "f.sqlite3"))).test_client()


def test_http_health_and_search(client):
    assert client.get("/api/health").get_json()["mock_mode"] is True
    assert client.get("/api/stops/search?q=harrison").get_json()["stops"]


def test_http_arrivals_and_bad_request(client):
    ok = client.get("/api/arrivals?type=train&stop=30085").get_json()
    assert ok["arrivals"] and ok["stale"] is False
    assert client.get("/api/arrivals?type=bus&stop=99999").get_json()["arrivals"] == []
    assert client.get("/api/arrivals?type=boat&stop=1").status_code == 400


def test_http_favorites_flow_and_dashboard(client):
    created = client.post("/api/favorites", json={"type": "bus", "stop_id": "14786"})
    assert created.status_code == 201
    fav = created.get_json()
    assert fav["routes"] == ["22", "36"] and "Clark" in fav["stop_name"]
    dash = client.get("/api/favorites/arrivals").get_json()["favorites"]
    assert dash[0]["arrivals"]
    assert client.get("/api/vehicles").get_json()["vehicles"]  # defaults to favorite routes
    assert client.delete(f"/api/favorites/{fav['id']}").status_code == 200
    assert client.delete(f"/api/favorites/{fav['id']}").status_code == 404
    assert client.post("/api/favorites", json={"type": "ferry"}).status_code == 400


def test_http_serves_the_page_and_assets(client):
    page = client.get("/")
    assert page.status_code == 200 and b"CYBERDECK" in page.data
    assert client.get("/static/js/app.js").status_code == 200
    assert client.get("/static/css/theme.css").status_code == 200


def test_favorites_store_coordinates(tmp_path):
    path = str(tmp_path / "f.sqlite3")
    fav = db.add_favorite(path, "train", "30085", "Harrison", ["Red"], lat=41.87, lon=-87.62)
    assert (fav["lat"], fav["lon"]) == (41.87, -87.62)
    # Re-saving without coordinates must not erase the ones we already have.
    again = db.add_favorite(path, "train", "30085", "Harrison", ["Red"])
    assert (again["lat"], again["lon"]) == (41.87, -87.62)


def test_old_database_without_coordinates_is_upgraded(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.sqlite3")
    conn = sqlite3.connect(path)  # the Phase 1/2 schema: no lat/lon columns
    conn.execute("""CREATE TABLE favorites (id INTEGER PRIMARY KEY AUTOINCREMENT, type TEXT NOT NULL,
        stop_id TEXT NOT NULL, stop_name TEXT NOT NULL, routes TEXT NOT NULL DEFAULT '',
        UNIQUE (type, stop_id))""")
    conn.execute("INSERT INTO favorites (type, stop_id, stop_name, routes) VALUES ('bus','14786','Clark','22')")
    conn.commit(); conn.close()
    [fav] = db.list_favorites(path)
    assert fav["stop_name"] == "Clark" and fav["lat"] is None


def test_http_favorites_include_coordinates_from_catalog(client):
    client.post("/api/favorites", json={"type": "train", "stop_id": "30085"})
    [fav] = client.get("/api/favorites").get_json()["favorites"]
    assert abs(fav["lat"] - 41.8741) < 1e-6


def test_http_search_with_nothing_typed_lists_all_stops(client):
    everything = client.get("/api/stops/search?q=").get_json()
    assert everything["total"] == len(everything["stops"]) > 5
    assert everything["stops"][0]["type"] == "train"            # trains come first
    buses = client.get("/api/stops/search?q=&type=bus").get_json()["stops"]
    assert buses and all(s["type"] == "bus" for s in buses)
    assert len(client.get("/api/stops/search?q=harrison").get_json()["stops"]) == 2


# ----- dragging favorites into a new order -----

def _three(path):
    return [db.add_favorite(path, "bus", str(n), f"Stop {n}")["id"] for n in (1, 2, 3)]


def test_favorites_keep_creation_order_by_default(tmp_path):
    path = str(tmp_path / "f.sqlite3")
    ids = _three(path)
    assert [f["id"] for f in db.list_favorites(path)] == ids


def test_reorder_persists_and_new_favorites_go_last(tmp_path):
    path = str(tmp_path / "f.sqlite3")
    a, b, c = _three(path)
    result = db.reorder_favorites(path, [c, a, b])
    assert [f["id"] for f in result] == [c, a, b]
    assert [f["id"] for f in db.list_favorites(path)] == [c, a, b]          # saved, not just returned
    d = db.add_favorite(path, "bus", "4", "Stop 4")["id"]
    assert [f["id"] for f in db.list_favorites(path)] == [c, a, b, d]
    db.add_favorite(path, "bus", "1", "Stop 1 renamed")                       # re-saving keeps its place
    assert [f["id"] for f in db.list_favorites(path)] == [c, a, b, d]


def test_reorder_is_forgiving_about_missing_and_unknown_ids(tmp_path):
    path = str(tmp_path / "f.sqlite3")
    a, b, c = _three(path)
    assert [f["id"] for f in db.reorder_favorites(path, [c])] == [c, a, b]    # unlisted keep their order
    assert [f["id"] for f in db.reorder_favorites(path, [999, b, b, a])] == [b, a, c]


def test_reorder_rejects_junk(tmp_path):
    path = str(tmp_path / "f.sqlite3")
    _three(path)
    for bad in (["1"], [1.5], [None], [True]):
        with pytest.raises(ValueError):
            db.reorder_favorites(path, bad)


def test_old_database_without_position_column_still_orders(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.sqlite3")
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE favorites (id INTEGER PRIMARY KEY AUTOINCREMENT, type TEXT NOT NULL,
        stop_id TEXT NOT NULL, stop_name TEXT NOT NULL, routes TEXT NOT NULL DEFAULT '',
        lat REAL, lon REAL, UNIQUE (type, stop_id))""")
    conn.executemany("INSERT INTO favorites (type, stop_id, stop_name) VALUES ('bus', ?, ?)", [("1", "one"), ("2", "two")])
    conn.commit(); conn.close()
    first, second = [f["id"] for f in db.list_favorites(path)]
    assert [f["id"] for f in db.reorder_favorites(path, [second, first])] == [second, first]


def test_http_reorder(client):
    ids = [client.post("/api/favorites", json={"type": "bus", "stop_id": s}).get_json()["id"] for s in ("14786", "5921", "6402")]
    reply = client.put("/api/favorites/order", json={"ids": ids[::-1]})
    assert [f["id"] for f in reply.get_json()["favorites"]] == ids[::-1]
    assert [f["id"] for f in client.get("/api/favorites").get_json()["favorites"]] == ids[::-1]
    assert [f["id"] for f in client.get("/api/favorites/arrivals").get_json()["favorites"]] == ids[::-1]
    assert client.put("/api/favorites/order", json={"ids": "nope"}).status_code == 400
    assert client.put("/api/favorites/order", json={"ids": ["x"]}).status_code == 400
    assert client.put("/api/favorites/order", data="not json").status_code == 400
