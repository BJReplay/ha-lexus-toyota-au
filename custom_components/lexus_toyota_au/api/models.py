"""Typed models and payload parsers for Lexus Australia."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from math import isclose, isfinite
from typing import Any, Literal

ClimateSeatMode = Literal["off", "heat", "vent"]
ClimatePreferenceValue = float | bool | ClimateSeatMode
CLIMATE_SEATS: dict[str, tuple[str, str]] = {
    "front_driver_seat": ("frontDriver", "ventFrontDriver"),
    "front_passenger_seat": ("frontPassenger", "ventFrontPassenger"),
    "rear_driver_seat": ("rearDriver", "ventRearDriver"),
    "rear_passenger_seat": ("rearPassenger", "ventRearPassenger"),
}
CLIMATE_SWITCHES: dict[str, tuple[str, str]] = {
    "front_defrost": ("defrost", "frontDefrost"),
    "rear_defrost": ("defrost", "rearDefrost"),
    "steering_wheel_heat": ("steeringHeaterCat", "steeringWheel"),
}


@dataclass(slots=True)
class LexusAUToken:
    access_token: str
    id_token: str
    refresh_token: str | None
    subject: str
    expires_at: datetime

    @property
    def is_expired(self) -> bool:
        """Report whether the access token has expired."""
        return datetime.now(UTC) >= self.expires_at

    @property
    def should_refresh(self) -> bool:
        """Report whether the access token is within one minute of expiry."""
        return datetime.now(UTC) >= self.expires_at - timedelta(seconds=60)


@dataclass(slots=True)
class LexusAUVehicleOverview:
    vin: str
    nickname: str | None = None
    model_name: str | None = None
    model_year: str | None = None
    generation: str | None = None
    region: str | None = None
    ev_vehicle: bool = False
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def display_name(self) -> str:
        """Return the nickname, model name, or VIN for display."""
        return self.nickname or self.model_name or self.vin

    @property
    def redacted_vin(self) -> str:
        """Return a VIN with identifying characters obscured."""
        if len(self.vin) <= 7:
            return "..."
        return f"{self.vin[:2]}...{self.vin[-5:]}"

    @property
    def selection_label(self) -> str:
        """Return the vehicle label shown during vehicle selection."""
        details = " ".join(part for part in (self.model_year, self.model_name) if part)
        if self.nickname and details:
            return f"{self.nickname} - {details}"
        return self.nickname or details or f"Lexus {self.vin[-6:]}"

    @property
    def supports_ev_data(self) -> bool:
        """Report whether the vehicle advertises electric-vehicle data."""
        features = self.raw.get("features")
        return self.ev_vehicle or (isinstance(features, dict) and features.get("evBattery") == 1)

    def supports_remote_capability(self, capability: str) -> bool | None:
        """Return a remote capability value, or None when it is unknown."""
        capabilities = self.raw.get("remoteServiceCapabilities")
        if not isinstance(capabilities, dict):
            return None
        supported = capabilities.get(capability)
        return supported if isinstance(supported, bool) else None

    @classmethod
    def from_vehicle_payload(cls, candidate: dict[str, Any]) -> LexusAUVehicleOverview | None:
        """Parse a vehicle overview, returning None when it has no VIN."""
        vin = _first_string(candidate, "vin", "VIN")
        if not vin:
            return None
        return cls(
            vin=vin.upper(),
            nickname=_first_string(candidate, "nickName", "nickname"),
            model_name=_first_string(candidate, "modelName", "modelDescription"),
            model_year=_first_string(candidate, "modelYear"),
            generation=_first_string(candidate, "generation"),
            region=_first_string(candidate, "region"),
            ev_vehicle=bool(candidate.get("evVehicle")),
            raw=candidate,
        )

    @classmethod
    def list_from_guid_payload(cls, response: dict[str, Any]) -> list[LexusAUVehicleOverview]:
        """Parse the top-level vehicle list returned by `/oneapi/v2/vehicle/guid`."""
        payload = response.get("payload")
        if not isinstance(payload, list):
            return []
        vehicles: list[LexusAUVehicleOverview] = []
        for candidate in payload:
            if not isinstance(candidate, dict):
                continue
            vehicle = cls.from_vehicle_payload(candidate)
            if vehicle is not None:
                vehicles.append(vehicle)
        return vehicles

    @classmethod
    def from_guid_payload(cls, response: dict[str, Any], expected_vin: str) -> LexusAUVehicleOverview:
        """Find the requested vehicle in a GUID response or create a fallback."""
        for vehicle in cls.list_from_guid_payload(response):
            if vehicle.vin == expected_vin.upper():
                return vehicle
        return cls(vin=expected_vin.upper(), raw=response)


@dataclass(slots=True)
class LexusAUDoorState:
    closed: bool | None = None
    locked: bool | None = None


@dataclass(slots=True)
class LexusAUHealthReport:
    maintenance_required: bool | None = None
    service_due: str | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> LexusAUHealthReport:
        """Parse maintenance information from a health report response."""
        maintenance = _payload(payload).get("maintenanceInformation")
        if not isinstance(maintenance, dict):
            return cls()
        required = maintenance.get("maintenanceRequired")
        return cls(
            maintenance_required=required if isinstance(required, bool) else None,
            service_due=_first_string(maintenance, "serviceDue"),
        )


@dataclass(slots=True)
class LexusAUClimateSettings:
    temperature: float | None = None
    temperature_unit: str | None = None
    min_temperature: float | None = None
    max_temperature: float | None = None
    temperature_step: float | None = None
    settings_on: bool | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> LexusAUClimateSettings:
        """Parse saved climate settings and their supported temperature limits."""
        data = deepcopy(_payload(payload))
        raw_unit = _string(data, "temperatureUnit")
        temperature_unit = _normalise_temperature_unit(raw_unit)
        temperature = _number(data, "temperature")[0] if temperature_unit else None
        enabled = data.get("settingsOn")
        return cls(
            temperature=temperature,
            temperature_unit=temperature_unit,
            min_temperature=_climate_number(data.get("minTemp")),
            max_temperature=_climate_number(data.get("maxTemp")),
            temperature_step=_climate_number(data.get("tempInterval")),
            settings_on=enabled if isinstance(enabled, bool) else None,
            raw=data,
        )

    @property
    def supports_temperature(self) -> bool:
        """Report whether the temperature setting has valid bounds and increments."""
        return (
            self.temperature_unit is not None
            and _climate_number(self.temperature) is not None
            and self.min_temperature is not None
            and self.max_temperature is not None
            and self.min_temperature < self.max_temperature
            and self.temperature_step is not None
            and self.temperature_step > 0
        )

    def operation(self, category: str, name: str) -> dict[str, Any] | None:
        """Return an available operation with a known boolean state."""
        operations = self.raw.get("acOperations")
        if not isinstance(operations, list):
            return None
        for group in operations:
            if not isinstance(group, dict) or group.get("categoryName") != category or group.get("available") is not True:
                continue
            parameters = group.get("acParameters")
            if not isinstance(parameters, list):
                return None
            for parameter in parameters:
                if (
                    isinstance(parameter, dict)
                    and parameter.get("name") == name
                    and parameter.get("available") is True
                    and isinstance(parameter.get("enabled"), bool)
                ):
                    return parameter
        return None

    def seat_options(self, key: str) -> list[ClimateSeatMode]:
        """Return supported off, heating, and ventilation modes for a seat."""
        heat_name, vent_name = CLIMATE_SEATS[key]
        options: list[ClimateSeatMode] = []
        if self.operation("seatHeat", heat_name) is not None:
            options.append("heat")
        if self.operation("seatVent", vent_name) is not None:
            options.append("vent")
        return ["off", *options] if options else []

    def supports_preference(self, key: str) -> bool:
        """Report whether the requested climate preference is available."""
        if key == "temperature":
            return self.supports_temperature
        if key == "settings_on":
            return self.settings_on is not None
        if key in CLIMATE_SEATS:
            return bool(self.seat_options(key))
        if key == "extended_runtime":
            runtime = self.raw.get("extendedRuntime")
            return isinstance(runtime, dict) and runtime.get("available") is True and isinstance(runtime.get("enabled"), bool)
        if key in CLIMATE_SWITCHES:
            return self.operation(*CLIMATE_SWITCHES[key]) is not None
        return False

    def preference_value(self, key: str) -> ClimatePreferenceValue | None:
        """Return a preference's current value when it can be determined."""
        if key == "temperature":
            return self.temperature
        if key == "settings_on":
            return self.settings_on
        if key in CLIMATE_SEATS:
            heat_name, vent_name = CLIMATE_SEATS[key]
            heat = self.operation("seatHeat", heat_name)
            vent = self.operation("seatVent", vent_name)
            if heat is not None and heat["enabled"]:
                return None if vent is not None and vent["enabled"] else "heat"
            if vent is not None and vent["enabled"]:
                return "vent"
            return "off" if self.seat_options(key) else None
        if not self.supports_preference(key):
            return None
        if key == "extended_runtime":
            return self.raw["extendedRuntime"]["enabled"]
        parameter = self.operation(*CLIMATE_SWITCHES[key])
        return parameter["enabled"] if parameter is not None else None

    def with_preferences(self, changes: Mapping[str, ClimatePreferenceValue]) -> LexusAUClimateSettings:
        """Validate a patch and preserve every unrelated field in the PUT body."""
        updated = LexusAUClimateSettings.from_payload(self.raw)
        for key, value in changes.items():
            if not self.supports_preference(key):
                raise ValueError(f"Climate preference is unavailable: {key}")
            if key == "temperature":
                temperature = _climate_number(value)
                minimum = self.min_temperature
                maximum = self.max_temperature
                step = self.temperature_step
                if temperature is None or minimum is None or maximum is None or step is None:
                    raise ValueError("Climate temperature and limits must be finite numbers")
                if not minimum <= temperature <= maximum:
                    raise ValueError(f"Climate temperature must be between {minimum} and {maximum}")
                intervals = (temperature - minimum) / step
                if not isclose(intervals, round(intervals), abs_tol=1e-6, rel_tol=0):
                    raise ValueError(f"Climate temperature must use increments of {step}")
                updated.raw["temperature"] = temperature
            elif key in CLIMATE_SEATS:
                if not isinstance(value, str) or value not in self.seat_options(key):
                    raise ValueError(f"Unsupported seat preference for {key}: {value}")
                heat_name, vent_name = CLIMATE_SEATS[key]
                for category, name, mode in (("seatHeat", heat_name, "heat"), ("seatVent", vent_name, "vent")):
                    parameter = updated.operation(category, name)
                    if parameter is not None:
                        parameter["enabled"] = value == mode
            else:
                if not isinstance(value, bool):
                    raise ValueError(f"Climate preference must be boolean: {key}")
                if key == "settings_on":
                    updated.raw["settingsOn"] = value
                elif key == "extended_runtime":
                    updated.raw["extendedRuntime"]["enabled"] = value
                else:
                    parameter = updated.operation(*CLIMATE_SWITCHES[key])
                    if parameter is not None:
                        parameter["enabled"] = value
        return LexusAUClimateSettings.from_payload(updated.raw)

    def matches_preferences(self, expected: LexusAUClimateSettings, keys: Mapping[str, ClimatePreferenceValue]) -> bool:
        """Check whether the requested preference values match this instance."""
        for key in keys:
            if not self.supports_preference(key):
                return False
            actual_value = self.preference_value(key)
            expected_value = expected.preference_value(key)
            if key == "temperature":
                actual_number = _climate_number(actual_value)
                expected_number = _climate_number(expected_value)
                if (
                    self.temperature_unit != expected.temperature_unit
                    or actual_number is None
                    or expected_number is None
                    or not isclose(actual_number, expected_number, abs_tol=1e-6, rel_tol=0)
                ):
                    return False
            elif actual_value != expected_value:
                return False
        return True


