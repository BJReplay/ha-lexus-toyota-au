"""Polling client that preserves Toyota EV section timestamps."""

from __future__ import annotations

from typing import Any

import httpx2 as httpx  # type: ignore

from .auth import LexusAUClient
from .client import _payload_section, _toyota_graphql_telemetry
from .const import (
    TOYOTA_GRAPHQL_API_KEY,
    TOYOTA_GRAPHQL_OPERATION_NAME,
    TOYOTA_GRAPHQL_QUERY,
    TOYOTA_GRAPHQL_URL,
    X_API_KEY,
)
from .exceptions import LexusAUProtocolError, LexusAURequestError

GRAPHQL_EV_SAMPLE_KEY = "_toyota_graphql_ev_sample"
GRAPHQL_EV_TIMES_KEY = "_section_timestamps"
GRAPHQL_BATTERY_KEYS = (
    "chargeRemainingAmount", "evTravelableDistance", "evDistanceAC", "evDistanceUnit",
)
GRAPHQL_CHARGING_KEYS = ("remainingChargeTime", "plugStatus", "connectorStatus")


def _with_graphql_ev_sample(
    response: dict[str, Any], *, section_times: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Keep the original EV fields and their source times together through a full merge."""
    payload = _payload_section(response)
    if GRAPHQL_EV_SAMPLE_KEY in payload:
        return response
    keys = GRAPHQL_BATTERY_KEYS + GRAPHQL_CHARGING_KEYS
    sample = {key: payload[key] for key in keys if key in payload}
    if not sample:
        return response
    if section_times is None:
        # Compatibility for pre-normalized callers without section metadata.
        sample["lastTimestamp"] = payload.get("lastTimestamp")
    else:
        sample[GRAPHQL_EV_TIMES_KEY] = section_times
    return {**response, "payload": {**payload, GRAPHQL_EV_SAMPLE_KEY: sample}}


def _normalize_polling_graphql(vehicle_status: dict[str, Any]) -> dict[str, Any]:
    electric = vehicle_status.get("electric")
    electric = electric if isinstance(electric, dict) else {}
    charging = electric.get("charging")
    return _with_graphql_ev_sample(
        _toyota_graphql_telemetry(vehicle_status),
        section_times={
            "battery": electric.get("lastUpdateDateTime"),
            "charging": charging.get("lastUpdateDateTime") if isinstance(charging, dict) else None,
        },
    )


class LexusAUPollingClient(LexusAUClient):
    """Retain GraphQL EV provenance for the live coordinator."""

    async def _toyota_graphql_telemetry(self) -> dict[str, Any] | None:
        response = await super()._toyota_graphql_telemetry()
        return _with_graphql_ev_sample(response) if response is not None else None

    async def _async_toyota_graphql_telemetry(self) -> dict[str, Any]:
        """Fetch GraphQL telemetry before normalization drops section timestamps."""
        await self.async_login()
        token_used = self._require_token()

        def graphql_headers() -> dict[str, str]:
            headers = self._api_headers("common")
            headers.pop("X-API-KEY")
            headers.update(
                {
                    "x-api-key": TOYOTA_GRAPHQL_API_KEY,
                    "x-resolver-api-key": X_API_KEY,
                    "vin": self._require_vin(),
                    "x-deviceid": self._device_id,
                }
            )
            return headers

        body = {
            "operationName": TOYOTA_GRAPHQL_OPERATION_NAME,
            "query": TOYOTA_GRAPHQL_QUERY,
            "variables": {"vin": self._require_vin()},
        }
        response = await self._http.post(TOYOTA_GRAPHQL_URL, headers=graphql_headers(), json=body)
        if response.status_code == httpx.codes.UNAUTHORIZED:
            await self.async_login(force=True, stale_token=token_used)
            response = await self._http.post(TOYOTA_GRAPHQL_URL, headers=graphql_headers(), json=body)
        if response.status_code >= 400:
            raise LexusAURequestError(
                f"Toyota GraphQL request failed: POST {TOYOTA_GRAPHQL_URL} -> {response.status_code}",
                status_code=response.status_code,
            )
        try:
            result = response.json()
        except ValueError as err:
            raise LexusAUProtocolError("Toyota GraphQL response was not valid JSON") from err
        if not isinstance(result, dict):
            raise LexusAUProtocolError("Toyota GraphQL response was not an object")
        if result.get("errors"):
            raise LexusAUProtocolError("Toyota GraphQL vehicle-status query returned errors")
        data = result.get("data")
        vehicle_status = data.get("getVehicleStatus") if isinstance(data, dict) else None
        if not isinstance(vehicle_status, dict):
            raise LexusAUProtocolError("Toyota GraphQL response contained no vehicle status")
        return _normalize_polling_graphql(vehicle_status)
