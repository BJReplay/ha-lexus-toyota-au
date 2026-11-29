"""Callback-driven ForgeRock authentication for Lexus Connected Australia."""

from __future__ import annotations

import logging
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

import httpx

from .client import (
    LexusAUClient as BaseLexusAUClient,
    _decode_jwt_claim,
    _generate_pkce_code_challenge,
    _generate_pkce_code_verifier,
)
from .const import AUTH_BASE_URL, AUTHENTICATE_PATH, LOCALE
from .exceptions import (
    LexusAUAuthError,
    LexusAUInvalidOTPError,
    LexusAUInvalidUsernameError,
    LexusAUOTPRequired,
    LexusAUProtocolError,
)
from .models import LexusAUToken

from datetime import UTC, datetime, timedelta

LOGGER = logging.getLogger(__name__)
_MAX_AUTH_ROUNDS = 15


@dataclass(slots=True)
class ForgeRockAuthState:
    """Resumable ForgeRock callback state."""

    payload: dict[str, Any]


class LexusAUClient(BaseLexusAUClient):
    """Lexus AU client with callback-driven and resumable authentication."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._auth_state: ForgeRockAuthState | None = None
        self._pending_otp: str | None = None

    async def async_submit_otp(self, otp: str) -> Any:
        """Resume a pending login with a one-time password and test the connection."""
        if self._auth_state is None:
            raise LexusAUProtocolError("No OTP authentication challenge is pending")
        self._pending_otp = otp.strip()
        if not self._pending_otp:
            raise LexusAUInvalidOTPError("A one-time password is required")
        return await self.async_test_connection()

    async def _async_full_login(self) -> None:
        """Run callback authentication followed by the captured AU PKCE flow."""
        code_verifier = _generate_pkce_code_verifier()
        code_challenge = _generate_pkce_code_challenge(code_verifier)
        token_id = await self._async_perform_callback_authentication()
        code = await self._async_auth_step_4(token_id, code_challenge)
        token_payload = await self._async_auth_step_5(code, code_verifier)

        try:
            access_token = token_payload["access_token"]
            id_token = token_payload["id_token"]
        except KeyError as err:
            raise LexusAUProtocolError("Token payload missing required fields") from err

        refresh_token = token_payload.get("refresh_token")
        expires_in = token_payload.get("expires_in", 3600)
        self._token = LexusAUToken(
            access_token=access_token,
            id_token=id_token,
            refresh_token=refresh_token,
            subject=_decode_jwt_claim(access_token, "sub"),
            expires_at=datetime.now(UTC) + timedelta(seconds=int(expires_in)),
        )
        self._device_registered = False
        self._auth_state = None
        self._pending_otp = None

        try:
            await self._async_password_check(access_token)
        except LexusAUAuthError as err:
            LOGGER.debug("OpenIDM password check failed but token was accepted: %s", err)

    async def _async_perform_callback_authentication(self) -> str:
        """Drive ForgeRock callbacks until a tokenId or OTP challenge is returned."""
        payload = deepcopy(self._auth_state.payload) if self._auth_state else {}

        for round_number in range(1, _MAX_AUTH_ROUNDS + 1):
            if "callbacks" in payload:
                self._populate_callbacks(payload)

            response = await self._http.post(
                f"{AUTH_BASE_URL}{AUTHENTICATE_PATH}",
                headers=self._auth_headers("application/json"),
                json=payload,
            )
            if response.status_code != httpx.codes.OK:
                raise LexusAUAuthError(
                    f"ForgeRock authentication failed with HTTP {response.status_code}"
                )
            try:
                result = response.json()
            except ValueError as err:
                raise LexusAUProtocolError(
                    "ForgeRock authentication did not return JSON"
                ) from err
            if not isinstance(result, dict):
                raise LexusAUProtocolError(
                    "ForgeRock authentication returned a non-object response"
                )

            token_id = result.get("tokenId")
            if isinstance(token_id, str) and token_id:
                return token_id

            callbacks = result.get("callbacks")
            if not isinstance(callbacks, list):
                raise LexusAUProtocolError(
                    "ForgeRock authentication returned neither tokenId nor callbacks"
                )

            if self._requires_otp(callbacks) and self._pending_otp is None:
                self._auth_state = ForgeRockAuthState(deepcopy(result))
                raise LexusAUOTPRequired(self._auth_state)

            LOGGER.debug(
                "ForgeRock authentication round %s returned callbacks: %s",
                round_number,
                ", ".join(str(cb.get("type", "unknown")) for cb in callbacks),
            )
            payload = result

        raise LexusAUAuthError(
            f"ForgeRock authentication did not complete after {_MAX_AUTH_ROUNDS} rounds"
        )

    def _populate_callbacks(self, payload: dict[str, Any]) -> None:
        callbacks = payload.get("callbacks")
        if not isinstance(callbacks, list):
            raise LexusAUProtocolError("ForgeRock callbacks are not a list")

        for callback in callbacks:
            if not isinstance(callback, dict):
                raise LexusAUProtocolError("ForgeRock callback is not an object")
            callback_type = callback.get("type")
            prompt = _callback_prompt(callback)

            if callback_type == "NameCallback":
                if prompt == "User Name":
                    _set_callback_input(callback, self._username)
                elif prompt == "ui_locales":
                    _set_callback_input(callback, LOCALE)
                else:
                    _reject_required_unknown(callback, callback_type, prompt)
            elif callback_type == "PasswordCallback":
                if prompt == "One Time Password":
                    if self._pending_otp is None:
                        continue
                    _set_callback_input(callback, self._pending_otp)
                elif prompt == "Password":
                    _set_callback_input(callback, self._password)
                else:
                    _reject_required_unknown(callback, callback_type, prompt)
            elif callback_type in {"ChoiceCallback", "ConfirmationCallback"}:
                # Toyota NA's proven journey uses option zero for Local/continue/verify.
                _set_callback_input(callback, 0)
            elif callback_type == "HiddenValueCallback":
                continue
            elif callback_type == "TextOutputCallback":
                message = prompt
                if message == "Invalid OTP":
                    self._pending_otp = None
                    raise LexusAUInvalidOTPError("The one-time password was rejected")
                if message == "User Not Found":
                    raise LexusAUInvalidUsernameError("The Lexus account was not found")
            else:
                _reject_required_unknown(callback, callback_type, prompt)

    @staticmethod
    def _requires_otp(callbacks: list[Any]) -> bool:
        return any(
            isinstance(callback, dict)
            and callback.get("type") == "PasswordCallback"
            and _callback_prompt(callback) == "One Time Password"
            for callback in callbacks
        )


def _callback_prompt(callback: dict[str, Any]) -> str:
    output = callback.get("output")
    if not isinstance(output, list):
        return ""
    for item in output:
        if isinstance(item, dict) and item.get("name") == "prompt":
            value = item.get("value")
            return value if isinstance(value, str) else ""
    if output and isinstance(output[0], dict):
        value = output[0].get("value")
        return value if isinstance(value, str) else ""
    return ""


def _set_callback_input(callback: dict[str, Any], value: Any) -> None:
    inputs = callback.get("input")
    if not isinstance(inputs, list) or not inputs or not isinstance(inputs[0], dict):
        raise LexusAUProtocolError(
            f"{callback.get('type', 'unknown')} did not provide an input field"
        )
    inputs[0]["value"] = value


def _reject_required_unknown(
    callback: dict[str, Any], callback_type: Any, prompt: str
) -> None:
    inputs = callback.get("input")
    if isinstance(inputs, list) and inputs:
        safe_type = callback_type if isinstance(callback_type, str) else "unknown"
        raise LexusAUProtocolError(
            f"Unsupported ForgeRock callback requiring input: {safe_type} ({prompt})"
        )
