"""Region clients against local stand-ins for the two portals."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING

import aiohttp
import pytest
import pytest_socket
from aiohttp import web
from bs4 import BeautifulSoup
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from custom_components.superior_plus_propane import api, api_ca, api_us
from custom_components.superior_plus_propane.const import DeliveryStatus
from custom_components.superior_plus_propane.region import (
    CA_REGION_CONFIG,
    US_REGION_CONFIG,
)

from .conftest import US_TANK_ID

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable

    from homeassistant.core import HomeAssistant

US_ROW = """
<div class="tank-row">
  <div class="col-md-2">12 Maple Lane<br/>Springfield, PA   19000</div>
  <div class="col-md-3">500 gal. Propane</div>
  <div class="progress"><div class="progress-bar" aria-valuenow="15"></div></div>
  <div><span>Approximately 77 gallons in tank</span></div>
  <div><span>Reading Date: 12/3/2026</span></div>
  <div><span>Last Delivery: 10/14/2026</span></div>
  <div><span>$3.099</span></div>
</div>
"""

CA_ROWS = [
    {
        "adds_tank_id": 4411,
        "tank_name": "Cottage",
        "adds_location": "1 Lake Rd",
        "adds_customer_number": "C-9",
        "adds_serial_number": " SN1 ",
        "adds_tank_size": "1,000",
        "adds_fill_percentage": "40",
        "adds_fill": "400",
        "adds_last_reading": "2026-12-07 04:12:00",
        "adds_last_fill": None,
        "adds_delivery_date": "2026-12-15 00:00:00",
        "adds_next_fill": "2027-01-20 00:00:00",
        "isOnDeliveryPlan": "1",
    },
    {"adds_tank_id": None},
    {
        "adds_tank_id": "4412",
        "tank_name": "",
        "adds_location": "",
        "adds_tank_size": "500",
        "adds_fill_percentage": "",
        "adds_fill": None,
        "adds_last_reading": "2026-12-06",
        "adds_last_fill": "2026-01-02 00:00:00",
        "isOnDeliveryPlan": 0,
    },
]

ORDERS_HTML = """
<div class="orders__row cf"><div>1</div><div>2026-01-02</div><div>Propane</div>
<div>1,000.5 L</div><div>$1,200.60</div></div>
<div class="orders__row cf"><div>2</div><div>2026-03-02</div><div>Propane</div>
<div>499.5 L</div><div>$600.00</div></div>
<div class="orders__row cf"><div>3</div><div>2026-03-02</div><div>Service fee</div>
<div>1 ea</div><div>$90.00</div></div>
"""


class Portal:
    """Switches that make the stand-in portal misbehave."""

    def __init__(self) -> None:
        self.fail_next = 0
        self.stall_next = 0
        self.maintenance = False
        self.bounce_logins = 0
        self.settle_fail_next = 0
        self.same_page_forever = False


async def _misbehave(portal: Portal) -> None:
    if portal.stall_next:
        portal.stall_next -= 1
        await asyncio.sleep(5)
    if portal.fail_next:
        portal.fail_next -= 1
        raise web.HTTPInternalServerError


def us_portal(portal: Portal) -> web.Application:
    """Form login; the tank page lists tanks once Customers was visited."""

    async def login_page(_: web.Request) -> web.Response:
        await _misbehave(portal)
        return web.Response(
            text='<input name="__RequestVerificationToken" value="tok">',
            content_type="text/html",
        )

    async def login(request: web.Request) -> web.Response:
        form = await request.post()
        assert form["__RequestVerificationToken"] == "tok"
        if form["Password"] != "right":
            return web.Response(text="<form action='/Account/Login'></form>")
        response = web.HTTPFound("/")
        response.set_cookie("auth", "1")
        raise response

    async def home(_: web.Request) -> web.Response:
        return web.Response(text="home")

    async def customers(_: web.Request) -> web.Response:
        if portal.settle_fail_next:
            portal.settle_fail_next -= 1
            raise web.HTTPInternalServerError
        response = web.Response(text="customers")
        response.set_cookie("settled", "1")
        return response

    async def tank(request: web.Request) -> web.Response:
        await _misbehave(portal)
        if request.cookies.get("auth") != "1":
            raise web.HTTPFound("/Account/Login?ReturnUrl=%2FTank")
        rows = US_ROW if request.cookies.get("settled") == "1" else ""
        return web.Response(text=f"<html>{rows}</html>", content_type="text/html")

    app = web.Application()
    app.router.add_get("/Account/Login", login_page)
    app.router.add_post("/Account/Login", login)
    app.router.add_get("/", home)
    app.router.add_get("/Customers", customers)
    app.router.add_get("/Tank", tank)
    return app


def ca_portal(portal: Portal) -> web.Application:
    """Cookie CSRF login, paginated JSON tanks, HTML orders."""

    async def login_page(_: web.Request) -> web.Response:
        await _misbehave(portal)
        if portal.maintenance:
            raise web.HTTPFound("/maintenance")
        response = web.Response(text="login")
        response.set_cookie("csrf_cookie_name", "csrf1")
        return response

    async def plain(_: web.Request) -> web.Response:
        return web.Response(text="page")

    async def login(request: web.Request) -> web.Response:
        form = await request.post()
        assert form["csrf_superior_token"] == request.cookies["csrf_cookie_name"]
        if form["login_password"] != "right" or portal.bounce_logins:
            portal.bounce_logins = max(0, portal.bounce_logins - 1)
            raise web.HTTPFound("/account/individualLogin")
        response = web.HTTPFound("/dashboard")
        response.set_cookie("sess", "1")
        raise response

    async def read_tanks(request: web.Request) -> web.Response:
        await _misbehave(portal)
        assert request.cookies.get("sess") == "1"
        form = await request.post()
        offset = 0 if portal.same_page_forever else int(form["offset"])
        rows = CA_ROWS[offset : offset + 10]
        if portal.same_page_forever:
            rows = [{**CA_ROWS[0], "adds_tank_id": str(n)} for n in range(10)]
        return web.json_response(
            {
                "status": True,
                "data": json.dumps(rows),
                "finished": not portal.same_page_forever,
            }
        )

    async def orders(request: web.Request) -> web.Response:
        if request.cookies.get("sess") != "1":
            raise web.HTTPFound("/account/individualLogin")
        return web.Response(text=ORDERS_HTML, content_type="text/html")

    app = web.Application()
    app.router.add_get("/account/individualLogin", login_page)
    app.router.add_get("/maintenance", plain)
    app.router.add_get("/dashboard", plain)
    app.router.add_post("/account/loginFirst", login)
    app.router.add_post("/myaccount/readTanks", read_tanks)
    app.router.add_post("/myaccount/getAllOrders", orders)
    return app


@pytest.fixture
async def serve() -> AsyncGenerator[Callable[[web.Application], Awaitable[str]]]:
    """Start stand-in portals on loopback; yields a function returning base URLs."""
    pytest_socket.enable_socket()
    runners: list[web.AppRunner] = []

    async def start(app: web.Application) -> str:
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        runners.append(runner)
        return f"http://127.0.0.1:{runner.addresses[0][1]}"

    yield start
    for runner in runners:
        await runner.cleanup()


class Sessions:
    """Session factory that records what it made, for cleanup and counting."""

    def __init__(self) -> None:
        self.made: list[tuple[aiohttp.ClientSession, aiohttp.BaseConnector]] = []

    def __call__(self) -> aiohttp.ClientSession:
        # The portals' cookies are set for 127.0.0.1, which the default jar drops.
        session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        assert session.connector is not None
        self.made.append((session, session.connector))
        return session

    @property
    def count(self) -> int:
        return len(self.made)

    async def close(self) -> None:
        # Clients detach replaced sessions, so their connectors close separately.
        for session, connector in self.made:
            await session.close()
            await connector.close()


@pytest.fixture
async def sessions() -> AsyncGenerator[Sessions]:
    """Sessions for a client under test."""
    made = Sessions()
    yield made
    await made.close()


async def us_client(
    serve: Callable[[web.Application], Awaitable[str]],
    sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
    password: str = "right",
) -> tuple[Portal, api_us.SuperiorPropaneUSApiClient]:
    portal = Portal()
    base = await serve(us_portal(portal))
    monkeypatch.setattr(api_us, "_LOGIN_URL", f"{base}/Account/Login?ReturnUrl=%2F")
    monkeypatch.setattr(api_us, "_HOME_URL", f"{base}/")
    monkeypatch.setattr(api_us, "_CUSTOMERS_URL", f"{base}/Customers")
    monkeypatch.setattr(api_us, "_TANK_URL", f"{base}/Tank")
    config = replace(US_REGION_CONFIG, retry_delay_seconds=0)
    return portal, api_us.SuperiorPropaneUSApiClient(
        "owner@example.com", password, sessions, config
    )


async def ca_client(
    serve: Callable[[web.Application], Awaitable[str]],
    sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
    password: str = "right",
) -> tuple[Portal, api_ca.SuperiorPropaneCAApiClient]:
    portal = Portal()
    base = await serve(ca_portal(portal))
    monkeypatch.setattr(api_ca, "_DASHBOARD_URL", f"{base}/dashboard")
    monkeypatch.setattr(api_ca, "_LOGIN_PAGE_URL", f"{base}/account/individualLogin")
    monkeypatch.setattr(api_ca, "_LOGIN_URL", f"{base}/account/loginFirst")
    monkeypatch.setattr(api_ca, "_ORDERS_URL", f"{base}/myaccount/getAllOrders")
    monkeypatch.setattr(api_ca, "_TANK_DATA_URL", f"{base}/myaccount/readTanks")
    config = replace(CA_REGION_CONFIG, retry_delay_seconds=0, auth_settle_delay=0)
    return portal, api_ca.SuperiorPropaneCAApiClient(
        "owner@example.ca", password, sessions, config
    )


async def test_us_reads_tank_and_keeps_login(serve, sessions, monkeypatch) -> None:
    _, client = await us_client(serve, sessions, monkeypatch)
    [tank] = await client.async_get_tanks()
    assert tank.tank_id == US_TANK_ID
    assert (tank.capacity, tank.level, tank.volume) == (500.0, 15.0, 77.0)
    assert (tank.reading, tank.last_delivery) == (date(2026, 12, 3), date(2026, 10, 14))
    assert tank.price_per_unit == 3.099
    await client.async_get_tanks()
    assert sessions.count == 1


@pytest.mark.parametrize(
    ("cell", "tank_id"),
    [
        ("12 Maple Lane<br/>Springfield, PA 19000", US_TANK_ID),
        ("  12 Maple   Lane <br/> Springfield, PA 19000 ", US_TANK_ID),
        # Text after a newline inside one text node was never part of the ID.
        ("12 Maple Lane\n Springfield, PA 19000", "12-maple-lane"),
        ("12 Maple Lane\r\nSpringfield, PA 19000", "12-maple-lane"),
    ],
)
def test_us_tank_id_from_address(cell: str, tank_id: str) -> None:
    """Tank IDs key stored totals; their derivation must not change."""
    row = BeautifulSoup(
        f'<div class="tank-row"><div class="col-md-2">{cell}</div></div>', "html.parser"
    ).select_one("div.tank-row")
    tank = api_us.SuperiorPropaneUSApiClient._parse_tank_row(row)  # type: ignore[arg-type]
    assert tank is not None
    assert tank.tank_id == tank_id


def tracker(steps: str, message: str) -> str:
    """Return the order tracker row the US portal puts after a tank's row."""
    return f"""
<div class="row tank-row"><div class="col-xs-12"><div class="dst">
  <div class="dst-track">{steps}<div class="dst-message">{message}</div></div>
</div></div></div>"""


