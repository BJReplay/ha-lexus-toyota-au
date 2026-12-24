"""Regression coverage for EV publication and request-ID progress."""

from dataclasses import replace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import test_live_electric_freshness as fixtures
from test_live_electric_partial import _partial
from test_live_electric_regressions import _client, _graphql, _polling
from test_live_status import _live, _snapshot

_electric = fixtures._electric
_ENGINE = "/v1/remote/route/engine-status"


class LiveElectricPublicationTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = object.__new__(_live.LexusAUBaseClient)
        self.client._realtime_status_request_no = "old"
        self.clock = self.enterContext(patch.object(_electric, "monotonic", return_value=0))

    def snapshot(self, electric, **status):
        return replace(_snapshot(ev_vehicle=True, **status), electric_status=electric)

    async def poll(self, previous, *, driving=False):
        return await _live.async_get_live_snapshot(self.client, previous, charging=True, engine_running=driving)

    def request_sequence(self):
        return [call.args for call in self.client._async_api_request.await_args_list if call.args[1] != _ENGINE]

    async def test_invalid_graphql_range_does_not_leak_into_focused_or_full_snapshot(self):
        sample = _partial(fixtures._T0, charge={"chargeRemainingAmount": 64, "plugStatus": 40})
        previous = self.snapshot(sample, battery_level=64, plug_status=40)
        graphql = _polling._with_graphql_ev_sample({"payload": {
            "lastTimestamp": "invalid", "evTravelableDistance": {"value": 87.4, "unit": "km"},
            "evDistanceUnit": "km", "odo": {"value": 11612, "unit": "km"},
        }})

        async def request(method, path, **kwargs):
            if (method, path) == fixtures._GET_OLD:
                raise TimeoutError("realtime GET timed out")
            self.assertEqual(path, _ENGINE)
            return {"payload": {"vin": "TESTVIN", "status": "0"}}

        self.client._async_api_request = AsyncMock(side_effect=request)
        self.client._async_fetch_telemetry = AsyncMock(return_value={"payload": {}})
        self.client._toyota_graphql_telemetry = AsyncMock(return_value=graphql)
        focused = await self.poll(previous, driving=True)
        merged = _client._merge_payload_sections(graphql, sample)
        full = replace(previous, status=_live.LexusAUStatus.from_payload(merged))
        self.assertEqual(full.status.ev_range, 87.4)
        full = _electric.reconcile_full_electric_status(self.client, full)
        for snapshot in (focused, full):
            self.assertEqual(snapshot.status.battery_level, 64)
            self.assertEqual(snapshot.status.plug_status, 40)
            self.assertEqual(snapshot.status.odometer, 11612)
            self.assertIsNone(snapshot.status.ev_range)
            self.assertIsNone(snapshot.status.ev_range_unit)

    async def test_cold_start_invalid_acquisition_eventually_renews(self):
        previous = self.snapshot(None, plug_status=40)
        invalid = fixtures._response(None)
        self.client._async_api_request = AsyncMock(side_effect=[
            invalid, invalid, invalid, fixtures._ACK, fixtures._response(fixtures._T1, 68, 61),
        ])
        first = await self.poll(previous)
        self.clock.return_value = 59
        second = await self.poll(first)
        self.assertEqual(self.request_sequence(), [fixtures._GET_OLD, fixtures._GET_OLD])
        self.clock.return_value = 60
        updated = await self.poll(second)
        self.assertEqual(updated.status.battery_level, 68)
        self.assertEqual(self.request_sequence(), [fixtures._GET_OLD, fixtures._GET_OLD, fixtures._GET_OLD, fixtures._POST, fixtures._GET_NEW])

    def test_newer_eta_survives_out_of_order_charging_restart_in_full_snapshot(self):
        complete = fixtures._response(fixtures._T0, 100, 87.4, plug=45)
        seeded = _electric.reconcile_full_electric_status(self.client, self.snapshot(complete))
        self.assertIsNone(seeded.status.remaining_charge_time_minutes)
        restart = _partial(fixtures._T1, charge={"plugStatus": 40, "remainingChargeTime": 42})
        eta = _partial(fixtures._T2, charge={"remainingChargeTime": 30})
        full = replace(seeded, status=replace(seeded.status, raw={"electricStatus": restart["payload"]}), electric_status=eta)
        updated = _electric.reconcile_full_electric_status(self.client, full)
        self.assertEqual(updated.status.plug_status, 40)
        self.assertEqual(updated.status.remaining_charge_time_minutes, 30)

    async def test_lagging_but_progressing_realtime_id_is_not_replaced(self):
        previous = self.snapshot(fixtures._response(fixtures._T0), battery_level=64, plug_status=40)
        t3 = "2026-12-24T02:01:56Z"
        t4 = "2026-12-24T02:02:56Z"
        seed_graphql = _polling._with_graphql_ev_sample(_graphql(fixtures._T1, 68, 61))
        previous = replace(previous, status=replace(previous.status, raw=seed_graphql["payload"]))
        previous = _electric.reconcile_full_electric_status(self.client, previous)
        realtime = iter((
            fixtures._response(fixtures._T1, 65, 58),
            fixtures._response(fixtures._T2, 66, 59),
            fixtures._response(t3, 67, 60),
        ))

        async def request(method, path, **kwargs):
            if (method, path) == fixtures._GET_OLD:
                return next(realtime)
            self.assertEqual((method, path), ("GET", _ENGINE))
            return {"payload": {"vin": "TESTVIN", "status": "0"}}

        self.client._async_api_request = AsyncMock(side_effect=request)
        self.client._async_fetch_telemetry = AsyncMock(return_value={"payload": {}})
        self.client._toyota_graphql_telemetry = AsyncMock(side_effect=[
            _graphql(fixtures._T2, 69, 62), _graphql(t3, 70, 63), _graphql(t4, 71, 64),
        ])
        for index in range(3):
            self.clock.return_value = index * _electric.EV_REQUEST_COOLDOWN_SECONDS
            previous = await self.poll(previous, driving=True)
            self.assertEqual(previous.status.battery_level, 69 + index)
            self.assertEqual(previous.status.ev_range, 62 + index)
        self.assertEqual(self.request_sequence(), [fixtures._GET_OLD] * 3)
