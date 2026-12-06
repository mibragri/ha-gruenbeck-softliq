"""Live sessions: first run, fault handling, repair after 3 h, active repetition, REST timer unaffected."""
from datetime import timedelta

from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.gruenbeck_softliq.client import CloudResponseError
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


async def test_repair_issue_after_three_hours_and_cleared(hass, freezer, setup_integration, client):
    issue_id = f"live_fault_{setup_integration.entry_id}"
    client.live_error = CloudResponseError(500, "enter returned 500")
    await advance(hass, freezer, 11)
    for _ in range(12):  # 12 x 15 min = 3 h
        await advance(hass, freezer, 900)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    client.live_error = None
    await advance(hass, freezer, 900)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert setup_integration.runtime_data.data.live_ok


async def test_active_flow_repeats_immediately(hass, freezer, setup_integration, client):
    client.realtime["mflow1"] = 0.6
    await advance(hass, freezer, 11)
    await advance(hass, freezer, 2)
    assert client.calls.count("live") == 2


async def test_live_does_not_delay_rest_polling(hass, freezer, setup_integration, client):
    # Polling only runs while something listens; no platforms exist yet, so listen from the test.
    unsub = setup_integration.runtime_data.async_add_listener(lambda: None)
    await advance(hass, freezer, 11)
    await advance(hass, freezer, 300)
    await advance(hass, freezer, 50)
    assert client.calls.count("device") == 2
    unsub()
