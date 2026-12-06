"""Start a regeneration."""

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import GruenbeckConfigEntry
from .entity import GruenbeckEntity

# One write at a time: the cloud serializes requests anyway
PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GruenbeckConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the regenerate button."""
    async_add_entities([RegenerateButton(entry.runtime_data, "regenerate")])


class RegenerateButton(GruenbeckEntity, ButtonEntity):
    """Starts a regeneration."""

    async def async_press(self) -> None:
        """Start a regeneration and follow it live."""
        await self.coordinator.async_regenerate()
