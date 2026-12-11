"""Constants for superior_plus_propane."""

from __future__ import annotations

from datetime import timedelta
from enum import StrEnum
from logging import Logger, getLogger

LOGGER: Logger = getLogger(__package__)

DOMAIN = "superior_plus_propane"
ATTRIBUTION = "Data provided by Superior Plus Propane"

# Config entry data
CONF_REGION = "region"
# Entry ID of a superior_propane entry this entry takes over on first setup
CONF_IMPORT_FROM = "import_from"

# Config entry options
CONF_UPDATE_INTERVAL = "update_interval"
CONF_ADAPTIVE_POLLING = "adaptive_polling"
CONF_INCLUDE_UNMONITORED = "include_unmonitored_tanks"
CONF_ADAPTIVE_THRESHOLDS = "adaptive_thresholds"
CONF_MIN_THRESHOLD = "min_consumption_threshold"
CONF_MAX_THRESHOLD = "max_consumption_threshold"
OPTION_KEYS = (
    CONF_UPDATE_INTERVAL,
    CONF_ADAPTIVE_POLLING,
    CONF_INCLUDE_UNMONITORED,
    CONF_ADAPTIVE_THRESHOLDS,
    CONF_MIN_THRESHOLD,
    CONF_MAX_THRESHOLD,
)

# Consumption threshold defaults (fractions of tank capacity per hour)
MIN_CONSUMPTION_PERCENTAGE = 0.0001  # 0.01% of tank per hour (pilot lights)
# 10% of the tank per day. Heavy winter use is a few percent a day, so a
# larger drop points at a bad reading. Gauges report in 1% steps, so a drop
# soon after the previous one is allowed at least two steps.
MAX_CONSUMPTION_PERCENTAGE = 0.10 / 24
ANOMALY_FLOOR_FRACTION = 0.02

# Allowed gap between the reported volume and level x capacity, as a fraction
# of capacity. Measured against capacity rather than the expected volume, so
# integer rounding near an empty tank does not flag good data.
DATA_VALIDATION_TOLERANCE = 0.05

# A volume increase smaller than this fraction of capacity is gauge noise,
# not a delivery. Treating it as a refill would count the noise as
# consumption again when the gauge settles back.
REFILL_MIN_FRACTION = 0.05

# How long the last good data is served when the portal cannot be reached
MAX_STALE_DATA = timedelta(hours=4)
MAINTENANCE_RETRY_INTERVAL = timedelta(hours=1)


class DataQuality(StrEnum):
    """Result of the consistency checks on one tank reading."""

    GOOD = "good"
    INVALID_TANK_SIZE = "invalid_tank_size"
    INVALID_LEVEL = "invalid_level"
    INCONSISTENT_VALUES = "inconsistent_values"


class DeliveryStatus(StrEnum):
    """Where the tank's next delivery stands."""

    NO_ORDER = "no_order"
    SCHEDULING = "scheduling"
    SCHEDULED = "scheduled"
    DELIVERED = "delivered"
