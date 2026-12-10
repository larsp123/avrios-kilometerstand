"""Tests for setup, service, button and the automatic report."""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from freezegun.api import FrozenDateTimeFactory
import pytest
import voluptuous as vol

from custom_components.avrios.api import (
    AvriosApiError,
    AvriosAuthError,
    AvriosBlockedError,
    AvriosUsage,
)
from custom_components.avrios.autoreport import odometer_km
from custom_components.avrios.const import (
    CONF_MAPPING_UUID,
    CONF_MAX_INCREASE,
    CONF_MIN_CONNECTED_MINUTES,
    CONF_ODOMETER_ENTITY,
    CONF_REFRESH_BUTTON,
    CONF_REFRESH_TOKEN,
    CONF_TRIGGER_ENTITY,
    CONF_VEHICLE_NAME,
    CONF_WAIT_MINUTES,
    DOMAIN,
    EVENT_MILEAGE_REPORTED,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_capture_events

MAPPING = "0b5c2f6e-1d2a-4f7b-9a1e-3c4d5e6f7a8b"
ODO = "sensor.jarvis_odometer"
TRIGGER = "binary_sensor.evcc_carport_connected"


@pytest.fixture
def client() -> AsyncMock:
    """Patch the API client."""
    with patch("custom_components.avrios.AvriosClient", autospec=True) as cls:
        instance = cls.return_value
        instance.async_get_last_usage = AsyncMock(
            return_value=AvriosUsage(
                value=48000, date=datetime(2026, 11, 1, tzinfo=UTC), usage_type="MILEAGE"
            )
        )

        async def _report(mapping, value, when):
            return AvriosUsage(value=float(value), date=when)

        instance.async_report_usage = AsyncMock(side_effect=_report)
        yield instance


async def _setup(hass: HomeAssistant, options: dict | None = None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MAPPING,
        title="Tesla Model Y",
        data={
            CONF_REFRESH_TOKEN: "tok",
            CONF_MAPPING_UUID: MAPPING,
            CONF_VEHICLE_NAME: "Tesla Model Y",
        },
        options=options or {},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_setup_and_sensors(hass: HomeAssistant, client: AsyncMock) -> None:
    """Sensors show the value known to Avrios."""
    entry = await _setup(hass)
    assert entry.state is ConfigEntryState.LOADED
    state = hass.states.get("sensor.avrios_tesla_model_y_gemeldeter_kilometerstand") or hass.states.get(
        "sensor.avrios_tesla_model_y_reported_mileage"
    )
    assert state is not None
    assert float(state.state) == 48000
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_auth_failure_starts_reauth(hass: HomeAssistant, client: AsyncMock) -> None:
    """An invalid token puts the entry into reauth."""
    client.async_get_last_usage.side_effect = AvriosAuthError
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=MAPPING, data={CONF_REFRESH_TOKEN: "t", CONF_MAPPING_UUID: MAPPING}
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert any(entry.async_get_active_flows(hass, {"reauth"}))


async def test_service(hass: HomeAssistant, client: AsyncMock) -> None:
    """The service reports explicit values and rejects lower ones."""
    await _setup(hass, {CONF_ODOMETER_ENTITY: ODO})
    events = async_capture_events(hass, EVENT_MILEAGE_REPORTED)

    response = await hass.services.async_call(
        DOMAIN, "report_mileage", {"mileage": 48123.6}, blocking=True, return_response=True
    )
    assert response["reported"] is True
    assert response["mileage"] == 48124
    client.async_report_usage.assert_awaited_once()
    assert events[0].data["source"] == "service"

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "report_mileage", {"mileage": 47000}, blocking=True
        )

    # Without a value the odometer sensor is used, unavailable -> error
    hass.states.async_set(ODO, "unavailable")
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "report_mileage", {}, blocking=True)

    hass.states.async_set(ODO, "30.0", {"unit_of_measurement": "mi"})
    with pytest.raises(ServiceValidationError):
        # 30 mi = 48 km, lower than reported
        await hass.services.async_call(DOMAIN, "report_mileage", {}, blocking=True)


