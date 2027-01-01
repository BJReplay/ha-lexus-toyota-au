"""Shared standalone Home Assistant stubs and coordinator fixtures."""

import asyncio
import importlib
import sys
import types
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import IntFlag, StrEnum
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import test_config_flow  #noqa # Reuse the repository's optional-dependency stubs.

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


class CoordinatorTestSupport:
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
