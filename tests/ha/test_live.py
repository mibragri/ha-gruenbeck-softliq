"""Live sessions: first run, fault handling, repair after 3 h, active repetition, REST timer unaffected."""

import asyncio
from datetime import timedelta
import logging
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.gruenbeck_softliq.client import (
    AuthError,
    CloudConnectionError,
    CloudResponseError,
    LiveStartError,
    LoginPageChangedError,
)
from custom_components.gruenbeck_softliq.const import DOMAIN
from homeassistant.helpers import issue_registry as ir


async def advance(hass, freezer, seconds):
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_first_live_session(hass, freezer, setup_integration, client):
    await advance(hass, freezer, 11)
    data = setup_integration.runtime_data.data
    assert data.live_ok and data.realtime["msaltrange"] == 60
    assert data.last_live is not None


async def test_fault_and_slower_retry(hass, freezer, setup_integration, client):
    client.live_error = CloudResponseError(500, "enter returned 500")
    await advance(hass, freezer, 11)
    data = setup_integration.runtime_data.data
    assert not data.live_ok and data.live_fault_since is not None
    await advance(hass, freezer, 301)
    assert client.calls.count("live") == 1
    await advance(hass, freezer, 600)
    assert client.calls.count("live") == 2


async def test_repair_issue_after_three_hours_and_cleared(
    hass, freezer, setup_integration, client
):
    issue_id = f"live_fault_{setup_integration.entry_id}"
    client.live_error = LiveStartError(500, "enter returned 500")
    await advance(hass, freezer, 11)
    for _ in range(12):  # 12 x 15 min = 3 h
        await advance(hass, freezer, 900)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    client.live_error = None
    await advance(hass, freezer, 900)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert setup_integration.runtime_data.data.live_ok


async def test_active_flow_repeats_immediately(
    hass, freezer, setup_integration, client
):
    client.realtime["mflow1"] = 0.6
    await advance(hass, freezer, 11)
    await advance(hass, freezer, 2)
    assert client.calls.count("live") == 2


async def test_live_does_not_delay_rest_polling(
    hass, freezer, setup_integration, client
):
    # Polling only runs while something listens; no platforms exist yet, so listen from the test.
    unsub = setup_integration.runtime_data.async_add_listener(lambda: None)
    await advance(hass, freezer, 11)
    await advance(hass, freezer, 300)
    await advance(hass, freezer, 50)
    assert client.calls.count("device") == 2
    unsub()


async def test_requested_session_does_not_overlap(
    hass, freezer, setup_integration, client
):
    client.live_gate = asyncio.Event()
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()  # session started, blocked on the gate
    assert client.calls.count("live") == 1
    setup_integration.runtime_data.request_live_soon()
    freezer.tick(timedelta(seconds=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert client.calls.count("live") == 1
    client.live_gate.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    await advance(hass, freezer, 2)
    assert client.calls.count("live") == 2


@pytest.mark.parametrize(
    "error",
    [AuthError("rejected"), LoginPageChangedError("sign-in answer is not JSON")],
)
async def test_auth_error_marks_live_down_and_stops(
    hass, freezer, setup_integration, client, error
):
    await advance(hass, freezer, 11)
    assert setup_integration.runtime_data.data.live_ok
    client.live_error = error
    with patch.object(setup_integration, "async_start_reauth") as reauth:
        await advance(hass, freezer, 301)
    reauth.assert_called_once()
    assert not setup_integration.runtime_data.data.live_ok
    assert setup_integration.runtime_data.data.realtime["msaltrange"] == 60
    await advance(hass, freezer, 900)
    assert client.calls.count("live") == 2


async def test_unexpected_error_is_logged_and_loop_continues(
    hass, freezer, setup_integration, client, caplog
):
    client.live_error = RuntimeError("boom")
    await advance(hass, freezer, 11)
    data = setup_integration.runtime_data.data
    assert not data.live_ok and data.live_fault_since is not None
    assert "Unexpected error in live session" in caplog.text
    await advance(hass, freezer, 900)
    assert client.calls.count("live") == 2


async def test_unload_during_live_session_stops_the_loop(
    hass, freezer, setup_integration, client, caplog
):
    """HA detaches the session before cancelling the task; the closed session then raises instead of the cancellation."""
    issue_id = f"live_fault_{setup_integration.entry_id}"
    coordinator = setup_integration.runtime_data
    client.live_gate = asyncio.Event()
    client.live_cancel_error = RuntimeError("Session is closed")
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()  # session started, blocked on the gate
    assert client.calls.count("live") == 1
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert coordinator._live_unsub is None
    await advance(hass, freezer, 1000)
    assert client.calls.count("live") == 1
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert "Live session failed" not in caplog.text


async def test_live_warning_masks_device_id_and_serial(
    hass, freezer, setup_integration, client, caplog
):
    client.live_error = CloudConnectionError(
        "handshake refused for dev-0001 / SN0000TEST"
    )
    await advance(hass, freezer, 11)
    assert "Live session failed" in caplog.text
    assert "dev-0001" not in caplog.text and "SN0000TEST" not in caplog.text


async def three_hours_of_live_failures(hass, freezer):
    await advance(hass, freezer, 11)
    for _ in range(13):  # 13 x 15 min > 3 h
        await advance(hass, freezer, 900)


async def test_network_failures_do_not_raise_repair(
    hass, freezer, setup_integration, client
):
    client.live_error = CloudConnectionError(
        "live connection failed: ClientConnectorError"
    )
    await three_hours_of_live_failures(hass, freezer)
    data = setup_integration.runtime_data.data
    assert not data.live_ok and data.live_fault_since is not None
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, f"live_fault_{setup_integration.entry_id}"
        )
        is None
    )