def step(label: str, state: str) -> str:
    return (
        f'<div class="dst-step is-{state}">'
        f'<span class="dst-badge"><span class="dst-badge-num">1</span></span>'
        f'<span class="dst-label" title="{label}">{label}</span></div>'
    )


@pytest.mark.parametrize(
    ("after", "delivery", "scheduled"),
    [
        (
            tracker(
                step("No Order Yet", "active")
                + step("Scheduling Delivery", "upcoming")
                + step("Delivery Scheduled", "upcoming"),
                "We're monitoring your usage and will automatically schedule"
                " your delivery.",
            ),
            DeliveryStatus.NO_ORDER,
            None,
        ),
        (
            tracker(
                step("No Order Yet", "complete")
                + step("Scheduling Delivery", "complete")
                + step("Delivery Scheduled", "active")
                + step("Delivered", "upcoming"),
                "Delivery planned to arrive on 12/18/2026.",
            ),
            DeliveryStatus.SCHEDULED,
            date(2026, 12, 18),
        ),
        # Earlier steps that keep is-active do not hide the current one.
        (
            tracker(
                step("No Order Yet", "active") + step("Scheduling Delivery", "active"),
                "",
            ),
            DeliveryStatus.SCHEDULING,
            None,
        ),
        (tracker(step("Delivery Delayed", "active"), "Call us."), None, None),
        # The next tank's row, when this tank has no tracker
        (US_ROW, None, None),
        ("", None, None),
    ],
)
def test_us_delivery_tracker(
    after: str, delivery: DeliveryStatus | None, scheduled: date | None
) -> None:
    row = BeautifulSoup(
        f'<div class="select-row">{US_ROW}{after}</div>', "html.parser"
    ).select_one("div.tank-row")
    tank = api_us.SuperiorPropaneUSApiClient._parse_tank_row(row)  # type: ignore[arg-type]
    assert tank is not None
    assert (tank.delivery, tank.scheduled_delivery) == (delivery, scheduled)


