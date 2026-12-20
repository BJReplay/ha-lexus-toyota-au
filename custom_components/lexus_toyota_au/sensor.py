"""Sensor entities for Lexus Connected AU."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from homeassistant.components.sensor import (  # type: ignore
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry  # type: ignore
from homeassistant.const import (  # type: ignore
    PERCENTAGE,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant  # type: ignore
from homeassistant.helpers.entity import EntityCategory  # type: ignore
from homeassistant.helpers.entity_platform import AddEntitiesCallback  # type: ignore

from .const import DOMAIN
from .coordinator import LexusAUCoordinator
from .entity import LexusAUEntity
from .live_coordinator import LexusAULiveCoordinator


@dataclass(frozen=True, kw_only=True)
class LexusAUSensorDescription(SensorEntityDescription):
    """Description of a Lexus AU status sensor."""

    value_attr: str
    unit_attr: str | None = None
    source: Literal["status", "health_report", "climate_settings"] = "status"


SENSORS: tuple[LexusAUSensorDescription, ...] = (
    LexusAUSensorDescription(
        key="last_vehicle_update",
        translation_key="vehicle_data_timestamp",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_attr="last_vehicle_update",
    ),
    LexusAUSensorDescription(
        key="last_successful_integration_update",
        translation_key="last_successful_integration_update",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_attr="fetched_at",
    ),
    LexusAUSensorDescription(
        key="last_location_update",
        translation_key="last_location_update",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_attr="location_updated_at",
    ),
    LexusAUSensorDescription(
        key="climate_temperature_setpoint",
        translation_key="climate_temperature_setpoint",
        device_class=SensorDeviceClass.TEMPERATURE,
        icon="mdi:thermostat",
        value_attr="temperature",
        unit_attr="temperature_unit",
        source="climate_settings",
    ),
    LexusAUSensorDescription(
        key="location_name",
        translation_key="location_name",
        icon="mdi:map-marker",
        value_attr="location_display_name",
    ),
    LexusAUSensorDescription(
        key="fuel_level",
        translation_key="fuel_level",
        icon="mdi:gas-station",
        native_unit_of_measurement=PERCENTAGE,
        value_attr="fuel_level",
    ),
    LexusAUSensorDescription(
        key="distance_to_empty",
        translation_key="distance_to_empty",
        icon="mdi:map-marker-distance",
        value_attr="distance_to_empty",
        unit_attr="distance_to_empty_unit",
    ),
    LexusAUSensorDescription(
        key="next_service_distance",
        translation_key="next_service_distance",
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:car-wrench",
        value_attr="next_service_distance",
        unit_attr="next_service_distance_unit",
    ),
    LexusAUSensorDescription(
        key="service_due",
        translation_key="service_due",
        icon="mdi:car-wrench",
        value_attr="service_due",
        source="health_report",
    ),
    LexusAUSensorDescription(
        key="odometer",
        translation_key="odometer",
        icon="mdi:counter",
        value_attr="odometer",
        unit_attr="odometer_unit",
    ),
    LexusAUSensorDescription(
        key="trip_a",
        translation_key="trip_a",
        icon="mdi:map-marker-path",
        value_attr="trip_a",
        unit_attr="trip_a_unit",
    ),
    LexusAUSensorDescription(
        key="trip_b",
        translation_key="trip_b",
        icon="mdi:map-marker-path",
        value_attr="trip_b",
        unit_attr="trip_b_unit",
    ),
    LexusAUSensorDescription(
        key="vehicle_speed",
        translation_key="vehicle_speed",
        icon="mdi:speedometer",
        value_attr="speed",
        unit_attr="speed_unit",
    ),
    LexusAUSensorDescription(
        key="caution_count",
        translation_key="caution_count",
        icon="mdi:alert-circle-outline",
        value_attr="caution_count",
    ),
    LexusAUSensorDescription(
        key="front_left_tire_pressure",
        translation_key="front_left_tire_pressure",
        device_class=SensorDeviceClass.PRESSURE,
        icon="mdi:car-tire-alert",
        value_attr="front_left_tire_pressure",
        unit_attr="front_left_tire_pressure_unit",
    ),
    LexusAUSensorDescription(
        key="front_right_tire_pressure",
        translation_key="front_right_tire_pressure",
        device_class=SensorDeviceClass.PRESSURE,
        icon="mdi:car-tire-alert",
        value_attr="front_right_tire_pressure",
        unit_attr="front_right_tire_pressure_unit",
    ),
    LexusAUSensorDescription(
        key="rear_left_tire_pressure",
        translation_key="rear_left_tire_pressure",
        device_class=SensorDeviceClass.PRESSURE,
        icon="mdi:car-tire-alert",
        value_attr="rear_left_tire_pressure",
        unit_attr="rear_left_tire_pressure_unit",
    ),
    LexusAUSensorDescription(
        key="rear_right_tire_pressure",
        translation_key="rear_right_tire_pressure",
        device_class=SensorDeviceClass.PRESSURE,
        icon="mdi:car-tire-alert",
        value_attr="rear_right_tire_pressure",
        unit_attr="rear_right_tire_pressure_unit",
    ),
    LexusAUSensorDescription(
        key="spare_tire_pressure",
        translation_key="spare_tire_pressure",
        device_class=SensorDeviceClass.PRESSURE,
        icon="mdi:car-tire-alert",
        value_attr="spare_tire_pressure",
        unit_attr="spare_tire_pressure_unit",
    ),
    LexusAUSensorDescription(
        key="last_tire_pressure_update",
        translation_key="last_tire_pressure_update",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_attr="tire_pressure_updated_at",
    ),
)

EV_SENSORS: tuple[LexusAUSensorDescription, ...] = (
    LexusAUSensorDescription(
        key="interior_temperature",
        translation_key="interior_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        icon="mdi:thermometer",
        value_attr="interior_temperature",
    ),
    LexusAUSensorDescription(
        key="total_range",
        translation_key="total_range",
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:map-marker-distance",
        value_attr="total_range",
        unit_attr="total_range_unit",
    ),
    LexusAUSensorDescription(
        key="ev_range",
        translation_key="ev_range",
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:ev-station",
        value_attr="ev_range",
        unit_attr="ev_range_unit",
    ),
    LexusAUSensorDescription(
        key="ev_range_with_climate",
        translation_key="ev_range_with_climate",
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:car-defrost-front",
        value_attr="ev_range_with_climate",
        unit_attr="ev_range_unit",
    ),
    LexusAUSensorDescription(
        key="battery_level",
        translation_key="battery_level",
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        value_attr="battery_level",
    ),
    LexusAUSensorDescription(
        key="remaining_charge_time",
        translation_key="remaining_charge_time",
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:timer-outline",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        value_attr="remaining_charge_time_minutes",
    ),
    LexusAUSensorDescription(
        key="plug_status",
        translation_key="plug_status",
        icon="mdi:ev-plug-type2",
        value_attr="plug_status",
        entity_registry_enabled_default=False,
    ),
    LexusAUSensorDescription(
        key="plug_status_state",
        translation_key="plug_status_state",
        device_class=SensorDeviceClass.ENUM,
        options=[
            "Unplugged or Charger Off",
            "Waiting for scheduled charge",
            "Charging",
            "Charging complete",
            "Unknown",
        ],
        icon="mdi:ev-plug-type2",
        value_attr="plug_status_state",
    ),
    LexusAUSensorDescription(
        key="plug_in_history",
        translation_key="plug_in_history",
        icon="mdi:history",
        value_attr="plug_in_history",
        entity_registry_enabled_default=False,
    ),
    LexusAUSensorDescription(
        key="connector_status",
        translation_key="connector_status",
        icon="mdi:power-plug",
        value_attr="connector_status",
        entity_registry_enabled_default=False,
    ),
    LexusAUSensorDescription(
        key="connector_status_state",
        translation_key="connector_status_state",
        device_class=SensorDeviceClass.ENUM,
        options=[
            "Unplugged",
            "Unlocked",
            "Locked",
            "Unknown",
        ],
        icon="mdi:power-plug",
        value_attr="connector_status_state",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Lexus AU status sensors."""
    coordinator: LexusAULiveCoordinator = hass.data[DOMAIN][entry.entry_id]
    descriptions = SENSORS + (EV_SENSORS if coordinator.data.vehicle.supports_ev_data else ())
    entities: list[SensorEntity] = [
        LexusAUSensor(coordinator, description) for description in descriptions
    ]
    entities.append(LexusAUPollModeSensor(coordinator))
    async_add_entities(entities)


