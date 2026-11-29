"""Diagnostics download."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from homeassistant.config_entries import ConfigEntryState

from custom_components.superior_plus_propane import api
from custom_components.superior_plus_propane.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import setup_entry, us_entry_v21, us_tank

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .conftest import FakeClient

pytestmark = pytest.mark.usefixtures("us_units")

PERSONAL = ("owner@example.com", "secret", "Maple", "maple")


async def test_personal_details_are_removed(
    hass: HomeAssistant, client: FakeClient
) -> None:
    client.tanks = [us_tank()]
    entry = us_entry_v21()
    await setup_entry(hass, entry)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    dumped = json.dumps(diagnostics, default=str)
    assert not [text for text in PERSONAL if text in dumped]
    assert diagnostics["tanks"]["tank_1"]["level"] == 15.0
    assert "tank_1" in diagnostics["coordinator"]["previous_readings"]


async def test_available_while_setup_fails(
    hass: HomeAssistant, client: FakeClient
) -> None:
    client.error = api.SuperiorPlusPropaneApiClientCommunicationError("portal down")
    entry = us_entry_v21()
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["tanks"] == {}
    assert "portal down" in diagnostics["last_error"]
