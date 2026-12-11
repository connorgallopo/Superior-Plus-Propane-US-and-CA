"""
Take over an account set up with the superior_propane custom integration.

That integration covers the Canadian portal with the same tank IDs and the
same consumption units (m³ of gas, litres in the tank). Its entity IDs are
reused, so long-term statistics and Energy Dashboard settings carry over.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import CONF_IMPORT_FROM, DOMAIN, LOGGER, OPTION_KEYS
from .coordinator import STORAGE_VERSION, storage_key
from .entity import tank_unique_id

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from .data import SuperiorPlusPropaneConfigEntry, Tank

FORK_DOMAIN = "superior_propane"
# One file for every entry up to its 2.1, then one per entry.
_FORK_STORAGE_KEY = "superior_propane_consumption"
# Its sensor keys, mapped to ours
_TANK_KEYS = {
    "level": "level",
    "current_volume": "volume",
    "last_reading": "reading_date",
    "last_delivery": "last_delivery",
    "days_since_delivery": "days_since_delivery",
    "delivery_date": "scheduled_delivery",
    "next_fill": "fill_forecast",
    "consumption_total": "consumption_total",
    "consumption_rate": "consumption_rate",
    "data_quality": "data_quality",
}
# It gave every tank a copy of the account's prices; ours are on the first tank.
_ACCOUNT_KEYS = {
    "average_price_liter": "average_price",
    "average_price_m3": "average_price_m3",
}


def importable_entries(hass: HomeAssistant) -> list[ConfigEntry]:
    """Entries of the other integration that hold credentials."""
    return [
        entry
        for entry in hass.config_entries.async_entries(FORK_DOMAIN)
        if CONF_USERNAME in entry.data and CONF_PASSWORD in entry.data
    ]


def imported_options(source: ConfigEntry) -> dict[str, Any]:
    """Return the settings the other integration kept, under our keys."""
    return {
        key: value
        for key in OPTION_KEYS
        if (value := source.options.get(key, source.data.get(key))) is not None
    }


async def async_copy_storage(
    hass: HomeAssistant, entry: SuperiorPlusPropaneConfigEntry
) -> None:
    """Seed this entry's consumption state from the other integration's."""
    own = Store[dict[str, Any]](hass, STORAGE_VERSION, storage_key(entry.entry_id))
    if await own.async_load() is not None:
        return
    source_id = entry.data[CONF_IMPORT_FROM]
    old = (
        await Store[dict[str, Any]](
            hass, STORAGE_VERSION, f"{_FORK_STORAGE_KEY}_{source_id}"
        ).async_load()
        or await Store[dict[str, Any]](
            hass, STORAGE_VERSION, _FORK_STORAGE_KEY
        ).async_load()
    )
    if not old:
        return

    since = {
        tank_id: when.timestamp()
        for tank_id, change in (old.get("last_change") or {}).items()
        if (when := dt_util.parse_datetime(str(change.get("time", ""))))
    }
    await own.async_save(
        {
            "consumption_totals": old.get("consumption_totals", {}),
            "previous_readings": old.get("previous_readings", {}),
            "previous_reading_times": since,
            "reading_appearances": old.get("reading_detections", {}),
            "last_poll": old.get("last_poll"),
        }
    )
    LOGGER.info("Imported consumption totals from %s", FORK_DOMAIN)


async def async_take_over(
    hass: HomeAssistant, entry: SuperiorPlusPropaneConfigEntry, tanks: dict[str, Tank]
) -> None:
    """
    Remove the other integration's entry and reuse its entity IDs.

    Runs after the first successful poll, when the tanks are known, and
    before the sensor platform registers its entities.
    """
    source_id = entry.data[CONF_IMPORT_FROM]
    entities = er.async_get(hass)
    devices = dr.async_get(hass)
    old_entities = {
        old.unique_id: old
        for old in er.async_entries_for_config_entry(entities, source_id)
    }
    old_devices = {
        identifier: device
        for device in dr.async_entries_for_config_entry(devices, source_id)
        for domain, identifier in device.identifiers
        if domain == FORK_DOMAIN
    }
    if hass.config_entries.async_get_entry(source_id):
        # Frees the entity IDs; its own storage is gone after this, which is
        # why async_copy_storage ran first.
        await hass.config_entries.async_remove(source_id)

    first = next(iter(tanks.values()), None)
    for tank in tanks.values():
        keys = _TANK_KEYS | (_ACCOUNT_KEYS if tank is first else {})
        # It wrote "Unknown" (2.4) or None (2.1) for a missing customer number.
        customers = (
            [tank.customer_number] if tank.customer_number else ["Unknown", "None"]
        )
        for old_key, key in keys.items():
            old = next(
                (
                    found
                    for customer in customers
                    if (
                        found := old_entities.get(
                            f"{FORK_DOMAIN}_{customer}_{tank.tank_id}_{old_key}"
                        )
                    )
                ),
                None,
            )
            if old is None:
                continue
            new = entities.async_get_or_create(
                old.domain,
                DOMAIN,
                tank_unique_id(tank, key),
                config_entry=entry,
                suggested_object_id=old.entity_id.split(".", 1)[1],
                disabled_by=old.disabled_by,
                hidden_by=old.hidden_by,
            )
            entities.async_update_entity(
                new.entity_id, name=old.name, icon=old.icon, area_id=old.area_id
            )
        if old_device := old_devices.get(f"tank_{tank.tank_id}"):
            device = devices.async_get_or_create(
                config_entry_id=entry.entry_id,
                identifiers={(DOMAIN, f"tank_{tank.tank_id}")},
            )
            devices.async_update_device(
                device.id,
                area_id=old_device.area_id,
                name_by_user=old_device.name_by_user,
            )

    data = dict(entry.data)
    data.pop(CONF_IMPORT_FROM)
    hass.config_entries.async_update_entry(entry, data=data)
