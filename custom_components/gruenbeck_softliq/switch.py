"""Daylight saving time, buzzer, push and email notifications."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import GruenbeckConfigEntry
from .coordinator import GruenbeckCoordinator
from .entity import GruenbeckEntity

# One write at a time: the cloud serializes requests anyway
PARALLEL_UPDATES = 1

SWITCHES = (
    ("daylight_saving_time", "pdlstauto"),
    ("buzzer", "pbuzzer"),
    ("push_notifications", "pallowpushnotification"),
    ("email_notifications", "pallowemail"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GruenbeckConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the switches the device has."""
    coordinator = entry.runtime_data
    async_add_entities(
        ParameterSwitch(coordinator, key, param)
        for key, param in SWITCHES
        if param in coordinator.data.parameters
    )


class ParameterSwitch(GruenbeckEntity, SwitchEntity):
    """One on/off parameter."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: GruenbeckCoordinator, key: str, param: str) -> None:
        """Entity for one on/off parameter."""
        super().__init__(coordinator, key)
        self._param = param

    @property
    def is_on(self) -> bool | None:
        """Current state."""
        value = self.coordinator.data.parameters.get(self._param)
        return None if value is None else bool(value)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch on."""
        await self.coordinator.async_write({self._param: True})

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch off."""
        await self.coordinator.async_write({self._param: False})
