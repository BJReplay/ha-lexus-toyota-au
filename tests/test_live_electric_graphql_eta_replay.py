"""Keep retired GraphQL ETA timestamps independent of the active session."""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import test_live_electric_freshness as fixtures
from test_live_electric_partial import _partial
from test_live_electric_regressions import _polling
from test_live_status import _live, _snapshot

_electric = fixtures._electric


class LiveElectricGraphQLEtaReplayTests(IsolatedAsyncioTestCase):
    async def test_retired_graphql_eta_cannot_block_realtime_or_overwrite_it_on_replay(self):
        for seconds_ahead in (0, 60):
            with self.subTest(seconds_ahead=seconds_ahead):
                await self._check_replacement_eta(seconds_ahead)

    async def _check_replacement_eta(self, seconds_ahead):
        charging = _partial(None, charge={"plugStatus": 40})
        stopped = _partial(None, charge={"plugStatus": 12})
        old_eta = _partial(fixtures._T1, charge={"remainingChargeTime": 30})
        new_eta = _partial(fixtures._T2, charge={"remainingChargeTime": 20})
        graphql_time = datetime.fromisoformat(fixtures._T2) + timedelta(seconds=seconds_ahead)
        graphql_eta = _polling._with_graphql_ev_sample(
            {"payload": {"remainingChargeTime": 25}},
            section_times={"battery": None, "charging": graphql_time.isoformat()},
        )
        graphql_returned = asyncio.Event()
        delivery_order = []
        clock = self.enterContext(patch.object(_electric, "monotonic", return_value=0))
        deadline = _electric._PROVISIONAL_CHARGING_SECONDS

        async def fetch_graphql():
            delivery_order.append("graphql")
            graphql_returned.set()
            return graphql_eta

        async def request(method, path, **kwargs):
            if path == _live.REMOTE_ENGINE_STATUS_PATH:
                return {"payload": {"vin": "TESTVIN", "status": "0"}}
            if (method, path) == fixtures._GET_OLD:
                if clock.return_value == deadline:
                    return _partial(None)
                await graphql_returned.wait()
                delivery_order.append("stop")
                return stopped
            if (method, path) == fixtures._POST:
                return fixtures._ACK
            self.assertEqual((method, path), fixtures._GET_NEW)
            delivery_order.append("replacement")
            return new_eta

        client = SimpleNamespace(
            _realtime_status_request_no="old",
            _async_api_request=AsyncMock(side_effect=request),
            _async_fetch_telemetry=AsyncMock(return_value=None),
            _toyota_graphql_telemetry=AsyncMock(side_effect=fetch_graphql),
        )
        full = replace(
            _snapshot(ev_vehicle=True), status=_live.LexusAUStatus.from_payload(charging), electric_status=old_eta,
        )
        active = _electric.reconcile_full_electric_status(client, full)
        self.assertEqual(active.status.remaining_charge_time_minutes, 30)

        clock.return_value = deadline
        expired = await _live.async_get_live_snapshot(client, active, charging=True, engine_running=False)
        self.assertIsNone(expired.status.plug_status)
        self.assertIsNone(expired.status.remaining_charge_time_minutes)

        clock.return_value += _electric._INVALID_ACQUISITION_GRACE_SECONDS
        await _live.async_get_live_snapshot(client, expired, charging=False, engine_running=True)
        self.assertEqual(delivery_order, ["graphql", "stop", "replacement"])
        self.assertEqual(client._realtime_status_request_no, "new")

        clock.return_value += 1
        restarted = _electric.reconcile_full_electric_status(client, replace(full, electric_status=None))
        self.assertEqual(restarted.status.plug_status, 40)
        self.assertEqual(restarted.status.remaining_charge_time_minutes, 20)

        def full_graphql(payload):
            clock.return_value += 1
            snapshot = replace(full, status=_live.LexusAUStatus.from_payload({"payload": {
                **charging["payload"], **payload["payload"],
            }}), electric_status=None)
            return _electric.reconcile_full_electric_status(client, snapshot)

        replayed = full_graphql(graphql_eta)
        self.assertEqual(replayed.status.remaining_charge_time_minutes, 20)
        fresh_graphql = _polling._with_graphql_ev_sample(
            {"payload": {"remainingChargeTime": 15}},
            section_times={"battery": None, "charging": (graphql_time + timedelta(seconds=60)).isoformat()},
        )
        self.assertEqual(full_graphql(fresh_graphql).status.remaining_charge_time_minutes, 15)
