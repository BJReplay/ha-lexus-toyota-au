"""Polling client that preserves the Toyota EV sample's source timestamp."""

from __future__ import annotations

from typing import Any

from .auth import LexusAUClient
from .client import _payload_section

GRAPHQL_EV_SAMPLE_KEY = "_toyota_graphql_ev_sample"
_GRAPHQL_EV_KEYS = (
    "lastTimestamp",
    "chargeRemainingAmount",
    "evTravelableDistance",
    "evDistanceAC",
    "evDistanceUnit",
    "remainingChargeTime",
    "plugStatus",
    "connectorStatus",
)


def _with_graphql_ev_sample(response: dict[str, Any]) -> dict[str, Any]:
    """Keep the original EV fields and timestamp together through a full merge."""
    payload = _payload_section(response)
    sample = {key: payload[key] for key in _GRAPHQL_EV_KEYS if key in payload}
    if not any(key in sample for key in _GRAPHQL_EV_KEYS[1:]):
        return response
    return {**response, "payload": {**payload, GRAPHQL_EV_SAMPLE_KEY: sample}}


class LexusAUPollingClient(LexusAUClient):
    """Retain GraphQL EV provenance for the live coordinator."""

    async def _toyota_graphql_telemetry(self) -> dict[str, Any] | None:
        response = await super()._toyota_graphql_telemetry()
        return _with_graphql_ev_sample(response) if response is not None else None
