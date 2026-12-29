"""Tests for captured Lexus API request construction."""

import asyncio
import importlib
import importlib.util
import sys
import types
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, call, patch

_ROOT = Path(__file__).parents[1]


def _ensure_package(name: str, path: Path) -> None:
    if name not in sys.modules:
        package = types.ModuleType(name)
        package.__path__ = [str(path)]
        sys.modules[name] = package


_ensure_package("custom_components", _ROOT / "custom_components")
_ensure_package(
    "custom_components.lexus_toyota_au",
    _ROOT / "custom_components" / "lexus_toyota_au",
)
_ensure_package(
    "custom_components.lexus_toyota_au.api",
    _ROOT / "custom_components" / "lexus_toyota_au" / "api",
)

if importlib.util.find_spec("httpx2") is None:
    httpx2_stub = types.ModuleType("httpx2")
    httpx2_stub.HTTPError = Exception  # type: ignore
    sys.modules["httpx2"] = httpx2_stub

_client_module = importlib.import_module("custom_components.lexus_toyota_au.api.client")
_brands_module = importlib.import_module("custom_components.lexus_toyota_au.api.brands")
_auth_module = importlib.import_module("custom_components.lexus_toyota_au.api.auth")
_exceptions_module = importlib.import_module("custom_components.lexus_toyota_au.api.exceptions")
LexusAUBaseClient = _client_module.LexusAUBaseClient
LexusAUProtocolError = _client_module.LexusAUProtocolError
LexusAURequestError = _client_module.LexusAURequestError
LexusAUAuthError = _exceptions_module.LexusAUAuthError
LexusAUOTPChannelRequired = _exceptions_module.LexusAUOTPChannelRequired
get_brand_profile = _brands_module.get_brand_profile


