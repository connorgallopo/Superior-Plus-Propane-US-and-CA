"""DataUpdateCoordinator for Superior Plus Propane."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    SuperiorPlusPropaneApiClientAuthenticationError,
    SuperiorPlusPropaneApiClientError,
    SuperiorPlusPropaneApiClientMaintenanceError,
)
from .cadence import HISTORY_SIZE, appearance_time, delay_until_next_poll
from .const import (
    ANOMALY_FLOOR_FRACTION,
    CONF_ADAPTIVE_POLLING,
    CONF_ADAPTIVE_THRESHOLDS,
    CONF_MAX_THRESHOLD,
    CONF_MIN_THRESHOLD,
    CONF_UPDATE_INTERVAL,
    DATA_VALIDATION_TOLERANCE,
    DOMAIN,
    LOGGER,
    MAINTENANCE_RETRY_INTERVAL,
    MAX_CONSUMPTION_PERCENTAGE,
    MAX_STALE_DATA,
    MIN_CONSUMPTION_PERCENTAGE,
    REFILL_MIN_FRACTION,
    DataQuality,
)
from .data import PropaneData, TankStatus

try:
    from homeassistant.helpers.update_coordinator import UpdateFailedUnreachable
except ImportError:
    # Added in Home Assistant 2026.12; it logs the outage at info, not error.
    UpdateFailedUnreachable = UpdateFailed

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .api import SuperiorPropaneApiBase
    from .data import OrderHistory, SuperiorPlusPropaneConfigEntry, Tank
    from .region import RegionConfig

STORAGE_VERSION = 1
STORAGE_KEY = "superior_plus_propane_consumption"
_HOUR = 3600.0


def storage_key(entry_id: str) -> str:
    """Storage key holding one config entry's consumption state."""
    return f"{STORAGE_KEY}_{entry_id}"


