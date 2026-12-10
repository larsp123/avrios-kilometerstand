"""Minimal client for the Avrios driver dashboard API.

The driver dashboard (app.avrios.com/driver-dashboard) authenticates through a
Shiftmove/FusionAuth backend-for-frontend. Tokens live in cookies:

* ``app.rt``   refresh token (long lived, rotated on refresh)
* ``app.at``   access token (short lived)
* ``app.idt``  id token; its ``jti`` claim is sent as ``x-auth-id-token`` header

This client only needs the refresh token. It exchanges it for fresh access and
id tokens and keeps the (possibly rotated) refresh token up to date through
the ``on_refresh_token_update`` callback.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import aiohttp

from .const import (
    API_BASE_URL,
    APP_BASE_URL,
    ASSIGNED_VEHICLES_PATH,
    COOKIE_ACCESS_TOKEN,
    COOKIE_ACCESS_TOKEN_EXP,
    COOKIE_ID_TOKEN,
    COOKIE_REFRESH_TOKEN,
    DRIVER_USAGES_PATH,
    HEADER_ID_TOKEN,
    REFRESH_PATH,
)

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)
TOKEN_MARGIN_SECONDS = 60
USER_AGENT = "HomeAssistant-Avrios/0.2 (+https://www.home-assistant.io)"


class AvriosError(Exception):
    """Base error."""


class AvriosAuthError(AvriosError):
    """The refresh token is invalid or expired."""


class AvriosBlockedError(AvriosError):
    """The request was stopped by the bot protection in front of the API."""


class AvriosApiError(AvriosError):
    """Any other API error."""


@dataclass(slots=True)
class AvriosVehicle:
    """A vehicle assigned to the driver."""

    mapping_uuid: str
    name: str
    license_plate: str | None = None

    @property
    def label(self) -> str:
        """Human readable label."""
        if self.license_plate:
            return f"{self.name} ({self.license_plate})"
        return self.name


@dataclass(slots=True)
class AvriosUsage:
    """Last usage (mileage) known to Avrios."""

    value: float | None
    date: datetime | None
    usage_type: str | None = None
    vehicle_name: str | None = None
    raw: dict[str, Any] | None = None


def _b64url_json(segment: str) -> dict[str, Any]:
    padded = segment + "=" * (-len(segment) % 4)
    decoded = json.loads(base64.urlsafe_b64decode(padded.encode()).decode())
    # a payload that is valid JSON but not an object carries no claims
    return decoded if isinstance(decoded, dict) else {}


def jwt_claims(token: str | None) -> dict[str, Any]:
    """Decode the payload of a JWT without verifying it."""
    if not token or token.count(".") < 2:
        return {}
    try:
        return _b64url_json(token.split(".")[1])
    except (ValueError, UnicodeDecodeError):
        return {}


def parse_api_date(value: Any) -> datetime | None:
    """Parse the different date representations the API may return."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        # epoch milliseconds (Java backend default) or seconds
        seconds = value / 1000 if value > 10_000_000_000 else value
        return datetime.fromtimestamp(seconds, tz=UTC)
    if isinstance(value, str):
        text = value.strip()
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                parsed_date = date.fromisoformat(text[:10])
            except ValueError:
                return None
            return datetime(
                parsed_date.year, parsed_date.month, parsed_date.day, tzinfo=UTC
            )
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed
    return None


