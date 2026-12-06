"""Writes are confirmed before the state changes; failures surface as errors."""

import asyncio
from datetime import timedelta
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.gruenbeck_softliq.client import (
    AuthError,
    CloudConnectionError,
    LoginPageChangedError,
    WriteError,
)
from custom_components.gruenbeck_softliq.const import DOMAIN
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er


def entity_id(hass, platform, key):
    found = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"dev-0001_{key}")
    assert found, f"{platform}.{key} not registered"
    return found


async def test_select_writes_and_shows_confirmed_value(hass, setup_integration, client):
    eid = entity_id(hass, "select", "operation_mode")
    assert hass.states.get(eid).state == "comfort"
    await hass.services.async_call(
        "select", "select_option", {"entity_id": eid, "option": "eco"}, blocking=True
    )
    assert client.written == [{"pmode": 1}]
    assert hass.states.get(eid).state == "eco"


async def test_write_during_a_poll_is_not_undone(hass, setup_integration, client):
    """A poll that read the parameters before a confirmed write must not show the old value again."""
    eid = entity_id(hass, "select", "operation_mode")
    coordinator = setup_integration.runtime_data
    read, go_on = asyncio.Event(), asyncio.Event()
    fetch = client.parameters

    async def parameters_then_wait(device_id):
        values = await fetch(device_id)
        if not read.is_set():  # only the poll waits, not the write's own refresh
            read.set()
            await go_on.wait()
        return values

    shown = []
    hass.bus.async_listen(
        "state_changed",
        lambda event: (
            shown.append(event.data["new_state"].state)
            if event.data["entity_id"] == eid
            else None
        ),
    )
    with patch.object(client, "parameters", parameters_then_wait):
        poll = hass.async_create_task(coordinator.async_refresh())
        await read.wait()
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": eid, "option": "eco"},
            blocking=True,
        )
        go_on.set()
        await poll
    await hass.async_block_till_done()
    assert coordinator.data.parameters["pmode"] == 1
    assert shown == ["eco"]


async def test_write_during_the_device_read_is_kept_against_stale_parameters(
    hass, setup_integration, client
):
    """A write confirmed while the poll reads the device; the poll's parameters still report the old value."""
    eid = entity_id(hass, "select", "operation_mode")
    coordinator = setup_integration.runtime_data
    reading, go_on = asyncio.Event(), asyncio.Event()
    fetch_device, old = client.device, dict(client.params)

    async def device_then_wait(device_id):
        value = await fetch_device(device_id)
        if not reading.is_set():
            reading.set()
            await go_on.wait()
        return value

    async def stale_parameters(device_id):
        return dict(old)

    with (
        patch.object(client, "device", device_then_wait),
        patch.object(client, "parameters", stale_parameters),
    ):
        poll = hass.async_create_task(coordinator.async_refresh())
        await reading.wait()
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": eid, "option": "eco"},
            blocking=True,
        )
        go_on.set()
        await poll
    assert coordinator.data.parameters["pmode"] == 1
    assert hass.states.get(eid).state == "eco"


@pytest.mark.parametrize(
    "error",
    [
        WriteError("the device reports pmode=1 instead of 3"),
        CloudConnectionError("timeout"),
    ],
)
async def test_failed_write_shows_the_real_value(
    hass, setup_integration, client, error
):
    """The device may have changed although the write was not confirmed: read it back."""
    eid = entity_id(hass, "select", "operation_mode")
    client.write_error = error
    client.params["pmode"] = 1
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": eid, "option": "power"},
            blocking=True,
        )
    await hass.async_block_till_done()
    assert hass.states.get(eid).state == "eco"


async def test_number_and_switch(hass, setup_integration, client):
    num = entity_id(hass, "number", "raw_water_hardness_setting")
    assert hass.states.get(num).attributes["unit_of_measurement"] == "°dH"
    # room for ppm; the device rejects what it does not accept
    assert hass.states.get(num).attributes["max"] == 1000
    await hass.services.async_call(
        "number", "set_value", {"entity_id": num, "value": 22}, blocking=True
    )
    sw = entity_id(hass, "switch", "push_notifications")
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": sw}, blocking=True
    )
    assert client.written == [{"prawhard": 22}, {"pallowpushnotification": False}]
    assert hass.states.get(sw).state == "off"


