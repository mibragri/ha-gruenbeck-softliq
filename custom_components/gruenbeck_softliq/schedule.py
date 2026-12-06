"""Timing rules of the integration. Pure functions, no Home Assistant imports."""

from datetime import datetime, timedelta
from typing import Any

REST_INTERVAL_S = 360
HISTORY_INTERVAL_S = 3600
LIVE_INTERVAL_S = 300
LIVE_FAULT_INTERVAL_S = 900
LIVE_ACTIVE_DELAY_S = 1
LIVE_FIRST_DELAY_S = 10
LIVE_DURATION_S = 60
REPAIR_AFTER = timedelta(hours=3)
BACKOFF_S = (60, 120, 300, 600)


def backoff_interval(failures: int) -> int:
    """REST polling interval after the given number of failures in a row."""
    if failures <= 0:
        return REST_INTERVAL_S
    return BACKOFF_S[min(failures, len(BACKOFF_S)) - 1]


def live_active(realtime: dict[str, Any]) -> bool:
    """Water is flowing or a regeneration is running."""
    flow, step = realtime.get("mflow1"), realtime.get("mregstatus")
    flowing = isinstance(flow, (int, float)) and not isinstance(flow, bool) and flow > 0
    regenerating = (
        isinstance(step, (int, float)) and not isinstance(step, bool) and step != 0
    )
    return flowing or regenerating


def next_live_delay(live_ok: bool, realtime: dict[str, Any]) -> int:
    """Seconds until the next live session."""
    if not live_ok:
        return LIVE_FAULT_INTERVAL_S
    return LIVE_ACTIVE_DELAY_S if live_active(realtime) else LIVE_INTERVAL_S


def needs_repair(fault_since: datetime | None, now: datetime) -> bool:
    """Whether the live fault has lasted long enough for a repair issue."""
    return fault_since is not None and now - fault_since >= REPAIR_AFTER


def history_due(last_fetch: float | None, now: float) -> bool:
    """Whether the hourly history is due."""
    return last_fetch is None or now - last_fetch >= HISTORY_INTERVAL_S
