"""Callback-driven ForgeRock authentication for Lexus Connected Australia."""

from __future__ import annotations

import logging
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx2 as httpx

from .client import (
    LexusAUBaseClient,
    _decode_jwt_claim,
    _expect_json_response,
    _generate_pkce_code_challenge,
    _generate_pkce_code_verifier,
)
from .const import (
    ACCESS_TOKEN_PATH,
    AUTH_API_VERSION,
    AUTH_USER_AGENT,
    AUTHENTICATE_PATH,
    AUTHORIZE_PATH,
    CLIENT_ID,
    FORGEROCK_VERSION,
    LOCALE,
    REDIRECT_URI,
    TOKEN_BASIC_AUTH,
)
from .exceptions import (
    LexusAUAuthError,
    LexusAUInvalidOTPError,
    LexusAUInvalidUsernameError,
    LexusAUOTPChannelRequired,
    LexusAUOTPRequired,
    LexusAUProtocolError,
)
from .models import LexusAUToken

LOGGER = logging.getLogger(__name__)
_MAX_AUTH_ROUNDS = 15


@dataclass(slots=True)
class ForgeRockAuthState:
    payload: dict[str, Any]
    awaiting_otp: bool = False
    awaiting_otp_channel: bool = False
    otp_channel_choices: tuple[str, ...] = ()


