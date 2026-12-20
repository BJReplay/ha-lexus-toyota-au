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
from .const import REMOTE_ENGINE_STATUS_PATH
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
    "latitude",
    "longitude",
    "location_display_name",
    "location_updated_at",
    "fuel_level",
    "fuel_level_unit",
    "distance_to_empty",
    "distance_to_empty_unit",
    "odometer",
    "odometer_unit",
    "trip_a",
    "trip_a_unit",
    "trip_b",
    "trip_b_unit",
    "speed",
    "speed_unit",
    "engine_running",
    "battery_level",
    "ev_range",
    "ev_range_with_climate",
    "ev_range_unit",
    "remaining_charge_time_minutes",
    "plug_status",
    "plug_in_history",
    "connector_status",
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
    if previous.vehicle.supports_ev_data:
        names.append("electric")
        calls.append(client.async_get_realtime_electric_status())
    if engine_running:
        names.extend(("telemetry", "engine", "graphql_telemetry"))
        calls.extend(
            (
                client._async_fetch_telemetry(),
                client._async_api_request("GET", REMOTE_ENGINE_STATUS_PATH, profile="route"),
                client._toyota_graphql_telemetry(),
            )
        )

    payloads = dict(zip(names, await asyncio.gather(*calls), strict=True))
    electric_payload = payloads.get("electric")
    telemetry_payload = payloads.get("telemetry")
    engine_payload = payloads.get("engine")
    graphql_telemetry_payload = payloads.get("graphql_telemetry")

    if electric_payload is not None:
        negative_fields = _negative_electric_status_fields(electric_payload)
        if negative_fields:
            raise LexusAURequestError("Focused electric status returned negative fields: " + ", ".join(sorted(negative_fields)))

    merged_payload: dict[str, Any] = {"payload": {}}
    if electric_payload is not None:
        merged_payload = _merge_payload_sections(merged_payload, electric_payload)
    if telemetry_payload is not None:
        merged_payload = _merge_payload_sections(merged_payload, telemetry_payload)
    if graphql_telemetry_payload is not None:
        merged_payload = _merge_payload_sections(merged_payload, graphql_telemetry_payload)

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
    return {field: value for field in fields if (value := getattr(status, field)) is not None}