async def test_button(hass: HomeAssistant, client: AsyncMock) -> None:
    """The button reports the odometer sensor."""
    await _setup(hass, {CONF_ODOMETER_ENTITY: ODO})
    hass.states.async_set(ODO, "48500.4", {"unit_of_measurement": "km"})
    buttons = [s.entity_id for s in hass.states.async_all("button")]
    assert len(buttons) == 1
    await hass.services.async_call("button", "press", {"entity_id": buttons[0]}, blocking=True)
    assert client.async_report_usage.await_args.args[1] == 48500


async def test_unchanged_is_skipped(hass: HomeAssistant, client: AsyncMock) -> None:
    """The same value is not sent twice."""
    await _setup(hass)
    response = await hass.services.async_call(
        DOMAIN, "report_mileage", {"mileage": 48000}, blocking=True, return_response=True
    )
    assert response["reported"] is False
    assert response["reason"] == "unchanged"
    client.async_report_usage.assert_not_awaited()


async def test_auto_report(
    hass: HomeAssistant, client: AsyncMock, freezer: FrozenDateTimeFactory
) -> None:
    """Unplugging after a session reports a fresh odometer."""
    hass.states.async_set(ODO, "47990", {"unit_of_measurement": "km"})
    hass.states.async_set(TRIGGER, "off")
    await _setup(
        hass,
        {
            CONF_ODOMETER_ENTITY: ODO,
            CONF_TRIGGER_ENTITY: TRIGGER,
            CONF_WAIT_MINUTES: 1,
            CONF_MIN_CONNECTED_MINUTES: 5,
        },
    )
    with patch("custom_components.avrios.autoreport.POLL_SECONDS", 0.01):
        # short plug-in: ignored
        hass.states.async_set(TRIGGER, "on")
        freezer.tick(timedelta(minutes=2))
        hass.states.async_set(TRIGGER, "off")
        await hass.async_block_till_done()
        client.async_report_usage.assert_not_awaited()

        # real session
        hass.states.async_set(TRIGGER, "on")
        freezer.tick(timedelta(hours=3))
        hass.states.async_set(TRIGGER, "off")
        await hass.async_block_till_done(wait_background_tasks=False)
        freezer.tick(timedelta(seconds=5))
        hass.states.async_set(ODO, "48321.7", {"unit_of_measurement": "km"})
        await hass.async_block_till_done(wait_background_tasks=True)

    client.async_report_usage.assert_awaited_once()
    assert client.async_report_usage.await_args.args[1] == 48322


async def test_auto_report_without_value_notifies(
    hass: HomeAssistant, client: AsyncMock
) -> None:
    """If no odometer is available a notification is created."""
    hass.states.async_set(ODO, "unknown")
    hass.states.async_set(TRIGGER, "on")
    await _setup(
        hass,
        {
            CONF_ODOMETER_ENTITY: ODO,
            CONF_TRIGGER_ENTITY: TRIGGER,
            CONF_WAIT_MINUTES: 0,
            CONF_MIN_CONNECTED_MINUTES: 0,
        },
    )
    with patch(
        "custom_components.avrios.autoreport.persistent_notification.async_create"
    ) as notify:
        hass.states.async_set(TRIGGER, "off")
        await hass.async_block_till_done(wait_background_tasks=True)
    client.async_report_usage.assert_not_awaited()
    notify.assert_called_once()
    assert ODO in notify.call_args.args[1]


async def test_auto_report_error_notifies(
    hass: HomeAssistant, client: AsyncMock
) -> None:
    """A failing report is surfaced as notification."""
    client.async_report_usage.side_effect = AvriosAuthError
    hass.states.async_set(ODO, "49000", {"unit_of_measurement": "km"})
    hass.states.async_set(TRIGGER, "on")
    await _setup(
        hass,
        {
            CONF_ODOMETER_ENTITY: ODO,
            CONF_TRIGGER_ENTITY: TRIGGER,
            CONF_WAIT_MINUTES: 0,
            CONF_MIN_CONNECTED_MINUTES: 0,
        },
    )
    with patch(
        "custom_components.avrios.autoreport.persistent_notification.async_create"
    ) as notify:
        hass.states.async_set(TRIGGER, "off")
        await hass.async_block_till_done(wait_background_tasks=True)
    notify.assert_called_once()
    assert "49000" in notify.call_args.args[1]


