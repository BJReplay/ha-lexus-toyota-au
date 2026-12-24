"""Rate-limited electric status reads and charge sample reconciliation."""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable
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
from .polling_client import (
    GRAPHQL_BATTERY_KEYS,
    GRAPHQL_CHARGING_KEYS,
    GRAPHQL_EV_SAMPLE_KEY,
    GRAPHQL_EV_TIMES_KEY,
)

LOGGER = logging.getLogger(__name__)
EV_REQUEST_COOLDOWN_SECONDS = 120
_INVALID_ACQUISITION_GRACE_SECONDS = 60
_PROVISIONAL_CHARGING_SECONDS = 180
_CHARGING_OBSERVATION_LIMIT = 32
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
_STOPPED_PLUG_STATES = (12, 36, 45)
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
    request_stale_since: dict[str, float] = field(default_factory=dict)
    request_alternate_at: dict[str, datetime | None] = field(default_factory=dict)
    realtime_primary_fields: set[str] = field(default_factory=set)
    charging_started_at: datetime | None = None
    charging_observations: deque[datetime] = field(default_factory=lambda: deque(maxlen=_CHARGING_OBSERVATION_LIMIT))
    acquired_at: dict[str, datetime] = field(default_factory=dict)
    values: dict[str, Any] = field(default_factory=dict)
    provisional: dict[str, Any] = field(default_factory=dict)
    provisional_charging_until: float | None = None
    provisional_stop_observed: bool = False
    retired_graphql_eta_at: datetime | None = None
    eta_from_graphql: bool = False
    electric_eta_watermark: datetime | None = None

    def is_newer(self, name: str, acquired_at: datetime) -> bool:
        previous = self.acquired_at.get(name)
        return previous is None or acquired_at > previous

    def remember(self, values: dict[str, Any], acquired_at: datetime, *, graphql: bool = False) -> bool:
        """Advance only the fields actually supplied by this sample."""
        updates = {name: value for name, value in values.items() if self.is_newer(name, acquired_at)}
        cutoff = self.retired_graphql_eta_at if graphql else self.electric_eta_watermark
        if cutoff is not None and acquired_at <= cutoff:
            updates.pop(_ETA, None)
        plug = updates.get("plug_status")
        if plug == 40:
            self.charging_observations.append(acquired_at)
            if self.values.get("plug_status", self.provisional.get("plug_status")) != 40:
                self.charging_started_at = acquired_at
        if values.get("plug_status") == 45:
            latest_plug = self.acquired_at.get("plug_status")
            if (
                self.values.get("plug_status") == 40
                and latest_plug is not None
                and acquired_at < latest_plug
                and (self.charging_started_at is None or self.charging_started_at < acquired_at)
            ):
                # The first retained charging observation after completion is
                # the restart bound; later observations must not hide its ETA.
                self.charging_started_at = min(
                    (observed for observed in self.charging_observations if observed > acquired_at),
                    default=latest_plug,
                )
            if plug == 45 and self.is_newer(_ETA, acquired_at):
                updates[_ETA] = None
        if _ETA in updates:
            self.eta_from_graphql = graphql and updates[_ETA] is not None
            if not graphql:
                self.advance_electric_eta_watermark(acquired_at)
        self.values.update(updates)
        self.acquired_at.update(dict.fromkeys(updates, acquired_at))
        return bool(updates)

    def advance_electric_eta_watermark(self, acquired_at: datetime) -> None:
        """Retain electric endpoint replay protection even when GraphQL wins publication."""
        cutoff = self.electric_eta_watermark
        if cutoff is None or acquired_at > cutoff:
            self.electric_eta_watermark = acquired_at

    def retire_graphql_eta(self, acquired_at: datetime) -> None:
        """Keep the GraphQL replay cutoff independent of the active ETA."""
        cutoff = self.retired_graphql_eta_at
        if cutoff is None or acquired_at > cutoff:
            self.retired_graphql_eta_at = acquired_at

    def remember_published_fallback(self, status: LexusAUStatus) -> None:
        """Keep previously published values, without certifying their freshness."""
        if not self.acquired_at:
            self.provisional.update({
                name: value for name in CHARGING_FIELDS if (value := getattr(status, name)) is not None
            })

    def observe_plug_fallback(self, plug: int | None) -> None:
        """Record a new plug observation as provisional session evidence."""
        if "plug_status" in self.acquired_at:
            return
        deadline = self.provisional_charging_until
        if plug in _STOPPED_PLUG_STATES:
            # An in-window stop does not arm a restart. Retire the previous
            # session's ETA only on the first eligible stop, not on repeats.
            if deadline is not None and not self.provisional_stop_observed and monotonic() >= deadline:
                self.provisional_stop_observed = True
                self.provisional.pop(_ETA, None)
                if self.eta_from_graphql:
                    self.retire_graphql_eta(self.acquired_at.pop(_ETA))
                    self.values.pop(_ETA, None)
                    self.eta_from_graphql = False
                elif _ETA in self.acquired_at:
                    self.values[_ETA] = None  # Keep its watermark to reject replays.
            return
        if plug != 40:
            return
        stopped = self.provisional_stop_observed
        self.provisional_stop_observed = False
        now = monotonic()
        if deadline is not None:
            if not stopped or now < deadline:
                return
            self.provisional.pop(_ETA, None)
        self.provisional["plug_status"] = 40
        self.provisional_charging_until = now + _PROVISIONAL_CHARGING_SECONDS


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


