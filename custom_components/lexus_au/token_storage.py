"""Serialise Lexus authentication tokens for config entry storage."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .api import LexusAUClient
from .api.models import LexusAUToken


def export_token(client: LexusAUClient) -> dict[str, Any]:
    """Return the client's current token in config-entry-safe form."""
    token = client._token  # noqa: SLF001 - integration-owned client state
    if token is None:
        raise ValueError("The Lexus client has no authenticated token")
    return {
        "access_token": token.access_token,
        "id_token": token.id_token,
        "refresh_token": token.refresh_token,
        "subject": token.subject,
        "expires_at": token.expires_at.isoformat(),
    }


def restore_token(client: LexusAUClient, data: Any) -> None:
    """Restore a previously serialised token into a runtime client."""
    if not isinstance(data, dict):
        return
    try:
        access_token = data["access_token"]
        id_token = data["id_token"]
        subject = data["subject"]
        expires_at = datetime.fromisoformat(data["expires_at"])
    except (KeyError, TypeError, ValueError):
        return
    if not all(isinstance(value, str) and value for value in (access_token, id_token, subject)):
        return
    refresh_token = data.get("refresh_token")
    if refresh_token is not None and not isinstance(refresh_token, str):
        return
    client._token = LexusAUToken(  # noqa: SLF001 - integration-owned client state
        access_token=access_token,
        id_token=id_token,
        refresh_token=refresh_token,
        subject=subject,
        expires_at=expires_at,
    )
