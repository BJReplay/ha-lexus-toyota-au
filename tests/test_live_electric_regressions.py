"""Regression tests for EV source precedence, renewal and charge ETA."""

import importlib
from dataclasses import replace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import test_live_electric_freshness as fixtures
from test_live_electric_partial import _partial
from test_live_status import _live, _snapshot

_electric = fixtures._electric
_polling = importlib.import_module("custom_components.lexus_toyota_au.api.polling_client")
_client = importlib.import_module("custom_components.lexus_toyota_au.api.client")
_ENGINE = "/v1/remote/route/engine-status"


def _graphql(timestamp, battery, ev_range, plug=40):
    return _client._toyota_graphql_telemetry({
        "lastUpdateDateTime": timestamp,
        "electric": {
            "battery": {
                "chargeRemainingAmount": {"value": battery, "unit": "%"},
                "travelableDistance": {"value": ev_range, "unit": "km"},
            },
            "charging": {"connector": {"plugStatus": plug}},
        },
    })


class LiveElectricRegressionTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.sample = fixtures._response(fixtures._T0)
        self.previous = replace(
            _snapshot(ev_vehicle=True, plug_status=40, battery_level=64, ev_range=57.2, remaining_charge_time_minutes=100),
            electric_status=self.sample,
        )
        self.client = object.__new__(_live.LexusAUBaseClient)
        self.client._realtime_status_request_no = "old"
        self.clock = self.enterContext(patch.object(_electric, "monotonic", return_value=0))

    async def poll(self, previous=None, *, engine_running=False):
        return await _live.async_get_live_snapshot(
            self.client, previous or self.previous, charging=True, engine_running=engine_running
        )

    def request_sequence(self):
        return [call.args for call in self.client._async_api_request.await_args_list]

    async def test_focused_graphql_advances_ev_fields_despite_realtime_timeout(self):
        async def request(method, path, **kwargs):
            if (method, path) == fixtures._GET_OLD:
                raise TimeoutError("realtime read timed out")
            self.assertEqual(path, _ENGINE)
            return {"payload": {"vin": "TESTVIN", "status": "0"}}

        self.client._async_api_request = AsyncMock(side_effect=request)
        self.client._async_fetch_telemetry = AsyncMock(return_value={"payload": {"odometer": {"value": 11611}}})
        self.client._toyota_graphql_telemetry = AsyncMock(side_effect=[
            _graphql(fixtures._T2, 100, 87.4, plug=45),
            _graphql(fixtures._T1, 68, 61),
        ])
        first = await self.poll(engine_running=True)
        second = await self.poll(first, engine_running=True)
        for snapshot in (first, second):
            self.assertEqual(snapshot.status.battery_level, 100)
            self.assertEqual(snapshot.status.ev_range, 87.4)
            self.assertEqual(snapshot.status.plug_status, 45)
            self.assertEqual(snapshot.status.odometer, 11611)
            self.assertIsNone(snapshot.status.remaining_charge_time_minutes)
        self.assertNotIn(fixtures._POST, self.request_sequence())

    async def test_full_graphql_uses_its_own_timestamp_after_transport_merge(self):
        _electric.reconcile_full_electric_status(self.client, self.previous)
        with patch.object(_polling.LexusAUClient, "_toyota_graphql_telemetry", new_callable=AsyncMock) as fetch:
            fetch.return_value = _graphql(fixtures._T1, 68, 61)
            transport = object.__new__(_polling.LexusAUPollingClient)
            graphql = await transport._toyota_graphql_telemetry()
        merged = _client._merge_payload_sections({"payload": {"lastTimestamp": fixtures._T0}}, graphql)
        merged = _client._merge_payload_sections(merged, self.sample)
        full = replace(self.previous, status=_live.LexusAUStatus.from_payload(merged))
        self.assertEqual(full.status.raw["lastTimestamp"], fixtures._T0)
        updated = _electric.reconcile_full_electric_status(self.client, full)
        self.assertEqual(updated.status.battery_level, 68)
        self.assertEqual(updated.status.ev_range, 61)
        self.assertEqual(updated.status.plug_status, 40)
        self.assertIs(updated.electric_status, self.sample)

    async def test_persistent_bad_timestamp_renews_only_after_cooldown(self):
        invalid = fixtures._response("invalid", 100, 87.4, plug=45)
        self.client._async_api_request = AsyncMock(side_effect=[
            self.sample, fixtures._ACK, invalid, invalid, invalid, fixtures._ACK, fixtures._response(fixtures._T1, 68, 61),
        ])
        first = await self.poll()
        self.clock.return_value = 60
        second = await self.poll(first)
        self.assertEqual(second.status.battery_level, 64)
        self.assertEqual(second.status.plug_status, 40)
        self.assertEqual(self.request_sequence(), [fixtures._GET_OLD, fixtures._POST, fixtures._GET_NEW, fixtures._GET_NEW])
        self.clock.return_value = _electric.EV_REQUEST_COOLDOWN_SECONDS
        updated = await self.poll(second)
        self.assertEqual(updated.status.battery_level, 68)
        self.assertEqual(self.request_sequence(), [
            fixtures._GET_OLD, fixtures._POST, fixtures._GET_NEW, fixtures._GET_NEW,
            fixtures._GET_NEW, fixtures._POST, fixtures._GET_NEW,
        ])

    async def test_connector_only_sample_does_not_prevent_renewal(self):
        self.client._async_api_request = AsyncMock(side_effect=[
            _partial(fixtures._T1, charge={"connectorStatus": 5, "plugInHistory": 33}),
            fixtures._ACK,
            fixtures._response(fixtures._T2, 68, 61),
        ])
        updated = await self.poll()
        self.assertEqual(updated.status.connector_status, 5)
        self.assertEqual(updated.status.battery_level, 68)
        self.assertEqual(updated.status.ev_range, 61)
        self.assertEqual(self.request_sequence(), [fixtures._GET_OLD, fixtures._POST, fixtures._GET_NEW])

    async def test_completion_clears_eta_in_both_arrival_orders(self):
        eta = _partial(fixtures._T2, charge={"remainingChargeTime": 30})
        complete = fixtures._response(fixtures._T1, 100, 87.4, plug=45)
        for sequence in ((eta, complete), (complete, eta)):
            with self.subTest(eta_first=sequence[0] is eta):
                self.client = object.__new__(_live.LexusAUBaseClient)
                self.client._realtime_status_request_no = "old"
                self.client._async_api_request = AsyncMock(side_effect=[
                    self.sample, fixtures._ACK, fixtures._PENDING, *sequence,
                ])
                self.clock.return_value = 0
                updated = await self.poll()
                for current in (30, 60):
                    self.clock.return_value = current
                    updated = await self.poll(updated)
                self.assertEqual(updated.status.plug_status, 45)
                self.assertIsNone(updated.status.remaining_charge_time_minutes)

    async def test_new_charging_session_can_publish_an_eta_after_completion(self):
        self.client._async_api_request = AsyncMock(side_effect=[
            fixtures._response(fixtures._T1, 100, 87.4, plug=45),
            _partial(fixtures._T2, charge={"plugStatus": 40, "chargeRemainingAmount": 80, "remainingChargeTime": 42}),
        ])
        complete = await self.poll()
        self.assertIsNone(complete.status.remaining_charge_time_minutes)
        charging = await self.poll(complete)
        self.assertEqual(charging.status.plug_status, 40)
        self.assertEqual(charging.status.remaining_charge_time_minutes, 42)
