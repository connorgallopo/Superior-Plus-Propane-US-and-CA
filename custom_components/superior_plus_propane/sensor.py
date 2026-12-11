"""Sensor platform for Superior Plus Propane."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import CONF_INCLUDE_UNMONITORED, DataQuality, DeliveryStatus
from .entity import SuperiorPlusPropaneEntity

if TYPE_CHECKING:
    from collections.abc import Callable

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
    from homeassistant.helpers.typing import StateType

    from .coordinator import SuperiorPlusPropaneDataUpdateCoordinator
    from .data import SuperiorPlusPropaneConfigEntry, Tank
    from .region import RegionConfig

# Sensors only read coordinator data, so state writes need no limit.
PARALLEL_UPDATES = 0

# How often sensors whose value depends on the clock are rewritten between polls
CLOCK_REFRESH = timedelta(minutes=15)

type SensorValue = StateType | date | datetime


@dataclass(frozen=True, kw_only=True)
class PropaneSensorDescription(SensorEntityDescription):
    """Describes a per-tank sensor."""

    value_fn: Callable[[SuperiorPlusPropaneDataUpdateCoordinator, Tank], SensorValue]
    follows_clock: bool = False


def _scaled(value: float | None, factor: float) -> float | None:
    return None if value is None else value * factor


def _days_since(day: date | None) -> int | None:
    return None if day is None else (dt_util.now().date() - day).days


def _tank_sensors(rc: RegionConfig) -> list[PropaneSensorDescription]:
    sensors = [
        PropaneSensorDescription(
            key="level",
            translation_key="level",
            native_unit_of_measurement=PERCENTAGE,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda _, tank: tank.level,
        ),
        PropaneSensorDescription(
            key="volume",
            translation_key="current_volume",
            native_unit_of_measurement=rc.volume_unit,
            device_class=SensorDeviceClass.VOLUME_STORAGE,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda _, tank: tank.volume,
        ),
        PropaneSensorDescription(
            key="capacity",
            translation_key="capacity",
            native_unit_of_measurement=rc.volume_unit,
            device_class=SensorDeviceClass.VOLUME_STORAGE,
            value_fn=lambda _, tank: tank.capacity,
        ),
        PropaneSensorDescription(
            key="reading_date",
            translation_key="reading_date",
            device_class=(
                SensorDeviceClass.TIMESTAMP
                if rc.reading_has_time
                else SensorDeviceClass.DATE
            ),
            value_fn=lambda _, tank: tank.reading,
        ),
        PropaneSensorDescription(
            key="last_delivery",
            translation_key="last_delivery",
            device_class=SensorDeviceClass.DATE,
            value_fn=lambda _, tank: tank.last_delivery,
        ),
        PropaneSensorDescription(
            key="days_since_delivery",
            translation_key="days_since_delivery",
            native_unit_of_measurement=UnitOfTime.DAYS,
            state_class=SensorStateClass.MEASUREMENT,
            follows_clock=True,
            value_fn=lambda _, tank: _days_since(tank.last_delivery),
        ),
        PropaneSensorDescription(
            key="delivery_status",
            translation_key="delivery_status",
            device_class=SensorDeviceClass.ENUM,
            options=[status.value for status in DeliveryStatus],
            value_fn=lambda _, tank: tank.delivery,
        ),
        PropaneSensorDescription(
            key="scheduled_delivery",
            translation_key="scheduled_delivery",
            device_class=SensorDeviceClass.DATE,
            value_fn=lambda _, tank: tank.scheduled_delivery,
        ),
        PropaneSensorDescription(
            key="consumption_total",
            translation_key="total_consumption",
            native_unit_of_measurement=rc.energy_unit,
            device_class=SensorDeviceClass.GAS,
            state_class=SensorStateClass.TOTAL_INCREASING,
            suggested_display_precision=2,
            value_fn=lambda coordinator, tank: coordinator.consumption_total(
                tank.tank_id
            ),
        ),
        PropaneSensorDescription(
            key="consumption_smoothed",
            translation_key="smoothed_consumption",
            native_unit_of_measurement=rc.energy_unit,
            device_class=SensorDeviceClass.GAS,
            state_class=SensorStateClass.TOTAL_INCREASING,
            suggested_display_precision=2,
            follows_clock=True,
            value_fn=lambda coordinator, tank: coordinator.smoothed_total(
                tank.tank_id, dt_util.utcnow()
            ),
        ),
        PropaneSensorDescription(
            key="consumption_rate",
            translation_key="consumption_rate",
            native_unit_of_measurement=rc.rate_display_unit,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=3,
            follows_clock=True,
            value_fn=lambda coordinator, tank: _scaled(
                coordinator.consumption_rate(tank.tank_id, dt_util.utcnow()),
                rc.rate_display_factor,
            ),
        ),
        PropaneSensorDescription(
            key="data_quality",
            translation_key="data_quality",
            device_class=SensorDeviceClass.ENUM,
            options=[quality.value for quality in DataQuality],
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=lambda coordinator, tank: (
                coordinator.data.status[tank.tank_id].quality
            ),
        ),
    ]
    if rc.fill_forecast:
        sensors.append(
            PropaneSensorDescription(
                key="fill_forecast",
                translation_key="fill_forecast",
                device_class=SensorDeviceClass.DATE,
                value_fn=lambda _, tank: tank.fill_forecast,
            )
        )
    if rc.price_source == "tank":
        sensors.append(
            PropaneSensorDescription(
                key="price",
                translation_key="price",
                native_unit_of_measurement=rc.price_unit,
                suggested_display_precision=4,
                value_fn=lambda _, tank: _scaled(
                    tank.price_per_unit, rc.price_display_factor
                ),
            )
        )
    return sensors


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001
    entry: SuperiorPlusPropaneConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sensors, and add them for tanks that appear on the account later."""
    coordinator = entry.runtime_data.coordinator
    region_config = coordinator.region_config
    descriptions = _tank_sensors(region_config)
    include_unmonitored = entry.options.get(CONF_INCLUDE_UNMONITORED, False)
    added: set[str] = set()

    @callback
    def add_new_tanks() -> None:
        new_tanks = [
            tank
            for tank_id, tank in coordinator.data.tanks.items()
            if tank_id not in added and (include_unmonitored or tank.on_delivery_plan)
        ]
        if not new_tanks:
            return
        entities: list[SensorEntity] = []
        if not added and region_config.price_source == "orders":
            first_tank = next(iter(coordinator.data.tanks.values()))
            entities.extend(
                AveragePriceSensor(coordinator, first_tank, desc)
                for desc in _account_prices(region_config)
            )
        for tank in new_tanks:
            added.add(tank.tank_id)
            entities.extend(
                (DataQualitySensor if desc.key == "data_quality" else TankSensor)(
                    coordinator, tank, desc
                )
                for desc in descriptions
            )
        async_add_entities(entities)

    add_new_tanks()
    entry.async_on_unload(coordinator.async_add_listener(add_new_tanks))