def _climate_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if isfinite(number) else None


@dataclass(slots=True)
class LexusAUStatus:
    fetched_at: datetime
    latitude: float | None = None
    longitude: float | None = None
    location_display_name: str | None = None
    location_updated_at: datetime | None = None
    fuel_level: float | None = None
    fuel_level_unit: str | None = None
    distance_to_empty: float | None = None
    distance_to_empty_unit: str | None = None
    next_service_distance: float | None = None
    next_service_distance_unit: str | None = None
    odometer: float | None = None
    odometer_unit: str | None = None
    trip_a: float | None = None
    trip_a_unit: str | None = None
    trip_b: float | None = None
    trip_b_unit: str | None = None
    speed: float | None = None
    speed_unit: str | None = None
    interior_temperature: float | None = None
    front_left_tire_pressure: float | None = None
    front_left_tire_pressure_unit: str | None = None
    front_right_tire_pressure: float | None = None
    front_right_tire_pressure_unit: str | None = None
    rear_left_tire_pressure: float | None = None
    rear_left_tire_pressure_unit: str | None = None
    rear_right_tire_pressure: float | None = None
    rear_right_tire_pressure_unit: str | None = None
    spare_tire_pressure: float | None = None
    spare_tire_pressure_unit: str | None = None
    tire_pressure_updated_at: datetime | None = None
    last_vehicle_update: datetime | None = None
    caution_count: int | None = None
    engine_running: bool | None = None
    battery_level: float | None = None
    ev_range: float | None = None
    ev_range_with_climate: float | None = None
    ev_range_unit: str | None = None
    remaining_charge_time_minutes: int | None = None
    plug_status: int | None = None
    plug_in_history: int | None = None
    connector_status: int | None = None
    all_doors_locked: bool | None = None
    driver_door_locked: bool | None = None
    hazards_on: bool | None = None
    door_states: dict[str, LexusAUDoorState] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def total_range(self) -> float | None:
        """Return a total range only when fuel and EV ranges can be safely combined."""
        if self.ev_range is None:
            return None
        if self.distance_to_empty is None:
            return self.ev_range
        if self.total_range_unit is None:
            return None
        return self.distance_to_empty + self.ev_range

    @property
    def total_range_unit(self) -> str | None:
        """Return the range unit only when fuel and EV ranges are compatible."""
        if self.ev_range is None:
            return None
        if self.distance_to_empty is None:
            return self.ev_range_unit
        fuel_unit = self.distance_to_empty_unit
        ev_unit = self.ev_range_unit
        if not fuel_unit or not ev_unit or fuel_unit.strip().casefold() != ev_unit.strip().casefold():
            return None
        return fuel_unit

    @property
    def plug_status_state(self) -> str | None:
        """Map the electric charging code to a human-readable state."""
        if self.plug_status == 12:
            return "Unplugged or Charger Off"
        if self.plug_status == 36:
            return "Waiting for scheduled charge"
        if self.plug_status == 40:
            return "Charging"
        if self.plug_status == 45:
            return "Charging complete"
        return "Unknown" if self.plug_status is not None else None

    @property
    def connector_status_state(self) -> str | None:
        """Map the charging connector code to a human-readable state."""
        if self.connector_status == 2:
            return "Unplugged"
        if self.connector_status == 4:
            return "Unlocked"
        if self.connector_status == 5:
            return "Locked"
        return "Unknown" if self.connector_status is not None else None

    @classmethod
    def from_payload(
        cls,
        payload: dict[str, Any],
        *,
        engine_payload: dict[str, Any] | None = None,
    ) -> LexusAUStatus:
        """Parse vehicle status fields from remote and optional engine payloads."""
        data = _payload(payload)
        latitude, longitude, location_display_name, location_updated_at = _location_details(data)
        doors = _door_states(data)
        trip_a = _trip(data, "Trip A", "tripA")
        trip_b = _trip(data, "Trip B", "tripB")
        remaining = _nonnegative_int(data, "remainingChargeTime")
        engine_running = _engine_state(engine_payload) if engine_payload else None
        if engine_running is None:
            engine_running = _engine_state(data)
        ev_range, ev_range_value_unit = _number(data, "evTravelableDistance", "evDistance")
        if ev_range is not None and ev_range < 0:
            ev_range = None
        if remaining is not None and remaining > 1440:
            remaining = None
        return cls(
            fetched_at=datetime.now(UTC),
            latitude=latitude,
            longitude=longitude,
            location_display_name=location_display_name,
            location_updated_at=location_updated_at,
            fuel_level=_number(data, "fuelLevel", "fugage")[0],
            fuel_level_unit=_number(data, "fuelLevel", "fugage")[1],
            distance_to_empty=_number(data, "distanceToEmpty", "rage")[0],
            distance_to_empty_unit=_number(data, "distanceToEmpty", "rage")[1],
            next_service_distance=_number(data, "nextService")[0],
            next_service_distance_unit=_number(data, "nextService")[1],
            odometer=_number(data, "odometer", "odo")[0],
            odometer_unit=_number(data, "odometer", "odo")[1],
            trip_a=trip_a[0],
            trip_a_unit=trip_a[1],
            trip_b=trip_b[0],
            trip_b_unit=trip_b[1],
            speed=_number(data, "speed")[0],
            speed_unit=_number(data, "speed")[1],
            interior_temperature=_number(data, "temperaturelevel", "temperatureLevel")[0],
            front_left_tire_pressure=_number(data, "flTirePressure")[0],
            front_left_tire_pressure_unit=_number(data, "flTirePressure")[1],
            front_right_tire_pressure=_number(data, "frTirePressure")[0],
            front_right_tire_pressure_unit=_number(data, "frTirePressure")[1],
            rear_left_tire_pressure=_number(data, "rlTirePressure")[0],
            rear_left_tire_pressure_unit=_number(data, "rlTirePressure")[1],
            rear_right_tire_pressure=_number(data, "rrTirePressure")[0],
            rear_right_tire_pressure_unit=_number(data, "rrTirePressure")[1],
            spare_tire_pressure=_number(data, "spareTirePressure")[0],
            spare_tire_pressure_unit=_number(data, "spareTirePressure")[1],
            tire_pressure_updated_at=_timestamp(data, "tirePressureTimestamp"),
            last_vehicle_update=_timestamp(data, "lastTimestamp", "occurrenceDate", "acquisitionDatetime"),
            caution_count=_int(data, "cautionOverallCount"),
            engine_running=engine_running,
            battery_level=_nonnegative_number(data, "chargeRemainingAmount"),
            ev_range=ev_range,
            ev_range_with_climate=_nonnegative_number(data, "evDistanceAC"),
            ev_range_unit=_string(data, "evDistanceUnit") or ev_range_value_unit,
            remaining_charge_time_minutes=remaining,
            plug_status=_nonnegative_int(data, "plugStatus"),
            plug_in_history=_nonnegative_int(data, "plugInHistory"),
            connector_status=_nonnegative_int(data, "connectorStatus"),
            all_doors_locked=_all_locked(doors),
            driver_door_locked=(doors.get("driver_side_door") or LexusAUDoorState()).locked,
            hazards_on=_hazards(data),
            door_states=doors,
            raw=data,
        )


