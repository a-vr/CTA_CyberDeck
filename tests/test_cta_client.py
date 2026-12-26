"""Real CTA client + parsing details from the official docs. No network: a fake session
stands in for `requests`."""
import pytest
import requests

from parsing import (ProviderError, parse_bus_predictions, parse_train_arrivals,
                     parse_train_positions)
from providers.cta import CtaSource

SECRET = "SUPERSECRETKEY123"


class Resp:
    def __init__(self, body=None, status=200, bad_json=False):
        self._body, self.status_code, self._bad = body, status, bad_json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} for url key={SECRET}", response=self)

    def json(self):
        if self._bad:
            raise ValueError("not json")
        return self._body


class FakeSession:
    """Records every request; `handler(url, params)` returns a Resp or raises."""
    def __init__(self, handler):
        self.handler, self.calls = handler, []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params), timeout))
        return self.handler(url, dict(params))


def source(handler):
    session = FakeSession(handler)
    return CtaSource("TRAINKEY", "BUSKEY", session=session), session


# Official-guide style samples ------------------------------------------------

TRAIN_OK = {"ctatt": {"tmst": "2026-12-16T10:00:00", "errCd": "0", "errNm": None, "eta": [
    {"staId": "41490", "stpId": "30285", "staNm": "Harrison", "stpDe": "Service toward 95th/Dan Ryan",
     "rn": "826", "rt": "Red", "destSt": "30089", "destNm": "95th/Dan Ryan", "trDr": "5",
     "prdt": "2026-12-16T09:59:30", "arrT": "2026-12-16T10:04:30",
     "isApp": "0", "isSch": "0", "isDly": "0", "isFlt": "0", "flags": None,
     "lat": "41.9", "lon": "-87.6", "heading": "180"}]}}

BUS_SAMPLE_PRD = {"tmstmp": "20261216 10:00:05", "typ": "A", "stpnm": "Madison & Jefferson", "stpid": "456",
                  "vid": "8184", "dstp": 686, "rt": "20", "rtdd": "20", "rtdir": "Westbound", "des": "Austin",
                  "prdtm": "20261216 10:06:05", "tablockid": "20 -803", "tatripid": "1040713",
                  "origtatripno": "262522629", "dly": False, "dyn": 0, "prdctdn": "6", "zone": "",
                  "psgld": "", "stst": 57120, "stsd": "2026-12-16", "flagstop": 0}


# ---------- request shape --------------------------------------------------

def test_train_arrivals_request_and_parse():
    src, session = source(lambda url, p: Resp(TRAIN_OK))
    raw = src.train_arrivals("30285")
    [(url, params, timeout)] = session.calls
    assert url == "https://lapi.transitchicago.com/api/1.0/ttarrivals.aspx"
    assert params == {"key": "TRAINKEY", "outputType": "JSON", "stpid": "30285"}
    assert timeout and timeout <= 15
    [a] = parse_train_arrivals(raw)
    assert a["minutes"] == 5 and a["stop_name"] == "Harrison" and a["destination"] == "95th/Dan Ryan"


def test_bus_predictions_are_batched_by_ten_and_merged():
    def handler(url, p):
        ids = p["stpid"].split(",")
        return Resp({"bustime-response": {"prd": [dict(BUS_SAMPLE_PRD, stpid=i) for i in ids[:1]],
                                          "error": [{"stpid": ids[-1], "msg": "No service scheduled"}]}})
    src, session = source(handler)
    raw = src.bus_predictions([str(n) for n in range(25)])
    assert [len(c[1]["stpid"].split(",")) for c in session.calls] == [10, 10, 5]
    assert all(c[0] == "https://www.ctabustracker.com/bustime/api/v3/getpredictions" for c in session.calls)
    assert session.calls[0][1]["format"] == "json" and session.calls[0][1]["key"] == "BUSKEY"
    assert len(raw["bustime-response"]["prd"]) == 3
    assert len(parse_bus_predictions(raw)) == 3


def test_train_positions_batched_by_four_with_api_spelling():
    def handler(url, p):
        return Resp({"ctatt": {"errCd": "0", "route": [{"@name": r.lower(), "train": [
            {"rn": "1", "lat": "41.9", "lon": "-87.6", "heading": "10"}]} for r in p["rt"].split(",")]}})
    src, session = source(handler)
    raw = src.train_positions(["red", "blue", "brn", "g", "org", "p"])
    assert [c[1]["rt"] for c in session.calls] == ["Red,Blue,Brn,G", "Org,P"]
    assert len(parse_train_positions(raw)) == 6


