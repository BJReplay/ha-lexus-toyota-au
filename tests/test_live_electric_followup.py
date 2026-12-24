"""Regression coverage for EV cold start, split sources, and a late completion."""

from dataclasses import replace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import test_live_electric_freshness as fixtures
from test_live_electric_partial import _partial
from test_live_electric_regressions import _client, _polling
from test_live_status import _live, _snapshot

_electric = fixtures._electric
_ENGINE = ("GET", "/v1/remote/route/engine-status")
_T3 = "2026-12-24T02:01:56Z"
_T4 = "2026-12-24T02:02:56Z"


class LiveElectricFollowupTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = object.__new__(_live.LexusAUBaseClient)
        self.client._realtime_status_request_no = "old"

    async def test_first_full_snapshot_bootstraps_charging_without_unverified_range(self):
        soc = _partial(fixtures._T1, charge={"chargeRemainingAmount": 65})
        route = {"payload": {"electricStatus": _partial(
            None, charge={"plugStatus": 40, "evTravelableDistance": 87.4}
        )["payload"]}}
        raw = _client._merge_payload_sections(route, soc)
        initial = replace(
            _snapshot(ev_vehicle=True), status=_live.LexusAUStatus.from_payload(raw), electric_status=soc
        )
        self.assertEqual(initial.status.plug_status, 40)
        self.assertEqual(initial.status.ev_range, 87.4)
        published = _electric.reconcile_full_electric_status(self.client, initial)
        self.assertEqual(published.status.plug_status, 40)
        self.assertEqual(published.status.battery_level, 65)
        self.assertIsNone(published.status.ev_range)

        # The coordinator enters charging mode on exactly this plug status.
        self.client._async_api_request = AsyncMock(return_value=fixtures._response(fixtures._T2, 100, 87.4, plug=45))
        updated = await _live.async_get_live_snapshot(
            self.client, published, charging=published.status.plug_status == 40, engine_running=False
        )
        self.assertEqual(updated.status.plug_status, 45)
        self.assertEqual(updated.status.ev_range, 87.4)
        self.assertEqual([call.args for call in self.client._async_api_request.await_args_list], [fixtures._GET_OLD])

    async def test_graphql_only_range_does_not_make_a_progressing_realtime_id_stall(self):
        times = (fixtures._T0, fixtures._T1, fixtures._T2, _T3)
        realtime = iter(_partial(t, charge={"chargeRemainingAmount": 64 + i}) for i, t in enumerate(times))

        async def request(method, path, **kwargs):
            if (method, path) == fixtures._GET_OLD:
                return next(realtime)
            self.assertEqual((method, path), _ENGINE)
            return {"payload": {"vin": "TESTVIN", "status": "0"}}

        self.client._async_api_request = AsyncMock(side_effect=request)
        self.client._async_fetch_telemetry = AsyncMock(return_value={"payload": {}})
        self.client._toyota_graphql_telemetry = AsyncMock(side_effect=[
            _polling._normalize_polling_graphql({"electric": {
                "lastUpdateDateTime": t, "battery": {"travelableDistance": {"value": 57 + i, "unit": "km"}}
            }})
            for i, t in enumerate(times)
        ])
        previous = _snapshot(ev_vehicle=True, plug_status=40)
        with patch.object(_electric, "monotonic", return_value=0) as clock:
            for i in range(len(times)):
                clock.return_value = i * 60
                previous = await _live.async_get_live_snapshot(self.client, previous, charging=True, engine_running=True)
                self.assertEqual(previous.status.battery_level, 64 + i)
                self.assertEqual(previous.status.ev_range, 57 + i)
        electric_calls = [call.args for call in self.client._async_api_request.await_args_list if call.args != _ENGINE]
        self.assertEqual(electric_calls, [fixtures._GET_OLD] * len(times))

    def test_late_completion_clears_old_eta_without_rolling_back_charging(self):
        old_eta_time = "2026-12-24T01:59:26Z"
        charging = _partial(fixtures._T0, charge={"plugStatus": 40})
        old_eta = _partial(old_eta_time, charge={"remainingChargeTime": 48})
        restart = _partial(fixtures._T2, charge={"plugStatus": 40})
        completion = _partial(fixtures._T1, charge={"plugStatus": 45})
        fresh_eta = _partial(_T3, charge={"remainingChargeTime": 25})
        later_charging = _partial(_T4, charge={"plugStatus": 40})
        snapshot = _snapshot(ev_vehicle=True)
        sequence = (charging, old_eta, restart, completion, fresh_eta, later_charging, completion)
        for sample, expected in zip(sequence, (None, 48, 48, None, 25, 25, 25), strict=True):
            snapshot = _electric.reconcile_full_electric_status(self.client, replace(snapshot, electric_status=sample))
            self.assertEqual(snapshot.status.plug_status, 40)
            self.assertEqual(snapshot.status.remaining_charge_time_minutes, expected)