@dataclass(slots=True)
class LexusAUSnapshot:
    vehicle: LexusAUVehicleOverview
    status: LexusAUStatus
    account: dict[str, Any] | None = field(default=None, repr=False)
    climate_settings: LexusAUClimateSettings | None = None
    ac_reservations: dict[str, Any] | None = field(default=None, repr=False)
    electric_status: dict[str, Any] | None = field(default=None, repr=False)
    vehicle_health: dict[str, Any] | None = field(default=None, repr=False)
    vehicle_alerts: dict[str, Any] | None = field(default=None, repr=False)
    health_report: LexusAUHealthReport | None = None
    refresh_request: dict[str, Any] | None = None


def _payload(value: dict[str, Any]) -> dict[str, Any]:
    nested = value.get("payload")
    return nested if isinstance(nested, dict) else value


def _collect_objects(value: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(value, dict):
        found.append(value)
        for item in value.values():
            found.extend(_collect_objects(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_collect_objects(item))
    return found


def _first_string(value: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        candidate = value.get(key)
        if isinstance(candidate, str) and candidate:
            return candidate
    return None


def _string(data: dict[str, Any], *keys: str) -> str | None:
    for item in _collect_objects(data):
        value = _first_string(item, *keys)
        if value:
            return value
    return None


def _normalise_temperature_unit(value: str | None) -> str | None:
    if value is None:
        return None
    unit = value.strip().casefold()
    if unit in {"c", "°c", "celsius"}:
        return "°C"
    if unit in {"f", "°f", "fahrenheit"}:
        return "°F"
    return None


def _parse_number(value: Any) -> tuple[float | None, str | None]:
    if isinstance(value, bool):
        return None, None
    if isinstance(value, (int, float)):
        return float(value), None
    if isinstance(value, dict):
        number = value.get("value")
        if isinstance(number, (int, float)):
            return float(number), value.get("unit") or value.get("uom")
    return None, None


def _number(data: dict[str, Any], *keys: str) -> tuple[float | None, str | None]:
    for item in _collect_objects(data):
        for key in keys:
            if key in item:
                result = _parse_number(item[key])
                if result[0] is not None:
                    return result
    return None, None


def _int(data: dict[str, Any], key: str) -> int | None:
    value = _number(data, key)[0]
    return int(value) if value is not None else None


def _nonnegative_int(data: dict[str, Any], key: str) -> int | None:
    value = _int(data, key)
    return value if value is not None and value >= 0 else None


def _nonnegative_number(data: dict[str, Any], key: str) -> float | None:
    value = _number(data, key)[0]
    return value if value is not None and value >= 0 else None


def _timestamp(data: dict[str, Any], *keys: str) -> datetime | None:
    raw = _string(data, *keys)
    if not raw:
        return None
    normalised = raw.replace("Z", "+00:00")
    if "." in normalised:
        head, tail = normalised.split(".", 1)
        zone = "+" + tail.split("+", 1)[1] if "+" in tail else ""
        digits = tail.split("+", 1)[0][:6]
        normalised = f"{head}.{digits}{zone}"
    try:
        return datetime.fromisoformat(normalised)
    except ValueError:
        return None


def _location_details(
    data: dict[str, Any],
) -> tuple[float | None, float | None, str | None, datetime | None]:
    """Return fields from an explicitly identified location object."""
    for item in _collect_objects(data):
        for key in ("vehicleLocation", "location"):
            location = item.get(key)
            if not isinstance(location, dict):
                continue
            latitude = _coordinate(location.get("latitude"))
            longitude = _coordinate(location.get("longitude"))
            if latitude is None or longitude is None:
                continue
            return (
                latitude,
                longitude,
                _first_string(location, "displayName", "locationName"),
                _timestamp(location, "locationAcquisitionDatetime", "lastTimestamp"),
            )
    return None, None, None, None


def _coordinate(value: Any) -> float | None:
    """Parse a numeric coordinate supplied as a number or string."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _trip(data: dict[str, Any], section_name: str, direct_key: str) -> tuple[float | None, str | None]:
    direct = _number(data, direct_key)
    for item in _collect_objects(data):
        if item.get("section") == section_name:
            values = item.get("values")
            if isinstance(values, list) and values and isinstance(values[0], dict):
                text = values[0].get("value")
                if isinstance(text, str):
                    parts = text.split(maxsplit=1)
                    try:
                        return float(parts[0]), parts[1] if len(parts) > 1 else None
                    except ValueError:
                        pass
    return direct


_DOORS = {
    ("Driver Side", "Door"): "driver_side_door",
    ("Driver Side", "Window"): "driver_side_window",
    ("Passenger Side", "Door"): "passenger_side_door",
    ("Passenger Side", "Window"): "passenger_side_window",
    ("Driver Side", "Rear Door"): "rear_driver_side_door",
    ("Driver Side", "Rear Window"): "rear_driver_side_window",
    ("Passenger Side", "Rear Door"): "rear_passenger_side_door",
    ("Passenger Side", "Rear Window"): "rear_passenger_side_window",
    ("Other", "Hatch"): "hatch",
    ("Other", "Bonnet"): "bonnet",
    ("Other", "Moonroof"): "moonroof",
}


def _door_states(data: dict[str, Any]) -> dict[str, LexusAUDoorState]:
    result: dict[str, LexusAUDoorState] = {}
    for category in _collect_objects(data):
        label, sections = category.get("category"), category.get("sections")
        if not isinstance(label, str) or not isinstance(sections, list):
            continue
        for section in sections:
            if not isinstance(section, dict):
                continue
            key = _DOORS.get((label, section.get("section")))  # type: ignore
            values = section.get("values")
            if not key or not isinstance(values, list):
                continue
            texts = [value.get("value", "").lower() for value in values if isinstance(value, dict)]
            result[key] = LexusAUDoorState(
                closed=True if "closed" in texts else False if "open" in texts else None,
                locked=True if "locked" in texts else False if "unlocked" in texts else None,
            )
    return result


def _all_locked(doors: dict[str, LexusAUDoorState]) -> bool | None:
    values = [value.locked for value in doors.values() if value.locked is not None]
    return all(values) if values else None


def _engine_state(data: dict[str, Any]) -> bool | None:
    for item in _collect_objects(data):
        if set(item).issuperset({"vin", "status"}):
            value = item.get("status")
            if value in ("1", 1, True):
                return True
            if value in ("0", "2", 0, False):
                return False
    return None


def _hazards(data: dict[str, Any]) -> bool | None:
    for item in _collect_objects(data):
        if item.get("section") == "Hazards":
            values = item.get("values")
            if isinstance(values, list) and values and isinstance(values[0], dict):
                value = str(values[0].get("value", "")).lower()
                return True if value == "on" else False if value == "off" else None
    return None