class LexusAUClientRequestTests(unittest.IsolatedAsyncioTestCase):
    async def test_base_client_uses_injected_http_client(self) -> None:
        http_client = object()

        client = LexusAUBaseClient(
            username="owner@example.com",
            password="secret",
            device_id="device-id",
            http_client=http_client,
        )

        self.assertIs(client._http, http_client)

    def create_client(self) -> LexusAUBaseClient:
        client = object.__new__(LexusAUBaseClient)
        client._login_lock = asyncio.Lock()
        client._realtime_status_request_no = None
        client._device_id = "generated-home-assistant-device-id"
        client._vin = "TESTVIN"
        client._vehicle_overview = SimpleNamespace(generation="21MM", region="AU")
        client._token = SimpleNamespace(access_token="access-token", subject="account-guid")
        client._brand_profile = get_brand_profile("lexus")
        client._async_api_request = AsyncMock(return_value={})
        return client

    def create_snapshot_client(self, *, ev_vehicle: bool = True, brand: str = "lexus") -> LexusAUBaseClient:
        client = self.create_client()
        client._brand_profile = get_brand_profile(brand)
        client._vehicle_overview = _client_module.LexusAUVehicleOverview(
            vin="TESTVIN",
            generation="21MM",
            region="AU",
            ev_vehicle=ev_vehicle,
        )
        electric_status = {
            "payload": {
                "realtimeStatusResult": {"status": 0, "result": 0},
                "vehicleInfo": {"chargeInfo": {"chargeRemainingAmount": 79}},
            }
        }
        responses = {
            _client_module.CLIMATE_SETTINGS_PATH: {"payload": {"temperature": 21.5}},
            _client_module.ELECTRIC_STATUS_PATH: electric_status,
            _client_module.ELECTRIC_REALTIME_STATUS_PATH: {"payload": {"appRequestNo": "request-123"}},
            f"{_client_module.ELECTRIC_STATUS_PATH}?realtime-status=request-123": electric_status,
            _client_module.TELEMETRY_TIRE_PRESSURE_PATH: {
                "payload": {
                    "flTirePressure": {"value": 240, "unit": "kPa"},
                }
            },
            _client_module.VEHICLE_ALERTS_PATH: {"payload": {"criticalAlertText": "Check vehicle"}},
        }
        client._async_api_request.side_effect = lambda method, path, **kwargs: responses.get(path, {"payload": {}})
        return client

    async def test_brand_profiles_select_auth_hosts_and_api_headers(self) -> None:
        expected = (
            ("lexus", "https://login.lexusdriverslogin.com.au", "L"),
            ("toyota", "https://login.toyotadriverslogin.com.au", "T"),
        )
        for brand, auth_host, header_value in expected:
            with self.subTest(brand=brand):
                client = self.create_client()
                client._brand_profile = get_brand_profile(brand)
                self.assertEqual(client._brand_profile.auth_base_url, auth_host)
                headers = client._api_headers("route")
                self.assertEqual(headers["X-APPBRAND"], header_value)
                self.assertEqual(headers["X-BRAND"], header_value)

    async def test_password_check_uses_brand_specific_host(self) -> None:
        expected = (
            ("lexus", "https://login.lexusdriverslogin.com.au"),
            ("toyota", "https://openidm.toyotadriverslogin.com.au"),
        )
        for brand, host in expected:
            with self.subTest(brand=brand):
                client = self.create_client()
                client._brand_profile = get_brand_profile(brand)
                client._http = SimpleNamespace(post=AsyncMock(return_value=SimpleNamespace(status_code=200)))

                with patch.object(
                    _client_module.httpx,
                    "codes",
                    SimpleNamespace(OK=200),
                    create=True,
                ):
                    await client._async_password_check("access-token")

                self.assertEqual(
                    client._http.post.call_args.args[0],
                    f"{host}/openidm/endpoint/passwordService?_action=checkPassword",
                )

    async def test_forgerock_requests_use_brand_specific_host(self) -> None:
        expected = (
            ("lexus", "https://login.lexusdriverslogin.com.au"),
            ("toyota", "https://login.toyotadriverslogin.com.au"),
        )
        for brand, host in expected:
            with self.subTest(brand=brand):
                client = object.__new__(_auth_module.LexusAUClient)
                client._brand_profile = get_brand_profile(brand)
                client._auth_state = None
                client._pending_otp = None
                client._http = SimpleNamespace(post=AsyncMock())
                with patch.object(
                    _client_module.httpx,
                    "codes",
                    SimpleNamespace(OK=200, FOUND=302, SEE_OTHER=303),
                    create=True,
                ):
                    client._http.post.return_value = SimpleNamespace(status_code=200, json=lambda: {"tokenId": "token-id"})
                    token_id = await client._async_perform_callback_authentication()
                    self.assertEqual(token_id, "token-id")
                    self.assertEqual(
                        client._http.post.call_args.args[0],
                        f"{host}/json/realms/root/realms/tmca/authenticate?authIndexType=service&authIndexValue=signin_2.0",
                    )

                    client._http.post.reset_mock(return_value=True)
                    client._http.post.return_value = SimpleNamespace(
                        status_code=302,
                        headers={"location": "com.toyota.oneapp:/oauth2Callback?code=auth-code"},
                    )
                    code = await client._async_perform_callback_authorization("token-id", "challenge")
                    self.assertEqual(code, "auth-code")
                    self.assertTrue(client._http.post.call_args.args[0].startswith(f"{host}/oauth2/realms/root/realms/tmca/authorize?"))

                    client._http.post.return_value = SimpleNamespace(
                        status_code=200,
                        json=lambda: {"access_token": "access-token"},
                    )
                    payload = await client._async_perform_obtain_access_token("auth-code", "verifier")
                    self.assertEqual(payload, {"access_token": "access-token"})
                    self.assertEqual(
                        client._http.post.call_args.args[0],
                        f"{host}/oauth2/realms/root/realms/tmca/access_token",
                    )

    async def test_lock_and_unlock_use_captured_route_payloads(self) -> None:
        expected = (
            ("door-lock", {"autoFixPopup": False, "command": "door-lock"}),
            ("door-unlock", {"autoFixPopup": False, "command": "door-unlock"}),
        )
        for command, body in expected:
            with self.subTest(command=command):
                client = self.create_client()
                if command == "door-lock":
                    await client.async_lock_doors()
                else:
                    await client.async_unlock_doors()

                request = client._async_api_request.await_args
                self.assertEqual(request.args, ("POST", "/v1/remote/route/command"))
                self.assertEqual(request.kwargs["profile"], "route")
                self.assertEqual(request.kwargs["json_body"], body)

    async def test_refresh_uses_captured_route_and_payload(self) -> None:
        client = self.create_client()

        await client.async_refresh_remote_status()

        request = client._async_api_request.await_args
        self.assertEqual(request.args, ("POST", "/v1/remote/route/refresh-status"))
        self.assertEqual(request.kwargs["json_body"], {"autoFixPopup": False})

    async def test_selected_vehicle_validation_uses_only_route_status(self) -> None:
        client = self.create_client()

        await client.async_test_selected_vehicle()

        request = client._async_api_request.await_args
        self.assertEqual(request.args, ("GET", "/v1/remote/route/status"))
        self.assertEqual(request.kwargs, {"profile": "route"})

    async def test_toyota_selected_vehicle_validation_falls_back_to_vehicle_list(self) -> None:
        client = self.create_client()
        client._brand_profile = get_brand_profile("toyota")
        selected = _client_module.LexusAUVehicleOverview(vin="TESTVIN")
        client._vehicle_overview = selected

        async def request(method: str, path: str, **kwargs: object) -> dict[str, object]:
            if path == _client_module.REMOTE_STATUS_PATH:
                raise LexusAURequestError("route status failed", status_code=500)
            if path == _client_module.VEHICLE_GUID_PATH:
                return {"payload": [{"vin": "TESTVIN"}]}
            raise AssertionError(f"Unexpected request: {method} {path}")

        client._async_api_request = AsyncMock(side_effect=request)

        await client.async_test_selected_vehicle()

        self.assertEqual(
            [call.args[1] for call in client._async_api_request.await_args_list],
            [_client_module.REMOTE_STATUS_PATH, _client_module.VEHICLE_GUID_PATH],
        )

    async def test_toyota_snapshot_continues_when_route_status_returns_500(self) -> None:
        client = self.create_snapshot_client(brand="toyota")
        client.async_login = AsyncMock()
        client._http = SimpleNamespace(
            post=AsyncMock(
                return_value=SimpleNamespace(
                    status_code=200,
                    json=lambda: {
                        "data": {
                            "getVehicleStatus": {
                                "telemetry": {"odo": {"value": 123, "unit": "km"}}
                            }
                        }
                    },
                )
            )
        )
        original_request = client._async_api_request

        async def request(method: str, path: str, **kwargs: object) -> dict[str, object]:
            if path == _client_module.REMOTE_STATUS_PATH:
                raise LexusAURequestError("route status failed", status_code=500)
            return await original_request(method, path, **kwargs)

        client._async_api_request = AsyncMock(side_effect=request)

        with patch.object(_client_module.httpx, "codes", SimpleNamespace(UNAUTHORIZED=401), create=True):
            snapshot = await client.async_get_snapshot()

        self.assertEqual(snapshot.status.odometer, 123)
        self.assertIsNotNone(snapshot.climate_settings)
        client._http.post.assert_awaited_once()

    async def test_toyota_graphql_maps_vehicle_states_and_ev_fallbacks(self) -> None:
        telemetry = _client_module._toyota_graphql_telemetry(
            {
                "vin": "TESTVIN",
                "vehicleState": {
                    "doors": {
                        "driverSide": {"lock": {"status": "Locked"}, "position": {"status": "Closed"}},
                        "passengerSide": {"lock": {"status": "Locked"}, "position": {"status": "Closed"}},
                        "rearDriverSide": {"lock": {"status": "Locked"}, "position": {"status": "Closed"}},
                        "rearPassengerSide": {"lock": {"status": "Locked"}, "position": {"status": "Closed"}},
                    },
                    "windows": {
                        "driverSide": {"position": {"status": "Closed"}},
                        "passengerSide": {"position": {"status": "Closed"}},
                        "rearDriverSide": {"position": {"status": "Closed"}},
                        "rearPassengerSide": {"position": {"status": "Closed"}},
                    },
                    "hatch": {"position": {"status": "Closed"}},
                    "hood": {"position": {"status": "Closed"}},
                    "moonroof": {"position": {"status": "Open"}},
                    "engine": {"running": True},
                },
                "electric": {
                    "battery": {
                        "chargeRemainingAmount": None,
                        "stateOfChargeDisplay": None,
                        "plugInEnergy": {"unit": "%", "value": 67},
                    },
                    "charging": {
                        "connector": {
                            "status": "NotConnected",
                            "plugStatus": "VehicleStop",
                        }
                    },
                },
            }
        )

        status = _client_module.LexusAUStatus.from_payload(telemetry)

        self.assertEqual(status.battery_level, 67)
        self.assertEqual(status.engine_running, True)
        self.assertEqual(status.connector_status_state, "Unplugged")
        self.assertEqual(status.plug_status_state, "Unplugged or Charger Off")
        self.assertEqual(len(status.door_states), 11)
        self.assertTrue(status.all_doors_locked)
        self.assertFalse(status.door_states["moonroof"].closed)

        state_of_charge = _client_module._toyota_graphql_telemetry(
            {"electric": {"battery": {"stateOfChargeDisplay": {"unit": "%", "value": 42}}}}
        )
        self.assertEqual(_client_module.LexusAUStatus.from_payload(state_of_charge).battery_level, 42)
        unsupported_enums = _client_module._toyota_graphql_telemetry(
            {
                "electric": {
                    "charging": {
                        "connector": {
                            "status": "Connected",
                            "plugStatus": "Charging",
                        }
                    }
                }
            }
        )
        unsupported_status = _client_module.LexusAUStatus.from_payload(unsupported_enums)
        self.assertIsNone(unsupported_status.connector_status)
        self.assertIsNone(unsupported_status.plug_status)

    async def test_http_failures_preserve_status_for_transient_classification(self) -> None:
        for status_code, transient in ((504, True), (503, True), (408, True), (429, True), (400, False), (401, False), (403, False)):
            with self.subTest(status_code=status_code):
                client = self.create_client()
                client.async_login = AsyncMock()
                client._http = SimpleNamespace(
                    request=AsyncMock(return_value=SimpleNamespace(status_code=status_code)),
                )
                with (
                    patch.object(_client_module.httpx, "codes", SimpleNamespace(UNAUTHORIZED=401), create=True),
                    self.assertRaises(LexusAURequestError) as raised,
                ):
                    await LexusAUBaseClient._async_api_request(
                        client,
                        "GET",
                        _client_module.REMOTE_STATUS_PATH,
                        profile="route",
                        retry_on_auth_failure=False,
                    )

                self.assertEqual(raised.exception.status_code, status_code)
                self.assertEqual(raised.exception.is_transient, transient)
                self.assertIn(f"-> {status_code}", str(raised.exception))

    async def test_wake_vehicle_uses_captured_common_post_without_body(self) -> None:
        client = self.create_client()

        await client.async_wake_vehicle()

        request = client._async_api_request.await_args
        self.assertEqual(request.args, ("POST", "/v1/remote/route/wake"))
        self.assertEqual(request.kwargs, {"profile": "common"})

    async def test_climate_preferences_get_and_put_use_full_settings_and_route_profiles(self) -> None:
        client = self.create_client()
        settings_body = {"temperature": 21.5, "temperatureUnit": "C", "settingsOn": False}
        acknowledgement = {"status": {"messages": [{"responseCode": "ONE-RR-10000"}]}, "timestamp": "acknowledgement-time"}
        client._async_api_request.side_effect = [{"payload": settings_body}, acknowledgement]

        settings = await client.async_get_climate_settings()
        await client.async_set_climate_settings(settings)

        get, put = client._async_api_request.await_args_list
        self.assertEqual(get.args, ("GET", "/v1/remote/route/climate-settings"))
        self.assertEqual(get.kwargs, {"profile": "route_no_brand"})
        self.assertEqual(put.args, ("PUT", "/v1/remote/route/climate-settings"))
        self.assertEqual(put.kwargs, {"profile": "route", "json_body": settings_body})
        self.assertNotIn("X-BRAND", client._api_headers("route_no_brand"))
        self.assertEqual(client._api_headers("route")["X-BRAND"], "L")

    async def test_climate_put_rejects_error_and_malformed_acknowledgements(self) -> None:
        settings = _client_module.LexusAUClimateSettings.from_payload({"temperature": 21.5})
        for response, error in (
            ({}, LexusAUProtocolError),
            ({"status": {"messages": []}}, LexusAUProtocolError),
            ({"status": {"messages": [{}]}}, LexusAUProtocolError),
            ({"status": {"messages": [{"responseCode": "ONE-RR-ERROR"}]}}, LexusAURequestError),
            ({"status": {"messages": [{"responseCode": "ONE-RR-10000"}, {"responseCode": "ERROR"}]}}, LexusAURequestError),
        ):
            with self.subTest(response=response), self.assertRaises(error):
                client = self.create_client()
                client._async_api_request.return_value = response
                await client.async_set_climate_settings(settings)

    async def test_climate_get_rejects_an_acknowledgement_instead_of_settings(self) -> None:
        client = self.create_client()
        client._async_api_request.return_value = {"status": {"messages": [{"responseCode": "ONE-RR-10000"}]}}
        with self.assertRaises(LexusAUProtocolError):
            await client.async_get_climate_settings()

    async def test_failed_saved_token_refresh_does_not_start_full_login(self) -> None:
        client = self.create_client()
        client._token = SimpleNamespace(should_refresh=True, refresh_token="refresh-token")
        client._allow_full_login = False
        client._token_refresh_callback = None
        client._async_refresh_tokens = AsyncMock(side_effect=LexusAUAuthError("refresh token expired"))
        client._async_full_login = AsyncMock()

        with self.assertRaises(LexusAUAuthError):
            await client.async_login()

        client._async_refresh_tokens.assert_awaited_once_with("refresh-token")
        client._async_full_login.assert_not_awaited()

    async def test_concurrent_expiry_checks_refresh_only_once(self) -> None:
        client = self.create_client()
        expired_token = _client_module.LexusAUToken(
            access_token="old-access",
            id_token="old-id",
            refresh_token="old-refresh",
            subject="account",
            expires_at=datetime.now(UTC) - timedelta(seconds=1),
        )
        refreshed_token = _client_module.LexusAUToken(
            access_token="new-access",
            id_token="new-id",
            refresh_token="new-refresh",
            subject="account",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        client._token = expired_token
        client._allow_full_login = False
        refresh_started = asyncio.Event()
        release_refresh = asyncio.Event()

        async def refresh(refresh_token: str) -> None:
            self.assertEqual(refresh_token, "old-refresh")
            refresh_started.set()
            await release_refresh.wait()
            client._token = refreshed_token

        client._async_refresh_tokens = AsyncMock(side_effect=refresh)
        first = asyncio.create_task(client.async_login())
        await refresh_started.wait()
        second = asyncio.create_task(client.async_login())
        await asyncio.sleep(0)
        release_refresh.set()
        await asyncio.gather(first, second)

        client._async_refresh_tokens.assert_awaited_once_with("old-refresh")
        self.assertIs(client._token, refreshed_token)

    async def test_concurrent_forced_login_skips_replaced_stale_token(self) -> None:
        client = self.create_client()
        stale_token = _client_module.LexusAUToken(
            access_token="old-access",
            id_token="old-id",
            refresh_token="old-refresh",
            subject="account",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        refreshed_token = _client_module.LexusAUToken(
            access_token="new-access",
            id_token="new-id",
            refresh_token="new-refresh",
            subject="account",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        client._token = stale_token
        client._allow_full_login = False
        refresh_started = asyncio.Event()
        release_refresh = asyncio.Event()

        async def refresh(refresh_token: str) -> None:
            self.assertEqual(refresh_token, "old-refresh")
            refresh_started.set()
            await release_refresh.wait()
            client._token = refreshed_token

        client._async_refresh_tokens = AsyncMock(side_effect=refresh)
        first = asyncio.create_task(client.async_login(force=True, stale_token=stale_token))
        await refresh_started.wait()
        second = asyncio.create_task(client.async_login(force=True, stale_token=stale_token))
        await asyncio.sleep(0)
        release_refresh.set()
        await asyncio.gather(first, second)

        client._async_refresh_tokens.assert_awaited_once_with("old-refresh")
        self.assertIs(client._token, refreshed_token)

    async def test_refresh_persists_rotated_refresh_token(self) -> None:
        client = object.__new__(LexusAUBaseClient)
        client._brand_profile = get_brand_profile("lexus")
        client._token = _client_module.LexusAUToken(
            access_token="old-access",
            id_token="old-id",
            refresh_token="old-refresh",
            subject="account",
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
        client._token_refresh_callback = Mock()
        client._http = SimpleNamespace(
            post=AsyncMock(
                return_value=SimpleNamespace(
                    status_code=200,
                    json=lambda: {
                        "access_token": "new-access",
                        "id_token": "new-id",
                        "refresh_token": "new-refresh",
                        "expires_in": 3600,
                    },
                )
            )
        )

        with (
            patch.object(
                _client_module.httpx,
                "codes",
                SimpleNamespace(OK=200),
                create=True,
            ),
            patch.object(_client_module, "_decode_jwt_claim", return_value="account"),
        ):
            await client._async_refresh_tokens("old-refresh")

        self.assertEqual(client._token.refresh_token, "new-refresh")
        client._token_refresh_callback.assert_called_once_with(client._token)

    async def test_otp_channel_callback_pauses_and_submits_selected_choice(self) -> None:
        client = object.__new__(_auth_module.LexusAUClient)
        client._auth_state = None
        client._pending_otp = None
        client._selected_otp_channel = None
        client._brand_profile = get_brand_profile("lexus")
        client._http = SimpleNamespace(
            post=AsyncMock(
                return_value=SimpleNamespace(
                    status_code=200,
                    json=lambda: {
                        "authId": "redacted",
                        "callbacks": [
                            {
                                "type": "ChoiceCallback",
                                "output": [
                                    {
                                        "name": "prompt",
                                        "value": "choose how to verify account",
                                    },
                                    {
                                        "name": "choices",
                                        "value": ["Phone", "Email"],
                                    },
                                    {"name": "defaultChoice", "value": 0},
                                ],
                                "input": [{"name": "IDToken3", "value": 0}],
                            }
                        ],
                    },
                )
            )
        )

        with patch.object(
            _auth_module.httpx,
            "codes",
            SimpleNamespace(OK=200),
            create=True,
        ):
            with self.assertRaises(LexusAUOTPChannelRequired) as raised:
                await client._async_perform_callback_authentication()

            self.assertEqual(raised.exception.choices, ("Phone", "Email"))
            client.async_test_connection = AsyncMock(return_value=[])
            await client.async_select_otp_channel("Email")
            client._http.post.return_value = SimpleNamespace(
                status_code=200,
                json=lambda: {"tokenId": "token-id"},
            )

            self.assertEqual(await client._async_perform_callback_authentication(), "token-id")
            submitted_payload = client._http.post.call_args.kwargs["json"]
            self.assertEqual(submitted_payload["callbacks"][0]["input"][0]["value"], 1)

    async def test_realtime_status_uses_device_id_and_polls_pending_result(self) -> None:
        client = self.create_client()
        client._async_api_request = AsyncMock(
            side_effect=[
                {"payload": {"appRequestNo": "request-123"}},
                {"payload": {"realtimeStatusResult": {"status": 9, "result": None}}},
                {
                    "payload": {
                        "realtimeStatusResult": {"status": 0, "result": 0},
                        "vehicleInfo": {"chargeInfo": {"chargeRemainingAmount": 79}},
                    }
                },
            ]
        )

        headers = client._api_headers("realtime")
        self.assertEqual(headers["device-id"], client.device_id)
        self.assertIn("X-CORRELATION-ID", headers)
        route_headers = client._api_headers("route")
        self.assertNotIn("device-id", route_headers)
        self.assertNotIn("X-CORRELATION-ID", route_headers)

        with patch.object(_client_module.asyncio, "sleep", new_callable=AsyncMock) as sleep:
            result = await client.async_get_realtime_electric_status()

        self.assertEqual(
            [request.args for request in client._async_api_request.await_args_list],
            [
                ("POST", "/oneapi/v2/electric/realtime-status"),
                (
                    "GET",
                    "/oneapi/v3/electric/status?realtime-status=request-123",
                ),
                (
                    "GET",
                    "/oneapi/v3/electric/status?realtime-status=request-123",
                ),
            ],
        )
        self.assertEqual(
            [request.kwargs["profile"] for request in client._async_api_request.await_args_list],
            ["realtime", "route", "route"],
        )
        self.assertEqual(
            result["payload"]["vehicleInfo"]["chargeInfo"]["chargeRemainingAmount"],
            79,
        )
        sleep.assert_awaited_once_with(30)

    async def test_realtime_status_reuses_request_id_after_success(self) -> None:
        client = self.create_client()
        client._async_api_request = AsyncMock(
            side_effect=[
                {"payload": {"appRequestNo": "request-123"}},
                {"payload": {"realtimeStatusResult": {"status": 0}}},
                {"payload": {"realtimeStatusResult": {"status": 0}}},
            ]
        )

        await client.async_get_realtime_electric_status()
        await client.async_get_realtime_electric_status()

        self.assertEqual(
            [request.args for request in client._async_api_request.await_args_list],
            [
                ("POST", "/oneapi/v2/electric/realtime-status"),
                ("GET", "/oneapi/v3/electric/status?realtime-status=request-123"),
                ("GET", "/oneapi/v3/electric/status?realtime-status=request-123"),
            ],
        )

    async def test_realtime_status_fetches_new_request_id_after_failure(self) -> None:
        client = self.create_client()
        client._async_api_request = AsyncMock(
            side_effect=[
                {"payload": {"appRequestNo": "request-123"}},
                {"payload": {"realtimeStatusResult": {"status": 0}}},
                LexusAURequestError("stale request id"),
                {"payload": {"appRequestNo": "request-456"}},
                {"payload": {"realtimeStatusResult": {"status": 0}}},
            ]
        )

        await client.async_get_realtime_electric_status()
        await client.async_get_realtime_electric_status()

        self.assertEqual(
            [request.args for request in client._async_api_request.await_args_list],
            [
                ("POST", "/oneapi/v2/electric/realtime-status"),
                ("GET", "/oneapi/v3/electric/status?realtime-status=request-123"),
                ("GET", "/oneapi/v3/electric/status?realtime-status=request-123"),
                ("POST", "/oneapi/v2/electric/realtime-status"),
                ("GET", "/oneapi/v3/electric/status?realtime-status=request-456"),
            ],
        )

    async def test_snapshot_and_convenience_reads_default_to_standard_electric_status(self) -> None:
        for method_name in ("async_get_snapshot", "async_get_remote_status", "async_test_connection"):
            with self.subTest(method=method_name):
                client = self.create_snapshot_client()

                result = await getattr(client, method_name)()

                status = result.status if method_name == "async_get_snapshot" else result
                self.assertEqual(status.battery_level, 79)
                requests = [request.args for request in client._async_api_request.await_args_list]
                self.assertIn(("GET", "/oneapi/v3/electric/status"), requests)
                self.assertTrue(all(method == "GET" for method, path in requests))
                self.assertFalse(any("realtime-status" in path for method, path in requests))

    async def test_snapshot_retries_telemetry_v3_after_v2_http_400(self) -> None:
        for status_code, expect_fallback in ((400, True), (403, False)):
            with self.subTest(status_code=status_code):
                client = self.create_snapshot_client()

                async def request(
                    method: str,
                    path: str,
                    *,
                    status_code: int = status_code,
                    **kwargs: object,
                ) -> dict[str, object]:
                    if path == _client_module.TELEMETRY_V2_PATH:
                        raise LexusAURequestError("telemetry failed", status_code=status_code)
                    return {}

                client._async_api_request = AsyncMock(side_effect=request)

                await client.async_get_snapshot()

                requests = [call.args[1] for call in client._async_api_request.await_args_list]
                self.assertIn(_client_module.TELEMETRY_V2_PATH, requests)
                self.assertEqual(_client_module.TELEMETRY_V3_PATH in requests, expect_fallback)

    async def test_toyota_graphql_status_request_uses_fixed_query_and_vin_variable(self) -> None:
        graphql_response = {
            "data": {
                "getVehicleStatus": {
                    "lastUpdateDateTime": "2025-01-02T03:04:05Z",
                    "telemetry": {
                        "odo": {"value": 12000, "unit": "km"},
                        "fugage": {"value": 55, "unit": "%"},
                        "range": {"value": 420, "unit": "km"},
                    },
                    "tripdetails": {"tripA": {"value": 12.5, "unit": "km"}},
                    "location": {"latitude": -33.8, "longitude": 151.2},
                    "vehicleState": {
                        "tires": {
                            "frontLeft": {"kpa": 230},
                            "lastUpdateDateTime": "2025-01-02T03:00:00Z",
                        }
                    },
                }
            }
        }
        client = self.create_client()
        client._brand_profile = get_brand_profile("toyota")
        client.async_login = AsyncMock()
        client._http = SimpleNamespace(
            post=AsyncMock(
                return_value=SimpleNamespace(
                    status_code=200,
                    json=lambda: graphql_response,
                )
            )
        )

        with patch.object(_client_module.httpx, "codes", SimpleNamespace(UNAUTHORIZED=401), create=True):
            telemetry = await client._async_toyota_graphql_telemetry()

        request = client._http.post.await_args
        self.assertEqual(request.args, (_client_module.TOYOTA_GRAPHQL_URL,))
        self.assertEqual(
            request.kwargs["json"],
            {
                "operationName": _client_module.TOYOTA_GRAPHQL_OPERATION_NAME,
                "query": _client_module.TOYOTA_GRAPHQL_QUERY,
                "variables": {"vin": "TESTVIN"},
            },
        )
        self.assertEqual(request.kwargs["headers"]["vin"], "TESTVIN")
        self.assertEqual(request.kwargs["headers"]["x-deviceid"], client.device_id)
        self.assertEqual(request.kwargs["headers"]["x-api-key"], _client_module.TOYOTA_GRAPHQL_API_KEY)
        self.assertEqual(request.kwargs["headers"]["x-resolver-api-key"], _client_module.X_API_KEY)
        self.assertNotIn("X-API-KEY", request.kwargs["headers"])
        status = _client_module.LexusAUStatus.from_payload(telemetry)
        self.assertEqual(status.odometer, 12000)
        self.assertEqual(status.fuel_level, 55)
        self.assertEqual(status.distance_to_empty, 420)
        self.assertEqual(status.trip_a, 12.5)
        self.assertEqual(status.front_left_tire_pressure, 230)

    async def test_toyota_graphql_unauthorized_retry_rebuilds_headers(self) -> None:
        client = self.create_client()
        client._brand_profile = get_brand_profile("toyota")
        token_used = client._token
        client.async_login = AsyncMock()
        client._http = SimpleNamespace(
            post=AsyncMock(
                side_effect=[
                    SimpleNamespace(status_code=401),
                    SimpleNamespace(status_code=200, json=lambda: {"data": {"getVehicleStatus": {}}}),
                ]
            )
        )

        async def login(*, force: bool = False, stale_token: Any = None) -> None:
            if force:
                client._token = SimpleNamespace(access_token="refreshed-token", subject="refreshed-account")

        client.async_login.side_effect = login
        with patch.object(_client_module.httpx, "codes", SimpleNamespace(UNAUTHORIZED=401), create=True):
            await client._async_toyota_graphql_telemetry()

        first, retry = client._http.post.await_args_list
        self.assertEqual(first.kwargs["headers"]["Authorization"], "Bearer access-token")
        self.assertEqual(retry.kwargs["headers"]["Authorization"], "Bearer refreshed-token")
        client.async_login.assert_has_awaits([call(), call(force=True, stale_token=token_used)])

    async def test_api_unauthorized_retry_passes_token_used_to_forced_login(self) -> None:
        client = self.create_client()
        token_used = client._token
        del client._async_api_request
        client.async_login = AsyncMock()
        client._http = SimpleNamespace(
            request=AsyncMock(
                side_effect=[
                    SimpleNamespace(status_code=401),
                    SimpleNamespace(status_code=200, content=b""),
                ]
            )
        )

        async def login(*, force: bool = False, stale_token: Any = None) -> None:
            if force:
                client._token = SimpleNamespace(access_token="refreshed-token", subject="refreshed-account")

        client.async_login.side_effect = login
        with patch.object(_client_module.httpx, "codes", SimpleNamespace(UNAUTHORIZED=401), create=True):
            await client._async_api_request("GET", "/test", profile="route")

        first, retry = client._http.request.await_args_list
        self.assertEqual(first.kwargs["headers"]["Authorization"], "Bearer access-token")
        self.assertEqual(retry.kwargs["headers"]["Authorization"], "Bearer refreshed-token")
        client.async_login.assert_has_awaits([call(), call(force=True, stale_token=token_used)])

    async def test_toyota_snapshot_includes_new_telemetry_and_vehicle_alert_endpoints(self) -> None:
        graphql_response = {
            "data": {
                "getVehicleStatus": {
                    "telemetry": {
                        "odo": {"value": 12000, "unit": "km"},
                        "fugage": {"value": 55, "unit": "%"},
                        "range": {"value": 420, "unit": "km"},
                    },
                    "vehicleState": {"tires": {"frontLeft": {"kpa": 230}}},
                }
            }
        }
        client = self.create_snapshot_client(brand="toyota")
        client.async_login = AsyncMock()
        client._http = SimpleNamespace(
            post=AsyncMock(
                return_value=SimpleNamespace(
                    status_code=200,
                    json=lambda: graphql_response,
                )
            )
        )

        with patch.object(_client_module.httpx, "codes", SimpleNamespace(UNAUTHORIZED=401), create=True):
            snapshot = await client.async_get_snapshot()

        requests = client._async_api_request.await_args_list
        tire_request = next(call for call in requests if call.args[1] == _client_module.TELEMETRY_TIRE_PRESSURE_PATH)
        alerts_request = next(call for call in requests if call.args[1] == _client_module.VEHICLE_ALERTS_PATH)
        self.assertEqual(tire_request.kwargs["profile"], "tire_pressure")
        self.assertEqual(alerts_request.kwargs["profile"], "vehicle_alerts")
        self.assertEqual(snapshot.status.front_left_tire_pressure, 240)
        self.assertEqual(snapshot.status.odometer, 12000)
        self.assertEqual(snapshot.status.fuel_level, 55)
        self.assertEqual(snapshot.status.distance_to_empty, 420)
        self.assertEqual(snapshot.vehicle_alerts, {"payload": {"criticalAlertText": "Check vehicle"}})
        client._http.post.assert_awaited_once()

    async def test_toyota_endpoint_headers_match_captured_request_profiles(self) -> None:
        client = self.create_client()
        client._brand_profile = get_brand_profile("toyota")
        tire_pressure = client._api_headers("tire_pressure")
        vehicle_alerts = client._api_headers("vehicle_alerts")

        self.assertEqual(tire_pressure["GENERATION"], "21MM")
        self.assertEqual(tire_pressure["X-BRAND"], "T")
        self.assertNotIn("X-REGION", tire_pressure)
        self.assertEqual(vehicle_alerts["X-REGION"], "AU")
        self.assertEqual(vehicle_alerts["include-renewal"], "false")
        self.assertNotIn("GENERATION", vehicle_alerts)

    async def test_lexus_snapshot_skips_toyota_only_endpoints(self) -> None:
        client = self.create_snapshot_client(brand="lexus")
        client.async_login = AsyncMock()
        client._http = SimpleNamespace(post=AsyncMock())

        await client.async_get_snapshot()

        paths = [request.args[1] for request in client._async_api_request.await_args_list]
        self.assertNotIn(_client_module.TELEMETRY_TIRE_PRESSURE_PATH, paths)
        self.assertNotIn(_client_module.VEHICLE_ALERTS_PATH, paths)
        client._http.post.assert_not_awaited()

    async def test_snapshot_explicit_opt_in_requests_realtime_electric_status(self) -> None:
        client = self.create_snapshot_client()

        snapshot = await client.async_get_snapshot(use_realtime_electric_status=True)

        self.assertEqual(snapshot.status.battery_level, 79)
        requests = [request.args for request in client._async_api_request.await_args_list]
        self.assertIn(("POST", "/oneapi/v2/electric/realtime-status"), requests)
        self.assertIn(("GET", "/oneapi/v3/electric/status?realtime-status=request-123"), requests)
        self.assertNotIn(("GET", "/oneapi/v3/electric/status"), requests)

    async def test_non_ev_snapshot_omits_electric_endpoints_even_with_opt_in(self) -> None:
        for use_realtime in (False, True):
            with self.subTest(use_realtime=use_realtime):
                client = self.create_snapshot_client(ev_vehicle=False)

                snapshot = await client.async_get_snapshot(use_realtime_electric_status=use_realtime)

                self.assertIsNone(snapshot.electric_status)
                self.assertFalse(any("/electric/" in request.args[1] for request in client._async_api_request.await_args_list))

    async def test_realtime_status_requires_request_id(self) -> None:
        client = self.create_client()
        client._async_api_request = AsyncMock(return_value={"payload": {}})

        with self.assertRaises(LexusAUProtocolError):
            await client.async_get_realtime_electric_status()

    async def test_realtime_status_times_out_if_still_pending(self) -> None:
        client = self.create_client()
        client._async_api_request = AsyncMock(
            side_effect=[
                {"payload": {"appRequestNo": "request-123"}},
                {"payload": {"realtimeStatusResult": {"status": 9}}},
                {"payload": {"realtimeStatusResult": {"status": 9}}},
                {"payload": {"appRequestNo": "request-456"}},
                {"payload": {"realtimeStatusResult": {"status": 9}}},
                {"payload": {"realtimeStatusResult": {"status": 9}}},
            ]
        )

        with patch.object(_client_module.asyncio, "sleep", new_callable=AsyncMock), self.assertRaises(LexusAURequestError):
            await client.async_get_realtime_electric_status()

    async def test_realtime_failure_falls_back_to_standard_status(self) -> None:
        client = self.create_client()
        client.async_get_realtime_electric_status = AsyncMock(side_effect=LexusAURequestError("realtime request failed"))
        client._async_api_request = AsyncMock(return_value={"payload": {}})
        extras = {}

        await client._optional_electric_status(extras, use_realtime=True)

        self.assertEqual(extras, {"electric_status": {"payload": {}}})
        request = client._async_api_request.await_args
        self.assertEqual(request.args, ("GET", "/oneapi/v3/electric/status"))  # type: ignore
        self.assertEqual(request.kwargs["profile"], "route")  # type: ignore

    async def test_default_electric_status_skips_realtime_post_and_poll(self) -> None:
        client = self.create_client()
        client.async_get_realtime_electric_status = AsyncMock(side_effect=AssertionError("realtime status requires explicit opt-in"))
        client._async_api_request = AsyncMock(return_value={"payload": {"vehicleInfo": {"chargeInfo": {"plugStatus": 12}}}})
        extras = {}

        await client._optional_electric_status(extras)

        self.assertEqual(extras["electric_status"]["payload"]["vehicleInfo"]["chargeInfo"]["plugStatus"], 12)
        request = client._async_api_request.await_args
        self.assertEqual(request.args, ("GET", "/oneapi/v3/electric/status"))
        self.assertEqual(request.kwargs["profile"], "route")
        client.async_get_realtime_electric_status.assert_not_awaited()

    async def test_negative_electric_status_values_discard_response(self) -> None:
        fields = (
            "plugStatus",
            "connectorStatus",
            "plugInHistory",
            "remainingChargeTime",
            "chargeRemainingAmount",
            "evTravelableDistance",
            "evDistance",
            "evDistanceAC",
        )

        for field in fields:
            with self.subTest(field=field):
                client = self.create_client()
                client.async_get_realtime_electric_status = AsyncMock(
                    return_value={
                        "payload": {
                            "vehicleInfo": {
                                "chargeInfo": {
                                    "plugStatus": 40,
                                    "connectorStatus": 5,
                                    "plugInHistory": 32,
                                    "remainingChargeTime": 10,
                                    field: -1,
                                }
                            }
                        }
                    }
                )
                extras = {}

                await client._optional_electric_status(extras, use_realtime=True)

                self.assertEqual(extras, {})

    async def test_negative_fallback_electric_status_is_discarded(self) -> None:
        client = self.create_client()
        client.async_get_realtime_electric_status = AsyncMock(side_effect=LexusAURequestError("realtime request failed"))
        client._async_api_request = AsyncMock(
            return_value={
                "payload": {
                    "vehicleInfo": {
                        "chargeInfo": {
                            "plugStatus": 12,
                            "connectorStatus": 2,
                            "plugInHistory": -1,
                            "remainingChargeTime": 65535,
                        }
                    }
                }
            }
        )
        extras = {}

        await client._optional_electric_status(extras, use_realtime=True)

        self.assertEqual(extras, {})


if __name__ == "__main__":
    unittest.main()
