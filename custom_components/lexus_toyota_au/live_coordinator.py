"""Adaptive polling coordinator for charging and driving vehicles."""

from __future__ import annotations

import logging
from datetime import timedelta
from enum import StrEnum
from time import monotonic

import httpx2 as httpx  # type: ignore
from homeassistant.exceptions import ConfigEntryAuthFailed  # type: ignore
from homeassistant.helpers.update_coordinator import UpdateFailed  # type: ignore

from .api import LexusAUAuthError, LexusAURequestError, LexusAUSnapshot
from .api.live_electric import reconcile_full_electric_status
from .api.live_status import _RANGE_FIELDS, async_get_live_snapshot
from .const import ACTIVE_REFRESH_INTERVAL_SECONDS, BACKGROUND_POLL_MAX_BACKOFF_FACTOR
from .coordinator import LexusAUCoordinator

LOGGER = logging.getLogger(__name__)

_DRIVING_LOCATION_FIELDS = ("latitude", "longitude")
_DRIVING_DISTANCE_FIELDS = ("odometer", "trip_a", "trip_b")
_LOCATION_CHANGE_THRESHOLD = 0.0001


class PollMode(StrEnum):
    """Current background polling mode."""

    NORMAL = "normal"
    CHARGING = "charging"
    ENGINE_RUNNING = "engine_running"
    CHARGING_AND_ENGINE_RUNNING = "charging_and_engine_running"

    @property
    def label(self) -> str:
        """Return the display label for this polling mode."""
        return _POLL_MODE_LABELS[self]


_POLL_MODE_LABELS = {
    PollMode.NORMAL: "Normal",
    PollMode.CHARGING: "Charging",
    PollMode.ENGINE_RUNNING: "Engine Running",
    PollMode.CHARGING_AND_ENGINE_RUNNING: "Charging and Engine Running",
}


class LexusAULiveCoordinator(LexusAUCoordinator):
    """Use focused one-minute polls while charging or driving."""

    def __init__(self, hass, entry, client) -> None:
        super().__init__(hass, entry, client)
        self._last_full_refresh_monotonic: float | None = None
        self._previous_snapshot: LexusAUSnapshot | None = None

    @property
    def poll_mode(self) -> PollMode:
        """Return the current mode calculated from the latest snapshots."""
        return _poll_mode(self.data, self._previous_snapshot)

    async def _async_fetch_data(
        self,
        *,
        use_realtime_electric_status: bool = False,
    ) -> LexusAUSnapshot:
        """Fetch either a complete snapshot or the active fields that are due."""
        previous_snapshot = self.data
        mode = _poll_mode(self.data, self._previous_snapshot)
        full_refresh_due = self._full_refresh_due()
        focused = self.data is not None and mode is not PollMode.NORMAL and not full_refresh_due and not use_realtime_electric_status

        try:
            if focused:
                snapshot = await async_get_live_snapshot(
                    self.client,
                    self.data,
                    charging=mode in (PollMode.CHARGING, PollMode.CHARGING_AND_ENGINE_RUNNING),
                    engine_running=mode in (PollMode.ENGINE_RUNNING, PollMode.CHARGING_AND_ENGINE_RUNNING),
                )
                poll_kind = "focused"
            else:
                snapshot = await self.client.async_get_snapshot(
                    use_realtime_electric_status=use_realtime_electric_status,
                )
                snapshot = reconcile_full_electric_status(self.client, snapshot)
                self._last_full_refresh_monotonic = monotonic()
                poll_kind = "full"
        except LexusAUAuthError as err:
            self._apply_live_poll_interval(
                success=False,
                snapshot=self.data,
                previous_snapshot=self._previous_snapshot,
            )
            raise ConfigEntryAuthFailed from err
        except (LexusAURequestError, httpx.HTTPError, TimeoutError) as err:
            self._apply_live_poll_interval(
                success=False,
                snapshot=self.data,
                previous_snapshot=self._previous_snapshot,
            )
            raise UpdateFailed(str(err)) from err
        else:
            self._previous_snapshot = previous_snapshot
            self._apply_live_poll_interval(
                success=True,
                snapshot=snapshot,
                previous_snapshot=previous_snapshot,
            )
            LOGGER.debug(
                "Completed %s poll (mode=%s, full_refresh_due=%s)",
                poll_kind,
                _poll_mode(snapshot),
                full_refresh_due,
            )
            return snapshot

    def _full_refresh_due(self) -> bool:
        """Keep the complete snapshot on the configured background cadence."""
        if self._last_full_refresh_monotonic is None:
            return True
        return monotonic() - self._last_full_refresh_monotonic >= self._base_refresh_interval_seconds

    def _apply_live_poll_interval(
        self,
        *,
        success: bool,
        snapshot: LexusAUSnapshot | None,
        previous_snapshot: LexusAUSnapshot | None,
    ) -> None:
        """Select an exact active interval or the normal jittered interval."""
        if success:
            self._poll_failure_count = 0
        else:
            self._poll_failure_count += 1

        mode = _poll_mode(snapshot, previous_snapshot)
        if mode is PollMode.NORMAL:
            next_poll_seconds = self._next_background_poll_seconds()
        else:
            backoff_factor = min(
                2**self._poll_failure_count,
                BACKGROUND_POLL_MAX_BACKOFF_FACTOR,
            )
            next_poll_seconds = ACTIVE_REFRESH_INTERVAL_SECONDS * backoff_factor

        self.update_interval = timedelta(seconds=next_poll_seconds)
        LOGGER.debug(
            "Next background poll in %.1fs (mode=%s, success=%s, consecutive_failures=%d)",
            next_poll_seconds,
            mode,
            success,
            self._poll_failure_count,
        )


