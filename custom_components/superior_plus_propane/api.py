"""Superior Plus Propane API client base, exceptions and factory."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

import aiohttp

from .const import LOGGER

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from .data import OrderHistory, Tank
    from .region import RegionConfig

HTTP_OK = 200
REQUEST_TIMEOUT = 60

# Both portals sit behind bot filtering that expects a current desktop Chrome.
# Keep this near the stable release listed on chromiumdash.appspot.com.
CHROME_MAJOR_VERSION = "159"


class SuperiorPlusPropaneApiClientError(Exception):
    """The portal returned something the client could not use."""


class SuperiorPlusPropaneApiClientCommunicationError(
    SuperiorPlusPropaneApiClientError,
):
    """The portal could not be reached or answered with an error."""


class SuperiorPlusPropaneApiClientMaintenanceError(
    SuperiorPlusPropaneApiClientCommunicationError,
):
    """The portal is showing its scheduled maintenance page."""


class SuperiorPlusPropaneApiClientAuthenticationError(
    SuperiorPlusPropaneApiClientError,
):
    """The portal rejected the username or password."""


def browser_headers(origin: str) -> dict[str, str]:
    """Headers of a top-level navigation in desktop Chrome."""
    return {
        "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "accept-language": "en-US,en;q=0.9,fr-CA;q=0.8",
        "cache-control": "no-cache",
        "origin": origin,
        "pragma": "no-cache",
        "sec-ch-ua": (
            f'"Google Chrome";v="{CHROME_MAJOR_VERSION}", '
            f'"Chromium";v="{CHROME_MAJOR_VERSION}", "Not_A Brand";v="24"'
        ),
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "document",
        "sec-fetch-mode": "navigate",
        "sec-fetch-site": "same-origin",
        "sec-fetch-user": "?1",
        "upgrade-insecure-requests": "1",
        "user-agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            f"(KHTML, like Gecko) Chrome/{CHROME_MAJOR_VERSION}.0.0.0 Safari/537.36"
        ),
    }


def parse_number(value: object) -> float | None:
    """Read a number the portal may send as text with thousands separators."""
    if value is None:
        return None
    try:
        return float(str(value).replace(",", "").strip())
    except ValueError:
        return None


class SuperiorPropaneApiBase(ABC):
    """Login state, HTTP plumbing and retries shared by the region clients."""

    def __init__(
        self,
        username: str,
        password: str,
        session_factory: Callable[[], aiohttp.ClientSession],
        region_config: RegionConfig,
    ) -> None:
        """Initialize the API client."""
        self._username = username
        self._password = password
        self._region_config = region_config
        self._session_factory = session_factory
        self._session = session_factory()
        self._authenticated = False
        self._replace_session = False

    async def async_get_tanks(self) -> list[Tank]:
        """Return every tank on the account."""
        return await self._with_retries(self._async_fetch_tanks)

    async def async_get_order_history(self) -> OrderHistory | None:
        """Return delivery totals, for regions that price from order history."""
        return None

    def close(self) -> None:
        """Release the HTTP session without closing Home Assistant's connector."""
        self._session.detach()

    @abstractmethod
    async def _async_fetch_tanks(self) -> list[Tank]:
        """Read the tanks once, logging in first if needed."""

    async def _with_retries[T](self, fetch: Callable[[], Awaitable[T]]) -> T:
        """
        Run a portal read, retrying communication failures.

        A failed request can leave the session with a half-finished login or
        a broken connection, so the next attempt, and the next poll if every
        attempt fails, starts from a new session.
        """
        attempts = self._region_config.max_api_retries
        attempt = 1
        while True:
            if self._replace_session:
                self._new_session()
            try:
                return await fetch()
            except SuperiorPlusPropaneApiClientMaintenanceError:
                raise
            except SuperiorPlusPropaneApiClientCommunicationError as exc:
                self._replace_session = True
                if attempt >= attempts:
                    raise
                LOGGER.debug("Attempt %s of %s failed: %s", attempt, attempts, exc)
            await asyncio.sleep(self._region_config.retry_delay_seconds * attempt)
            attempt += 1

    def _new_session(self) -> None:
        self._session.detach()
        self._session = self._session_factory()
        self._authenticated = False
        self._replace_session = False

    async def _request(
        self, method: str, url: str, **kwargs: Any
    ) -> tuple[int, str, str]:
        """Send a request and return status, final URL and body."""
        try:
            async with (
                asyncio.timeout(REQUEST_TIMEOUT),
                self._session.request(method, url, **kwargs) as response,
            ):
                return response.status, str(response.url), await response.text()
        except (TimeoutError, aiohttp.ClientError) as exc:
            msg = f"{method} {url} failed: {exc!r}"
            raise SuperiorPlusPropaneApiClientCommunicationError(msg) from exc


def create_api_client(
    region: str,
    username: str,
    password: str,
    session_factory: Callable[[], aiohttp.ClientSession],
    region_config: RegionConfig,
) -> SuperiorPropaneApiBase:
    """Create the API client for the given region."""
    if region == "ca":
        from .api_ca import SuperiorPropaneCAApiClient  # noqa: PLC0415

        return SuperiorPropaneCAApiClient(
            username, password, session_factory, region_config
        )

    from .api_us import SuperiorPropaneUSApiClient  # noqa: PLC0415

    return SuperiorPropaneUSApiClient(
        username, password, session_factory, region_config
    )