async def test_implausible_increase_is_rejected(
    hass: HomeAssistant, client: AsyncMock
) -> None:
    """A jump above the limit is not sent, whatever the source."""
    await _setup(hass, {CONF_MAX_INCREASE: 5000})
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "report_mileage", {"mileage": 53001}, blocking=True
        )
    assert err.value.translation_key == "mileage_implausible"
    client.async_report_usage.assert_not_awaited()
    state = next(
        s for s in hass.states.async_all("sensor") if s.entity_id.endswith("attempt")
        or "meldeversuch" in s.entity_id
    )
    assert state.state == "implausible"

    # exactly at the limit is fine
    response = await hass.services.async_call(
        DOMAIN, "report_mileage", {"mileage": 53000}, blocking=True, return_response=True
    )
    assert response["reported"] is True


async def test_increase_check_can_be_disabled(
    hass: HomeAssistant, client: AsyncMock
) -> None:
    """0 disables the plausibility limit."""
    await _setup(hass, {CONF_MAX_INCREASE: 0})
    response = await hass.services.async_call(
        DOMAIN, "report_mileage", {"mileage": 90000}, blocking=True, return_response=True
    )
    assert response["reported"] is True


async def test_default_limit_applies_to_auto_report(
    hass: HomeAssistant, client: AsyncMock
) -> None:
    """Without an explicit option the default limit protects the auto report."""
    hass.states.async_set(ODO, "60000", {"unit_of_measurement": "km"})
    hass.states.async_set(TRIGGER, "on")
    await _setup(
        hass,
        {
            CONF_ODOMETER_ENTITY: ODO,
            CONF_TRIGGER_ENTITY: TRIGGER,
            CONF_WAIT_MINUTES: 0,
            CONF_MIN_CONNECTED_MINUTES: 0,
        },
    )
    with patch(
        "custom_components.avrios.autoreport.persistent_notification.async_create"
    ) as notify:
        hass.states.async_set(TRIGGER, "off")
        await hass.async_block_till_done(wait_background_tasks=True)
    client.async_report_usage.assert_not_awaited()
    notify.assert_called_once()


async def test_failed_refresh_blocks_report(
    hass: HomeAssistant, client: AsyncMock
) -> None:
    """Without the current value from Avrios nothing is sent."""
    await _setup(hass)
    client.async_get_last_usage.side_effect = AvriosApiError("down")
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            DOMAIN, "report_mileage", {"mileage": 48500}, blocking=True
        )
    assert err.value.translation_key == "refresh_failed"
    client.async_report_usage.assert_not_awaited()


async def test_parallel_reports_send_once(
    hass: HomeAssistant, client: AsyncMock
) -> None:
    """Two reports at the same time do not send the value twice."""
    known = {"value": 48000.0}

    async def _last_usage(mapping):
        await asyncio.sleep(0)
        return AvriosUsage(value=known["value"], date=datetime(2026, 11, 1, tzinfo=UTC))

    async def _report(mapping, value, when):
        # keep the first report in flight while the second one starts
        await asyncio.sleep(0.05)
        known["value"] = float(value)
        return AvriosUsage(value=float(value), date=when)

    client.async_get_last_usage.side_effect = _last_usage
    client.async_report_usage.side_effect = _report
    await _setup(hass)

    responses = await asyncio.gather(
        *(
            hass.services.async_call(
                DOMAIN,
                "report_mileage",
                {"mileage": 48500},
                blocking=True,
                return_response=True,
            )
            for _ in range(2)
        )
    )
    client.async_report_usage.assert_awaited_once()
    assert sorted(r["reason"] or "" for r in responses) == ["", "unchanged"]


async def test_service_rejects_absurd_values(
    hass: HomeAssistant, client: AsyncMock
) -> None:
    """The action schema has an upper bound."""
    await _setup(hass)
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN, "report_mileage", {"mileage": 3_000_000}, blocking=True
        )


