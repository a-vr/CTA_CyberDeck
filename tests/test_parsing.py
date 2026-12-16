"""Tests for the weird CTA cases. No network, no Flask."""
from datetime import datetime

import pytest

from parsing import (CHICAGO, ProviderError, parse_bus_predictions, parse_bus_vehicles,
                     parse_train_arrivals, parse_train_positions)

NOW = datetime(2026, 12, 16, 10, 0, 0, tzinfo=CHICAGO)


def train_eta(**overrides):
    eta = {"stpId": "30085", "staNm": "Harrison", "rt": "Red", "destNm": "95th/Dan Ryan",
           "rn": "415", "prdt": "2026-12-16T10:00:00", "arrT": "2026-12-16T10:05:00",
           "isApp": "0", "isSch": "0", "isFlt": "0", "isDly": "0"}
    eta.update(overrides)
    return eta


def train_response(*etas, errCd="0", errNm=None):
    body = {"tmst": "2026-12-16T10:00:00", "errCd": errCd, "errNm": errNm}
    if etas:
        body["eta"] = list(etas)
    return {"ctatt": body}


def bus_prd(**overrides):
    prd = {"tmstmp": "20261216 10:00", "stpnm": "Clark & Division", "stpid": "14786",
           "vid": "1851", "rt": "22", "des": "Downtown", "prdtm": "20261216 10:06",
           "dly": False, "prdctdn": "6"}
    prd.update(overrides)
    return prd


# ----- trains -----

def test_train_minutes_and_fields():
    [a] = parse_train_arrivals(train_response(train_eta()))
    assert a["minutes"] == 5
    assert a["route"] == "Red" and a["destination"] == "95th/Dan Ryan"
    assert a["delayed"] is False and a["due"] is False


def test_train_delayed_flag_is_shown():
    [a] = parse_train_arrivals(train_response(train_eta(isDly="1")))
    assert a["delayed"] is True


def test_train_approaching_is_due_even_if_time_says_otherwise():
    [a] = parse_train_arrivals(train_response(train_eta(isApp="1", arrT="2026-12-16T10:02:00")))
    assert a["due"] is True and a["minutes"] == 0


def test_train_scheduled_and_fault_flags():
    [a] = parse_train_arrivals(train_response(train_eta(isSch="1", isFlt="1")))
    assert a["scheduled"] is True and a["fault"] is True


def test_train_empty_when_no_eta_key():
    assert parse_train_arrivals(train_response()) == []


def test_train_single_eta_as_plain_object():
    raw = {"ctatt": {"tmst": "2026-12-16T10:00:00", "errCd": "0", "eta": train_eta()}}
    assert len(parse_train_arrivals(raw)) == 1


def test_train_sorted_soonest_first():
    late = train_eta(arrT="2026-12-16T10:12:00")
    soon = train_eta(arrT="2026-12-16T10:03:00")
    assert [a["minutes"] for a in parse_train_arrivals(train_response(late, soon))] == [3, 12]


def test_train_arrival_in_the_past_never_negative():
    [a] = parse_train_arrivals(train_response(train_eta(arrT="2026-12-16T09:58:00")))
    assert a["minutes"] == 0


def test_train_no_data_message_is_empty_not_error():
    assert parse_train_arrivals(train_response(errCd="502", errNm="No data found")) == []


def test_train_real_error_raises():
    with pytest.raises(ProviderError, match="Invalid API key"):
        parse_train_arrivals(train_response(errCd="101", errNm="Invalid API key"))


def test_train_garbage_response_raises():
    with pytest.raises(ProviderError):
        parse_train_arrivals({"oops": 1})


# ----- buses -----

def bus_response(*prds, errors=None):
    body = {}
    if prds:
        body["prd"] = list(prds)
    if errors:
        body["error"] = errors
    return {"bustime-response": body}


def test_bus_minutes_string_becomes_int():
    [a] = parse_bus_predictions(bus_response(bus_prd(prdctdn="6")))
    assert a["minutes"] == 6 and a["due"] is False


def test_bus_due_string():
    [a] = parse_bus_predictions(bus_response(bus_prd(prdctdn="DUE")))
    assert a["minutes"] == 0 and a["due"] is True


def test_bus_dly_countdown_is_delayed_and_computed_from_times():
    [a] = parse_bus_predictions(bus_response(bus_prd(prdctdn="DLY")))
    assert a["delayed"] is True and a["minutes"] == 6


def test_bus_dly_flag_true():
    [a] = parse_bus_predictions(bus_response(bus_prd(dly=True)))
    assert a["delayed"] is True


def test_bus_filters_to_favorite_routes_only():
    raw = bus_response(bus_prd(rt="22"), bus_prd(rt="36"), bus_prd(rt="8"))
    assert {a["route"] for a in parse_bus_predictions(raw, routes=["22", "36"])} == {"22", "36"}
    assert parse_bus_predictions(raw, routes=["151"]) == []


def test_bus_no_filter_keeps_everything():
    raw = bus_response(bus_prd(rt="22"), bus_prd(rt="36"))
    assert len(parse_bus_predictions(raw)) == 2


def test_bus_no_service_scheduled_is_empty():
    raw = bus_response(errors=[{"stpid": "1", "msg": "No service scheduled"}])
    assert parse_bus_predictions(raw) == []


def test_bus_single_prediction_as_plain_object():
    raw = {"bustime-response": {"prd": bus_prd()}}
    assert len(parse_bus_predictions(raw)) == 1


def test_bus_partial_errors_dont_hide_good_predictions():
    raw = bus_response(bus_prd(), errors=[{"stpid": "2", "msg": "No service scheduled"}])
    assert len(parse_bus_predictions(raw)) == 1


def test_bus_real_error_raises():
    raw = bus_response(errors=[{"msg": "Invalid API access key supplied"}])
    with pytest.raises(ProviderError):
        parse_bus_predictions(raw)


def test_bus_sorted_with_unknown_minutes_last():
    raw = bus_response(bus_prd(prdctdn="??", prdtm="", tmstmp=""), bus_prd(prdctdn="9"),
                       bus_prd(prdctdn="DUE"))
    assert [a["minutes"] for a in parse_bus_predictions(raw)] == [0, 9, None]


# ----- vehicles -----

def test_bus_vehicles_strings_become_numbers():
    raw = {"bustime-response": {"vehicle": [
        {"vid": "1851", "lat": "41.9", "lon": "-87.63", "hdg": "180", "rt": "22", "des": "Downtown", "dly": False}]}}
    [v] = parse_bus_vehicles(raw)
    assert v["lat"] == 41.9 and v["lon"] == -87.63 and v["heading"] == 180


def test_bus_vehicles_none_running_is_empty():
    raw = {"bustime-response": {"error": [{"msg": "No data found for parameter"}]}}
    assert parse_bus_vehicles(raw) == []


def test_bus_vehicle_with_bad_coordinates_is_skipped():
    raw = {"bustime-response": {"vehicle": [{"vid": "1", "lat": "", "lon": "x", "rt": "22"}]}}
    assert parse_bus_vehicles(raw) == []


def test_train_positions_and_line_with_no_trains():
    raw = {"ctatt": {"errCd": "0", "route": [
        {"@name": "red", "train": [{"rn": "415", "lat": "41.9", "lon": "-87.6", "heading": "90",
                                    "destNm": "Howard", "isDly": "0"}]},
        {"@name": "blue"}]}}
    [v] = parse_train_positions(raw)
    assert v["route"] == "Red" and v["lat"] == 41.9
