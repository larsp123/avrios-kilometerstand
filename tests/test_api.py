"""Tests for the Avrios API client."""

from datetime import UTC, datetime
import json
import time

import aiohttp
import pytest

from custom_components.avrios.api import (
    AvriosApiError,
    AvriosAuthError,
    AvriosBlockedError,
    AvriosClient,
    format_api_date,
    jwt_claims,
    parse_api_date,
    parse_usage,
    parse_vehicles,
)
from custom_components.avrios.config_flow import clean_token, extract_uuid
from custom_components.avrios.const import API_BASE_URL, REFRESH_PATH
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .conftest import make_jwt

MAPPING = "0b5c2f6e-1d2a-4f7b-9a1e-3c4d5e6f7a8b"
USAGES_URL = f"{API_BASE_URL}/api/driverDashboard/driverUsages/{MAPPING}"


def test_clean_token() -> None:
    """Different copy formats yield the bare token."""
    assert clean_token("  abc.def ") == "abc.def"
    assert clean_token("app.rt=abc") == "abc"
    assert clean_token("app.at=x; app.rt=abc; app.idt=y") == "abc"
    assert clean_token('"abc"') == "abc"


def test_extract_uuid() -> None:
    """The mapping uuid is found in URLs and bare values."""
    url = f"https://app.avrios.com/driver-dashboard/mileages/{MAPPING.upper()}"
    assert extract_uuid(url) == MAPPING
    assert extract_uuid(MAPPING) == MAPPING
    assert extract_uuid("nothing") is None
    assert extract_uuid(None) is None


def test_dates() -> None:
    """All date shapes are parsed and formatted like the web app does."""
    assert parse_api_date(1764374400000) == datetime(2025, 11, 29, tzinfo=UTC)
    assert parse_api_date("2026-11-29T10:00:00.000Z") == datetime(
        2026, 11, 29, 10, tzinfo=UTC
    )
    assert parse_api_date("2026-11-29") == datetime(2026, 11, 29, tzinfo=UTC)
    assert parse_api_date(None) is None
    assert parse_api_date("garbage") is None
    assert (
        format_api_date(datetime(2026, 11, 29, 10, 5, 3, 120000, tzinfo=UTC))
        == "2026-11-29T10:05:03.120Z"
    )


def test_parse_vehicles_and_usage() -> None:
    """Vehicles and usages are extracted defensively."""
    vehicles = parse_vehicles(
        [
            {
                "vehicleDriverMappingUuid": MAPPING,
                "makerAndModel": "Tesla Model Y",
                "licensePlate": "AB-CD 123E",
            },
            {"displayName": "no mapping"},
        ]
    )
    assert len(vehicles) == 1
    assert vehicles[0].label == "Tesla Model Y (AB-CD 123E)"
    assert parse_vehicles({"content": [{"vehicleDriverMappingUuid": "x"}]})[0].name == "x"

    usage = parse_usage(
        {
            "lastVehicleUsage": {
                "usageValue": 48250,
                "date": "2026-11-01T00:00:00Z",
                "usageType": "MILEAGE",
                "vehicleName": "Tesla",
            }
        }
    )
    assert usage.value == 48250
    assert usage.usage_type == "MILEAGE"
    assert parse_usage({"usageValue": "12", "date": None}).value == 12
    assert parse_usage(None).value is None


def _token_cookies(refresh: str = "rt-2") -> dict[str, str]:
    return {
        "app.at": make_jwt({"exp": int(time.time()) + 3600}),
        "app.idt": make_jwt({"jti": "jti-123"}),
        "app.at_exp": str(int(time.time()) + 3600),
        "app.rt": refresh,
    }


