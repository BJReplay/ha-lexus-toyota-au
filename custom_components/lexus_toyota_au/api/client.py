"""Async transport client for Lexus Connected Australia."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlencode
from uuid import uuid4

import httpx2 as httpx  # type: ignore

from .brands import BRAND_TOYOTA, DEFAULT_BRAND, get_brand_profile
from .const import (
    AC_RESERVATION_PATH,
    ACCESS_TOKEN_PATH,
    ACCOUNT_PATH,
    API_BASE_URL,
    APP_VERSION,
    CHANNEL,
    CLIENT_ID,
    CLIMATE_SETTINGS_PATH,
    COMMAND_BUZZER_WARNING,
    COMMAND_DOOR_LOCK,
    COMMAND_DOOR_UNLOCK,
    COMMAND_ENGINE_START,
    COMMAND_ENGINE_STOP,
    COMMAND_HAZARD_OFF,
    COMMAND_HAZARD_ON,
    COMMAND_HEADLIGHT_OFF,
    COMMAND_HEADLIGHT_ON,
    COMMAND_SOUND_HORN,
    COMMAND_TRUNK_LOCK,
    COMMAND_TRUNK_UNLOCK,
    COMMAND_VALUE_OFF,
    COMMAND_VALUE_ON,
    DEVICE_TIMEZONE,
    ELECTRIC_REALTIME_STATUS_PATH,
    ELECTRIC_STATUS_PATH,
    LOCALE,
    OS_NAME,
    OS_VERSION,
    PASSWORD_CHECK_PATH,
    REDIRECT_URI,
    REMOTE_COMMAND_PATH,
    REMOTE_ENGINE_STATUS_PATH,
    REMOTE_REFRESH_PATH,
    REMOTE_STATUS_PATH,
    REMOTE_WAKE_PATH,
    TELEMETRY_TIRE_PRESSURE_PATH,
    TELEMETRY_V2_PATH,
    TELEMETRY_V3_PATH,
    TOKEN_BASIC_AUTH,
    TOYOTA_GRAPHQL_API_KEY,
    TOYOTA_GRAPHQL_OPERATION_NAME,
    TOYOTA_GRAPHQL_QUERY,
    TOYOTA_GRAPHQL_URL,
    USER_AGENT,
    VEHICLE_ALERTS_PATH,
    VEHICLE_GUID_PATH,
    VEHICLE_HEALTH_PATH,
    VEHICLE_HEALTH_REPORT_PATH,
    X_API_KEY,
)
from .exceptions import LexusAUAuthError, LexusAUProtocolError, LexusAURequestError
from .models import (
    LexusAUClimateSettings,
    LexusAUHealthReport,
    LexusAUSnapshot,
    LexusAUStatus,
    LexusAUToken,
    LexusAUVehicleOverview,
)
from .redact import redact_mapping

LOGGER = logging.getLogger(__name__)
_PKCE_CHARSET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
_HAZARD_FLASH_DURATION_SECONDS = 1.0
_HEADLIGHT_FLASH_DURATION_SECONDS = 1.0
_REALTIME_STATUS_POLL_INTERVAL_SECONDS = 30
_REALTIME_STATUS_POLL_ATTEMPTS = 2
HeaderProfile = Literal[
    "common",
    "account",
    "route",
    "route_no_brand",
    "regional",
    "realtime",
    "tire_pressure",
    "vehicle_alerts",
]


class LexusAUBaseClient:
    """Base transport client. Authentication is implemented by auth.LexusAUClient."""

    def __init__(
        self,
        *,
        username: str,
        password: str,
        device_id: str,
        http_client: httpx.AsyncClient,
        vin: str | None = None,
        brand: str = DEFAULT_BRAND,
        allow_full_login: bool = True,
        token_refresh_callback: Callable[[LexusAUToken], None] | None = None,
    ) -> None:
        self._username = username
        self._password = password
        self._vin = vin.upper() if vin else None
        self._device_id = device_id
        self._brand_profile = get_brand_profile(brand)
        self._allow_full_login = allow_full_login
        self._token_refresh_callback = token_refresh_callback
        self._http = http_client
        self._login_lock = asyncio.Lock()
        self._token: LexusAUToken | None = None
        self._vehicle_overview: LexusAUVehicleOverview | None = None
        self._realtime_status_request_no: str | None = None

    @property
    def device_id(self) -> str:
        """Return the client device identifier used for API requests."""
        return self._device_id

    @property
    def brand_name(self) -> str:
        """Return the configured vehicle brand name."""
        return self._brand_profile.name

    @property
    def vin(self) -> str:
        """Return the selected vehicle VIN."""
        return self._require_vin()

    async def async_test_connection(self) -> LexusAUStatus | list[LexusAUVehicleOverview]:
        """Check connectivity by listing vehicles or reading the selected vehicle."""
        if self._vin is None:
            return await self.async_get_vehicles()
        return (await self.async_get_snapshot()).status

    async def async_test_selected_vehicle(self) -> None:
        """Validate the selected vehicle without fetching optional status data."""
        selected = self._require_selected_vehicle()
        try:
            await self._async_api_request("GET", REMOTE_STATUS_PATH, profile="route")
        except (LexusAURequestError, httpx.HTTPError):
            if self._brand_profile.key != BRAND_TOYOTA:
                raise
            vehicles = await self.async_get_vehicles()
            if not any(vehicle.vin.upper() == selected.vin.upper() for vehicle in vehicles):
                raise LexusAUProtocolError("The selected vehicle is no longer associated with this account")

    async def async_get_vehicles(self) -> list[LexusAUVehicleOverview]:
        """Fetch the vehicles associated with the authenticated account."""
        payload = await self._async_api_request("GET", VEHICLE_GUID_PATH, profile="common")
        return LexusAUVehicleOverview.list_from_guid_payload(payload)

    def select_vehicle(self, vehicle: LexusAUVehicleOverview) -> None:
        """Select a vehicle for subsequent requests made by this client."""
        self._vin = vehicle.vin.upper()
        self._vehicle_overview = vehicle

    async def async_get_snapshot(
        self,
        *,
        use_realtime_electric_status: bool = False,
    ) -> LexusAUSnapshot:
        """Fetch a vehicle snapshot, optionally using realtime EV status."""
        if self._vehicle_overview is None and self._vin is not None:
            await self.async_get_vehicle_overview()
        self._require_selected_vehicle()
        account = await self._async_api_request("GET", ACCOUNT_PATH, profile="account")
        vehicle = await self.async_get_vehicle_overview()
        try:
            route_status = await self._async_api_request("GET", REMOTE_STATUS_PATH, profile="route")
        except (LexusAURequestError, httpx.HTTPError) as err:
            if self._brand_profile.key != BRAND_TOYOTA:
                raise
            LOGGER.debug(
                "Toyota route status unavailable for generation %s; continuing with optional status sources: %s",
                vehicle.generation,
                err,
            )
            route_status = {}
        extras: dict[str, dict[str, Any]] = {"account": account}

        async def optional(name: str, path: str, profile: HeaderProfile) -> None:
            try:
                if name == "climate_settings":
                    extras[name] = (await self.async_get_climate_settings()).raw
                elif name == "telemetry":
                    extras[name] = await self._async_fetch_telemetry()
                else:
                    extras[name] = await self._async_api_request("GET", path, profile=profile)
            except (LexusAURequestError, httpx.HTTPError) as err:
                LOGGER.debug("Optional AU endpoint %s failed: %s", path, err)
            except LexusAUProtocolError as err:
                if name != "climate_settings":
                    raise
                LOGGER.warning("Climate settings response is invalid: %s", err)

        calls = [
            optional("telemetry", TELEMETRY_V2_PATH, "regional"),
            optional("engine_status", REMOTE_ENGINE_STATUS_PATH, "route"),
            optional("climate_settings", CLIMATE_SETTINGS_PATH, "route_no_brand"),
            optional("ac_reservation", AC_RESERVATION_PATH, "route"),
            optional("vehicle_health", VEHICLE_HEALTH_PATH, "regional"),
            optional("health_report", VEHICLE_HEALTH_REPORT_PATH, "regional"),
        ]

        if self._brand_profile.key == BRAND_TOYOTA:

            async def optional_graphql_telemetry() -> None:
                telemetry = await self._toyota_graphql_telemetry()
                if telemetry is not None:
                    extras["graphql_telemetry"] = telemetry

            calls.extend(
                (
                    optional("tire_pressure", TELEMETRY_TIRE_PRESSURE_PATH, "tire_pressure"),
                    optional("vehicle_alerts", VEHICLE_ALERTS_PATH, "vehicle_alerts"),
                    optional_graphql_telemetry(),
                )
            )

        if vehicle.supports_ev_data:
            calls.append(
                self._optional_electric_status(
                    extras,
                    use_realtime=use_realtime_electric_status,
                )
            )
        await asyncio.gather(*calls)
        merged = route_status
        for key in ("telemetry", "graphql_telemetry", "tire_pressure", "electric_status"):
            if key in extras:
                merged = _merge_payload_sections(merged, extras[key])
        return LexusAUSnapshot(
            vehicle=vehicle,
            status=LexusAUStatus.from_payload(
                merged,
                engine_payload=extras.get("engine_status"),
            ),
            account=account,
            climate_settings=(LexusAUClimateSettings.from_payload(extras["climate_settings"]) if "climate_settings" in extras else None),
            ac_reservations=extras.get("ac_reservation"),
            electric_status=extras.get("electric_status"),
            vehicle_health=extras.get("vehicle_health"),
            vehicle_alerts=extras.get("vehicle_alerts"),
            health_report=(LexusAUHealthReport.from_payload(extras["health_report"]) if "health_report" in extras else None),
        )

    async def _toyota_graphql_telemetry(self) -> dict[str, Any] | None:
        """Return Toyota-specific telemetry when available."""
        if self._brand_profile.key != BRAND_TOYOTA:
            return None
        try:
            return await self._async_toyota_graphql_telemetry()
        except (LexusAURequestError, LexusAUProtocolError, httpx.HTTPError) as err:
            LOGGER.debug("Optional Toyota GraphQL telemetry request failed: %s", err)
            return None

    async def _async_fetch_telemetry(self) -> dict[str, Any]:
        """Fetch telemetry with the same v3 fallback used by full snapshots."""
        try:
            return await self._async_api_request("GET", TELEMETRY_V2_PATH, profile="regional")
        except LexusAURequestError as err:
            if err.status_code != 400:
                raise
            return await self._async_api_request("GET", TELEMETRY_V3_PATH, profile="regional")

    async def _async_toyota_graphql_telemetry(self) -> dict[str, Any]:
        await self.async_login()
        token_used = self._require_token()

        def graphql_headers() -> dict[str, str]:
            headers = self._api_headers("common")
            headers.pop("X-API-KEY")
            headers.update(
                {
                    "x-api-key": TOYOTA_GRAPHQL_API_KEY,
                    "x-resolver-api-key": X_API_KEY,
                    "vin": self._require_vin(),
                    "x-deviceid": self._device_id,
                }
            )
            return headers

        body = {
            "operationName": TOYOTA_GRAPHQL_OPERATION_NAME,
            "query": TOYOTA_GRAPHQL_QUERY,
            "variables": {"vin": self._require_vin()},
        }

        response = await self._http.post(TOYOTA_GRAPHQL_URL, headers=graphql_headers(), json=body)
        if response.status_code == httpx.codes.UNAUTHORIZED:
            await self.async_login(force=True, stale_token=token_used)
            response = await self._http.post(TOYOTA_GRAPHQL_URL, headers=graphql_headers(), json=body)
        if response.status_code >= 400:
            raise LexusAURequestError(
                f"Toyota GraphQL request failed: POST {TOYOTA_GRAPHQL_URL} -> {response.status_code}",
                status_code=response.status_code,
            )
        try:
            result = response.json()
        except ValueError as err:
            raise LexusAUProtocolError("Toyota GraphQL response was not valid JSON") from err
        if not isinstance(result, dict):
            raise LexusAUProtocolError("Toyota GraphQL response was not an object")
        if result.get("errors"):
            raise LexusAUProtocolError("Toyota GraphQL vehicle-status query returned errors")
        data = result.get("data")
        vehicle_status = data.get("getVehicleStatus") if isinstance(data, dict) else None
        if not isinstance(vehicle_status, dict):
            raise LexusAUProtocolError("Toyota GraphQL response contained no vehicle status")
        return _toyota_graphql_telemetry(vehicle_status)

    async def _optional_electric_status(
        self,
        extras: dict[str, dict[str, Any]],
        *,
        use_realtime: bool = False,
    ) -> None:
        response: dict[str, Any] | None = None
        if use_realtime:
            try:
                response = await self.async_get_realtime_electric_status()
            except (LexusAURequestError, httpx.HTTPError) as err:
                LOGGER.warning(
                    "EV realtime status request failed; using standard electric status: %s",
                    err,
                )
        if response is None:
            try:
                response = await self._async_api_request(
                    "GET",
                    ELECTRIC_STATUS_PATH,
                    profile="route",
                )
            except (LexusAURequestError, httpx.HTTPError) as err:
                LOGGER.debug(
                    "Optional AU endpoint %s failed: %s",
                    ELECTRIC_STATUS_PATH,
                    err,
                )
                return
        negative_fields = _negative_electric_status_fields(response)
        if negative_fields:
            LOGGER.warning(
                "Discarding electric status response with negative fields: %s",
                ", ".join(sorted(negative_fields)),
            )
            return
        extras["electric_status"] = response

    async def async_get_realtime_electric_status(self) -> dict[str, Any]:
        """Request fresh EV data and poll until the vehicle completes its update."""
        request_no = self._realtime_status_request_no
        for request_attempt in range(2):
            if request_no is None:
                response = await self._async_api_request("POST", ELECTRIC_REALTIME_STATUS_PATH, profile="realtime")
                request_no = _payload_section(response).get("appRequestNo")
                if not isinstance(request_no, str) or not request_no:
                    raise LexusAUProtocolError("EV realtime status request returned no appRequestNo")
                self._realtime_status_request_no = request_no

            status_path = f"{ELECTRIC_STATUS_PATH}?{urlencode({'realtime-status': request_no})}"
            try:
                for attempt in range(_REALTIME_STATUS_POLL_ATTEMPTS):
                    if attempt:
                        await asyncio.sleep(_REALTIME_STATUS_POLL_INTERVAL_SECONDS)
                    response = await self._async_api_request("GET", status_path, profile="route")
                    result = _payload_section(response).get("realtimeStatusResult")
                    if not isinstance(result, dict):
                        raise LexusAUProtocolError("EV realtime status response has no realtimeStatusResult")
                    status = result.get("status")
                    if status == 0:
                        return response
                    if status != 9:
                        raise LexusAUProtocolError(f"EV realtime status returned unexpected status: {status!r}")

                raise LexusAURequestError("EV realtime status request did not complete")
            except (LexusAURequestError, LexusAUProtocolError, httpx.HTTPError):
                self._realtime_status_request_no = None
                if request_attempt:
                    raise
                request_no = None

        raise LexusAURequestError("EV realtime status request did not complete")

    async def async_get_vehicle_overview(self) -> LexusAUVehicleOverview:
        """Return metadata for the selected vehicle, fetching it if needed."""
        vin = self._require_vin()
        if self._vehicle_overview is not None and self._vehicle_overview.vin.upper() == vin:
            return self._vehicle_overview
        for vehicle in await self.async_get_vehicles():
            if vehicle.vin.upper() == vin:
                self._vehicle_overview = vehicle
                return vehicle
        raise LexusAUProtocolError("The selected vehicle is no longer associated with this account")

    async def async_get_remote_status(self) -> LexusAUStatus:
        """Return the parsed status from a complete vehicle snapshot."""
        return (await self.async_get_snapshot()).status

    async def async_get_climate_settings(self) -> LexusAUClimateSettings:
        """Fetch and parse the vehicle's saved remote-start climate settings."""
        payload = await self._async_api_request("GET", CLIMATE_SETTINGS_PATH, profile="route_no_brand")
        data = _payload_section(payload)
        if not any(key in data for key in ("temperature", "settingsOn", "acOperations")):
            raise LexusAUProtocolError("Climate settings response contains no settings")
        return LexusAUClimateSettings.from_payload(payload)

    async def async_set_climate_settings(self, settings: LexusAUClimateSettings) -> None:
        """Save climate settings and verify the API acknowledged the update."""
        response = await self._async_api_request(
            "PUT",
            CLIMATE_SETTINGS_PATH,
            profile="route",
            json_body=settings.raw,
        )
        status = response.get("status")
        messages = status.get("messages") if isinstance(status, dict) else None
        if not isinstance(messages, list) or not messages:
            raise LexusAUProtocolError("Climate settings PUT returned no acknowledgement messages")
        for message in messages:
            code = message.get("responseCode") if isinstance(message, dict) else None
            if not isinstance(code, str) or not code:
                raise LexusAUProtocolError("Climate settings PUT returned a malformed acknowledgement")
            if code != "ONE-RR-10000":
                raise LexusAURequestError(f"Climate settings PUT was rejected: {code}")

    async def async_refresh_remote_status(self) -> dict[str, Any]:
        """Request an immediate refresh of the vehicle's remote status."""
        return await self._async_api_request(
            "POST",
            REMOTE_REFRESH_PATH,
            profile="route",
            json_body={"autoFixPopup": False},
        )

    async def async_wake_vehicle(self) -> dict[str, Any]:
        """Send a wake request to the selected vehicle."""
        return await self._async_api_request(
            "POST",
            REMOTE_WAKE_PATH,
            profile="common",
        )

    async def async_lock_doors(self) -> dict[str, Any]:
        """Lock the selected vehicle's doors."""
        return await self.async_send_remote_command(COMMAND_DOOR_LOCK, auto_fix_popup=False)

    async def async_unlock_doors(self) -> dict[str, Any]:
        """Unlock the selected vehicle's doors."""
        return await self.async_send_remote_command(COMMAND_DOOR_UNLOCK, auto_fix_popup=False)

    async def async_start_engine(self) -> dict[str, Any]:
        """Start the selected vehicle's engine remotely."""
        return await self.async_send_remote_command(COMMAND_ENGINE_START, value=COMMAND_VALUE_ON)

    async def async_stop_engine(self) -> dict[str, Any]:
        """Stop the selected vehicle's engine remotely."""
        return await self.async_send_remote_command(COMMAND_ENGINE_STOP, value=COMMAND_VALUE_OFF)

    async def async_lock_boot(self) -> dict[str, Any]:
        """Lock the selected vehicle's boot."""
        return await self.async_send_remote_command(COMMAND_TRUNK_LOCK, value=COMMAND_VALUE_ON)

    async def async_unlock_boot(self) -> dict[str, Any]:
        """Unlock the selected vehicle's boot."""
        return await self.async_send_remote_command(COMMAND_TRUNK_UNLOCK, value=COMMAND_VALUE_OFF)

    async def async_hazard_on(self) -> dict[str, Any]:
        """Turn the selected vehicle's hazard lights on."""
        return await self.async_send_remote_command(COMMAND_HAZARD_ON, value=COMMAND_VALUE_ON)

    async def async_hazard_off(self) -> dict[str, Any]:
        """Turn the selected vehicle's hazard lights off."""
        return await self.async_send_remote_command(COMMAND_HAZARD_OFF, value=COMMAND_VALUE_OFF)

    async def async_flash_hazards(self) -> dict[str, Any]:
        """Flash the hazard lights briefly, then turn them off."""
        return await self._async_momentary_command_sequence(COMMAND_HAZARD_ON, COMMAND_HAZARD_OFF, _HAZARD_FLASH_DURATION_SECONDS)

    async def async_flash_headlights(self) -> dict[str, Any]:
        """Flash the headlights briefly, then turn them off."""
        return await self._async_momentary_command_sequence(COMMAND_HEADLIGHT_ON, COMMAND_HEADLIGHT_OFF, _HEADLIGHT_FLASH_DURATION_SECONDS)

    async def async_sound_horn(self) -> dict[str, Any]:
        """Sound the selected vehicle's horn."""
        return await self.async_send_remote_command(COMMAND_SOUND_HORN)

    async def async_buzzer_warning(self) -> dict[str, Any]:
        """Trigger the selected vehicle's buzzer warning."""
        return await self.async_send_remote_command(COMMAND_BUZZER_WARNING)

    async def _async_momentary_command_sequence(self, on_command: str, off_command: str, duration: float) -> dict[str, Any]:
        on_response = await self.async_send_remote_command(on_command)
        await asyncio.sleep(duration)
        off_response = await self.async_send_remote_command(off_command)
        return {"on": on_response, "off": off_response}

    async def async_send_remote_command(
        self,
        command: str,
        *,
        value: int | None = None,
        auto_fix_popup: bool | None = None,
    ) -> dict[str, Any]:
        """Send a remote command with optional value and popup handling."""
        body: dict[str, Any] = {}
        if auto_fix_popup is not None:
            body["autoFixPopup"] = auto_fix_popup
        body["command"] = command
        if value is not None:
            body["value"] = value
        return await self._async_api_request("POST", REMOTE_COMMAND_PATH, profile="route", json_body=body)

    async def async_login(
        self,
        *,
        force: bool = False,
        stale_token: LexusAUToken | None = None,
    ) -> None:
        """Authenticate or refresh tokens when the current token needs renewal."""
        async with self._login_lock:
            await self._async_login_locked(force=force, stale_token=stale_token)

    async def _async_login_locked(
        self,
        *,
        force: bool,
        stale_token: LexusAUToken | None,
    ) -> None:
        if force and stale_token is not None and self._token is not stale_token:
            return
        if not force and self._token and not self._token.should_refresh:
            return
        if self._token and self._token.refresh_token:
            try:
                await self._async_refresh_tokens(self._token.refresh_token)
                return
            except LexusAUAuthError as err:
                if not self._allow_full_login:
                    raise
                LOGGER.debug("Refresh-token login failed; using full authentication: %s", err)
        if not self._allow_full_login:
            raise LexusAUAuthError("Stored authentication cannot be refreshed")
        await self._async_full_login()

    async def _async_full_login(self) -> None:
        raise NotImplementedError

    async def _async_refresh_tokens(self, refresh_token: str) -> None:
        body = urlencode(
            {
                "client_id": CLIENT_ID,
                "redirect_uri": REDIRECT_URI,
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            }
        )
        response = await self._http.post(
            f"{self._brand_profile.auth_base_url}{ACCESS_TOKEN_PATH}",
            headers=self._auth_headers("application/x-www-form-urlencoded"),
            content=body,
        )
        if response.status_code != httpx.codes.OK:
            raise LexusAUAuthError(f"Refresh-token exchange failed with HTTP {response.status_code}")
        data = response.json()
        access_token = data.get("access_token")
        id_token = data.get("id_token", self._token.id_token if self._token else "")
        if not access_token or not id_token:
            raise LexusAUProtocolError("Refresh-token exchange returned incomplete data")
        self._token = LexusAUToken(
            access_token=access_token,
            id_token=id_token,
            refresh_token=data.get("refresh_token", refresh_token),
            subject=_decode_jwt_claim(access_token, "sub"),
            expires_at=datetime.now(UTC) + timedelta(seconds=int(data.get("expires_in", 3600))),
        )
        if self._token_refresh_callback is not None:
            self._token_refresh_callback(self._token)

    async def _async_password_check(self, access_token: str) -> None:
        response = await self._http.post(
            f"{self._brand_profile.openidm_base_url}{PASSWORD_CHECK_PATH}",
            headers={
                "Authorization": access_token,
                "X-Openidm-Password": "anonymous",
                "X-Openidm-Username": "anonymous",
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT,
            },
            content=b"",
        )
        if response.status_code != httpx.codes.OK:
            raise LexusAUAuthError(f"Password service check failed with HTTP {response.status_code}")

    async def _async_api_request(
        self,
        method: str,
        path: str,
        *,
        profile: HeaderProfile,
        json_body: dict[str, Any] | None = None,
        retry_on_auth_failure: bool = True,
    ) -> dict[str, Any]:
        await self.async_login()
        token_used = self._require_token()
        response = await self._http.request(
            method,
            f"{API_BASE_URL}{path}",
            headers=self._api_headers(profile),
            json=json_body,
        )
        if response.status_code == httpx.codes.UNAUTHORIZED and retry_on_auth_failure:
            await self.async_login(force=True, stale_token=token_used)
            return await self._async_api_request(method, path, profile=profile, json_body=json_body, retry_on_auth_failure=False)
        if response.status_code >= 400:
            raise LexusAURequestError(
                f"AU API request failed: {method} {path} -> {response.status_code}",
                status_code=response.status_code,
            )
        if not response.content:
            return {}
        payload = response.json()
        if not isinstance(payload, dict):
            raise LexusAUProtocolError(f"Expected an object response from {path}")
        LOGGER.debug("AU API %s %s response: %s", method, path, redact_mapping(payload))
        return payload

    def _api_headers(self, profile: HeaderProfile) -> dict[str, str]:
        token = self._require_token()
        headers = {
            "Authorization": f"Bearer {token.access_token}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            "X-API-KEY": X_API_KEY,
            "X-APPBRAND": self._brand_profile.app_brand_header,
            "X-APPVERSION": APP_VERSION,
            "X-CHANNEL": CHANNEL,
            "X-CORRELATIONID": str(uuid4()),
            "X-DEVICE-TIMEZONE": DEVICE_TIMEZONE,
            "X-GUID": token.subject,
            "X-LOCALE": LOCALE,
            "X-OSNAME": OS_NAME,
            "X-OSVERSION": OS_VERSION,
        }
        if profile == "account":
            headers |= {"GUID": token.subject, "X-BRAND": self._brand_profile.brand_header}
        elif profile in {"route", "route_no_brand", "realtime"}:
            headers |= {"VIN": self._require_vin(), "X-GENERATION": self._generation()}
            if profile in {"route", "realtime"}:
                headers["X-BRAND"] = self._brand_profile.brand_header
            if profile == "realtime":
                headers["device-id"] = self._device_id
                headers["X-CORRELATION-ID"] = str(uuid4())
        elif profile == "regional":
            headers |= {
                "VIN": self._require_vin(),
                "GENERATION": self._generation(),
                "X-REGION": self._region(),
                "X-BRAND": self._brand_profile.brand_header,
            }
        elif profile == "tire_pressure":
            headers |= {
                "VIN": self._require_vin(),
                "GENERATION": self._generation(),
                "X-BRAND": self._brand_profile.brand_header,
            }
        elif profile == "vehicle_alerts":
            headers |= {
                "VIN": self._require_vin(),
                "X-REGION": self._region(),
                "X-BRAND": self._brand_profile.brand_header,
                "include-renewal": "false",
            }
        return headers

    def _require_selected_vehicle(self) -> LexusAUVehicleOverview:
        if self._vehicle_overview is None or self._vin is None:
            raise LexusAUProtocolError("No Lexus vehicle has been selected")
        return self._vehicle_overview

    def _require_vin(self) -> str:
        if self._vin is None:
            raise LexusAUProtocolError("No Lexus vehicle has been selected")
        return self._vin

    def _generation(self) -> str:
        vehicle = self._require_selected_vehicle()
        if not vehicle.generation:
            raise LexusAUProtocolError("Vehicle generation is unavailable")
        return vehicle.generation

    def _region(self) -> str:
        return self._require_selected_vehicle().region or "AU"

    def _require_token(self) -> LexusAUToken:
        if self._token is None:
            raise LexusAUAuthError("No Lexus AU access token is available")
        return self._token

    def _auth_headers(self, content_type: str) -> dict[str, str]:
        return {
            "Authorization": TOKEN_BASIC_AUTH,
            "Content-Type": content_type,
            "User-Agent": USER_AGENT,
        }


