"""Exercise replay protection and partial snapshots after GraphQL ETA retirement."""

from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import test_live_electric_freshness as fixtures
from test_live_electric_partial import _partial
from test_live_electric_regressions import _polling
from test_live_status import _live, _snapshot

_electric = fixtures._electric
_ETA = "remaining_charge_time_minutes"


class LiveElectricEtaRetirementTests(TestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(_electric, "monotonic", return_value=0))
        self.client = SimpleNamespace(_realtime_status_request_no="old")
        self.previous = _snapshot(ev_vehicle=True)
        self.window = _electric._PROVISIONAL_CHARGING_SECONDS
        self.charging = _partial(None, charge={"plugStatus": 40})
        self.stopped = _partial(None, charge={"plugStatus": 12})
        graphql_time = datetime.fromisoformat(fixtures._T2) + timedelta(seconds=60)
        self.graphql = _polling._with_graphql_ev_sample(
            {"payload": {"remainingChargeTime": 25}},
            section_times={"battery": None, "charging": graphql_time.isoformat()},
        )

    def full(self, electric, graphql=None):
        merged = {**electric["payload"], **(graphql or {"payload": {}})["payload"]}
        snapshot = replace(self.previous, status=_live.LexusAUStatus.from_payload({"payload": merged}))
        return _electric.reconcile_full_electric_status(self.client, snapshot)

    def test_retiring_graphql_eta_keeps_realtime_replay_cutoff(self):
        started = self.full(self.charging)
        old = _partial(fixtures._T1, charge={"remainingChargeTime": 30})
        _, values = _electric.accept_live_electric_status(self.client, started, [old])
        self.assertEqual(values[_ETA], 30)
        self.assertEqual(self.full(self.charging, self.graphql).status.remaining_charge_time_minutes, 25)

        self.clock.return_value = self.window
        self.full(self.stopped)
        self.clock.return_value += 1
        resumed = self.full(self.charging)
        self.assertEqual(resumed.status.plug_status, 40)
        self.assertIsNone(resumed.status.remaining_charge_time_minutes)

        accepted, values = _electric.accept_live_electric_status(self.client, resumed, [old])
        self.assertIsNone(accepted)
        self.assertIsNone(values[_ETA])
        fresh = _partial(fixtures._T2, charge={"remainingChargeTime": 20})
        _, values = _electric.accept_live_electric_status(self.client, resumed, [fresh])
        self.assertEqual(values[_ETA], 20)
        self.assertEqual(self.full(self.charging, self.graphql).status.remaining_charge_time_minutes, 20)

    def test_partial_full_polls_keep_rearmed_plug_until_deadline(self):
        self.assertEqual(self.full(self.charging, self.graphql).status.remaining_charge_time_minutes, 25)
        self.clock.return_value = self.window
        self.full(self.stopped)
        self.clock.return_value += 1
        self.assertEqual(self.full(self.charging).status.plug_status, 40)

        partial = _partial(None, charge={"chargeRemainingAmount": 65, "evTravelableDistance": 59})
        self.clock.return_value = 2 * self.window
        active = self.full(partial, self.graphql)
        self.assertEqual(active.status.plug_status, 40)
        self.assertEqual(active.status.battery_level, 65)
        self.assertEqual(active.status.ev_range, 59)
        self.assertIsNone(active.status.remaining_charge_time_minutes)

        self.clock.return_value += 1
        expired = self.full(partial, self.graphql)
        self.assertIsNone(expired.status.plug_status)
        self.assertEqual(expired.status.battery_level, 65)
        self.assertEqual(expired.status.ev_range, 59)
        self.assertIsNone(expired.status.remaining_charge_time_minutes)
