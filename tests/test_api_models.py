"""Tests for captured Lexus API payload parsing."""

import unittest
from pathlib import Path
from runpy import run_path

_models = run_path(
    str(
        Path(__file__).parents[1]
        / "custom_components"
        / "lexus_au"
        / "api"
        / "models.py"
    )
)
LexusAUStatus = _models["LexusAUStatus"]
LexusAUHealthReport = _models["LexusAUHealthReport"]
LexusAUVehicleOverview = _models["LexusAUVehicleOverview"]


class LexusAUStatusTests(unittest.TestCase):
    def test_parses_next_service_distance_and_unit(self) -> None:
        status = LexusAUStatus.from_payload(
            {"payload": {"nextService": {"value": 3700, "unit": "km"}}}
        )

        self.assertEqual(status.next_service_distance, 3700)
        self.assertEqual(status.next_service_distance_unit, "km")

    def test_missing_next_service_remains_unavailable(self) -> None:
        status = LexusAUStatus.from_payload({"payload": {}})

        self.assertIsNone(status.next_service_distance)
        self.assertIsNone(status.next_service_distance_unit)

    def test_parses_health_report_maintenance_fields(self) -> None:
        report = LexusAUHealthReport.from_payload(
            {
                "payload": {
                    "maintenanceInformation": {
                        "maintenanceRequired": False,
                        "serviceDue": "No service due",
                    }
                }
            }
        )

        self.assertFalse(report.maintenance_required)
        self.assertEqual(report.service_due, "No service due")

    def test_missing_health_report_fields_remain_unavailable(self) -> None:
        report = LexusAUHealthReport.from_payload({"payload": {}})

        self.assertIsNone(report.maintenance_required)
        self.assertIsNone(report.service_due)

    def test_remote_lock_capability_preserves_unknown_and_explicit_values(self) -> None:
        supported = LexusAUVehicleOverview(
            vin="TESTVIN",
            raw={"remoteServiceCapabilities": {"dlockUnlockCapable": True}},
        )
        unsupported = LexusAUVehicleOverview(
            vin="TESTVIN",
            raw={"remoteServiceCapabilities": {"dlockUnlockCapable": False}},
        )
        unknown = LexusAUVehicleOverview(vin="TESTVIN")

        self.assertTrue(supported.supports_remote_capability("dlockUnlockCapable"))
        self.assertFalse(unsupported.supports_remote_capability("dlockUnlockCapable"))
        self.assertIsNone(unknown.supports_remote_capability("dlockUnlockCapable"))


if __name__ == "__main__":
    unittest.main()
