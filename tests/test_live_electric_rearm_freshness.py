"""Regression coverage for plug evidence and ETA freshness across restarts."""

from dataclasses import replace
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import test_live_electric_freshness as fixtures
from test_live_electric_partial import _partial
from test_live_status import _live, _snapshot

_electric = fixtures._electric


class LiveElectricRearmFreshnessTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(_electric, "monotonic", return_value=0))
        self.window = _electric._PROVISIONAL_CHARGING_SECONDS
        self.previous = _snapshot(ev_vehicle=True)
        self.charging = _partial(None, charge={"plugStatus": 40})
        self.stopped = _partial(None, charge={"plugStatus": 12})
        self.soc = _partial(fixtures._T1, charge={"chargeRemainingAmount": 65})

    def full(self, client, now, plug_payload, verified):
        self.clock.return_value = now
        return _electric.reconcile_full_electric_status(client, replace(
            self.previous,
            status=_live.LexusAUStatus.from_payload(plug_payload),
            electric_status=verified,
        ))

    async def test_focused_stop_and_restart_with_verified_soc_but_no_verified_plug(self):
        response = self.charging

        async def request(method, path, **kwargs):
            if (method, path) == fixtures._POST:
                return fixtures._ACK
            if path == _live.REMOTE_ENGINE_STATUS_PATH:
                return {"payload": {"vin": "TESTVIN", "status": "0"}}
            self.assertIn((method, path), (fixtures._GET_OLD, fixtures._GET_NEW))
            return response

        client = SimpleNamespace(
            _realtime_status_request_no="old",
            _async_api_request=AsyncMock(side_effect=request),
            _async_fetch_telemetry=AsyncMock(return_value=None),
            _toyota_graphql_telemetry=AsyncMock(return_value=None),
        )

        async def poll(previous, now, payload):
            nonlocal response
            self.clock.return_value = now
            response = payload
            return await _live.async_get_live_snapshot(client, previous, charging=False, engine_running=True)

        active = self.full(client, 0, self.charging, self.soc)
        self.assertEqual(active.status.plug_status, 40)
        self.assertEqual(active.status.battery_level, 65)
        expired = await poll(active, self.window, self.charging)
        self.assertIsNone(expired.status.plug_status)
        repeated = await poll(expired, self.window + 1, self.charging)
        self.assertIsNone(repeated.status.plug_status)
        stopped = await poll(repeated, self.window + 2, self.stopped)
        self.assertIsNone(stopped.status.plug_status)

        conflicting = _partial(None, charge={
            "plugStatus": 40, "chargeRemainingAmount": 5, "evTravelableDistance": 87.4,
        })
        restart = self.window + 3
        active = await poll(stopped, restart, conflicting)
        self.assertEqual(active.status.plug_status, 40)
        self.assertEqual(active.status.battery_level, 65)
        self.assertIsNone(active.status.ev_range)
        active = await poll(active, restart + self.window - 1, self.charging)
        self.assertEqual(active.status.plug_status, 40)
        expired = await poll(active, restart + self.window, self.charging)
        self.assertIsNone(expired.status.plug_status)

        verified_complete = _partial(fixtures._T2, charge={"plugStatus": 45})
        complete = await poll(expired, restart + self.window + 1, verified_complete)
        self.assertEqual(complete.status.plug_status, 45)
        complete = await poll(complete, restart + self.window + 2, self.stopped)
        self.assertEqual(complete.status.plug_status, 45)
        complete = await poll(complete, restart + self.window + 3, self.charging)
        self.assertEqual(complete.status.plug_status, 45)

    def test_rearm_retires_timestamped_eta_and_rejects_replay(self):
        client = SimpleNamespace(_realtime_status_request_no="old")
        old_eta = _partial(fixtures._T1, charge={"remainingChargeTime": 30})
        active = self.full(client, 0, self.charging, old_eta)
        self.assertEqual(active.status.plug_status, 40)
        self.assertEqual(active.status.remaining_charge_time_minutes, 30)

        expired = self.full(client, self.window, self.charging, old_eta)
        self.assertIsNone(expired.status.plug_status)
        self.assertIsNone(expired.status.remaining_charge_time_minutes)
        self.full(client, self.window + 1, self.stopped, old_eta)

        restarted = self.full(client, self.window + 2, self.charging, None)
        self.assertEqual(restarted.status.plug_status, 40)
        self.assertIsNone(restarted.status.remaining_charge_time_minutes)
        replayed = self.full(client, self.window + 3, self.charging, old_eta)
        self.assertEqual(replayed.status.plug_status, 40)
        self.assertIsNone(replayed.status.remaining_charge_time_minutes)

        new_eta = _partial(fixtures._T2, charge={"remainingChargeTime": 25})
        updated = self.full(client, self.window + 4, self.charging, new_eta)
        self.assertEqual(updated.status.plug_status, 40)
        self.assertEqual(updated.status.remaining_charge_time_minutes, 25)