async def test_start_errors_while_rest_fails_do_not_raise_repair(
    hass, freezer, setup_integration, client
):
    client.error = CloudConnectionError("down")
    await setup_integration.runtime_data.async_refresh()
    assert not setup_integration.runtime_data.last_update_success
    client.live_error = LiveStartError(500, "enter returned 500")
    await three_hours_of_live_failures(hass, freezer)
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, f"live_fault_{setup_integration.entry_id}"
        )
        is None
    )


async def test_other_failure_restarts_the_repair_clock(
    hass, freezer, setup_integration, client
):
    issue_id = f"live_fault_{setup_integration.entry_id}"
    client.live_error = LiveStartError(500, "enter returned 500")
    await advance(hass, freezer, 11)
    for _ in range(8):  # 2 h of start errors
        await advance(hass, freezer, 900)
    client.live_error = CloudConnectionError("live connection failed: TimeoutError")
    await advance(hass, freezer, 900)
    client.live_error = LiveStartError(500, "enter returned 500")
    for _ in range(8):  # 2 h again: 4 h of fault, but not 3 h of start errors in a row
        await advance(hass, freezer, 900)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_request_just_before_session_end_is_kept(
    hass, freezer, setup_integration, client
):
    client.live_gate = asyncio.Event()
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()  # session started, blocked on the gate
    setup_integration.runtime_data.request_live_soon()  # its 1 s timer has not fired yet
    client.live_gate.set()
    await hass.async_block_till_done(wait_background_tasks=True)  # session ends first
    await advance(hass, freezer, 2)
    assert client.calls.count("live") == 2


async def test_unload_during_live_session_leaves_the_device(
    hass, freezer, setup_integration, client
):
    """realtime/leave must run while the entry's HTTP session is still attached."""
    client.live_gate = asyncio.Event()
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()  # session started, blocked on the gate
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert "leave" in client.calls
    assert "leave_skipped" not in client.calls


async def test_live_restarts_after_sign_in_stop_when_rest_recovers(
    hass, freezer, setup_integration, client
):
    coordinator = setup_integration.runtime_data
    client.live_error = LoginPageChangedError(
        "sign-in step answered unexpectedly (HTTP 200)"
    )
    with patch.object(setup_integration, "async_start_reauth"):
        await advance(hass, freezer, 11)
    assert client.calls.count("live") == 1
    await advance(hass, freezer, 900)
    assert client.calls.count("live") == 1  # stopped
    client.live_error = None
    await coordinator.async_refresh()
    await advance(hass, freezer, 11)
    assert client.calls.count("live") == 2
    assert coordinator.data.live_ok
    await coordinator.async_refresh()  # restarted only once
    await advance(hass, freezer, 11)
    assert client.calls.count("live") == 2


