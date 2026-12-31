"""Config flow for Lexus Connected AU."""

from __future__ import annotations

import logging
from typing import Any

import httpx2 as httpx  # type: ignore
from homeassistant import config_entries  # type: ignore
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD  # type: ignore
from homeassistant.helpers.httpx_client import create_async_httpx_client  # type: ignore
from homeassistant.helpers.selector import (  # type: ignore
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from probatio import All, Coerce, In, Optional, Range, Required, Schema  # type: ignore

from .api.auth import LexusAUClient
from .api.brands import BRAND_PROFILES, DEFAULT_BRAND, get_brand_profile
from .api.client import generate_device_id
from .api.exceptions import (
    LexusAUAuthError,
    LexusAUInvalidOTPError,
    LexusAUOTPChannelRequired,
    LexusAUOTPRequired,
    LexusAUProtocolError,
    LexusAURequestError,
)
from .api.models import LexusAUVehicleOverview
from .const import (
    CONF_BRAND,
    CONF_DEVICE_ID,
    CONF_OTP_CHANNEL,
    CONF_REFRESH_INTERVAL_SECONDS,
    CONF_TOKEN,
    CONF_VIN,
    DEFAULT_OTP_CHANNEL,
    DEFAULT_REFRESH_INTERVAL_SECONDS,
    DOMAIN,
    MIN_REFRESH_INTERVAL_SECONDS,
)
from .token_storage import export_token

LOGGER = logging.getLogger(__name__)
CONF_OTP = "otp"
CONF_OTP_ACTION = "otp_action"
OTP_ACTION_SUBMIT = "submit"
OTP_ACTION_NEW_CODE = "new_code"
OTP_ACTION_CANCEL = "cancel"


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
        self._otp_channel_choices: tuple[str, ...] = ()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> Any:
        """Collect account credentials and begin authentication."""
        errors: dict[str, str] = {}
        if user_input is not None:
            email = user_input[CONF_EMAIL].strip().lower()
            brand = self._reauth_entry.data.get(CONF_BRAND, DEFAULT_BRAND) if self._reauth_entry else user_input[CONF_BRAND]
            get_brand_profile(brand)
            device_id = self._reauth_entry.data.get(CONF_DEVICE_ID, generate_device_id()) if self._reauth_entry else generate_device_id()
            self._pending_data = {
                CONF_BRAND: brand,
                CONF_EMAIL: email,
                CONF_PASSWORD: user_input[CONF_PASSWORD],
                CONF_DEVICE_ID: device_id,
            }
            if self._reauth_entry:
                self._pending_data[CONF_OTP_CHANNEL] = self._reauth_entry.data.get(CONF_OTP_CHANNEL, DEFAULT_OTP_CHANNEL)
            self._auth_client = LexusAUClient(
                username=email,
                password=user_input[CONF_PASSWORD],
                device_id=device_id,
                brand=brand,
                http_client=create_async_httpx_client(
                    self.hass,
                    follow_redirects=False,
                    timeout=30.0,
                ),
            )
            try:
                vehicles = await self._auth_client.async_get_vehicles()
            except LexusAUOTPChannelRequired as err:
                self._otp_channel_choices = err.choices
                return await self.async_step_otp_channel()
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
            self._clear_auth_client()

        return self._show_user_form(errors)

    def _show_user_form(self, errors: dict[str, str]) -> Any:
        fields = {}
        if not self._reauth_entry:
            fields[Required(CONF_BRAND, default=self._default_brand)] = In({key: profile.name for key, profile in BRAND_PROFILES.items()})
        fields[Required(CONF_EMAIL, default=self._default_email)] = str
        fields[Required(CONF_PASSWORD)] = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
        return self.async_show_form(
            step_id="user",
            data_schema=Schema(fields),
            errors=errors,
        )

    async def async_step_otp(self, user_input: dict[str, Any] | None = None) -> Any:
        """Submit an authentication code or handle code resend and cancellation."""
        errors: dict[str, str] = {}
        if self._auth_client is None or self._pending_data is None:
            return self.async_abort(reason="otp_session_expired")
        if user_input is not None:
            action = user_input.get(CONF_OTP_ACTION, OTP_ACTION_SUBMIT)
            if action == OTP_ACTION_CANCEL:
                self._clear_auth_client()
                return self.async_abort(reason="authentication_cancelled")
            if action == OTP_ACTION_NEW_CODE:
                return await self._async_restart_authentication()
            if not (otp := user_input.get(CONF_OTP, "").strip()):
                errors["base"] = "invalid_otp"
            else:
                otp_succeeded = False
                try:
                    result = await self._auth_client.async_submit_otp(otp)
                    otp_succeeded = True
                    vehicles = result if isinstance(result, list) else await self._auth_client.async_get_vehicles()
                except LexusAUOTPChannelRequired as err:
                    self._otp_channel_choices = err.choices
                    return await self.async_step_otp_channel()
                except LexusAUOTPRequired:
                    if otp_succeeded:
                        return await self.async_step_otp()
                    errors["base"] = "invalid_otp"
                except LexusAUInvalidOTPError:
                    errors["base"] = "invalid_otp"
                except LexusAUAuthError:
                    if otp_succeeded:
                        self._clear_auth_client()
                        return self._show_user_form({"base": "invalid_auth"})
                    errors["base"] = "invalid_auth"
                except (LexusAURequestError, httpx.HTTPError):
                    if otp_succeeded:
                        self._clear_auth_client()
                        return self._show_user_form({"base": "cannot_connect"})
                    errors["base"] = "cannot_connect"
                except Exception:
                    LOGGER.exception("Unexpected Lexus AU OTP-flow failure")
                    if otp_succeeded:
                        self._clear_auth_client()
                        return self._show_user_form({"base": "unknown"})
                    errors["base"] = "unknown"
                else:
                    return await self._async_handle_vehicles(vehicles)
        return self.async_show_form(
            step_id="otp",
            data_schema=Schema(
                {
                    Optional(CONF_OTP): str,
                    Required(CONF_OTP_ACTION, default=OTP_ACTION_SUBMIT): In(
                        {
                            OTP_ACTION_SUBMIT: "Submit code",
                            OTP_ACTION_NEW_CODE: "Request a new code",
                            OTP_ACTION_CANCEL: "Cancel authentication",
                        }
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_otp_channel(self, user_input: dict[str, Any] | None = None) -> Any:
        """Choose the delivery channel for a one-time authentication code."""
        errors: dict[str, str] = {}
        if self._auth_client is None or self._pending_data is None or not self._otp_channel_choices:
            return self.async_abort(reason="otp_session_expired")
        if user_input is not None:
            action = user_input.get(CONF_OTP_ACTION, "continue")
            if action == OTP_ACTION_CANCEL:
                self._clear_auth_client()
                return self.async_abort(reason="authentication_cancelled")
            if action == OTP_ACTION_NEW_CODE:
                return await self._async_restart_authentication()
            channel = user_input[CONF_OTP_CHANNEL]
            self._pending_data[CONF_OTP_CHANNEL] = channel
            channel_selected = False
            try:
                result = await self._auth_client.async_select_otp_channel(channel)
                channel_selected = True
                vehicles = result if isinstance(result, list) else await self._auth_client.async_get_vehicles()
            except LexusAUOTPChannelRequired as err:
                self._otp_channel_choices = err.choices
                return await self.async_step_otp_channel()
            except LexusAUOTPRequired:
                return await self.async_step_otp()
            except LexusAUAuthError:
                if channel_selected:
                    self._clear_auth_client()
                    return self._show_user_form({"base": "invalid_auth"})
                errors["base"] = "invalid_auth"
            except (LexusAURequestError, httpx.HTTPError):
                if channel_selected:
                    self._clear_auth_client()
                    return self._show_user_form({"base": "cannot_connect"})
                errors["base"] = "cannot_connect"
            except Exception:
                LOGGER.exception("Unexpected Lexus AU OTP-channel-flow failure")
                if channel_selected:
                    self._clear_auth_client()
                    return self._show_user_form({"base": "unknown"})
                errors["base"] = "unknown"
            else:
                return await self._async_handle_vehicles(vehicles)
        stored_channel = self._pending_data.get(
            CONF_OTP_CHANNEL,
            self._reauth_entry.data.get(CONF_OTP_CHANNEL, DEFAULT_OTP_CHANNEL) if self._reauth_entry else DEFAULT_OTP_CHANNEL,
        )
        default_channel = stored_channel.casefold() if isinstance(stored_channel, str) else DEFAULT_OTP_CHANNEL
        choices = {choice.casefold(): choice for choice in self._otp_channel_choices}
        if default_channel not in choices:
            default_channel = DEFAULT_OTP_CHANNEL if DEFAULT_OTP_CHANNEL in choices else next(iter(choices))
        return self.async_show_form(
            step_id="otp_channel",
            data_schema=Schema(
                {
                    Required(CONF_OTP_CHANNEL, default=default_channel): In(choices),
                    Required(CONF_OTP_ACTION, default="continue"): In(
                        {
                            "continue": "Continue",
                            OTP_ACTION_NEW_CODE: "Request a new code",
                            OTP_ACTION_CANCEL: "Cancel authentication",
                        }
                    ),
                }
            ),
            errors=errors,
        )

    async def _async_restart_authentication(self) -> Any:
        if self._pending_data is None:
            return self.async_abort(reason="otp_session_expired")
        data = self._pending_data
        self._clear_auth_client()
        self._otp_channel_choices = ()
        self._auth_client = LexusAUClient(
            username=data[CONF_EMAIL],
            password=data[CONF_PASSWORD],
            device_id=data[CONF_DEVICE_ID],
            brand=data[CONF_BRAND],
            http_client=create_async_httpx_client(
                self.hass,
                follow_redirects=False,
                timeout=30.0,
            ),
        )
        try:
            vehicles = await self._auth_client.async_get_vehicles()
        except LexusAUOTPChannelRequired as err:
            self._otp_channel_choices = err.choices
            return await self.async_step_otp_channel()
        except LexusAUOTPRequired:
            return await self.async_step_otp()
        except LexusAUAuthError:
            self._clear_auth_client()
            return self._show_user_form({"base": "invalid_auth"})
        except (LexusAURequestError, httpx.HTTPError):
            self._clear_auth_client()
            return self._show_user_form({"base": "cannot_connect"})
        except Exception:
            LOGGER.exception("Unexpected Lexus AU OTP restart failure")
            self._clear_auth_client()
            return self._show_user_form({"base": "unknown"})
        return await self._async_handle_vehicles(vehicles)

    async def _async_handle_vehicles(self, vehicles: list[LexusAUVehicleOverview]) -> Any:
        if not vehicles:
            self._clear_auth_client()
            return self.async_abort(reason="no_vehicles")

        self._vehicles = {vehicle.vin: vehicle for vehicle in vehicles}
        existing_vin = self._reauth_entry.data.get(CONF_VIN) if self._reauth_entry else None
        if isinstance(existing_vin, str) and existing_vin.upper() in self._vehicles:
            return await self._async_select_vehicle_or_retry(existing_vin.upper())
        if len(vehicles) == 1:
            return await self._async_select_vehicle_or_retry(vehicles[0].vin)
        return await self.async_step_vehicle()

    async def _async_select_vehicle_or_retry(self, vin: str) -> Any:
        try:
            return await self._async_select_and_finish(vin)
        except (LexusAUAuthError, LexusAUProtocolError, LexusAURequestError, httpx.HTTPError):
            LOGGER.debug("Vehicle validation failed after authentication; returning to vehicle selection")
            return await self.async_step_vehicle(errors={"base": "cannot_connect"})
        except Exception:
            LOGGER.exception("Unexpected Lexus AU vehicle validation failure")
            return await self.async_step_vehicle(errors={"base": "unknown"})

    async def async_step_vehicle(
        self,
        user_input: dict[str, Any] | None = None,
        *,
        errors: dict[str, str] | None = None,
    ) -> Any:
        """Let the user choose when the account has more than one vehicle."""
        if self._auth_client is None or self._pending_data is None or not self._vehicles:
            return self.async_abort(reason="vehicle_selection_expired")
        errors = errors or {}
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
            data_schema=Schema({Required(CONF_VIN): In(choices)}),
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
        self._clear_auth_client()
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

    def _clear_auth_client(self) -> None:
        self._auth_client = None

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> Any:
        """Reauthenticate an existing entry and restore its selected vehicle."""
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
            CONF_OTP_CHANNEL: entry_data.get(CONF_OTP_CHANNEL, DEFAULT_OTP_CHANNEL),
        }
        self._auth_client = LexusAUClient(
            username=self._default_email,
            password=password,
            device_id=device_id,
            brand=brand,
            http_client=create_async_httpx_client(
                self.hass,
                follow_redirects=False,
                timeout=30.0,
            ),
        )
        try:
            vehicles = await self._auth_client.async_get_vehicles()
            return await self._async_handle_vehicles(vehicles)
        except LexusAUOTPChannelRequired as err:
            self._otp_channel_choices = err.choices
            return await self.async_step_otp_channel()
        except LexusAUOTPRequired:
            return await self.async_step_otp()
        except LexusAUAuthError:
            self._clear_auth_client()
            return self._show_user_form({"base": "invalid_auth"})
        except (LexusAURequestError, httpx.HTTPError):
            self._clear_auth_client()
            return self._show_user_form({"base": "cannot_connect"})
        except Exception:
            LOGGER.exception("Unexpected Lexus AU reauthentication failure")
            self._clear_auth_client()
            return self._show_user_form({"base": "unknown"})

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> LexusAUOptionsFlow:
        """Create the options flow for an existing config entry."""
        return LexusAUOptionsFlow(config_entry)


class LexusAUOptionsFlow(config_entries.OptionsFlow):
    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._config_entry = config_entry

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> Any:
        """Display or save the background refresh interval."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        schema = Schema(
            {
                Required(
                    CONF_REFRESH_INTERVAL_SECONDS,
                    default=self._config_entry.options.get(
                        CONF_REFRESH_INTERVAL_SECONDS,
                        DEFAULT_REFRESH_INTERVAL_SECONDS,
                    ),
                ): All(Coerce(int), Range(min=MIN_REFRESH_INTERVAL_SECONDS))
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
