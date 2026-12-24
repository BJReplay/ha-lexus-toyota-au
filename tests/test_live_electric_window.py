"""Regression coverage for provisional charging without a plug timestamp."""

from dataclasses import replace
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

import test_live_electric_freshness as fixtures
from test_live_electric_partial import _partial
from test_live_status import _live, _snapshot

_electric = fixtures._electric


class LiveElectricWindowTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = SimpleNamespace(_realtime_status_request_no="old")
        self.clock = self.enterContext(patch.object(_electric, "monotonic", return_value=0))
        self.window = _electric._PROVISIONAL_CHARGING_SECONDS

    def test_first_untimestamped_charging_observation_after_verified_soc(self):
        soc = _partial(fixtures._T1, charge={"chargeRemainingAmount": 65})
        first = _electric.reconcile_full_electric_status(
            self.client, replace(_snapshot(ev_vehicle=True), electric_status=soc)
        )
        self.assertEqual(first.status.battery_level, 65)
        self.assertIsNone(first.status.plug_status)

        raw = _partial(None, charge={"plugStatus": 40, "evTravelableDistance": 87.4})
        full = replace(first, status=_live.LexusAUStatus.from_payload(raw), electric_status=raw)
        self.clock.return_value = 60
        active = _electric.reconcile_full_electric_status(self.client, full)
        self.assertEqual(active.status.plug_status, 40)
        self.assertEqual(active.status.battery_level, 65)
        self.assertIsNone(active.status.ev_range)
        self.clock.return_value = 60 + self.window
        self.assertIsNone(_electric.reconcile_full_electric_status(self.client, full).status.plug_status)

    async def test_window_expires_without_any_timestamped_ev_fields(self):
        for focused_at_expiry in (False, True):
            with self.subTest(focused_at_expiry=focused_at_expiry):
                client = SimpleNamespace(_realtime_status_request_no="old")
                response = _partial(None, charge={
                    "plugStatus": 40, "remainingChargeTime": 30, "chargeRemainingAmount": 65,
                })
                full = replace(
                    _snapshot(ev_vehicle=True), status=_live.LexusAUStatus.from_payload(response), electric_status=response,
                )
                self.clock.return_value = 0
                active = _electric.reconcile_full_electric_status(client, full)
                self.assertEqual(active.status.plug_status, 40)
                self.clock.return_value = self.window - 1
                self.assertEqual(_electric.reconcile_full_electric_status(client, full).status.plug_status, 40)
                self.clock.return_value = self.window
                if focused_at_expiry:
                    client._async_api_request = AsyncMock(return_value=response)
                    expired = await _live.async_get_live_snapshot(client, active, charging=True, engine_running=False)
                    client._async_api_request.assert_awaited_once_with(*fixtures._GET_OLD, profile="route")
                else:
                    expired = _electric.reconcile_full_electric_status(client, full)
                self.assertIsNone(expired.status.plug_status)
                self.assertIsNone(expired.status.remaining_charge_time_minutes)
                self.assertEqual(expired.status.battery_level, 65)
                self.clock.return_value += 60
                self.assertIsNone(_electric.reconcile_full_electric_status(client, full).status.plug_status)
