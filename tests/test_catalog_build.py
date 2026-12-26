"""Stop-list builder (scripts/build_stops.py) and live-mode stop catalog/config."""
import io
import json
import zipfile

import pytest

import catalog_build as cb
from catalog_build import build_catalog
from config import Config
from parsing import ProviderError
from stops import CatalogMissing, StopCatalog

HEADER = "stop_id,stop_code,stop_name,stop_desc,stop_lat,stop_lon,location_type,parent_station,wheelchair_boarding\n"
GTFS = HEADER + "\n".join([
    "30285,,Harrison,,41.874039,-87.627479,0,41490,1",      # real rows from CTA's stops.txt
    "30286,,Harrison,,41.874039,-87.627479,0,41490,1",
    "41490,,Harrison,,41.874039,-87.627479,1,,1",
    "1850,,Clark & Division,,41.90403086,-87.63153975,0,,1",
    "1851,,Clark & Division,,41.90410000,-87.63160000,0,,1",
    "weird-id,,Not a stop,,0,0,0,,0",
    "50001,,Some other thing,,41.0,-87.0,0,,0",
]) + "\n"


def rows():
    zf = io.BytesIO()
    with zipfile.ZipFile(zf, "w") as z:
        z.writestr("stops.txt", "\ufeff" + GTFS)            # CTA's file has a BOM
        z.writestr("stop_times.txt", "x" * 1000)
    zf.seek(0)
    return cb.read_gtfs_stops(zf)


def test_reads_only_stops_txt_even_with_bom():
    assert len(rows()) == 7 and rows()[0]["stop_id"] == "30285"


def test_catalog_without_api_info_still_searchable():
    stops = build_catalog(rows())
    by_id = {s["id"]: s for s in stops}
    assert set(by_id) == {"30285", "30286", "1850", "1851"}      # junk rows dropped, stations skipped
    assert by_id["30285"]["name"] == "Harrison (platform 30285)"
    assert by_id["1850"]["name"] == "Clark & Division (#1850)"   # id keeps twin stops apart
    assert by_id["1850"]["type"] == "bus" and by_id["30285"]["type"] == "train"


def test_catalog_with_api_info_has_routes_directions_and_lines():
    bus_info = {"1850": {"22": "Southbound", "36": "Southbound"}, "1851": {"22": "Northbound"}}
    train_info = {"30285": {"lines": {"Red"}, "toward": "Service toward 95th/Dan Ryan"}}
    by_id = {s["id"]: s for s in build_catalog(rows(), bus_info, train_info)}
    assert by_id["1850"]["name"] == "Clark & Division (Southbound)"
    assert by_id["1850"]["routes"] == ["22", "36"] and by_id["1851"]["routes"] == ["22"]
    assert by_id["30285"]["name"] == "Harrison (Red Line, toward 95th/Dan Ryan)"
    assert by_id["30285"]["routes"] == ["Red"] and by_id["30285"]["station"] == "41490"


def test_platform_with_no_trains_borrows_its_stations_lines():
    train_info = {"30285": {"lines": {"Red"}, "toward": "Service toward 95th/Dan Ryan"}}
    by_id = {s["id"]: s for s in build_catalog(rows(), train_info=train_info)}
    assert by_id["30286"]["name"] == "Harrison (Red Line)" and by_id["30286"]["routes"] == ["Red"]


def test_train_line_codes_become_display_names():
    train_info = {"30285": {"lines": {"Brn", "Org", "Pink"}, "toward": "Service toward Loop"}}
    [harrison] = [s for s in build_catalog(rows(), train_info=train_info) if s["id"] == "30285"]
    assert harrison["routes"] == ["Brown", "Orange", "Pink"]


def test_bus_routes_sorted_numerically():
    bus_info = {"1850": {"151": "N", "22": "N", "X9": "N", "8": "N"}}
    [stop] = [s for s in build_catalog(rows(), bus_info) if s["id"] == "1850"]
    assert stop["routes"] == ["8", "22", "151", "X9"]


# ---------- enrichment calls (with a fake source) ---------------------------------

class FakeCta:
    def __init__(self, bus=None, train=None):
        self.bus, self.train, self.calls = bus or {}, train or (lambda **p: None), []

    def _bus(self, endpoint, **params):
        self.calls.append((endpoint, params))
        return self.bus[(endpoint, tuple(sorted(params.items())))]

    def _train(self, endpoint, **params):
        self.calls.append((endpoint, params))
        return self.train(**params)


