"""An explicit plug observation takes precedence over provisional carry-forward."""

from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import test_live_electric_freshness as fixtures
from test_live_electric_partial import _partial
from test_live_electric_regressions import _polling
from test_live_status import _live, _snapshot

_electric = fixtures._electric


class LiveElectricProvisionalStopTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = self.enterContext(patch.object(_electric, "monotonic", return_value=0))
        self.client = SimpleNamespace(_realtime_status_request_no="old")
        self.previous = _snapshot(ev_vehicle=True)
        self.window = _electric._PROVISIONAL_CHARGING_SECONDS

    def full(self, electric, graphql=None):
        raw = {**electric["payload"], **(graphql or {"payload": {}})["payload"]}
        snapshot = replace(self.previous, status=_live.LexusAUStatus.from_payload({"payload": raw}))
        return _electric.reconcile_full_electric_status(self.client, snapshot)

    def rearm(self):
        self.clock.return_value = 0
        self.client = SimpleNamespace(_realtime_status_request_no="old")
        charging = _partial(None, charge={"plugStatus": 40})
        graphql = _polling._with_graphql_ev_sample(
            {"payload": {"remainingChargeTime": 25}},
            section_times={"battery": None, "charging": datetime.fromisoformat(fixtures._T2).isoformat()},
        )
        self.assertEqual(self.full(charging, graphql).status.remaining_charge_time_minutes, 25)
        self.clock.return_value = self.window
        self.full(_partial(None, charge={"plugStatus": 12}))
        self.clock.return_value += 1
        resumed = self.full(charging)
        self.assertEqual(resumed.status.plug_status, 40)
        self.assertIsNone(resumed.status.remaining_charge_time_minutes)
        return resumed

    def test_full_carries_missing_plug_but_publishes_explicit_stop(self):
        for stop in (12, 45):
            with self.subTest(stop=stop):
                resumed = self.rearm()
                state = _electric._state(self.client, resumed.vehicle.vin)
                deadline = state.provisional_charging_until
                self.clock.return_value += 1
                partial = self.full(_partial(None, charge={"chargeRemainingAmount": 65}))
                self.assertEqual(partial.status.plug_status, 40)
                self.assertEqual(partial.status.battery_level, 65)

                result = self.full(_partial(None, charge={"plugStatus": stop}))
                self.assertEqual(result.status.plug_status, stop)
                self.assertIsNone(result.status.remaining_charge_time_minutes)
                self.assertNotIn("plug_status", state.acquired_at)
                self.assertFalse(state.provisional_stop_observed)
                self.assertEqual(state.provisional_charging_until, deadline)
                self.clock.return_value = deadline
                repeated = self.full(_partial(None, charge={"plugStatus": 40}))
                self.assertIsNone(repeated.status.plug_status)

    async def test_focused_publishes_explicit_stop_without_extending_window(self):
        resumed = self.rearm()
        state = _electric._state(self.client, resumed.vehicle.vin)
        deadline = state.provisional_charging_until
        self.clock.return_value += 1
        self.client._async_api_request = AsyncMock(return_value=_partial(None, charge={"plugStatus": 45}))
        stopped = await _live.async_get_live_snapshot(self.client, resumed, charging=True, engine_running=False)
        self.assertEqual(stopped.status.plug_status, 45)
        self.assertIsNone(stopped.status.remaining_charge_time_minutes)
        self.assertNotIn("plug_status", state.acquired_at)
        self.assertFalse(state.provisional_stop_observed)
        self.assertEqual(state.provisional_charging_until, deadline)
