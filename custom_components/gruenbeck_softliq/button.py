"""Start a regeneration."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import GruenbeckConfigEntry
from .entity import GruenbeckEntity

# One write at a time: the cloud serializes requests anyway
PARALLEL_UPDATES = 1


async def async_setup_entry(hass: HomeAssistant, entry: GruenbeckConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([RegenerateButton(entry.runtime_data, "regenerate")])


class RegenerateButton(GruenbeckEntity, ButtonEntity):
    async def async_press(self) -> None:
        await self.coordinator.async_regenerate()
