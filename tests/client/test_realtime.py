"""One live session against the fake cloud."""

import asyncio
import json
import time
import traceback

import pytest

from custom_components.gruenbeck_softliq.client.api import Api
from custom_components.gruenbeck_softliq.client.auth import Auth
from custom_components.gruenbeck_softliq.client.errors import (
    CloudConnectionError,
    CloudResponseError,
    LiveNoDataError,
    LiveStartError,
)
from custom_components.gruenbeck_softliq.client.realtime import (
    LiveSession,
    parse_frames,
)
from custom_components.gruenbeck_softliq.client.transport import Transport

RS = "\x1e"


def frame(payload):
    return json.dumps(payload) + RS


def test_parse_frames():
    text = (
        frame({"type": 6})
        + frame(
            {
                "type": 1,
                "target": "SendMessageToDevice",
                "arguments": [{"id": "S1", "mflow1": 0.4}],
            }
        )
        + frame(
            {
                "type": 1,
                "target": "SendMessageToDevice",
                "arguments": [{"id": "OTHER", "mflow1": 9}],
            }
        )
        + frame({"type": 1, "target": "Unknown", "arguments": [{"id": "S1", "x": 1}]})
        + "not json"
        + RS
    )
    assert parse_frames(text, "S1") == ({"mflow1": 0.4}, False)
    assert parse_frames(frame({"type": 7}), "S1") == ({}, True)


@pytest.fixture
def live(session, endpoints, state):
    transport = Transport(session, min_gap=0)
    api = Api(
        transport,
        Auth(transport, state.username, state.password, endpoints=endpoints),
        endpoints,
    )
    return LiveSession(session, transport, api, endpoints)


async def test_collect_returns_pushed_values(live, state):
    values = await live.collect("dev-0001", "SN0000TEST", 0.5)
    assert values == state.realtime
    assert ("POST", "/api/devices/dev-0001/realtime/leave") in state.calls


async def test_enter_500_is_reported_and_socket_closed(live, state):
    state.realtime_enter_status = 500
    with pytest.raises(CloudResponseError) as err:
        await live.collect("dev-0001", "SN0000TEST", 0.5)
    assert err.value.status == 500
    await asyncio.sleep(0.1)
    assert state.sockets == []
    assert ("POST", "/api/devices/dev-0001/realtime/leave") not in state.calls


async def test_no_values(live, state):
    state.push_live = False
    with pytest.raises(LiveNoDataError):
        await live.collect("dev-0001", "SN0000TEST", 0.3)


async def test_rejected_socket_does_not_leak_token(live, state):
    state.ws_reject = True
    with pytest.raises(CloudConnectionError) as err:
        await live.collect("dev-0001", "SN0000TEST", 0.3)
    assert "ws-token-fake" not in "".join(traceback.format_exception(err.value))


async def test_silent_server_is_bounded_by_budget(session, endpoints, state):
    transport = Transport(session, min_gap=0)
    api = Api(
        transport,
        Auth(transport, state.username, state.password, endpoints=endpoints),
        endpoints,
    )
    short = LiveSession(session, transport, api, endpoints, margin=0.5)
    state.ws_silent = True
    started = time.monotonic()
    with pytest.raises(CloudConnectionError):
        await short.collect("dev-0001", "SN0000TEST", 0.2)
    assert time.monotonic() - started < 3
    await asyncio.sleep(0.2)
    assert state.sockets == []


async def test_slow_setup_and_leave_keep_the_collected_values(
    session, endpoints, state
):
    """Only the setup counts against the margin: the full collection and a slow leave come on top."""
    transport = Transport(session, min_gap=0)
    api = Api(
        transport,
        Auth(transport, state.username, state.password, endpoints=endpoints),
        endpoints,
    )
    enter, leave = api.realtime_enter, api.realtime_leave

    async def slow_enter(device_id):
        await enter(device_id)  # the values are pushed here
        await asyncio.sleep(0.6)

    async def slow_leave(device_id):
        await asyncio.sleep(0.6)
        await leave(device_id)

    api.realtime_enter, api.realtime_leave = slow_enter, slow_leave
    live = LiveSession(session, transport, api, endpoints, margin=1.0)
    assert await live.collect("dev-0001", "SN0000TEST", 0.5) == state.realtime
    assert ("POST", "/api/devices/dev-0001/realtime/leave") in state.calls


