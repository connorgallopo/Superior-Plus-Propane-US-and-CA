"""Custom integration to integrate Superior Plus Propane with Home Assistant."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store

from .api import create_api_client
from .const import (
    CONF_IMPORT_FROM,
    CONF_INCLUDE_UNMONITORED,
    CONF_REGION,
    DOMAIN,
    LOGGER,
    OPTION_KEYS,
)
from .coordinator import (
    STORAGE_KEY,
    STORAGE_VERSION,
    SuperiorPlusPropaneDataUpdateCoordinator,
    storage_key,
)
from .data import SuperiorPlusPropaneData
from .fork_import import async_copy_storage, async_take_over
from .region import get_region_config

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.device_registry import DeviceEntry

    from .data import SuperiorPlusPropaneConfigEntry

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_migrate_entry(
    hass: HomeAssistant, entry: SuperiorPlusPropaneConfigEntry
) -> bool:
    """Bring entries from older versions up to 2.2."""
    if entry.version > 2:  # noqa: PLR2004
        return False
    if (entry.version, entry.minor_version) >= (2, 2):
        return True

    await _adopt_shared_storage(hass)
    data = dict(entry.data)
    if entry.version == 1:
        data.setdefault(CONF_REGION, "us")
        data.setdefault(CONF_INCLUDE_UNMONITORED, False)
    # Up to 2.1 the options flow wrote settings into data.
    options = {key: data.pop(key) for key in OPTION_KEYS if key in data}
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if data[CONF_REGION] == "us" and entity.unique_id.endswith("_average_price"):
            # 1.5 created an order-history price for US tanks, which the US
            # portal never filled.
            registry.async_remove(entity.entity_id)
        elif data[CONF_REGION] == "ca" and entity.unique_id.endswith(
            ("_consumption_total", "_consumption_smoothed")
        ):
            # These reported litres of liquid up to 1.5 and now report m³ of
            # gas. Moving the old entities aside takes their statistics along
            # (the recorder follows entity ID renames), so litres never mix
            # into the m³ series.
            registry.async_update_entity(
                entity.entity_id,
                new_entity_id=f"{entity.entity_id}_litres",
                new_unique_id=f"{entity.unique_id}_litres",
            )
    hass.config_entries.async_update_entry(
        entry,
        data=data,
        options={**options, **entry.options},
        version=2,
        minor_version=2,
    )
    LOGGER.debug("Migrated config entry %s to 2.2", entry.entry_id)
    return True


async def _adopt_shared_storage(hass: HomeAssistant) -> None:
    """
    Hand the consumption file of 1.3 and earlier to entries without their own.

    Those releases kept one file for all entries; 1.4 moved to a file per
    entry without carrying it over. Entries created since then already have
    their own totals, and adding the old ones would show up as usage.
    """
    shared = Store[dict](hass, STORAGE_VERSION, STORAGE_KEY)
    if (stored := await shared.async_load()) is None:
        return
    for entry in hass.config_entries.async_entries(DOMAIN):
        own = Store[dict](hass, STORAGE_VERSION, storage_key(entry.entry_id))
        if await own.async_load() is None:
            LOGGER.info("Adopting pre-1.4 consumption totals for %s", entry.title)
            await own.async_save(stored)
    await shared.async_remove()


async def async_setup_entry(
    hass: HomeAssistant, entry: SuperiorPlusPropaneConfigEntry
) -> bool:
    """Set up a mySuperior account."""
    region = entry.data[CONF_REGION]
    region_config = get_region_config(region)
    client = create_api_client(
        region,
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
        partial(async_create_clientsession, hass, auto_cleanup=False),
        region_config,
    )
    entry.async_on_unload(client.close)

    coordinator = SuperiorPlusPropaneDataUpdateCoordinator(
        hass, entry, client, region_config
    )
    entry.runtime_data = SuperiorPlusPropaneData(
        client=client, coordinator=coordinator, region_config=region_config
    )
    if CONF_IMPORT_FROM in entry.data:
        await async_copy_storage(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    if CONF_IMPORT_FROM in entry.data:
        await async_take_over(hass, entry, coordinator.data.tanks)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: SuperiorPlusPropaneConfigEntry
) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant,  # noqa: ARG001
    entry: SuperiorPlusPropaneConfigEntry,
    device: DeviceEntry,
) -> bool:
    """Allow deleting a tank that is gone from the account or excluded."""
    tanks = entry.runtime_data.coordinator.data.tanks
    include_unmonitored = entry.options.get(CONF_INCLUDE_UNMONITORED, False)
    return not any(
        domain == DOMAIN
        and (tank := tanks.get(identifier.removeprefix("tank_"))) is not None
        and (include_unmonitored or tank.on_delivery_plan)
        for domain, identifier in device.identifiers
    )


async def async_remove_entry(
    hass: HomeAssistant, entry: SuperiorPlusPropaneConfigEntry
) -> None:
    """Delete the consumption history of a removed account."""
    await Store(hass, STORAGE_VERSION, storage_key(entry.entry_id)).async_remove()
