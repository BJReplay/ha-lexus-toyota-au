"""Exceptions raised by the Lexus Australia API client."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .auth import ForgeRockAuthState


class LexusAUError(Exception):
    """Base exception for Lexus Australia client failures."""


class LexusAUAuthError(LexusAUError):
    """Authentication or token management failed."""


class LexusAUOTPRequired(LexusAUAuthError):
    """Authentication is paused until a one-time password is supplied."""

    def __init__(self, state: ForgeRockAuthState) -> None:
        super().__init__("A one-time password is required")
        self.state = state


class LexusAUOTPChannelRequired(LexusAUAuthError):
    """Authentication is paused until an OTP delivery channel is selected."""

    def __init__(self, state: ForgeRockAuthState, choices: tuple[str, ...]) -> None:
        super().__init__("An OTP delivery channel must be selected")
        self.state = state
        self.choices = choices


class LexusAUInvalidOTPError(LexusAUAuthError):
    """The supplied one-time password was rejected."""


class LexusAUInvalidUsernameError(LexusAUAuthError):
    """The supplied Lexus account was not found."""


class LexusAURequestError(LexusAUError):
    """The API returned an unexpected HTTP response."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code

    @property
    def is_transient(self) -> bool:
        """Return whether retrying may recover without changing credentials."""
        return self.status_code is not None and (self.status_code >= 500 or self.status_code in (408, 429))


class LexusAUProtocolError(LexusAUError):
    """The server response did not match the captured protocol."""
