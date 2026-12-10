"""Report the vehicle mileage to Avrios (Shiftmove) after charging."""

from __future__ import annotations

import logging

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .api import AvriosClient
from .autoreport import AutoReporter, odometer_km
from .const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_DATE,
    ATTR_MILEAGE,
    CONF_ODOMETER_ENTITY,
    CONF_REFRESH_TOKEN,
    CONF_TRIGGER_ENTITY,
    DOMAIN,
    MAX_MILEAGE,
    SERVICE_REPORT_MILEAGE,
)
from .coordinator import AvriosConfigEntry, AvriosCoordinator, AvriosRuntimeData

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SERVICE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_MILEAGE): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=MAX_MILEAGE)
        ),
        vol.Optional(ATTR_DATE): cv.datetime,
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
    }
)


def create_session(hass: HomeAssistant) -> aiohttp.ClientSession:
    """Session without cookie jar: tokens are sent explicitly."""
    return async_create_clientsession(hass, cookie_jar=aiohttp.DummyCookieJar())


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration services."""

    async def _report(call: ServiceCall) -> ServiceResponse:
        entries: list[AvriosConfigEntry] = [
            entry
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
        ]
        entry_id = call.data.get(ATTR_CONFIG_ENTRY_ID)
        if entry_id:
            entries = [entry for entry in entries if entry.entry_id == entry_id]
        if len(entries) != 1:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="select_entry"
            )
        entry = entries[0]
        mileage = call.data.get(ATTR_MILEAGE)
        if mileage is None:
            mileage = mileage_from_entity(hass, entry)
        when = call.data.get(ATTR_DATE)
        if when is not None:
            when = dt_util.as_utc(
                when
                if when.tzinfo
                else when.replace(tzinfo=dt_util.get_default_time_zone())
            )
        result = await entry.runtime_data.coordinator.async_report(
            mileage, when, source="service"
        )
        return {
            "reported": result.reported,
            "mileage": result.value,
            "previous": result.previous,
            "reason": result.reason,
        }

    hass.services.async_register(
        DOMAIN,
        SERVICE_REPORT_MILEAGE,
        _report,
        schema=SERVICE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    return True


@callback
def mileage_from_entity(hass: HomeAssistant, entry: AvriosConfigEntry) -> float:
    """Read the odometer entity configured in the options."""
    entity_id = entry.options.get(CONF_ODOMETER_ENTITY)
    if not entity_id:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_odometer_entity"
        )
    value = odometer_km(hass.states.get(entity_id))
    if value is None:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="odometer_unavailable",
            translation_placeholders={"entity_id": entity_id},
        )
    return value


async def async_setup_entry(hass: HomeAssistant, entry: AvriosConfigEntry) -> bool:
    """Set up Avrios from a config entry."""
    session = create_session(hass)

    @callback
    def _store_refresh_token(token: str) -> None:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_REFRESH_TOKEN: token}
        )

    client = AvriosClient(session, entry.data[CONF_REFRESH_TOKEN], _store_refresh_token)
    coordinator = AvriosCoordinator(hass, entry, client)
    try:
        await coordinator.async_config_entry_first_refresh()
    except BaseException:
        await session.close()
        raise

    entry.runtime_data = AvriosRuntimeData(
        client=client, coordinator=coordinator, session=session
    )

    if entry.options.get(CONF_ODOMETER_ENTITY) and entry.options.get(
        CONF_TRIGGER_ENTITY
    ):
        reporter = AutoReporter(hass, entry, coordinator)
        entry.runtime_data.autoreporter = reporter
        entry.async_on_unload(reporter.async_start())

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AvriosConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.session.close()
    return unloaded
