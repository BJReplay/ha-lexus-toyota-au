"""Cover plug and ETA ordering across the two GETs in a focused poll."""

from dataclasses import replace
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, call, patch

import test_live_electric_freshness as fixtures
from test_live_electric_partial import _partial
from test_live_status import _live, _snapshot

_electric = fixtures._electric


class LiveElectricRearmGetOrderTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(_electric, "monotonic", return_value=0))
        self.window = _electric._PROVISIONAL_CHARGING_SECONDS
        self.renew_at = self.window + _electric._INVALID_ACQUISITION_GRACE_SECONDS
        self.previous = _snapshot(ev_vehicle=True)
        self.charging = _partial(None, charge={"plugStatus": 40})
        self.stopped = _partial(None, charge={"plugStatus": 12})
        self.no_plug = _partial(None)

    def full(self, client, now, raw, verified=None):
        self.clock.return_value = now
        return _electric.reconcile_full_electric_status(client, replace(
            self.previous, status=_live.LexusAUStatus.from_payload(raw), electric_status=verified,
        ))

    def make_client(self, old, replacement):
        async def request(method, path, **kwargs):
            if path == _live.REMOTE_ENGINE_STATUS_PATH:
                return {"payload": {"vin": "TESTVIN", "status": "0"}}
            return next(responses)

        responses = iter((self.no_plug, old, fixtures._ACK, replacement))
        return SimpleNamespace(
            _realtime_status_request_no="old",
            _async_api_request=AsyncMock(side_effect=request),
            _async_fetch_telemetry=AsyncMock(return_value=None),
            _toyota_graphql_telemetry=AsyncMock(return_value=None),
        )

    async def poll(self, client, previous, now):
        self.clock.return_value = now
        return await _live.async_get_live_snapshot(client, previous, charging=False, engine_running=True)

    def assert_replaced(self, client):
        requests = [item for item in client._async_api_request.await_args_list
                    if item.args[1] != _live.REMOTE_ENGINE_STATUS_PATH]
        self.assertEqual(requests, [
            call(*fixtures._GET_OLD, profile="route"),
            call(*fixtures._GET_OLD, profile="route"),
            call(*fixtures._POST, profile="realtime"),
            call(*fixtures._GET_NEW, profile="route"),
        ])

    async def test_replacement_stop_vetoes_cached_charging(self):
        client = self.make_client(self.charging, self.stopped)
        soc = _partial(fixtures._T1, charge={"chargeRemainingAmount": 65})
        active = self.full(client, 0, self.charging, soc)
        expired = await self.poll(client, active, self.window)
        self.assertIsNone(expired.status.plug_status)
        armed = self.full(client, self.window + 1, self.stopped)
        self.assertIsNone(armed.status.plug_status)

        updated = await self.poll(client, armed, self.renew_at)
        self.assert_replaced(client)
        self.assertIsNone(updated.status.plug_status)
        self.assertEqual(updated.status.battery_level, 65)
        state = client._live_electric_poll_state
        self.assertEqual(state.provisional_charging_until, self.window)
        self.assertTrue(state.provisional_stop_observed)
        self.assertEqual(self.full(client, self.renew_at + 1, self.charging).status.plug_status, 40)

    async def test_eta_on_either_side_of_replacement_stop(self):
        old_eta = _partial(fixtures._T1, charge={"remainingChargeTime": 30})
        eta = _partial(fixtures._T2, charge={"remainingChargeTime": 25})
        for eta_before_stop in (True, False):
            with self.subTest(eta_before_stop=eta_before_stop):
                old, replacement = (eta, self.stopped) if eta_before_stop else (self.stopped, eta)
                client = self.make_client(old, replacement)
                active = self.full(client, 0, self.charging, old_eta)
                expired = await self.poll(client, active, self.window)
                self.assertIsNone(expired.status.remaining_charge_time_minutes)
                stopped = await self.poll(client, expired, self.renew_at)
                self.assert_replaced(client)
                self.assertIsNone(stopped.status.plug_status)

                restarted = self.full(client, self.renew_at + 1, self.charging)
                self.assertEqual(restarted.status.plug_status, 40)
                expected_eta = None if eta_before_stop else 25
                self.assertEqual(restarted.status.remaining_charge_time_minutes, expected_eta)
                replayed = self.full(client, self.renew_at + 2, self.charging, eta)
                self.assertEqual(replayed.status.remaining_charge_time_minutes, expected_eta)
