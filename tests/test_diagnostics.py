"""Tests for the Avrios diagnostics."""

from datetime import UTC, datetime
import json
from unittest.mock import patch

from custom_components.avrios.api import AvriosUsage
from custom_components.avrios.const import (
    CONF_MAPPING_UUID,
    CONF_REFRESH_TOKEN,
    CONF_VEHICLE_NAME,
    DOMAIN,
)
from custom_components.avrios.diagnostics import async_get_config_entry_diagnostics
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

MAPPING = "0b5c2f6e-1d2a-4f7b-9a1e-3c4d5e6f7a8b"
TOKEN = "secret-refresh-token-value"
PLATE = "AB-CD 123E"


async def test_diagnostics_redact_secrets(hass: HomeAssistant) -> None:
    """Token, plate and unknown answer values never show up."""
    raw = {
        "lastVehicleUsage": {
            "usageValue": 48000,
            "vehicleName": PLATE,
            "driverName": "Max Mustermann",
            "costCentre": "4711-geheim",
        },
        "history": [{"licensePlate": PLATE}],
        "empty": [],
        "deep": {"a": {"b": {"c": {"d": {"e": "x"}}}}},
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MAPPING,
        title=f"Tesla Model Y ({PLATE})",
        data={
            CONF_REFRESH_TOKEN: TOKEN,
            CONF_MAPPING_UUID: MAPPING,
            CONF_VEHICLE_NAME: "Tesla Model Y",
        },
    )
    entry.add_to_hass(hass)
    with patch("custom_components.avrios.AvriosClient", autospec=True) as cls:
        cls.return_value.async_get_last_usage.return_value = AvriosUsage(
            value=48000,
            date=datetime(2026, 11, 1, tzinfo=UTC),
            usage_type="MILEAGE",
            vehicle_name=PLATE,
            raw=raw,
        )
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    diag = await async_get_config_entry_diagnostics(hass, entry)
    dumped = json.dumps(diag, default=str)
    for secret in (TOKEN, PLATE, "Mustermann", "4711", "Tesla Model Y"):
        assert secret not in dumped, secret

    assert diag["entry"]["data"][CONF_REFRESH_TOKEN] == "**REDACTED**"
    assert diag["entry"]["data"][CONF_MAPPING_UUID] == MAPPING
    assert diag["usage"]["value"] == 48000
    assert diag["usage"]["raw_structure"] == {
        "lastVehicleUsage": {
            "usageValue": "int",
            "vehicleName": "**REDACTED**",
            "driverName": "**REDACTED**",
            "costCentre": "str",
        },
        "history": [{"licensePlate": "**REDACTED**"}],
        "empty": [],
        "deep": {"a": {"b": {"c": {"d": "..."}}}},
    }
    assert diag["coordinator"]["last_update_success"] is True
    assert diag["coordinator"]["last_result"] is None
    assert diag["autoreport_enabled"] is False