def _graphql_samples(payload: Any) -> list[tuple[datetime, dict[str, Any]]]:
    if not isinstance(payload, dict):
        return []
    payload = _payload_section(payload)
    provenance = payload.get(GRAPHQL_EV_SAMPLE_KEY, payload)
    if not isinstance(provenance, dict):
        return []
    sections = provenance.get(GRAPHQL_EV_TIMES_KEY)
    if not isinstance(sections, dict):
        acquired_at = _timestamp(provenance.get("lastTimestamp"))
        if acquired_at is None or _negative_electric_status_fields(provenance):
            return []
        return [(acquired_at, _sample_values(provenance))]
    samples = []
    for section, keys in (("battery", GRAPHQL_BATTERY_KEYS), ("charging", GRAPHQL_CHARGING_KEYS)):
        acquired_at = _timestamp(sections.get(section))
        fields = {key: provenance[key] for key in keys if key in provenance}
        if acquired_at is not None and fields and not _negative_electric_status_fields(fields):
            samples.append((acquired_at, _sample_values(fields)))
    return samples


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
    samples = [(acquired_at, values, False) for acquired_at, values in _electric_full_samples(snapshot)]
    samples.extend(
        (acquired_at, values, True)
        for acquired_at, values in _graphql_samples(snapshot.status.raw.get(GRAPHQL_EV_SAMPLE_KEY))
    )
    for acquired_at, values, graphql in sorted(samples, key=lambda sample: sample[0]):
        state.remember(values, acquired_at, graphql=graphql)


def _published_values(state: _ElectricPollState, *, observed_plug: int | None = None) -> dict[str, Any]:
    """Allow verified EV updates, preserving already-published fallback values."""
    if not state.acquired_at:
        if state.retired_graphql_eta_at is None:
            return {}
        # Fill only a missing plug state; do not replace an explicit observation.
        values = {_ETA: None}
        deadline = state.provisional_charging_until
        if (
            observed_plug is None
            and deadline is not None
            and monotonic() < deadline
            and state.provisional.get("plug_status") == 40
        ):
            values["plug_status"] = 40
        return values
    values = {name: state.values.get(name, state.provisional.get(name)) for name in CHARGING_FIELDS}
    eta_time = state.acquired_at.get(_ETA)
    if values["plug_status"] == 45 or (
        state.charging_started_at is not None and (eta_time is None or eta_time < state.charging_started_at)
    ):
        values[_ETA] = None
    return values


def expire_provisional_charging(
    client: LexusAUBaseClient, snapshot: LexusAUSnapshot, *, observed_plug: int | None = None
) -> LexusAUSnapshot:
    """Apply a new focused plug observation and bound provisional publication."""
    if not snapshot.vehicle.supports_ev_data:
        return snapshot
    state = _state(client, snapshot.vehicle.vin)
    if "plug_status" in state.acquired_at:
        return snapshot
    if observed_plug is not None and observed_plug == snapshot.status.plug_status:
        state.observe_plug_fallback(observed_plug)
    deadline = state.provisional_charging_until
    if deadline is None or monotonic() < deadline:
        return snapshot
    if snapshot.status.plug_status == 40:
        return replace(snapshot, status=replace(snapshot.status, plug_status=None, remaining_charge_time_minutes=None))
    if snapshot.status.remaining_charge_time_minutes is not None and _ETA not in state.acquired_at:
        return replace(snapshot, status=replace(snapshot.status, remaining_charge_time_minutes=None))
    return snapshot