async def test_us_wrong_password(serve, sessions, monkeypatch) -> None:
    _, client = await us_client(serve, sessions, monkeypatch, password="wrong")
    with pytest.raises(api.SuperiorPlusPropaneApiClientAuthenticationError):
        await client.async_get_tanks()


async def test_us_expired_session_logs_in_again(serve, sessions, monkeypatch) -> None:
    _, client = await us_client(serve, sessions, monkeypatch)
    await client.async_get_tanks()
    client._session.cookie_jar.clear()
    assert len(await client.async_get_tanks()) == 1


async def test_us_failed_settle_page_is_retried(serve, sessions, monkeypatch) -> None:
    """A login whose Customers visit failed would leave the tank page empty."""
    portal, client = await us_client(serve, sessions, monkeypatch)
    portal.settle_fail_next = 1
    assert len(await client.async_get_tanks()) == 1


async def test_us_retries_with_new_session(serve, sessions, monkeypatch) -> None:
    portal, client = await us_client(serve, sessions, monkeypatch)
    portal.fail_next = 2
    with pytest.raises(api.SuperiorPlusPropaneApiClientCommunicationError):
        await client.async_get_tanks()
    # The next poll starts over on a fresh session.
    assert len(await client.async_get_tanks()) == 1
    assert sessions.count == 3