class LexusAUSensor(LexusAUEntity, SensorEntity):
    """A sensor derived from the current Lexus AU status snapshot."""

    entity_description: LexusAUSensorDescription

    def __init__(
        self,
        coordinator: LexusAUCoordinator,
        description: LexusAUSensorDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        """Return the current sensor value."""
        if self.entity_description.source == "health_report":
            report = self.coordinator.data.health_report
            return getattr(report, self.entity_description.value_attr) if report else None
        if self.entity_description.source == "climate_settings":
            settings = self.coordinator.data.climate_settings
            return getattr(settings, self.entity_description.value_attr) if settings else None
        return getattr(self.coordinator.data.status, self.entity_description.value_attr)

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return a dynamic unit when the payload provides one."""
        if self.entity_description.unit_attr is None:
            return super().native_unit_of_measurement
        if self.entity_description.source == "climate_settings":
            settings = self.coordinator.data.climate_settings
            return getattr(settings, self.entity_description.unit_attr) if settings else None
        return getattr(self.coordinator.data.status, self.entity_description.unit_attr)


class LexusAUPollModeSensor(LexusAUEntity, SensorEntity):
    """Expose the adaptive background polling mode as a diagnostic sensor."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:sync"
    _attr_translation_key = "poll_mode"

    def __init__(self, coordinator: LexusAULiveCoordinator) -> None:
        """Initialize the poll mode sensor."""
        super().__init__(coordinator, "poll_mode")
        self._live_coordinator = coordinator

    @property
    def native_value(self) -> str:
        """Return the current polling mode's display label."""
        return self._live_coordinator.poll_mode.label
