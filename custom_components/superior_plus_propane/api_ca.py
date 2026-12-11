"""Superior Propane Canadian API Client."""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from bs4 import BeautifulSoup
from homeassistant.util import dt as dt_util

from .api import (
    HTTP_OK,
    SuperiorPlusPropaneApiClientAuthenticationError,
    SuperiorPlusPropaneApiClientCommunicationError,
    SuperiorPlusPropaneApiClientMaintenanceError,
    SuperiorPropaneApiBase,
    browser_headers,
    parse_number,
)
from .const import LOGGER, DeliveryStatus
from .data import OrderHistory, Tank

if TYPE_CHECKING:
    from collections.abc import Callable

    import aiohttp

    from .region import RegionConfig

_ORIGIN = "https://mysuperior.superiorpropane.com"
_DASHBOARD_URL = f"{_ORIGIN}/dashboard"
_LOGIN_PAGE_URL = f"{_ORIGIN}/account/individualLogin"
_LOGIN_URL = f"{_ORIGIN}/account/loginFirst"
_ORDERS_URL = f"{_ORIGIN}/myaccount/getAllOrders"
_TANK_DATA_URL = f"{_ORIGIN}/myaccount/readTanks"

_CSRF_COOKIE = "csrf_cookie_name"
_TANK_PAGE_SIZE = 10
_ORDER_COLUMNS = 5


class SuperiorPropaneCAApiClient(SuperiorPropaneApiBase):
    """CA portal client: cookie CSRF login, JSON tank pages, HTML order history."""

    def __init__(
        self,
        username: str,
        password: str,
        session_factory: Callable[[], aiohttp.ClientSession],
        region_config: RegionConfig,
    ) -> None:
        """Initialize the CA API client."""
        super().__init__(username, password, session_factory, region_config)
        self._headers = browser_headers(_ORIGIN)

    async def async_get_order_history(self) -> OrderHistory | None:
        """
        Total the propane orders on the account.

        Tried once: the average price changes only with a delivery, and
        retrying here would hold back the tank readings of the same poll.
        """
        try:
            return await self._async_fetch_orders()
        except SuperiorPlusPropaneApiClientCommunicationError:
            self._replace_session = True
            raise

    async def _async_fetch_tanks(self) -> list[Tank]:
        # The portal's sessions go stale between polls, so every poll starts
        # from a fresh login.
        await self._login()

        tanks: dict[str, Tank] = {}
        offset = 0
        while True:
            reply = await self._post_json(
                _TANK_DATA_URL,
                {
                    "limit": str(_TANK_PAGE_SIZE),
                    "offset": str(offset),
                    "firstRun": "true" if offset == 0 else "false",
                    "listIndex": str(offset + 1),
                },
            )
            rows = _rows(reply.get("data"))
            if not reply.get("status"):
                if tanks and not rows:
                    break
                msg = f"Tank list request failed: {reply.get('message')}"
                raise SuperiorPlusPropaneApiClientCommunicationError(msg)
            page = {
                tank.tank_id: tank
                for row in rows
                if (tank := _parse_tank(row)) is not None and tank.tank_id not in tanks
            }
            tanks.update(page)
            # A page with nothing new means the portal ignored the offset.
            if not page or len(rows) < _TANK_PAGE_SIZE or reply.get("finished", True):
                break
            offset += _TANK_PAGE_SIZE
        return list(tanks.values())

    async def _async_fetch_orders(self) -> OrderHistory:
        if not self._authenticated:
            await self._login()
        status, url, html = await self._request(
            "POST",
            _ORDERS_URL,
            headers=self._xhr_headers(),
            data={"csrf_superior_token": self._csrf_token(), "firstRun": "true"},
        )
        if status != HTTP_OK or "individualLogin" in url:
            msg = f"Order history returned HTTP {status} at {url}"
            raise SuperiorPlusPropaneApiClientCommunicationError(msg)

        volume = cost = 0.0
        for row in BeautifulSoup(html, "html.parser").find_all(
            "div", class_="orders__row cf"
        ):
            cols = row.find_all("div")
            if len(cols) != _ORDER_COLUMNS or "PROPANE" not in cols[2].text.upper():
                continue
            litres = parse_number(next(iter(cols[3].text.split()), None))
            paid = parse_number(cols[4].text.strip().lstrip("$"))
            if litres is None or paid is None:
                LOGGER.debug("Skipping unreadable order row: %s", row.text.strip())
                continue
            volume += litres
            cost += paid
        return OrderHistory(total_volume=volume, total_cost=round(cost, 2))

    async def _login(self) -> None:
        # Earlier releases retried a login that bounced back to the login
        # page, so one bounce is not taken as a rejected password.
        if not await self._attempt_login():
            LOGGER.debug("Login bounced back to the login page, trying again")
            if not await self._attempt_login():
                msg = "The portal rejected the email or password"
                raise SuperiorPlusPropaneApiClientAuthenticationError(msg)
        # Requests sent right after login come back empty until the portal
        # finishes setting up the session.
        await asyncio.sleep(self._region_config.auth_settle_delay)

    async def _attempt_login(self) -> bool:
        """Log in; return False if the portal sent us back to the login page."""
        self._authenticated = False
        self._session.cookie_jar.clear()

        status, url, _ = await self._request(
            "GET", _LOGIN_PAGE_URL, headers=self._headers
        )
        if "maintenance" in url:
            msg = "The portal is down for scheduled maintenance"
            raise SuperiorPlusPropaneApiClientMaintenanceError(msg)
        if status != HTTP_OK:
            msg = f"Login page returned HTTP {status}"
            raise SuperiorPlusPropaneApiClientCommunicationError(msg)

        status, url, _ = await self._request(
            "POST",
            _LOGIN_URL,
            headers={**self._xhr_headers(), "referer": _LOGIN_PAGE_URL},
            data={
                "csrf_superior_token": self._csrf_token(),
                "login_email": self._username,
                "login_password": self._password,
            },
        )
        if "individualLogin" in url:
            return False
        if "dashboard" not in url:
            msg = f"Login ended on {url} with HTTP {status}"
            raise SuperiorPlusPropaneApiClientCommunicationError(msg)
        self._authenticated = True
        return True

    def _csrf_token(self) -> str:
        for cookie in self._session.cookie_jar:
            if cookie.key == _CSRF_COOKIE:
                return cookie.value
        msg = f"The portal did not set the {_CSRF_COOKIE} cookie"
        raise SuperiorPlusPropaneApiClientCommunicationError(msg)

    def _xhr_headers(self) -> dict[str, str]:
        return {
            **self._headers,
            "referer": _DASHBOARD_URL,
            "x-requested-with": "XMLHttpRequest",
        }

    async def _post_json(self, url: str, payload: dict[str, str]) -> dict[str, Any]:
        status, _, body = await self._request(
            "POST",
            url,
            headers=self._xhr_headers(),
            data={"csrf_superior_token": self._csrf_token(), **payload},
        )
        if status != HTTP_OK:
            msg = f"{url} returned HTTP {status}"
            raise SuperiorPlusPropaneApiClientCommunicationError(msg)
        try:
            reply = json.loads(body)
        except ValueError as exc:
            msg = f"{url} did not return JSON: {body[:120]!r}"
            raise SuperiorPlusPropaneApiClientCommunicationError(msg) from exc
        if not isinstance(reply, dict):
            msg = f"{url} returned {type(reply).__name__}, expected an object"
            raise SuperiorPlusPropaneApiClientCommunicationError(msg)
        return reply


