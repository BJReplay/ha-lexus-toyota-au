"""Tests for queued climate preferences and climate entities."""

import asyncio
import unittest
from dataclasses import replace
from types import SimpleNamespace

from coordinator_test_support import (
    CoordinatorTestSupport,
    _button,
    _client,
    _climate,
    _coordinator,
    _entity,
    _live_coordinator,
    _models,
    _select,
    _switch,
    climate_settings,
)


class ClimateNativeTemperatureTests(unittest.TestCase):
    def test_native_temperatures_follow_updated_vehicle_settings(self):
        coordinator = SimpleNamespace(
            entry=SimpleNamespace(entry_id="test-entry"),
            climate_settings=climate_settings(),
            last_update_success=True,
        )
        climate = _climate.LexusAUClimatePreferences(coordinator)
        for changes, expected in (
            ({}, ("\N{DEGREE SIGN}C", 22.0, 18.0, 29.0, 0.5)),
            ({"temperature": 21.5}, ("\N{DEGREE SIGN}C", 21.5, 18.0, 29.0, 0.5)),
            (
                {"temperatureUnit": "F", "temperature": 72.0, "minTemp": 65.0, "maxTemp": 85.0, "tempInterval": 1.0},
                ("\N{DEGREE SIGN}F", 72.0, 65.0, 85.0, 1.0),
            ),
        ):
            with self.subTest(changes=changes):
                coordinator.climate_settings = climate_settings(**changes)
                self.assertEqual(
                    (
                        climate.native_temperature_unit,
                        climate.native_target_temperature,
                        climate.min_temp,
                        climate.max_temp,
                        climate.target_temperature_step,
                    ),
                    expected,
                )
                self.assertTrue(climate.available)

    def test_missing_settings_keep_native_fallbacks_and_recover(self):
        coordinator = SimpleNamespace(
            entry=SimpleNamespace(entry_id="test-entry"),
            climate_settings=None,
            last_update_success=True,
        )
        climate = _climate.LexusAUClimatePreferences(coordinator)
        self.assertEqual(climate.native_temperature_unit, "\N{DEGREE SIGN}C")
        self.assertIsNone(climate.native_target_temperature)
        self.assertIsNone(climate.target_temperature_step)
        self.assertEqual(climate.min_temp, 7.0)
        self.assertEqual(climate.max_temp, 35.0)
        self.assertFalse(climate.available)

        coordinator.climate_settings = climate_settings(temperature=23.0)
        self.assertEqual(climate.native_target_temperature, 23.0)
        self.assertTrue(climate.available)


