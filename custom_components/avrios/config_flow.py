"""Config flow for the Avrios integration."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    AvriosAuthError,
    AvriosBlockedError,
    AvriosClient,
    AvriosError,
    AvriosVehicle,
)
from .const import (
    CONF_MAPPING_UUID,
    CONF_MAX_INCREASE,
    CONF_MIN_CONNECTED_MINUTES,
    CONF_ODOMETER_ENTITY,
    CONF_REFRESH_BUTTON,
    CONF_REFRESH_TOKEN,
    CONF_TRIGGER_ENTITY,
    CONF_VEHICLE_NAME,
    CONF_WAIT_MINUTES,
    DEFAULT_MAX_INCREASE,
    DEFAULT_MIN_CONNECTED_MINUTES,
    DEFAULT_WAIT_MINUTES,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)
CONF_VEHICLE = "vehicle"

TOKEN_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def clean_token(value: str) -> str:
    """Accept the bare cookie value as well as 'app.rt=...' copies."""
    token = value.strip().strip(";").strip()
    for part in token.split(";"):
        part = part.strip()
        if part.startswith("app.rt="):
            token = part.removeprefix("app.rt=")
            break
    return token.strip().strip('"').strip("'")


def extract_uuid(value: str | None) -> str | None:
    """Take a mapping uuid or the mileage report URL that contains it."""
    if not value:
        return None
    match = UUID_RE.search(value)
    return match.group(0).lower() if match else None


async def validate_token(
    flow: ConfigFlow, token: str, mapping_uuid: str | None
) -> tuple[str, list[AvriosVehicle]]:
    """Check the token and return the (rotated) token plus the vehicles."""
    # Imported here to avoid a circular import at module load
    from . import create_session  # noqa: PLC0415

    session = create_session(flow.hass)
    try:
        client = AvriosClient(session, token)
        await client.async_refresh()
        if mapping_uuid:
            usage = await client.async_get_last_usage(mapping_uuid)
            vehicles = [
                AvriosVehicle(
                    mapping_uuid=mapping_uuid, name=usage.vehicle_name or "Fahrzeug"
                )
            ]
        else:
            vehicles = await client.async_get_vehicles()
        return client.refresh_token, vehicles
    finally:
        await session.close()


def _error_key(err: Exception) -> str:
    if isinstance(err, AvriosAuthError):
        return "invalid_auth"
    if isinstance(err, AvriosBlockedError):
        return "blocked"
    if isinstance(err, AvriosError):
        return "cannot_connect"
    return "unknown"


class AvriosConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Avrios."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize."""
        self._token: str | None = None
        self._vehicles: list[AvriosVehicle] = []

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> AvriosOptionsFlow:
        """Return the options flow."""
        return AvriosOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the refresh token."""
        errors: dict[str, str] = {}
        if user_input is not None:
            token = clean_token(user_input[CONF_REFRESH_TOKEN])
            mapping_input = user_input.get(CONF_MAPPING_UUID)
            mapping_uuid = extract_uuid(mapping_input)
            if mapping_input and not mapping_uuid:
                errors[CONF_MAPPING_UUID] = "invalid_uuid"
            else:
                try:
                    token, vehicles = await validate_token(self, token, mapping_uuid)
                except Exception as err:  # noqa: BLE001
                    errors["base"] = _error_key(err)
                    if errors["base"] == "unknown":
                        _LOGGER.exception("Unexpected error while validating the token")
                else:
                    self._token = token
                    if not vehicles:
                        errors["base"] = "no_vehicle"
                    elif len(vehicles) == 1:
                        return await self._async_create(vehicles[0])
                    else:
                        self._vehicles = vehicles
                        return await self.async_step_vehicle()

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_REFRESH_TOKEN): TOKEN_SELECTOR,
                        vol.Optional(CONF_MAPPING_UUID): str,
                    }
                ),
                {CONF_MAPPING_UUID: (user_input or {}).get(CONF_MAPPING_UUID)},
            ),
            errors=errors,
        )

    async def async_step_vehicle(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose one of several assigned vehicles."""
        if user_input is not None:
            vehicle = next(
                v for v in self._vehicles if v.mapping_uuid == user_input[CONF_VEHICLE]
            )
            return await self._async_create(vehicle)
        return self.async_show_form(
            step_id="vehicle",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_VEHICLE): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value=v.mapping_uuid, label=v.label)
                                for v in self._vehicles
                            ]
                        )
                    )
                }
            ),
        )

    async def _async_create(self, vehicle: AvriosVehicle) -> ConfigFlowResult:
        await self.async_set_unique_id(vehicle.mapping_uuid)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=vehicle.label,
            data={
                CONF_REFRESH_TOKEN: self._token,
                CONF_MAPPING_UUID: vehicle.mapping_uuid,
                CONF_VEHICLE_NAME: vehicle.name,
            },
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start re-authentication."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new refresh token after it expired."""
        return await self._async_replace_token(
            "reauth_confirm", self._get_reauth_entry(), user_input
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Replace the token without removing the integration.

        The vehicle stays the same: it is the unique id of the entry and the
        entities hang off it. A different vehicle is a new entry.
        """
        return await self._async_replace_token(
            "reconfigure", self._get_reconfigure_entry(), user_input
        )

    async def _async_replace_token(
        self, step_id: str, entry: ConfigEntry, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """Validate a new token against the entry's vehicle and store it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                token, _ = await validate_token(
                    self,
                    clean_token(user_input[CONF_REFRESH_TOKEN]),
                    entry.data[CONF_MAPPING_UUID],
                )
            except Exception as err:  # noqa: BLE001
                errors["base"] = _error_key(err)
                if errors["base"] == "unknown":
                    _LOGGER.exception("Unexpected error while validating the token")
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_REFRESH_TOKEN: token}
                )
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema({vol.Required(CONF_REFRESH_TOKEN): TOKEN_SELECTOR}),
            description_placeholders={"vehicle": entry.title},
            errors=errors,
        )


class AvriosOptionsFlow(OptionsFlowWithReload):
    """Configure the automatic report after charging."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(CONF_TRIGGER_ENTITY) and not user_input.get(
                CONF_ODOMETER_ENTITY
            ):
                errors[CONF_ODOMETER_ENTITY] = "odometer_required"
            else:
                return self.async_create_entry(data=user_input)

        schema = vol.Schema(
            {
                vol.Optional(CONF_ODOMETER_ENTITY): EntitySelector(
                    EntitySelectorConfig(
                        domain="sensor", device_class=SensorDeviceClass.DISTANCE
                    )
                ),
                vol.Optional(CONF_TRIGGER_ENTITY): EntitySelector(
                    EntitySelectorConfig(domain="binary_sensor")
                ),
                vol.Optional(CONF_REFRESH_BUTTON): EntitySelector(
                    EntitySelectorConfig(domain="button")
                ),
                vol.Required(
                    CONF_WAIT_MINUTES, default=DEFAULT_WAIT_MINUTES
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=1,
                        max=60,
                        step=1,
                        unit_of_measurement="min",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_MIN_CONNECTED_MINUTES, default=DEFAULT_MIN_CONNECTED_MINUTES
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        max=120,
                        step=1,
                        unit_of_measurement="min",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_MAX_INCREASE, default=DEFAULT_MAX_INCREASE
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        max=100_000,
                        step=100,
                        unit_of_measurement="km",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or self.config_entry.options
            ),
            errors=errors,
        )
