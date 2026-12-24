"""Regression tests for automatic EV request budget and snapshot freshness."""

from dataclasses import replace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from test_live_status import _live, _snapshot

_electric = __import__("custom_components.lexus_toyota_au.api.live_electric", fromlist=["live_electric"])
_POST = ("POST", "/oneapi/v2/electric/realtime-status")
_GET_OLD = ("GET", "/oneapi/v3/electric/status?realtime-status=old")
_GET_NEW = ("GET", "/oneapi/v3/electric/status?realtime-status=new")
_ACK = {"payload": {"appRequestNo": "new"}}
_PENDING = {"payload": {"realtimeStatusResult": {"status": 9}}}
_T0 = "2026-12-24T01:58:56Z"
_T1 = "2026-12-24T01:59:56Z"
_T2 = "2026-12-24T02:00:56Z"


def _response(timestamp, battery=64, ev_range=57.2, plug=40):
    return {
        "timestamp": "2026-12-24T03:16:19.767657Z",
        "payload": {
            "realtimeStatusResult": {"status": 0, "result": 0},
            "vehicleInfo": {
                "acquisitionDatetime": timestamp,
                "chargeInfo": {"plugStatus": plug, "chargeRemainingAmount": battery, "evTravelableDistance": ev_range},
            },
        },
    }


class LiveElectricFreshnessTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.sample = _response(_T0)
        self.previous = replace(
            _snapshot(ev_vehicle=True, plug_status=40, battery_level=64, ev_range=57.2),
            electric_status=self.sample,
        )
        self.client = object.__new__(_live.LexusAUBaseClient)
        self.client._realtime_status_request_no = "old"
        self.clock = self.enterContext(patch.object(_electric, "monotonic", return_value=0))

    async def poll(self, previous=None):
        return await _live.async_get_live_snapshot(self.client, previous or self.previous, charging=True, engine_running=False)

    def request_sequence(self):
        return [call.args for call in self.client._async_api_request.await_args_list]

    async def test_newer_acquisition_reuses_existing_id(self):
        self.client._async_api_request = AsyncMock(return_value=_response(_T1, 65, 58.0))
        updated = await self.poll()
        self.assertEqual(self.request_sequence(), [_GET_OLD])
        self.assertEqual(updated.status.battery_level, 65)
        self.assertEqual(updated.status.ev_range, 58.0)
        self.assertIs(updated.electric_status, self.sample)

    async def test_same_acquisition_renews_id_and_merges_new_sample(self):
        self.client._async_api_request = AsyncMock(side_effect=[
            _response("2026-12-24T12:58:56+11:00"), _ACK, _response(_T1, 65, 58.0), _response(_T2, 66, 58.8),
        ])
        updated = await self.poll()
        self.assertEqual(updated.status.battery_level, 65)
        updated = await self.poll(updated)
        self.assertEqual(updated.status.battery_level, 66)
        self.assertEqual(self.request_sequence(), [_GET_OLD, _POST, _GET_NEW, _GET_NEW])

    async def test_only_gets_within_cooldown_then_allows_a_new_post(self):
        self.client._async_api_request = AsyncMock(side_effect=[
            self.sample, _ACK, self.sample, self.sample, self.sample, _ACK, _response(_T1, 65, 58.0),
        ])
        updated = await self.poll()
        self.clock.return_value = 60
        updated = await self.poll(updated)
        self.assertEqual(updated.status.battery_level, 64)
        self.assertEqual(self.request_sequence(), [_GET_OLD, _POST, _GET_NEW, _GET_NEW])
        self.clock.return_value = _electric.EV_REQUEST_COOLDOWN_SECONDS
        updated = await self.poll(updated)
        self.assertEqual(updated.status.battery_level, 65)
        self.assertEqual(self.request_sequence(), [_GET_OLD, _POST, _GET_NEW, _GET_NEW, _GET_NEW, _POST, _GET_NEW])

    async def test_pending_new_request_is_polled_next_time_without_another_post(self):
        self.client._async_api_request = AsyncMock(side_effect=[self.sample, _ACK, _PENDING, _response(_T1, 65, 58.0)])
        updated = await self.poll()
        self.assertEqual(updated.status.battery_level, 64)
        self.clock.return_value = 60
        updated = await self.poll(updated)
        self.assertEqual(updated.status.battery_level, 65)
        self.assertEqual(self.request_sequence(), [_GET_OLD, _POST, _GET_NEW, _GET_NEW])

    async def test_failed_post_consumes_the_cooldown(self):
        self.client._async_api_request = AsyncMock(side_effect=[
            self.sample, _electric.LexusAURequestError("rate limit", status_code=429), self.sample,
        ])
        with self.assertRaises(_electric.LexusAURequestError):
            await self.poll()
        self.clock.return_value = 60
        updated = await self.poll()
        self.assertEqual(updated.status.battery_level, 64)
        self.assertEqual(self.request_sequence(), [_GET_OLD, _POST, _GET_OLD])

    async def test_older_result_after_renewal_does_not_replace_ev_values(self):
        self.client._async_api_request = AsyncMock(side_effect=[
            self.sample, _ACK, _response("2026-12-24T01:57:56Z", 63, 56.3),
        ])
        updated = await self.poll()
        self.assertEqual(updated.status.battery_level, 64)
        self.assertEqual(updated.status.ev_range, 57.2)

    async def test_stale_and_missing_full_samples_preserve_live_values_and_charging(self):
        self.client._async_api_request = AsyncMock(side_effect=[_response(_T1, 68, 61.0), _response(_T2, 69, 61.8)])
        focused = await self.poll()
        self.assertEqual(focused.status.battery_level, 68)
        stale_electric = _response(_T0, 64, 57.2, plug=12)
        for electric in (stale_electric, None):
            with self.subTest(electric=electric):
                full = replace(
                    _snapshot(ev_vehicle=True, plug_status=12, battery_level=64, ev_range=57.2, odometer=11611),
                    electric_status=electric,
                )
                reconciled = _electric.reconcile_full_electric_status(self.client, full)
                self.assertEqual(reconciled.status.battery_level, 68)
                self.assertEqual(reconciled.status.ev_range, 61.0)
                self.assertEqual(reconciled.status.plug_status, 40)
                self.assertEqual(reconciled.status.odometer, 11611)
                self.assertIs(reconciled.electric_status, electric)
        updated = await self.poll(reconciled)
        self.assertEqual(updated.status.battery_level, 69)
        self.assertEqual(self.request_sequence(), [_GET_OLD, _GET_OLD])

    async def test_newer_full_sample_can_complete_charge_even_if_route_copy_is_older(self):
        self.client._async_api_request = AsyncMock(return_value=_response(_T1, 68, 61.0))
        await self.poll()
        full = replace(
            self.previous,
            status=replace(self.previous.status, raw={"electricStatus": self.sample["payload"]}),
            electric_status=_response(_T2, 100, 87.4, plug=45),
        )
        updated = _electric.reconcile_full_electric_status(self.client, full)
        self.assertEqual(updated.status.plug_status, 45)
        self.assertEqual(updated.status.battery_level, 100)
        self.assertEqual(updated.status.ev_range, 87.4)

    async def test_missing_acquisition_does_not_force_renewal(self):
        self.client._async_api_request = AsyncMock(return_value=_response(None))
        await self.poll()
        self.assertEqual(self.request_sequence(), [_GET_OLD])

    async def test_initial_post_is_not_repeated_if_sample_has_not_advanced(self):
        self.client._realtime_status_request_no = None
        self.client._async_api_request = AsyncMock(side_effect=[_ACK, self.sample])
        await self.poll()
        self.assertEqual(self.request_sequence(), [_POST, _GET_NEW])
