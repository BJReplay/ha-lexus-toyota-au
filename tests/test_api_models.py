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
LexusAUClimateSettings = _models["LexusAUClimateSettings"]
LexusAUVehicleOverview = _models["LexusAUVehicleOverview"]


class LexusAUStatusTests(unittest.TestCase):
    def test_redacts_vin_for_device_display(self) -> None:
        vehicle = LexusAUVehicleOverview(vin="JTJCKBFZ902058098")

        self.assertEqual(vehicle.redacted_vin, "JT...58098")

    def test_short_vin_is_fully_redacted(self) -> None:
        vehicle = LexusAUVehicleOverview(vin="TESTVIN")

        self.assertEqual(vehicle.redacted_vin, "...")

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

    def test_parses_raw_ev_charge_status_codes(self) -> None:
        status = LexusAUStatus.from_payload(
            {
                "payload": {
                    "vehicleInfo": {
                        "chargeInfo": {
                            "plugStatus": 40,
                            "plugInHistory": 32,
                            "remainingChargeTime": 80,
                            "connectorStatus": 5,
                        }
                    }
                }
            }
        )

        self.assertEqual(status.plug_status, 40)
        self.assertEqual(status.plug_status_state, "Plugged in and charging")
        self.assertEqual(status.plug_in_history, 32)
        self.assertEqual(status.remaining_charge_time_minutes, 80)
        self.assertEqual(status.connector_status, 5)
        self.assertEqual(status.connector_status_state, "Connected")

    def test_decodes_connector_status_codes(self) -> None:
        disconnected = LexusAUStatus.from_payload(
            {"payload": {"vehicleInfo": {"chargeInfo": {"connectorStatus": 2}}}}
        )
        connected = LexusAUStatus.from_payload(
            {"payload": {"vehicleInfo": {"chargeInfo": {"connectorStatus": 5}}}}
        )

        self.assertEqual(disconnected.connector_status_state, "Disconnected")
        self.assertEqual(connected.connector_status_state, "Connected")

    def test_parses_interior_temperature_without_using_hvac_setpoint(self) -> None:
        status = LexusAUStatus.from_payload(
            {
                "payload": {
                    "vehicleInfo": {
                        "remoteHvacInfo": {
                            "temperaturelevel": 27,
                            "settingTemperature": 22.0,
                        }
                    }
                }
            }
        )

        self.assertEqual(status.interior_temperature, 27)

    def test_parses_climate_temperature_setpoint_and_unit(self) -> None:
        settings = LexusAUClimateSettings.from_payload(
            {
                "payload": {
                    "temperature": 21.5,
                    "temperatureUnit": "C",
                    "minTemp": 18.0,
                    "maxTemp": 29.0,
                    "tempInterval": 0.5,
                }
            }
        )

        self.assertEqual(settings.temperature, 21.5)
        self.assertEqual(settings.temperature_unit, "°C")

    def test_climate_temperature_without_a_known_unit_is_unavailable(self) -> None:
        settings = LexusAUClimateSettings.from_payload(
            {"payload": {"temperature": 21.5, "temperatureUnit": "unknown"}}
        )

        self.assertIsNone(settings.temperature)
        self.assertIsNone(settings.temperature_unit)

    def test_missing_and_zero_ev_charge_status_codes(self) -> None:
        status = LexusAUStatus.from_payload(
            {
                "payload": {
                    "vehicleInfo": {
                        "chargeInfo": {
                            "plugStatus": 0,
                            "plugInHistory": 0,
                            "connectorStatus": 0,
                            "chargeRemainingAmount": 0,
                            "evTravelableDistance": 0,
                            "evDistanceAC": 0,
                        }
                    }
                }
            }
        )
        missing = LexusAUStatus.from_payload({"payload": {}})

        self.assertEqual(status.plug_status, 0)
        self.assertEqual(status.plug_status_state, "Unknown")
        self.assertEqual(status.plug_in_history, 0)
        self.assertEqual(status.connector_status, 0)
        self.assertEqual(status.battery_level, 0)
        self.assertEqual(status.ev_range, 0)
        self.assertEqual(status.ev_range_with_climate, 0)
        self.assertIsNone(status.remaining_charge_time_minutes)
        self.assertIsNone(missing.plug_status)
        self.assertIsNone(missing.plug_status_state)
        self.assertIsNone(missing.plug_in_history)
        self.assertIsNone(missing.connector_status)
        self.assertIsNone(missing.connector_status_state)

    def test_negative_ev_charge_status_values_are_suppressed(self) -> None:
        fields = (
            "plugStatus",
            "connectorStatus",
            "plugInHistory",
            "remainingChargeTime",
            "chargeRemainingAmount",
            "evTravelableDistance",
            "evDistance",
            "evDistanceAC",
        )

        for field in fields:
            with self.subTest(field=field):
                status = LexusAUStatus.from_payload(
                    {
                        "payload": {
                            "vehicleInfo": {
                                "chargeInfo": {
                                    field: -1,
                                }
                            }
                        }
                    }
                )

                attr = {
                    "plugStatus": "plug_status",
                    "connectorStatus": "connector_status",
                    "plugInHistory": "plug_in_history",
                    "remainingChargeTime": "remaining_charge_time_minutes",
                    "chargeRemainingAmount": "battery_level",
                    "evTravelableDistance": "ev_range",
                    "evDistance": "ev_range",
                    "evDistanceAC": "ev_range_with_climate",
                }[field]
                self.assertIsNone(getattr(status, attr))

    def test_decodes_unplugged_status_code(self) -> None:
        status = LexusAUStatus.from_payload(
            {"payload": {"vehicleInfo": {"chargeInfo": {"plugStatus": 12}}}}
        )

        self.assertEqual(status.plug_status_state, "Unplugged")

    def test_decodes_plugged_in_charging_complete_status_code(self) -> None:
        status = LexusAUStatus.from_payload(
            {"payload": {"vehicleInfo": {"chargeInfo": {"plugStatus": 45}}}}
        )

        self.assertEqual(status.plug_status_state, "Plugged in, charging complete")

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
