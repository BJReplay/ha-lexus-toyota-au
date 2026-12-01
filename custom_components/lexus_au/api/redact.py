"""Helpers for redacting sensitive Lexus data from logs."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

SENSITIVE_KEYS = {
    "access_token",
    "authorization",
    "id_token",
    "password",
    "refresh_token",
    "vin",
    "x_api_key",
    "guid",
    "x_guid",
    "forgerockid",
    "tmcaguid",
    "remoteuserguid",
    "subscriberguid",
    "deviceid",
    "device_id",
    "imei",
    "oldimei",
    "euiccid",
    "vehicleunitterminalnumber",
    "contractid",
    "subscriptionid",
    "registrationnumber",
    "emailaddress",
    "phonenumber",
    "address",
    "latitude",
    "longitude",
}


def redact_value(value: str | None, keep: int = 4) -> str:
    if not value:
        return ""
    if len(value) <= keep * 2:
        return "*" * len(value)
    return f"{value[:keep]}...{value[-keep:]}"


def redact_mapping(payload: Mapping[str, Any]) -> dict[str, Any]:
    redacted: dict[str, Any] = {}
    for key, value in payload.items():
        normalized = key.lower().replace("-", "_")
        compact = normalized.replace("_", "")
        if normalized in SENSITIVE_KEYS or compact in SENSITIVE_KEYS:
            redacted[key] = redact_value(str(value))
        elif isinstance(value, Mapping):
            redacted[key] = redact_mapping(value)
        elif isinstance(value, list):
            redacted[key] = [redact_mapping(v) if isinstance(v, Mapping) else v for v in value]
        else:
            redacted[key] = value
    return redacted
