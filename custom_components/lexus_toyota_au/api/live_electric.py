"""Rate-limited electric status reads and charge sample reconciliation."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from datetime import datetime
from time import monotonic
from typing import Any
from urllib.parse import urlencode

import httpx2 as httpx  # type: ignore

from .client import LexusAUBaseClient, _negative_electric_status_fields, _payload_section
from .const import ELECTRIC_REALTIME_STATUS_PATH, ELECTRIC_STATUS_PATH
from .exceptions import LexusAUAuthError, LexusAUProtocolError, LexusAURequestError
from .models import LexusAUSnapshot, LexusAUStatus

LOGGER = logging.getLogger(__name__)
EV_REQUEST_COOLDOWN_SECONDS = 120
CHARGING_FIELDS = (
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


@dataclass(slots=True)
class _ElectricPollState:
    vin: str
    last_post: float | None = None
    acquired_at: datetime | None = None
    values: dict[str, Any] = field(default_factory=dict)

    def remember(self, payload: dict[str, Any], acquired_at: datetime) -> None:
        """Keep the last known value for each field when a sample is partial."""
        parsed = LexusAUStatus.from_payload(payload)
        self.values.update({name: value for name in CHARGING_FIELDS if (value := getattr(parsed, name)) is not None})
        if parsed.plug_status == 45:
            self.values["remaining_charge_time_minutes"] = None
        self.acquired_at = acquired_at


def _state(client: LexusAUBaseClient, vin: str) -> _ElectricPollState:
    state = getattr(client, "_live_electric_poll_state", None)
    if not isinstance(state, _ElectricPollState) or state.vin != vin:
        state = _ElectricPollState(vin)
        client._live_electric_poll_state = state
    return state


def _acquisition(payload: dict[str, Any]) -> datetime | None:
    vehicle = _payload_section(payload).get("vehicleInfo")
    value = vehicle.get("acquisitionDatetime") if isinstance(vehicle, dict) else None
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        return None
    return result if result.tzinfo is not None else None


def _best_full_sample(snapshot: LexusAUSnapshot) -> tuple[datetime, dict[str, Any]] | None:
    """Prefer the newest acquisition, with the dedicated endpoint winning ties."""
    best = None
    for payload in (snapshot.electric_status, snapshot.status.raw.get("electricStatus")):
        if not isinstance(payload, dict) or _negative_electric_status_fields(payload):
            continue
        acquired_at = _acquisition(payload)
        if acquired_at is not None and (best is None or acquired_at > best[0]):
            best = acquired_at, payload
    return best


def reconcile_full_electric_status(client: LexusAUBaseClient, snapshot: LexusAUSnapshot) -> LexusAUSnapshot:
    """Prevent a full poll from overwriting newer live charge readings."""
    if not snapshot.vehicle.supports_ev_data:
        return snapshot
    state = _state(client, snapshot.vehicle.vin)
    sample = _best_full_sample(snapshot)
    if sample is not None:
        acquired_at, payload = sample
        if state.acquired_at is None or acquired_at > state.acquired_at:
            state.remember(payload, acquired_at)
    if not state.values:
        return snapshot
    # Leave the original electric payload intact for the charge-schedule calendar.
    return replace(snapshot, status=replace(snapshot.status, **state.values))


async def _read(client: LexusAUBaseClient, request_no: str) -> dict[str, Any] | None:
    path = f"{ELECTRIC_STATUS_PATH}?{urlencode({'realtime-status': request_no})}"
    response = await client._async_api_request("GET", path, profile="route")
    result = _payload_section(response).get("realtimeStatusResult")
    status = result.get("status") if isinstance(result, dict) else None
    if status == 9:
        return None
    if status != 0:
        raise LexusAUProtocolError(f"EV realtime status returned unexpected status: {status!r}")
    negative_fields = _negative_electric_status_fields(response)
    if negative_fields:
        raise LexusAURequestError("Focused electric status returned negative fields: " + ", ".join(sorted(negative_fields)))
    return response


async def _renew(client: LexusAUBaseClient) -> dict[str, Any] | None:
    acknowledgement = await client._async_api_request("POST", ELECTRIC_REALTIME_STATUS_PATH, profile="realtime")
    request_no = _payload_section(acknowledgement).get("appRequestNo")
    if not isinstance(request_no, str) or not request_no:
        raise LexusAUProtocolError("EV realtime status request returned no appRequestNo")
    client._realtime_status_request_no = request_no
    return await _read(client, request_no)


async def async_read_live_electric_status(
    client: LexusAUBaseClient, previous: LexusAUSnapshot
) -> dict[str, Any] | None:
    """Read the old ID first and make at most one background POST per cooldown."""
    state = _state(client, previous.vehicle.vin)
    baseline = _best_full_sample(previous)
    if baseline is not None and (state.acquired_at is None or baseline[0] > state.acquired_at):
        state.remember(baseline[1], baseline[0])

    request_no = getattr(client, "_realtime_status_request_no", None)
    if request_no is not None:
        try:
            response = await _read(client, request_no)
        except LexusAURequestError as err:
            if err.status_code not in (404, 410):
                raise
            LOGGER.debug("Realtime EV request ID is no longer available: HTTP %s", err.status_code)
        else:
            if response is not None:
                acquired_at = _acquisition(response)
                if acquired_at is None:
                    if state.acquired_at is None:
                        return response
                    LOGGER.debug("Ignoring realtime EV readings without a valid acquisition timestamp")
                    return None
                if state.acquired_at is None or acquired_at > state.acquired_at:
                    return response

    now = monotonic()
    if state.last_post is not None and now - state.last_post < EV_REQUEST_COOLDOWN_SECONDS:
        return None
    # Count attempts, not just successful POSTs, and do not invoke the client's
    # explicit refresh retry loop. A pending ID is checked on the next poll.
    state.last_post = now
    LOGGER.debug("Requesting a new realtime EV ID after stale, pending, or missing status")
    try:
        return await _renew(client)
    except (LexusAUAuthError, LexusAUProtocolError):
        raise
    except (LexusAURequestError, httpx.HTTPError, TimeoutError) as err:
        if not state.values or (isinstance(err, LexusAURequestError) and not err.is_transient):
            raise
        LOGGER.debug("Realtime EV renewal failed; retaining readings acquired at %s: %s", state.acquired_at, err)
        return None


def accept_live_electric_status(
    client: LexusAUBaseClient, previous: LexusAUSnapshot, payload: dict[str, Any] | None
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Commit a fresh sample once the focused endpoint reads have succeeded."""
    state = _state(client, previous.vehicle.vin)
    if payload is not None:
        acquired_at = _acquisition(payload)
        if acquired_at is not None and (state.acquired_at is None or acquired_at > state.acquired_at):
            state.remember(payload, acquired_at)
        elif state.acquired_at is not None:
            LOGGER.debug("Ignoring unconfirmed realtime EV acquisition %s (last accepted %s)", acquired_at, state.acquired_at)
            payload = None
    return payload, state.values
