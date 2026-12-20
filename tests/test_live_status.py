"""Tests for focused active-vehicle polling."""

import importlib
import sys
import types
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

_ROOT = Path(__file__).parents[1]


def _ensure_package(name: str, path: Path) -> None:
    if name not in sys.modules:
        package = types.ModuleType(name)
        package.__path__ = [str(path)]
        sys.modules[name] = package


_ensure_package("custom_components", _ROOT / "custom_components")
_ensure_package("custom_components.lexus_toyota_au", _ROOT / "custom_components" / "lexus_toyota_au")
_ensure_package("custom_components.lexus_toyota_au.api", _ROOT / "custom_components" / "lexus_toyota_au" / "api")

try:
    import httpx2  # type: ignore
except ModuleNotFoundError:
    httpx2_stub = types.ModuleType("httpx2")
    httpx2_stub.HTTPError = Exception  # type: ignore
    sys.modules["httpx2"] = httpx2_stub

_models = importlib.import_module("custom_components.lexus_toyota_au.api.models")
_live = importlib.import_module("custom_components.lexus_toyota_au.api.live_status")
LexusAUSnapshot = _models.LexusAUSnapshot
LexusAUStatus = _models.LexusAUStatus
LexusAUVehicleOverview = _models.LexusAUVehicleOverview


def _snapshot(*, ev_vehicle: bool = False, **status_values):
    status = LexusAUStatus(fetched_at=datetime.now(UTC), **status_values)
    vehicle = LexusAUVehicleOverview(vin="TESTVIN", ev_vehicle=ev_vehicle)
    return LexusAUSnapshot(vehicle=vehicle, status=status)


class LiveStatusTests(unittest.IsolatedAsyncioTestCase):
    async def test_charging_poll_updates_charge_fields_only(self) -> None:
        previous = _snapshot(ev_vehicle=True, plug_status=40, battery_level=50, speed=12, odometer=1234)
        client = SimpleNamespace(
            async_get_realtime_electric_status=AsyncMock(
                return_value={
                    "payload": {
                        "vehicleInfo": {
                            "chargeInfo": {
                                "plugStatus": 45,
                                "chargeRemainingAmount": 80,
                            }
                        }
                    }
                }
            ),
            _async_api_request=AsyncMock(return_value={}),
        )

        updated = await _live.async_get_live_snapshot(
            client,
            previous,
            charging=True,
            engine_running=False,
        )

        self.assertEqual(updated.status.plug_status, 45)
        self.assertEqual(updated.status.battery_level, 80)
        self.assertEqual(updated.status.speed, 12)
        self.assertEqual(updated.status.odometer, 1234)
        client.async_get_realtime_electric_status.assert_awaited_once_with()
        client._async_api_request.assert_not_awaited()

    async def test_charging_poll_skips_electric_status_for_non_ev(self) -> None:
        previous = _snapshot(plug_status=40, battery_level=50)
        client = SimpleNamespace(
            async_get_realtime_electric_status=AsyncMock(),
        )

        updated = await _live.async_get_live_snapshot(
            client,
            previous,
            charging=True,
            engine_running=False,
        )

        self.assertEqual(updated.status.battery_level, 50)
        client.async_get_realtime_electric_status.assert_not_awaited()

    async def test_driving_poll_updates_speed_and_engine_state(self) -> None:
        previous = _snapshot(engine_running=True, speed=0, battery_level=70)
        previous.climate_settings = _models.LexusAUClimateSettings.from_payload({"temperature": 21.5, "temperatureUnit": "C"})
        client = SimpleNamespace(
            _async_fetch_telemetry=AsyncMock(
                return_value={"payload": {"speed": {"value": 61, "unit": "km/h"}}}
            ),
            _toyota_graphql_telemetry=AsyncMock(return_value=None),
            _async_api_request=AsyncMock(
                return_value={"payload": {"vin": "TESTVIN", "status": "0"}}
            ),
        )

        updated = await _live.async_get_live_snapshot(
            client,
            previous,
            charging=False,
            engine_running=True,
        )

        self.assertEqual(updated.status.speed, 61)
        self.assertEqual(updated.status.speed_unit, "km/h")
        self.assertFalse(updated.status.engine_running)
        self.assertEqual(updated.status.battery_level, 70)
        self.assertIs(updated.climate_settings, previous.climate_settings)
        client._async_fetch_telemetry.assert_awaited_once_with()
        client._toyota_graphql_telemetry.assert_awaited_once_with()
        self.assertEqual(
            [request.args for request in client._async_api_request.await_args_list],
            [
                ("GET", "/v1/remote/route/engine-status"),
            ],
        )

    async def test_driving_poll_merges_toyota_graphql_telemetry(self) -> None:
        previous = _snapshot(engine_running=True, speed=0, odometer=12000, fuel_level=40)
        client = SimpleNamespace(
            _async_fetch_telemetry=AsyncMock(
                return_value={"payload": {"speed": {"value": 61, "unit": "km/h"}}}
            ),
            _toyota_graphql_telemetry=AsyncMock(
                return_value={
                    "payload": {
                        "odo": {"value": 12345, "unit": "km"},
                        "fugage": {"value": 55, "unit": "%"},
                        "distanceToEmpty": {"value": 420, "unit": "km"},
                        "tripA": {"value": 12.5, "unit": "km"},
                    }
                }
            ),
            _async_api_request=AsyncMock(
                return_value={"payload": {"vin": "TESTVIN", "status": "0"}}
            ),
        )

        updated = await _live.async_get_live_snapshot(
            client,
            previous,
            charging=False,
            engine_running=True,
        )

        self.assertEqual(updated.status.speed, 61)
        self.assertEqual(updated.status.odometer, 12345)
        self.assertEqual(updated.status.fuel_level, 55)
        self.assertEqual(updated.status.distance_to_empty, 420)
        self.assertEqual(updated.status.trip_a, 12.5)
        client._toyota_graphql_telemetry.assert_awaited_once_with()


if __name__ == "__main__":
    unittest.main()
