"""Self-contained tests for the supported Home Assistant tracker API."""

import importlib
import sys
import unittest
from types import SimpleNamespace

import test_climate_preferences  # Reuse the repository's optional-dependency stubs.

if not hasattr(sys.modules["homeassistant"], "__file__"):
    test_climate_preferences._stub_module(
        "homeassistant.components.device_tracker",
        TrackerEntity=type("TrackerEntity", (), {}),
    )
    test_climate_preferences._stub_module(
        "homeassistant.components.device_tracker.const",
        SourceType=SimpleNamespace(GPS="gps"),
    )

_tracker = importlib.import_module("custom_components.lexus_toyota_au.device_tracker")


class DeviceTrackerTests(unittest.TestCase):
    def test_public_tracker_import_preserves_location_and_metadata(self):
        status = SimpleNamespace(
            latitude=-37.8,
            longitude=145.0,
            location_updated_at="2026-12-06T09:43:00Z",
            last_vehicle_update="2026-12-06T09:42:00Z",
            location_display_name="Home",
        )
        coordinator = SimpleNamespace(
            entry=SimpleNamespace(entry_id="test-entry"),
            data=SimpleNamespace(status=status),
            last_update_success=True,
        )
        tracker = _tracker.LexusAULocationTracker(coordinator)
        self.assertEqual(tracker.latitude, -37.8)
        self.assertEqual(tracker.longitude, 145.0)
        self.assertEqual(
            tracker.extra_state_attributes,
            {
                "location_updated_at": status.location_updated_at,
                "last_vehicle_update": status.last_vehicle_update,
                "location_display_name": "Home",
            },
        )

        coordinator.data.status = SimpleNamespace(
            latitude=None,
            longitude=None,
            location_updated_at=None,
            last_vehicle_update=None,
            location_display_name=None,
        )
        self.assertIsNone(tracker.latitude)
        self.assertIsNone(tracker.longitude)
        self.assertEqual(
            tracker.extra_state_attributes,
            {"location_updated_at": None, "last_vehicle_update": None},
        )
