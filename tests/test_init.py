"""Entry setup, migration from earlier releases, unload and removal."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.superior_plus_propane import async_remove_config_entry_device
from custom_components.superior_plus_propane.const import DOMAIN

from .conftest import (
    CA_CUSTOMER,
    US_TANK_ID,
    ca_tank,
    setup_entry,
    tank_device,
    us_entry_v21,
    us_tank,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .conftest import FakeClient

SHARED_KEY = "superior_plus_propane_consumption"


def stored(key: str, data: dict[str, Any]) -> dict[str, Any]:
    return {"version": 1, "minor_version": 1, "key": key, "data": data}


@pytest.mark.usefixtures("us_units")
async def test_v21_entry_moves_settings_to_options(
    hass: HomeAssistant, client: FakeClient
) -> None:
    client.tanks = [us_tank()]
    entry = us_entry_v21()
    await setup_entry(hass, entry)
    assert (entry.version, entry.minor_version) == (2, 2)
    assert set(entry.data) == {"region", "username", "password"}
    assert entry.options["update_interval"] == 3600
    assert entry.options["max_consumption_threshold"] == 25.0


@pytest.mark.usefixtures("us_units")
async def test_v1_entry_gets_us_region(hass: HomeAssistant, client: FakeClient) -> None:
    client.tanks = [us_tank()]
    entry = us_entry_v21()
    entry.add_to_hass(hass)
    data = {k: v for k, v in entry.data.items() if k != "region"}
    hass.config_entries.async_update_entry(entry, data=data, version=1, minor_version=1)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.data["region"] == "us"


@pytest.mark.usefixtures("us_units")
async def test_upgrade_keeps_entity_ids_and_drops_dead_us_price(
    hass: HomeAssistant, client: FakeClient
) -> None:
    client.tanks = [us_tank()]
    entry = us_entry_v21()
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    level = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{DOMAIN}_{US_TANK_ID}_level",
        suggested_object_id="12_maple_lane_level",
        config_entry=entry,
    )
    dead_price = registry.async_get_or_create(
        "sensor", DOMAIN, f"{DOMAIN}_{US_TANK_ID}_average_price", config_entry=entry
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(level.entity_id).state == "15.0"
    assert registry.async_get(dead_price.entity_id) is None


@pytest.mark.usefixtures("metric_units")
async def test_ca_litre_consumption_entities_are_moved_aside(
    hass: HomeAssistant, client: FakeClient
) -> None:
    """Litres up to 1.5, m³ now: the old series keeps its own entity."""
    client.tanks = [ca_tank()]
    entry = us_entry_v21()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, data={**entry.data, "region": "ca"})
    registry = er.async_get(hass)
    unique_id = f"{DOMAIN}_{CA_CUSTOMER}_4411_consumption_total"
    old = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        unique_id,
        suggested_object_id="cottage_total_consumption",
        config_entry=entry,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    moved = registry.async_get(f"{old.entity_id}_litres")
    assert moved is not None
    assert moved.unique_id == f"{unique_id}_litres"
    assert registry.async_get_entity_id("sensor", DOMAIN, unique_id) == old.entity_id
    assert hass.states.get(old.entity_id).attributes["unit_of_measurement"] == "m³"


@pytest.mark.usefixtures("us_units")
async def test_upgrade_from_shared_storage_adopts_totals(
    hass: HomeAssistant, client: FakeClient, hass_storage: dict[str, Any]
) -> None:
    """1.3 and earlier kept one file for every entry."""
    hass_storage[SHARED_KEY] = stored(
        SHARED_KEY,
        {
            "consumption_totals": {US_TANK_ID: 1000.0},
            "previous_readings": {US_TANK_ID: 77.0},
        },
    )
    client.tanks = [us_tank()]
    entry = us_entry_v21()
    await setup_entry(hass, entry)
    assert entry.runtime_data.coordinator.consumption_total(US_TANK_ID) == 1000.0
    assert SHARED_KEY not in hass_storage


@pytest.mark.usefixtures("us_units")
async def test_entry_with_own_storage_ignores_shared_file(
    hass: HomeAssistant, client: FakeClient, hass_storage: dict[str, Any]
) -> None:
    """Adding the old totals now would show up as usage."""
    entry = us_entry_v21()
    own_key = f"{SHARED_KEY}_{entry.entry_id}"
    hass_storage[own_key] = stored(
        own_key, {"consumption_totals": {US_TANK_ID: 2500.0}}
    )
    hass_storage[SHARED_KEY] = stored(
        SHARED_KEY, {"consumption_totals": {US_TANK_ID: 1000.0}}
    )
    client.tanks = [us_tank()]
    await setup_entry(hass, entry)
    assert entry.runtime_data.coordinator.consumption_total(US_TANK_ID) == 2500.0
    assert SHARED_KEY not in hass_storage


@pytest.mark.usefixtures("us_units")
async def test_1_5_smoothing_state_is_converted(
    hass: HomeAssistant, client: FakeClient, hass_storage: dict[str, Any]
) -> None:
    entry = us_entry_v21()
    key = f"{SHARED_KEY}_{entry.entry_id}"
    hass_storage[key] = stored(
        key,
        {
            "consumption_totals": {US_TANK_ID: 2500.0},
            "previous_readings": {US_TANK_ID: 77.0},
            "smoothed_state": {
                US_TANK_ID: {
                    "time": 0.0,
                    "total_at_transition": 2500.0,
                    "rate_per_hour": 0.5,
                    "projection_cap": 36.39,
                }
            },
        },
    )
    client.tanks = [us_tank()]
    await setup_entry(hass, entry)
    ramp = entry.runtime_data.coordinator._ramps[US_TANK_ID]
    assert ramp["start"] == pytest.approx(2500.0 - 36.39)
    assert ramp["step"] == 36.39


@pytest.mark.usefixtures("us_units")
async def test_unload_and_remove(
    hass: HomeAssistant, client: FakeClient, hass_storage: dict[str, Any]
) -> None:
    client.tanks = [us_tank()]
    entry = us_entry_v21()
    await setup_entry(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert client.closed
    await hass.config_entries.async_remove(entry.entry_id)
    assert f"{SHARED_KEY}_{entry.entry_id}" not in hass_storage


@pytest.mark.usefixtures("us_units")
async def test_only_stale_tank_devices_can_be_deleted(
    hass: HomeAssistant, client: FakeClient
) -> None:
    client.tanks = [us_tank()]
    entry = us_entry_v21()
    await setup_entry(hass, entry)
    devices = dr.async_get(hass)
    current = tank_device(hass, US_TANK_ID, entry.entry_id)
    gone = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "tank_old-house")}
    )
    assert current is not None
    assert not await async_remove_config_entry_device(hass, entry, current)
    assert await async_remove_config_entry_device(hass, entry, gone)
