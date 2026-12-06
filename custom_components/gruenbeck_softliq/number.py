"""Raw and soft water hardness settings."""

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import GruenbeckConfigEntry
from .const import HARDNESS_UNITS
from .coordinator import GruenbeckCoordinator
from .entity import GruenbeckEntity

# One write at a time: the cloud serializes requests anyway
PARALLEL_UPDATES = 1

NUMBERS = (
    ("raw_water_hardness_setting", "prawhard"),
    ("soft_water_hardness_setting", "psetsoft"),
)
FRACTIONAL_UNITS = frozenset(
    {3, 4}
)  # °e and mol/m³ need a decimal place; °dH, °fH and ppm are whole numbers


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GruenbeckConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the hardness settings the device has."""
    coordinator = entry.runtime_data
    async_add_entities(
        HardnessNumber(coordinator, key, param)
        for key, param in NUMBERS
        if param in coordinator.data.parameters
    )


class HardnessNumber(GruenbeckEntity, NumberEntity):
    """The device rejects values it does not accept; the write then fails visibly."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_max_value = 1000  # ppm needs more than 100

    def __init__(self, coordinator: GruenbeckCoordinator, key: str, param: str) -> None:
        """Entity for one hardness parameter."""
        super().__init__(coordinator, key)
        self._param = param

    @property
    def native_value(self) -> float | None:
        """Current setting."""
        return self.coordinator.data.parameters.get(self._param)

    @property
    def _fractional(self) -> bool:
        return self.coordinator.data.parameters.get("phunit") in FRACTIONAL_UNITS

    @property
    def native_step(self) -> float:
        """0.1 for °e and mol/m³, else 1."""
        return 0.1 if self._fractional else 1

    @property
    def native_unit_of_measurement(self) -> str | None:
        """The device's hardness unit."""
        return HARDNESS_UNITS.get(self.coordinator.data.parameters.get("phunit") or 1)

    async def async_set_native_value(self, value: float) -> None:
        """Write the setting."""
        await self.coordinator.async_write(
            {self._param: round(value, 1) if self._fractional else round(value)}
        )
