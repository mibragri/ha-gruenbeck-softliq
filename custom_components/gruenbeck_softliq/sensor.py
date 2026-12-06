"""Sensors: live values, REST values, daily history and diagnostics."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfMass,
    UnitOfTime,
    UnitOfVolume,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import GruenbeckConfigEntry
from .const import HARDNESS_UNITS, REGENERATION_STEPS
from .coordinator import GruenbeckCoordinator, SoftenerData
from .entity import GruenbeckEntity

# Entities only read the coordinator's data
PARALLEL_UPDATES = 0

STEP_OPTIONS = [*sorted(set(REGENERATION_STEPS.values())), "other"]


@dataclass(frozen=True, kw_only=True)
class GruenbeckSensorDescription(SensorEntityDescription):
    """Sensor description with value, unit and existence functions."""

    value_fn: Callable[[SoftenerData], Any]
    live: bool = False
    exists_fn: Callable[[SoftenerData], bool] = lambda _data: True
    unit_fn: Callable[[SoftenerData], str | None] | None = None
    attrs_fn: Callable[[SoftenerData], dict[str, Any]] | None = None


def _rt(key: str) -> Callable[[SoftenerData], Any]:
    return lambda data: data.realtime.get(key)


def _step(data: SoftenerData) -> str | None:
    raw = data.realtime.get("mregstatus")
    return None if raw is None else REGENERATION_STEPS.get(raw, "other")


def _aware(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=dt_util.get_default_time_zone())


def _hardness_unit(data: SoftenerData) -> str | None:
    return HARDNESS_UNITS.get(data.device.hardness_unit or 1)


def _last(history: str) -> Callable[[SoftenerData], Any]:
    return lambda data: (
        getattr(data, history)[-1].value if getattr(data, history) else None
    )


def _last_date(history: str) -> Callable[[SoftenerData], dict[str, Any]]:
    return lambda data: (
        {"date": getattr(data, history)[-1].day.isoformat()}
        if getattr(data, history)
        else {}
    )


SENSORS: tuple[GruenbeckSensorDescription, ...] = (
    GruenbeckSensorDescription(
        key="salt_range",
        live=True,
        value_fn=_rt("msaltrange"),
        native_unit_of_measurement=UnitOfTime.DAYS,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    GruenbeckSensorDescription(
        key="salt_consumption",
        live=True,
        value_fn=_rt("msaltusage"),
        native_unit_of_measurement=UnitOfMass.KILOGRAMS,
        device_class=SensorDeviceClass.WEIGHT,
        state_class=SensorStateClass.TOTAL_INCREASING,
    ),
    GruenbeckSensorDescription(
        key="remaining_capacity",
        live=True,
        value_fn=_rt("mresidcap1"),
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    GruenbeckSensorDescription(
        key="remaining_capacity_volume",
        live=True,
        value_fn=_rt("mrescapa1"),
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        device_class=SensorDeviceClass.VOLUME_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    GruenbeckSensorDescription(
        key="current_flow",
        live=True,
        value_fn=_rt("mflow1"),
        native_unit_of_measurement=UnitOfVolumeFlowRate.CUBIC_METERS_PER_HOUR,
        device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    GruenbeckSensorDescription(
        key="soft_water_total",
        live=True,
        value_fn=_rt("mcountwater1"),
        native_unit_of_measurement=UnitOfVolume.LITERS,
        device_class=SensorDeviceClass.WATER,
        state_class=SensorStateClass.TOTAL_INCREASING,
    ),
    GruenbeckSensorDescription(
        key="regeneration_counter",
        live=True,
        value_fn=_rt("mcountreg"),
        state_class=SensorStateClass.TOTAL_INCREASING,
    ),
    GruenbeckSensorDescription(
        key="regeneration_step",
        live=True,
        value_fn=_step,
        device_class=SensorDeviceClass.ENUM,
        options=STEP_OPTIONS,
    ),
    GruenbeckSensorDescription(
        key="regeneration_step_remaining",
        live=True,
        value_fn=_rt("mremregstep"),
        state_class=SensorStateClass.MEASUREMENT,
    ),
    GruenbeckSensorDescription(
        key="next_service",
        live=True,
        value_fn=_rt("mmaint"),
        native_unit_of_measurement=UnitOfTime.DAYS,
        device_class=SensorDeviceClass.DURATION,
    ),
    GruenbeckSensorDescription(
        key="next_regeneration",
        value_fn=lambda d: _aware(d.device.next_regeneration),
        device_class=SensorDeviceClass.TIMESTAMP,
        exists_fn=lambda d: d.device.next_regeneration is not None,
    ),
    GruenbeckSensorDescription(
        key="last_service",
        value_fn=lambda d: d.device.last_service,
        device_class=SensorDeviceClass.DATE,
        exists_fn=lambda d: d.device.last_service is not None,
    ),
    GruenbeckSensorDescription(
        key="raw_water_hardness",
        value_fn=lambda d: d.device.raw_water,
        unit_fn=_hardness_unit,
        state_class=SensorStateClass.MEASUREMENT,
        exists_fn=lambda d: d.device.raw_water is not None,
    ),
    GruenbeckSensorDescription(
        key="soft_water_hardness",
        value_fn=lambda d: d.device.soft_water,
        unit_fn=_hardness_unit,
        state_class=SensorStateClass.MEASUREMENT,
        exists_fn=lambda d: d.device.soft_water is not None,
    ),
    GruenbeckSensorDescription(
        key="water_last_day",
        value_fn=_last("water_history"),
        attrs_fn=_last_date("water_history"),
        native_unit_of_measurement=UnitOfVolume.LITERS,
        device_class=SensorDeviceClass.WATER,
        exists_fn=lambda d: bool(d.water_history),
    ),
    GruenbeckSensorDescription(
        key="salt_last_day",
        value_fn=_last("salt_history"),
        attrs_fn=_last_date("salt_history"),
        native_unit_of_measurement=UnitOfMass.GRAMS,
        device_class=SensorDeviceClass.WEIGHT,
        exists_fn=lambda d: bool(d.salt_history),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: GruenbeckConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors the data supports."""
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        GruenbeckSensor(coordinator, description)
        for description in SENSORS
        if description.exists_fn(coordinator.data)
    ]
    entities.append(LastLiveSensor(coordinator, "last_live"))
    async_add_entities(entities)


class GruenbeckSensor(GruenbeckEntity, SensorEntity):
    """Sensor driven by a description."""

    entity_description: GruenbeckSensorDescription

    def __init__(
        self, coordinator: GruenbeckCoordinator, description: GruenbeckSensorDescription
    ) -> None:
        """Use the description's key and live flag."""
        super().__init__(coordinator, description.key)
        self.entity_description = description
        self.live = description.live

    @property
    def native_value(self) -> Any:
        """Value from the description."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Unit from the data if it varies, else the fixed one."""
        if self.entity_description.unit_fn is not None:
            return self.entity_description.unit_fn(self.coordinator.data)
        return super().native_unit_of_measurement

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Extra attributes from the description."""
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data)


class LastLiveSensor(GruenbeckEntity, SensorEntity):
    """Time of the last live value; stays available so a hang is visible."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        """Available once data was fetched, also during a live fault."""
        return self.coordinator.data is not None

    @property
    def native_value(self) -> datetime | None:
        """Time of the last live value."""
        return self.coordinator.data.last_live