def format_api_date(value: datetime) -> str:
    """Format a datetime the way the Angular web app sends it (JSON Date)."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return (
        value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    )


def _find_list(payload: Any) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("content", "items", "vehicles", "assignedVehicles", "data"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
    return []


def parse_vehicles(payload: Any) -> list[AvriosVehicle]:
    """Extract vehicles from the assignedVehicles response."""
    vehicles: list[AvriosVehicle] = []
    for item in _find_list(payload):
        if not isinstance(item, dict):
            continue
        mapping_uuid = item.get("vehicleDriverMappingUuid")
        if not mapping_uuid and isinstance(item.get("vehicleDriverMapping"), dict):
            mapping_uuid = item["vehicleDriverMapping"].get("uuid")
        if not mapping_uuid:
            continue
        name = (
            item.get("makerAndModel")
            or item.get("displayName")
            or item.get("name")
            or str(mapping_uuid)
        )
        plate = (
            item.get("licensePlate")
            or item.get("licencePlate")
            or item.get("numberPlate")
            or item.get("plate")
        )
        vehicles.append(
            AvriosVehicle(
                mapping_uuid=str(mapping_uuid), name=str(name), license_plate=plate
            )
        )
    return vehicles


def parse_usage(payload: Any) -> AvriosUsage:
    """Extract the last usage from the driverUsages response."""
    if not isinstance(payload, dict):
        return AvriosUsage(value=None, date=None)
    last = payload.get("lastVehicleUsage")
    if not isinstance(last, dict):
        # The POST response is the usage itself
        last = payload
    raw_value = last.get("usageValue")
    try:
        value = float(raw_value) if raw_value not in (None, "") else None
    except (TypeError, ValueError):
        value = None
    return AvriosUsage(
        value=value,
        date=parse_api_date(last.get("date")),
        usage_type=last.get("usageType"),
        vehicle_name=last.get("vehicleName"),
        raw=payload,
    )


class AvriosClient:
    """Talks to api.avrios.com on behalf of one driver."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        refresh_token: str,
        on_refresh_token_update: Callable[[str], None] | None = None,
    ) -> None:
        """Initialize the client."""
        self._session = session
        self._refresh_token = refresh_token.strip()
        self._on_refresh_token_update = on_refresh_token_update
        self._access_token: str | None = None
        self._id_token: str | None = None
        self._access_exp: float = 0
        self._refresh_lock = asyncio.Lock()

    @property
    def refresh_token(self) -> str:
        """Return the current refresh token."""
        return self._refresh_token

    @staticmethod
    def _base_headers() -> dict[str, str]:
        return {
            "Accept": "application/json, text/plain, */*",
            "Origin": APP_BASE_URL,
            "Referer": f"{APP_BASE_URL}/driver-dashboard/",
            "User-Agent": USER_AGENT,
        }

    @staticmethod
    def _check_blocked(resp: aiohttp.ClientResponse) -> None:
        action = resp.headers.get("x-amzn-waf-action")
        if action:
            raise AvriosBlockedError(
                f"Avrios bot protection answered with '{action}' (HTTP {resp.status})"
            )

    @staticmethod
    async def _raise_forbidden(resp: aiohttp.ClientResponse) -> None:
        """HTTP 403 is either a WAF block or a permission problem, not a bad token."""
        text = (await resp.text())[:500]
        if "<html" in text.lower() or "request blocked" in text.lower():
            raise AvriosBlockedError(
                f"Avrios blocked the request (HTTP 403): {text[:120]}"
            )
        raise AvriosApiError(f"Access forbidden (HTTP 403): {text[:200]}")

    async def async_refresh(self) -> None:
        """Exchange the refresh token for new access and id tokens."""
        headers = self._base_headers()
        headers["Content-Type"] = "text/plain"
        headers["Cookie"] = f"{COOKIE_REFRESH_TOKEN}={self._refresh_token}"
        try:
            async with self._session.post(
                f"{API_BASE_URL}{REFRESH_PATH}",
                headers=headers,
                data="",
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            ) as resp:
                self._check_blocked(resp)
                if resp.status == 403:
                    await self._raise_forbidden(resp)
                if resp.status in (400, 401):
                    raise AvriosAuthError(
                        f"Refresh token rejected (HTTP {resp.status})"
                    )
                if not 200 <= resp.status < 300:
                    raise AvriosApiError(f"Token refresh failed (HTTP {resp.status})")
                cookies = {name: morsel.value for name, morsel in resp.cookies.items()}
        except aiohttp.ClientError as err:
            raise AvriosApiError(
                f"Connection error during token refresh: {err}"
            ) from err

        access = cookies.get(COOKIE_ACCESS_TOKEN)
        if not access:
            raise AvriosAuthError("Token refresh returned no access token")
        self._access_token = access
        self._id_token = cookies.get(COOKIE_ID_TOKEN) or self._id_token

        exp: float | None = None
        if cookies.get(COOKIE_ACCESS_TOKEN_EXP):
            try:
                exp = float(cookies[COOKIE_ACCESS_TOKEN_EXP])
            except ValueError:
                exp = None
        if exp is None:
            exp = float(jwt_claims(access).get("exp") or time.time() + 300)
        self._access_exp = exp

        new_refresh = cookies.get(COOKIE_REFRESH_TOKEN)
        if new_refresh and new_refresh != self._refresh_token:
            self._refresh_token = new_refresh
            _LOGGER.debug("Avrios refresh token was rotated")
            if self._on_refresh_token_update:
                self._on_refresh_token_update(new_refresh)

    async def _ensure_token(self, rejected_token: str | None = None) -> None:
        """Refresh once, even if several requests need a new token at once.

        Refresh tokens may be single use, so two parallel refreshes with the
        same token would log the integration out.
        """
        async with self._refresh_lock:
            if rejected_token is not None and rejected_token != self._access_token:
                return  # another request already refreshed
            if (
                rejected_token is not None
                or not self._access_token
                or time.time() > self._access_exp - TOKEN_MARGIN_SECONDS
            ):
                await self.async_refresh()

    def _auth_headers(self) -> dict[str, str]:
        headers = self._base_headers()
        cookies = [f"{COOKIE_ACCESS_TOKEN}={self._access_token}"]
        if self._id_token:
            cookies.append(f"{COOKIE_ID_TOKEN}={self._id_token}")
            jti = jwt_claims(self._id_token).get("jti")
            if jti:
                headers[HEADER_ID_TOKEN] = str(jti)
        cookies.append(f"{COOKIE_ACCESS_TOKEN_EXP}={int(self._access_exp)}")
        headers["Cookie"] = "; ".join(cookies)
        return headers

    async def _request(self, method: str, path: str, payload: Any = None) -> Any:
        await self._ensure_token()
        for attempt in (1, 2):
            used_token = self._access_token
            headers = self._auth_headers()
            if payload is not None:
                headers["Content-Type"] = "application/json"
            try:
                async with self._session.request(
                    method,
                    f"{API_BASE_URL}{path}",
                    headers=headers,
                    data=json.dumps(payload) if payload is not None else None,
                    timeout=REQUEST_TIMEOUT,
                    allow_redirects=False,
                ) as resp:
                    self._check_blocked(resp)
                    if resp.status == 401 and attempt == 1:
                        await self._ensure_token(rejected_token=used_token)
                        continue
                    if resp.status == 401:
                        raise AvriosAuthError("Access denied (HTTP 401)")
                    if resp.status == 403:
                        await self._raise_forbidden(resp)
                    text = await resp.text()
                    if not 200 <= resp.status < 300:
                        raise AvriosApiError(
                            f"{method} {path} failed (HTTP {resp.status}): {text[:300]}"
                        )
                    if not text:
                        return None
                    try:
                        return json.loads(text)
                    except ValueError as err:
                        raise AvriosApiError(
                            f"{method} {path} returned no JSON: {text[:200]}"
                        ) from err
            except aiohttp.ClientError as err:
                raise AvriosApiError(f"Connection error: {err}") from err
        raise AvriosAuthError("Access denied after token refresh")

    async def async_get_vehicles(self) -> list[AvriosVehicle]:
        """Return the vehicles assigned to the driver."""
        return parse_vehicles(await self._request("GET", ASSIGNED_VEHICLES_PATH))

    async def async_get_last_usage(self, mapping_uuid: str) -> AvriosUsage:
        """Return the last reported mileage of a vehicle."""
        return parse_usage(
            await self._request(
                "GET", DRIVER_USAGES_PATH.format(mapping_uuid=mapping_uuid)
            )
        )

    async def async_report_usage(
        self, mapping_uuid: str, value: int, when: datetime
    ) -> AvriosUsage:
        """Report a new mileage."""
        result = await self._request(
            "POST",
            DRIVER_USAGES_PATH.format(mapping_uuid=mapping_uuid),
            {"date": format_api_date(when), "usageValue": value},
        )
        usage = parse_usage(result)
        if usage.value is None:
            usage.value = float(value)
        if usage.date is None:
            usage.date = when
        return usage
