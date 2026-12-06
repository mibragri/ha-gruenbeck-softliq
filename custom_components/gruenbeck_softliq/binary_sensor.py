"""Error state and connection diagnostics."""

from typing import Any

# The package re-exports the class without declaring it (mypy attr-defined); its newer home
# binary_sensor.const is not known to exist in the minimum HA 2026.3.
from homeassistant.components.binary_sensor import (  # type: ignore[attr-defined]
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import GruenbeckConfigEntry
from .entity import GruenbeckEntity

# Entities only read the coordinator's data
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GruenbeckConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the error and connection binary sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            ErrorSensor(coordinator, "has_error"),
            CloudConnectionSensor(coordinator, "cloud_connection"),
            LiveConnectionSensor(coordinator, "live_connection"),
        ]
    )


class ErrorSensor(GruenbeckEntity, BinarySensorEntity):
    """On while the softener reports an error."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool:
        """Whether the softener reports an error."""
        return self.coordinator.data.device.has_error

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The unresolved errors."""
        return {
            "errors": [
                {
                    "code": e.code,
                    "message": e.message,
                    "description": e.description,
                    "type": e.type,
                    "date": e.date.isoformat() if e.date else None,
                }
                for e in self.coordinator.data.device.unresolved_errors
            ]
        }


class CloudConnectionSensor(GruenbeckEntity, BinarySensorEntity):
    """On while REST polling (including sign-in) succeeds. Always available."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        """Available once data was fetched, also while REST fails."""
        return self.coordinator.data is not None

    @property
    def is_on(self) -> bool:
        """Whether the last REST update succeeded."""
        return self.coordinator.last_update_success


class LiveConnectionSensor(GruenbeckEntity, BinarySensorEntity):
    """On while the last live session delivered values. Always available."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        """Available once data was fetched, also during a live fault."""
        return self.coordinator.data is not None

    @property
    def is_on(self) -> bool:
        """Whether the last live session delivered values."""
        return self.coordinator.data.live_ok
