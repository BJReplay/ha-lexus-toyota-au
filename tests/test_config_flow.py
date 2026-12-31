"""Tests for Lexus config and reauthentication flows."""

import importlib
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

_ROOT = Path(__file__).parents[1]


def _ensure_module(name: str, module: types.ModuleType) -> None:
    if name not in sys.modules:
        sys.modules[name] = module


try:
    import httpx2  # type: ignore
except ModuleNotFoundError:
    httpx2_stub = types.ModuleType("httpx2")
    httpx2_stub.HTTPError = Exception  # type: ignore
    sys.modules["httpx2"] = httpx2_stub

try:
    import probatio  # type: ignore
except ModuleNotFoundError:
    probatio_stub = types.ModuleType("probatio")

    class SchemaField(str):
        def __new__(cls, key, **kwargs):
            field = super().__new__(cls, key)
            field.default = kwargs.get("default")
            return field

    probatio_stub.Required = lambda key, **kwargs: SchemaField(key, **kwargs)  # type: ignore
    probatio_stub.Optional = lambda key, **kwargs: SchemaField(key, **kwargs)  # type: ignore
    probatio_stub.In = lambda values: values  # type: ignore
    probatio_stub.All = lambda *validators: validators  # type: ignore
    probatio_stub.Coerce = lambda value_type: value_type  # type: ignore
    probatio_stub.Range = lambda **kwargs: kwargs  # type: ignore
    probatio_stub.Schema = lambda value: value  # type: ignore
    sys.modules["probatio"] = probatio_stub

try:
    import homeassistant.config_entries  # type: ignore
except ModuleNotFoundError:
    homeassistant_stub = types.ModuleType("homeassistant")
    homeassistant_stub.__path__ = []  # type: ignore
    config_entries_stub = types.ModuleType("homeassistant.config_entries")

    class ConfigEntry:
        pass

    class ConfigFlow:
        def __init_subclass__(cls, **kwargs) -> None:
            super().__init_subclass__()

        def async_show_form(self, *, step_id, data_schema, errors):
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "errors": errors,
            }

        def async_abort(self, *, reason):
            return {"type": "abort", "reason": reason}

    class OptionsFlow:
        pass

    config_entries_stub.ConfigEntry = ConfigEntry  # type: ignore
    config_entries_stub.ConfigFlow = ConfigFlow  # type: ignore
    config_entries_stub.OptionsFlow = OptionsFlow  # type: ignore
    const_stub = types.ModuleType("homeassistant.const")
    const_stub.CONF_EMAIL = "email"  # type: ignore
    const_stub.CONF_PASSWORD = "password"  # type: ignore
    const_stub.Platform = type(  # type: ignore
        "Platform",
        (),
        {
            "BINARY_SENSOR": "binary_sensor",
            "BUTTON": "button",
            "CALENDAR": "calendar",
            "CLIMATE": "climate",
            "DEVICE_TRACKER": "device_tracker",
            "LOCK": "lock",
            "SELECT": "select",
            "SENSOR": "sensor",
            "SWITCH": "switch",
        },
    )
    homeassistant_stub.config_entries = config_entries_stub  # type: ignore
    sys.modules["homeassistant"] = homeassistant_stub
    sys.modules["homeassistant.config_entries"] = config_entries_stub
    sys.modules["homeassistant.const"] = const_stub

try:
    import homeassistant.helpers.httpx_client  # type: ignore
    import homeassistant.helpers.selector  # type: ignore
except ModuleNotFoundError:
    helpers_stub = types.ModuleType("homeassistant.helpers")
    helpers_stub.__path__ = []  # type: ignore
    httpx_client_stub = types.ModuleType("homeassistant.helpers.httpx_client")
    httpx_client_stub.create_async_httpx_client = MagicMock(return_value=object())  # type: ignore
    selector_stub = types.ModuleType("homeassistant.helpers.selector")

    class TextSelectorType:
        PASSWORD = "password"

    class TextSelectorConfig:
        def __init__(self, *, type):
            self.type = type

    class TextSelector:
        def __init__(self, config):
            self.config = config

    selector_stub.TextSelector = TextSelector  # type: ignore
    selector_stub.TextSelectorConfig = TextSelectorConfig  # type: ignore
    selector_stub.TextSelectorType = TextSelectorType  # type: ignore
    sys.modules["homeassistant.helpers"] = helpers_stub
    sys.modules["homeassistant.helpers.httpx_client"] = httpx_client_stub
    sys.modules["homeassistant.helpers.selector"] = selector_stub

# Button setup uses the registry; the standalone tests only import it.
# Complete an existing helpers stub too, regardless of test import order.
_helpers = sys.modules["homeassistant.helpers"]
if not hasattr(_helpers, "__file__"):
    _registry_name = "homeassistant.helpers.entity_registry"
    _helpers.entity_registry = sys.modules.setdefault(  # type: ignore
        _registry_name, types.ModuleType(_registry_name)
    )

_ensure_module("custom_components", types.ModuleType("custom_components"))
if "custom_components" in sys.modules:
    sys.modules["custom_components"].__path__ = [  # type: ignore
        str(_ROOT / "custom_components")
    ]
