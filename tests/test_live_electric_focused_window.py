"""Exercise provisional charging when focused and full payloads are partial."""

from dataclasses import replace
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import test_live_electric_freshness as fixtures
from test_live_electric_partial import _partial
from test_live_status import _live, _snapshot

_electric = fixtures._electric


class LiveElectricFocusedWindowTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(_electric, "monotonic", return_value=0))
        self.window = _electric._PROVISIONAL_CHARGING_SECONDS
        self.charging = _partial(None, charge={
            "plugStatus": 40, "remainingChargeTime": 30, "chargeRemainingAmount": 65,
        })

    async def test_first_focused_charging_observation_starts_bounded_window(self):
        async def request(method, path, **kwargs):
            if (method, path) == fixtures._POST:
                return fixtures._ACK
            if path == _live.REMOTE_ENGINE_STATUS_PATH:
                return {"payload": {"vin": "TESTVIN", "status": "0"}}
            self.assertIn((method, path), (fixtures._GET_OLD, fixtures._GET_NEW))
            return self.charging

        client = SimpleNamespace(
            _realtime_status_request_no="old",
            _async_api_request=AsyncMock(side_effect=request),
            _async_fetch_telemetry=AsyncMock(return_value=None),
            _toyota_graphql_telemetry=AsyncMock(return_value=None),
        )
        previous = _snapshot(ev_vehicle=True)
        self.assertIsNone(previous.status.plug_status)
        active = await _live.async_get_live_snapshot(client, previous, charging=False, engine_running=True)
        self.assertEqual(active.status.plug_status, 40)
        self.assertEqual(active.status.remaining_charge_time_minutes, 30)

        self.clock.return_value = self.window - 1
        active = await _live.async_get_live_snapshot(client, active, charging=True, engine_running=False)
        self.assertEqual(active.status.plug_status, 40)
        self.clock.return_value = self.window
        expired = await _live.async_get_live_snapshot(client, active, charging=True, engine_running=False)
        self.assertIsNone(expired.status.plug_status)
        self.assertIsNone(expired.status.remaining_charge_time_minutes)
        self.assertEqual(expired.status.battery_level, 65)

        self.clock.return_value += 60
        repeated = await _live.async_get_live_snapshot(client, expired, charging=False, engine_running=True)
        self.assertIsNone(repeated.status.plug_status)
        self.assertIsNone(repeated.status.remaining_charge_time_minutes)

    async def test_eta_only_payload_cannot_restore_expired_eta(self):
        eta_only = _partial(None, charge={"remainingChargeTime": 15, "chargeRemainingAmount": 65})
        for focused in (False, True):
            with self.subTest(focused=focused):
                client = SimpleNamespace(
                    _realtime_status_request_no="old",
                    _async_api_request=AsyncMock(return_value=eta_only),
                    _async_fetch_telemetry=AsyncMock(return_value=None),
                    _toyota_graphql_telemetry=AsyncMock(return_value=None),
                )
                full = replace(
                    _snapshot(ev_vehicle=True),
                    status=_live.LexusAUStatus.from_payload(self.charging),
                    electric_status=self.charging,
                )
                self.clock.return_value = 0
                active = _electric.reconcile_full_electric_status(client, full)
                self.assertEqual(active.status.remaining_charge_time_minutes, 30)
                self.clock.return_value = self.window
                expired = _electric.reconcile_full_electric_status(client, full)
                self.assertIsNone(expired.status.plug_status)
                self.assertIsNone(expired.status.remaining_charge_time_minutes)

                self.clock.return_value += 60
                if focused:
                    async def request(method, path, **kwargs):
                        if path == _live.REMOTE_ENGINE_STATUS_PATH:
                            return {"payload": {"vin": "TESTVIN", "status": "0"}}
                        self.assertEqual((method, path), fixtures._GET_OLD)
                        return eta_only

                    client._async_api_request.side_effect = request
                    updated = await _live.async_get_live_snapshot(
                        client, expired, charging=False, engine_running=True,
                    )
                else:
                    updated = _electric.reconcile_full_electric_status(client, replace(
                        expired, status=_live.LexusAUStatus.from_payload(eta_only), electric_status=eta_only,
                    ))
                self.assertIsNone(updated.status.plug_status)
                self.assertIsNone(updated.status.remaining_charge_time_minutes)
                self.assertEqual(updated.status.battery_level, 65)
