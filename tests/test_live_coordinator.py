"""Tests for live coordinator modes and focused polling."""

import unittest
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock, call, patch

from coordinator_test_support import CoordinatorTestSupport, _coordinator, _live_coordinator


class LiveCoordinatorTests(CoordinatorTestSupport, unittest.IsolatedAsyncioTestCase):
    def test_poll_mode_labels(self):
        labels = {
            _live_coordinator.PollMode.NORMAL: "Normal",
            _live_coordinator.PollMode.CHARGING: "Charging",
            _live_coordinator.PollMode.ENGINE_RUNNING: "Engine Running",
            _live_coordinator.PollMode.CHARGING_AND_ENGINE_RUNNING: "Charging and Engine Running",
        }
        for mode, label in labels.items():
            with self.subTest(mode=mode):
                self.assertEqual(mode.label, label)

    def test_live_coordinator_exposes_current_poll_mode(self):
        coordinator = self.create_coordinator(_live_coordinator.LexusAULiveCoordinator)
        self.assertEqual(coordinator.poll_mode, _live_coordinator.PollMode.NORMAL)

        coordinator.data = replace(
            coordinator.data,
            status=replace(coordinator.data.status, plug_status=40),
        )
        self.assertEqual(coordinator.poll_mode, _live_coordinator.PollMode.CHARGING)

        coordinator.data = replace(
            coordinator.data,
            status=replace(coordinator.data.status, engine_running=True),
        )
        self.assertEqual(coordinator.poll_mode, _live_coordinator.PollMode.CHARGING_AND_ENGINE_RUNNING)

        coordinator.data = replace(
            coordinator.data,
            status=replace(coordinator.data.status, plug_status=12),
        )
        self.assertEqual(coordinator.poll_mode, _live_coordinator.PollMode.ENGINE_RUNNING)

    async def test_first_and_subsequent_automatic_polls_use_standard_electric_status(self):
        for coordinator_class in (_coordinator.LexusAUCoordinator, _live_coordinator.LexusAULiveCoordinator):
            with self.subTest(coordinator=coordinator_class.__name__):
                coordinator = self.create_coordinator(coordinator_class)
                snapshot = replace(coordinator.data, vehicle=replace(coordinator.data.vehicle, ev_vehicle=True))
                coordinator.client.async_get_snapshot.return_value = snapshot
                coordinator.data = None

                for _ in range(3):
                    if isinstance(coordinator, _live_coordinator.LexusAULiveCoordinator):
                        coordinator._last_full_refresh_monotonic = None
                    coordinator.async_set_updated_data(await coordinator._async_update_data())

                self.assertEqual(
                    coordinator.client.async_get_snapshot.await_args_list,
                    [call(use_realtime_electric_status=False)] * 3,
                )
                coordinator.client.async_refresh_remote_status.assert_not_awaited()

    async def test_explicit_refresh_requests_full_realtime_snapshot_in_active_modes(self):
        for coordinator_class in (_coordinator.LexusAUCoordinator, _live_coordinator.LexusAULiveCoordinator):
            for plug_status, engine_running in ((40, False), (12, True), (40, True)):
                with self.subTest(coordinator=coordinator_class.__name__, plug_status=plug_status, engine_running=engine_running):
                    coordinator = self.create_coordinator(coordinator_class)
                    coordinator.data = replace(
                        coordinator.data,
                        vehicle=replace(coordinator.data.vehicle, ev_vehicle=True),
                        status=replace(coordinator.data.status, plug_status=plug_status, engine_running=engine_running),
                    )
                    fresh = replace(coordinator.data, status=replace(coordinator.data.status, battery_level=79))
                    coordinator.client.async_get_snapshot.return_value = fresh
                    if isinstance(coordinator, _live_coordinator.LexusAULiveCoordinator):
                        coordinator._last_full_refresh_monotonic = _live_coordinator.monotonic()

                    with patch.object(_live_coordinator, "async_get_live_snapshot", new_callable=AsyncMock) as focused:
                        await coordinator.async_refresh_vehicle()

                    focused.assert_not_awaited()
                    coordinator.client.async_refresh_remote_status.assert_awaited_once_with()
                    coordinator.client.async_get_snapshot.assert_awaited_once_with(use_realtime_electric_status=True)
                    self.assertIs(coordinator.data, fresh)

    async def test_active_polling_stays_focused_until_passive_full_refresh_is_due(self):
        coordinator = self.create_coordinator(_live_coordinator.LexusAULiveCoordinator)
        coordinator.data = replace(
            coordinator.data,
            status=replace(coordinator.data.status, plug_status=40, engine_running=True),
        )
        coordinator._last_full_refresh_monotonic = _live_coordinator.monotonic()
        coordinator.client.async_get_snapshot.return_value = coordinator.data

        with patch.object(
            _live_coordinator,
            "async_get_live_snapshot",
            new_callable=AsyncMock,
            return_value=coordinator.data,
        ) as focused:
            await coordinator._async_update_data()

        focused.assert_awaited_once_with(coordinator.client, coordinator.data, charging=True, engine_running=True)
        coordinator.client.async_get_snapshot.assert_not_awaited()
        self.assertEqual(coordinator.update_interval.total_seconds(), 60)
        coordinator._last_full_refresh_monotonic -= coordinator._base_refresh_interval_seconds

        await coordinator._async_update_data()

        coordinator.client.async_get_snapshot.assert_awaited_once_with(use_realtime_electric_status=False)
        self.assertEqual(coordinator.update_interval.total_seconds(), 60)

    async def test_positive_speed_activates_focused_polling_without_engine_flag(self):
        coordinator = self.create_coordinator(_live_coordinator.LexusAULiveCoordinator)
        coordinator.data = replace(
            coordinator.data,
            status=replace(coordinator.data.status, engine_running=False, speed=37),
        )
        coordinator._last_full_refresh_monotonic = _live_coordinator.monotonic()

        with patch.object(_live_coordinator, "async_get_live_snapshot", new_callable=AsyncMock, return_value=coordinator.data) as focused:
            await coordinator._async_update_data()

        focused.assert_awaited_once_with(coordinator.client, coordinator.data, charging=False, engine_running=True)
        coordinator.client.async_get_snapshot.assert_not_awaited()
        self.assertEqual(coordinator.update_interval.total_seconds(), 60)

    def test_ev_metric_trends_select_engine_running_or_charging(self):
        initial = self.create_coordinator(_live_coordinator.LexusAULiveCoordinator).data
        for field in ("ev_range", "battery_level"):
            with self.subTest(field=field, trend="decreasing"):
                previous = replace(initial, status=replace(initial.status, engine_running=False, **{field: 80}))
                current = replace(previous, status=replace(previous.status, **{field: 79}))
                self.assertEqual(
                    _live_coordinator._poll_mode(current, previous),
                    _live_coordinator.PollMode.ENGINE_RUNNING,
                )

            with self.subTest(field=field, trend="increasing"):
                previous = replace(initial, status=replace(initial.status, engine_running=False, **{field: 79}))
                current = replace(previous, status=replace(previous.status, **{field: 80}))
                self.assertEqual(
                    _live_coordinator._poll_mode(current, previous),
                    _live_coordinator.PollMode.CHARGING,
                )

    def test_driving_field_changes_indicate_engine_running(self):
        initial = self.create_coordinator(_live_coordinator.LexusAULiveCoordinator).data
        previous = replace(initial, status=replace(initial.status, engine_running=False, odometer=1233))
        current = replace(previous, status=replace(previous.status, odometer=1234))
        self.assertEqual(
            _live_coordinator._poll_mode(current, previous),
            _live_coordinator.PollMode.ENGINE_RUNNING,
        )

        charging_previous = replace(previous, status=replace(previous.status, plug_status=40))
        charging_current = replace(charging_previous, status=replace(charging_previous.status, distance_to_empty=250))
        self.assertEqual(
            _live_coordinator._poll_mode(charging_current, charging_previous),
            _live_coordinator.PollMode.CHARGING,
        )

    def test_location_metadata_changes_do_not_indicate_engine_running(self):
        initial = self.create_coordinator(_live_coordinator.LexusAULiveCoordinator).data
        previous = replace(
            initial,
            status=replace(
                initial.status,
                engine_running=False,
                speed=0,
                latitude=-33.8688,
                longitude=151.2093,
                location_display_name="Parked location",
                location_updated_at=datetime(2026, 12, 31, 23, 0, tzinfo=UTC),
            ),
        )
        current = replace(
            previous,
            status=replace(
                previous.status,
                location_display_name="Updated location",
                location_updated_at=datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
            ),
        )

        self.assertEqual(
            _live_coordinator._poll_mode(current, previous),
            _live_coordinator.PollMode.NORMAL,
        )

    def test_location_coordinate_changes_below_threshold_are_ignored(self):
        initial = self.create_coordinator(_live_coordinator.LexusAULiveCoordinator).data
        previous = replace(
            initial,
            status=replace(
                initial.status,
                engine_running=False,
                speed=0,
                latitude=-37.854816,
                longitude=144.970150,
            ),
        )

        for field, value in (("latitude", -37.854717), ("longitude", 144.970249)):
            with self.subTest(field=field):
                current = replace(previous, status=replace(previous.status, **{field: value}))
                self.assertEqual(
                    _live_coordinator._poll_mode(current, previous),
                    _live_coordinator.PollMode.NORMAL,
                )

    def test_location_coordinate_changes_at_threshold_indicate_engine_running(self):
        initial = self.create_coordinator(_live_coordinator.LexusAULiveCoordinator).data
        previous = replace(
            initial,
            status=replace(
                initial.status,
                engine_running=False,
                speed=0,
                latitude=-37.854816,
                longitude=144.970150,
            ),
        )

        for field, value in (("latitude", -37.854716), ("longitude", 144.970250)):
            with self.subTest(field=field):
                current = replace(previous, status=replace(previous.status, **{field: value}))
                self.assertEqual(
                    _live_coordinator._poll_mode(current, previous),
                    _live_coordinator.PollMode.ENGINE_RUNNING,
                )

    async def test_ev_metric_decrease_is_remembered_for_next_poll(self):
        coordinator = self.create_coordinator(_live_coordinator.LexusAULiveCoordinator)
        previous = replace(
            coordinator.data,
            status=replace(coordinator.data.status, engine_running=False, battery_level=80),
        )
        current = replace(previous, status=replace(previous.status, battery_level=79))
        coordinator.data = previous
        coordinator._last_full_refresh_monotonic = _live_coordinator.monotonic()
        coordinator.client.async_get_snapshot.return_value = current

        fetched = await coordinator._async_update_data()

        self.assertEqual(coordinator.update_interval.total_seconds(), 60)
        self.assertIs(coordinator._previous_snapshot, previous)
        coordinator.data = fetched
        with patch.object(
            _live_coordinator,
            "async_get_live_snapshot",
            new_callable=AsyncMock,
            return_value=fetched,
        ) as focused:
            await coordinator._async_update_data()

        focused.assert_awaited_once_with(coordinator.client, fetched, charging=False, engine_running=True)
