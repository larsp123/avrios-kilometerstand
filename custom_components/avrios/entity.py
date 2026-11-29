"""Base entity for Avrios."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_VEHICLE_NAME, DOMAIN
from .coordinator import AvriosCoordinator


class AvriosEntity(CoordinatorEntity[AvriosCoordinator]):
    """Common device info for all Avrios entities."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: AvriosCoordinator, key: str) -> None:
        """Initialize."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{coordinator.mapping_uuid}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.mapping_uuid)},
            name=f"Avrios {entry.data.get(CONF_VEHICLE_NAME) or entry.title}",
            manufacturer="Avrios / Shiftmove",
            model="Fahrer-App",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url="https://app.avrios.com/driver-dashboard/my-vehicle",
        )