async def test_stale_flow_from_an_earlier_session_does_not_keep_repeating(
    hass, freezer, setup_integration, client
):
    """Only the session that just ended decides about a quick repeat, not values merged from before."""
    client.realtime["mflow1"] = 0.6
    await advance(hass, freezer, 11)
    del client.realtime["mflow1"]  # the next session reports no flow value at all
    await advance(hass, freezer, 2)
    assert client.calls.count("live") == 2
    assert (
        setup_integration.runtime_data.data.realtime["mflow1"] == 0.6
    )  # still shown from before
    await advance(hass, freezer, 2)
    assert client.calls.count("live") == 2


def records(caplog, text):
    return [r for r in caplog.records if text in r.getMessage()]


async def test_live_outage_is_logged_once_at_info(
    hass, freezer, setup_integration, client, caplog
):
    caplog.set_level(logging.DEBUG, logger="custom_components.gruenbeck_softliq")
    client.live_error = CloudConnectionError("live connection failed: TimeoutError")
    await advance(hass, freezer, 11)
    await advance(hass, freezer, 900)
    assert [r.levelno for r in records(caplog, "Live session failed")] == [logging.INFO]
    client.live_error = None
    await advance(hass, freezer, 900)
    assert [r.levelno for r in records(caplog, "Live connection works again")] == [
        logging.INFO
    ]


async def test_unexpected_live_error_traceback_only_once_per_fault(
    hass, freezer, setup_integration, client, caplog
):
    caplog.set_level(logging.DEBUG, logger="custom_components.gruenbeck_softliq")
    client.live_error = RuntimeError("boom")
    await advance(hass, freezer, 11)
    await advance(hass, freezer, 900)
    assert client.calls.count("live") == 2
    levels = [r.levelno for r in records(caplog, "Unexpected error in live session")]
    assert levels == [logging.ERROR, logging.DEBUG]
    assert records(caplog, "Unexpected error in live session")[0].exc_info is not None


async def test_unexpected_live_error_after_a_network_fault_keeps_its_traceback(
    hass, freezer, setup_integration, client, caplog
):
    caplog.set_level(logging.DEBUG, logger="custom_components.gruenbeck_softliq")
    client.live_error = CloudConnectionError("live connection failed: TimeoutError")
    await advance(hass, freezer, 11)
    client.live_error = KeyError("mflow1")
    await advance(hass, freezer, 900)
    await advance(hass, freezer, 900)
    logged = records(caplog, "Unexpected error in live session")
    assert [r.levelno for r in logged] == [logging.ERROR, logging.DEBUG]
    assert logged[0].exc_info is not None


async def test_unexpected_live_error_traceback_again_after_live_worked(
    hass, freezer, setup_integration, client, caplog
):
    client.live_error = RuntimeError("boom")
    await advance(hass, freezer, 11)
    client.live_error = None
    await advance(hass, freezer, 900)
    client.live_error = RuntimeError("boom")
    await advance(hass, freezer, 300)
    logged = records(caplog, "Unexpected error in live session")
    assert [r.levelno for r in logged] == [logging.ERROR, logging.ERROR]


def _raise_live_fault(hass, entry):
    ir.async_create_issue(
        hass,
        DOMAIN,
        f"live_fault_{entry.entry_id}",
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="live_fault",
        translation_placeholders={"name": "x"},
    )


async def test_repair_issue_removed_on_unload(hass, setup_integration):
    _raise_live_fault(hass, setup_integration)
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    assert (
        ir.async_get(hass).async_get_issue(
            DOMAIN, f"live_fault_{setup_integration.entry_id}"
        )
        is None
    )


async def test_repair_issue_removed_on_entry_removal(hass, entry):
    entry.add_to_hass(hass)
    _raise_live_fault(hass, entry)
    assert (await hass.config_entries.async_remove(entry.entry_id))[
        "require_restart"
    ] is False
    assert (
        ir.async_get(hass).async_get_issue(DOMAIN, f"live_fault_{entry.entry_id}")
        is None
    )


async def test_live_request_after_unload_is_ignored(
    hass, freezer, setup_integration, client
):
    coordinator = setup_integration.runtime_data
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    coordinator.request_live_soon()
    assert coordinator._live_unsub is None
    await advance(hass, freezer, 20)
    assert client.calls.count("live") == 0