def _poll_mode(
    snapshot: LexusAUSnapshot | None,
    previous_snapshot: LexusAUSnapshot | None = None,
) -> PollMode:
    """Return the active mode represented by a snapshot."""
    if snapshot is None:
        return PollMode.NORMAL
    charging = snapshot.status.plug_status == 40 or _ev_metrics_changed(snapshot, previous_snapshot, increasing=True)
    engine_running = (
        snapshot.status.engine_running is True
        or (snapshot.status.speed is not None and snapshot.status.speed > 0)
        or _ev_metrics_changed(snapshot, previous_snapshot, increasing=False)
        or _driving_activity_changed(snapshot, previous_snapshot)
        or _range_fields_changed(snapshot, previous_snapshot, increasing=False)
    )
    if charging and engine_running:
        return PollMode.CHARGING_AND_ENGINE_RUNNING
    if charging:
        return PollMode.CHARGING
    if engine_running:
        return PollMode.ENGINE_RUNNING
    return PollMode.NORMAL


def _driving_activity_changed(
    snapshot: LexusAUSnapshot,
    previous_snapshot: LexusAUSnapshot | None,
) -> bool:
    """Return whether location or accumulated distance indicates movement."""
    if previous_snapshot is None:
        return False
    location_changed = any(
        current is not None and previous is not None and round(abs(current - previous), 6) >= _LOCATION_CHANGE_THRESHOLD
        for current, previous in (
            (getattr(snapshot.status, field), getattr(previous_snapshot.status, field)) for field in _DRIVING_LOCATION_FIELDS
        )
    )
    distance_increased = any(
        current is not None and previous is not None and current > previous
        for current, previous in (
            (getattr(snapshot.status, field), getattr(previous_snapshot.status, field)) for field in _DRIVING_DISTANCE_FIELDS
        )
    )
    return location_changed or distance_increased


def _range_fields_changed(
    snapshot: LexusAUSnapshot,
    previous_snapshot: LexusAUSnapshot | None,
    *,
    increasing: bool,
) -> bool:
    """Return whether a range field changed."""
    if previous_snapshot is None:
        return False
    return any(
        current is not None and previous is not None and (current > previous if increasing else current < previous)
        for current, previous in ((getattr(snapshot.status, field), getattr(previous_snapshot.status, field)) for field in _RANGE_FIELDS)
    )


def _ev_metrics_changed(
    snapshot: LexusAUSnapshot,
    previous_snapshot: LexusAUSnapshot | None,
    *,
    increasing: bool,
) -> bool:
    """Return whether EV range or charge moved in the requested direction."""
    if previous_snapshot is None:
        return False
    return any(
        current is not None and previous is not None and (current > previous if increasing else current < previous)
        for current, previous in (
            (snapshot.status.ev_range, previous_snapshot.status.ev_range),
            (snapshot.status.battery_level, previous_snapshot.status.battery_level),
        )
    )
