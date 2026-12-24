"""Cover retirement of an accepted GraphQL ETA and unverified EV fallback."""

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


class LiveElectricGraphQLEtaFallbackTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(_electric, "monotonic", return_value=0))
        self.client = SimpleNamespace(_realtime_status_request_no="old")
        self.previous = _snapshot(ev_vehicle=True)
        self.deadline = _electric._PROVISIONAL_CHARGING_SECONDS
        self.charging = _partial(None, charge={"plugStatus": 40})
        self.stopped = _partial(None, charge={"plugStatus": 12})
        graphql_time = datetime.fromisoformat(fixtures._T2) + timedelta(seconds=60)
        self.graphql = _polling._with_graphql_ev_sample(
            {"payload": {"remainingChargeTime": 25}},
            section_times={"battery": None, "charging": graphql_time.isoformat()},
        )

    def full(self, raw, graphql=None):
        merged = {**raw["payload"], **(graphql or {"payload": {}})["payload"]}
        snapshot = replace(self.previous, status=_live.LexusAUStatus.from_payload({"payload": merged}))
        return _electric.reconcile_full_electric_status(self.client, snapshot)

    def test_previously_published_graphql_eta_does_not_block_replacement_eta(self):
        active = self.full(self.charging, self.graphql)
        self.assertEqual(active.status.remaining_charge_time_minutes, 25)
        self.clock.return_value = self.deadline
        expired = self.full(self.charging)
        self.assertIsNone(expired.status.remaining_charge_time_minutes)

        # No new GraphQL response is required to retire the already-published ETA.
        replacement = _partial(fixtures._T2, charge={"remainingChargeTime": 20})
        self.clock.return_value += 1
        _, values = _electric.accept_live_electric_status(self.client, expired, [self.stopped, replacement])
        self.assertEqual(values["remaining_charge_time_minutes"], 20)
        self.clock.return_value += 1
        resumed = self.full(self.charging)
        self.assertEqual(resumed.status.plug_status, 40)
        self.assertEqual(resumed.status.remaining_charge_time_minutes, 20)
        replayed = self.full(self.charging, self.graphql)
        self.assertEqual(replayed.status.remaining_charge_time_minutes, 20)

    async def test_eta_only_retirement_does_not_freeze_untimestamped_ev_fields(self):
        initial = _partial(None, charge={"plugStatus": 40, "chargeRemainingAmount": 60, "evTravelableDistance": 54})
        self.assertEqual(self.full(initial).status.battery_level, 60)
        self.clock.return_value = self.deadline
        expired = self.full(initial)
        self.assertIsNone(expired.status.plug_status)
        self.clock.return_value += 1
        _electric.accept_live_electric_status(
            self.client, expired, [self.stopped], graphql=self.graphql, graphql_after_samples=0,
        )

        self.clock.return_value += 1
        full_payload = _partial(None, charge={"plugStatus": 40, "chargeRemainingAmount": 65, "evTravelableDistance": 59})
        resumed = self.full(full_payload, self.graphql)
        self.assertEqual(resumed.status.plug_status, 40)
        self.assertEqual(resumed.status.battery_level, 65)
        self.assertEqual(resumed.status.ev_range, 59)
        self.assertIsNone(resumed.status.remaining_charge_time_minutes)

        self.clock.return_value += 1
        focused_payload = _partial(None, charge={"plugStatus": 40, "chargeRemainingAmount": 66, "evTravelableDistance": 60})
        self.client._async_api_request = AsyncMock(return_value=focused_payload)
        updated = await _live.async_get_live_snapshot(self.client, resumed, charging=True, engine_running=False)
        self.assertEqual(updated.status.battery_level, 66)
        self.assertEqual(updated.status.ev_range, 60)
        self.assertIsNone(updated.status.remaining_charge_time_minutes)
