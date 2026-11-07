"""Base entity for Superior Plus Propane."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import ATTRIBUTION, DOMAIN
from .coordinator import SuperiorPlusPropaneDataUpdateCoordinator

if TYPE_CHECKING:
    from .data import Tank


def tank_unique_id(tank: Tank, key: str) -> str:
    """Return the unique ID of a tank's entity, part of every registry entry."""
    prefix = f"{DOMAIN}_{tank.customer_number}" if tank.customer_number else DOMAIN
    return f"{prefix}_{tank.tank_id}_{key}"


class SuperiorPlusPropaneEntity(
    CoordinatorEntity[SuperiorPlusPropaneDataUpdateCoordinator],
):
    """An entity belonging to one tank's device."""

    _attr_attribution = ATTRIBUTION
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SuperiorPlusPropaneDataUpdateCoordinator,
        tank: Tank,
        key: str,
    ) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self.tank_id = tank.tank_id
        self._attr_unique_id = tank_unique_id(tank, key)

        region_config = coordinator.region_config
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"tank_{tank.tank_id}")},
            name=tank.name,
            manufacturer=region_config.manufacturer,
            model=(
                f"{tank.capacity:g} {region_config.volume_unit} Tank"
                if tank.capacity
                else "Propane Tank"
            ),
            serial_number=tank.serial_number,
        )

    @property
    def tank(self) -> Tank | None:
        """The tank's latest data, or None if the portal stopped listing it."""
        return self.coordinator.data.tanks.get(self.tank_id)

    @property
    def available(self) -> bool:
        """Return True if the tank was in the last successful poll."""
        return super().available and self.tank is not None
