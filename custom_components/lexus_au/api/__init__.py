"""Lexus Australia API client primitives."""

# client.py remains the transport implementation module. Give its base class an
# unambiguous identity before auth.py subclasses it, so the MRO and debugger no
# longer present two different classes with the same LexusAUClient name.
from . import client as _client

LexusAUBaseClient = _client.LexusAUClient
LexusAUBaseClient.__name__ = "LexusAUBaseClient"
LexusAUBaseClient.__qualname__ = "LexusAUBaseClient"
_client.LexusAUBaseClient = LexusAUBaseClient

from .auth import ForgeRockAuthState, LexusAUClient
from .exceptions import (
    LexusAUAuthError,
    LexusAUError,
    LexusAUInvalidOTPError,
    LexusAUInvalidUsernameError,
    LexusAUOTPRequired,
    LexusAUProtocolError,
    LexusAURequestError,
)
from .models import LexusAUSnapshot, LexusAUStatus, LexusAUToken, LexusAUVehicleOverview

__all__ = [
    "ForgeRockAuthState",
    "LexusAUAuthError",
    "LexusAUBaseClient",
    "LexusAUClient",
    "LexusAUError",
    "LexusAUInvalidOTPError",
    "LexusAUInvalidUsernameError",
    "LexusAUOTPRequired",
    "LexusAUProtocolError",
    "LexusAURequestError",
    "LexusAUSnapshot",
    "LexusAUStatus",
    "LexusAUToken",
    "LexusAUVehicleOverview",
]
