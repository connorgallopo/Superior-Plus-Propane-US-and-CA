"""Consumption tracking, polling schedule and failure handling."""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

import pytest
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.util import dt as dt_util

from custom_components.superior_plus_propane import api
from custom_components.superior_plus_propane.const import DataQuality

from .conftest import US_TANK_ID, setup_entry, us_entry_v21, us_tank

if TYPE_CHECKING:
    from freezegun.api import FrozenDateTimeFactory
    from homeassistant.core import HomeAssistant

    from custom_components.superior_plus_propane.coordinator import (
        SuperiorPlusPropaneDataUpdateCoordinator,
    )

    from .conftest import FakeClient

FT3_PER_GAL = 36.39

pytestmark = pytest.mark.usefixtures("us_units")


async def start(
    hass: HomeAssistant, client: FakeClient, **tank: float
) -> SuperiorPlusPropaneDataUpdateCoordinator:
    client.tanks = [us_tank(**tank)]
    entry = us_entry_v21()
    await setup_entry(hass, entry)
    return entry.runtime_data.coordinator


async def poll(
    coordinator: SuperiorPlusPropaneDataUpdateCoordinator,
    client: FakeClient,
    **tank: object,
) -> None:
    client.tanks = [us_tank(**tank)]
    await coordinator.async_refresh()


async def test_drops_are_added_and_rate_uses_real_elapsed_time(
    hass: HomeAssistant, client: FakeClient, freezer: FrozenDateTimeFactory
) -> None:
    coordinator = await start(hass, client)
    freezer.tick(timedelta(hours=24))
    await poll(coordinator, client, volume=72.0, level=14.0)
    assert coordinator.consumption_total(US_TANK_ID) == pytest.approx(5 * FT3_PER_GAL)
    rate = coordinator.consumption_rate(US_TANK_ID, dt_util.utcnow())
    assert rate == pytest.approx(5 * FT3_PER_GAL / 24, rel=1e-3)
    # An overdue next drop lowers the rate instead of holding it.
    freezer.tick(timedelta(hours=48))
    assert coordinator.consumption_rate(US_TANK_ID, dt_util.utcnow()) < rate


async def test_gauge_noise_and_refills_are_not_consumption(
    hass: HomeAssistant, client: FakeClient
) -> None:
    coordinator = await start(hass, client, volume=72.0, level=14.0)
    await poll(coordinator, client, volume=74.0, level=15.0)
    await poll(coordinator, client, volume=72.0, level=14.0)
    assert coordinator.consumption_total(US_TANK_ID) == 0.0
    await poll(coordinator, client, volume=400.0, level=80.0)
    assert coordinator.data.status[US_TANK_ID].refill_detected
    assert coordinator.consumption_total(US_TANK_ID) == 0.0


async def test_inconsistent_reading_is_skipped(
    hass: HomeAssistant, client: FakeClient
) -> None:
    coordinator = await start(hass, client)
    await poll(coordinator, client, volume=10.0, level=50.0)
    assert (
        coordinator.data.status[US_TANK_ID].quality is DataQuality.INCONSISTENT_VALUES
    )
    assert coordinator.consumption_total(US_TANK_ID) == 0.0


async def test_smoothed_total_rises_steadily_and_never_passes_the_total(
    hass: HomeAssistant, client: FakeClient, freezer: FrozenDateTimeFactory
) -> None:
    coordinator = await start(hass, client, volume=200.0, level=40.0)
    values = []
    for day in range(1, 5):
        freezer.tick(timedelta(hours=24))
        await poll(coordinator, client, volume=200.0 - 5 * day, level=40.0 - day)
        for _ in range(24):
            total = coordinator.consumption_total(US_TANK_ID)
            values.append(coordinator.smoothed_total(US_TANK_ID, dt_util.utcnow()))
            assert values[-1] <= total
            freezer.tick(timedelta(minutes=59))
    assert values == sorted(values)


async def test_anomaly_threshold_scales_with_time(
    hass: HomeAssistant, client: FakeClient, freezer: FrozenDateTimeFactory
) -> None:
    coordinator = await start(hass, client, volume=400.0, level=80.0)
    freezer.tick(timedelta(hours=24))
    await poll(coordinator, client, volume=385.0, level=77.0)
    assert not coordinator.data.status[US_TANK_ID].consumption_anomaly
    freezer.tick(timedelta(hours=24))
    await poll(coordinator, client, volume=300.0, level=60.0)
    assert coordinator.data.status[US_TANK_ID].consumption_anomaly
    freezer.tick(timedelta(hours=1))
    await poll(coordinator, client, volume=295.0, level=59.0)
    assert not coordinator.data.status[US_TANK_ID].consumption_anomaly


async def test_fixed_thresholds_when_scaling_is_off(
    hass: HomeAssistant, client: FakeClient, freezer: FrozenDateTimeFactory
) -> None:
    coordinator = await start(hass, client)
    hass.config_entries.async_update_entry(
        coordinator.config_entry,
        options={**coordinator.config_entry.options, "adaptive_thresholds": False},
    )
    freezer.tick(timedelta(hours=24))
    await poll(coordinator, client, volume=47.0, level=9.0)
    assert coordinator.data.status[US_TANK_ID].consumption_anomaly


async def test_adaptive_polling_idles_between_daily_readings(
    hass: HomeAssistant, client: FakeClient, freezer: FrozenDateTimeFactory
) -> None:
    coordinator = await start(hass, client, reading=date(2026, 12, 1))  # type: ignore[arg-type]
    for day in range(2, 6):
        freezer.tick(timedelta(hours=24))
        await poll(coordinator, client, reading=date(2026, 12, day))
    assert coordinator.update_interval == timedelta(hours=7.2)


async def test_failed_poll_keeps_data_then_backs_off(
    hass: HomeAssistant, client: FakeClient, freezer: FrozenDateTimeFactory
) -> None:
    coordinator = await start(hass, client)
    # Hours after the last success, as after an adaptive sleep.
    freezer.tick(timedelta(hours=10))
    client.error = api.SuperiorPlusPropaneApiClientCommunicationError("boom")
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.update_interval == timedelta(minutes=5)
    freezer.tick(timedelta(hours=4, minutes=1))
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert coordinator.update_interval == timedelta(hours=1)
    client.error = None
    await coordinator.async_refresh()
    assert coordinator.last_update_success


async def test_maintenance_retries_hourly(
    hass: HomeAssistant, client: FakeClient
) -> None:
    coordinator = await start(hass, client)
    client.error = api.SuperiorPlusPropaneApiClientMaintenanceError("down")
    await coordinator.async_refresh()
    assert coordinator.update_interval == timedelta(hours=1)


async def test_empty_tank_list_does_not_keep_a_long_sleep(
    hass: HomeAssistant, client: FakeClient
) -> None:
    coordinator = await start(hass, client)
    coordinator.update_interval = timedelta(hours=19)
    client.tanks = []
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert coordinator.update_interval == timedelta(hours=1)


async def test_rejected_password_starts_reauth(
    hass: HomeAssistant, client: FakeClient
) -> None:
    coordinator = await start(hass, client)
    client.error = api.SuperiorPlusPropaneApiClientAuthenticationError("no")
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == [SOURCE_REAUTH]
