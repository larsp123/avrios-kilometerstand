"""Tests for the Avrios config and options flow."""

from unittest.mock import AsyncMock, patch

import pytest

from custom_components.avrios.api import (
    AvriosApiError,
    AvriosAuthError,
    AvriosBlockedError,
    AvriosUsage,
    AvriosVehicle,
)
from custom_components.avrios.config_flow import AvriosConfigFlow, validate_token
from custom_components.avrios.const import (
    CONF_MAPPING_UUID,
    CONF_MAX_INCREASE,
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
CLIENT = "custom_components.avrios.config_flow.AvriosClient"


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


async def test_no_vehicle_and_unknown_error(hass: HomeAssistant) -> None:
    """No assigned vehicle and unexpected errors are reported in the form."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(VALIDATE, AsyncMock(return_value=("tok", []))):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_REFRESH_TOKEN: "tok"}
        )
    assert result["errors"] == {"base": "no_vehicle"}

    with patch(VALIDATE, AsyncMock(side_effect=AvriosApiError("boom"))):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_REFRESH_TOKEN: "tok"}
        )
    assert result["errors"] == {"base": "cannot_connect"}

    with patch(VALIDATE, AsyncMock(side_effect=RuntimeError)):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_REFRESH_TOKEN: "tok"}
        )
    assert result["errors"] == {"base": "unknown"}


async def test_already_configured(hass: HomeAssistant) -> None:
    """The same vehicle cannot be added twice."""
    MockConfigEntry(domain=DOMAIN, unique_id=MAPPING, data={}).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch(VALIDATE, AsyncMock(return_value=("tok", [AvriosVehicle(MAPPING, "T")]))):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_REFRESH_TOKEN: "tok"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_validate_token(hass: HomeAssistant) -> None:
    """validate_token refreshes, lists vehicles and always closes its session."""
    flow = AvriosConfigFlow()
    flow.hass = hass
    with patch(CLIENT, autospec=True) as cls:
        client = cls.return_value
        client.refresh_token = "rotated"
        client.async_get_vehicles = AsyncMock(
            return_value=[AvriosVehicle(MAPPING, "Tesla")]
        )
        token, vehicles = await validate_token(flow, "tok", None)
        assert token == "rotated"
        assert vehicles[0].mapping_uuid == MAPPING
        client.async_refresh.assert_awaited_once()

        # with a manual id the vehicle is read from its last usage
        client.async_get_last_usage = AsyncMock(
            return_value=AvriosUsage(value=1, date=None, vehicle_name="GC-X 1")
        )
        _, vehicles = await validate_token(flow, "tok", MAPPING_2)
        assert vehicles == [AvriosVehicle(MAPPING_2, "GC-X 1")]

        client.async_refresh.side_effect = AvriosAuthError
        with pytest.raises(AvriosAuthError):
            await validate_token(flow, "tok", None)


async def test_reauth_error(hass: HomeAssistant) -> None:
    """A rejected token keeps the reauth form open."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MAPPING,
        title="Tesla",
        data={CONF_REFRESH_TOKEN: "old", CONF_MAPPING_UUID: MAPPING},
    )
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    with patch(VALIDATE, AsyncMock(side_effect=AvriosAuthError)):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_REFRESH_TOKEN: "bad"}
        )
    assert result["errors"] == {"base": "invalid_auth"}
    with patch(VALIDATE, AsyncMock(side_effect=RuntimeError)):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_REFRESH_TOKEN: "bad"}
        )
    assert result["errors"] == {"base": "unknown"}
    assert entry.data[CONF_REFRESH_TOKEN] == "old"


async def test_options_max_increase(hass: HomeAssistant) -> None:
    """The plausibility limit is stored with the options."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MAPPING,
        data={CONF_REFRESH_TOKEN: "tok", CONF_MAPPING_UUID: MAPPING},
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    with patch(SETUP, return_value=True):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {CONF_WAIT_MINUTES: 10, CONF_MIN_CONNECTED_MINUTES: 5, CONF_MAX_INCREASE: 3000},
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_MAX_INCREASE] == 3000


async def test_reconfigure(hass: HomeAssistant) -> None:
    """The token can be replaced without removing the entry."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MAPPING,
        title="Tesla",
        data={CONF_REFRESH_TOKEN: "old", CONF_MAPPING_UUID: MAPPING},
    )
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"

    with patch(VALIDATE, AsyncMock(side_effect=AvriosBlockedError)):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_REFRESH_TOKEN: "x"}
        )
    assert result["errors"] == {"base": "blocked"}

    mock = AsyncMock(return_value=("new-rotated", []))
    with patch(VALIDATE, mock), patch(SETUP, return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_REFRESH_TOKEN: "app.rt=new"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_REFRESH_TOKEN] == "new-rotated"
    # validated against the vehicle of this entry, with the cleaned token
    assert mock.call_args.args[1:] == ("new", MAPPING)
