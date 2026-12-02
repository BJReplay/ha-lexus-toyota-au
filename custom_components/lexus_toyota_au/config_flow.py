"""Config flow for Lexus Connected AU."""

from __future__ import annotations

import logging
from typing import Any

import httpx2 as httpx  # type: ignore
import voluptuous as vol  # type: ignore
from homeassistant import config_entries  # type: ignore
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD  # type: ignore

from .api.auth import LexusAUClient
from .api.brands import BRAND_PROFILES, DEFAULT_BRAND, get_brand_profile
from .api.client import generate_device_id
from .api.exceptions import (
    LexusAUAuthError,
    LexusAUInvalidOTPError,
    LexusAUOTPRequired,
    LexusAURequestError,
)
from .api.models import LexusAUVehicleOverview
from .const import (
    CONF_BRAND,
    CONF_DEVICE_ID,
    CONF_REFRESH_INTERVAL_SECONDS,
    CONF_TOKEN,
    CONF_VIN,
    DEFAULT_REFRESH_INTERVAL_SECONDS,
    DOMAIN,
    MIN_REFRESH_INTERVAL_SECONDS,
)
from .token_storage import export_token

LOGGER = logging.getLogger(__name__)
CONF_OTP = "otp"


class LexusAUConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):  # type: ignore
    """Configure an account, discover its vehicles, then bind one vehicle."""

    VERSION = 4

    def __init__(self) -> None:
        self._reauth_entry: config_entries.ConfigEntry | None = None
        self._default_email = ""
        self._default_brand = DEFAULT_BRAND
        self._auth_client: LexusAUClient | None = None
        self._pending_data: dict[str, Any] | None = None
        self._vehicles: dict[str, LexusAUVehicleOverview] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> Any:
        errors: dict[str, str] = {}
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip().lower()
            brand = (
                self._reauth_entry.data.get(CONF_BRAND, DEFAULT_BRAND)
                if self._reauth_entry
                else user_input[CONF_BRAND]
            )
            get_brand_profile(brand)
            device_id = self._reauth_entry.data.get(CONF_DEVICE_ID, generate_device_id()) if self._reauth_entry else generate_device_id()
            self._pending_data = {
                CONF_BRAND: brand,
                CONF_EMAIL: email,
                CONF_PASSWORD: user_input[CONF_PASSWORD],
                CONF_DEVICE_ID: device_id,
            }
            self._auth_client = LexusAUClient(
                username=email,
                password=user_input[CONF_PASSWORD],
                device_id=device_id,
                brand=brand,
            )
            try:
                vehicles = await self._auth_client.async_get_vehicles()
            except LexusAUOTPRequired:
                return await self.async_step_otp()
            except LexusAUAuthError:
                errors["base"] = "invalid_auth"
            except (LexusAURequestError, httpx.HTTPError):
                errors["base"] = "cannot_connect"
            except Exception:
                LOGGER.exception("Unexpected Lexus AU config-flow failure")
                errors["base"] = "unknown"
            else:
                return await self._async_handle_vehicles(vehicles)
            await self._async_close_auth_client()

        return self._show_user_form(errors)

    def _show_user_form(self, errors: dict[str, str]) -> Any:
        fields = {}
        if not self._reauth_entry:
            fields[vol.Required(CONF_BRAND, default=self._default_brand)] = vol.In(
                {key: profile.name for key, profile in BRAND_PROFILES.items()}
            )
        fields[vol.Required(CONF_EMAIL, default=self._default_email)] = str
        fields[vol.Required(CONF_PASSWORD)] = str
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(fields),
            errors=errors,
        )

    async def async_step_otp(self, user_input: dict[str, Any] | None = None) -> Any:
        errors: dict[str, str] = {}
        if self._auth_client is None or self._pending_data is None:
            return self.async_abort(reason="otp_session_expired")
        if user_input is not None:
            try:
                result = await self._auth_client.async_submit_otp(user_input[CONF_OTP])
                vehicles = result if isinstance(result, list) else await self._auth_client.async_get_vehicles()
            except (LexusAUOTPRequired, LexusAUInvalidOTPError):
                errors["base"] = "invalid_otp"
            except LexusAUAuthError:
                errors["base"] = "invalid_auth"
            except (LexusAURequestError, httpx.HTTPError):
                errors["base"] = "cannot_connect"
            except Exception:
                LOGGER.exception("Unexpected Lexus AU OTP-flow failure")
                errors["base"] = "unknown"
            else:
                return await self._async_handle_vehicles(vehicles)
        return self.async_show_form(
            step_id="otp",
            data_schema=vol.Schema({vol.Required(CONF_OTP): str}),
            errors=errors,
        )

    async def _async_handle_vehicles(self, vehicles: list[LexusAUVehicleOverview]) -> Any:
        if not vehicles:
            await self._async_close_auth_client()
            return self.async_abort(reason="no_vehicles")

        self._vehicles = {vehicle.vin: vehicle for vehicle in vehicles}
        existing_vin = self._reauth_entry.data.get(CONF_VIN) if self._reauth_entry else None
        if isinstance(existing_vin, str) and existing_vin.upper() in self._vehicles:
            return await self._async_select_and_finish(existing_vin.upper())
        if len(vehicles) == 1:
            return await self._async_select_and_finish(vehicles[0].vin)
        return await self.async_step_vehicle()

    async def async_step_vehicle(self, user_input: dict[str, Any] | None = None) -> Any:
        """Let the user choose when the account has more than one vehicle."""
        if self._auth_client is None or self._pending_data is None or not self._vehicles:
            return self.async_abort(reason="vehicle_selection_expired")
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                return await self._async_select_and_finish(user_input[CONF_VIN])
            except (LexusAURequestError, httpx.HTTPError):
                errors["base"] = "cannot_connect"
            except Exception:
                LOGGER.exception("Unexpected Lexus AU vehicle-selection failure")
                errors["base"] = "unknown"
        choices = {vin: vehicle.selection_label for vin, vehicle in self._vehicles.items()}
        return self.async_show_form(
            step_id="vehicle",
            data_schema=vol.Schema({vol.Required(CONF_VIN): vol.In(choices)}),
            errors=errors,
        )

    async def _async_select_and_finish(self, vin: str) -> Any:
        assert self._auth_client is not None
        vehicle = self._vehicles[vin]
        self._auth_client.select_vehicle(vehicle)
        await self._auth_client.async_test_selected_vehicle()
        assert self._pending_data is not None
        self._pending_data[CONF_VIN] = vehicle.vin
        return await self._async_finish_authentication(vehicle)

    async def _async_finish_authentication(self, vehicle: LexusAUVehicleOverview) -> Any:
        assert self._pending_data is not None
        assert self._auth_client is not None
        data = self._pending_data
        data[CONF_TOKEN] = export_token(self._auth_client)
        unique_id = f"{data[CONF_BRAND]}::{data[CONF_EMAIL]}::{data[CONF_VIN]}"
        await self.async_set_unique_id(unique_id)
        await self._async_close_auth_client()
        if not self._reauth_entry:
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=vehicle.selection_label,
                data=data,
                options={CONF_REFRESH_INTERVAL_SECONDS: DEFAULT_REFRESH_INTERVAL_SECONDS},
            )
        clean = {**self._reauth_entry.data, **data}
        clean.pop("lexus_api_key", None)
        clean.pop("lexus_x_api_key", None)
        self.hass.config_entries.async_update_entry(
            self._reauth_entry,
            data=clean,
            unique_id=unique_id,
            title=vehicle.selection_label,
        )
        await self.hass.config_entries.async_reload(self._reauth_entry.entry_id)
        return self.async_abort(reason="reauth_successful")

    async def _async_close_auth_client(self) -> None:
        if self._auth_client is not None:
            await self._auth_client.async_close()
            self._auth_client = None

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> Any:
        self._reauth_entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        self._default_email = entry_data[CONF_EMAIL]
        self._default_brand = entry_data.get(CONF_BRAND, DEFAULT_BRAND)
        password = entry_data.get(CONF_PASSWORD)
        if not isinstance(password, str) or not password:
            return await self.async_step_user()

        brand = entry_data.get(CONF_BRAND, DEFAULT_BRAND)
        device_id = entry_data.get(CONF_DEVICE_ID) or generate_device_id()
        self._pending_data = {
            CONF_BRAND: brand,
            CONF_EMAIL: self._default_email,
            CONF_PASSWORD: password,
            CONF_DEVICE_ID: device_id,
        }
        self._auth_client = LexusAUClient(
            username=self._default_email,
            password=password,
            device_id=device_id,
            brand=brand,
        )
        try:
            vehicles = await self._auth_client.async_get_vehicles()
            return await self._async_handle_vehicles(vehicles)
        except LexusAUOTPRequired:
            return await self.async_step_otp()
        except LexusAUAuthError:
            await self._async_close_auth_client()
            return self._show_user_form({"base": "invalid_auth"})
        except (LexusAURequestError, httpx.HTTPError):
            await self._async_close_auth_client()
            return self._show_user_form({"base": "cannot_connect"})
        except Exception:
            LOGGER.exception("Unexpected Lexus AU reauthentication failure")
            await self._async_close_auth_client()
            return self._show_user_form({"base": "unknown"})

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> LexusAUOptionsFlow:
        return LexusAUOptionsFlow(config_entry)


class LexusAUOptionsFlow(config_entries.OptionsFlow):
    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._config_entry = config_entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> Any:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_REFRESH_INTERVAL_SECONDS,
                    default=self._config_entry.options.get(
                        CONF_REFRESH_INTERVAL_SECONDS,
                        DEFAULT_REFRESH_INTERVAL_SECONDS,
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=MIN_REFRESH_INTERVAL_SECONDS))
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
