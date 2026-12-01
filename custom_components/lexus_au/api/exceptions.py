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


class LexusAUInvalidOTPError(LexusAUAuthError):
    """The supplied one-time password was rejected."""


class LexusAUInvalidUsernameError(LexusAUAuthError):
    """The supplied Lexus account was not found."""


class LexusAURequestError(LexusAUError):
    """The API returned an unexpected HTTP response."""


class LexusAUProtocolError(LexusAUError):
    """The server response did not match the captured protocol."""