async def test_token_rotation_is_stored(hass: HomeAssistant, client: AsyncMock) -> None:
    """A rotated refresh token from the client ends up in the entry."""
    import custom_components.avrios as integration  # noqa: PLC0415

    entry = await _setup(hass)
    # third argument: callback that persists a rotated token
    store = integration.AvriosClient.call_args.args[2]
    store("rotated-token")
    assert entry.data[CONF_REFRESH_TOKEN] == "rotated-token"


async def test_service_entry_selection_and_date(
    hass: HomeAssistant, client: AsyncMock
) -> None:
    """The target entry is checked, a naive date gets the local time zone."""
    entry = await _setup(hass)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN,
            "report_mileage",
            {"mileage": 48500, "config_entry_id": "unknown"},
            blocking=True,
        )
    assert err.value.translation_key == "select_entry"

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "report_mileage", {}, blocking=True)
    assert err.value.translation_key == "no_odometer_entity"

    await hass.services.async_call(
        DOMAIN,
        "report_mileage",
        {"mileage": 48500, "date": "2026-12-01 08:00:00", "config_entry_id": entry.entry_id},
        blocking=True,
    )
    sent = client.async_report_usage.await_args.args[2]
    assert sent.tzinfo is not None
    assert sent.utcoffset().total_seconds() == 0


async def test_too_low_value(hass: HomeAssistant, client: AsyncMock) -> None:
    """Values below the web form minimum are rejected before any request."""
    await _setup(hass)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "report_mileage", {"mileage": 3}, blocking=True
        )
    assert err.value.translation_key == "mileage_too_low"


@pytest.mark.parametrize(
    ("error", "key"),
    [(AvriosBlockedError, "blocked"), (AvriosApiError("500"), "report_failed")],
)
async def test_report_errors(
    hass: HomeAssistant, client: AsyncMock, error: Exception, key: str
) -> None:
    """Errors while sending are translated."""
    await _setup(hass)
    client.async_report_usage.side_effect = error
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            DOMAIN, "report_mileage", {"mileage": 48500}, blocking=True
        )
    assert err.value.translation_key == key


async def test_blocked_update_makes_entities_unavailable(
    hass: HomeAssistant, client: AsyncMock
) -> None:
    """A blocked poll marks the sensors unavailable."""
    entry = await _setup(hass)
    client.async_get_last_usage.side_effect = AvriosBlockedError
    sensor = next(
        s.entity_id for s in hass.states.async_all("sensor") if "48000" in s.state
    )
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(sensor).state == "unavailable"


async def test_auto_report_edge_cases(hass: HomeAssistant, client: AsyncMock) -> None:
    """First trigger state, a run in progress, a failing refresh button."""
    calls: list = []

    async def _broken_press(call):
        calls.append(call)
        raise HomeAssistantError("car asleep")

    hass.states.async_set(ODO, "48000", {"unit_of_measurement": "km"})
    await _setup(
        hass,
        {
            CONF_ODOMETER_ENTITY: ODO,
            CONF_TRIGGER_ENTITY: TRIGGER,
            CONF_REFRESH_BUTTON: "button.car_refresh",
            CONF_WAIT_MINUTES: 0.002,
            CONF_MIN_CONNECTED_MINUTES: 0,
        },
    )
    hass.services.async_register("button", "press", _broken_press)
    with patch("custom_components.avrios.autoreport.POLL_SECONDS", 0.01):
        hass.states.async_set(TRIGGER, "on")  # no old state: ignored
        hass.states.async_set(TRIGGER, "off")
        hass.states.async_set(TRIGGER, "on")
        hass.states.async_set(TRIGGER, "off")  # while the first run waits
        await hass.async_block_till_done(wait_background_tasks=True)

    assert len(calls) == 1
    # odometer equals the reported value: nothing sent
    client.async_report_usage.assert_not_awaited()


def test_odometer_km() -> None:
    """Only positive numbers are usable, miles are converted."""
    assert odometer_km(None) is None
    assert odometer_km(State(ODO, "garbage")) is None
    assert odometer_km(State(ODO, "0")) is None
    assert odometer_km(State(ODO, "100", {"unit_of_measurement": "mi"})) == pytest.approx(
        160.934, rel=1e-4
    )
    assert odometer_km(State(ODO, "100", {"unit_of_measurement": "km"})) == 100
