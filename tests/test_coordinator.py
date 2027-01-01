"""Tests for shared coordinator polling and failure behavior."""

import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, call, patch

from coordinator_test_support import CoordinatorTestSupport, _client, _climate, _coordinator, _entity, _live_coordinator


class CoordinatorTests(CoordinatorTestSupport, unittest.IsolatedAsyncioTestCase):
    async def test_existing_engine_controls_still_use_their_original_command_paths(self):
        coordinator = self.create_coordinator()
        coordinator.client.async_start_engine = AsyncMock()
        coordinator.client.async_stop_engine = AsyncMock()
        coordinator._async_begin_command_confirmation = AsyncMock()
        await coordinator.async_engine_start()
        await coordinator.async_engine_stop()
        coordinator.client.async_start_engine.assert_awaited_once_with()
        coordinator.client.async_stop_engine.assert_awaited_once_with()
        coordinator.client.async_set_climate_settings.assert_not_awaited()

    async def test_failed_polls_keep_cached_entities_only_for_transient_errors(self):
        transport_error = type("TransportError", (Exception,), {})
        errors = [
            *[(_client.LexusAURequestError(f"HTTP {code}", status_code=code), True) for code in (500, 503, 504, 408, 429)],
            *[(_client.LexusAURequestError(f"HTTP {code}", status_code=code), False) for code in (400, 401, 403, 404)],
            (_client.LexusAURequestError("unclassified failure"), False),
            (_client.LexusAUAuthError("expired"), False),
            (transport_error("connection failed"), True),
            (TimeoutError("timed out"), True),
        ]
        for coordinator_class, focused in (
            (_coordinator.LexusAUCoordinator, False),
            (_live_coordinator.LexusAULiveCoordinator, False),
            (_live_coordinator.LexusAULiveCoordinator, True),
        ):
            for error, available in errors:
                with self.subTest(coordinator=coordinator_class.__name__, focused=focused, error=str(error)):
                    coordinator = self.create_coordinator(coordinator_class)
                    if focused:
                        coordinator.data = replace(coordinator.data, status=replace(coordinator.data.status, plug_status=40))
                        coordinator._last_full_refresh_monotonic = _live_coordinator.monotonic()
                    await coordinator.async_stage_climate_preferences({"temperature": 21.5})
                    previous = coordinator.data
                    entity = _entity.LexusAUEntity(coordinator, "test")
                    climate = _climate.LexusAUClimatePreferences(coordinator)
                    coordinator.client.async_get_snapshot.side_effect = error

                    with (
                        patch.object(_coordinator.httpx, "HTTPError", transport_error),
                        patch.object(_live_coordinator, "async_get_live_snapshot", new_callable=AsyncMock, side_effect=error),
                    ):
                        with self.assertRaises((_coordinator.UpdateFailed, _coordinator.ConfigEntryAuthFailed, TimeoutError)) as raised:
                            await coordinator._async_update_data()
                        # Home Assistant records the failure without replacing coordinator.data.
                        coordinator.last_update_success = False
                        coordinator.last_exception = raised.exception
                        self.assertEqual(entity.available, available)
                        self.assertEqual(climate.available, available)

                    self.assertIs(coordinator.data, previous)
                    self.assertEqual(coordinator.climate_settings.temperature, 21.5)
                    self.assertEqual(coordinator.pending_climate_count, 1)
                    self.assertEqual(coordinator._poll_failure_count, 1)
                    self.assertGreater(
                        coordinator.update_interval.total_seconds(),
                        60 if focused else coordinator._base_refresh_interval_seconds,
                    )

                    recovered = replace(previous, status=replace(previous.status, battery_level=79))
                    coordinator.client.async_get_snapshot.side_effect = None
                    coordinator.client.async_get_snapshot.return_value = recovered
                    with patch.object(_live_coordinator, "async_get_live_snapshot", new_callable=AsyncMock, return_value=recovered):
                        coordinator.data = await coordinator._async_update_data()
                    coordinator.last_update_success = True
                    coordinator.last_exception = None
                    self.assertTrue(entity.available)
                    self.assertTrue(climate.available)
                    self.assertEqual(coordinator.data.status.battery_level, 79)
                    self.assertEqual(coordinator._poll_failure_count, 0)

    def test_transient_failure_without_cached_snapshot_remains_unavailable(self):
        coordinator = self.create_coordinator()
        coordinator.data = None
        coordinator.last_update_success = False
        error = _coordinator.UpdateFailed("HTTP 504")
        error.__cause__ = _client.LexusAURequestError("HTTP 504", status_code=504)
        coordinator.last_exception = error
        self.assertFalse(_entity.LexusAUEntity(coordinator, "test").available)

    def test_cached_availability_distinguishes_transient_and_auth_failures(self):
        coordinator = self.create_coordinator()
        coordinator.last_update_success = False
        entity = _entity.LexusAUEntity(coordinator, "test")
        transport_error = type("TransportError", (Exception,), {})
        for cause, available in (
            (_client.LexusAURequestError("gateway timeout", status_code=504), True),
            (_client.LexusAURequestError("forbidden", status_code=403), False),
            (_client.LexusAURequestError("unknown failure"), False),
            (_client.LexusAUProtocolError("invalid response"), False),
            (transport_error("connection failed"), True),
            (TimeoutError("timed out"), True),
        ):
            with self.subTest(cause=str(cause)):
                error = _coordinator.UpdateFailed(str(cause))
                error.__cause__ = cause
                coordinator.last_exception = error
                with patch.object(_coordinator.httpx, "HTTPError", transport_error):
                    self.assertEqual(entity.available, available)

        coordinator.last_exception = _coordinator.ConfigEntryAuthFailed("expired")
        with patch.object(_coordinator.httpx, "HTTPError", transport_error):
            self.assertFalse(entity.available)

    async def test_command_refreshes_do_not_use_explicit_realtime_action(self):
        for coordinator_class in (_coordinator.LexusAUCoordinator, _live_coordinator.LexusAULiveCoordinator):
            with self.subTest(coordinator=coordinator_class.__name__):
                coordinator = self.create_coordinator(coordinator_class)
                coordinator.client.async_flash_hazards = AsyncMock()
                coordinator.client.async_lock_doors = AsyncMock()
                coordinator.client.async_get_snapshot.return_value = replace(
                    coordinator.data,
                    status=replace(coordinator.data.status, all_doors_locked=True),
                )
                coordinator.async_refresh_vehicle = AsyncMock(side_effect=AssertionError("only explicit refresh may request realtime"))

                async def refresh():
                    coordinator.async_set_updated_data(await coordinator._async_update_data())

                coordinator.async_request_refresh = AsyncMock(side_effect=refresh)
                await coordinator.async_flash_hazards()
                await coordinator.async_lock_doors()
                self.assertIsNone(coordinator._command_confirmation_task)

                with patch.object(_coordinator.asyncio, "sleep", new_callable=AsyncMock):
                    await coordinator._async_command_confirmation_loop(
                        command_name="door lock",
                        predicate=lambda snapshot: snapshot.status.all_doors_locked is True,
                    )

                coordinator.async_refresh_vehicle.assert_not_awaited()
                self.assertEqual(coordinator.client.async_refresh_remote_status.await_count, 3)
                self.assertEqual(
                    coordinator.client.async_get_snapshot.await_args_list,
                    [call(use_realtime_electric_status=False)] * 3,
                )

    async def test_failed_manual_refresh_reports_error_without_enabling_realtime_polling(self):
        for coordinator_class in (_coordinator.LexusAUCoordinator, _live_coordinator.LexusAULiveCoordinator):
            for error in (_client.LexusAURequestError("unavailable"), _client.LexusAUAuthError("expired")):
                with self.subTest(coordinator=coordinator_class.__name__, error=type(error).__name__):
                    coordinator = self.create_coordinator(coordinator_class)
                    previous = coordinator.data
                    coordinator.client.async_get_snapshot.side_effect = [error, previous]

                    with self.assertRaises(_coordinator.HomeAssistantError):
                        await coordinator.async_refresh_vehicle()

                    self.assertIs(coordinator.data, previous)
                    self.assertEqual(coordinator._poll_failure_count, 1)
                    if isinstance(error, _client.LexusAUAuthError):
                        coordinator.entry.async_start_reauth.assert_called_once_with(coordinator.hass)
                    else:
                        coordinator.entry.async_start_reauth.assert_not_called()

                    await coordinator._async_update_data()

                    self.assertEqual(
                        coordinator.client.async_get_snapshot.await_args_list,
                        [call(use_realtime_electric_status=True), call(use_realtime_electric_status=False)],
                    )
                    self.assertEqual(coordinator._poll_failure_count, 0)
