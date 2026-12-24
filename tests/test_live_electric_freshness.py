"""Regression tests for realtime EV request renewal during focused polling."""

from dataclasses import replace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from test_live_status import _live, _snapshot

_POST = ("POST", "/oneapi/v2/electric/realtime-status")
_GET_OLD = ("GET", "/oneapi/v3/electric/status?realtime-status=old")
_GET_NEW = ("GET", "/oneapi/v3/electric/status?realtime-status=new")


def _response(timestamp, battery=64, ev_range=57.2):
    return {
        "timestamp": "2026-12-24T03:16:19.767657Z",
        "payload": {
            "realtimeStatusResult": {"status": 0, "result": 0},
            "vehicleInfo": {
                "acquisitionDatetime": timestamp,
                "chargeInfo": {"plugStatus": 40, "chargeRemainingAmount": battery, "evTravelableDistance": ev_range},
            },
        },
    }


class LiveElectricFreshnessTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.sample = _response("2026-12-24T01:58:56Z")
        self.previous = replace(
            _snapshot(ev_vehicle=True, plug_status=40, battery_level=64, ev_range=57.2),
            electric_status=self.sample,
        )
        self.client = object.__new__(_live.LexusAUBaseClient)
        self.client._realtime_status_request_no = "old"

    async def poll(self, previous=None):
        return await _live.async_get_live_snapshot(
            self.client, previous or self.previous, charging=True, engine_running=False
        )

    def request_sequence(self):
        return [call.args for call in self.client._async_api_request.await_args_list]

    async def test_newer_acquisition_reuses_existing_id(self):
        self.client._async_api_request = AsyncMock(return_value=_response("2026-12-24T01:59:56Z", 65, 58.0))
        updated = await self.poll()
        self.assertEqual(self.request_sequence(), [_GET_OLD])
        self.assertEqual(updated.status.battery_level, 65)
        self.assertEqual(updated.status.ev_range, 58.0)
        self.assertIs(updated.electric_status, self.sample)

    async def test_same_acquisition_renews_id_and_merges_new_sample(self):
        self.client._async_api_request = AsyncMock(side_effect=[
            _response("2026-12-24T12:58:56+11:00"),
            {"payload": {"appRequestNo": "new"}},
            _response("2026-12-24T01:59:56Z", 65, 58.0),
            _response("2026-12-24T02:00:56Z", 66, 58.8),
        ])
        updated = await self.poll()
        self.assertEqual(updated.status.battery_level, 65)
        self.assertEqual(updated.status.ev_range, 58.0)
        updated = await self.poll(updated)
        self.assertEqual(updated.status.battery_level, 66)
        self.assertEqual(self.request_sequence(), [_GET_OLD, _POST, _GET_NEW, _GET_NEW])

    async def test_still_stale_after_renewal_does_not_post_again_in_same_poll(self):
        self.client._async_api_request = AsyncMock(side_effect=[
            self.sample, {"payload": {"appRequestNo": "new"}}, self.sample,
        ])
        updated = await self.poll()
        self.assertEqual(updated.status.battery_level, 64)
        self.assertEqual(self.request_sequence(), [_GET_OLD, _POST, _GET_NEW])

    async def test_older_result_after_renewal_does_not_replace_ev_values(self):
        self.client._async_api_request = AsyncMock(side_effect=[
            self.sample,
            {"payload": {"appRequestNo": "new"}},
            _response("2026-12-24T01:57:56Z", 63, 56.3),
        ])
        updated = await self.poll()
        self.assertEqual(updated.status.battery_level, 64)
        self.assertEqual(updated.status.ev_range, 57.2)

    async def test_last_focused_acquisition_survives_an_older_full_snapshot(self):
        latest = _response("2026-12-24T01:59:56Z", 65, 58.0)
        self.client._async_api_request = AsyncMock(side_effect=[
            latest,
            latest,
            {"payload": {"appRequestNo": "new"}},
            _response("2026-12-24T02:00:56Z", 66, 58.8),
        ])
        await self.poll()
        updated = await self.poll(self.previous)
        self.assertEqual(updated.status.battery_level, 66)
        self.assertEqual(self.request_sequence(), [_GET_OLD, _GET_OLD, _POST, _GET_NEW])

    async def test_missing_acquisition_does_not_force_renewal(self):
        self.client._async_api_request = AsyncMock(return_value=_response(None))
        await self.poll()
        self.assertEqual(self.request_sequence(), [_GET_OLD])

    async def test_initial_post_is_not_repeated_if_sample_has_not_advanced(self):
        self.client._realtime_status_request_no = None
        self.client._async_api_request = AsyncMock(side_effect=[
            {"payload": {"appRequestNo": "new"}}, self.sample,
        ])
        await self.poll()
        self.assertEqual(self.request_sequence(), [_POST, _GET_NEW])
