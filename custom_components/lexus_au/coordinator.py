"""Data coordinator for Lexus Connected AU."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Callable
from datetime import timedelta
from time import monotonic

import httpx2 as httpx  # type: ignore
from homeassistant.config_entries import ConfigEntry  # type: ignore
from homeassistant.exceptions import ConfigEntryAuthFailed  # type: ignore
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed  # type: ignore

from .api import LexusAUAuthError, LexusAUClient, LexusAURequestError, LexusAUSnapshot
from .const import (
    BACKGROUND_POLL_JITTER_RATIO,
    BACKGROUND_POLL_MAX_BACKOFF_FACTOR,
    COMMAND_CONFIRMATION_POLL_INTERVAL_SECONDS,
    COMMAND_CONFIRMATION_TIMEOUT_SECONDS,
    CONF_REFRESH_INTERVAL_SECONDS,
    DEFAULT_REFRESH_INTERVAL_SECONDS,
    DOMAIN,
)

LOGGER = logging.getLogger(__name__)

SnapshotPredicate = Callable[[LexusAUSnapshot], bool]


class LexusAUCoordinator(DataUpdateCoordinator[LexusAUSnapshot]):
    """Coordinate Lexus Australia status polling and commands."""

    def __init__(
        self,
        hass,
        entry: ConfigEntry,
        client: LexusAUClient,
    ) -> None:
        """Initialize the coordinator."""
        self.entry = entry
        self.client = client
        self._command_confirmation_task: asyncio.Task | None = None
        self._post_setup_refresh_task: asyncio.Task | None = None
        self._initial_refresh_complete = False
        self._base_refresh_interval_seconds = entry.options.get(
            CONF_REFRESH_INTERVAL_SECONDS,
            DEFAULT_REFRESH_INTERVAL_SECONDS,
        )
        self._poll_failure_count = 0
        update_interval = timedelta(
            seconds=self._next_background_poll_seconds(),
        )
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=update_interval,
            always_update=False,
        )

    async def _async_update_data(self) -> LexusAUSnapshot:
        """Fetch the latest vehicle snapshot."""
        try:
            snapshot = await self.client.async_get_snapshot(
                use_realtime_electric_status=self._initial_refresh_complete,
            )
        except LexusAUAuthError as err:
            self._apply_next_background_poll(success=False)
            raise ConfigEntryAuthFailed from err
        except (LexusAURequestError, httpx.HTTPError) as err:
            self._apply_next_background_poll(success=False)
            raise UpdateFailed(str(err)) from err
        else:
            self._initial_refresh_complete = True
            self._apply_next_background_poll(success=True)
            return snapshot

    def schedule_post_setup_refresh(self) -> None:
        """Fetch fresh EV data after the initial entities have been created."""
        if (
            self.data is None
            or not self.data.vehicle.supports_ev_data
            or self._post_setup_refresh_task is not None
        ):
            return
        self._post_setup_refresh_task = self.hass.async_create_task(
            self._async_post_setup_refresh()
        )

    async def _async_post_setup_refresh(self) -> None:
        try:
            await self.async_request_refresh()
        finally:
            self._post_setup_refresh_task = None

    async def async_refresh_vehicle(self) -> None:
        """Request a fresh upload from the vehicle, then refresh coordinator data."""
        await self._async_request_remote_refresh()
        await self.async_request_refresh()

    async def async_wake_vehicle(self) -> None:
        """Wake the vehicle so a later refresh can retrieve fresh state."""
        await self.client.async_wake_vehicle()

    async def async_shutdown(self) -> None:
        """Cancel outstanding background work."""
        await self._async_cancel_command_confirmation_task()
        task = self._post_setup_refresh_task
        if task is not None:
            self._post_setup_refresh_task = None
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def async_lock_doors(self) -> None:
        """Lock the vehicle and confirm the updated state."""
        await self.client.async_lock_doors()
        await self._async_begin_command_confirmation(
            command_name="door lock",
            predicate=_snapshot_is_locked,
        )

    async def async_unlock_doors(self) -> None:
        """Unlock the vehicle and confirm the updated state."""
        await self.client.async_unlock_doors()
        await self._async_begin_command_confirmation(
            command_name="door unlock",
            predicate=_snapshot_is_unlocked,
        )

    async def async_engine_start(self) -> None:
        """Start the vehicle engine using the inferred AU command."""
        await self.client.async_start_engine_inferred()
        await self._async_begin_command_confirmation(
            command_name="engine start",
            predicate=lambda snapshot: snapshot.status.engine_running is True,
        )

    async def async_engine_stop(self) -> None:
        """Stop the vehicle engine using the inferred AU command."""
        await self.client.async_stop_engine_inferred()
        await self._async_begin_command_confirmation(
            command_name="engine stop",
            predicate=lambda snapshot: snapshot.status.engine_running is False,
        )

    async def async_lock_boot_trial(self) -> None:
        """Trial boot lock using the inferred AU command pattern."""
        await self.client.async_lock_boot_trial()
        await self._async_begin_command_confirmation(
            command_name="boot lock",
            predicate=_snapshot_is_boot_locked,
        )

    async def async_unlock_boot_trial(self) -> None:
        """Trial boot unlock using the inferred AU command pattern."""
        await self.client.async_unlock_boot_trial()
        await self._async_begin_command_confirmation(
            command_name="boot unlock",
            predicate=_snapshot_is_boot_unlocked,
        )

    async def async_flash_hazards(self) -> None:
        """Flash hazards using the confirmed command sequence."""
        await self.client.async_flash_hazards()
        await self.async_refresh_vehicle()

    async def async_flash_headlights_trial(self) -> None:
        """Trial the headlight flash command."""
        await self.client.async_flash_headlights_trial()

    async def async_sound_horn_trial(self) -> None:
        """Trial the horn command."""
        await self.client.async_sound_horn_trial()

    async def async_buzzer_warning_trial(self) -> None:
        """Trial the buzzer command."""
        await self.client.async_buzzer_warning_trial()

    async def _async_request_remote_refresh(self) -> None:
        """Request that the vehicle upload fresh state."""
        try:
            await self.client.async_refresh_remote_status()
        except LexusAURequestError as err:
            LOGGER.debug("Vehicle refresh request failed: %s", err)

    async def _async_begin_command_confirmation(
        self,
        *,
        command_name: str,
        predicate: SnapshotPredicate,
    ) -> None:
        """Run an immediate refresh, then keep polling briefly until the state matches."""
        await self._async_cancel_command_confirmation_task()
        await self.async_refresh_vehicle()

        if self.data is not None and predicate(self.data):
            LOGGER.debug("%s confirmed on immediate refresh", command_name)
            return

        LOGGER.debug(
            "Starting command confirmation polling for %s every %ss for up to %ss",
            command_name,
            COMMAND_CONFIRMATION_POLL_INTERVAL_SECONDS,
            COMMAND_CONFIRMATION_TIMEOUT_SECONDS,
        )
        self._command_confirmation_task = self.hass.async_create_task(
            self._async_command_confirmation_loop(
                command_name=command_name,
                predicate=predicate,
            )
        )

    async def _async_command_confirmation_loop(
        self,
        *,
        command_name: str,
        predicate: SnapshotPredicate,
    ) -> None:
        """Perform short-lived faster polling while waiting for a command result."""
        deadline = monotonic() + COMMAND_CONFIRMATION_TIMEOUT_SECONDS
        try:
            while monotonic() < deadline:
                await asyncio.sleep(COMMAND_CONFIRMATION_POLL_INTERVAL_SECONDS)
                await self.async_refresh_vehicle()

                if self.data is not None and predicate(self.data):
                    LOGGER.debug("%s confirmed during command confirmation polling", command_name)
                    return

            LOGGER.debug("%s confirmation polling timed out", command_name)
        except asyncio.CancelledError:
            LOGGER.debug("%s confirmation polling cancelled", command_name)
            raise
        except (LexusAURequestError, httpx.HTTPError, UpdateFailed) as err:
            LOGGER.debug("%s confirmation polling failed: %s", command_name, err)
        finally:
            if self._command_confirmation_task is asyncio.current_task():
                self._command_confirmation_task = None

    async def _async_cancel_command_confirmation_task(self) -> None:
        """Cancel any existing command-confirmation poller."""
        task = self._command_confirmation_task
        if task is None:
            return

        self._command_confirmation_task = None
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    def _apply_next_background_poll(self, *, success: bool) -> None:
        """Update the coordinator interval using jitter and capped backoff."""
        if success:
            self._poll_failure_count = 0
        else:
            self._poll_failure_count += 1

        next_poll_seconds = self._next_background_poll_seconds()
        self.update_interval = timedelta(seconds=next_poll_seconds)
        LOGGER.debug(
            "Next background poll in %.1fs (success=%s, consecutive_failures=%d)",
            next_poll_seconds,
            success,
            self._poll_failure_count,
        )

    def _next_background_poll_seconds(self) -> float:
        """Calculate the next background poll using jitter and capped backoff."""
        backoff_factor = min(
            2**self._poll_failure_count,
            BACKGROUND_POLL_MAX_BACKOFF_FACTOR,
        )
        interval_seconds = self._base_refresh_interval_seconds * backoff_factor
        jitter_window = interval_seconds * BACKGROUND_POLL_JITTER_RATIO
        if jitter_window <= 0:
            return float(interval_seconds)
        return max(
            1.0,
            interval_seconds + random.uniform(-jitter_window, jitter_window),
        )


def _snapshot_is_locked(snapshot: LexusAUSnapshot) -> bool:
    """Return true when the current snapshot shows the vehicle locked."""
    status = snapshot.status
    return status.all_doors_locked is True or status.driver_door_locked is True


def _snapshot_is_unlocked(snapshot: LexusAUSnapshot) -> bool:
    """Return true when the current snapshot shows the vehicle unlocked."""
    status = snapshot.status
    if status.all_doors_locked is not None:
        return status.all_doors_locked is False
    return status.driver_door_locked is False


def _snapshot_is_boot_locked(snapshot: LexusAUSnapshot) -> bool:
    """Return true when the current snapshot shows the hatch or trunk locked."""
    for key in ("hatch", "trunk"):
        opening_state = snapshot.status.door_states.get(key)
        if opening_state and opening_state.locked is not None:
            return opening_state.locked is True
    return False


def _snapshot_is_boot_unlocked(snapshot: LexusAUSnapshot) -> bool:
    """Return true when the current snapshot shows the hatch or trunk unlocked."""
    for key in ("hatch", "trunk"):
        opening_state = snapshot.status.door_states.get(key)
        if opening_state and opening_state.locked is not None:
            return opening_state.locked is False
    return False
