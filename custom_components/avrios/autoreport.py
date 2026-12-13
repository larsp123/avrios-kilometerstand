"""Report the odometer automatically after a charging session ends."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from homeassistant.components import persistent_notification
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfLength,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import DistanceConverter

from .const import (
    CONF_MIN_CONNECTED_MINUTES,
    CONF_ODOMETER_ENTITY,
    CONF_REFRESH_BUTTON,
    CONF_TRIGGER_ENTITY,
    CONF_WAIT_MINUTES,
    DEFAULT_MIN_CONNECTED_MINUTES,
    DEFAULT_WAIT_MINUTES,
    DOMAIN,
)
from .coordinator import AvriosConfigEntry, AvriosCoordinator

_LOGGER = logging.getLogger(__name__)

POLL_SECONDS = 15


def odometer_km(state: State | None) -> float | None:
    """Return the odometer state in kilometres, or None if not usable."""
    if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE, ""):
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    if value <= 0:
        return None
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    if (
        unit
        and unit != UnitOfLength.KILOMETERS
        and unit in DistanceConverter.VALID_UNITS
    ):
        value = DistanceConverter.convert(value, unit, UnitOfLength.KILOMETERS)
    return value


class AutoReporter:
    """Watches the charging trigger and reports the odometer afterwards."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: AvriosConfigEntry,
        coordinator: AvriosCoordinator,
    ) -> None:
        """Initialize."""
        self.hass = hass
        self.entry = entry
        self.coordinator = coordinator
        options = entry.options
        self.odometer_entity: str = options[CONF_ODOMETER_ENTITY]
        self.trigger_entity: str = options[CONF_TRIGGER_ENTITY]
        self.refresh_button: str | None = options.get(CONF_REFRESH_BUTTON) or None
        self.wait = timedelta(
            minutes=float(options.get(CONF_WAIT_MINUTES, DEFAULT_WAIT_MINUTES))
        )
        self.min_connected = timedelta(
            minutes=float(
                options.get(CONF_MIN_CONNECTED_MINUTES, DEFAULT_MIN_CONNECTED_MINUTES)
            )
        )
        self._task: asyncio.Task[None] | None = None
        self._notification_id = f"{DOMAIN}_{entry.entry_id}_autoreport"

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Start listening; returns the unsubscribe callback."""
        return async_track_state_change_event(
            self.hass, [self.trigger_entity], self._handle_trigger
        )

    @callback
    def _handle_trigger(self, event: Event[EventStateChangedData]) -> None:
        old = event.data["old_state"]
        new = event.data["new_state"]
        if old is None or new is None:
            return
        if old.state != STATE_ON or new.state != STATE_OFF:
            return
        connected_for = new.last_changed - old.last_changed
        if connected_for < self.min_connected:
            _LOGGER.debug(
                "%s was only on for %s, not reporting",
                self.trigger_entity,
                connected_for,
            )
            return
        if self._task and not self._task.done():
            _LOGGER.debug("Auto report already running")
            return
        self._task = self.entry.async_create_background_task(
            self.hass,
            self.async_run(new.last_changed),
            name=f"{DOMAIN} auto report {self.entry.entry_id}",
        )

    async def _async_wait_for_odometer(self, since: datetime) -> float | None:
        """Wait for a fresh odometer value, fall back to the last valid one."""
        deadline = dt_util.utcnow() + self.wait
        while True:
            state = self.hass.states.get(self.odometer_entity)
            value = odometer_km(state)
            if value is not None and state is not None and state.last_updated >= since:
                return value
            if dt_util.utcnow() >= deadline:
                return value
            await asyncio.sleep(POLL_SECONDS)

    async def async_run(self, since: datetime) -> None:
        """Fetch the odometer and report it."""
        if self.refresh_button:
            try:
                await self.hass.services.async_call(
                    "button", "press", {"entity_id": self.refresh_button}, blocking=True
                )
            except Exception as err:  # noqa: BLE001 - vehicle integrations raise anything
                _LOGGER.warning("Could not press %s: %s", self.refresh_button, err)

        value = await self._async_wait_for_odometer(since)
        if value is None:
            self._notify(
                "Ladevorgang beendet, aber "
                f"`{self.odometer_entity}` liefert keinen gültigen Kilometerstand. "
                "Der Kilometerstand wurde nicht an Avrios gemeldet."
            )
            return

        try:
            result = await self.coordinator.async_report(value, source="auto")
        except HomeAssistantError as err:
            self._notify(
                f"Kilometerstand {int(round(value))} km konnte nicht an Avrios "
                f"gemeldet werden: {err}"
            )
            return

        persistent_notification.async_dismiss(self.hass, self._notification_id)
        if result.reported:
            _LOGGER.info("Auto report: %s km sent to Avrios", result.value)
        else:
            _LOGGER.debug("Auto report skipped: %s", result.reason)

    @callback
    def _notify(self, message: str) -> None:
        _LOGGER.warning(message)
        persistent_notification.async_create(
            self.hass, message, title="Avrios", notification_id=self._notification_id
        )