def reconcile_full_electric_status(client: LexusAUBaseClient, snapshot: LexusAUSnapshot) -> LexusAUSnapshot:
    """Prevent a full poll from overwriting newer live charge readings."""
    if not snapshot.vehicle.supports_ev_data:
        return snapshot
    state = _state(client, snapshot.vehicle.vin)
    state.observe_plug_fallback(snapshot.status.plug_status)
    _remember_full_samples(state, snapshot)
    values = _published_values(state, observed_plug=snapshot.status.plug_status)
    if not values and snapshot.status.plug_status == 45:
        values[_ETA] = None
    # Leave the original electric payload intact for the charge-schedule calendar.
    result = replace(snapshot, status=replace(snapshot.status, **values)) if values else snapshot
    result = expire_provisional_charging(client, result)
    state.remember_published_fallback(result.status)
    return result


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
    state.request_stale_since.clear()
    state.request_alternate_at.clear()
    state.invalid_acquisition_since = None
    # Only a sample explicitly attributed to this ID can seed its history.
    payload = previous.electric_status
    if request_no is None or not isinstance(payload, dict):
        return
    result = _payload_section(payload).get("realtimeStatusResult")
    if not isinstance(result, dict) or result.get("status") != 0 or result.get("appRequestNo") != request_no:
        return
    acquired_at = _acquisition(payload)
    if acquired_at is not None and not _negative_electric_status_fields(payload):
        _record_charge_progress(state, _sample_values(payload), acquired_at)


def _record_charge_progress(state: _ElectricPollState, values: dict[str, Any], acquired_at: datetime) -> bool:
    """Watch for missing realtime fields across IDs without comparing ID clocks."""
    now = monotonic()
    progressed = False
    for name in _PRIMARY_CHARGE_FIELDS:
        prior = state.request_acquired_at.get(name)
        if name in values and (prior is None or acquired_at > prior):
            state.realtime_primary_fields.add(name)
            state.request_acquired_at[name] = acquired_at
            state.request_stale_since.pop(name, None)
            state.request_alternate_at.pop(name, None)
            progressed = True
        elif name in state.realtime_primary_fields:
            # A prior ID establishes field coverage, not the new ID's clock.
            # During a realtime gap, accepted updates from another source can
            # keep the published field fresh without forcing another POST.
            published_at = state.acquired_at.get(name)
            if name not in state.request_stale_since or published_at != state.request_alternate_at.get(name):
                state.request_stale_since[name] = now
                state.request_alternate_at[name] = published_at
    stalled = any(now - since >= EV_REQUEST_COOLDOWN_SECONDS for since in state.request_stale_since.values())
    return progressed and not stalled