async def test_refresh_and_requests(hass: HomeAssistant, aioclient_mock) -> None:
    """Tokens are refreshed, rotated and sent like the web app sends them."""
    aioclient_mock.post(f"{API_BASE_URL}{REFRESH_PATH}", cookies=_token_cookies())
    aioclient_mock.get(
        USAGES_URL, json={"lastVehicleUsage": {"usageValue": 100, "date": None}}
    )
    aioclient_mock.post(USAGES_URL, json={"usageValue": 150, "date": 1764374400000})

    rotated: list[str] = []
    client = AvriosClient(async_create_clientsession(hass), "rt-1", rotated.append)

    usage = await client.async_get_last_usage(MAPPING)
    assert usage.value == 100
    assert rotated == ["rt-2"]
    assert client.refresh_token == "rt-2"

    refresh_call = aioclient_mock.mock_calls[0]
    assert refresh_call[3]["Cookie"] == "app.rt=rt-1"
    get_headers = aioclient_mock.mock_calls[1][3]
    assert get_headers["x-auth-id-token"] == "jti-123"
    assert "app.at=" in get_headers["Cookie"]

    when = datetime(2026, 11, 29, 12, tzinfo=UTC)
    reported = await client.async_report_usage(MAPPING, 150, when)
    assert reported.value == 150
    body = json.loads(aioclient_mock.mock_calls[2][2])
    assert body == {"date": "2026-11-29T12:00:00.000Z", "usageValue": 150}
    # still valid token, no second refresh
    assert aioclient_mock.call_count == 3


async def test_refresh_rejected(hass: HomeAssistant, aioclient_mock) -> None:
    """A rejected refresh token raises an auth error."""
    aioclient_mock.post(f"{API_BASE_URL}{REFRESH_PATH}", status=401)
    client = AvriosClient(async_create_clientsession(hass), "rt-1")
    with pytest.raises(AvriosAuthError):
        await client.async_refresh()


async def test_waf_block(hass: HomeAssistant, aioclient_mock) -> None:
    """A bot protection answer is reported as such."""
    aioclient_mock.post(
        f"{API_BASE_URL}{REFRESH_PATH}",
        status=202,
        headers={"x-amzn-waf-action": "challenge"},
    )
    client = AvriosClient(async_create_clientsession(hass), "rt-1")
    with pytest.raises(AvriosBlockedError):
        await client.async_refresh()


async def test_401_triggers_one_refresh(hass: HomeAssistant, aioclient_mock) -> None:
    """An expired access token is refreshed once, then auth fails."""
    aioclient_mock.post(f"{API_BASE_URL}{REFRESH_PATH}", cookies=_token_cookies("rt-1"))
    aioclient_mock.get(USAGES_URL, status=401)
    client = AvriosClient(async_create_clientsession(hass), "rt-1")
    with pytest.raises(AvriosAuthError):
        await client.async_get_last_usage(MAPPING)
    # refresh, get(401), refresh, get(401)
    assert aioclient_mock.call_count == 4


async def test_parallel_requests_refresh_once(hass: HomeAssistant, aioclient_mock) -> None:
    """Parallel requests share one refresh (refresh tokens may be single use)."""
    import asyncio

    aioclient_mock.post(f"{API_BASE_URL}{REFRESH_PATH}", cookies=_token_cookies())
    aioclient_mock.get(USAGES_URL, json={"lastVehicleUsage": {"usageValue": 1}})
    client = AvriosClient(async_create_clientsession(hass), "rt-1")
    await asyncio.gather(
        client.async_get_last_usage(MAPPING), client.async_get_last_usage(MAPPING)
    )
    refreshes = [c for c in aioclient_mock.mock_calls if str(c[1]).endswith(REFRESH_PATH)]
    assert len(refreshes) == 1


async def test_403_is_not_auth(hass: HomeAssistant, aioclient_mock) -> None:
    """A 403 html page is treated as block, not as expired token."""
    aioclient_mock.post(f"{API_BASE_URL}{REFRESH_PATH}", cookies=_token_cookies())
    aioclient_mock.get(USAGES_URL, status=403, text="<html>Request blocked</html>")
    client = AvriosClient(async_create_clientsession(hass), "rt-1")
    with pytest.raises(AvriosBlockedError):
        await client.async_get_last_usage(MAPPING)


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (403, "forbidden", AvriosApiError),
        (500, "oops", AvriosApiError),
        (200, "not json", AvriosApiError),
    ],
)
async def test_request_errors(
    hass: HomeAssistant, aioclient_mock, status: int, body: str, error: type
) -> None:
    """Server errors and broken answers raise an API error, not an auth error."""
    aioclient_mock.post(f"{API_BASE_URL}{REFRESH_PATH}", cookies=_token_cookies())
    aioclient_mock.get(USAGES_URL, status=status, text=body)
    client = AvriosClient(async_create_clientsession(hass), "rt-1")
    with pytest.raises(error):
        await client.async_get_last_usage(MAPPING)


