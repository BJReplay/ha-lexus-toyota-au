"""Focused status polling used while a vehicle is active."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from .client import (
    LexusAUBaseClient,
    _merge_payload_sections,
    _negative_electric_status_fields,
)
from .const import ELECTRIC_STATUS_PATH, REMOTE_ENGINE_STATUS_PATH, TELEMETRY_V2_PATH
from .exceptions import LexusAURequestError
from .models import LexusAUSnapshot, LexusAUStatus

_CHARGING_FIELDS = (
    "battery_level",
    "ev_range",
    "ev_range_with_climate",
    "ev_range_unit",
    "remaining_charge_time_minutes",
    "plug_status",
    "plug_in_history",
    "connector_status",
    "interior_temperature",
)
_DRIVING_FIELDS = (
    "speed",
    "speed_unit",
    "engine_running",
)


async def async_get_live_snapshot(
    client: LexusAUBaseClient,
    previous: LexusAUSnapshot,
    *,
    charging: bool,
    engine_running: bool,
) -> LexusAUSnapshot:
    """Fetch only active-state endpoints and merge them into the last snapshot."""
    calls: list[Any] = []
    names: list[str] = []
    if charging:
        names.append("electric")
        calls.append(client._async_api_request("GET", ELECTRIC_STATUS_PATH, profile="route"))
    if engine_running:
        names.extend(("telemetry", "engine"))
        calls.extend(
            (
                client._async_api_request("GET", TELEMETRY_V2_PATH, profile="regional"),
                client._async_api_request("GET", REMOTE_ENGINE_STATUS_PATH, profile="route"),
            )
        )

    payloads = dict(zip(names, await asyncio.gather(*calls), strict=True))
    electric_payload = payloads.get("electric")
    telemetry_payload = payloads.get("telemetry")
    engine_payload = payloads.get("engine")

    if electric_payload is not None:
        negative_fields = _negative_electric_status_fields(electric_payload)
        if negative_fields:
            raise LexusAURequestError(
                "Focused electric status returned negative fields: "
                + ", ".join(sorted(negative_fields))
            )

    merged_payload: dict[str, Any] = {"payload": {}}
    if electric_payload is not None:
        merged_payload = _merge_payload_sections(merged_payload, electric_payload)
    if telemetry_payload is not None:
        merged_payload = _merge_payload_sections(merged_payload, telemetry_payload)

    parsed = LexusAUStatus.from_payload(
        merged_payload,
        engine_payload=engine_payload,
    )
    updates: dict[str, Any] = {"fetched_at": datetime.now(UTC)}
    if charging:
        updates.update(_available_fields(parsed, _CHARGING_FIELDS))
    if engine_running:
        updates.update(_available_fields(parsed, _DRIVING_FIELDS))

    return replace(previous, status=replace(previous.status, **updates))


def _available_fields(status: LexusAUStatus, fields: tuple[str, ...]) -> dict[str, Any]:
    """Return parsed fields whose focused response supplied a value."""
    return {
        field: value
        for field in fields
        if (value := getattr(status, field)) is not None
    }
