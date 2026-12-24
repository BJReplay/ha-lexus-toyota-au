"""Regression coverage for focused re-arming and prior-session ETA isolation."""

from dataclasses import replace
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import test_live_electric_freshness as fixtures
from test_live_electric_partial import _partial
from test_live_status import _live, _snapshot

_electric = fixtures._electric


class LiveElectricFocusedRearmTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(_electric, "monotonic", return_value=0))
        self.window = _electric._PROVISIONAL_CHARGING_SECONDS
        self.previous = _snapshot(ev_vehicle=True)
        self.charging = _partial(None, charge={"plugStatus": 40, "remainingChargeTime": 30})
        self.stopped = _partial(None, charge={"plugStatus": 12})
        self.restarted = _partial(None, charge={"plugStatus": 40})

    async def test_focused_stop_after_expiry_rearms_on_next_charging_observation(self):
        payload = self.charging

        async def request(method, path, **kwargs):
            if (method, path) == fixtures._POST:
                return fixtures._ACK
            if path == _live.REMOTE_ENGINE_STATUS_PATH:
                return {"payload": {"vin": "TESTVIN", "status": "0"}}
            self.assertIn((method, path), (fixtures._GET_OLD, fixtures._GET_NEW))
            return payload

        client = SimpleNamespace(
            _realtime_status_request_no="old",
            _async_api_request=AsyncMock(side_effect=request),
            _async_fetch_telemetry=AsyncMock(return_value=None),
            _toyota_graphql_telemetry=AsyncMock(return_value=None),
        )

        async def poll(previous, now, response):
            nonlocal payload
            self.clock.return_value = now
            payload = response
            return await _live.async_get_live_snapshot(client, previous, charging=False, engine_running=True)

        active = await poll(self.previous, 0, self.charging)
        self.assertEqual(active.status.plug_status, 40)
        self.assertEqual(active.status.remaining_charge_time_minutes, 30)
        expired = await poll(active, self.window, self.charging)
        self.assertIsNone(expired.status.plug_status)
        repeated = await poll(expired, self.window + 1, self.charging)
        self.assertIsNone(repeated.status.plug_status)

        stopped = await poll(repeated, self.window + 2, self.stopped)
        self.assertEqual(stopped.status.plug_status, 12)
        restart = self.window + 3
        active = await poll(stopped, restart, self.restarted)
        self.assertEqual(active.status.plug_status, 40)
        self.assertIsNone(active.status.remaining_charge_time_minutes)
        active = await poll(active, restart + self.window - 1, self.restarted)
        self.assertEqual(active.status.plug_status, 40)
        expired = await poll(active, restart + self.window, self.restarted)
        self.assertIsNone(expired.status.plug_status)

    def test_full_rearm_does_not_republish_previous_sessions_provisional_eta(self):
        client = SimpleNamespace(_realtime_status_request_no="old")

        def full(now, payload, *, electric_status=None):
            self.clock.return_value = now
            return _electric.reconcile_full_electric_status(client, replace(
                self.previous,
                status=_live.LexusAUStatus.from_payload(payload),
                electric_status=payload if electric_status is None else electric_status,
            ))

        active = full(0, self.charging)
        self.assertEqual(active.status.plug_status, 40)
        self.assertEqual(active.status.remaining_charge_time_minutes, 30)
        expired = full(self.window, self.charging)
        self.assertIsNone(expired.status.plug_status)
        self.assertIsNone(expired.status.remaining_charge_time_minutes)
        full(self.window + 1, self.stopped)

        verified_soc = _partial(fixtures._T1, charge={"chargeRemainingAmount": 65})
        restarted = full(self.window + 2, self.restarted, electric_status=verified_soc)
        self.assertEqual(restarted.status.plug_status, 40)
        self.assertEqual(restarted.status.battery_level, 65)
        self.assertIsNone(restarted.status.remaining_charge_time_minutes)

        verified_eta = _partial(fixtures._T2, charge={"remainingChargeTime": 25})
        updated = full(self.window + 3, self.restarted, electric_status=verified_eta)
        self.assertEqual(updated.status.plug_status, 40)
        self.assertEqual(updated.status.remaining_charge_time_minutes, 25)
