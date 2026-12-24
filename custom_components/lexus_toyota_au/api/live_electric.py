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
from .polling_client import GRAPHQL_EV_SAMPLE_KEY

LOGGER = logging.getLogger(__name__)
EV_REQUEST_COOLDOWN_SECONDS = 120
_INVALID_ACQUISITION_GRACE_SECONDS = 60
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
_PRIMARY_CHARGE_FIELDS = ("battery_level", "ev_range")
_ETA = "remaining_charge_time_minutes"


class _UnusableRequestID(LexusAUProtocolError):
    """The GET response no longer represents a usable realtime request."""


@dataclass(slots=True)
class _ElectricPollState:
    vin: str
    last_post: float | None = None
    invalid_acquisition_since: tuple[str, float] | None = None
    request_no: str | None = None
    request_acquired_at: dict[str, datetime] = field(default_factory=dict)
    acquired_at: dict[str, datetime] = field(default_factory=dict)
    values: dict[str, Any] = field(default_factory=dict)

    def is_newer(self, name: str, acquired_at: datetime) -> bool:
        previous = self.acquired_at.get(name)
        return previous is None or acquired_at > previous

    def remember(self, values: dict[str, Any], acquired_at: datetime) -> bool:
        """Advance only the fields actually supplied by this sample."""
        updates = {name: value for name, value in values.items() if self.is_newer(name, acquired_at)}
        if updates.get("plug_status") == 45 and self.is_newer(_ETA, acquired_at):
            updates[_ETA] = None
        self.values.update(updates)
        self.acquired_at.update(dict.fromkeys(updates, acquired_at))
        return bool(updates)


def _state(client: LexusAUBaseClient, vin: str) -> _ElectricPollState:
    state = getattr(client, "_live_electric_poll_state", None)
    if not isinstance(state, _ElectricPollState) or state.vin != vin:
        state = _ElectricPollState(vin)
        client._live_electric_poll_state = state
    return state


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        return None
    return result if result.tzinfo is not None else None


def _acquisition(payload: dict[str, Any]) -> datetime | None:
    vehicle = _payload_section(payload).get("vehicleInfo")
    return _timestamp(vehicle.get("acquisitionDatetime")) if isinstance(vehicle, dict) else None


def _sample_values(payload: dict[str, Any]) -> dict[str, Any]:
    parsed = LexusAUStatus.from_payload(payload)
    return {name: value for name in CHARGING_FIELDS if (value := getattr(parsed, name)) is not None}


def _graphql_sample(payload: Any) -> tuple[datetime, dict[str, Any]] | None:
    if not isinstance(payload, dict):
        return None
    payload = _payload_section(payload)
    if _negative_electric_status_fields(payload):
        return None
    acquired_at = _timestamp(payload.get("lastTimestamp"))
    if acquired_at is None:
        return None
    return acquired_at, _sample_values(payload)


def _electric_full_samples(snapshot: LexusAUSnapshot) -> list[tuple[datetime, dict[str, Any]]]:
    samples = []
    for payload in (snapshot.electric_status, snapshot.status.raw.get("electricStatus")):
        if not isinstance(payload, dict) or _negative_electric_status_fields(payload):
            continue
        acquired_at = _acquisition(payload)
        if acquired_at is not None:
            samples.append((acquired_at, _sample_values(payload)))
    return samples


def _remember_full_samples(state: _ElectricPollState, snapshot: LexusAUSnapshot) -> None:
    """Merge by field and source time; prefer the dedicated endpoint on ties."""
    samples = _electric_full_samples(snapshot)
    graphql = _graphql_sample(snapshot.status.raw.get(GRAPHQL_EV_SAMPLE_KEY))
    if graphql is not None:
        samples.append(graphql)
    for acquired_at, values in sorted(samples, key=lambda sample: sample[0], reverse=True):
        state.remember(values, acquired_at)


def _published_values(state: _ElectricPollState) -> dict[str, Any]:
    """Publish only verified EV fields after a timestamped baseline exists."""
    if not state.acquired_at:
        return {}
    values = {name: state.values.get(name) for name in CHARGING_FIELDS}
    # Suppress ETA in the published state, without discarding a newer partial
    # ETA which may belong to an out-of-order charging restart.
    if values["plug_status"] == 45:
        values[_ETA] = None
    return values


def reconcile_full_electric_status(client: LexusAUBaseClient, snapshot: LexusAUSnapshot) -> LexusAUSnapshot:
    """Prevent a full poll from overwriting newer live charge readings."""
    if not snapshot.vehicle.supports_ev_data:
        return snapshot
    state = _state(client, snapshot.vehicle.vin)
    _remember_full_samples(state, snapshot)
    values = _published_values(state)
    if not values and snapshot.status.plug_status == 45:
        values[_ETA] = None
    if not values:
        return snapshot
    # Leave the original electric payload intact for the charge-schedule calendar.
    return replace(snapshot, status=replace(snapshot.status, **values))


def _clear_request_id(client: LexusAUBaseClient, request_no: str) -> None:
    if client._realtime_status_request_no == request_no:
        client._realtime_status_request_no = None


async def _read(client: LexusAUBaseClient, request_no: str) -> dict[str, Any] | None:
    path = f"{ELECTRIC_STATUS_PATH}?{urlencode({'realtime-status': request_no})}"
    try:
        response = await client._async_api_request("GET", path, profile="route")
    except LexusAURequestError as err:
        if err.status_code in (404, 410):
            _clear_request_id(client, request_no)
            raise _UnusableRequestID(f"Realtime EV request ID is unavailable (HTTP {err.status_code})") from err
        raise
    result = _payload_section(response).get("realtimeStatusResult")
    status = result.get("status") if isinstance(result, dict) else None
    if status == 9:
        return None
    if status != 0:
        _clear_request_id(client, request_no)
        raise _UnusableRequestID(f"EV realtime status returned unexpected status: {status!r}")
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


