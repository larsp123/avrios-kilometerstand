"""Constants for the Avrios integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "avrios"

# Endpoints, taken from the Avrios driver dashboard (app-config.prod.json)
API_BASE_URL: Final = "https://api.avrios.com"
APP_BASE_URL: Final = "https://app.avrios.com"
DRIVER_DASHBOARD_CLIENT_ID: Final = "807d498d-19fb-4e2f-bef3-e5cf81e38396"
REFRESH_PATH: Final = f"/shiftmove-auth-bff/refresh-token/{DRIVER_DASHBOARD_CLIENT_ID}"
ASSIGNED_VEHICLES_PATH: Final = "/api/driverDashboard/assignedVehicles"
DRIVER_USAGES_PATH: Final = "/api/driverDashboard/driverUsages/{mapping_uuid}"

# Cookie names used by the Shiftmove/FusionAuth backend-for-frontend
COOKIE_ACCESS_TOKEN: Final = "app.at"
COOKIE_REFRESH_TOKEN: Final = "app.rt"
COOKIE_ID_TOKEN: Final = "app.idt"
COOKIE_ACCESS_TOKEN_EXP: Final = "app.at_exp"
HEADER_ID_TOKEN: Final = "x-auth-id-token"

# Config entry data
CONF_REFRESH_TOKEN: Final = "refresh_token"
CONF_MAPPING_UUID: Final = "vehicle_driver_mapping_uuid"
CONF_VEHICLE_NAME: Final = "vehicle_name"

# Options
CONF_ODOMETER_ENTITY: Final = "odometer_entity"
CONF_TRIGGER_ENTITY: Final = "trigger_entity"
CONF_REFRESH_BUTTON: Final = "refresh_button"
CONF_WAIT_MINUTES: Final = "wait_minutes"
CONF_MIN_CONNECTED_MINUTES: Final = "min_connected_minutes"
CONF_MAX_INCREASE: Final = "max_increase"

DEFAULT_WAIT_MINUTES: Final = 10
DEFAULT_MIN_CONNECTED_MINUTES: Final = 5
# Largest plausible increase since the last report, 0 disables the check
DEFAULT_MAX_INCREASE: Final = 5000

# The web form refuses values below 15 for distance based usage
MIN_MILEAGE: Final = 15
MAX_MILEAGE: Final = 2_000_000

UPDATE_INTERVAL: Final = timedelta(hours=6)

SERVICE_REPORT_MILEAGE: Final = "report_mileage"
ATTR_MILEAGE: Final = "mileage"
ATTR_DATE: Final = "date"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"

EVENT_MILEAGE_REPORTED: Final = f"{DOMAIN}_mileage_reported"
