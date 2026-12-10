"""Button to report the current odometer manually."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import AvriosConfigEntry, AvriosCoordinator
from .entity import AvriosEntity

# Reports go to Avrios one at a time
PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AvriosConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the button."""
    async_add_entities([AvriosReportButton(entry.runtime_data.coordinator)])


class AvriosReportButton(AvriosEntity, ButtonEntity):
    """Report the odometer entity value now."""

    def __init__(self, coordinator: AvriosCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator, "report_now")

    async def async_press(self) -> None:
        """Send the current odometer value."""
        # Imported lazily to avoid a circular import
        from . import mileage_from_entity  # noqa: PLC0415

        entry = self.coordinator.config_entry
        await self.coordinator.async_report(
            mileage_from_entity(self.hass, entry), source="button"
        )
