"""Regressions for Toyota GraphQL ETA ordering in a focused poll."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, call, patch

import test_live_electric_freshness as fixtures
from test_live_electric_partial import _partial
from test_live_electric_regressions import _polling
from test_live_status import _live, _snapshot

_electric = fixtures._electric


class LiveElectricGraphQLEtaOrderTests(IsolatedAsyncioTestCase):
    async def test_graphql_eta_received_before_realtime_stop_does_not_survive_rearm(self):
        restarted = await self._rearm_after_mixed_poll(graphql_first=True)
        self.assertIsNone(
            restarted.status.remaining_charge_time_minutes,
            "A GraphQL ETA received before the realtime stop belongs to the expired session",
        )

    async def test_graphql_eta_received_after_realtime_stop_survives_rearm(self):
        restarted = await self._rearm_after_mixed_poll(graphql_first=False)
        self.assertEqual(restarted.status.remaining_charge_time_minutes, 25)

    async def _rearm_after_mixed_poll(self, *, graphql_first):
        previous = _snapshot(ev_vehicle=True)
        charging = _partial(None, charge={"plugStatus": 40})
        stopped = _partial(None, charge={"plugStatus": 12})
        old_eta = _partial(fixtures._T1, charge={"remainingChargeTime": 30})
        graphql_eta = _polling._with_graphql_ev_sample(
            {"payload": {"remainingChargeTime": 25}},
            section_times={"battery": None, "charging": fixtures._T2},
        )
        first_returned = asyncio.Event()
        delivery_order = []

        async def fetch_graphql():
            if not graphql_first:
                await first_returned.wait()
            delivery_order.append("graphql_eta")
            if graphql_first:
                first_returned.set()
            return graphql_eta

        async def request(method, path, **kwargs):
            if path == _live.REMOTE_ENGINE_STATUS_PATH:
                return {"payload": {"vin": "TESTVIN", "status": "0"}}
            self.assertEqual((method, path), fixtures._GET_OLD)
            if graphql_first:
                await first_returned.wait()
            delivery_order.append("realtime_stop")
            if not graphql_first:
                first_returned.set()
            return stopped

        client = SimpleNamespace(
            _realtime_status_request_no="old",
            _async_api_request=AsyncMock(side_effect=request),
            _async_fetch_telemetry=AsyncMock(return_value=None),
            _toyota_graphql_telemetry=AsyncMock(side_effect=fetch_graphql),
        )
        clock = self.enterContext(patch.object(_electric, "monotonic", return_value=0))
        full = replace(
            previous,
            status=_live.LexusAUStatus.from_payload(charging),
            electric_status=old_eta,
        )
        active = _electric.reconcile_full_electric_status(client, full)
        self.assertEqual(active.status.plug_status, 40)
        self.assertEqual(active.status.remaining_charge_time_minutes, 30)

        clock.return_value = _electric._PROVISIONAL_CHARGING_SECONDS
        expired = _electric.reconcile_full_electric_status(client, full)
        self.assertIsNone(expired.status.plug_status)
        self.assertIsNone(expired.status.remaining_charge_time_minutes)

        clock.return_value += 1
        after_stop = await _live.async_get_live_snapshot(
            client, expired, charging=False, engine_running=True,
        )
        expected_order = ["graphql_eta", "realtime_stop"] if graphql_first else ["realtime_stop", "graphql_eta"]
        self.assertEqual(delivery_order, expected_order)
        client._toyota_graphql_telemetry.assert_awaited_once_with()
        self.assertIn(call(*fixtures._GET_OLD, profile="route"), client._async_api_request.await_args_list)
        self.assertIsNone(after_stop.status.plug_status)

        clock.return_value += 1
        restarted = _electric.reconcile_full_electric_status(client, replace(full, electric_status=None))
        self.assertEqual(restarted.status.plug_status, 40)
        replay_snapshot = replace(full, status=_live.LexusAUStatus.from_payload({"payload": {
            **charging["payload"], **graphql_eta["payload"],
        }}), electric_status=None)
        clock.return_value += 1
        replayed = _electric.reconcile_full_electric_status(client, replay_snapshot)
        self.assertEqual(replayed.status.remaining_charge_time_minutes, restarted.status.remaining_charge_time_minutes)
        return restarted
