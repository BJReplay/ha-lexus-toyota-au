"""Focused status polling used while a vehicle is active."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from .client import (
    LexusAUBaseClient,
    _merge_payload_sections,
    _negative_electric_status_fields,
    _payload_section,
)
from .const import REMOTE_ENGINE_STATUS_PATH
from .exceptions import LexusAURequestError
from .models import LexusAUSnapshot, LexusAUStatus

LOGGER = logging.getLogger(__name__)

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
        calls.append(_async_get_fresh_live_electric_status(client, previous))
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


async def _async_get_fresh_live_electric_status(
    client: LexusAUBaseClient,
    previous: LexusAUSnapshot,
) -> dict[str, Any] | None:
    """Try the current ID first, renewing it once when its sample is stale."""
    vin = previous.vehicle.vin
    previous_acquisition = _electric_acquisition_time(previous.electric_status)
    last_vin, last_acquisition = getattr(client, "_last_live_electric_sample", (None, None))
    if last_vin == vin and last_acquisition is not None:
        if previous_acquisition is None or last_acquisition > previous_acquisition:
            previous_acquisition = last_acquisition

    reused_id = getattr(client, "_realtime_status_request_no", None)
    response = await client.async_get_realtime_electric_status()
    acquisition = _electric_acquisition_time(response)
    if (
        reused_id is not None
        and client._realtime_status_request_no == reused_id
        and previous_acquisition is not None
        and acquisition is not None
        and acquisition <= previous_acquisition
    ):
        LOGGER.debug(
            "Realtime EV acquisition did not advance (%s <= %s); requesting a new ID",
            acquisition,
            previous_acquisition,
        )
        client._realtime_status_request_no = None
        response = await client.async_get_realtime_electric_status()
        acquisition = _electric_acquisition_time(response)

    negative_fields = _negative_electric_status_fields(response)
    if negative_fields:
        raise LexusAURequestError("Focused electric status returned negative fields: " + ", ".join(sorted(negative_fields)))
    if acquisition is not None:
        if previous_acquisition is not None and acquisition < previous_acquisition:
            LOGGER.debug("Ignoring older realtime EV acquisition (%s < %s)", acquisition, previous_acquisition)
            return None
        # Keep the watermark across full polls without replacing the schedule payload.
        setattr(client, "_last_live_electric_sample", (vin, acquisition))
    return response


def _electric_acquisition_time(response: dict[str, Any] | None) -> datetime | None:
    """Read the acquisition time of the charge sample, not the HTTP response."""
    if response is None:
        return None
    vehicle_info = _payload_section(response).get("vehicleInfo")
    timestamp = vehicle_info.get("acquisitionDatetime") if isinstance(vehicle_info, dict) else None
    if not isinstance(timestamp, str):
        return None
    try:
        acquisition = datetime.fromisoformat(timestamp)
    except ValueError:
        return None
    return acquisition if acquisition.tzinfo is not None else None


def _available_fields(status: LexusAUStatus, fields: tuple[str, ...]) -> dict[str, Any]:
    """Return parsed fields whose focused response supplied a value."""
    return {field: value for field in fields if (value := getattr(status, field)) is not None}