def test_train_positions_error_in_a_batch_surfaces_clearly():
    src, _ = source(lambda u, p: Resp({"ctatt": {"errCd": "106", "errNm": "Invalid Route Identifier: x"}}))
    with pytest.raises(ProviderError, match="106"):
        parse_train_positions(src.train_positions(["x"]))


def test_bus_vehicles_batched_by_ten():
    src, session = source(lambda u, p: Resp({"bustime-response": {"vehicle": [
        {"vid": p["rt"], "lat": "41.9", "lon": "-87.6", "hdg": "0", "rt": p["rt"].split(",")[0]}]}}))
    raw = src.bus_vehicles([str(n) for n in range(12)])
    assert [len(c[1]["rt"].split(",")) for c in session.calls] == [10, 2]
    assert len(raw["bustime-response"]["vehicle"]) == 2


def test_missing_key_never_touches_the_network():
    session = FakeSession(lambda u, p: pytest.fail("should not be called"))
    with pytest.raises(ProviderError, match="CTA_TRAIN_API_KEY"):
        CtaSource("", "x", session=session).train_arrivals("1")
    with pytest.raises(ProviderError, match="CTA_BUS_API_KEY"):
        CtaSource("x", "  ", session=session).bus_predictions(["1"])


# ---------- the key must never leak ------------------------------------------

@pytest.mark.parametrize("failure", [
    lambda: (_ for _ in ()).throw(requests.ConnectionError(f"max retries url=...key={SECRET}")),
    lambda: (_ for _ in ()).throw(requests.Timeout(f"timed out key={SECRET}")),
    lambda: Resp(status=500),
    lambda: Resp(bad_json=True),
])
def test_errors_never_contain_the_key(failure):
    src, _ = source(lambda u, p: failure())
    with pytest.raises(ProviderError) as info:
        src.train_arrivals("1")
    assert SECRET not in str(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__


# ---------- CTA's own error replies (captured from the live APIs) ---------------

def test_invalid_train_key_reply_says_what_to_fix():
    live_reply = {"ctatt": {"tmst": "2026-12-25T22:26:38", "errCd": "101", "errNm": "Invalid API key"}}
    with pytest.raises(ProviderError, match="CTA_TRAIN_API_KEY"):
        parse_train_arrivals(live_reply)


def test_invalid_bus_key_reply_says_what_to_fix():
    live_reply = {"bustime-response": {"error": [{"msg": "Invalid API access key supplied"}]}}
    with pytest.raises(ProviderError, match="CTA_BUS_API_KEY"):
        parse_bus_predictions(live_reply)


def test_daily_limit_replies_are_explained():
    with pytest.raises(ProviderError, match="daily request limit"):
        parse_train_arrivals({"ctatt": {"errCd": "102", "errNm": "Maximum Daily CTA Train Tracker API usage exceeded."}})
    with pytest.raises(ProviderError, match="daily request limit"):
        parse_bus_predictions({"bustime-response": {"error": [{"msg": "Transaction limit for current day has been exceeded."}]}})


def test_bus_no_data_found_reply_is_empty_not_error():
    assert parse_bus_predictions({"bustime-response": {"error": [{"msg": "No data found for parameter(s)"}]}}) == []


# ---------- details from the official guides ---------------------------------

def bus(**kw):
    return {"bustime-response": {"prd": [dict(BUS_SAMPLE_PRD, **kw)]}}


@pytest.mark.parametrize("dyn", [1, 12, 16, 17, 18])
def test_canceled_and_invalidated_buses_are_hidden(dyn):
    assert parse_bus_predictions(bus(dyn=dyn)) == []


def test_expressed_bus_is_kept_but_marked_dropoff_only():
    [a] = parse_bus_predictions(bus(dyn=4))
    assert a["dropoff_only"] is True


@pytest.mark.parametrize("dyn", [0, 3, 14, "0", None])
def test_normal_and_shifted_buses_are_shown(dyn):
    [a] = parse_bus_predictions(bus(dyn=dyn))
    assert a["dropoff_only"] is False and a["minutes"] == 6


def test_train_old_xml_style_timestamps_still_parse():
    raw = {"ctatt": {"tmst": "20261216 10:00:00", "errCd": "0", "eta": [
        {"stpId": "30285", "rt": "Brn", "destNm": "Kimball", "arrT": "20261216 10:07:00", "isApp": "0"}]}}
    [a] = parse_train_arrivals(raw)
    assert a["minutes"] == 7 and a["route"] == "Brown"
