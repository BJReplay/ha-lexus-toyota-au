"""Config flow for Lexus Connected AU."""

from __future__ import annotations

import logging
from typing import Any

import httpx
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD

from .api import (
    LexusAUAuthError,
    LexusAUClient,
    LexusAUInvalidOTPError,
    LexusAUOTPRequired,
    LexusAURequestError,
)
from .api.client import generate_device_id
from .const import (
    CONF_DEVICE_ID,
    CONF_LEXUS_API_KEY,
    CONF_LEXUS_X_API_KEY,
    CONF_REFRESH_INTERVAL_SECONDS,
    CONF_VIN,
    DEFAULT_REFRESH_INTERVAL_SECONDS,
    DOMAIN,
    MIN_REFRESH_INTERVAL_SECONDS,
)

LOGGER = logging.getLogger(__name__)
CONF_OTP = "otp"


class LexusAUConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a Lexus Connected AU config flow."""

    VERSION = 1

    def __init__(self) -> None:
        self._reauth_entry: config_entries.ConfigEntry | None = None
        self._default_email = ""
        self._default_api_key = ""
        self._default_vin = ""
        self._default_x_api_key = ""
        self._auth_client: LexusAUClient | None = None
        self._pending_data: dict[str, Any] | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> Any:
        """Collect account details and begin authentication."""
        errors: dict[str, str] = {}

        if user_input is not None:
            normalized_email = user_input[CONF_EMAIL].strip().lower()
            normalized_vin = user_input[CONF_VIN].strip().upper()
            device_id = (
                self._reauth_entry.data.get(CONF_DEVICE_ID, generate_device_id())
                if self._reauth_entry
                else generate_device_id()
            )
            self._pending_data = {
                CONF_EMAIL: normalized_email,
                CONF_PASSWORD: user_input[CONF_PASSWORD],
                CONF_VIN: normalized_vin,
                CONF_DEVICE_ID: device_id,
                CONF_LEXUS_API_KEY: user_input[CONF_LEXUS_API_KEY].strip(),
                CONF_LEXUS_X_API_KEY: user_input[CONF_LEXUS_X_API_KEY].strip(),
            }
            self._auth_client = LexusAUClient(
                username=normalized_email,
                password=user_input[CONF_PASSWORD],
                vin=normalized_vin,
                device_id=device_id,
                api_key=self._pending_data[CONF_LEXUS_API_KEY],
                x_api_key=self._pending_data[CONF_LEXUS_X_API_KEY],
            )
            try:
                await self._auth_client.async_test_connection()
            except LexusAUOTPRequired:
                return await self.async_step_otp()
            except LexusAUAuthError:
                errors["base"] = "invalid_auth"
            except (LexusAURequestError, httpx.HTTPError):
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                LOGGER.exception("Unexpected Lexus AU config-flow failure")
                errors["base"] = "unknown"
            else:
                return await self._async_finish_authentication()

            await self._async_close_auth_client()

        schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL, default=self._default_email): str,
                vol.Required(CONF_PASSWORD): str,
                vol.Required(CONF_VIN, default=self._default_vin): str,
                vol.Required(CONF_LEXUS_API_KEY, default=self._default_api_key): str,
                vol.Required(CONF_LEXUS_X_API_KEY, default=self._default_x_api_key): str,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_otp(self, user_input: dict[str, Any] | None = None) -> Any:
        """Resume a ForgeRock authentication transaction with an OTP."""
        errors: dict[str, str] = {}
        if self._auth_client is None or self._pending_data is None:
            return self.async_abort(reason="otp_session_expired")

        if user_input is not None:
            try:
                await self._auth_client.async_submit_otp(user_input[CONF_OTP])
            except LexusAUOTPRequired:
                errors["base"] = "invalid_otp"
            except LexusAUInvalidOTPError:
                errors["base"] = "invalid_otp"
            except LexusAUAuthError:
                errors["base"] = "invalid_auth"
            except (LexusAURequestError, httpx.HTTPError):
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001
                LOGGER.exception("Unexpected Lexus AU OTP-flow failure")
                errors["base"] = "unknown"
            else:
                return await self._async_finish_authentication()

        return self.async_show_form(
            step_id="otp",
            data_schema=vol.Schema({vol.Required(CONF_OTP): str}),
            errors=errors,
        )

    async def _async_finish_authentication(self) -> Any:
        """Create or update the entry after authentication completes."""
        assert self._pending_data is not None
        data = self._pending_data
        unique_id = f"{data[CONF_EMAIL]}::{data[CONF_VIN]}"
        await self.async_set_unique_id(unique_id)
        await self._async_close_auth_client()

        if not self._reauth_entry:
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=f"Lexus {data[CONF_VIN][-6:]}",
                data=data,
                options={CONF_REFRESH_INTERVAL_SECONDS: DEFAULT_REFRESH_INTERVAL_SECONDS},
            )

        self.hass.config_entries.async_update_entry(
            self._reauth_entry,
            data={**self._reauth_entry.data, **data},
            unique_id=unique_id,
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
        self._default_api_key = entry_data.get(CONF_LEXUS_API_KEY, "")
        self._default_vin = entry_data[CONF_VIN]
        self._default_x_api_key = entry_data.get(CONF_LEXUS_X_API_KEY, "")
        return await self.async_step_user()

    @staticmethod
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> "LexusAUOptionsFlow":
        return LexusAUOptionsFlow(config_entry)


class LexusAUOptionsFlow(config_entries.OptionsFlow):
    """Options flow for Lexus Connected AU."""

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
                        CONF_REFRESH_INTERVAL_SECONDS, DEFAULT_REFRESH_INTERVAL_SECONDS
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=MIN_REFRESH_INTERVAL_SECONDS)),
                vol.Required(
                    CONF_LEXUS_API_KEY,
                    default=self._config_entry.options.get(
                        CONF_LEXUS_API_KEY,
                        self._config_entry.data.get(CONF_LEXUS_API_KEY, ""),
                    ),
                ): str,
                vol.Required(
                    CONF_LEXUS_X_API_KEY,
                    default=self._config_entry.options.get(
                        CONF_LEXUS_X_API_KEY,
                        self._config_entry.data.get(CONF_LEXUS_X_API_KEY, ""),
                    ),
                ): str,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