async def test_time_entity(hass, setup_integration, client):
    registry = er.async_get(hass)
    eid = entity_id(hass, "time", "regeneration_time_mo_1")
    registry.async_update_entity(eid, disabled_by=None)
    # The reload creates the client again; keep it the fake one (no network in tests).
    with patch(
        "custom_components.gruenbeck_softliq._create_client", return_value=client
    ):
        await hass.config_entries.async_reload(setup_integration.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get(eid).state == "02:00:00"
    await hass.services.async_call(
        "time", "set_value", {"entity_id": eid, "time": "03:30:00"}, blocking=True
    )
    assert client.written[-1] == {"pregmo1": "03:30"}


async def test_regenerate_button_triggers_live(
    hass, freezer, setup_integration, client
):
    eid = entity_id(hass, "button", "regenerate")
    await hass.services.async_call("button", "press", {"entity_id": eid}, blocking=True)
    assert "regenerate" in client.calls
    freezer.tick(timedelta(seconds=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert client.calls.count("live") == 1


async def test_write_with_blocked_sign_in_starts_reauth(
    hass, setup_integration, client
):
    eid = entity_id(hass, "select", "operation_mode")
    client.write_error = LoginPageChangedError("sign-in answer is not JSON")
    with (
        patch.object(setup_integration, "async_start_reauth") as reauth,
        pytest.raises(HomeAssistantError),
    ):
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": eid, "option": "eco"},
            blocking=True,
        )
    reauth.assert_called_once()


@pytest.mark.parametrize(("unit", "symbol"), [(4, "mol/m³"), (3, "°e")])
async def test_fractional_hardness_units_keep_one_decimal(
    hass, setup_integration, client, unit, symbol
):
    client.params["phunit"] = unit
    await setup_integration.runtime_data.async_refresh()
    await hass.async_block_till_done()
    num = entity_id(hass, "number", "raw_water_hardness_setting")
    state = hass.states.get(num)
    assert state.attributes["unit_of_measurement"] == symbol
    assert state.attributes["step"] == 0.1
    await hass.services.async_call(
        "number", "set_value", {"entity_id": num, "value": 3.57}, blocking=True
    )
    assert client.written[-1] == {"prawhard": 3.6}


async def test_whole_hardness_units_write_integers(hass, setup_integration, client):
    num = entity_id(hass, "number", "raw_water_hardness_setting")
    assert hass.states.get(num).attributes["step"] == 1
    await hass.services.async_call(
        "number", "set_value", {"entity_id": num, "value": 22.0}, blocking=True
    )
    assert client.written[-1] == {"prawhard": 22}
    assert isinstance(client.written[-1]["prawhard"], int)


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (WriteError("the device reports pmode=2 instead of 1"), "write_not_confirmed"),
        (CloudConnectionError("timeout"), "cloud_error"),
        (AuthError("rejected"), "sign_in_required"),
    ],
)
async def test_write_errors_are_translated(hass, setup_integration, client, error, key):
    eid = entity_id(hass, "select", "operation_mode")
    client.write_error = error
    with (
        patch.object(setup_integration, "async_start_reauth"),
        pytest.raises(HomeAssistantError) as raised,
    ):
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": eid, "option": "eco"},
            blocking=True,
        )
    assert (raised.value.translation_domain, raised.value.translation_key) == (
        DOMAIN,
        key,
    )


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (CloudConnectionError("timeout"), "cloud_error"),
        (AuthError("rejected"), "sign_in_required"),
    ],
)
async def test_regenerate_errors_are_translated(
    hass, setup_integration, client, error, key
):
    eid = entity_id(hass, "button", "regenerate")
    client.regenerate_error = error
    with (
        patch.object(setup_integration, "async_start_reauth") as reauth,
        pytest.raises(HomeAssistantError) as raised,
    ):
        await hass.services.async_call(
            "button", "press", {"entity_id": eid}, blocking=True
        )
    assert (raised.value.translation_domain, raised.value.translation_key) == (
        DOMAIN,
        key,
    )
    assert reauth.called is (key == "sign_in_required")


async def test_switch_turn_on(hass, setup_integration, client):
    sw = entity_id(hass, "switch", "buzzer")
    client.params["pbuzzer"] = False
    await setup_integration.runtime_data.async_refresh()
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": sw}, blocking=True
    )
    assert client.written[-1] == {"pbuzzer": True}
    assert hass.states.get(sw).state == "on"


async def test_select_with_unreadable_value_is_unknown(hass, setup_integration, client):
    eid = entity_id(hass, "select", "operation_mode")
    client.params["pmode"] = "2"  # not the raw integer the mapping knows
    await setup_integration.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(eid).state == "unknown"
