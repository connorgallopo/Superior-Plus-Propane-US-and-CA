"""Diagnostics for Superior Plus Propane."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME

from .data import PropaneData

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .data import SuperiorPlusPropaneConfigEntry

# The email is also the entry title and unique ID.
ENTRY_REDACT = {CONF_USERNAME, CONF_PASSWORD, "title", "unique_id"}
# US tank IDs are built from the street address, so they are replaced too.
TANK_REDACT = {"tank_id", "name", "address", "customer_number", "serial_number"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,  # noqa: ARG001
    entry: SuperiorPlusPropaneConfigEntry,
) -> dict[str, Any]:
    """Return diagnostics with credentials and addresses removed."""
    coordinator = entry.runtime_data.coordinator
    # Before the first successful poll, for example while setup keeps failing,
    # there is no data yet.
    data = coordinator.data or PropaneData(tanks={})
    # Stored state can still hold tanks the portal no longer lists.
    tank_ids = dict.fromkeys([*data.tanks, *coordinator.tracked_tank_ids()])
    aliases = {tank_id: f"tank_{n}" for n, tank_id in enumerate(tank_ids, 1)}

    return {
        "entry": async_redact_data(entry.as_dict(), ENTRY_REDACT),
        "tanks": {
            aliases[tank_id]: {
                **async_redact_data(asdict(tank), TANK_REDACT),
                "status": asdict(data.status[tank_id]),
            }
            for tank_id, tank in data.tanks.items()
        },
        "orders": asdict(data.orders) if data.orders else None,
        "last_error": str(coordinator.last_exception)
        if coordinator.last_exception
        else None,
        "coordinator": _rename_keys(coordinator.diagnostics(), aliases),
    }


def _rename_keys(value: Any, aliases: dict[str, str]) -> Any:
    """Replace tank IDs used as dict keys."""
    if isinstance(value, dict):
        return {
            aliases.get(key, key): _rename_keys(item, aliases)
            for key, item in value.items()
        }
    return value
