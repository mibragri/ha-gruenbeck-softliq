"""Timing rules from the spec: 6 min REST, hourly history, live every 5 min, 15 min while faulty."""

from datetime import UTC, datetime, timedelta

from custom_components.gruenbeck_softliq import schedule as s


def test_backoff_sequence():
    assert [s.backoff_interval(n) for n in range(6)] == [360, 60, 120, 300, 600, 600]


def test_live_delay():
    assert s.next_live_delay(False, {"mflow1": 1.0}) == 900
    assert s.next_live_delay(True, {"mflow1": 0.0, "mregstatus": 0}) == 300
    assert s.next_live_delay(True, {"mflow1": 0.3}) == 1
    assert s.next_live_delay(True, {"mflow1": 0.0, "mregstatus": 20}) == 1
    assert s.next_live_delay(True, {}) == 300


def test_repair_after_three_hours():
    start = datetime(2030, 1, 1, tzinfo=UTC)
    assert not s.needs_repair(None, start)
    assert not s.needs_repair(start, start + timedelta(hours=2, minutes=59))
    assert s.needs_repair(start, start + timedelta(hours=3))


def test_history_due():
    assert s.history_due(None, 10.0)
    assert not s.history_due(10.0, 3609.0)
    assert s.history_due(10.0, 3610.0)
