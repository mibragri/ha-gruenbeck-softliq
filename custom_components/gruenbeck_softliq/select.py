"""Operating mode, weekday modes, regeneration mode, hardness unit."""

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import GruenbeckConfigEntry
from .const import HARDNESS_UNIT_OPTIONS, OPERATION_MODES, REGENERATION_MODES, WEEKDAYS
from .coordinator import GruenbeckCoordinator
from .entity import GruenbeckEntity

# One write at a time: the cloud serializes requests anyway
PARALLEL_UPDATES = 1

# (key, parameter, mapping, enabled by default)
SELECTS: tuple[tuple[str, str, dict[int, str], bool], ...] = (
    ("operation_mode", "pmode", OPERATION_MODES, True),
    *(
        (f"operation_mode_{day}", f"pmode{day}", OPERATION_MODES, False)
        for day in WEEKDAYS
    ),
    ("regeneration_mode", "pregmode", REGENERATION_MODES, True),
    ("hardness_unit", "phunit", HARDNESS_UNIT_OPTIONS, True),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GruenbeckConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the selects the device has."""
    coordinator = entry.runtime_data
    async_add_entities(
        ParameterSelect(coordinator, key, param, mapping, enabled)
        for key, param, mapping, enabled in SELECTS
        if param in coordinator.data.parameters
    )


class ParameterSelect(GruenbeckEntity, SelectEntity):
    """One parameter with a fixed set of values."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: GruenbeckCoordinator,
        key: str,
        param: str,
        mapping: dict[int, str],
        enabled: bool,
    ) -> None:
        """Map the parameter's raw values to options."""
        super().__init__(coordinator, key)
        self._param = param
        self._mapping = mapping
        self._reverse = {option: raw for raw, option in mapping.items()}
        self._attr_options = list(mapping.values())
        self._attr_entity_registry_enabled_default = enabled

    @property
    def current_option(self) -> str | None:
        """Option of the current raw value."""
        raw = self.coordinator.data.parameters.get(self._param)
        return self._mapping.get(raw) if isinstance(raw, int) else None

    async def async_select_option(self, option: str) -> None:
        """Write the raw value of the option."""
        await self.coordinator.async_write({self._param: self._reverse[option]})
