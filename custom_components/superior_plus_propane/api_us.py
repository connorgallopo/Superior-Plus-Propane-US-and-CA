"""Superior Plus Propane US API Client."""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import TYPE_CHECKING

from bs4 import BeautifulSoup
from bs4.element import Tag
from slugify import slugify

from .api import (
    HTTP_OK,
    SuperiorPlusPropaneApiClientAuthenticationError,
    SuperiorPlusPropaneApiClientCommunicationError,
    SuperiorPropaneApiBase,
    browser_headers,
    parse_number,
)
from .const import LOGGER, DeliveryStatus
from .data import Tank

if TYPE_CHECKING:
    from collections.abc import Callable

    import aiohttp

    from .region import RegionConfig

_ORIGIN = "https://mysuperioraccountlogin.com"
_LOGIN_URL = f"{_ORIGIN}/Account/Login?ReturnUrl=%2F"
_HOME_URL = f"{_ORIGIN}/"
_CUSTOMERS_URL = f"{_ORIGIN}/Customers"
_TANK_URL = f"{_ORIGIN}/Tank"

_GALLONS_RE = re.compile(r"Approximately (\d+) gallons in tank")
_SIZE_RE = re.compile(r"(\d+)\s*gal\.")
_PRICE_RE = re.compile(r"\$(\d+\.\d+)")
_DATE_RE = re.compile(r"\d{1,2}/\d{1,2}/\d{4}")
_DELIVERY_STEPS = {
    "no order yet": DeliveryStatus.NO_ORDER,
    "scheduling delivery": DeliveryStatus.SCHEDULING,
    "delivery scheduled": DeliveryStatus.SCHEDULED,
    "delivered": DeliveryStatus.DELIVERED,
}