def generate_device_id() -> str:
    return secrets.token_hex(32)


def _generate_pkce_code_verifier(length: int = 128) -> str:
    return "".join(secrets.choice(_PKCE_CHARSET) for _ in range(length))


def _generate_pkce_code_challenge(code_verifier: str) -> str:
    digest = hashlib.sha256(code_verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def _decode_jwt_claim(token: str, claim: str) -> str:
    try:
        _, payload_segment, _ = token.split(".", 2)
        padding = "=" * (-len(payload_segment) % 4)
        value = json.loads(base64.urlsafe_b64decode(payload_segment + padding))[claim]
    except (KeyError, ValueError, json.JSONDecodeError) as err:
        raise LexusAUProtocolError(f"JWT token is missing claim: {claim}") from err
    if not isinstance(value, str):
        raise LexusAUProtocolError(f"JWT claim {claim} is not a string")
    return value


def _expect_json_response(response: httpx.Response, step_name: str) -> dict[str, Any]:
    if response.status_code >= 400:
        raise LexusAUAuthError(f"{step_name} failed with HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError as err:
        raise LexusAUProtocolError(f"{step_name} did not return JSON") from err
    if not isinstance(payload, dict):
        raise LexusAUProtocolError(f"{step_name} returned a non-object response")
    return payload


def _payload_section(payload: dict[str, Any]) -> dict[str, Any]:
    nested = payload.get("payload")
    return nested if isinstance(nested, dict) else payload


_ELECTRIC_STATUS_FIELDS = {
    "plugstatus",
    "pluginhistory",
    "connectorstatus",
    "remainingchargetime",
    "chargeremainingamount",
    "evtravelabledistance",
    "evdistance",
    "evdistanceac",
}


def _negative_electric_status_fields(value: Any) -> set[str]:
    negative_fields: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (int, float)) and not isinstance(item, bool) and item < 0 and key.casefold() in _ELECTRIC_STATUS_FIELDS:
                negative_fields.add(key)
            negative_fields.update(_negative_electric_status_fields(item))
    elif isinstance(value, list):
        for item in value:
            negative_fields.update(_negative_electric_status_fields(item))
    return negative_fields


def _toyota_graphql_telemetry(vehicle_status: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    timestamp = vehicle_status.get("lastUpdateDateTime")
    if isinstance(timestamp, str):
        payload["lastTimestamp"] = timestamp

    location = vehicle_status.get("location")
    if isinstance(location, dict):
        payload["location"] = location

    telemetry = vehicle_status.get("telemetry")
    if isinstance(telemetry, dict):
        for source, target in (
            ("odo", "odo"),
            ("fugage", "fugage"),
            ("range", "distanceToEmpty"),
        ):
            value = telemetry.get(source)
            if isinstance(value, dict):
                payload[target] = value

    trip_details = vehicle_status.get("tripdetails")
    if isinstance(trip_details, dict):
        for trip in ("tripA", "tripB"):
            value = trip_details.get(trip)
            if isinstance(value, dict):
                payload[trip] = value

    vehicle_state = vehicle_status.get("vehicleState")
    if isinstance(vehicle_state, dict):
        categories = (
            ("doors", "driverSide", "Driver Side", "Door"),
            ("doors", "passengerSide", "Passenger Side", "Door"),
            ("doors", "rearDriverSide", "Driver Side", "Rear Door"),
            ("doors", "rearPassengerSide", "Passenger Side", "Rear Door"),
            ("windows", "driverSide", "Driver Side", "Window"),
            ("windows", "passengerSide", "Passenger Side", "Window"),
            ("windows", "rearDriverSide", "Driver Side", "Rear Window"),
            ("windows", "rearPassengerSide", "Passenger Side", "Rear Window"),
        )
        door_payload: list[dict[str, Any]] = []
        for source, position, category, section in categories:
            groups = vehicle_state.get(source)
            item = groups.get(position) if isinstance(groups, dict) else None
            values = _graphql_vehicle_state_values(item)
            if values:
                door_payload.append(
                    {"category": category, "sections": [{"section": section, "values": values}]}
                )

        for source in ("hatch", "trunk", "tailgate"):
            values = _graphql_vehicle_state_values(vehicle_state.get(source))
            if values:
                door_payload.append(
                    {"category": "Other", "sections": [{"section": "Hatch", "values": values}]}
                )
                break
        for source, section in (("hood", "Bonnet"), ("moonroof", "Moonroof")):
            values = _graphql_vehicle_state_values(vehicle_state.get(source))
            if values:
                door_payload.append(
                    {"category": "Other", "sections": [{"section": section, "values": values}]}
                )
        if door_payload:
            payload["graphqlVehicleState"] = door_payload

        engine = vehicle_state.get("engine")
        if isinstance(engine, dict):
            engine_values = dict(engine)
            running = engine.get("running")
            if isinstance(running, bool):
                engine_values["status"] = "1" if running else "0"
            if engine_values.get("status") is not None:
                engine_values["vin"] = vehicle_status.get("vin")
                payload["engine"] = engine_values

    tires = vehicle_state.get("tires") if isinstance(vehicle_state, dict) else None
    if isinstance(tires, dict):
        for source, target in (
            ("frontLeft", "flTirePressure"),
            ("frontRight", "frTirePressure"),
            ("rearLeft", "rlTirePressure"),
            ("rearRight", "rrTirePressure"),
            ("spare", "spareTirePressure"),
        ):
            tire = tires.get(source)
            if not isinstance(tire, dict):
                continue
            for source_unit, unit in (("kpa", "kPa"), ("psi", "psi"), ("bar", "bar")):
                value = tire.get(source_unit)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    payload[target] = {"value": value, "unit": unit}
                    break
        tire_timestamp = tires.get("lastUpdateDateTime")
        if isinstance(tire_timestamp, str):
            payload["tirePressureTimestamp"] = tire_timestamp

    electric = vehicle_status.get("electric")
    battery = electric.get("battery") if isinstance(electric, dict) else None
    if isinstance(battery, dict):
        for source in ("chargeRemainingAmount", "stateOfChargeDisplay", "plugInEnergy"):
            value = battery.get(source)
            if (
                isinstance(value, dict)
                and isinstance(value.get("value"), (int, float))
                and not isinstance(value.get("value"), bool)
            ):
                payload["chargeRemainingAmount"] = value
                break
        for source, target in (
            ("travelableDistance", "evTravelableDistance"),
            ("travelableDistanceAC", "evDistanceAC"),
        ):
            value = battery.get(source)
            if isinstance(value, dict):
                payload[target] = value
                if source == "travelableDistance":
                    unit = value.get("unit")
                    if isinstance(unit, str):
                        payload["evDistanceUnit"] = unit

    charging = electric.get("charging") if isinstance(electric, dict) else None
    if isinstance(charging, dict):
        remaining_time = charging.get("remainingChargeTime")
        if isinstance(remaining_time, dict):
            payload["remainingChargeTime"] = remaining_time
        connector = charging.get("connector")
        if isinstance(connector, dict):
            plug_status = connector.get("plugStatus")
            if isinstance(plug_status, int) and not isinstance(plug_status, bool):
                payload["plugStatus"] = plug_status
            elif plug_status == "VehicleStop":
                payload["plugStatus"] = 12

            connector_status = connector.get("status")
            if isinstance(connector_status, int) and not isinstance(connector_status, bool):
                payload["connectorStatus"] = connector_status
            elif connector_status == "NotConnected":
                payload["connectorStatus"] = 2

    return {"payload": payload}


def _graphql_vehicle_state_values(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, dict):
        return []
    values = []
    for key in ("position", "lock"):
        state = value.get(key)
        status = state.get("status") if isinstance(state, dict) else None
        if isinstance(status, str) and status:
            values.append({"value": status})
    return values


def _merge_payload_sections(primary: dict[str, Any], secondary: dict[str, Any]) -> dict[str, Any]:
    merged = dict(primary)
    merged_payload = dict(_payload_section(primary))
    secondary_payload = _payload_section(secondary)
    for key, value in secondary_payload.items():
        if key not in merged_payload:
            merged_payload[key] = value
        elif isinstance(value, dict) and isinstance(merged_payload[key], dict):
            merged_payload[key] = {**merged_payload[key], **value}
    merged["payload"] = merged_payload
    return merged
