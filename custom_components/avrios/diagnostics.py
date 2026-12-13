"""Diagnostics for the Avrios integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_REFRESH_TOKEN, CONF_VEHICLE_NAME
from .coordinator import AvriosConfigEntry

# The refresh token grants access to the driver account. The licence plate
# and the vehicle name identify the company car and its driver.
TO_REDACT = {
    CONF_REFRESH_TOKEN,
    CONF_VEHICLE_NAME,
    "title",
    "vehicle_name",
    "vehicleName",
    "licensePlate",
    "licencePlate",
    "numberPlate",
    "plate",
    "driverName",
    "firstName",
    "lastName",
    "email",
}


def _structure(value: Any, depth: int = 0) -> Any:
    """Describe the shape of an API answer without any of its values.

    The raw answer may hold fields this integration does not know (driver,
    cost centre, ...). Only names and types are needed to debug an API change.
    """
    if depth > 4:
        return "..."
    if isinstance(value, dict):
        return {key: _structure(item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [_structure(value[0], depth + 1)] if value else []
    return type(value).__name__


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: AvriosConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    runtime = entry.runtime_data
    coordinator = runtime.coordinator
    usage = coordinator.data
    result = coordinator.last_result
    return async_redact_data(
        {
            "entry": {
                "title": entry.title,
                "data": dict(entry.data),
                "options": dict(entry.options),
            },
            "coordinator": {
                "last_update_success": coordinator.last_update_success,
                "update_interval": str(coordinator.update_interval),
                "last_attempt": coordinator.last_attempt,
                "last_result": {
                    "reported": result.reported,
                    "value": result.value,
                    "previous": result.previous,
                    "reason": result.reason,
                }
                if result
                else None,
            },
            "usage": {
                "value": usage.value,
                "date": usage.date,
                "usage_type": usage.usage_type,
                "vehicle_name": usage.vehicle_name,
                "raw_structure": _structure(usage.raw),
            }
            if usage
            else None,
            "autoreport_enabled": runtime.autoreporter is not None,
        },
        TO_REDACT,
    )
