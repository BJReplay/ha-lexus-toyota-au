"""Constants for the Toyota and Lexus Connected AU integration."""

from __future__ import annotations

from homeassistant.const import Platform  # type: ignore

DOMAIN = "lexus_toyota_au"
NAME = "Lexus / Toyota Connected AU"
PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CALENDAR,
    Platform.CLIMATE,
    Platform.DEVICE_TRACKER,
    Platform.LOCK,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

CONF_DEVICE_ID = "device_id"
CONF_BRAND = "brand"
CONF_OTP_CHANNEL = "otp_channel"
CONF_REFRESH_INTERVAL_SECONDS = "refresh_interval_seconds"
CONF_TOKEN = "token"
CONF_VIN = "vin"
DEFAULT_OTP_CHANNEL = "phone"
DEFAULT_REFRESH_INTERVAL_SECONDS = 300
MIN_REFRESH_INTERVAL_SECONDS = 60
ACTIVE_REFRESH_INTERVAL_SECONDS = 60
COMMAND_CONFIRMATION_TIMEOUT_SECONDS = 20
COMMAND_CONFIRMATION_POLL_INTERVAL_SECONDS = 2
BACKGROUND_POLL_JITTER_RATIO = 0.15
BACKGROUND_POLL_MAX_BACKOFF_FACTOR = 8
