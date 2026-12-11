"""Moving an account over from the superior_propane integration."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.superior_plus_propane.const import DOMAIN
from custom_components.superior_plus_propane.data import OrderHistory

from .conftest import CA_CUSTOMER, ca_tank, tank_device

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .conftest import FakeClient

OTHER = "superior_propane"
OTHER_ENTRY = "other_entry"
OUR_PREFIX = f"{DOMAIN}_{CA_CUSTOMER}_4411"

pytestmark = pytest.mark.usefixtures("metric_units")


def other_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=OTHER,
        entry_id=OTHER_ENTRY,
        title="Superior Propane (owner@example.ca)",
        unique_id="owner-example-ca",
        data={
            "username": "owner@example.ca",
            "password": "secret",
            "update_interval": 3600,
            "adaptive_polling": False,
            "include_unmonitored_tanks": True,
        },
    )


def other_storage(version: str) -> tuple[str, dict[str, Any]]:
    """Its 2.1 kept one shared file; 2.4 one per entry, with timing data."""
    data: dict[str, Any] = {
        "consumption_totals": {"4411": 50.0},
        "previous_readings": {"4411": 400.0},
    }
    if version == "2.1":
        key = OTHER + "_consumption"
    else:
        key = f"{OTHER}_consumption_{OTHER_ENTRY}"
        data["last_change"] = {"4411": {"time": "2026-12-01T10:00:00+00:00"}}
    return key, {"version": 1, "minor_version": 1, "key": key, "data": data}


async def import_account(hass: HomeAssistant) -> MockConfigEntry:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "import_account"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"import_from": OTHER_ENTRY}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    return result["result"]


@pytest.mark.parametrize("version", ["2.1", "2.4"])
async def test_import_carries_everything_over(
    hass: HomeAssistant,
    client: FakeClient,
    hass_storage: dict[str, Any],
    version: str,
) -> None:
    client.tanks = [ca_tank(), ca_tank("4412", on_delivery_plan=False)]
    client.orders = OrderHistory(total_volume=1000.0, total_cost=1200.0)
    source = other_entry()
    source.add_to_hass(hass)
    entities = er.async_get(hass)
    devices = dr.async_get(hass)
    basement = ar.async_get(hass).async_create("Basement")
    device = devices.async_get_or_create(
        config_entry_id=OTHER_ENTRY, identifiers={(OTHER, "tank_4411")}
    )
    devices.async_update_device(device.id, area_id=basement.id, name_by_user="Big tank")
    old = {
        key: entities.async_get_or_create(
            "sensor",
            OTHER,
            f"{OTHER}_{CA_CUSTOMER}_4411_{key}",
            suggested_object_id=f"cottage_{key}",
            config_entry=source,
        ).entity_id
        for key in (
            "level",
            "consumption_total",
            "last_reading",
            "average_price_m3",
            "delivery_date",
            "next_fill",
        )
    }
    entities.async_update_entity(old["level"], name="Propane left")
    key, data = other_storage(version)
    hass_storage[key] = data

    entry = await import_account(hass)

    assert entry.state is ConfigEntryState.LOADED
    assert hass.config_entries.async_get_entry(OTHER_ENTRY) is None
    assert entry.data == {
        "region": "ca",
        "username": "owner@example.ca",
        "password": "secret",
    }
    assert entry.options["adaptive_polling"] is False
    for their_key, our_key in (
        ("level", "level"),
        ("consumption_total", "consumption_total"),
        ("last_reading", "reading_date"),
        ("average_price_m3", "average_price_m3"),
        ("delivery_date", "scheduled_delivery"),
        ("next_fill", "fill_forecast"),
    ):
        assert (
            entities.async_get_entity_id("sensor", DOMAIN, f"{OUR_PREFIX}_{our_key}")
            == old[their_key]
        )
    assert entities.async_get(old["level"]).name == "Propane left"  # type: ignore[union-attr]
    total = hass.states.get(old["consumption_total"])
    assert total is not None
    assert (total.state, total.attributes["unit_of_measurement"]) == ("50.0", "m³")
    ours = tank_device(hass, "4411", entry.entry_id)
    assert ours is not None
    assert (ours.area_id, ours.name_by_user) == (basement.id, "Big tank")
    if version == "2.4":
        since = entry.runtime_data.coordinator._volume_since["4411"]
        assert since == datetime.fromisoformat("2026-12-01T10:00:00+00:00").timestamp()
    # Its option to include tanks off the delivery plan came along.
    assert entities.async_get_entity_id(
        "sensor", DOMAIN, f"{DOMAIN}_{CA_CUSTOMER}_4412_level"
    )

    assert await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED


async def test_no_import_offered_without_the_other_integration(
    hass: HomeAssistant,
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["step_id"] == "region"
