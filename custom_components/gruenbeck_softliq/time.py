"""Regeneration times per weekday (three slots each), for the fixed-times mode."""

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import GruenbeckConfigEntry
from .client.models import parse_hhmm
from .const import WEEKDAYS
from .coordinator import GruenbeckCoordinator
from .entity import GruenbeckEntity

# One write at a time: the cloud serializes requests anyway
PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GruenbeckConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the regeneration times the device has."""
    coordinator = entry.runtime_data
    async_add_entities(
        RegenerationTime(coordinator, day, slot)
        for day in WEEKDAYS
        for slot in (1, 2, 3)
        if f"preg{day}{slot}" in coordinator.data.parameters
    )


class RegenerationTime(GruenbeckEntity, TimeEntity):
    """One regeneration time of one weekday."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: GruenbeckCoordinator, day: str, slot: int) -> None:
        """Entity for slot 1 to 3 of one weekday."""
        super().__init__(coordinator, f"regeneration_time_{day}_{slot}")
        self._attr_translation_key = f"regeneration_time_{day}"
        self._attr_translation_placeholders = {"slot": str(slot)}
        self._param = f"preg{day}{slot}"

    @property
    def native_value(self) -> time | None:
        """Current time, None if not set."""
        return parse_hhmm(self.coordinator.data.parameters.get(self._param))

    async def async_set_value(self, value: time) -> None:
        """Write the time as HH:MM."""
        await self.coordinator.async_write({self._param: value.strftime("%H:%M")})
