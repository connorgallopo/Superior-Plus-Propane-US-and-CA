"""Data types for Superior Plus Propane."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from datetime import date, datetime

    from homeassistant.config_entries import ConfigEntry

    from .api import SuperiorPropaneApiBase
    from .const import DataQuality, DeliveryStatus
    from .coordinator import SuperiorPlusPropaneDataUpdateCoordinator
    from .region import RegionConfig


type SuperiorPlusPropaneConfigEntry = ConfigEntry[SuperiorPlusPropaneData]


@dataclass
class SuperiorPlusPropaneData:
    """Runtime data for one config entry."""

    client: SuperiorPropaneApiBase
    coordinator: SuperiorPlusPropaneDataUpdateCoordinator
    region_config: RegionConfig


@dataclass(frozen=True, slots=True, kw_only=True)
class Tank:
    """One tank as reported by the portal, in the region's volume unit."""

    tank_id: str
    name: str
    address: str | None
    customer_number: str | None = None
    serial_number: str | None = None
    capacity: float | None
    level: float | None
    volume: float | None
    reading: date | datetime | None
    last_delivery: date | None
    price_per_unit: float | None = None
    on_delivery_plan: bool = True
    delivery: DeliveryStatus | None = None
    scheduled_delivery: date | None = None
    # Superior's estimate of when the tank needs filling, CA only
    fill_forecast: date | None = None


@dataclass(frozen=True, slots=True)
class OrderHistory:
    """Propane delivered and paid for over the account's order history."""

    total_volume: float
    total_cost: float

    @property
    def average_price(self) -> float | None:
        """Average price per unit of volume."""
        return self.total_cost / self.total_volume if self.total_volume else None


@dataclass(slots=True)
class TankStatus:
    """What the coordinator concluded about a tank's latest reading."""

    quality: DataQuality
    refill_detected: bool = False
    consumption_anomaly: bool = False


@dataclass(frozen=True, slots=True)
class PropaneData:
    """Coordinator data."""

    tanks: dict[str, Tank]
    status: dict[str, TankStatus] = field(default_factory=dict)
    orders: OrderHistory | None = None
