"""Sensor and binary sensor states from the fixtures."""

from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import patch

from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.gruenbeck_softliq.client import (
    CloudConnectionError,
    CloudResponseError,
)
from custom_components.gruenbeck_softliq.const import DOMAIN
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.helpers import entity_registry as er


def state_of(hass, platform, key):
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"dev-0001_{key}"
    )
    assert entity_id, f"{platform}.{key} not registered"
    return hass.states.get(entity_id)


async def go_live(hass, freezer):
    freezer.tick(timedelta(seconds=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_live_sensors_wait_for_live_data(hass, freezer, setup_integration):
    assert state_of(hass, "sensor", "salt_range").state == STATE_UNAVAILABLE
    assert state_of(hass, "binary_sensor", "live_connection").state == "off"
    await go_live(hass, freezer)
    assert state_of(hass, "sensor", "salt_range").state == "60"
    assert state_of(hass, "sensor", "current_flow").state == "0.0"
    assert state_of(hass, "sensor", "soft_water_total").state == "12345"
    assert state_of(hass, "sensor", "regeneration_step").state == "inactive"
    assert state_of(hass, "binary_sensor", "live_connection").state == "on"
    assert state_of(hass, "sensor", "last_live").state != STATE_UNAVAILABLE


async def test_rest_sensors(hass, setup_integration):
    assert (
        state_of(hass, "sensor", "next_regeneration").state
        == "2030-01-02T02:04:00+00:00"
    )
    assert state_of(hass, "sensor", "last_service").state == "2029-06-01"
    raw = state_of(hass, "sensor", "raw_water_hardness")
    assert raw.state == "20.0" and raw.attributes["unit_of_measurement"] == "°dH"
    water = state_of(hass, "sensor", "water_last_day")
    assert water.state == "140.0" and water.attributes["date"] == "2029-12-31"
    assert state_of(hass, "sensor", "salt_last_day").state == "125.0"
    assert state_of(hass, "binary_sensor", "cloud_connection").state == "on"


async def test_error_sensor(hass, setup_integration):
    problem = state_of(hass, "binary_sensor", "has_error")
    assert problem.state == "off"
    assert problem.attributes["errors"] == []


async def test_live_and_cloud_failures_are_told_apart(
    hass, freezer, setup_integration, client
):
    await go_live(hass, freezer)
    assert state_of(hass, "sensor", "salt_range").state == "60"
    client.live_error = CloudResponseError(500, "x")
    freezer.tick(timedelta(seconds=900))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state_of(hass, "sensor", "salt_range").state == STATE_UNAVAILABLE
    assert state_of(hass, "binary_sensor", "live_connection").state == "off"
    assert state_of(hass, "sensor", "last_live").state != STATE_UNAVAILABLE
    assert state_of(hass, "binary_sensor", "cloud_connection").state == "on"
    client.error = CloudConnectionError("down")
    await setup_integration.runtime_data.async_refresh()
    await hass.async_block_till_done()
    cloud = state_of(hass, "binary_sensor", "cloud_connection")
    assert cloud.state == "off"


async def test_unlisted_regeneration_step_is_other(
    hass, freezer, setup_integration, client
):
    client.realtime["mregstatus"] = 99
    await go_live(hass, freezer)
    step = state_of(hass, "sensor", "regeneration_step")
    assert step.state == "other"
    assert (
        "other" in step.attributes["options"]
        and "unknown" not in step.attributes["options"]
    )


async def test_day_counts_are_durations(hass, freezer, setup_integration):
    await go_live(hass, freezer)
    for key in ("salt_range", "next_service"):
        state = state_of(hass, "sensor", key)
        assert state.attributes["device_class"] == "duration", key
        assert state.attributes["unit_of_measurement"] == "d", key


async def test_next_regeneration_without_offset_uses_home_assistant_time_zone(
    hass, entry, client
):
    await hass.config.async_set_time_zone("Europe/Berlin")
    client.device_data = replace(
        client.device_data, next_regeneration=datetime(2030, 1, 2, 2, 4)
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.gruenbeck_softliq._create_client", return_value=client
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert (
        state_of(hass, "sensor", "next_regeneration").state
        == "2030-01-02T01:04:00+00:00"
    )
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_history_sensors_exist_when_history_fails_at_setup(hass, entry, client):
    client.history_error = CloudConnectionError("timeout")
    entry.add_to_hass(hass)
    with patch(
        "custom_components.gruenbeck_softliq._create_client", return_value=client
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert state_of(hass, "sensor", "water_last_day").state == STATE_UNKNOWN
    assert state_of(hass, "sensor", "salt_last_day").state == STATE_UNKNOWN
    client.history_error = None
    coordinator = entry.runtime_data
    coordinator._history_fetched = None  # the next poll fetches the history again
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert state_of(hass, "sensor", "water_last_day").state == "140.0"
    assert state_of(hass, "sensor", "salt_last_day").state == "125.0"
    assert await hass.config_entries.async_unload(entry.entry_id)
