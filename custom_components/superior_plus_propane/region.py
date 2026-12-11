"""Region configuration for Superior Plus Propane."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class RegionConfig:
    """Configuration for a specific region."""

    region: str
    name: str
    manufacturer: str

    # Volume units (for tank capacity, current volume sensors)
    volume_unit: str

    # Energy units (for consumption tracking in the HA Energy Dashboard)
    energy_unit: str
    volume_to_energy_factor: float

    # Display units for sensors
    rate_display_unit: str
    rate_display_factor: float
    price_unit: str
    price_display_factor: float
    # Price per energy unit, for the Energy Dashboard's gas cost
    energy_price_unit: str

    # Thresholds and validation bounds (in native volume units)
    default_update_interval: int
    default_min_threshold: float
    default_max_threshold: float
    absolute_min_consumption: float
    tank_size_min: float
    tank_size_max: float

    # Retry configuration
    max_api_retries: int
    retry_delay_seconds: int
    retry_interval: int
    auth_settle_delay: int

    # The US portal shows a price on each tank row; the CA portal only has
    # an order history to average.
    price_source: Literal["tank", "orders"]
    # The CA portal reports when a reading was taken; the US portal only the day.
    reading_has_time: bool
    # The CA portal forecasts the next fill; the US portal does not.
    fill_forecast: bool


US_REGION_CONFIG = RegionConfig(
    region="us",
    name="United States",
    manufacturer="Superior Plus Propane",
    volume_unit="gal",
    energy_unit="ft³",
    volume_to_energy_factor=36.39,
    rate_display_unit="ft³/h",
    rate_display_factor=1.0,
    price_unit="USD/ft³",
    price_display_factor=1 / 36.39,
    energy_price_unit="USD/ft³",
    default_update_interval=3600,
    default_min_threshold=0.01,
    default_max_threshold=25.0,
    absolute_min_consumption=0.01,
    tank_size_min=20.0,
    tank_size_max=2000.0,
    max_api_retries=2,
    retry_delay_seconds=5,
    retry_interval=300,
    auth_settle_delay=0,
    price_source="tank",
    reading_has_time=False,
    fill_forecast=False,
)

CA_REGION_CONFIG = RegionConfig(
    region="ca",
    name="Canada",
    manufacturer="Superior Propane",
    volume_unit="L",
    energy_unit="m³",
    volume_to_energy_factor=0.272297,
    rate_display_unit="L/h",
    rate_display_factor=3.6724,
    price_unit="CAD/L",
    price_display_factor=1.0,
    energy_price_unit="CAD/m³",
    default_update_interval=7200,
    default_min_threshold=0.01,
    default_max_threshold=25.0,
    absolute_min_consumption=0.01,
    tank_size_min=18.0,
    tank_size_max=227125.0,
    max_api_retries=4,
    retry_delay_seconds=60,
    retry_interval=300,
    auth_settle_delay=8,
    price_source="orders",
    reading_has_time=True,
    fill_forecast=True,
)

REGION_CONFIGS: dict[str, RegionConfig] = {
    "us": US_REGION_CONFIG,
    "ca": CA_REGION_CONFIG,
}


def get_region_config(region: str) -> RegionConfig:
    """Get RegionConfig for a given region code."""
    config = REGION_CONFIGS.get(region)
    if config is None:
        msg = f"Unknown region: {region}"
        raise ValueError(msg)
    return config