async def test_connection_errors(hass: HomeAssistant, aioclient_mock) -> None:
    """Network errors are wrapped for refresh and requests."""
    aioclient_mock.post(f"{API_BASE_URL}{REFRESH_PATH}", exc=aiohttp.ClientError("x"))
    client = AvriosClient(async_create_clientsession(hass), "rt-1")
    with pytest.raises(AvriosApiError):
        await client.async_refresh()

    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{API_BASE_URL}{REFRESH_PATH}", cookies=_token_cookies())
    aioclient_mock.get(USAGES_URL, exc=aiohttp.ClientError("x"))
    with pytest.raises(AvriosApiError):
        await client.async_get_last_usage(MAPPING)


@pytest.mark.parametrize(
    ("status", "cookies", "error"),
    [
        (403, None, AvriosApiError),
        (500, None, AvriosApiError),
        (200, {"app.rt": "rt-2"}, AvriosAuthError),
    ],
)
async def test_refresh_errors(
    hass: HomeAssistant, aioclient_mock, status: int, cookies, error: type
) -> None:
    """Refresh failures and answers without access token."""
    aioclient_mock.post(
        f"{API_BASE_URL}{REFRESH_PATH}", status=status, cookies=cookies, text="no"
    )
    client = AvriosClient(async_create_clientsession(hass), "rt-1")
    with pytest.raises(error):
        await client.async_refresh()


async def test_expiry_from_jwt_and_empty_answers(
    hass: HomeAssistant, aioclient_mock
) -> None:
    """Without app.at_exp the expiry comes from the JWT; empty bodies are ok."""
    cookies = _token_cookies()
    cookies["app.at_exp"] = "not a number"
    aioclient_mock.post(f"{API_BASE_URL}{REFRESH_PATH}", cookies=cookies)
    aioclient_mock.get(
        f"{API_BASE_URL}/api/driverDashboard/assignedVehicles",
        json=[{"vehicleDriverMapping": {"uuid": MAPPING}, "name": "Pool"}],
    )
    aioclient_mock.post(USAGES_URL, text="")
    client = AvriosClient(async_create_clientsession(hass), "rt-1")
    vehicles = await client.async_get_vehicles()
    assert vehicles[0].mapping_uuid == MAPPING
    assert client._access_exp > time.time() + 3000  # noqa: SLF001

    when = datetime(2026, 11, 29, 12, tzinfo=UTC)
    usage = await client.async_report_usage(MAPPING, 200, when)
    assert usage.value == 200
    assert usage.date == when


def test_parsers_are_defensive() -> None:
    """Unexpected shapes never raise, they just yield nothing."""
    assert jwt_claims(None) == {}
    assert jwt_claims("no-jwt") == {}
    assert jwt_claims("a.!!!notbase64!!!.c") == {}
    assert jwt_claims("a.MTIz.c") == {}  # payload "123": valid JSON, no object
    # broken time: the date part is still used
    assert parse_api_date("2026-11-29T25:99") == datetime(2026, 11, 29, tzinfo=UTC)
    assert parse_api_date(["list"]) is None
    assert parse_api_date(1764374400) == datetime(2025, 11, 29, tzinfo=UTC)
    assert parse_api_date("2026-11-29T10:00:00") == datetime(
        2026, 11, 29, 10, tzinfo=UTC
    )
    assert format_api_date(datetime(2026, 1, 2, 3, 4, 5)) == "2026-01-02T03:04:05.000Z"
    assert parse_vehicles({"unexpected": True}) == []
    assert parse_vehicles(["not a dict"]) == []
    assert parse_usage({"usageValue": "abc"}).value is None