def _rows(data: object) -> list[Any]:
    """Tank rows; readTanks sends them as a JSON string inside the JSON reply."""
    if isinstance(data, str):
        try:
            data = json.loads(data or "[]")
        except ValueError as exc:
            msg = f"readTanks data is not JSON: {data[:120]!r}"
            raise SuperiorPlusPropaneApiClientCommunicationError(msg) from exc
    if not isinstance(data, list):
        return []
    return data


def _text(raw: dict[str, Any], key: str) -> str | None:
    value = raw.get(key)
    if value is None:
        return None
    return str(value).strip() or None


def _portal_time(value: str | None) -> datetime | None:
    """Parse a portal timestamp; the portal sends local time without a zone."""
    if value is None:
        return None
    parsed = dt_util.parse_datetime(value)
    if parsed is None:
        day = dt_util.parse_date(value[:10])
        if day is None:
            return None
        parsed = datetime.combine(day, datetime.min.time())
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_util.get_default_time_zone())
    return parsed


def _portal_date(value: str | None) -> date | None:
    parsed = _portal_time(value)
    return parsed.date() if parsed else None


def _parse_tank(raw: object) -> Tank | None:
    """Map one readTanks entry. Empty or null fields become None."""
    if not isinstance(raw, dict):
        return None
    tank_id = _text(raw, "adds_tank_id")
    if tank_id is None:
        LOGGER.debug("Skipping a tank without adds_tank_id")
        return None
    address = _text(raw, "adds_location")
    # readTanks carries no order status we know of; a delivery date is the
    # only sign of a scheduled order.
    scheduled = _portal_date(_text(raw, "adds_delivery_date"))
    return Tank(
        tank_id=tank_id,
        name=_text(raw, "tank_name") or address or f"Tank {tank_id}",
        address=address,
        customer_number=_text(raw, "adds_customer_number"),
        serial_number=_text(raw, "adds_serial_number"),
        capacity=parse_number(raw.get("adds_tank_size")),
        level=parse_number(raw.get("adds_fill_percentage")),
        volume=parse_number(raw.get("adds_fill")),
        reading=_portal_time(_text(raw, "adds_last_reading")),
        last_delivery=_portal_date(_text(raw, "adds_last_fill")),
        on_delivery_plan=str(raw.get("isOnDeliveryPlan")) == "1",
        delivery=DeliveryStatus.SCHEDULED if scheduled else DeliveryStatus.NO_ORDER,
        scheduled_delivery=scheduled,
        fill_forecast=_portal_date(_text(raw, "adds_next_fill")),
    )