async def test_ca_reads_tanks_with_missing_fields(serve, sessions, monkeypatch) -> None:
    _, client = await ca_client(serve, sessions, monkeypatch)
    cottage, bare = await client.async_get_tanks()
    assert (cottage.tank_id, cottage.name, cottage.serial_number) == (
        "4411",
        "Cottage",
        "SN1",
    )
    assert cottage.capacity == 1000.0
    assert cottage.last_delivery is None
    assert cottage.reading is not None
    assert cottage.reading.isoformat().startswith("2026-12-07T04:12:00")
    assert cottage.reading.tzinfo is not None
    assert bare.name == "Tank 4412"
    assert (bare.level, bare.volume, bare.on_delivery_plan) == (None, None, False)
    assert bare.last_delivery == date(2026, 1, 2)
    assert (cottage.delivery, cottage.scheduled_delivery, cottage.fill_forecast) == (
        DeliveryStatus.SCHEDULED,
        date(2026, 12, 15),
        date(2027, 1, 20),
    )
    assert (bare.delivery, bare.scheduled_delivery, bare.fill_forecast) == (
        DeliveryStatus.NO_ORDER,
        None,
        None,
    )


async def test_ca_order_history(serve, sessions, monkeypatch) -> None:
    _, client = await ca_client(serve, sessions, monkeypatch)
    await client.async_get_tanks()
    orders = await client.async_get_order_history()
    assert orders is not None
    assert (orders.total_volume, orders.total_cost) == (1500.0, 1800.6)
    assert orders.average_price == pytest.approx(1.2004)