class SuperiorPropaneUSApiClient(SuperiorPropaneApiBase):
    """US portal client: form login and tank rows scraped from HTML."""

    def __init__(
        self,
        username: str,
        password: str,
        session_factory: Callable[[], aiohttp.ClientSession],
        region_config: RegionConfig,
    ) -> None:
        """Initialize the US API client."""
        super().__init__(username, password, session_factory, region_config)
        self._headers = {**browser_headers(_ORIGIN), "referer": _LOGIN_URL}

    async def _async_fetch_tanks(self) -> list[Tank]:
        if not self._authenticated:
            await self._login()
        soup = await self._tank_page()
        if soup is None:
            await self._login()
            soup = await self._tank_page()
        if soup is None:
            msg = "Tank page redirected to login right after a successful login"
            raise SuperiorPlusPropaneApiClientCommunicationError(msg)

        tanks = []
        for row in soup.select("div.tank-row"):
            tank = self._parse_tank_row(row)
            if tank is not None:
                tanks.append(tank)
        if not tanks:
            # An empty page can mean the login never settled; start the next
            # poll from a fresh login instead of reusing it.
            self._authenticated = False
        return tanks

    async def _login(self) -> None:
        self._authenticated = False
        self._session.cookie_jar.clear()

        status, _, html = await self._request("GET", _LOGIN_URL, headers=self._headers)
        if status != HTTP_OK:
            msg = f"Login page returned HTTP {status}"
            raise SuperiorPlusPropaneApiClientCommunicationError(msg)
        token = BeautifulSoup(html, "html.parser").find(
            "input", {"name": "__RequestVerificationToken"}
        )
        if not isinstance(token, Tag) or not token.get("value"):
            msg = "Login page has no __RequestVerificationToken"
            raise SuperiorPlusPropaneApiClientCommunicationError(msg)

        status, url, _ = await self._request(
            "POST",
            _LOGIN_URL,
            headers=self._headers,
            data={
                "__RequestVerificationToken": str(token["value"]),
                "EmailAddress": self._username,
                "Password": self._password,
                "RememberMe": "true",
            },
        )
        if status != HTTP_OK:
            msg = f"Login returned HTTP {status}"
            raise SuperiorPlusPropaneApiClientCommunicationError(msg)
        if "Login" in url:
            msg = "The portal rejected the email or password"
            raise SuperiorPlusPropaneApiClientAuthenticationError(msg)

        # The tank page stays empty until the session has visited these.
        for url in (_HOME_URL, _CUSTOMERS_URL):
            status, final_url, _ = await self._request(
                "GET", url, headers=self._headers
            )
            if status != HTTP_OK or "Login" in final_url:
                msg = f"{url} returned HTTP {status} at {final_url} after login"
                raise SuperiorPlusPropaneApiClientCommunicationError(msg)
        self._authenticated = True

    async def _tank_page(self) -> BeautifulSoup | None:
        """Return the parsed tank page, or None if the session has expired."""
        status, url, html = await self._request("GET", _TANK_URL, headers=self._headers)
        if "Login" in url:
            self._authenticated = False
            return None
        if status != HTTP_OK:
            msg = f"Tank page returned HTTP {status}"
            raise SuperiorPlusPropaneApiClientCommunicationError(msg)
        soup = BeautifulSoup(html, "html.parser")
        if soup.find("form", {"action": "/Account/Login"}):
            self._authenticated = False
            return None
        return soup

    @staticmethod
    def _parse_tank_row(row: Tag) -> Tank | None:
        address_cell = row.select_one(".col-md-2")
        if address_cell is None:
            LOGGER.debug("Skipping tank row without an address")
            return None
        # Tank ids are derived from this text and key the stored consumption
        # totals, so its normalization must never change.
        text = address_cell.get_text(separator=" ", strip=True)
        address = " ".join(text.split("\n")[0].split())

        size_cell = row.select_one(".col-md-3")
        size = _SIZE_RE.search(size_cell.get_text()) if size_cell else None
        bar = row.select_one("div.progress-bar")
        delivery, scheduled = _delivery(row.find_next_sibling("div"))

        return Tank(
            tank_id=slugify(address.lower().replace(" ", "_")),
            name=address,
            address=address,
            capacity=parse_number(size.group(1)) if size else None,
            level=parse_number(bar.get("aria-valuenow")) if bar else None,
            volume=_number_in_row(row, _GALLONS_RE),
            reading=_labelled_date(row, "Reading Date:"),
            last_delivery=_labelled_date(row, "Last Delivery:"),
            price_per_unit=_number_in_row(row, _PRICE_RE),
            delivery=delivery,
            scheduled_delivery=scheduled,
        )


def _number_in_row(row: Tag, pattern: re.Pattern[str]) -> float | None:
    """Read the number captured by pattern from the first text node it matches."""
    text = row.find(string=pattern)
    match = pattern.search(str(text)) if text else None
    return parse_number(match.group(1)) if match else None


def _labelled_date(row: Tag, label: str) -> date | None:
    """Read an M/D/YYYY date that follows a label in the row."""
    text = row.find(string=re.compile(label))
    if not text or not text.parent:
        return None
    match = re.search(rf"{label}\s*({_DATE_RE.pattern})", text.parent.get_text())
    return _us_date(match.group(1)) if match else None


def _us_date(text: str) -> date | None:
    try:
        return datetime.strptime(text, "%m/%d/%Y").date()  # noqa: DTZ007
    except ValueError:
        return None


def _delivery(row: Tag | None) -> tuple[DeliveryStatus | None, date | None]:
    """
    Read the order tracker in the row that follows a tank's row.

    The tracker marks the current step is-active; the latest active step is
    taken in case earlier ones keep the class.
    """
    track = row.select_one("div.dst-track") if row else None
    if track is None:
        return None, None
    labels = track.select("div.dst-step.is-active span.dst-label")
    label = labels[-1].get_text(strip=True) if labels else ""
    status = _DELIVERY_STEPS.get(label.casefold())
    if status is None:
        LOGGER.debug("Unknown delivery step %r", label)
        return None, None
    if status is not DeliveryStatus.SCHEDULED:
        return status, None
    message = track.select_one("div.dst-message")
    match = _DATE_RE.search(message.get_text()) if message else None
    return status, _us_date(match.group()) if match else None
