"""Lexus Australia API client primitives."""

from .auth import ForgeRockAuthState
from .auth import LexusAUClient as _AuthenticatedLexusAUClient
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


class LexusAUClient(_AuthenticatedLexusAUClient):
    """Authenticated client that resolves stored VIN metadata before snapshots."""

    async def async_get_snapshot(self) -> LexusAUSnapshot:
        if self._vehicle_overview is None and self._vin is not None:
            await self.async_get_vehicle_overview()
        return await super().async_get_snapshot()


__all__ = [
    "ForgeRockAuthState",
    "LexusAUAuthError",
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