def _can_retain_readings(state: _ElectricPollState, err: Exception, operation: str) -> bool:
    if not state.values or (isinstance(err, LexusAURequestError) and not err.is_transient):
        return False
    LOGGER.debug(
        "Realtime EV %s failed; retaining readings (latest acquisition %s): %s",
        operation,
        max(state.acquired_at.values(), default=None),
        err,
    )
    return True


def _track_request(state: _ElectricPollState, request_no: str | None, previous: LexusAUSnapshot) -> None:
    if state.request_no == request_no:
        return
    state.request_no = request_no
    state.request_acquired_at.clear()
    state.invalid_acquisition_since = None
    # Seed a reused ID from the non-GraphQL electric sources only. A newer
    # GraphQL sample must never move the realtime request's progress baseline.
    for acquired_at, values in _electric_full_samples(previous):
        _record_charge_progress(state, values, acquired_at)


def _record_charge_progress(state: _ElectricPollState, values: dict[str, Any], acquired_at: datetime) -> bool:
    progressed = False
    for name in _PRIMARY_CHARGE_FIELDS:
        prior = state.request_acquired_at.get(name)
        if name in values and (prior is None or acquired_at > prior):
            state.request_acquired_at[name] = acquired_at
            progressed = True
    return progressed


async def async_read_live_electric_status(
    client: LexusAUBaseClient, previous: LexusAUSnapshot
) -> list[dict[str, Any]]:
    """Read the old ID first and make at most one background POST per cooldown."""
    state = _state(client, previous.vehicle.vin)
    _remember_full_samples(state, previous)
    samples: list[dict[str, Any]] = []
    request_no = getattr(client, "_realtime_status_request_no", None)
    _track_request(state, request_no, previous)
    if request_no is not None:
        try:
            response = await _read(client, request_no)
        except _UnusableRequestID as err:
            LOGGER.debug("Discarded unusable cached realtime EV request: %s", err)
        except (LexusAUAuthError, LexusAUProtocolError):
            raise
        except (LexusAURequestError, httpx.HTTPError, TimeoutError) as err:
            if not _can_retain_readings(state, err, "cached ID read"):
                raise
            # A transport failure or rate limit is not evidence the ID expired.
            return samples
        else:
            if response is not None:
                acquired_at = _acquisition(response)
                if acquired_at is None:
                    if not state.acquired_at:
                        samples.append(response)
                    else:
                        LOGGER.debug("Ignoring realtime EV readings without a valid acquisition timestamp")
                    now = monotonic()
                    invalid = state.invalid_acquisition_since
                    if invalid is None or invalid[0] != request_no:
                        state.invalid_acquisition_since = (request_no, now)
                        return samples
                    if now - invalid[1] < _INVALID_ACQUISITION_GRACE_SECONDS:
                        return samples
                else:
                    state.invalid_acquisition_since = None
                    samples.append(response)
                    values = _sample_values(response)
                    progresses = _record_charge_progress(state, values, acquired_at)
                    plug = values.get("plug_status")
                    ends_charging = (
                        plug in (12, 36, 45)
                        and plug != state.values.get("plug_status")
                        and state.is_newer("plug_status", acquired_at)
                    )
                    if progresses or ends_charging:
                        return samples
            else:
                state.invalid_acquisition_since = None

    now = monotonic()
    if state.last_post is not None and now - state.last_post < EV_REQUEST_COOLDOWN_SECONDS:
        return samples
    # Count attempts, not just successful POSTs, and do not invoke the client's
    # explicit refresh retry loop. A pending ID is checked on the next poll.
    state.last_post = now
    state.invalid_acquisition_since = None
    LOGGER.debug("Requesting a new realtime EV ID after stale, pending, or missing status")
    try:
        replacement = await _renew(client)
    except _UnusableRequestID as err:
        if not state.values:
            raise
        LOGGER.debug("Replacement EV request was unusable; retaining accepted readings: %s", err)
    except (LexusAUAuthError, LexusAUProtocolError):
        raise
    except (LexusAURequestError, httpx.HTTPError, TimeoutError) as err:
        if not _can_retain_readings(state, err, "renewal"):
            raise
    else:
        _track_request(state, client._realtime_status_request_no, previous)
        if replacement is not None:
            samples.append(replacement)
            acquired_at = _acquisition(replacement)
            if acquired_at is not None:
                _record_charge_progress(state, _sample_values(replacement), acquired_at)
    return samples


def accept_live_electric_status(
    client: LexusAUBaseClient,
    previous: LexusAUSnapshot,
    samples: list[dict[str, Any]],
    *,
    graphql: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Commit fresh fields once the focused endpoint reads have succeeded."""
    state = _state(client, previous.vehicle.vin)
    accepted = None
    untimestamped = None
    timestamped: list[tuple[datetime, dict[str, Any], dict[str, Any] | None]] = []
    for payload in samples:
        acquired_at = _acquisition(payload)
        if acquired_at is not None:
            timestamped.append((acquired_at, _sample_values(payload), payload))
        else:
            untimestamped = payload
    graphql_sample = _graphql_sample(graphql)
    if graphql_sample is not None:
        timestamped.append((*graphql_sample, None))
    for acquired_at, values, payload in sorted(timestamped, key=lambda sample: sample[0], reverse=True):
        if state.remember(values, acquired_at):
            if payload is not None and accepted is None:
                accepted = payload
        else:
            LOGGER.debug("Ignoring EV sample with no newer fields (acquisition %s)", acquired_at)
    if accepted is None and not state.acquired_at:
        accepted = untimestamped
    return accepted, _published_values(state)
