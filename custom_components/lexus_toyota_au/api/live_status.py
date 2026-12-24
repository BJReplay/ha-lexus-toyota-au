"""Focused status polling used while a vehicle is active."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from .client import LexusAUBaseClient, _merge_payload_sections
from .const import REMOTE_ENGINE_STATUS_PATH
from .live_electric import (
    CHARGING_FIELDS,
    _state,
    accept_live_electric_status,
    async_read_live_electric_status,
    expire_provisional_charging,
)
from .models import LexusAUSnapshot, LexusAUStatus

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
    realtime_sample_count = 0
    graphql_after_samples: int | None = None

    def note_realtime_sample() -> None:
        nonlocal realtime_sample_count
        realtime_sample_count += 1

    async def fetch_graphql_telemetry() -> dict[str, Any] | None:
        nonlocal graphql_after_samples
        response = await client._toyota_graphql_telemetry()
        graphql_after_samples = realtime_sample_count
        return response

    if previous.vehicle.supports_ev_data:
        names.append("electric")
        calls.append(async_read_live_electric_status(client, previous, on_sample=note_realtime_sample))
    if engine_running:
        names.extend(("telemetry", "engine", "graphql_telemetry"))
        calls.extend(
            (
                client._async_fetch_telemetry(),
                client._async_api_request("GET", REMOTE_ENGINE_STATUS_PATH, profile="route"),
                fetch_graphql_telemetry(),
            )
        )

    payloads = dict(zip(names, await asyncio.gather(*calls), strict=True))
    telemetry_payload = payloads.get("telemetry")
    engine_payload = payloads.get("engine")
    graphql_telemetry_payload = payloads.get("graphql_telemetry")
    electric_payload = None
    electric_values: dict[str, Any] = {}
    if previous.vehicle.supports_ev_data:
        electric_payload, electric_values = accept_live_electric_status(
            client,
            previous,
            payloads["electric"],
            graphql=graphql_telemetry_payload,
            graphql_after_samples=graphql_after_samples,
        )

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
        updates.update(_available_fields(parsed, CHARGING_FIELDS))
    if engine_running:
        updates.update(_available_fields(parsed, _DRIVING_FIELDS))
    # A carried-forward or reconciled plug state is not a new observation.
    observed_plug = updates.get("plug_status") if "plug_status" not in electric_values else None
    allowed_fields = (CHARGING_FIELDS if charging else ()) + (_DRIVING_FIELDS if engine_running else ())
    updates.update({name: value for name, value in electric_values.items() if name in allowed_fields})
    if "plug_status" in allowed_fields and updates.get("plug_status", previous.status.plug_status) == 45:
        updates["remaining_charge_time_minutes"] = None

    updated = replace(previous, status=replace(previous.status, **updates))
    updated = expire_provisional_charging(client, updated, observed_plug=observed_plug)
    plug = updated.status.plug_status
    if updated.vehicle.supports_ev_data and "plug_status" in updates and plug is not None:
        state = _state(client, updated.vehicle.vin)
        if not state.acquired_at:
            # A full poll may be next. Remember only the published plug state,
            # without treating it as another observation or extending the window.
            state.provisional["plug_status"] = plug
    return updated


def _available_fields(status: LexusAUStatus, fields: tuple[str, ...]) -> dict[str, Any]:
    """Return parsed fields whose focused response supplied a value."""
    return {field: value for field in fields if (value := getattr(status, field)) is not None}
