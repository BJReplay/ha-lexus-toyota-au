"""Data coordinator for Lexus Connected AU."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from time import monotonic

import httpx2 as httpx  # type: ignore
from homeassistant.config_entries import ConfigEntry  # type: ignore
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError  # type: ignore
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed  # type: ignore

from .api import LexusAUAuthError, LexusAUClient, LexusAUProtocolError, LexusAURequestError, LexusAUSnapshot
from .api.models import ClimatePreferenceValue, LexusAUClimateSettings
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
        self._climate_lock = asyncio.Lock()
        self._pending_climate: dict[str, ClimatePreferenceValue] = {}
        self._pending_temperature_unit: str | None = None
        self._command_confirmation_task: asyncio.Task | None = None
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
        async with self._climate_lock:
            return await self._async_fetch_data()

    async def _async_fetch_data(
        self,
        *,
        use_realtime_electric_status: bool = False,
    ) -> LexusAUSnapshot:
        try:
            snapshot = await self.client.async_get_snapshot(
                use_realtime_electric_status=use_realtime_electric_status,
            )
        except LexusAUAuthError as err:
            self._apply_next_background_poll(success=False)
            raise ConfigEntryAuthFailed from err
        except (LexusAURequestError, httpx.HTTPError, TimeoutError) as err:
            self._apply_next_background_poll(success=False)
            raise UpdateFailed(str(err)) from err
        else:
            self._apply_next_background_poll(success=True)
            return snapshot

    @property
    def has_cached_data_for_transient_failure(self) -> bool:
        """Keep cached entities visible without treating a failed poll as success."""
        if self.data is None:
            return False
        error: BaseException | None = self.last_exception
        if isinstance(error, UpdateFailed):
            error = getattr(error, "__cause__", None)
        if isinstance(error, LexusAURequestError):
            return error.is_transient
        return isinstance(error, (httpx.HTTPError, TimeoutError))

    @property
    def pending_climate_count(self) -> int:
        """Return the number of staged climate preference changes."""
        return len(self._pending_climate)

    @property
    def climate_pending_attributes(self) -> dict[str, bool | int | str | None]:
        """Describe staged climate edits and any validation issue."""
        error = None
        settings = self.data.climate_settings if self.data is not None else None
        if self._pending_climate:
            if settings is None:
                error = "Confirmed climate preferences are unavailable"
            elif "temperature" in self._pending_climate and settings.temperature_unit != self._pending_temperature_unit:
                error = "Temperature unit changed; set the pending temperature again"
            else:
                try:
                    settings.with_preferences(self._pending_climate)
                except ValueError as err:
                    error = str(err)
        return {
            "pending_changes": bool(self._pending_climate),
            "pending_change_count": len(self._pending_climate),
            "pending_error": error,
        }

    @property
    def climate_settings(self) -> LexusAUClimateSettings | None:
        """Return confirmed capabilities with the pending draft overlaid."""
        settings = self.data.climate_settings if self.data is not None else None
        if settings is None:
            return None
        valid_changes: dict[str, ClimatePreferenceValue] = {}
        for key, value in self._pending_climate.items():
            if key == "temperature" and settings.temperature_unit != self._pending_temperature_unit:
                continue
            try:
                settings.with_preferences({key: value})
            except ValueError:
                # A changed capability must not make the draft appear applicable.
                continue
            valid_changes[key] = value
        return settings.with_preferences(valid_changes)

    async def async_stage_climate_preferences(self, changes: dict[str, ClimatePreferenceValue]) -> None:
        """Validate and stage climate preference changes for later application."""
        async with self._climate_lock:
            settings = self.climate_settings
            if settings is None:
                raise HomeAssistantError("Climate preferences are unavailable")
            try:
                settings.with_preferences(changes)
            except ValueError as err:
                raise HomeAssistantError(str(err)) from err
            self._pending_climate.update(changes)
            if "temperature" in changes:
                self._pending_temperature_unit = settings.temperature_unit
            self.async_update_listeners()

    async def async_apply_climate_preferences(self) -> None:
        """Rebase and apply the entire draft without issuing a vehicle command."""
        async with self._climate_lock:
            if not self._pending_climate:
                raise HomeAssistantError("There are no pending climate preferences to apply")
            pending = dict(self._pending_climate)
            write_started = False
            try:
                fresh = await self.client.async_get_climate_settings()
                self.async_set_updated_data(replace(self.data, climate_settings=fresh))
                if "temperature" in pending and fresh.temperature_unit != self._pending_temperature_unit:
                    raise ValueError("Climate temperature unit changed; set the pending temperature again")
                updated = fresh.with_preferences(pending)
                write_started = True
                await self.client.async_set_climate_settings(updated)
                confirmed = await self.client.async_get_climate_settings()
                if not confirmed.matches_preferences(updated, pending):
                    raise LexusAUProtocolError("Saved climate preferences could not be confirmed")
            except LexusAUAuthError as err:
                if write_started:
                    self._invalidate_climate_settings()
                self.entry.async_start_reauth(self.hass)
                raise HomeAssistantError("Authentication failed while applying climate preferences") from err
            except (LexusAURequestError, LexusAUProtocolError, httpx.HTTPError, ValueError) as err:
                if write_started:
                    self._invalidate_climate_settings()
                raise HomeAssistantError(f"Unable to apply climate preferences: {err}. Pending edits were retained") from err
            self._pending_climate.clear()
            self._pending_temperature_unit = None
            snapshot = replace(self.data, climate_settings=confirmed)
            unchanged = snapshot == self.data
            self.async_set_updated_data(snapshot)
            if unchanged:
                # Pending edits are not part of snapshot equality.
                self.async_update_listeners()

    def _invalidate_climate_settings(self) -> None:
        self.async_set_updated_data(replace(self.data, climate_settings=None))

    async def async_refresh_vehicle(self) -> None:
        """Explicitly request fresh vehicle data, including realtime EV status."""
        async with self._climate_lock:
            try:
                await self._async_request_remote_refresh()
                snapshot = await self._async_fetch_data(use_realtime_electric_status=True)
            except (LexusAUAuthError, ConfigEntryAuthFailed) as err:
                self.entry.async_start_reauth(self.hass)
                raise HomeAssistantError("Authentication failed while refreshing vehicle") from err
            self.async_set_updated_data(snapshot)

    async def _async_refresh_after_command(self) -> None:
        """Refresh command state without requesting realtime EV data."""
        await self._async_request_remote_refresh()
        await self.async_request_refresh()

    async def async_wake_vehicle(self) -> None:
        """Wake the vehicle so a later refresh can retrieve fresh state."""
        await self.client.async_wake_vehicle()

    async def async_shutdown(self) -> None:
        """Cancel outstanding background work."""
        self._pending_climate.clear()
        self._pending_temperature_unit = None
        await self._async_cancel_command_confirmation_task()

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
        """Start the vehicle engine using the AU command."""
        await self.client.async_start_engine()
        await self._async_begin_command_confirmation(
            command_name="engine start",
            predicate=lambda snapshot: snapshot.status.engine_running is True,
        )

    async def async_engine_stop(self) -> None:
        """Stop the vehicle engine using the AU command."""
        await self.client.async_stop_engine()
        await self._async_begin_command_confirmation(
            command_name="engine stop",
            predicate=lambda snapshot: snapshot.status.engine_running is False,
        )

    async def async_lock_boot(self) -> None:
        """Boot lock using the AU command pattern."""
        await self.client.async_lock_boot()
        await self._async_begin_command_confirmation(
            command_name="boot lock",
            predicate=_snapshot_is_boot_locked,
        )

    async def async_unlock_boot(self) -> None:
        """Boot unlock using the AU command pattern."""
        await self.client.async_unlock_boot()
        await self._async_begin_command_confirmation(
            command_name="boot unlock",
            predicate=_snapshot_is_boot_unlocked,
        )

    async def async_flash_hazards(self) -> None:
        """Flash hazards using the confirmed command sequence."""
        await self.client.async_flash_hazards()
        await self._async_refresh_after_command()

    async def async_flash_headlights(self) -> None:
        """Flash the headlights."""
        await self.client.async_flash_headlights()

    async def async_sound_horn(self) -> None:
        """Sound the horn."""
        await self.client.async_sound_horn()

    async def async_buzzer_warning(self) -> None:
        """Trigger the buzzer warning."""
        await self.client.async_buzzer_warning()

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
        await self._async_refresh_after_command()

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
                await self._async_refresh_after_command()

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
