"""Coordinator for the Avrios integration."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    AvriosAuthError,
    AvriosBlockedError,
    AvriosClient,
    AvriosError,
    AvriosUsage,
)
from .const import (
    CONF_MAPPING_UUID,
    CONF_MAX_INCREASE,
    DEFAULT_MAX_INCREASE,
    DOMAIN,
    EVENT_MILEAGE_REPORTED,
    MIN_MILEAGE,
    UPDATE_INTERVAL,
)

if TYPE_CHECKING:
    import aiohttp

    from .autoreport import AutoReporter

_LOGGER = logging.getLogger(__name__)

type AvriosConfigEntry = ConfigEntry[AvriosRuntimeData]


@dataclass
class AvriosRuntimeData:
    """Runtime data stored on the config entry."""

    client: AvriosClient
    coordinator: AvriosCoordinator
    session: aiohttp.ClientSession
    autoreporter: AutoReporter | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ReportResult:
    """Outcome of a report attempt."""

    reported: bool
    value: int
    previous: float | None
    reason: str | None = None


class AvriosCoordinator(DataUpdateCoordinator[AvriosUsage]):
    """Polls the last reported mileage and sends new ones."""

    config_entry: AvriosConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: AvriosConfigEntry, client: AvriosClient
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        self.mapping_uuid: str = entry.data[CONF_MAPPING_UUID]
        self.last_result: ReportResult | None = None
        self.last_attempt: datetime | None = None
        self._report_lock = asyncio.Lock()

    async def _async_update_data(self) -> AvriosUsage:
        try:
            return await self.client.async_get_last_usage(self.mapping_uuid)
        except AvriosAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="auth_failed"
            ) from err
        except AvriosBlockedError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="blocked"
            ) from err
        except AvriosError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    async def async_report(
        self,
        mileage: float,
        when: datetime | None = None,
        *,
        source: str = "manual",
    ) -> ReportResult:
        """Report a mileage unless it is not newer than the last known one.

        Button, action and the automatic report may run at the same time, so
        reports are serialised: the second one then sees the first as
        already reported instead of sending the value twice.
        """
        value = round(mileage)
        if value < MIN_MILEAGE:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="mileage_too_low",
                translation_placeholders={"value": str(value)},
            )
        async with self._report_lock:
            return await self._async_report_locked(value, when, source)

    async def _async_report_locked(
        self, value: int, when: datetime | None, source: str
    ) -> ReportResult:
        # Make sure we compare against the latest value known to Avrios.
        # async_refresh() does not raise; on failure self.data is stale.
        await self.async_refresh()
        if not self.last_update_success:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="refresh_failed"
            )
        previous = self.data.value if self.data else None
        self.last_attempt = dt_util.utcnow()

        if previous is not None and value < previous:
            result = ReportResult(False, value, previous, "lower_than_reported")
            self.last_result = result
            self.async_update_listeners()
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="mileage_lower",
                translation_placeholders={
                    "value": str(value),
                    "previous": str(round(previous)),
                },
            )
        if previous is not None and value == round(previous):
            result = ReportResult(False, value, previous, "unchanged")
            self.last_result = result
            self.async_update_listeners()
            _LOGGER.debug("Mileage %s already reported, nothing to do", value)
            return result
        max_increase = int(
            self.config_entry.options.get(CONF_MAX_INCREASE, DEFAULT_MAX_INCREASE)
        )
        if previous is not None and max_increase and value - previous > max_increase:
            # A too high value cannot be corrected from here: every correct
            # value afterwards would be rejected as lower than reported.
            result = ReportResult(False, value, previous, "implausible")
            self.last_result = result
            self.async_update_listeners()
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="mileage_implausible",
                translation_placeholders={
                    "value": str(value),
                    "previous": str(round(previous)),
                    "max_increase": str(max_increase),
                },
            )

        try:
            usage = await self.client.async_report_usage(
                self.mapping_uuid, value, when or dt_util.utcnow()
            )
        except AvriosAuthError as err:
            self.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="auth_failed"
            ) from err
        except AvriosBlockedError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="blocked"
            ) from err
        except AvriosError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="report_failed",
                translation_placeholders={"error": str(err)},
            ) from err

        result = ReportResult(True, value, previous)
        self.last_result = result
        if self.data is not None:
            usage.usage_type = usage.usage_type or self.data.usage_type
            usage.vehicle_name = usage.vehicle_name or self.data.vehicle_name
        self.async_set_updated_data(usage)
        self.hass.bus.async_fire(
            EVENT_MILEAGE_REPORTED,
            {
                "config_entry_id": self.config_entry.entry_id,
                "mileage": value,
                "previous": previous,
                "source": source,
            },
        )
        _LOGGER.info("Reported mileage %s km to Avrios (%s)", value, source)
        return result
