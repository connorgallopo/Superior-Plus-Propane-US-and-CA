"""Entities each region creates, their units and their values."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.superior_plus_propane.const import DOMAIN, DeliveryStatus
from custom_components.superior_plus_propane.data import OrderHistory

from .conftest import (
    CA_CUSTOMER,
    US_ADDRESS,
    US_TANK_ID,
    ca_entry,
    ca_tank,
    setup_entry,
    us_entry_v21,
    us_tank,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, State

    from .conftest import FakeClient


def state(hass: HomeAssistant, unique_id: str) -> State:
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id)
    assert entity_id is not None, unique_id
    found = hass.states.get(entity_id)
    assert found is not None
    return found


@pytest.mark.usefixtures("us_units")
async def test_us_tank_sensors(hass: HomeAssistant, client: FakeClient) -> None:
    client.tanks = [
        us_tank(
            delivery=DeliveryStatus.SCHEDULED, scheduled_delivery=date(2026, 12, 18)
        )
    ]
    entry = us_entry_v21()
    await setup_entry(hass, entry)
    prefix = f"{DOMAIN}_{US_TANK_ID}"

    level = state(hass, f"{prefix}_level")
    assert (level.state, level.name) == ("15.0", f"{US_ADDRESS} Level")
    assert state(hass, f"{prefix}_reading_date").state == "2026-12-03"
    assert state(hass, f"{prefix}_last_delivery").state == "2026-10-14"
    assert float(state(hass, f"{prefix}_price").state) == pytest.approx(3.099 / 36.39)
    assert state(hass, f"{prefix}_data_quality").state == "good"
    assert state(hass, f"{prefix}_delivery_status").state == "scheduled"
    assert state(hass, f"{prefix}_scheduled_delivery").state == "2026-12-18"
    total = state(hass, f"{prefix}_consumption_total")
    assert total.attributes["unit_of_measurement"] == "ft³"
    unique_ids = {
        e.unique_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    assert not any(uid.endswith("average_price") for uid in unique_ids)
    # The US portal has no fill forecast.
    assert not any(uid.endswith("fill_forecast") for uid in unique_ids)


@pytest.mark.usefixtures("metric_units")
async def test_ca_account_sensors(hass: HomeAssistant, client: FakeClient) -> None:
    client.tanks = [
        ca_tank(fill_forecast=date(2027, 1, 20)),
        ca_tank("4412", on_delivery_plan=False),
    ]
    client.orders = OrderHistory(total_volume=1500.0, total_cost=1800.6)
    await setup_entry(hass, ca_entry())
    prefix = f"{DOMAIN}_{CA_CUSTOMER}_4411"

    assert state(hass, f"{prefix}_level").name == "Cottage Level"
    reading = state(hass, f"{prefix}_reading_date")
    assert reading.attributes["device_class"] == "timestamp"
    assert state(hass, f"{prefix}_fill_forecast").state == "2027-01-20"
    total = state(hass, f"{prefix}_consumption_total")
    assert total.attributes["unit_of_measurement"] == "m³"
    per_litre = state(hass, f"{prefix}_average_price")
    assert float(per_litre.state) == pytest.approx(1.2004)
    assert per_litre.attributes["unit_of_measurement"] == "CAD/L"
    per_m3 = state(hass, f"{prefix}_average_price_m3")
    assert float(per_m3.state) == pytest.approx(1.2004 / 0.272297)
    assert per_m3.attributes["unit_of_measurement"] == "CAD/m³"
    registry = er.async_get(hass)
    assert registry.async_get_entity_id("sensor", DOMAIN, f"{prefix}_price") is None
    # Off the delivery plan, and the option to include those is off.
    assert (
        registry.async_get_entity_id(
            "sensor", DOMAIN, f"{DOMAIN}_{CA_CUSTOMER}_4412_level"
        )
        is None
    )


@pytest.mark.usefixtures("metric_units")
async def test_tank_added_later_gets_sensors(
    hass: HomeAssistant, client: FakeClient
) -> None:
    client.tanks = [ca_tank()]
    entry = ca_entry()
    await setup_entry(hass, entry)
    client.tanks = [ca_tank(), ca_tank("4413", name="Shed")]
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, f"{DOMAIN}_{CA_CUSTOMER}_4413_level").name == "Shed Level"


@pytest.mark.usefixtures("us_units")
async def test_sensors_go_unavailable_when_tank_disappears(
    hass: HomeAssistant, client: FakeClient
) -> None:
    client.tanks = [us_tank(), us_tank(tank_id="other", name="Other")]
    entry = us_entry_v21()
    await setup_entry(hass, entry)
    client.tanks = [us_tank()]
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert state(hass, f"{DOMAIN}_other_level").state == "unavailable"