_ensure_module(
    "custom_components.lexus_toyota_au",
    types.ModuleType("custom_components.lexus_toyota_au"),
)
sys.modules["custom_components.lexus_toyota_au"].__path__ = [  # type: ignore
    str(_ROOT / "custom_components" / "lexus_toyota_au")
]
_api_package = types.ModuleType("custom_components.lexus_toyota_au.api")
_api_package.__path__ = [  # type: ignore
    str(_ROOT / "custom_components" / "lexus_toyota_au" / "api")
]
_ensure_module("custom_components.lexus_toyota_au.api", _api_package)
_auth_module = importlib.import_module("custom_components.lexus_toyota_au.api.auth")
sys.modules["custom_components.lexus_toyota_au.api"].LexusAUClient = _auth_module.LexusAUClient  # type: ignore

_flow_module = importlib.import_module("custom_components.lexus_toyota_au.config_flow")
_exceptions_module = importlib.import_module("custom_components.lexus_toyota_au.api.exceptions")
LexusAUConfigFlow = _flow_module.LexusAUConfigFlow
LexusAUAuthError = _exceptions_module.LexusAUAuthError
LexusAUOTPChannelRequired = _exceptions_module.LexusAUOTPChannelRequired
LexusAUOTPRequired = _exceptions_module.LexusAUOTPRequired
LexusAURequestError = _exceptions_module.LexusAURequestError