async def async_read_live_electric_status(
    client: LexusAUBaseClient,
    previous: LexusAUSnapshot,
    *,
    on_sample: Callable[[], None] | None = None,
) -> list[dict[str, Any]]:
    """Read the old ID first and make at most one background POST per cooldown."""
    state = _state(client, previous.vehicle.vin)
    state.remember_published_fallback(previous.status)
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
                samples.append(response)
                if on_sample is not None:
                    on_sample()
                if acquired_at is None:
                    now = monotonic()
                    invalid = state.invalid_acquisition_since
                    if invalid is None or invalid[0] != request_no:
                        state.invalid_acquisition_since = (request_no, now)
                        return samples
                    if now - invalid[1] < _INVALID_ACQUISITION_GRACE_SECONDS:
                        return samples
                else:
                    state.invalid_acquisition_since = None
                    values = _sample_values(response)
                    progresses = _record_charge_progress(state, values, acquired_at)
                    plug = values.get("plug_status")
                    ends_charging = (
                        plug in _STOPPED_PLUG_STATES
                        and plug != state.values.get("plug_status", state.provisional.get("plug_status"))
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
            if on_sample is not None:
                on_sample()
            acquired_at = _acquisition(replacement)
            if acquired_at is not None:
                _record_charge_progress(state, _sample_values(replacement), acquired_at)
    return samples


def _observe_focused_plugs(
    state: _ElectricPollState,
    observations: list[tuple[int, int]],
    ordered_etas: list[tuple[int, datetime, Any]],
    graphql_eta: tuple[int, datetime] | None,
) -> None:
    """Apply provisional session evidence in response order, not acquisition order."""
    last_stop = max((index for index, plug in observations if plug in _STOPPED_PLUG_STATES), default=-1)
    for index, plug in observations:
        if plug == 40 and index < last_stop:
            # Do not open a window for a start superseded by a stop in this poll.
            continue
        deadline = state.provisional_charging_until
        if (
            plug in _STOPPED_PLUG_STATES
            and deadline is not None
            and not state.provisional_stop_observed
            and monotonic() >= deadline
        ):
            # Retire pre-stop ETA samples. A discarded GraphQL timestamp must
            # not block an equal or earlier realtime ETA from after the stop.
            for eta_index, acquired_at, eta in ordered_etas:
                if eta_index < index:
                    state.remember({_ETA: eta}, acquired_at)
                    # Record the replay cutoff even if GraphQL was still ahead.
                    state.advance_electric_eta_watermark(acquired_at)
            if graphql_eta is not None and graphql_eta[0] < index:
                state.retire_graphql_eta(graphql_eta[1])
        state.observe_plug_fallback(plug)


def accept_live_electric_status(
    client: LexusAUBaseClient,
    previous: LexusAUSnapshot,
    samples: list[dict[str, Any]],
    *,
    graphql: dict[str, Any] | None = None,
    graphql_after_samples: int | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Commit fresh fields once the focused endpoint reads have succeeded."""
    state = _state(client, previous.vehicle.vin)
    accepted = None
    untimestamped = None
    untimestamped_plug = None
    observed_plugs: list[tuple[int, int]] = []
    ordered_etas: list[tuple[int, datetime, Any]] = []
    graphql_eta: tuple[int, datetime] | None = None
    timestamped: list[tuple[datetime, dict[str, Any], dict[str, Any] | None]] = []
    for index, payload in enumerate(samples):
        # Odd slots are realtime samples; even slots are the gaps between them.
        position = 2 * index + 1
        acquired_at = _acquisition(payload)
        if acquired_at is not None:
            values = _sample_values(payload)
            timestamped.append((acquired_at, values, payload))
            if _ETA in values:
                ordered_etas.append((position, acquired_at, values[_ETA]))
        else:
            untimestamped = payload
            untimestamped_plug = LexusAUStatus.from_payload(payload).plug_status
            if untimestamped_plug is not None:
                observed_plugs.append((position, untimestamped_plug))
    for acquired_at, values in _graphql_samples(graphql):
        timestamped.append((acquired_at, values, None))
        if graphql_after_samples is not None and _ETA in values:
            graphql_eta = (2 * graphql_after_samples, acquired_at)
    omitted_plug = untimestamped_plug is None and bool(observed_plugs)
    if (
        observed_plugs
        and "plug_status" not in state.acquired_at
        and (omitted_plug or state.acquired_at or any(values for _, values, _ in timestamped) or len(observed_plugs) > 1)
        and not any("plug_status" in values for _, values, _ in timestamped)
    ):
        # A single raw observation present in the selected payload can still
        # be handled after merging the focused snapshot.
        _observe_focused_plugs(state, observed_plugs, ordered_etas, graphql_eta)
    for acquired_at, values, payload in sorted(timestamped, key=lambda sample: sample[0]):
        if state.remember(values, acquired_at, graphql=payload is None):
            if payload is not None:
                accepted = payload
        else:
            LOGGER.debug("Ignoring EV sample with no newer fields (acquisition %s)", acquired_at)
    if accepted is None and not state.acquired_at:
        latest_plug = observed_plugs[-1][1] if observed_plugs else None
        values = _published_values(state, observed_plug=latest_plug)
        if omitted_plug:
            # Keep the replacement payload's other fields, but do not let a
            # missing plug field erase an explicit observation from this poll.
            values["plug_status"] = latest_plug
        return untimestamped, values
    return accepted, _published_values(state)