async def test_ca_orders_from_logged_out_session(serve, sessions, monkeypatch) -> None:
    """A login page in place of the orders is an error, not zero orders."""
    _, client = await ca_client(serve, sessions, monkeypatch)
    await client.async_get_tanks()
    client._session.cookie_jar.clear()
    with pytest.raises(api.SuperiorPlusPropaneApiClientCommunicationError):
        await client.async_get_order_history()


async def test_ca_wrong_password_after_one_retry(serve, sessions, monkeypatch) -> None:
    _, client = await ca_client(serve, sessions, monkeypatch, password="wrong")
    with pytest.raises(api.SuperiorPlusPropaneApiClientAuthenticationError):
        await client.async_get_tanks()


async def test_ca_one_bounced_login_is_not_a_bad_password(
    serve, sessions, monkeypatch
) -> None:
    portal, client = await ca_client(serve, sessions, monkeypatch)
    portal.bounce_logins = 1
    assert len(await client.async_get_tanks()) == 2


async def test_ca_maintenance_is_not_retried(serve, sessions, monkeypatch) -> None:
    portal, client = await ca_client(serve, sessions, monkeypatch)
    portal.maintenance = True
    with pytest.raises(api.SuperiorPlusPropaneApiClientMaintenanceError):
        await client.async_get_tanks()
    assert sessions.count == 1


async def test_ca_retries_server_errors(serve, sessions, monkeypatch) -> None:
    portal, client = await ca_client(serve, sessions, monkeypatch)
    portal.fail_next = 3
    assert len(await client.async_get_tanks()) == 2
    assert sessions.count == 4


async def test_ca_stops_when_pages_repeat(serve, sessions, monkeypatch) -> None:
    portal, client = await ca_client(serve, sessions, monkeypatch)
    portal.same_page_forever = True
    async with asyncio.timeout(5):
        assert len(await client.async_get_tanks()) == 10


async def test_timed_out_requests_release_shared_connections(
    hass: HomeAssistant, serve, monkeypatch
) -> None:
    """
    Responses abandoned mid-body must not hold Home Assistant's connections.

    Every session Home Assistant creates shares one connector capped at 100
    connections per host. Leaked slots there outlive any session, which once
    left polling stuck until a restart.
    """

    async def stall(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse()
        await response.prepare(request)
        await response.write(b"x" * 1000)
        await asyncio.sleep(5)
        return response

    app = web.Application()
    app.router.add_get("/stall", stall)
    base = await serve(app)
    monkeypatch.setattr(api, "REQUEST_TIMEOUT", 0.2)
    client = api_us.SuperiorPropaneUSApiClient(
        "owner@example.com",
        "right",
        lambda: async_create_clientsession(hass, auto_cleanup=False),
        US_REGION_CONFIG,
    )
    connector = client._session.connector
    assert connector is not None
    for _ in range(10):
        with pytest.raises(api.SuperiorPlusPropaneApiClientCommunicationError):
            await client._request("GET", f"{base}/stall")
    assert not any(connector._acquired_per_host.values())
    client.close()
