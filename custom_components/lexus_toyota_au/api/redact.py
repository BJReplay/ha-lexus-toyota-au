"""Helpers for redacting sensitive Lexus data from logs."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

REDACTED = "[redacted]"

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
    "email",
    "emailaddress",
    "phonenumber",
    "firstname",
    "lastname",
    "address",
    "city",
    "state",
    "zipcode",
    "postcode",
    "latitude",
    "longitude",
    "apprequestno",
    "vhrid",
}


def redact_value(value: str | None, keep: int = 4) -> str:
    """Return a fixed marker without disclosing sensitive characters."""
    return REDACTED if value else ""


def redact_mapping(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively redact sensitive values and subtrees."""
    redacted: dict[str, Any] = {}
    for key, value in payload.items():
        normalized = key.lower().replace("-", "_")
        compact = normalized.replace("_", "")
        if normalized in SENSITIVE_KEYS or compact in SENSITIVE_KEYS:
            redacted[key] = REDACTED
        elif isinstance(value, Mapping):
            redacted[key] = redact_mapping(value)
        elif isinstance(value, list):
            redacted[key] = [redact_mapping(v) if isinstance(v, Mapping) else v for v in value]
        else:
            redacted[key] = value
    return redacted
