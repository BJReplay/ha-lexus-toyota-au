"""Regression coverage for provisional plug and ETA observation order."""

from dataclasses import replace
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, call, patch

import test_live_electric_freshness as fixtures
from test_live_electric_partial import _partial
from test_live_status import _live, _snapshot

_electric = fixtures._electric


class LiveElectricRearmOrderTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(_electric, "monotonic", return_value=0))
        self.window = _electric._PROVISIONAL_CHARGING_SECONDS
        self.previous = _snapshot(ev_vehicle=True)
        self.charging = _partial(None, charge={"plugStatus": 40})
        self.stopped = _partial(None, charge={"plugStatus": 12})

    def full(self, client, now, raw, verified=None):
        self.clock.return_value = now
        return _electric.reconcile_full_electric_status(client, replace(
            self.previous, status=_live.LexusAUStatus.from_payload(raw), electric_status=verified,
        ))

    async def test_cached_stop_and_replacement_charging_rearm_in_one_poll(self):
        restart = _partial(None, charge={
            "plugStatus": 40, "chargeRemainingAmount": 5, "evTravelableDistance": 87.4,
        })
        client = SimpleNamespace(
            _realtime_status_request_no="old",
            _async_api_request=AsyncMock(side_effect=[self.charging, self.stopped, fixtures._ACK, restart]),
        )
        soc = _partial(fixtures._T1, charge={"chargeRemainingAmount": 65})
        active = self.full(client, 0, self.charging, soc)
        self.assertEqual(active.status.plug_status, 40)
        self.clock.return_value = self.window
        expired = await _live.async_get_live_snapshot(client, active, charging=True, engine_running=False)
        self.assertIsNone(expired.status.plug_status)

        # Remain focused because the engine is active, not because charging is known.
        async def request(method, path, **kwargs):
            if path == _live.REMOTE_ENGINE_STATUS_PATH:
                return {"payload": {"vin": "TESTVIN", "status": "0"}}
            return next(responses)

        responses = iter((self.stopped, fixtures._ACK, restart))
        client._async_api_request = AsyncMock(side_effect=request)
        client._async_fetch_telemetry = AsyncMock(return_value=None)
        client._toyota_graphql_telemetry = AsyncMock(return_value=None)
        rearmed_at = self.window + _electric._INVALID_ACQUISITION_GRACE_SECONDS
        self.clock.return_value = rearmed_at
        updated = await _live.async_get_live_snapshot(client, expired, charging=False, engine_running=True)
        self.assertEqual(updated.status.plug_status, 40)
        self.assertEqual(updated.status.battery_level, 65)
        self.assertIsNone(updated.status.ev_range)
        self.assertEqual(client._realtime_status_request_no, "new")
        self.assertEqual(
            [request for request in client._async_api_request.await_args_list
             if request.args[1] != _live.REMOTE_ENGINE_STATUS_PATH],
            [call(*fixtures._GET_OLD, profile="route"), call(*fixtures._POST, profile="realtime"),
             call(*fixtures._GET_NEW, profile="route")],
        )
        self.assertEqual(self.full(client, rearmed_at + self.window - 1, self.charging).status.plug_status, 40)
        self.assertIsNone(self.full(client, rearmed_at + self.window, self.charging).status.plug_status)

    def test_eta_received_after_stop_survives_restart_and_repeated_stop(self):
        client = SimpleNamespace()
        old_eta = _partial(fixtures._T1, charge={"remainingChargeTime": 30})
        new_eta = _partial(fixtures._T2, charge={"remainingChargeTime": 25})
        no_plug = _partial(None)
        active = self.full(client, 0, self.charging, old_eta)
        self.assertEqual(active.status.remaining_charge_time_minutes, 30)
        expired = self.full(client, self.window, self.charging)
        self.assertIsNone(expired.status.remaining_charge_time_minutes)
        self.full(client, self.window + 1, self.stopped)
        self.full(client, self.window + 2, no_plug, old_eta)
        self.full(client, self.window + 3, no_plug, new_eta)
        self.full(client, self.window + 4, self.stopped)
        updated = self.full(client, self.window + 5, self.charging)
        self.assertEqual(updated.status.plug_status, 40)
        self.assertEqual(updated.status.remaining_charge_time_minutes, 25)
        replayed = self.full(client, self.window + 6, self.charging, old_eta)
        self.assertEqual(replayed.status.remaining_charge_time_minutes, 25)
