"""Tests for the Avrios config and options flow."""

from unittest.mock import AsyncMock, patch

from custom_components.avrios.api import AvriosAuthError, AvriosBlockedError, AvriosVehicle
from custom_components.avrios.const import (
    CONF_MAPPING_UUID,
    CONF_MIN_CONNECTED_MINUTES,
    CONF_ODOMETER_ENTITY,
    CONF_REFRESH_TOKEN,
    CONF_TRIGGER_ENTITY,
    CONF_WAIT_MINUTES,
    DOMAIN,
)
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

MAPPING = "0b5c2f6e-1d2a-4f7b-9a1e-3c4d5e6f7a8b"
MAPPING_2 = "1b5c2f6e-1d2a-4f7b-9a1e-3c4d5e6f7a8b"
VALIDATE = "custom_components.avrios.config_flow.validate_token"
SETUP = "custom_components.avrios.async_setup_entry"


async def test_single_vehicle(hass: HomeAssistant) -> None:
    """One vehicle creates the entry directly with the rotated token."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    with (
        patch(
            VALIDATE,
            AsyncMock(return_value=("rotated", [AvriosVehicle(MAPPING, "Tesla", "GC-X 1")])),
        ),
        patch(SETUP, return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_REFRESH_TOKEN: "app.rt=original"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Tesla (GC-X 1)"
    assert result["data"][CONF_REFRESH_TOKEN] == "rotated"
    assert result["data"][CONF_MAPPING_UUID] == MAPPING
    assert result["result"].unique_id == MAPPING


async def test_multiple_vehicles(hass: HomeAssistant) -> None:
    """Several vehicles lead to a selection step."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    vehicles = [AvriosVehicle(MAPPING, "Tesla"), AvriosVehicle(MAPPING_2, "Pool")]
    with patch(VALIDATE, AsyncMock(return_value=("tok", vehicles))):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_REFRESH_TOKEN: "tok"}
        )
    assert result["step_id"] == "vehicle"
    with patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"vehicle": MAPPING_2}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_MAPPING_UUID] == MAPPING_2


async def test_errors_and_manual_uuid(hass: HomeAssistant) -> None:
    """Errors are shown and a manual URL is reduced to the uuid."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(VALIDATE, AsyncMock(side_effect=AvriosAuthError)):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_REFRESH_TOKEN: "bad"}
        )
    assert result["errors"] == {"base": "invalid_auth"}

    with patch(VALIDATE, AsyncMock(side_effect=AvriosBlockedError)):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_REFRESH_TOKEN: "bad"}
        )
    assert result["errors"] == {"base": "blocked"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_REFRESH_TOKEN: "tok", CONF_MAPPING_UUID: "no-uuid"}
    )
    assert result["errors"] == {CONF_MAPPING_UUID: "invalid_uuid"}

    mock = AsyncMock(return_value=("tok", [AvriosVehicle(MAPPING, "Tesla")]))
    with patch(VALIDATE, mock), patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_REFRESH_TOKEN: "tok",
                CONF_MAPPING_UUID: f"https://app.avrios.com/driver-dashboard/mileages/{MAPPING}",
            },
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock.call_args.args[2] == MAPPING


async def test_reauth(hass: HomeAssistant) -> None:
    """Reauth stores the new token."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MAPPING,
        title="Tesla",
        data={CONF_REFRESH_TOKEN: "old", CONF_MAPPING_UUID: MAPPING},
    )
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    with (
        patch(VALIDATE, AsyncMock(return_value=("new-rotated", []))),
        patch(SETUP, return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_REFRESH_TOKEN: "new"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_REFRESH_TOKEN] == "new-rotated"


async def test_options(hass: HomeAssistant) -> None:
    """Options require an odometer when a trigger is set."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MAPPING,
        data={CONF_REFRESH_TOKEN: "tok", CONF_MAPPING_UUID: MAPPING},
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_TRIGGER_ENTITY: "binary_sensor.evcc_carport_connected",
            CONF_WAIT_MINUTES: 10,
            CONF_MIN_CONNECTED_MINUTES: 5,
        },
    )
    assert result["errors"] == {CONF_ODOMETER_ENTITY: "odometer_required"}
    with patch(SETUP, return_value=True):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {
                CONF_ODOMETER_ENTITY: "sensor.jarvis_odometer",
                CONF_TRIGGER_ENTITY: "binary_sensor.evcc_carport_connected",
                CONF_WAIT_MINUTES: 10,
                CONF_MIN_CONNECTED_MINUTES: 5,
            },
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_ODOMETER_ENTITY] == "sensor.jarvis_odometer"
