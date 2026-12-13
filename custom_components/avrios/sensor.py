"""Sensors for the Avrios integration."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory, UnitOfLength
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import AvriosConfigEntry, AvriosCoordinator
from .entity import AvriosEntity

# The coordinator fetches the data centrally
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AvriosConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    coordinator = entry.runtime_data.coordinator
    async_add_entities(
        [
            AvriosMileageSensor(coordinator),
            AvriosReportDateSensor(coordinator),
            AvriosLastAttemptSensor(coordinator),
        ]
    )


class AvriosMileageSensor(AvriosEntity, SensorEntity):
    """Last mileage known to Avrios."""

    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.KILOMETERS
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator: AvriosCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator, "reported_mileage")

    @property
    def native_value(self) -> float | None:
        """Return the reported mileage."""
        return self.coordinator.data.value if self.coordinator.data else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra attributes."""
        data = self.coordinator.data
        return {
            "usage_type": data.usage_type if data else None,
            "vehicle": data.vehicle_name if data else None,
        }


class AvriosReportDateSensor(AvriosEntity, SensorEntity):
    """Date of the last mileage known to Avrios."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: AvriosCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator, "reported_date")

    @property
    def native_value(self) -> datetime | None:
        """Return the report date."""
        return self.coordinator.data.date if self.coordinator.data else None


class AvriosLastAttemptSensor(AvriosEntity, SensorEntity):
    """Outcome of the last report attempt made by Home Assistant."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [  # noqa: RUF012
        "reported",
        "unchanged",
        "lower_than_reported",
        "implausible",
    ]
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: AvriosCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator, "last_attempt")

    @property
    def native_value(self) -> str | None:
        """Return the outcome."""
        result = self.coordinator.last_result
        if result is None:
            return None
        return "reported" if result.reported else result.reason

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return details."""
        result = self.coordinator.last_result
        return {
            "mileage": result.value if result else None,
            "previous": result.previous if result else None,
            "time": self.coordinator.last_attempt,
        }