class LexusAUReauthFlowTests(unittest.IsolatedAsyncioTestCase):
    def create_flow(self):
        flow = LexusAUConfigFlow()
        entry_data = {
            "brand": "lexus",
            "device_id": "existing-device",
            "email": "owner@example.com",
            "password": "stored-password",
            "vin": "TESTVIN",
        }
        entry = SimpleNamespace(data=entry_data, entry_id="entry-id")
        flow.hass = SimpleNamespace(config_entries=SimpleNamespace(async_get_entry=MagicMock(return_value=entry)))
        flow.context = {"entry_id": "entry-id"}
        return flow, entry_data

    async def test_password_field_uses_password_text_selector(self) -> None:
        flow, _ = self.create_flow()

        form = flow._show_user_form({})
        password_field = next(field for field in form["data_schema"] if field == "password")
        password_selector = form["data_schema"][password_field]

        self.assertIsInstance(password_selector, _flow_module.TextSelector)
        self.assertEqual(
            password_selector.config.type,
            _flow_module.TextSelectorType.PASSWORD,
        )

    async def test_reauth_uses_stored_password_to_start_otp_step(self) -> None:
        flow, entry_data = self.create_flow()
        client = SimpleNamespace(async_get_vehicles=AsyncMock(side_effect=LexusAUOTPRequired(SimpleNamespace(payload={}))))
        http_client = object()

        with (
            patch.object(_flow_module, "LexusAUClient", return_value=client) as client_factory,
            patch.object(
                _flow_module,
                "create_async_httpx_client",
                return_value=http_client,
            ) as http_client_factory,
        ):
            result = await flow.async_step_reauth(entry_data)

        self.assertEqual(result["step_id"], "otp")
        client_factory.assert_called_once_with(
            username="owner@example.com",
            password="stored-password",
            device_id="existing-device",
            brand="lexus",
            http_client=http_client,
        )
        http_client_factory.assert_called_once_with(
            flow.hass,
            follow_redirects=False,
            timeout=30.0,
        )
        client.async_get_vehicles.assert_awaited_once()

    async def test_reauth_falls_back_to_credentials_if_saved_password_is_rejected(self) -> None:
        flow, entry_data = self.create_flow()
        client = SimpleNamespace(async_get_vehicles=AsyncMock(side_effect=LexusAUAuthError("invalid credentials")))

        with patch.object(_flow_module, "LexusAUClient", return_value=client):
            result = await flow.async_step_reauth(entry_data)

        self.assertEqual(result["step_id"], "user")
        self.assertEqual(result["errors"], {"base": "invalid_auth"})
        self.assertIsNone(flow._auth_client)

    async def test_otp_channel_selection_uses_selected_channel_and_saves_it(self) -> None:
        flow, _ = self.create_flow()
        flow._pending_data = {
            "brand": "lexus",
            "email": "owner@example.com",
            "password": "stored-password",
            "device_id": "existing-device",
            "otp_channel": "email",
        }
        flow._otp_channel_choices = ("Phone", "Email")
        client = SimpleNamespace(
            async_select_otp_channel=AsyncMock(side_effect=LexusAUOTPRequired(SimpleNamespace(payload={}))),
        )
        flow._auth_client = client

        form = await flow.async_step_otp_channel()
        channel_field = next(field for field in form["data_schema"] if field == "otp_channel")
        self.assertEqual(channel_field.default, "email")

        flow._pending_data.pop("otp_channel")
        form = await flow.async_step_otp_channel()
        channel_field = next(field for field in form["data_schema"] if field == "otp_channel")
        self.assertEqual(channel_field.default, "phone")

        result = await flow.async_step_otp_channel({"otp_channel": "email", "otp_action": "continue"})

        self.assertEqual(result["step_id"], "otp")
        self.assertEqual(flow._pending_data["otp_channel"], "email")
        client.async_select_otp_channel.assert_awaited_once_with("email")

    async def test_consumed_otp_vehicle_validation_failure_shows_vehicle_retry(self) -> None:
        flow, _ = self.create_flow()
        flow._pending_data = {
            "brand": "lexus",
            "email": "owner@example.com",
            "password": "stored-password",
            "device_id": "existing-device",
        }
        vehicle = _flow_module.LexusAUVehicleOverview(vin="TESTVIN")
        client = SimpleNamespace(
            async_submit_otp=AsyncMock(return_value=[vehicle]),
            select_vehicle=MagicMock(),
            async_test_selected_vehicle=AsyncMock(
                side_effect=LexusAURequestError("route status failed", status_code=500)
            ),
        )
        flow._auth_client = client

        result = await flow.async_step_otp({"otp": "123456"})

        self.assertEqual(result["step_id"], "vehicle")
        self.assertEqual(result["errors"], {"base": "cannot_connect"})
        self.assertNotEqual(result["step_id"], "otp")

    async def test_consumed_otp_vehicle_discovery_failure_returns_to_credentials(self) -> None:
        flow, _ = self.create_flow()
        flow._pending_data = {
            "brand": "lexus",
            "email": "owner@example.com",
            "password": "stored-password",
            "device_id": "existing-device",
        }
        client = SimpleNamespace(
            async_submit_otp=AsyncMock(return_value=None),
            async_get_vehicles=AsyncMock(
                side_effect=LexusAURequestError("vehicle list unavailable", status_code=500)
            ),
        )
        flow._auth_client = client

        result = await flow.async_step_otp({"otp": "123456"})

        self.assertEqual(result["step_id"], "user")
        self.assertEqual(result["errors"], {"base": "cannot_connect"})
        self.assertIsNone(flow._auth_client)

    async def test_otp_channel_vehicle_validation_failure_shows_vehicle_retry(self) -> None:
        flow, _ = self.create_flow()
        flow._pending_data = {
            "brand": "lexus",
            "email": "owner@example.com",
            "password": "stored-password",
            "device_id": "existing-device",
        }
        flow._otp_channel_choices = ("Email",)
        vehicle = _flow_module.LexusAUVehicleOverview(vin="TESTVIN")
        client = SimpleNamespace(
            async_select_otp_channel=AsyncMock(return_value=[vehicle]),
            select_vehicle=MagicMock(),
            async_test_selected_vehicle=AsyncMock(
                side_effect=LexusAURequestError("route status failed", status_code=500)
            ),
        )
        flow._auth_client = client

        result = await flow.async_step_otp_channel(
            {"otp_channel": "Email", "otp_action": "continue"}
        )

        self.assertEqual(result["step_id"], "vehicle")
        self.assertEqual(result["errors"], {"base": "cannot_connect"})

    async def test_restart_vehicle_validation_failure_shows_vehicle_retry(self) -> None:
        flow, _ = self.create_flow()
        flow._pending_data = {
            "brand": "lexus",
            "email": "owner@example.com",
            "password": "stored-password",
            "device_id": "existing-device",
        }
        vehicle = _flow_module.LexusAUVehicleOverview(vin="TESTVIN")
        new_client = SimpleNamespace(
            async_get_vehicles=AsyncMock(return_value=[vehicle]),
            select_vehicle=MagicMock(),
            async_test_selected_vehicle=AsyncMock(
                side_effect=LexusAURequestError("route status failed", status_code=500)
            ),
        )
        flow._auth_client = SimpleNamespace()

        with patch.object(_flow_module, "LexusAUClient", return_value=new_client):
            result = await flow._async_restart_authentication()

        self.assertEqual(result["step_id"], "vehicle")
        self.assertEqual(result["errors"], {"base": "cannot_connect"})

    async def test_otp_can_restart_authentication_for_a_new_challenge(self) -> None:
        flow, _ = self.create_flow()
        flow._pending_data = {
            "brand": "lexus",
            "email": "owner@example.com",
            "password": "stored-password",
            "device_id": "existing-device",
            "otp_channel": "email",
        }
        previous_client = SimpleNamespace()
        new_client = SimpleNamespace(async_get_vehicles=AsyncMock(side_effect=LexusAUOTPRequired(SimpleNamespace(payload={}))))
        flow._auth_client = previous_client

        with patch.object(_flow_module, "LexusAUClient", return_value=new_client):
            result = await flow.async_step_otp({"otp_action": "new_code"})

        self.assertEqual(result["step_id"], "otp")
        new_client.async_get_vehicles.assert_awaited_once()
        self.assertIs(flow._auth_client, new_client)

    async def test_otp_can_cancel_authentication(self) -> None:
        flow, _ = self.create_flow()
        flow._pending_data = {"email": "owner@example.com"}
        client = SimpleNamespace()
        flow._auth_client = client

        result = await flow.async_step_otp({"otp_action": "cancel"})

        self.assertEqual(result, {"type": "abort", "reason": "authentication_cancelled"})
        self.assertIsNone(flow._auth_client)
