"""Regression coverage for re-arming provisional charging between sessions."""

from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import test_live_electric_freshness as fixtures
from test_live_electric_partial import _partial
from test_live_status import _live, _snapshot

_electric = fixtures._electric


class LiveElectricRearmTests(TestCase):
    def setUp(self):
        self.client = SimpleNamespace()
        self.clock = self.enterContext(patch.object(_electric, "monotonic", return_value=0))
        self.window = _electric._PROVISIONAL_CHARGING_SECONDS
        self.soc = _partial(fixtures._T1, charge={"chargeRemainingAmount": 65})

    def full_poll(self, at, plug, *, sample=None):
        self.clock.return_value = at
        route = _partial(None, charge={"plugStatus": plug})["payload"] if plug is not None else {}
        status = _live.LexusAUStatus.from_payload({"payload": {"electricStatus": route}})
        snapshot = replace(_snapshot(ev_vehicle=True), status=status, electric_status=sample or self.soc)
        return _electric.reconcile_full_electric_status(self.client, snapshot).status

    def test_expired_window_rearms_once_after_an_observed_stop(self):
        self.assertEqual(self.full_poll(0, 40).plug_status, 40)
        self.assertIsNone(self.full_poll(self.window, 40).plug_status)
        self.assertIsNone(self.full_poll(self.window + 1, None).plug_status)
        self.assertIsNone(self.full_poll(self.window + 2, 40).plug_status)
        self.assertIsNone(self.full_poll(self.window + 3, 45).plug_status)
        restart = self.window + 4
        resumed = self.full_poll(restart, 40)
        self.assertEqual(resumed.plug_status, 40)
        self.assertEqual(resumed.battery_level, 65)
        self.assertEqual(self.full_poll(restart + self.window - 1, 40).plug_status, 40)
        self.assertIsNone(self.full_poll(restart + self.window, 40).plug_status)
        self.assertIsNone(self.full_poll(restart + self.window + 1, 40).plug_status)

    def test_stop_and_resume_before_expiry_does_not_extend_existing_window(self):
        self.assertEqual(self.full_poll(0, 40).plug_status, 40)
        self.assertEqual(self.full_poll(self.window - 2, 12).plug_status, 40)
        self.assertEqual(self.full_poll(self.window - 1, 40).plug_status, 40)
        self.assertIsNone(self.full_poll(self.window, 40).plug_status)

    def test_stop_before_expiry_does_not_arm_restart_at_expiry(self):
        self.assertEqual(self.full_poll(0, 40).plug_status, 40)
        self.assertEqual(self.full_poll(self.window - 1, 45).plug_status, 40)
        self.assertIsNone(self.full_poll(self.window, 40).plug_status)
        self.assertIsNone(self.full_poll(self.window + 1, 40).plug_status)
        self.assertIsNone(self.full_poll(self.window + 2, 45).plug_status)
        self.assertEqual(self.full_poll(self.window + 3, 40).plug_status, 40)

    def test_untimestamped_stop_and_restart_cannot_replace_verified_plug(self):
        self.assertEqual(self.full_poll(0, 40).plug_status, 40)
        self.assertIsNone(self.full_poll(self.window, 45).plug_status)
        complete = _partial(fixtures._T2, charge={"plugStatus": 45})
        self.assertEqual(self.full_poll(self.window + 1, 40, sample=complete).plug_status, 45)
        self.assertEqual(self.full_poll(self.window + 2, 12).plug_status, 45)
        self.assertEqual(self.full_poll(self.window + 3, 40).plug_status, 45)
