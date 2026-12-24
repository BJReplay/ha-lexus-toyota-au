"""Regression coverage for failed realtime IDs and partial charge samples."""

from dataclasses import replace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import test_live_electric_freshness as fixtures
from test_live_status import _live, _snapshot

_electric = fixtures._electric
_ENGINE = "/v1/remote/route/engine-status"


def _partial(timestamp, *, charge=None, temperature=None):
    vehicle = {"acquisitionDatetime": timestamp}
    if charge is not None:
        vehicle["chargeInfo"] = charge
    if temperature is not None:
        vehicle["remoteHvacInfo"] = {"temperaturelevel": temperature}
    return {"payload": {"realtimeStatusResult": {"status": 0}, "vehicleInfo": vehicle}}


class LiveElectricPartialTests(IsolatedAsyncioTestCase):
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

    async def test_invalid_cached_result_renews_then_reuses_new_id(self):
        for invalid in ({"payload": {}}, {"payload": {"realtimeStatusResult": {"status": 17}}}):
            with self.subTest(invalid=invalid):
                self.client = object.__new__(_live.LexusAUBaseClient)
                self.client._realtime_status_request_no = "old"
                self.client._async_api_request = AsyncMock(side_effect=[
                    invalid, fixtures._ACK, fixtures._response(fixtures._T1, 65), fixtures._response(fixtures._T2, 66),
                ])
                updated = await self.poll()
                self.assertEqual(updated.status.battery_level, 65)
                updated = await self.poll(updated)
                self.assertEqual(updated.status.battery_level, 66)
                self.assertEqual(self.request_sequence(), [fixtures._GET_OLD, fixtures._POST, fixtures._GET_NEW, fixtures._GET_NEW])

    async def test_invalid_replacement_id_obeys_cooldown(self):
        self.client._async_api_request = AsyncMock(side_effect=[
            {"payload": {}}, fixtures._ACK, {"payload": {}}, fixtures._ACK, fixtures._response(fixtures._T1, 65),
        ])
        updated = await self.poll()
        self.assertEqual(updated.status.battery_level, 64)
        self.assertIsNone(self.client._realtime_status_request_no)
        self.clock.return_value = 60
        updated = await self.poll(updated)
        self.assertEqual(updated.status.plug_status, 40)
        self.assertEqual(self.request_sequence(), [fixtures._GET_OLD, fixtures._POST, fixtures._GET_NEW])
        self.clock.return_value = _electric.EV_REQUEST_COOLDOWN_SECONDS
        updated = await self.poll(updated)
        self.assertEqual(updated.status.battery_level, 65)
        self.assertEqual(self.request_sequence(), [fixtures._GET_OLD, fixtures._POST, fixtures._GET_NEW, fixtures._POST, fixtures._GET_NEW])

    async def test_replacement_and_later_cached_read_failures_keep_successful_telemetry(self):
        failures = iter((TimeoutError("replacement timeout"), _electric.LexusAURequestError("rate limit", status_code=429)))

        async def request(method, path, **kwargs):
            if (method, path) == fixtures._GET_OLD:
                return self.sample
            if (method, path) == fixtures._POST:
                return fixtures._ACK
            if (method, path) == fixtures._GET_NEW:
                raise next(failures)
            self.assertEqual(path, _ENGINE)
            return {"payload": {"vin": "TESTVIN", "status": "0"}}

        self.client._async_api_request = AsyncMock(side_effect=request)
        self.client._async_fetch_telemetry = AsyncMock(side_effect=[
            {"payload": {"odometer": {"value": 11611, "unit": "km"}}},
            {"payload": {"odometer": {"value": 11612, "unit": "km"}}},
        ])
        self.client._toyota_graphql_telemetry = AsyncMock(return_value=None)
        first = await self.poll(engine_running=True)
        self.clock.return_value = 60
        second = await self.poll(first, engine_running=True)
        for snapshot, odometer in ((first, 11611), (second, 11612)):
            self.assertEqual(snapshot.status.battery_level, 64)
            self.assertEqual(snapshot.status.ev_range, 57.2)
            self.assertEqual(snapshot.status.plug_status, 40)
            self.assertEqual(snapshot.status.odometer, odometer)
        self.assertEqual(
            [call for call in self.request_sequence() if call[1] != _ENGINE],
            [fixtures._GET_OLD, fixtures._POST, fixtures._GET_NEW, fixtures._GET_NEW],
        )

    async def test_cached_read_auth_and_permission_errors_still_propagate(self):
        for failure in (
            _electric.LexusAUAuthError("expired credentials"),
            _electric.LexusAURequestError("forbidden", status_code=403),
        ):
            with self.subTest(failure=failure):
                self.client._async_api_request = AsyncMock(side_effect=failure)
                with self.assertRaises(type(failure)) as raised:
                    await self.poll()
                self.assertIs(raised.exception, failure)
                self.assertEqual(self.request_sequence(), [fixtures._GET_OLD])

    async def test_newer_hvac_sample_does_not_block_charge_completion_on_same_poll(self):
        self.client._async_api_request = AsyncMock(side_effect=[
            _partial(fixtures._T2, temperature=30),
            fixtures._ACK,
            fixtures._response(fixtures._T1, 100, 87.4, plug=45),
        ])
        updated = await self.poll()
        self.assertEqual(updated.status.interior_temperature, 30)
        self.assertEqual(updated.status.battery_level, 100)
        self.assertEqual(updated.status.plug_status, 45)
        self.assertIsNone(updated.status.remaining_charge_time_minutes)
        self.assertEqual(self.request_sequence(), [fixtures._GET_OLD, fixtures._POST, fixtures._GET_NEW])

    async def test_partial_charge_sample_does_not_advance_omitted_fields(self):
        self.client._async_api_request = AsyncMock(side_effect=[
            _partial(fixtures._T2, charge={"chargeRemainingAmount": 100}),
            _partial(fixtures._T1, charge={"chargeRemainingAmount": 98, "evTravelableDistance": 87.4, "plugStatus": 45}),
        ])
        first = await self.poll()
        self.assertEqual(first.status.battery_level, 100)
        self.assertEqual(first.status.ev_range, 57.2)
        self.assertEqual(first.status.plug_status, 40)
        updated = await self.poll(first)
        self.assertEqual(updated.status.battery_level, 100)
        self.assertEqual(updated.status.ev_range, 87.4)
        self.assertEqual(updated.status.plug_status, 45)
        self.assertIsNone(updated.status.remaining_charge_time_minutes)
        self.assertEqual(self.request_sequence(), [fixtures._GET_OLD, fixtures._GET_OLD])

    def test_full_refresh_combines_partial_sources_without_losing_freshness(self):
        seeded = _electric.reconcile_full_electric_status(self.client, self.previous)
        route = fixtures._response(fixtures._T1, 100, 87.4, plug=45)["payload"]
        dedicated = _partial(fixtures._T2, temperature=30)
        full = replace(seeded, status=replace(seeded.status, raw={"electricStatus": route}), electric_status=dedicated)
        updated = _electric.reconcile_full_electric_status(self.client, full)
        self.assertEqual(updated.status.battery_level, 100)
        self.assertEqual(updated.status.ev_range, 87.4)
        self.assertEqual(updated.status.plug_status, 45)
        self.assertEqual(updated.status.interior_temperature, 30)
        self.assertIs(updated.electric_status, dedicated)