def test_fetch_bus_info_walks_routes_directions_stops():
    key = lambda e, **p: (e, tuple(sorted(p.items())))
    bus = {
        key("getroutes"): {"bustime-response": {"routes": [{"rt": "22"}]}},
        key("getdirections", rt="22"): {"bustime-response": {"directions": [{"id": "Northbound"}, {"id": "Southbound"}]}},
        key("getstops", rt="22", dir="Northbound"): {"bustime-response": {"stops": [{"stpid": "1851"}]}},
        key("getstops", rt="22", dir="Southbound"): {"bustime-response": {"stops": [{"stpid": "1850"}]}},
    }
    assert cb.fetch_bus_info(FakeCta(bus=bus), log=lambda *_: None, pause=0) == \
        {"1851": {"22": "Northbound"}, "1850": {"22": "Southbound"}}


def test_fetch_bus_info_bad_key_stops_immediately_with_hint():
    bus = {("getroutes", ()): {"bustime-response": {"error": [{"msg": "Invalid API access key supplied"}]}}}
    with pytest.raises(ProviderError, match="CTA_BUS_API_KEY"):
        cb.fetch_bus_info(FakeCta(bus=bus), log=lambda *_: None, pause=0)


def test_fetch_train_info_batches_stations_and_falls_back_one_by_one():
    seen = []

    def train(**p):
        seen.append(p["mapid"])
        if "," in p["mapid"]:                      # whole batch fails: one station is bad
            return {"ctatt": {"errCd": "103", "errNm": "Invalid mapid: 99999"}}
        if p["mapid"] == "99999":
            return {"ctatt": {"errCd": "103", "errNm": "Invalid mapid: 99999"}}
        return {"ctatt": {"errCd": "0", "eta": {"stpId": "30285", "rt": "Red", "stpDe": "Service toward Howard"}}}

    info = cb.fetch_train_info(FakeCta(train=train), ["41490", "99999"], log=lambda *_: None, pause=0)
    assert seen == ["41490,99999", "41490", "99999"]
    assert info == {"30285": {"lines": {"Red"}, "toward": "Service toward Howard"}}


# ---------- live-mode catalog + config -------------------------------------------

def test_missing_live_catalog_gives_actionable_error(tmp_path):
    with pytest.raises(CatalogMissing, match="build_stops.py"):
        StopCatalog(tmp_path / "stops_live.json").search("harrison")


def test_catalog_search_uses_routes_and_ids(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"stops": build_catalog(rows(), {"1850": {"22": "Southbound"}})}))
    catalog = StopCatalog(path)
    assert [s["id"] for s in catalog.search("22 clark")] == ["1850"]
    assert [s["id"] for s in catalog.search("1851")] == ["1851"]
    assert catalog.find("bus", "1850")["lat"] == pytest.approx(41.90403086)
    assert catalog.search("harrison", stop_type="bus") == []


def test_live_mode_uses_its_own_favorites_file(monkeypatch):
    monkeypatch.setattr("config.load_dotenv", lambda *a, **k: None)   # ignore your real .env
    monkeypatch.delenv("DB_PATH", raising=False)
    monkeypatch.setenv("MOCK_MODE", "true")
    assert Config.from_env().db_path == "favorites.sqlite3"
    monkeypatch.setenv("MOCK_MODE", "false")
    assert Config.from_env().db_path == "favorites-live.sqlite3"
    monkeypatch.setenv("DB_PATH", "mine.sqlite3")
    assert Config.from_env().db_path == "mine.sqlite3"


def test_http_search_in_live_mode_without_catalog_says_how_to_fix(tmp_path, monkeypatch):
    pytest.importorskip("flask")
    import app as app_module
    import stops
    from config import Config as Cfg
    monkeypatch.setattr(stops, "LIVE_FILE", tmp_path / "missing.json")
    from providers.mock import MockSource
    client = app_module.create_app(Cfg(mock_mode=False, db_path=str(tmp_path / "f.sqlite3")),
                                   source=MockSource()).test_client()
    reply = client.get("/api/stops/search?q=harrison")
    assert reply.status_code == 503 and "build_stops.py" in reply.get_json()["error"]


