"""Regression coverage for provisional plug state, late ETA and ID turnover."""

from dataclasses import replace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import test_live_electric_freshness as fixtures
from test_live_electric_partial import _partial
from test_live_electric_regressions import _polling
from test_live_status import _live, _snapshot

_electric = fixtures._electric
_ENGINE = ("GET", "/v1/remote/route/engine-status")
_GET_THIRD = ("GET", "/oneapi/v3/electric/status?realtime-status=third")
_T3 = "2026-12-24T02:01:56Z"
_T4 = "2026-12-24T02:02:56Z"


class LiveElectricBoundaryTests(IsolatedAsyncioTestCase):
    def new_client(self):
        client = object.__new__(_live.LexusAUBaseClient)
        client._realtime_status_request_no = "old"
        return client

    def test_untimestamped_stop_does_not_override_known_plug(self):
        soc = _partial(fixtures._T1, charge={"chargeRemainingAmount": 65})
        for stop in (12, 36, 45):
            for verified in (False, True):
                with self.subTest(stop=stop, verified=verified), patch.object(_electric, "monotonic", return_value=0):
                    client = self.new_client()
                    sample = fixtures._response(fixtures._T1, 65) if verified else soc
                    first = replace(_snapshot(ev_vehicle=True, plug_status=40), electric_status=sample)
                    first = _electric.reconcile_full_electric_status(client, first)
                    self.assertEqual(first.status.plug_status, 40)
                    next_full = replace(first, status=replace(first.status, plug_status=stop), electric_status=soc)
                    published = _electric.reconcile_full_electric_status(client, next_full)
                    self.assertEqual(published.status.plug_status, 40)
                    self.assertEqual(published.status.battery_level, 65)
                    fresh_stop = _partial(fixtures._T2, charge={"plugStatus": stop})
                    verified_stop = _electric.reconcile_full_electric_status(client, replace(next_full, electric_status=fresh_stop))
                    self.assertEqual(verified_stop.status.plug_status, stop)
                    self.assertEqual(verified_stop.status.battery_level, 65)

    async def test_provisional_charging_expires_without_a_verified_plug(self):
        client = self.new_client()
        soc = _partial(fixtures._T1, charge={"chargeRemainingAmount": 65})
        initial = replace(_snapshot(ev_vehicle=True, plug_status=40), electric_status=soc)
        with patch.object(_electric, "monotonic", return_value=0) as clock:
            first = _electric.reconcile_full_electric_status(client, initial)
            self.assertEqual(first.status.plug_status, 40)
            clock.return_value = _electric._PROVISIONAL_CHARGING_SECONDS - 1
            completed = replace(initial, status=replace(initial.status, plug_status=45))
            repeated = _electric.reconcile_full_electric_status(client, completed)
            self.assertEqual(repeated.status.plug_status, 40)
            clock.return_value += 1
            client._async_api_request = AsyncMock(return_value=_partial(fixtures._T2, charge={"chargeRemainingAmount": 66}))
            expired = await _live.async_get_live_snapshot(client, repeated, charging=True, engine_running=False)
            self.assertIsNone(expired.status.plug_status)
            self.assertEqual(expired.status.battery_level, 66)
            self.assertIsNone(_electric.reconcile_full_electric_status(client, initial).status.plug_status)
            self.assertIsNone(_electric.reconcile_full_electric_status(client, completed).status.plug_status)

    def test_late_completion_preserves_eta_after_first_restart_observation(self):
        client = self.new_client()
        snapshot = _snapshot(ev_vehicle=True)
        for timestamp, charge in (
            (fixtures._T0, {"plugStatus": 40}),
            (fixtures._T2, {"plugStatus": 40}),
            (_T3, {"remainingChargeTime": 25}),
            (_T4, {"plugStatus": 40}),
            (fixtures._T1, {"plugStatus": 45}),
        ):
            snapshot = _electric.reconcile_full_electric_status(
                client, replace(snapshot, electric_status=_partial(timestamp, charge=charge))
            )
        self.assertEqual(snapshot.status.plug_status, 40)
        self.assertEqual(snapshot.status.remaining_charge_time_minutes, 25)

    async def test_id_turnover_recovers_missing_range_unless_graphql_keeps_it_fresh(self):
        for graphql_supplies_range in (False, True):
            with self.subTest(graphql_supplies_range=graphql_supplies_range):
                await self.check_id_turnover(graphql_supplies_range)

    async def check_id_turnover(self, graphql_supplies_range):
        client = self.new_client()
        first = fixtures._response(fixtures._T0)
        times = (fixtures._T1, fixtures._T2, _T3)
        new_samples = iter(_partial(t, charge={"chargeRemainingAmount": 65 + i}) for i, t in enumerate(times))
        acknowledgements = iter((fixtures._ACK, {"payload": {"appRequestNo": "third"}}))

        async def request(method, path, **kwargs):
            call = (method, path)
            if call == fixtures._GET_OLD:
                return first
            if call == fixtures._POST:
                return next(acknowledgements)
            if call == fixtures._GET_NEW:
                return next(new_samples)
            if call == _GET_THIRD:
                return fixtures._response(_T4, 68, 61)
            self.assertEqual(call, _ENGINE)
            return {"payload": {"vin": "TESTVIN", "status": "0"}}

        client._async_api_request = AsyncMock(side_effect=request)
        client._async_fetch_telemetry = AsyncMock(return_value={"payload": {}})
        client._toyota_graphql_telemetry = AsyncMock(side_effect=[None] + [
            _polling._normalize_polling_graphql({"electric": {
                "lastUpdateDateTime": t, "battery": {"travelableDistance": {"value": 58 + i, "unit": "km"}}
            }}) if graphql_supplies_range else None
            for i, t in enumerate(times)
        ])
        previous = _snapshot(ev_vehicle=True, plug_status=40)
        with patch.object(_electric, "monotonic", return_value=0) as clock:
            for at in (0, 60, 120, 180):
                clock.return_value = at
                previous = await _live.async_get_live_snapshot(client, previous, charging=True, engine_running=True)
        observed = [call.args for call in client._async_api_request.await_args_list if call.args != _ENGINE]
        expected = [fixtures._GET_OLD, fixtures._GET_OLD, fixtures._POST, fixtures._GET_NEW, fixtures._GET_NEW, fixtures._GET_NEW]
        if not graphql_supplies_range:
            expected.extend((fixtures._POST, _GET_THIRD))
        self.assertEqual(observed, expected)
        self.assertEqual(previous.status.battery_level, 67 if graphql_supplies_range else 68)
        self.assertEqual(previous.status.ev_range, 60 if graphql_supplies_range else 61)
