"""Setup, reauth and options flows."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType

from custom_components.superior_plus_propane import api
from custom_components.superior_plus_propane.const import DOMAIN

from .conftest import ca_tank, setup_entry, us_entry_v21, us_tank

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .conftest import FakeClient

CREDENTIALS = {"username": "owner@example.ca", "password": "secret"}


async def start_flow(hass: HomeAssistant, region: str) -> str:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["step_id"] == "region"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"region": region}
    )
    assert result["step_id"] == "credentials"
    return result["flow_id"]


async def test_creates_entry_with_credentials_only(
    hass: HomeAssistant, client: FakeClient
) -> None:
    client.tanks = [ca_tank()]
    flow_id = await start_flow(hass, "ca")
    result = await hass.config_entries.flow.async_configure(flow_id, CREDENTIALS)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"region": "ca", **CREDENTIALS}
    assert result["options"] == {}
    assert client.closed


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (api.SuperiorPlusPropaneApiClientAuthenticationError("x"), "invalid_auth"),
        (api.SuperiorPlusPropaneApiClientCommunicationError("x"), "cannot_connect"),
        (api.SuperiorPlusPropaneApiClientError("x"), "unknown"),
        (None, "no_tanks"),
    ],
)
async def test_login_problems_are_told_apart(
    hass: HomeAssistant, client: FakeClient, error: Exception | None, expected: str
) -> None:
    client.error = error
    flow_id = await start_flow(hass, "us")
    result = await hass.config_entries.flow.async_configure(flow_id, CREDENTIALS)
    assert result["errors"] == {"base": expected}


async def test_same_account_twice_is_refused(
    hass: HomeAssistant, client: FakeClient
) -> None:
    client.tanks = [us_tank()]
    us_entry_v21().add_to_hass(hass)
    flow_id = await start_flow(hass, "us")
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"username": "owner@example.com", "password": "x"}
    )
    assert result["reason"] == "already_configured"


@pytest.mark.usefixtures("us_units")
async def test_reauth_accepts_only_the_same_account(
    hass: HomeAssistant, client: FakeClient
) -> None:
    client.tanks = [us_tank()]
    entry = us_entry_v21()
    await setup_entry(hass, entry)

    async def reauth(username: str) -> dict:
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": SOURCE_REAUTH, "entry_id": entry.entry_id},
            data=entry.data,
        )
        return await hass.config_entries.flow.async_configure(
            result["flow_id"], {"username": username, "password": "new"}
        )

    assert (await reauth("someone@else.com"))["reason"] == "wrong_account"
    assert (await reauth("owner@example.com"))["reason"] == "reauth_successful"
    assert entry.data["password"] == "new"


@pytest.mark.usefixtures("us_units")
async def test_options_save_and_reload(hass: HomeAssistant, client: FakeClient) -> None:
    client.tanks = [us_tank()]
    entry = us_entry_v21()
    await setup_entry(hass, entry)
    before = entry.runtime_data.coordinator
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**entry.options, "adaptive_polling": False}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["adaptive_polling"] is False
    assert entry.runtime_data.coordinator is not before


@pytest.mark.usefixtures("us_units")
async def test_options_reject_inverted_fixed_limits(
    hass: HomeAssistant, client: FakeClient
) -> None:
    client.tanks = [us_tank()]
    entry = us_entry_v21()
    await setup_entry(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            **entry.options,
            "adaptive_thresholds": False,
            "min_consumption_threshold": 5,
            "max_consumption_threshold": 1,
        },
    )
    assert result["errors"] == {"base": "invalid_thresholds"}
