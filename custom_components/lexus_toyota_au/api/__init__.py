"""Lexus Australia API client primitives."""

from .auth import ForgeRockAuthState, LexusAUClient
from .client import LexusAUBaseClient
from .exceptions import (
    LexusAUAuthError,
    LexusAUError,
    LexusAUInvalidOTPError,
    LexusAUInvalidUsernameError,
    LexusAUOTPChannelRequired,
    LexusAUOTPRequired,
    LexusAUProtocolError,
    LexusAURequestError,
)
from .models import (
    LexusAUClimateSettings,
    LexusAUSnapshot,
    LexusAUStatus,
    LexusAUToken,
    LexusAUVehicleOverview,
)

__all__ = [
    "ForgeRockAuthState",
    "LexusAUAuthError",
    "LexusAUBaseClient",
    "LexusAUClient",
    "LexusAUClimateSettings",
    "LexusAUError",
    "LexusAUInvalidOTPError",
    "LexusAUInvalidUsernameError",
    "LexusAUOTPChannelRequired",
    "LexusAUOTPRequired",
    "LexusAUProtocolError",
    "LexusAURequestError",
    "LexusAUSnapshot",
    "LexusAUStatus",
    "LexusAUToken",
    "LexusAUVehicleOverview",
]
