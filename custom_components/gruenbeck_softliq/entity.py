"""Base class of all entities of one softener."""

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import GruenbeckCoordinator


class GruenbeckEntity(CoordinatorEntity[GruenbeckCoordinator]):
    """Base class of all entities of one softener."""

    _attr_has_entity_name = True
    live = False
    # Connection diagnostics stay available, so that a fault is visible.
    always_available = False

    def __init__(self, coordinator: GruenbeckCoordinator, key: str) -> None:
        """Name the entity by key and attach it to the softener's device."""
        super().__init__(coordinator)
        device = coordinator.data.device
        self._attr_unique_id = f"{device.id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.id)},
            name=device.name,
            manufacturer="Grünbeck",
            model=device.series,
            serial_number=device.serial,
            sw_version=device.software_version,
            hw_version=device.hardware_version,
        )

    @property
    def available(self) -> bool:
        """Diagnostics with always_available stay available; live entities are unavailable while live values fail."""
        if self.always_available:
            return True
        return super().available and (not self.live or self.coordinator.data.live_ok)
