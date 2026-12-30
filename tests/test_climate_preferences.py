"""Self-contained tests for queued climate preferences; no HA installation needed."""

import asyncio
import importlib
import sys
import types
import unittest
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import IntFlag, StrEnum
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

import test_config_flow  # Reuse the repository's optional-dependency stubs.

_models = importlib.import_module("custom_components.lexus_toyota_au.api.models")
_client = importlib.import_module("custom_components.lexus_toyota_au.api.client")
_api = sys.modules["custom_components.lexus_toyota_au.api"]
for _name in ("LexusAUAuthError", "LexusAUProtocolError", "LexusAURequestError", "LexusAUSnapshot"):
    setattr(_api, _name, getattr(_client, _name))


def _stub_module(name, **attributes):
    module = types.ModuleType(name)
    module.__dict__.update(attributes)
    sys.modules[name] = module


if not hasattr(sys.modules["homeassistant"], "__file__"):

    class HomeAssistantError(Exception):
        pass

    class ConfigEntryAuthFailed(HomeAssistantError):
        pass

    class UpdateFailed(HomeAssistantError):
        pass

    class DataUpdateCoordinator:
        @classmethod
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, hass, logger, **kwargs):
            self.hass = hass
            self.data = None
            self.last_update_success = True
            self.last_exception = None
            self._listeners = []

        def async_add_listener(self, listener):
            self._listeners.append(listener)
            return lambda: self._listeners.remove(listener)

        def async_update_listeners(self):
            for listener in list(self._listeners):
                listener()

        def async_set_updated_data(self, data):
            changed = self.data != data
            self.data = data
            if changed:
                self.async_update_listeners()

    class CoordinatorEntity:
        @classmethod
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, coordinator):
            self.coordinator = coordinator

        @property
        def available(self):
            return self.coordinator.last_update_success

    class ClimateEntityFeature(IntFlag):
        TARGET_TEMPERATURE = 1
        TURN_ON = 128
        TURN_OFF = 256

    class HVACMode(StrEnum):
        OFF = "off"
        AUTO = "auto"

    class ClimateEntity:
        hvac_modes = property(lambda self: self._attr_hvac_modes)
        min_temp = property(lambda self: 7.0)
        max_temp = property(lambda self: 35.0)

    @dataclass(frozen=True, kw_only=True)
    class ButtonEntityDescription:
        key: str
        translation_key: str
        icon: str

    _stub_module("homeassistant.core", HomeAssistant=object, callback=lambda function: function)
    _stub_module("homeassistant.exceptions", HomeAssistantError=HomeAssistantError, ConfigEntryAuthFailed=ConfigEntryAuthFailed)
    _stub_module(
        "homeassistant.helpers.update_coordinator",
        DataUpdateCoordinator=DataUpdateCoordinator,
        CoordinatorEntity=CoordinatorEntity,
        UpdateFailed=UpdateFailed,
    )
    _stub_module("homeassistant.helpers.device_registry", DeviceInfo=dict)
    _stub_module("homeassistant.helpers.entity_platform", AddEntitiesCallback=object)
    _stub_module(
        "homeassistant.components.climate", ClimateEntity=ClimateEntity, ClimateEntityFeature=ClimateEntityFeature, HVACMode=HVACMode
    )
    _stub_module("homeassistant.components.climate.const", ATTR_HVAC_MODE="hvac_mode")
    _stub_module("homeassistant.components.select", SelectEntity=type("SelectEntity", (), {}))
    _stub_module("homeassistant.components.switch", SwitchEntity=type("SwitchEntity", (), {}))
    _stub_module(
        "homeassistant.components.button", ButtonEntity=type("ButtonEntity", (), {}), ButtonEntityDescription=ButtonEntityDescription
    )
    sys.modules["homeassistant.const"].ATTR_TEMPERATURE = "temperature"
    sys.modules["homeassistant.const"].UnitOfTemperature = SimpleNamespace(CELSIUS="\N{DEGREE SIGN}C", FAHRENHEIT="\N{DEGREE SIGN}F")

_coordinator = importlib.import_module("custom_components.lexus_toyota_au.coordinator")
_live_coordinator = importlib.import_module("custom_components.lexus_toyota_au.live_coordinator")
_climate = importlib.import_module("custom_components.lexus_toyota_au.climate")
_select = importlib.import_module("custom_components.lexus_toyota_au.select")
_switch = importlib.import_module("custom_components.lexus_toyota_au.switch")
_button = importlib.import_module("custom_components.lexus_toyota_au.button")
_entity = importlib.import_module("custom_components.lexus_toyota_au.entity")


def climate_settings(**changes):
    def group(category, parameters):
        return {
            "categoryName": category,
            "available": True,
            "acParameters": [{"name": name, "available": available, "enabled": enabled} for name, available, enabled in parameters],
        }

    return _models.LexusAUClimateSettings.from_payload(
        {
            "temperature": 22.0,
            "temperatureUnit": "C",
            "minTemp": 18.0,
            "maxTemp": 29.0,
            "tempInterval": 0.5,
            "settingsOn": False,
            "isCustomerSettings": False,
            "extendedRuntime": {"available": False, "enabled": False},
            "futureField": {"preserve": True},
            "acOperations": [
                group("defrost", [("frontDefrost", True, False), ("rearDefrost", True, False)]),
                group(
                    "seatHeat",
                    [
                        ("frontDriver", True, False),
                        ("frontPassenger", True, False),
                        ("rearDriver", False, False),
                        ("rearPassenger", False, False),
                    ],
                ),
                group(
                    "seatVent",
                    [
                        ("ventFrontDriver", True, True),
                        ("ventRearDriver", False, False),
                        ("ventFrontPassenger", True, True),
                        ("ventRearPassenger", False, False),
                    ],
                ),
                group("steeringHeaterCat", [("steeringWheel", True, False)]),
            ],
            **changes,
        }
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


class ClimatePreferencesTests(unittest.IsolatedAsyncioTestCase):
    def create_coordinator(self, coordinator_class=_coordinator.LexusAUCoordinator):
        client = Mock()
        client.async_get_climate_settings = AsyncMock()
        client.async_set_climate_settings = AsyncMock()
        client.async_get_snapshot = AsyncMock()
        client.async_refresh_remote_status = AsyncMock()
        entry = SimpleNamespace(entry_id="test-entry", options={}, async_on_unload=Mock(), async_start_reauth=Mock())
        coordinator = coordinator_class(SimpleNamespace(async_create_task=asyncio.create_task), entry, client)
        coordinator.data = _models.LexusAUSnapshot(
            vehicle=_models.LexusAUVehicleOverview(vin="TESTVIN"),
            status=_models.LexusAUStatus(fetched_at=datetime.now(UTC)),
            climate_settings=climate_settings(),
        )
        return coordinator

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
            _live_coordinator.PollMode.CHARGING_AND_ENGINE_RUNNING,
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