class TankSensor(SuperiorPlusPropaneEntity, SensorEntity):
    """A value read or derived from one tank."""

    entity_description: PropaneSensorDescription

    def __init__(
        self,
        coordinator: SuperiorPlusPropaneDataUpdateCoordinator,
        tank: Tank,
        description: PropaneSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, tank, description.key)
        self.entity_description = description

    async def async_added_to_hass(self) -> None:
        """Rewrite clock-dependent values between polls."""
        await super().async_added_to_hass()
        if self.entity_description.follows_clock:
            self.async_on_remove(
                async_track_time_interval(self.hass, self._clock_tick, CLOCK_REFRESH)
            )

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Keep the entity when its ID is renamed; the clock is not keyed on it."""
        super().async_entity_id_changed(old_entity_id)

    @callback
    def _clock_tick(self, _now: datetime) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> SensorValue:
        """Return the sensor value."""
        tank = self.tank
        if tank is None:
            return None
        return self.entity_description.value_fn(self.coordinator, tank)


class DataQualitySensor(TankSensor):
    """Data quality, with what the last reading revealed as attributes."""

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Flag a detected refill or an unusually large drop."""
        status = self.coordinator.data.status.get(self.tank_id)
        if status is None:
            return None
        return {
            "refill_detected": status.refill_detected,
            "consumption_anomaly": status.consumption_anomaly,
        }


@dataclass(frozen=True, kw_only=True)
class PriceDescription(SensorEntityDescription):
    """Describes an account-wide price; factor converts from price per volume."""

    factor: float


def _account_prices(rc: RegionConfig) -> list[PriceDescription]:
    return [
        PriceDescription(
            key="average_price",
            translation_key="average_price",
            native_unit_of_measurement=rc.price_unit,
            suggested_display_precision=4,
            factor=rc.price_display_factor,
        ),
        # The Energy Dashboard needs the price in the unit consumption is in.
        PriceDescription(
            key="average_price_m3",
            translation_key="average_price_energy",
            native_unit_of_measurement=rc.energy_price_unit,
            suggested_display_precision=4,
            factor=1 / rc.volume_to_energy_factor,
        ),
    ]


class AveragePriceSensor(SuperiorPlusPropaneEntity, SensorEntity):
    """Average price paid across the account's order history."""

    entity_description: PriceDescription

    def __init__(
        self,
        coordinator: SuperiorPlusPropaneDataUpdateCoordinator,
        tank: Tank,
        description: PriceDescription,
    ) -> None:
        """Attach to the account's first tank, which keeps its unique ID stable."""
        super().__init__(coordinator, tank, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        """The price covers the whole account, not just this tank."""
        return self.coordinator.last_update_success

    @property
    def native_value(self) -> float | None:
        """Return the average price."""
        orders = self.coordinator.data.orders
        return _scaled(
            orders.average_price if orders else None, self.entity_description.factor
        )