class ClimatePreferencesTests(CoordinatorTestSupport, unittest.IsolatedAsyncioTestCase):
    async def test_staging_controls_is_local_and_does_not_change_confirmed_values(self):
        coordinator = self.create_coordinator()
        climate = _climate.LexusAUClimatePreferences(coordinator)
        seat = _select.LexusAUSeatPreference(coordinator, "front_driver_seat")
        switch = _switch.LexusAUClimatePreferenceSwitch(coordinator, "front_defrost")
        apply = _button.LexusAUApplyClimatePreferences(coordinator)
        self.assertFalse(apply.available)

        await climate.async_set_temperature(temperature=21.5)
        await seat.async_select_option("heat")
        await switch.async_turn_on()
        self.assertEqual(climate.native_target_temperature, 21.5)
        self.assertEqual(seat.current_option, "heat")
        self.assertTrue(switch.is_on)
        self.assertEqual(climate.hvac_mode, _climate.HVACMode.OFF)
        self.assertEqual(coordinator.data.climate_settings.temperature, 22)
        self.assertTrue(apply.available)
        self.assertEqual(coordinator.pending_climate_count, 3)
        self.assertEqual(coordinator.client.mock_calls, [])
        with self.assertRaises(_coordinator.HomeAssistantError):
            await climate.async_set_temperature(temperature=21.25)
        self.assertEqual(climate.native_target_temperature, 21.5)

    async def test_apply_rebases_all_edits_preserves_external_fields_and_confirms(self):
        coordinator = self.create_coordinator()
        await coordinator.async_stage_climate_preferences({"temperature": 21.5, "front_driver_seat": "heat"})
        fresh = climate_settings(temperature=23, futureField={"external": "change"})
        fresh.operation("defrost", "rearDefrost")["enabled"] = True
        expected = fresh.with_preferences({"temperature": 21.5, "front_driver_seat": "heat"})
        coordinator.client.async_get_climate_settings.side_effect = [fresh, expected]
        before = coordinator.data.status

        await _button.LexusAUApplyClimatePreferences(coordinator).async_press()

        coordinator.client.async_set_climate_settings.assert_awaited_once()
        submitted = coordinator.client.async_set_climate_settings.await_args.args[0]
        self.assertEqual(submitted.raw, expected.raw)
        self.assertFalse(submitted.settings_on)
        self.assertTrue(submitted.operation("defrost", "rearDefrost")["enabled"])
        self.assertEqual(
            [call[0] for call in coordinator.client.mock_calls],
            ["async_get_climate_settings", "async_set_climate_settings", "async_get_climate_settings"],
        )
        self.assertEqual(coordinator.pending_climate_count, 0)
        self.assertEqual(coordinator.data.climate_settings.temperature, 21.5)
        self.assertIs(coordinator.data.status, before)

    async def test_modes_are_queued_and_combined_temperature_mode_updates_are_atomic(self):
        coordinator = self.create_coordinator()
        climate = _climate.LexusAUClimatePreferences(coordinator)
        await climate.async_turn_on()
        self.assertTrue(coordinator.climate_settings.settings_on)
        await climate.async_turn_off()
        self.assertFalse(coordinator.climate_settings.settings_on)
        await climate.async_set_temperature(temperature=21.5, hvac_mode="auto")
        self.assertTrue(coordinator.climate_settings.settings_on)
        self.assertFalse(coordinator.data.climate_settings.settings_on)
        with self.assertRaises(_coordinator.HomeAssistantError):
            await climate.async_set_temperature(temperature=23, hvac_mode="heat")
        self.assertEqual(climate.native_target_temperature, 21.5)
        self.assertEqual(coordinator.client.mock_calls, [])

    async def test_unchanged_apply_still_notifies_that_the_queue_was_cleared(self):
        coordinator = self.create_coordinator()
        notifications = []
        coordinator.async_add_listener(lambda: notifications.append(coordinator.pending_climate_count))
        await coordinator.async_stage_climate_preferences({"temperature": 22})
        coordinator.client.async_get_climate_settings.return_value = climate_settings()
        await coordinator.async_apply_climate_preferences()
        self.assertEqual(notifications, [1, 0])

    async def test_seat_modes_follow_names_capabilities_and_mutual_exclusion(self):
        settings = climate_settings()
        settings.raw["acOperations"].reverse()
        settings.operation("seatHeat", "frontDriver")["enabled"] = True
        self.assertIsNone(settings.preference_value("front_driver_seat"))
        for mode in ("off", "heat", "vent"):
            updated = settings.with_preferences({"front_driver_seat": mode})
            self.assertEqual(updated.operation("seatHeat", "frontDriver")["enabled"], mode == "heat")
            self.assertEqual(updated.operation("seatVent", "ventFrontDriver")["enabled"], mode == "vent")
            self.assertEqual(settings.raw["futureField"], updated.raw["futureField"])
        with self.assertRaises(ValueError):
            settings.with_preferences({"rear_driver_seat": "heat"})
        heat_group = next(group for group in settings.raw["acOperations"] if group["categoryName"] == "seatHeat")
        heat_group["available"] = False
        self.assertEqual(settings.seat_options("front_driver_seat"), ["off", "vent"])
        self.assertEqual(
            settings.with_preferences({"front_driver_seat": "off"}).raw["acOperations"],
            [
                {
                    **group,
                    "acParameters": [
                        {**parameter, "enabled": False}
                        if group["categoryName"] == "seatVent" and parameter["name"] == "ventFrontDriver"
                        else parameter
                        for parameter in group["acParameters"]
                    ],
                }
                for group in settings.raw["acOperations"]
            ],
        )

    async def test_pending_draft_survives_refresh_and_latest_edit_wins(self):
        coordinator = self.create_coordinator()
        await coordinator.async_stage_climate_preferences({"temperature": 21.5})
        await coordinator.async_stage_climate_preferences({"temperature": 23})
        coordinator.async_set_updated_data(replace(coordinator.data, climate_settings=climate_settings(temperature=24)))
        self.assertEqual(coordinator.climate_settings.temperature, 23)
        self.assertEqual(coordinator.data.climate_settings.temperature, 24)
        self.assertEqual(coordinator.pending_climate_count, 1)
        await coordinator.async_shutdown()
        self.assertEqual(coordinator.pending_climate_count, 0)

    async def test_failed_or_unconfirmed_apply_retains_draft_and_reports_error(self):
        for failure in ("put", "readback", "mismatch"):
            with self.subTest(failure=failure):
                coordinator = self.create_coordinator()
                await coordinator.async_stage_climate_preferences({"temperature": 21.5})
                coordinator.client.async_get_climate_settings.side_effect = [
                    climate_settings(),
                    _client.LexusAURequestError("readback failed") if failure == "readback" else climate_settings(),
                ]
                if failure == "put":
                    coordinator.client.async_set_climate_settings.side_effect = _client.LexusAURequestError("PUT failed")
                with self.assertRaisesRegex(_coordinator.HomeAssistantError, "Pending edits were retained"):
                    await coordinator.async_apply_climate_preferences()
                self.assertEqual(coordinator.pending_climate_count, 1)
                self.assertIsNone(coordinator.data.climate_settings)
                self.assertIsNotNone(coordinator.climate_pending_attributes["pending_error"])

    async def test_apply_revalidates_changed_capabilities_and_temperature_units(self):
        for changes in ({"temperatureUnit": "F"}, {"tempInterval": 1.0}):
            with self.subTest(changes=changes):
                coordinator = self.create_coordinator()
                await coordinator.async_stage_climate_preferences({"temperature": 21.5})
                coordinator.client.async_get_climate_settings.return_value = climate_settings(**changes)
                with self.assertRaises(_coordinator.HomeAssistantError):
                    await coordinator.async_apply_climate_preferences()
                coordinator.client.async_set_climate_settings.assert_not_awaited()
                self.assertEqual(coordinator.pending_climate_count, 1)
                self.assertIsNotNone(coordinator.climate_pending_attributes["pending_error"])

    async def test_empty_apply_and_auth_failure_never_write(self):
        coordinator = self.create_coordinator()
        with self.assertRaises(_coordinator.HomeAssistantError):
            await coordinator.async_apply_climate_preferences()
        self.assertEqual(coordinator.client.mock_calls, [])
        await coordinator.async_stage_climate_preferences({"temperature": 21.5})
        coordinator.client.async_get_climate_settings.side_effect = _client.LexusAUAuthError("expired")
        with self.assertRaises(_coordinator.HomeAssistantError):
            await coordinator.async_apply_climate_preferences()
        coordinator.entry.async_start_reauth.assert_called_once_with(coordinator.hass)
        coordinator.client.async_set_climate_settings.assert_not_awaited()

    async def test_capability_discovery_recovers_without_duplicates(self):
        coordinator = self.create_coordinator()
        confirmed = coordinator.data.climate_settings
        coordinator.data.climate_settings = None
        entities = [
            _climate.LexusAUClimatePreferences(coordinator),
            *[_select.LexusAUSeatPreference(coordinator, key) for key in _models.CLIMATE_SEATS],
            *[_switch.LexusAUClimatePreferenceSwitch(coordinator, key) for key in (*_models.CLIMATE_SWITCHES, "extended_runtime")],
            _button.LexusAUApplyClimatePreferences(coordinator),
        ]
        added = []
        _entity.setup_climate_entities(coordinator, coordinator.entry, added.extend, entities)
        self.assertEqual(added, [])
        coordinator.async_set_updated_data(replace(coordinator.data, climate_settings=confirmed))
        self.assertEqual(len(added), 7)
        coordinator.async_update_listeners()
        self.assertEqual(len(added), 7)
        confirmed.raw["extendedRuntime"]["available"] = True
        coordinator.async_update_listeners()
        self.assertEqual(len(added), 8)
        coordinator.async_set_updated_data(replace(coordinator.data, climate_settings=None))
        self.assertTrue(all(not entity.available for entity in added))

    async def test_application_serializes_with_polling_manual_refresh_and_new_edits(self):
        cases = (
            (coordinator_class, manual_refresh)
            for coordinator_class in (_coordinator.LexusAUCoordinator, _live_coordinator.LexusAULiveCoordinator)
            for manual_refresh in (False, True)
        )
        for coordinator_class, manual_refresh in cases:
            with self.subTest(coordinator=coordinator_class.__name__, manual_refresh=manual_refresh):
                coordinator = self.create_coordinator(coordinator_class)
                await coordinator.async_stage_climate_preferences({"temperature": 21.5})
                poll_entered, finish_poll = asyncio.Event(), asyncio.Event()
                put_entered, finish_put = asyncio.Event(), asyncio.Event()
                old_snapshot = coordinator.data
                fresh = climate_settings(temperature=23)
                confirmed = fresh.with_preferences({"temperature": 21.5})

                async def fetch(**kwargs):
                    poll_entered.set()
                    await finish_poll.wait()
                    return old_snapshot

                async def put(settings):
                    put_entered.set()
                    await finish_put.wait()

                async def poll():
                    if manual_refresh:
                        await coordinator.async_refresh_vehicle()
                    else:
                        result = await coordinator._async_update_data()
                        coordinator.async_set_updated_data(result)

                coordinator.client.async_get_snapshot.side_effect = fetch
                coordinator.client.async_get_climate_settings.side_effect = [fresh, confirmed]
                coordinator.client.async_set_climate_settings.side_effect = put
                poll_task = asyncio.create_task(poll())
                await asyncio.wait_for(poll_entered.wait(), timeout=5)
                apply_task = asyncio.create_task(coordinator.async_apply_climate_preferences())
                finish_poll.set()
                await asyncio.wait_for(put_entered.wait(), timeout=5)
                edit_task = asyncio.create_task(coordinator.async_stage_climate_preferences({"front_driver_seat": "heat"}))
                finish_put.set()
                await asyncio.gather(poll_task, apply_task, edit_task)
                self.assertEqual(coordinator.data.climate_settings.temperature, 21.5)
                self.assertEqual(coordinator.climate_settings.preference_value("front_driver_seat"), "heat")
                self.assertEqual(coordinator.pending_climate_count, 1)