async def test_setup_that_never_completes_fails_within_the_margin(
    session, endpoints, state
):
    transport = Transport(session, min_gap=0)
    api = Api(
        transport,
        Auth(transport, state.username, state.password, endpoints=endpoints),
        endpoints,
    )
    enter = api.realtime_enter

    async def hanging_enter(device_id):
        await enter(device_id)
        await asyncio.sleep(30)

    api.realtime_enter = hanging_enter
    live = LiveSession(session, transport, api, endpoints, margin=0.5)
    started = time.monotonic()
    with pytest.raises(CloudConnectionError, match="setup"):
        await live.collect("dev-0001", "SN0000TEST", 5)
    assert time.monotonic() - started < 2


async def _until_entered(state):
    while ("POST", "/api/devices/dev-0001/realtime/enter") not in state.calls:
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)


async def test_failing_leave_keeps_values_and_closes_socket(live, state, monkeypatch):
    async def leave(device_id):
        raise RuntimeError("Session is closed")

    monkeypatch.setattr(live._api, "realtime_leave", leave)
    values = await live.collect("dev-0001", "SN0000TEST", 0.3)
    assert values == state.realtime
    await asyncio.sleep(0.1)
    assert state.sockets == []


async def test_cancel_with_failing_leave_stays_cancelled(live, state, monkeypatch):
    async def leave(device_id):
        raise RuntimeError("Session is closed")

    monkeypatch.setattr(live._api, "realtime_leave", leave)
    task = asyncio.create_task(live.collect("dev-0001", "SN0000TEST", 5))
    await _until_entered(state)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.1)
    assert state.sockets == []


async def test_enter_500_is_a_live_start_error(live, state):
    state.realtime_enter_status = 503
    with pytest.raises(LiveStartError) as err:
        await live.collect("dev-0001", "SN0000TEST", 0.5)
    assert err.value.status == 503


def test_parse_frames_skips_non_objects():
    assert parse_frames(frame([1, 2]) + frame("text"), "S1") == ({}, False)


async def test_negotiate_without_connection_id(live, state):
    state.overrides["/client/negotiate"] = (200, '{"availableTransports": []}')
    with pytest.raises(CloudResponseError, match="without connectionId"):
        await live.collect("dev-0001", "SN0000TEST", 0.3)


async def test_values_and_close_in_the_handshake_message(live, state):
    """Frames that arrive with the handshake answer count; a close frame ends the session without waiting."""
    state.push_live = False
    pushed = {
        "type": 1,
        "target": "SendMessageToDevice",
        "arguments": [{"id": "SN0000TEST", "msaltrange": 42}],
    }
    state.handshake = "{}" + RS + frame(pushed) + frame({"type": 7})
    started = time.monotonic()
    assert await live.collect("dev-0001", "SN0000TEST", 5) == {"msaltrange": 42}
    assert time.monotonic() - started < 2
    assert ("POST", "/api/devices/dev-0001/realtime/leave") in state.calls


async def test_server_closing_the_channel_ends_the_session(live, state):
    state.close_after_enter = True
    started = time.monotonic()
    assert await live.collect("dev-0001", "SN0000TEST", 5) == state.realtime
    assert time.monotonic() - started < 2


async def test_channel_closed_during_handshake(live, state):
    state.close_after_handshake = True
    with pytest.raises(CloudConnectionError, match="closed during the handshake"):
        await live.collect("dev-0001", "SN0000TEST", 0.3)


async def test_no_handshake_answer(live, state, monkeypatch):
    monkeypatch.setattr(
        "custom_components.gruenbeck_softliq.client.realtime.HANDSHAKE_TIMEOUT_S", 0.2
    )
    state.ws_silent = True
    with pytest.raises(CloudConnectionError, match="no answer to the live handshake"):
        await live.collect("dev-0001", "SN0000TEST", 5)


@pytest.mark.parametrize(
    ("handshake", "message"),
    [
        ("not json" + RS, "unreadable live handshake answer"),
        ('{"error":"Hub not found"}' + RS, "live handshake refused"),
    ],
)
async def test_bad_handshake_answer(live, state, handshake, message):
    state.handshake = handshake
    with pytest.raises(CloudConnectionError, match=message):
        await live.collect("dev-0001", "SN0000TEST", 0.3)
    assert ("POST", "/api/devices/dev-0001/realtime/enter") not in state.calls


async def test_empty_handshake_answer_is_accepted(live, state):
    state.handshake = RS
    assert await live.collect("dev-0001", "SN0000TEST", 0.3) == state.realtime
