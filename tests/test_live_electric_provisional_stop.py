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

    async def focused_replacement(self, previous, replacement, *, stop=12):
        state = _electric._state(self.client, previous.vehicle.vin)
        request_no = self.client._realtime_status_request_no
        state.request_no = request_no
        state.invalid_acquisition_since = (
            request_no,
            self.clock.return_value - _electric._INVALID_ACQUISITION_GRACE_SECONDS,
        )
        self.client._async_api_request = AsyncMock(side_effect=[
            _partial(None, charge={"plugStatus": stop}),
            {"payload": {"appRequestNo": "new"}},
            replacement,
        ])
        result = await _live.async_get_live_snapshot(self.client, previous, charging=True, engine_running=False)
        self.assertEqual([call.args[0] for call in self.client._async_api_request.await_args_list], ["GET", "POST", "GET"])
        return result

    async def test_focused_replacement_uses_last_explicit_plug_and_replacement_soc(self):
        for replacement_plug in (None, 40, 45):
            with self.subTest(replacement_plug=replacement_plug):
                resumed = self.rearm()
                state = _electric._state(self.client, resumed.vehicle.vin)
                deadline = state.provisional_charging_until
                self.clock.return_value += 1
                charge = {"chargeRemainingAmount": 65}
                if replacement_plug is not None:
                    charge["plugStatus"] = replacement_plug
                result = await self.focused_replacement(resumed, _partial(None, charge=charge))
                self.assertEqual(result.status.plug_status, 12 if replacement_plug is None else replacement_plug)
                self.assertEqual(result.status.battery_level, 65)
                self.assertIsNone(result.status.remaining_charge_time_minutes)
                self.assertNotIn("plug_status", state.acquired_at)
                self.assertFalse(state.provisional_stop_observed)
                self.assertEqual(state.provisional_charging_until, deadline)

    async def test_focused_omission_does_not_lose_stop_at_expiry(self):
        resumed = self.rearm()
        state = _electric._state(self.client, resumed.vehicle.vin)
        self.clock.return_value = state.provisional_charging_until
        stopped = await self.focused_replacement(resumed, _partial(None, charge={"chargeRemainingAmount": 65}))
        self.assertEqual(stopped.status.plug_status, 12)
        self.assertTrue(state.provisional_stop_observed)
        self.clock.return_value += 1
        restarted = self.full(_partial(None, charge={"plugStatus": 40}))
        self.assertEqual(restarted.status.plug_status, 40)
        self.assertEqual(state.provisional_charging_until, self.clock.return_value + self.window)
        self.assertIsNone(restarted.status.remaining_charge_time_minutes)

    async def test_focused_replacement_does_not_override_verified_plug(self):
        resumed = self.rearm()
        state = _electric._state(self.client, resumed.vehicle.vin)
        verified = _partial(fixtures._T2, charge={"plugStatus": 40, "chargeRemainingAmount": 60})
        _electric.accept_live_electric_status(self.client, resumed, [verified])
        self.clock.return_value += 1
        result = await self.focused_replacement(resumed, _partial(None, charge={"chargeRemainingAmount": 65}))
        self.assertEqual(result.status.plug_status, 40)
        self.assertEqual(result.status.battery_level, 60)
        self.assertEqual(state.acquired_at["plug_status"], datetime.fromisoformat(fixtures._T2))
        self.assertFalse(state.provisional_stop_observed)

    async def test_full_poll_without_plug_does_not_restore_charging_after_focused_stop(self):
        for replacement in (False, True):
            with self.subTest(replacement=replacement):
                resumed = self.rearm()
                state = _electric._state(self.client, resumed.vehicle.vin)
                deadline = state.provisional_charging_until
                self.clock.return_value += 1
                if replacement:
                    stopped = await self.focused_replacement(
                        resumed, _partial(None, charge={"chargeRemainingAmount": 65}),
                    )
                    self.assertEqual(stopped.status.plug_status, 12)
                    self.assertEqual(stopped.status.battery_level, 65)
                else:
                    self.client._async_api_request = AsyncMock(
                        return_value=_partial(None, charge={"plugStatus": 45}),
                    )
                    stopped = await _live.async_get_live_snapshot(
                        self.client, resumed, charging=True, engine_running=False,
                    )
                    self.assertEqual(stopped.status.plug_status, 45)

                self.clock.return_value += 1
                partial = self.full(_partial(None, charge={"chargeRemainingAmount": 66}))
                self.assertIsNone(partial.status.plug_status)
                self.assertEqual(partial.status.battery_level, 66)
                self.assertIsNone(partial.status.remaining_charge_time_minutes)
                self.assertEqual(state.provisional_charging_until, deadline)
                self.assertFalse(state.provisional_stop_observed)
                self.assertNotIn("plug_status", state.acquired_at)
