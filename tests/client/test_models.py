"""Parsing of cloud answers into typed models."""

from datetime import date, datetime, time, timedelta, timezone
import json
from pathlib import Path

import pytest

from custom_components.gruenbeck_softliq.client.errors import CloudResponseError
from custom_components.gruenbeck_softliq.client.models import (
    SoftenerDevice,
    parse_date,
    parse_hhmm,
    parse_history,
)

FIXTURES = Path(__file__).parent.parent / "fixtures"


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_device_from_fixture():
    dev = SoftenerDevice.from_json(load("device.json"))
    assert (dev.id, dev.serial, dev.name, dev.series) == (
        "dev-0001",
        "SN0000TEST",
        "softliQ.D Test",
        "softliQ.D",
    )
    assert dev.next_regeneration == datetime(
        2030, 1, 2, 3, 4, tzinfo=timezone(timedelta(hours=1))
    )
    assert dev.startup == date(2020, 1, 1)
    assert dev.last_service == date(2029, 6, 1)
    assert (dev.raw_water, dev.soft_water, dev.hardness_unit) == (20.0, 5.0, 1)
    assert len(dev.errors) == 1 and dev.errors[0].resolved
    assert dev.unresolved_errors == ()


def test_device_se_variant():
    data = {
        "id": "x",
        "serialNumber": "s",
        "series": "softliQ.SE",
        "regMo1": "2030-01-02T03:04:00",
        "startUp": "2020.01.01",
        "swVersion": "9",
    }
    dev = SoftenerDevice.from_json(data)
    assert dev.next_regeneration == datetime(2030, 1, 2, 3, 4)
    assert dev.startup == date(2020, 1, 1)
    assert dev.software_version == "9"


def test_device_without_id_raises():
    with pytest.raises(CloudResponseError):
        SoftenerDevice.from_json({"serialNumber": "s"})


def test_history_sorted_and_tolerant():
    entries = parse_history(
        [*load("salt.json"), {"date": "bad", "value": 1}, {"value": 2}, "junk"]
    )
    assert [(e.day.isoformat(), e.value) for e in entries] == [
        ("2029-12-30", 0.0),
        ("2029-12-31", 125.0),
    ]


def test_history_not_a_list():
    with pytest.raises(CloudResponseError):
        parse_history({"date": "2029-12-31"})


def test_small_parsers():
    assert parse_date("2029-06-01") == date(2029, 6, 1)
    assert parse_date(None) is None
    assert parse_hhmm("02:30") == time(2, 30)
    assert parse_hhmm("--:--") is None


def test_device_name_never_falls_back_to_the_serial():
    assert (
        SoftenerDevice.from_json(
            {"id": "x", "serialNumber": "SN9", "series": "softliQ.D"}
        ).name
        == "softliQ.D"
    )
    assert (
        SoftenerDevice.from_json({"id": "x", "serialNumber": "SN9", "name": ""}).name
        == "softliQ"
    )


def test_unreadable_dates_and_times_become_none():
    data = {
        "id": "x",
        "serialNumber": "SN9",
        "timeZone": "Europe/Somewhere",  # not an offset: ignored
        "nextRegeneration": "next tuesday",
        "errors": [{"errorCode": 3, "date": "yesterday"}, {"errorCode": 4, "date": ""}],
    }
    device = SoftenerDevice.from_json(data)
    assert device.next_regeneration is None
    assert [e.date for e in device.errors] == [None, None]
    assert parse_hhmm(None) is None


def test_naive_next_regeneration_without_time_zone_stays_naive():
    device = SoftenerDevice.from_json(
        {"id": "x", "serialNumber": "SN9", "nextRegeneration": "2030-01-02T02:04:00"}
    )
    assert device.next_regeneration == datetime(2030, 1, 2, 2, 4)