class LexusAUClient(LexusAUBaseClient):
    """Concrete Lexus AU client with resumable ForgeRock authentication."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._auth_state: ForgeRockAuthState | None = None
        self._pending_otp: str | None = None
        self._selected_otp_channel: str | None = None

    async def async_submit_otp(self, otp: str) -> Any:
        """Submit the one-time password for the pending login challenge."""
        if self._auth_state is None:
            raise LexusAUProtocolError("No OTP authentication challenge is pending")
        self._pending_otp = otp.strip()
        if not self._pending_otp:
            raise LexusAUInvalidOTPError("A one-time password is required")
        self._auth_state.awaiting_otp = False
        return await self.async_test_connection()

    async def async_select_otp_channel(self, channel: str) -> Any:
        """Select an available one-time-password delivery channel."""
        if self._auth_state is None or not self._auth_state.awaiting_otp_channel:
            raise LexusAUProtocolError("No OTP delivery channel selection is pending")
        selected = next(
            (choice for choice in self._auth_state.otp_channel_choices if choice.casefold() == channel.casefold()),
            None,
        )
        if selected is None:
            raise LexusAUProtocolError("The selected OTP delivery channel is not available")
        self._selected_otp_channel = selected
        self._auth_state.awaiting_otp_channel = False
        return await self.async_test_connection()

    async def _async_full_login(self) -> None:
        code_verifier = _generate_pkce_code_verifier()
        code_challenge = _generate_pkce_code_challenge(code_verifier)
        token_id = await self._async_perform_callback_authentication()
        code = await self._async_perform_callback_authorization(token_id, code_challenge)
        token_payload = await self._async_perform_obtain_access_token(code, code_verifier)
        try:
            access_token = token_payload["access_token"]
            id_token = token_payload["id_token"]
        except KeyError as err:
            raise LexusAUProtocolError("Token payload missing required fields") from err
        self._token = LexusAUToken(
            access_token=access_token,
            id_token=id_token,
            refresh_token=token_payload.get("refresh_token"),
            subject=_decode_jwt_claim(access_token, "sub"),
            expires_at=datetime.now(UTC) + timedelta(seconds=int(token_payload.get("expires_in", 3600))),
        )
        self._auth_state = None
        self._pending_otp = None
        self._selected_otp_channel = None
        try:
            await self._async_password_check(access_token)
        except LexusAUAuthError as err:
            LOGGER.debug("OpenIDM password check failed but token was accepted: %s", err)

    async def _async_perform_callback_authentication(self) -> str:
        payload: str | None = None
        if self._auth_state and self._auth_state.payload:
            payload = deepcopy(self._auth_state.payload)
        for round_number in range(1, _MAX_AUTH_ROUNDS + 1):
            try:
                if payload is not None:
                    if "callbacks" in payload:
                        self._populate_callbacks(payload)
                    response = await self._http.post(
                        f"{self._brand_profile.auth_base_url}{AUTHENTICATE_PATH}",
                        headers=self._forgerock_headers(),
                        json=payload,
                    )
                else:
                    response = await self._http.post(
                        f"{self._brand_profile.auth_base_url}{AUTHENTICATE_PATH}",
                        headers=self._forgerock_headers(),
                        content="",
                    )
            except BaseException as err:
                raise LexusAUProtocolError("ForgeRock authentication did not return JSON") from err

            if response.status_code != httpx.codes.OK:
                raise LexusAUAuthError(f"ForgeRock authentication failed with HTTP {response.status_code}")
            try:
                result = response.json()
            except ValueError as err:
                raise LexusAUProtocolError("ForgeRock authentication did not return JSON") from err
            if not isinstance(result, dict):
                raise LexusAUProtocolError("ForgeRock authentication returned a non-object response")
            token_id = result.get("tokenId")
            if isinstance(token_id, str) and token_id:
                return token_id
            callbacks = result.get("callbacks")
            if not isinstance(callbacks, list):
                raise LexusAUProtocolError("ForgeRock authentication returned neither tokenId nor callbacks")
            choices = _otp_channel_choices(callbacks)
            if choices:
                self._auth_state = ForgeRockAuthState(
                    payload=deepcopy(result),
                    awaiting_otp_channel=True,
                    otp_channel_choices=choices,
                )
                raise LexusAUOTPChannelRequired(self._auth_state, choices)
            if self._requires_otp(callbacks) and self._pending_otp is None:
                self._auth_state = ForgeRockAuthState(payload=deepcopy(result), awaiting_otp=True)
                raise LexusAUOTPRequired(self._auth_state)
            LOGGER.debug(
                "ForgeRock authentication round %s returned callbacks: %s",
                round_number,
                ", ".join(str(cb.get("type", "unknown")) for cb in callbacks),
            )
            payload = result
        raise LexusAUAuthError(f"ForgeRock authentication did not complete after {_MAX_AUTH_ROUNDS} rounds")

    async def _async_perform_callback_authorization(self, token_id: str, code_challenge: str) -> str:
        query = urlencode(
            {
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        body = urlencode(
            [
                ("scope", "openid profile write"),
                ("redirect_uri", REDIRECT_URI),
                ("decision", "allow"),
                ("scope", "openid profile write"),
                ("client_id", CLIENT_ID),
                ("response_type", "code"),
                ("csrf", token_id),
            ]
        )
        response = await self._http.post(
            f"{self._brand_profile.auth_base_url}{AUTHORIZE_PATH}?{query}",
            headers=self._oauth_authorize_headers(token_id),
            content=body,
        )
        if response.status_code not in {httpx.codes.FOUND, httpx.codes.SEE_OTHER}:
            raise LexusAUAuthError(f"Authorization step failed with HTTP {response.status_code}")
        location = response.headers.get("location")
        if not location:
            raise LexusAUProtocolError("Authorization step returned no location header")
        code = parse_qs(urlparse(location).query).get("code", [None])[0]
        if not isinstance(code, str):
            raise LexusAUProtocolError("Authorization redirect did not include code")
        return code

    async def _async_perform_obtain_access_token(self, code: str, code_verifier: str) -> dict[str, Any]:
        body = urlencode(
            {
                "client_id": CLIENT_ID,
                "code": code,
                "redirect_uri": REDIRECT_URI,
                "grant_type": "authorization_code",
                "code_verifier": code_verifier,
            }
        )
        response = await self._http.post(
            f"{self._brand_profile.auth_base_url}{ACCESS_TOKEN_PATH}",
            headers=self._oauth_token_headers(),
            content=body,
        )
        return _expect_json_response(response, "token exchange")

    def _auth_headers(self, content_type: str) -> dict[str, str]:
        headers = self._oauth_token_headers()
        headers["Content-Type"] = content_type
        return headers

    @staticmethod
    def _forgerock_headers() -> dict[str, str]:
        return {
            "Accept-API-Version": AUTH_API_VERSION,
            "Accept-Language": LOCALE,
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": AUTH_USER_AGENT,
            "x-fr-version": FORGEROCK_VERSION,
        }

    @staticmethod
    def _oauth_authorize_headers(token_id: str) -> dict[str, str]:
        return {
            "Accept": "application/x-www-form-urlencoded",
            "Accept-API-Version": AUTH_API_VERSION,
            "Authorization": TOKEN_BASIC_AUTH,
            "Content-Type": "application/x-www-form-urlencoded",
            "iPlanetDirectoryPro": token_id,
            "User-Agent": AUTH_USER_AGENT,
            "x-fr-version": FORGEROCK_VERSION,
        }

    @staticmethod
    def _oauth_token_headers() -> dict[str, str]:
        return {
            "Accept-API-Version": AUTH_API_VERSION,
            "Authorization": TOKEN_BASIC_AUTH,
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": AUTH_USER_AGENT,
            "x-fr-version": FORGEROCK_VERSION,
        }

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
            elif callback_type == "BooleanAttributeInputCallback":
                callback_name = _callback_output(callback, "name").strip().casefold()
                if callback_name == "remember my device":
                    if self._pending_otp is not None:
                        _set_callback_input(callback, True)
                else:
                    _reject_required_unknown(callback, callback_type, prompt)
            elif callback_type == "ChoiceCallback":
                choices = _callback_choices(callback)
                if _is_otp_channel_callback(callback, choices):
                    if self._selected_otp_channel is None:
                        raise LexusAUProtocolError("No OTP delivery channel was selected")
                    try:
                        selected_index = next(
                            index for index, choice in enumerate(choices) if choice.casefold() == self._selected_otp_channel.casefold()
                        )
                    except StopIteration as err:
                        raise LexusAUProtocolError("The selected OTP delivery channel is no longer available") from err
                    _set_callback_input(callback, selected_index)
                else:
                    _set_callback_input(callback, 0)
            elif callback_type == "ConfirmationCallback":
                _set_callback_input(callback, 0)
            elif callback_type in {"HiddenValueCallback", "MetadataCallback"}:
                continue
            elif callback_type == "TextOutputCallback":
                message = _callback_output(callback, "message") or prompt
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
            isinstance(callback, dict) and callback.get("type") == "PasswordCallback" and _callback_prompt(callback) == "One Time Password"
            for callback in callbacks
        )


def _callback_output(callback: dict[str, Any], name: str) -> str:
    output = callback.get("output")
    if not isinstance(output, list):
        return ""
    for item in output:
        if isinstance(item, dict) and item.get("name") == name:
            value = item.get("value")
            return value if isinstance(value, str) else ""
    return ""


def _callback_prompt(callback: dict[str, Any]) -> str:
    prompt = _callback_output(callback, "prompt")
    if prompt:
        return prompt
    output = callback.get("output")
    if output and isinstance(output, list) and isinstance(output[0], dict):
        value = output[0].get("value")
        return value if isinstance(value, str) else ""
    return ""


def _callback_choices(callback: dict[str, Any]) -> tuple[str, ...]:
    output = callback.get("output")
    if not isinstance(output, list):
        return ()
    for item in output:
        if isinstance(item, dict) and item.get("name") == "choices":
            value = item.get("value")
            if isinstance(value, list) and all(isinstance(choice, str) for choice in value):
                return tuple(value)
    return ()


def _is_otp_channel_callback(callback: dict[str, Any], choices: tuple[str, ...]) -> bool:
    normalized = {choice.casefold() for choice in choices}
    return "verify account" in _callback_prompt(callback).casefold() or {
        "phone",
        "email",
    }.issubset(normalized)


def _otp_channel_choices(callbacks: list[Any]) -> tuple[str, ...]:
    for callback in callbacks:
        if not isinstance(callback, dict) or callback.get("type") != "ChoiceCallback":
            continue
        choices = _callback_choices(callback)
        if _is_otp_channel_callback(callback, choices):
            return choices
    return ()


def _set_callback_input(callback: dict[str, Any], value: Any) -> None:
    inputs = callback.get("input")
    if not isinstance(inputs, list) or not inputs or not isinstance(inputs[0], dict):
        raise LexusAUProtocolError(f"{callback.get('type', 'unknown')} did not provide an input field")
    inputs[0]["value"] = value


def _reject_required_unknown(callback: dict[str, Any], callback_type: Any, prompt: str) -> None:
    inputs = callback.get("input")
    if isinstance(inputs, list) and inputs:
        safe_type = callback_type if isinstance(callback_type, str) else "unknown"
        raise LexusAUProtocolError(f"Unsupported ForgeRock callback requiring input: {safe_type} ({prompt})")
