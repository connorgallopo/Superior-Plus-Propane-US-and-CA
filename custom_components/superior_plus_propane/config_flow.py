"""Config flow for Superior Plus Propane."""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from slugify import slugify

from .api import (
    SuperiorPlusPropaneApiClientAuthenticationError,
    SuperiorPlusPropaneApiClientCommunicationError,
    SuperiorPlusPropaneApiClientError,
    create_api_client,
)
from .const import (
    CONF_ADAPTIVE_POLLING,
    CONF_ADAPTIVE_THRESHOLDS,
    CONF_IMPORT_FROM,
    CONF_INCLUDE_UNMONITORED,
    CONF_MAX_THRESHOLD,
    CONF_MIN_THRESHOLD,
    CONF_REGION,
    CONF_UPDATE_INTERVAL,
    DOMAIN,
    LOGGER,
)
from .fork_import import importable_entries, imported_options
from .region import REGION_CONFIGS, get_region_config

if TYPE_CHECKING:
    from collections.abc import Mapping

    from homeassistant.config_entries import ConfigEntry

CREDENTIALS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): selector.TextSelector(
            selector.TextSelectorConfig(
                type=selector.TextSelectorType.EMAIL, autocomplete="username"
            )
        ),
        vol.Required(CONF_PASSWORD): selector.TextSelector(
            selector.TextSelectorConfig(
                type=selector.TextSelectorType.PASSWORD,
                autocomplete="current-password",
            )
        ),
    }
)


class SuperiorPlusPropaneFlowHandler(ConfigFlow, domain=DOMAIN):
    """Config flow for Superior Plus Propane."""

    VERSION = 2
    MINOR_VERSION = 2

    def __init__(self) -> None:
        """Initialize the flow."""
        self._region = "us"

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer to import an account from superior_propane when it has one."""
        if importable_entries(self.hass):
            return self.async_show_menu(
                step_id="user", menu_options=["import_account", "region"]
            )
        return await self.async_step_region(user_input)

    async def async_step_import_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Take over an account from the superior_propane integration."""
        sources = {entry.entry_id: entry for entry in importable_entries(self.hass)}
        errors: dict[str, str] = {}
        if user_input is not None:
            source = sources[user_input[CONF_IMPORT_FROM]]
            credentials = {
                CONF_USERNAME: source.data[CONF_USERNAME],
                CONF_PASSWORD: source.data[CONF_PASSWORD],
            }
            await self.async_set_unique_id(slugify(credentials[CONF_USERNAME]))
            self._abort_if_unique_id_configured()
            errors = await self._async_try_login("ca", credentials)
            if not errors:
                return self.async_create_entry(
                    title=credentials[CONF_USERNAME],
                    data={
                        CONF_REGION: "ca",
                        **credentials,
                        CONF_IMPORT_FROM: source.entry_id,
                    },
                    options=imported_options(source),
                )

        return self.async_show_form(
            step_id="import_account",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_IMPORT_FROM, default=next(iter(sources))
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[
                                selector.SelectOptionDict(value=entry_id, label=e.title)
                                for entry_id, e in sources.items()
                            ]
                        )
                    )
                }
            ),
            errors=errors,
        )

    async def async_step_region(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the portal: US and Canada run separate sites."""
        if user_input is not None:
            self._region = user_input[CONF_REGION]
            return await self.async_step_credentials()

        return self.async_show_form(
            step_id="region",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_REGION, default="us"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=list(REGION_CONFIGS),
                            translation_key="region",
                        )
                    )
                }
            ),
        )

    async def async_step_credentials(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Log in to the portal to check the account."""
        errors: dict[str, str] = {}
        if user_input is not None:
            await self.async_set_unique_id(slugify(user_input[CONF_USERNAME]))
            self._abort_if_unique_id_configured()
            errors = await self._async_try_login(self._region, user_input)
            if not errors:
                return self.async_create_entry(
                    title=user_input[CONF_USERNAME],
                    data={CONF_REGION: self._region, **user_input},
                )

        return self.async_show_form(
            step_id="credentials",
            data_schema=self.add_suggested_values_to_schema(
                CREDENTIALS_SCHEMA, user_input
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self,
        entry_data: Mapping[str, Any],  # noqa: ARG002
    ) -> ConfigFlowResult:
        """Start re-authentication after the portal rejected the password."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the current password of the same account."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            await self.async_set_unique_id(slugify(user_input[CONF_USERNAME]))
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            errors = await self._async_try_login(entry.data[CONF_REGION], user_input)
            if not errors:
                return self.async_update_reload_and_abort(
                    entry, data_updates=user_input
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                CREDENTIALS_SCHEMA,
                user_input or {CONF_USERNAME: entry.data[CONF_USERNAME]},
            ),
            errors=errors,
        )

    async def _async_try_login(
        self, region: str, credentials: dict[str, Any]
    ) -> dict[str, str]:
        """Return form errors, empty if the login worked and found tanks."""
        # A person is waiting on the form: give up quickly instead of using
        # the patient retries of background polling.
        region_config = replace(
            get_region_config(region), max_api_retries=2, retry_delay_seconds=1
        )
        client = create_api_client(
            region,
            credentials[CONF_USERNAME],
            credentials[CONF_PASSWORD],
            partial(async_create_clientsession, self.hass, auto_cleanup=False),
            region_config,
        )
        try:
            tanks = await client.async_get_tanks()
        except SuperiorPlusPropaneApiClientAuthenticationError:
            return {"base": "invalid_auth"}
        except SuperiorPlusPropaneApiClientCommunicationError as exc:
            LOGGER.debug("Login check could not reach the portal: %s", exc)
            return {"base": "cannot_connect"}
        except SuperiorPlusPropaneApiClientError:
            LOGGER.exception("Unexpected portal response during the login check")
            return {"base": "unknown"}
        finally:
            client.close()
        return {} if tanks else {"base": "no_tanks"}

    @staticmethod
    def async_get_options_flow(
        config_entry: ConfigEntry,  # noqa: ARG004
    ) -> SuperiorPlusPropaneOptionsFlow:
        """Get the options flow for this handler."""
        return SuperiorPlusPropaneOptionsFlow()


class SuperiorPlusPropaneOptionsFlow(OptionsFlowWithReload):
    """Polling and consumption tracking settings."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if (
                not user_input[CONF_ADAPTIVE_THRESHOLDS]
                and user_input[CONF_MIN_THRESHOLD] >= user_input[CONF_MAX_THRESHOLD]
            ):
                errors["base"] = "invalid_thresholds"
            else:
                return self.async_create_entry(data=user_input)

        region_config = get_region_config(self.config_entry.data[CONF_REGION])
        volume = selector.NumberSelectorConfig(
            min=0,
            mode=selector.NumberSelectorMode.BOX,
            unit_of_measurement=region_config.volume_unit,
            step="any",
        )
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_UPDATE_INTERVAL,
                    default=region_config.default_update_interval,
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        min=300,
                        max=86400,
                        step=300,
                        unit_of_measurement="s",
                        mode=selector.NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(CONF_ADAPTIVE_POLLING, default=True): bool,
                vol.Required(CONF_INCLUDE_UNMONITORED, default=False): bool,
                vol.Required(CONF_ADAPTIVE_THRESHOLDS, default=True): bool,
                vol.Required(
                    CONF_MIN_THRESHOLD, default=region_config.default_min_threshold
                ): selector.NumberSelector(volume),
                vol.Required(
                    CONF_MAX_THRESHOLD, default=region_config.default_max_threshold
                ): selector.NumberSelector(volume),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or self.config_entry.options
            ),
            errors=errors,
        )
