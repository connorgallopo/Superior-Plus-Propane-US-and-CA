"""Shared fixtures: a scripted portal client and typical US and CA tanks."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_system import METRIC_SYSTEM, US_CUSTOMARY_SYSTEM

try:
    from pytest_homeassistant.common import MockConfigEntry
except ImportError:
    # The Home Assistant 2025.8 job predates pytest-homeassistant.
    from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.superior_plus_propane.const import DOMAIN
from custom_components.superior_plus_propane.data import OrderHistory, Tank

if TYPE_CHECKING:
    from collections.abc import Generator

    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.device_registry import DeviceEntry

US_ADDRESS = "12 Maple Lane Springfield, PA 19000"
US_TANK_ID = "12-maple-lane-springfield-pa-19000"
CA_CUSTOMER = "C-9"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components; pytest-homeassistant does this by itself."""


class FakeClient:
    """Stands in for a region client; tests set what the portal returns."""

    def __init__(self) -> None:
        self.tanks: list[Tank] = []
        self.orders: OrderHistory | None = None
        self.error: Exception | None = None
        self.closed = False

    async def async_get_tanks(self) -> list[Tank]:
        if self.error:
            raise self.error
        return list(self.tanks)

    async def async_get_order_history(self) -> OrderHistory | None:
        return self.orders

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def client() -> Generator[FakeClient]:
    """Patch both places that build a portal client."""
    fake = FakeClient()
    with (
        patch(
            "custom_components.superior_plus_propane.create_api_client",
            return_value=fake,
        ),
        patch(
            "custom_components.superior_plus_propane.config_flow.create_api_client",
            return_value=fake,
        ),
    ):
        yield fake


US_TANK = Tank(
    tank_id=US_TANK_ID,
    name=US_ADDRESS,
    address=US_ADDRESS,
    capacity=500.0,
    level=15.0,
    volume=77.0,
    reading=date(2026, 12, 3),
    last_delivery=date(2026, 10, 14),
    price_per_unit=3.099,
)


def us_tank(**changes: Any) -> Tank:
    """Return the US tank with some readings changed."""
    return replace(US_TANK, **changes)


def ca_tank(tank_id: str = "4411", **changes: Any) -> Tank:
    """Return a CA tank; 4411 is on a delivery plan."""
    return replace(
        Tank(
            tank_id=tank_id,
            name="Cottage",
            address="1 Lake Rd",
            customer_number=CA_CUSTOMER,
            serial_number="SN1",
            capacity=1000.0,
            level=40.0,
            volume=400.0,
            reading=datetime(
                2026, 12, 7, 4, 12, tzinfo=dt_util.get_default_time_zone()
            ),
            last_delivery=None,
        ),
        **changes,
    )


def us_entry_v21(entry_id: str = "us_entry") -> MockConfigEntry:
    """Return a US entry as 1.4 and 1.5 stored it, settings in data."""
    return MockConfigEntry(
        domain=DOMAIN,
        entry_id=entry_id,
        version=2,
        minor_version=1,
        unique_id="owner-example-com",
        title="Superior Plus Propane (owner@example.com)",
        data={
            "region": "us",
            "username": "owner@example.com",
            "password": "secret",
            "update_interval": 3600,
            "include_unmonitored_tanks": False,
            "adaptive_thresholds": True,
            "min_consumption_threshold": 0.01,
            "max_consumption_threshold": 25.0,
        },
    )


def ca_entry(**options: Any) -> MockConfigEntry:
    """Return a current CA entry."""
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=2,
        unique_id="owner-example-ca",
        title="owner@example.ca",
        data={"region": "ca", "username": "owner@example.ca", "password": "secret"},
        options=options,
    )


@pytest.fixture
def us_units(hass: HomeAssistant) -> None:
    """Run as a US install would."""
    hass.config.units = US_CUSTOMARY_SYSTEM


@pytest.fixture
def metric_units(hass: HomeAssistant) -> None:
    """Run as a Canadian install would."""
    hass.config.units = METRIC_SYSTEM


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Add an entry and set it up."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def tank_device(hass: HomeAssistant, tank_id: str, entry_id: str) -> DeviceEntry | None:
    """Find an entry's tank device on both the oldest and newest supported HA."""
    devices = dr.async_get(hass)
    identifier = (DOMAIN, f"tank_{tank_id}")
    # Added in 2026.10, which deprecated looking up by identifier alone.
    if hasattr(devices, "async_get_device_by_identifier"):
        return devices.async_get_device_by_identifier(identifier, entry_id)
    return devices.async_get_device(identifiers={identifier})