class SuperiorPlusPropaneDataUpdateCoordinator(DataUpdateCoordinator[PropaneData]):
    """Polls the portal and keeps the running consumption totals."""

    config_entry: SuperiorPlusPropaneConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: SuperiorPlusPropaneConfigEntry,
        client: SuperiorPropaneApiBase,
        region_config: RegionConfig,
    ) -> None:
        """Initialize the coordinator."""
        self.region_config = region_config
        self._client = client
        self._poll_interval = timedelta(
            seconds=config_entry.options.get(
                CONF_UPDATE_INTERVAL, region_config.default_update_interval
            )
        )
        super().__init__(
            hass,
            LOGGER,
            config_entry=config_entry,
            name="Superior Plus Propane",
            update_interval=self._poll_interval,
        )
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, storage_key(config_entry.entry_id)
        )
        # Per tank, in the region's energy unit unless noted
        self._totals: dict[str, float] = {}
        self._previous_volume: dict[str, float] = {}  # volume unit
        # When the previous volume was first seen (epoch s): the usage behind
        # the next drop happened after this.
        self._volume_since: dict[str, float] = {}
        # The latest consumption step and the time it took, used to spread
        # each step over time. Keys: time (epoch s), start, step, rate_per_hour.
        self._ramps: dict[str, dict[str, float]] = {}
        self._appearances: dict[str, list[str]] = {}
        self._last_reading: dict[str, str] = {}
        self._last_poll: datetime | None = None
        self._last_success: datetime | None = None
        self._failing_since: datetime | None = None

    async def _async_setup(self) -> None:
        stored = await self._store.async_load() or {}
        self._totals = stored.get("consumption_totals", {})
        self._previous_volume = stored.get("previous_readings", {})
        self._volume_since = stored.get("previous_reading_times", {})
        self._ramps = stored.get("consumption_ramps") or {
            tank_id: _ramp_from_projection(old)
            for tank_id, old in stored.get("smoothed_state", {}).items()
        }
        self._appearances = stored.get("reading_appearances", {})
        self._last_reading = stored.get("last_reading", {})
        self._last_poll = dt_util.parse_datetime(stored.get("last_poll") or "")

    async def _async_update_data(self) -> PropaneData:
        # Paths that raise without choosing an interval must not keep a long
        # adaptive sleep.
        self.update_interval = self._poll_interval
        try:
            tanks = await self._client.async_get_tanks()
        except SuperiorPlusPropaneApiClientAuthenticationError as exc:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from exc
        except SuperiorPlusPropaneApiClientError as exc:
            return self._after_failed_poll(exc)
        if not tanks:
            raise UpdateFailed(translation_domain=DOMAIN, translation_key="no_tanks")

        now = dt_util.utcnow()
        by_id = {tank.tank_id: tank for tank in tanks}
        orders = await self._order_history()
        status = {tank_id: self._track(tank, now) for tank_id, tank in by_id.items()}
        self._note_new_readings(by_id, now)
        self.update_interval = self._next_interval(by_id, now)
        self._last_success = now
        self._failing_since = None
        await self._store.async_save(self._stored_state())
        return PropaneData(tanks=by_id, status=status, orders=orders)

    def _after_failed_poll(self, exc: SuperiorPlusPropaneApiClientError) -> PropaneData:
        maintenance = isinstance(exc, SuperiorPlusPropaneApiClientMaintenanceError)
        now = dt_util.utcnow()
        self._failing_since = self._failing_since or now
        # Measured from the first failure: with adaptive polling the last
        # success is often many hours old, and that data is still current.
        recent = now - self._failing_since < MAX_STALE_DATA
        if maintenance:
            self.update_interval = MAINTENANCE_RETRY_INTERVAL
        elif recent:
            self.update_interval = timedelta(seconds=self.region_config.retry_interval)
        if recent and self.data is not None:
            LOGGER.info(
                "Poll failed, keeping data from %s: %s", self._last_success, exc
            )
            return self.data
        raise UpdateFailedUnreachable(
            translation_domain=DOMAIN,
            translation_key="maintenance" if maintenance else "cannot_connect",
            translation_placeholders={"error": str(exc)},
        ) from exc

    async def _order_history(self) -> OrderHistory | None:
        try:
            return await self._client.async_get_order_history()
        except SuperiorPlusPropaneApiClientAuthenticationError as exc:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from exc
        except SuperiorPlusPropaneApiClientError as exc:
            LOGGER.warning("Order history unavailable, keeping the last one: %s", exc)
            return self.data.orders if self.data else None

    def _assess(self, tank: Tank) -> DataQuality:
        rc = self.region_config
        if tank.capacity is None or not (
            rc.tank_size_min <= tank.capacity <= rc.tank_size_max
        ):
            return DataQuality.INVALID_TANK_SIZE
        if tank.level is None or not 0 <= tank.level <= 100:  # noqa: PLR2004
            return DataQuality.INVALID_LEVEL
        if tank.volume is None or abs(
            tank.volume - tank.level / 100 * tank.capacity
        ) > (tank.capacity * DATA_VALIDATION_TOLERANCE):
            return DataQuality.INCONSISTENT_VALUES
        return DataQuality.GOOD

    def _track(self, tank: Tank, now: datetime) -> TankStatus:
        """Fold one reading into the running total."""
        status = TankStatus(self._assess(tank))
        volume, capacity = tank.volume, tank.capacity
        if status.quality is not DataQuality.GOOD or volume is None or capacity is None:
            LOGGER.debug("Tank %s skipped: %s", tank.tank_id, status.quality)
            return status

        tank_id = tank.tank_id
        previous = self._previous_volume.get(tank_id)
        if previous == volume:
            return status
        if previous is not None and volume > previous:
            if volume - previous < capacity * REFILL_MIN_FRACTION:
                return status
            LOGGER.info("Tank %s refilled: %s -> %s", tank_id, previous, volume)
            status.refill_detected = True
        since = self._volume_since.get(tank_id) or self._ramps.get(tank_id, {}).get(
            "time"
        )
        self._previous_volume[tank_id] = volume
        self._volume_since[tank_id] = now.timestamp()
        if previous is None or volume > previous:
            return status

        used = previous - volume
        hours = (now.timestamp() - since) / _HOUR if since else None
        self._add_step(
            tank_id, used * self.region_config.volume_to_energy_factor, hours, now
        )
        low, high = self._thresholds(capacity, hours)
        if used > high:
            status.consumption_anomaly = True
            LOGGER.warning(
                "Tank %s used %.2f %s in %s h, above the expected %.2f",
                tank.tank_id,
                used,
                self.region_config.volume_unit,
                f"{hours:.1f}" if hours else "?",
                high,
            )
        elif used < low:
            LOGGER.debug("Tank %s used %.3f, below %.3f", tank.tank_id, used, low)
        return status

    def _add_step(
        self, tank_id: str, energy: float, hours: float | None, now: datetime
    ) -> None:
        """Add a consumption step that accumulated over the given hours."""
        start = self._totals.get(tank_id, 0.0)
        self._totals[tank_id] = start + energy
        self._ramps[tank_id] = {
            "time": now.timestamp(),
            "start": start,
            "step": energy,
            "rate_per_hour": energy / hours if hours else 0.0,
        }

    def _thresholds(self, capacity: float, hours: float | None) -> tuple[float, float]:
        """Return the expected (low, high) volume used by one step."""
        options = self.config_entry.options
        rc = self.region_config
        if not options.get(CONF_ADAPTIVE_THRESHOLDS, True):
            return (
                options.get(CONF_MIN_THRESHOLD, rc.default_min_threshold),
                options.get(CONF_MAX_THRESHOLD, rc.default_max_threshold),
            )
        hours = hours or self._poll_interval.total_seconds() / _HOUR
        return (
            max(
                rc.absolute_min_consumption,
                capacity * MIN_CONSUMPTION_PERCENTAGE * hours,
            ),
            max(
                capacity * ANOMALY_FLOOR_FRACTION,
                capacity * MAX_CONSUMPTION_PERCENTAGE * hours,
            ),
        )

    def _note_new_readings(self, tanks: dict[str, Tank], now: datetime) -> None:
        for tank_id, tank in tanks.items():
            if tank.reading is None:
                continue
            reading = tank.reading.isoformat()
            last = self._last_reading.get(tank_id)
            if last is not None and last != reading:
                history = self._appearances.setdefault(tank_id, [])
                history.append(appearance_time(self._last_poll, now).isoformat())
                del history[:-HISTORY_SIZE]
            self._last_reading[tank_id] = reading
        self._last_poll = now

    def _next_interval(self, tanks: dict[str, Tank], now: datetime) -> timedelta:
        if not self.config_entry.options.get(CONF_ADAPTIVE_POLLING, True):
            return self._poll_interval
        delays = []
        for tank_id in tanks:
            seen = [
                parsed
                for text in self._appearances.get(tank_id, [])
                if (parsed := dt_util.parse_datetime(text)) is not None
            ]
            delay = delay_until_next_poll(seen, now, self._poll_interval)
            if delay is not None:
                delays.append(delay)
        return min(delays, default=self._poll_interval)

    def _stored_state(self) -> dict[str, Any]:
        return {
            "consumption_totals": self._totals,
            "previous_readings": self._previous_volume,
            "previous_reading_times": self._volume_since,
            "consumption_ramps": self._ramps,
            "reading_appearances": self._appearances,
            "last_reading": self._last_reading,
            "last_poll": self._last_poll.isoformat() if self._last_poll else None,
        }

    def consumption_total(self, tank_id: str) -> float:
        """Return the running total in the region's energy unit."""
        return self._totals.get(tank_id, 0.0)

    def smoothed_total(self, tank_id: str, now: datetime) -> float:
        """
        Return the running total with each step spread over its duration.

        The ramp trails the real total: it starts at the total before the
        latest step and reaches the current total after as long as that step
        took to accumulate. It never passes the current total, so it only
        rises.
        """
        total = self._totals.get(tank_id, 0.0)
        ramp = self._ramps.get(tank_id)
        if not ramp or not ramp["rate_per_hour"]:
            return total
        hours = max(0.0, (now.timestamp() - ramp["time"]) / _HOUR)
        return ramp["start"] + min(ramp["rate_per_hour"] * hours, ramp["step"])

    def consumption_rate(self, tank_id: str, now: datetime) -> float | None:
        """
        Energy per hour over the latest step.

        Once the next step is later than the last one took, the rate falls,
        so a tank that stops being used does not keep its old rate.
        """
        ramp = self._ramps.get(tank_id)
        if not ramp:
            return None
        hours = (now.timestamp() - ramp["time"]) / _HOUR
        if hours <= 0:
            return ramp["rate_per_hour"]
        return min(ramp["rate_per_hour"], ramp["step"] / hours)

    def tracked_tank_ids(self) -> set[str]:
        """Every tank with stored state, including ones no longer listed."""
        return {
            *self._totals,
            *self._previous_volume,
            *self._volume_since,
            *self._ramps,
            *self._appearances,
            *self._last_reading,
        }

    def diagnostics(self) -> dict[str, Any]:
        """Return internal state for the diagnostics download."""
        return {
            "poll_interval": str(self._poll_interval),
            "next_poll_in": str(self.update_interval),
            "last_success": self._last_success.isoformat()
            if self._last_success
            else None,
            **self._stored_state(),
        }


def _ramp_from_projection(old: dict[str, float]) -> dict[str, float]:
    """
    Convert a ramp stored by 1.5.

    1.5 projected each step ahead of the total, which could make the smoothed
    total drop at the next reading. Rebasing it to trail the total costs one
    step once, instead of a drop at every reading.
    """
    return {
        "time": old["time"],
        "start": old["total_at_transition"] - old["projection_cap"],
        "step": old["projection_cap"],
        "rate_per_hour": old["rate_per_hour"],
    }