def test_search_puts_trains_first_then_names_starting_with_the_query(tmp_path):
    stops = [
        {"type": "bus", "id": "1", "name": "4630 W Harrison (Eastbound)", "routes": ["7"]},
        {"type": "bus", "id": "2", "name": "Harrison & Pulaski (Westbound)", "routes": ["7"]},
        {"type": "train", "id": "30285", "name": "Harrison (Red Line)", "routes": ["Red"]},
        {"type": "train", "id": "30001", "name": "Ashland (Pink Line, toward Harrison St)", "routes": ["Pink"]},
    ]
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"stops": stops}))
    assert [s["id"] for s in StopCatalog(path).search("harrison")] == ["30285", "30001", "2", "1"]
    assert len(StopCatalog(path).search("harrison", limit=2)) == 2


def test_browse_lists_everything_trains_first_then_alphabetical_with_cap(tmp_path):
    stops = [
        {"type": "bus", "id": "2", "name": "Zebra & Main", "routes": ["7"]},
        {"type": "train", "id": "30002", "name": "Roosevelt", "routes": ["Red"]},
        {"type": "bus", "id": "1", "name": "apple & Main", "routes": ["7"]},
        {"type": "train", "id": "30001", "name": "Belmont", "routes": ["Red"]},
    ]
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"stops": stops}))
    catalog = StopCatalog(path)
    everything, total = catalog.browse()
    assert [s["id"] for s in everything] == ["30001", "30002", "1", "2"] and total == 4
    capped, total = catalog.browse(limit=3)
    assert len(capped) == 3 and total == 4
    buses, total = catalog.browse("bus")
    assert [s["id"] for s in buses] == ["1", "2"] and total == 2


# ---------- mock mode can use the real stop list ---------------------------------------

def test_default_catalog_choice(tmp_path):
    from stops import default_catalog
    live, sample = tmp_path / "live.json", tmp_path / "sample.json"
    sample.write_text(json.dumps({"stops": []}))
    assert default_catalog(True, live, sample)[1] == "sample"          # mock, no real list yet
    live.write_text(json.dumps({"stops": []}))
    assert default_catalog(True, live, sample)[1] == "live"            # mock, real list built
    assert default_catalog(False, live, sample)[1] == "live"           # live mode always real
    assert default_catalog(False, tmp_path / "nope.json", sample)[0].path.name == "nope.json"


def real_style_catalog(tmp_path):
    """Stops shaped like scripts/build_stops.py output, with routes the sample never had."""
    stops = build_catalog(rows(), {"1850": {"22": "Southbound", "X9": "Southbound", "J14": "Southbound"}},
                          {"30285": {"lines": {"G", "Pink"}, "toward": "Service toward Harlem/Lake"}})
    stops.append({"type": "bus", "id": "7777", "name": "No routes known (#7777)", "route": "", "routes": [],
                  "lat": 41.9, "lon": -87.6})
    stops.append({"type": "train", "id": "30999", "name": "Mystery (platform 30999)", "route": "", "routes": [],
                  "lat": 41.9, "lon": -87.6})
    path = tmp_path / "live.json"
    path.write_text(json.dumps({"stops": stops}))
    return StopCatalog(path)


def test_mock_handles_real_style_stops_any_route_name(tmp_path):
    from parsing import parse_bus_predictions, parse_train_arrivals, parse_bus_vehicles
    from providers.mock import MockSource
    mock = MockSource(catalog=real_style_catalog(tmp_path))
    buses = parse_bus_predictions(mock.bus_predictions(["1850"]))
    assert {b["route"] for b in buses} == {"22", "X9", "J14"}
    assert all(b["destination"] == "Southbound" for b in buses)
    trains = parse_train_arrivals(mock.train_arrivals("30285"))
    assert trains and trains[0]["route"] == "Green" and trains[0]["destination"] == "Harlem/Lake"


def test_mock_gives_clean_empty_results_for_stops_it_knows_nothing_about(tmp_path):
    from parsing import parse_bus_predictions, parse_train_arrivals, parse_bus_vehicles
    from providers.mock import MockSource
    mock = MockSource(catalog=real_style_catalog(tmp_path))
    assert parse_bus_predictions(mock.bus_predictions(["7777"])) == []        # no routes known
    assert parse_train_arrivals(mock.train_arrivals("30999")) == []           # platform with no line
    assert parse_bus_predictions(mock.bus_predictions(["424242"])) == []      # not in the list
    assert parse_bus_vehicles(mock.bus_vehicles(["X9"])) == []                # no drawn path for this route
