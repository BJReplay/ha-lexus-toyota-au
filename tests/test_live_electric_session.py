"""Regression tests for section timestamps, provisional EV fields and request progress."""

from dataclasses import replace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import test_live_electric_freshness as fixtures
from test_live_electric_partial import _partial
from test_live_electric_regressions import _client, _polling
from test_live_status import _live, _snapshot

_electric = fixtures._electric
_ENGINE = "/v1/remote/route/engine-status"
_T3 = "2026-12-24T02:01:56Z"
_T4 = "2026-12-24T02:02:56Z"


class LiveElectricSessionTests(IsolatedAsyncioTestCase):
    def new_client(self):
        client = object.__new__(_live.LexusAUBaseClient)
        client._realtime_status_request_no = "old"
        return client

    async def test_graphql_battery_and_charging_use_section_times_in_both_polls(self):
        for charging_time, plug in ((fixtures._T0, 40), (_T3, 45), (None, 40)):
            with self.subTest(charging_time=charging_time):
                graphql = _polling._normalize_polling_graphql({
                    "lastUpdateDateTime": _T4,
                    "telemetry": {"odo": {"value": 11612, "unit": "km"}},
                    "electric": {
                        "lastUpdateDateTime": fixtures._T1,
                        "battery": {
                            "chargeRemainingAmount": {"value": 64, "unit": "%"},
                            "travelableDistance": {"value": 57.2, "unit": "km"},
                        },
                        "charging": {"lastUpdateDateTime": charging_time, "connector": {"plugStatus": 45}},
                    },
                })
                fresh = fixtures._response(fixtures._T2, 68, 61)
                previous = _snapshot(ev_vehicle=True, plug_status=40)
                client = self.new_client()

                async def request(method, path, **kwargs):
                    if (method, path) == fixtures._GET_OLD:
                        return fresh
                    self.assertEqual((method, path), ("GET", _ENGINE))
                    return {"payload": {"vin": "TESTVIN", "status": "0"}}

                client._async_api_request = AsyncMock(side_effect=request)
                client._async_fetch_telemetry = AsyncMock(return_value={"payload": {}})
                client._toyota_graphql_telemetry = AsyncMock(return_value=graphql)
                focused = await _live.async_get_live_snapshot(client, previous, charging=True, engine_running=True)
                merged = _client._merge_payload_sections(graphql, fresh)
                full = _electric.reconcile_full_electric_status(self.new_client(), replace(
                    previous, status=_live.LexusAUStatus.from_payload(merged), electric_status=fresh,
                ))
                for snapshot in (focused, full):
                    self.assertEqual(snapshot.status.battery_level, 68)
                    self.assertEqual(snapshot.status.ev_range, 61)
                    self.assertEqual(snapshot.status.plug_status, plug)
                    self.assertEqual(snapshot.status.odometer, 11612)

    async def test_partial_verified_sample_retains_previously_published_plug_only(self):
        for focused in (False, True):
            with self.subTest(focused=focused):
                client = self.new_client()
                previous = _electric.reconcile_full_electric_status(client, _snapshot(ev_vehicle=True, plug_status=40))
                soc = _partial(fixtures._T1, charge={"chargeRemainingAmount": 65})
                unverified = _partial(None, charge={"evTravelableDistance": 87.4, "plugStatus": 45})
                if focused:
                    client._async_api_request = AsyncMock(return_value=soc)
                    updated = await _live.async_get_live_snapshot(client, previous, charging=True, engine_running=False)
                else:
                    raw = {"electricStatus": unverified["payload"]}
                    full = replace(previous, status=replace(previous.status, raw=raw, ev_range=87.4, plug_status=45), electric_status=soc)
                    updated = _electric.reconcile_full_electric_status(client, full)
                self.assertEqual(updated.status.plug_status, 40)
                self.assertEqual(updated.status.battery_level, 65)
                self.assertIsNone(updated.status.ev_range)

    def test_eta_only_survives_when_at_or_after_charging_restart(self):
        for time, expected in ((fixtures._T1, None), (fixtures._T2, 30), (_T3, 30)):
            with self.subTest(eta_time=time):
                for eta_first in (False, True):
                    client = self.new_client()
                    snapshot = _snapshot(ev_vehicle=True)
                    complete = _partial(fixtures._T0, charge={"plugStatus": 45})
                    restart = _partial(fixtures._T2, charge={"plugStatus": 40})
                    eta = _partial(time, charge={"remainingChargeTime": 30})
                    sequence = (complete, eta, restart) if eta_first else (complete, restart, eta)
                    for sample in sequence:
                        snapshot = _electric.reconcile_full_electric_status(client, replace(snapshot, electric_status=sample))
                    self.assertEqual(snapshot.status.plug_status, 40)
                    self.assertEqual(snapshot.status.remaining_charge_time_minutes, expected)

    async def test_advancing_soc_does_not_hide_missing_range_past_grace(self):
        client = self.new_client()
        previous = _snapshot(ev_vehicle=True, plug_status=40, ev_range=57.2)
        client._async_api_request = AsyncMock(side_effect=[
            fixtures._response(fixtures._T0),
            _partial(fixtures._T1, charge={"chargeRemainingAmount": 65}),
            _partial(fixtures._T2, charge={"chargeRemainingAmount": 66}),
            _partial(_T3, charge={"chargeRemainingAmount": 67}),
            fixtures._ACK, fixtures._response(_T4, 68, 61),
        ])
        with patch.object(_electric, "monotonic", return_value=0) as clock:
            for at in (0, 60, 120, 180):
                clock.return_value = at
                previous = await _live.async_get_live_snapshot(client, previous, charging=True, engine_running=False)
        self.assertEqual([call.args for call in client._async_api_request.await_args_list], [
            fixtures._GET_OLD, fixtures._GET_OLD, fixtures._GET_OLD, fixtures._GET_OLD, fixtures._POST, fixtures._GET_NEW,
        ])
        self.assertEqual(previous.status.battery_level, 68)
        self.assertEqual(previous.status.ev_range, 61)

    async def test_newly_observed_id_is_not_seeded_from_dedicated_full_endpoint(self):
        client = self.new_client()
        full = fixtures._response(fixtures._T2, 68, 61)
        del full["payload"]["realtimeStatusResult"]
        previous = replace(_snapshot(ev_vehicle=True, plug_status=40), electric_status=full)
        client._async_api_request = AsyncMock(side_effect=[
            fixtures._response(fixtures._T0), fixtures._response(fixtures._T1, 65, 58),
        ])
        for _ in range(2):
            previous = await _live.async_get_live_snapshot(client, previous, charging=True, engine_running=False)
            self.assertEqual(previous.status.battery_level, 68)
            self.assertEqual(previous.status.ev_range, 61)
        self.assertEqual([call.args for call in client._async_api_request.await_args_list], [fixtures._GET_OLD] * 2)
