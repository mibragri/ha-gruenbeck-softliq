"""REST polling: data, hourly history, backoff, auth failure, error events."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
import logging
from unittest.mock import MagicMock, patch

from pytest_homeassistant_custom_component.common import (
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.gruenbeck_softliq.client import (
    AuthError,
    CloudConnectionError,
    CloudResponseError,
    DeviceError,
    LoginPageChangedError,
    TokenRejectedError,
    TokenSet,
)
from custom_components.gruenbeck_softliq.client.api import Api
from custom_components.gruenbeck_softliq.client.auth import Auth
from custom_components.gruenbeck_softliq.client.transport import Response, Transport
from custom_components.gruenbeck_softliq.const import DOMAIN, EVENT_ERROR
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.update_coordinator import UpdateFailed


async def test_setup_loads_data(hass, setup_integration, client):
    assert setup_integration.state is ConfigEntryState.LOADED
    data = setup_integration.runtime_data.data
    assert data.device.id == "dev-0001"
    assert data.parameters["pmode"] == 2
    assert data.water_history[-1].value == 140.0
    assert data.live_ok is False


async def test_history_only_hourly(hass, setup_integration, client):
    await setup_integration.runtime_data.async_refresh()
    assert client.calls.count("salt_history") == 1
    assert client.calls.count("device") == 2


async def test_unchanged_data_does_not_update_entities(hass, setup_integration, client):
    coordinator = setup_integration.runtime_data
    updates = []
    unsub = coordinator.async_add_listener(lambda: updates.append(1))
    await coordinator.async_refresh()
    coordinator._publish(replace(coordinator.data))
    assert updates == []
    client.params["pmode"] = 3
    await coordinator.async_refresh()
    assert updates == [1]
    unsub()


async def test_backoff_and_recovery(hass, setup_integration, client):
    coordinator = setup_integration.runtime_data
    client.error = CloudConnectionError("down")
    await coordinator.async_refresh()
    assert coordinator.update_interval == timedelta(seconds=60)
    await coordinator.async_refresh()
    assert coordinator.update_interval == timedelta(seconds=120)
    client.error = None
    await coordinator.async_refresh()
    assert coordinator.update_interval == timedelta(seconds=360)
    assert coordinator.last_update_success


async def test_login_page_changed_needs_reauth(hass, setup_integration, client):
    """A changed page or a lockout/captcha answer: no automatic password retries (R13)."""
    coordinator = setup_integration.runtime_data
    client.error = LoginPageChangedError("sign-in answer is not JSON")
    await coordinator.async_refresh()
    assert isinstance(coordinator.last_exception, ConfigEntryAuthFailed)
    assert coordinator.last_exception.translation_domain == DOMAIN
    assert coordinator.last_exception.translation_key == "login_blocked"
    assert any(
        flow["context"]["source"] == "reauth"
        for flow in hass.config_entries.flow.async_progress()
    )


async def test_persistent_401_starts_reauth_and_stops_polling(
    hass, freezer, setup_integration, client
):
    coordinator = setup_integration.runtime_data
    transport = MagicMock(spec=Transport)
    rejected = Response(401, {}, "")
    transport.request.side_effect = [
        rejected,
        Response(200, {}, '{"access_token":"new","expires_in":3600}'),
        rejected,
    ]
    tokens = TokenSet("old", "refresh", float("inf"), "/tenant")
    api = Api(transport, Auth(transport, "user", "password", tokens=tokens))

    with patch.object(client, "device", api.device):
        freezer.tick(timedelta(minutes=7))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert isinstance(coordinator.last_exception, ConfigEntryAuthFailed)
        assert isinstance(coordinator.last_exception.__cause__, TokenRejectedError)
        assert coordinator.last_exception.translation_domain == DOMAIN
        assert coordinator.last_exception.translation_key == "access_denied"
        assert any(
            flow["context"]["source"] == "reauth"
            and flow["context"]["entry_id"] == setup_integration.entry_id
            for flow in hass.config_entries.flow.async_progress()
        )

        # Beyond both the normal interval and the longest backoff.
        freezer.tick(timedelta(minutes=11))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert transport.request.await_count == 3


async def test_cloud_error_is_translated(hass, setup_integration, client):
    coordinator = setup_integration.runtime_data
    client.error = CloudConnectionError("GET /api/devices/dev-0001/: TimeoutError")
    await coordinator.async_refresh()
    error = coordinator.last_exception
    assert isinstance(error, UpdateFailed)
    assert (error.translation_domain, error.translation_key) == (DOMAIN, "cloud_error")
    assert "dev-0001" not in error.translation_placeholders["error"]


async def test_new_error_fires_event(hass, setup_integration, client):
    events = async_capture_events(hass, EVENT_ERROR)
    new = DeviceError(
        code=7,
        message="Salt low",
        description="Refill",
        type="warning",
        resolved=False,
        date=datetime(2030, 1, 1, tzinfo=UTC),
    )
    client.device_data = replace(client.device_data, errors=(new,), has_error=True)
    coordinator = setup_integration.runtime_data
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert len(events) == 1
    assert events[0].data["code"] == 7 and events[0].data["message"] == "Salt low"


async def test_history_error_keeps_device_available(
    hass, setup_integration, client, caplog
):
    caplog.set_level(logging.DEBUG, logger="custom_components.gruenbeck_softliq")
    coordinator = setup_integration.runtime_data
    before = coordinator.data.salt_history
    client.history_error = CloudResponseError(
        404, "GET /api/devices/<device>/measurements/salt returned 404"
    )
    for _ in range(2):  # two hourly attempts, one warning
        coordinator._history_fetched = None
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert coordinator.data.salt_history == before
    assert [r.levelno for r in caplog.records if "history" in r.getMessage()] == [
        logging.INFO
    ]
    salt_last_day = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, "dev-0001_salt_last_day"
    )
    assert hass.states.get(salt_last_day).state == "125.0"
    client.history_error = None
    coordinator._history_fetched = None
    await coordinator.async_refresh()
    assert client.calls.count("water_history") == 2
    assert any(
        r.levelno == logging.INFO
        and r.getMessage() == "Grünbeck history available again"
        for r in caplog.records
    )


async def test_new_firmware_version_reaches_the_device_registry(
    hass, setup_integration, client
):
    registry = dr.async_get(hass)
    [device] = dr.async_entries_for_config_entry(registry, setup_integration.entry_id)
    assert device.sw_version == client.device_data.software_version
    client.device_data = replace(
        client.device_data, software_version="99.1", hardware_version="hw-9"
    )
    await setup_integration.runtime_data.async_refresh()
    device = registry.async_get(device.id)
    assert (device.sw_version, device.hw_version) == ("99.1", "hw-9")


async def test_history_sign_in_failure_needs_reauth(hass, setup_integration, client):
    coordinator = setup_integration.runtime_data
    coordinator._history_fetched = None
    client.history_error = AuthError("rejected")
    await coordinator.async_refresh()
    assert isinstance(coordinator.last_exception, ConfigEntryAuthFailed)
    assert coordinator.last_exception.translation_key == "auth_failed"


async def test_errors_present_at_setup_fire_no_event(hass, entry, client):
    """Only errors that appear after setup are news; the ones already there are not fired again."""
    events = async_capture_events(hass, EVENT_ERROR)
    old = DeviceError(
        code=5,
        message="Old",
        description="",
        type="warning",
        resolved=False,
        date=datetime(2029, 1, 1, tzinfo=UTC),
    )
    client.device_data = replace(client.device_data, errors=(old,), has_error=True)
    entry.add_to_hass(hass)
    with patch(
        "custom_components.gruenbeck_softliq._create_client", return_value=client
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert events == []
    assert await hass.config_entries.async_unload(entry.entry_id)
