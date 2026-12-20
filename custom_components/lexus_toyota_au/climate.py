"""Thermostat-style editor for queued remote-start climate preferences."""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import ClimateEntity, ClimateEntityFeature, HVACMode  # type: ignore
from homeassistant.components.climate.const import ATTR_HVAC_MODE  # type: ignore
from homeassistant.config_entries import ConfigEntry  # type: ignore
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature  # type: ignore
from homeassistant.core import HomeAssistant  # type: ignore
from homeassistant.exceptions import HomeAssistantError  # type: ignore
from homeassistant.helpers.entity_platform import AddEntitiesCallback  # type: ignore

from .api.models import ClimatePreferenceValue
from .const import DOMAIN
from .coordinator import LexusAUCoordinator
from .entity import LexusAUClimatePreferenceEntity, setup_climate_entities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the climate preference entity for a config entry."""
    coordinator: LexusAUCoordinator = hass.data[DOMAIN][entry.entry_id]
    setup_climate_entities(coordinator, entry, async_add_entities, [LexusAUClimatePreferences(coordinator)])


class LexusAUClimatePreferences(LexusAUClimatePreferenceEntity, ClimateEntity):
    """Edit saved preferences, never the running vehicle's HVAC."""

    _attr_translation_key = "remote_start_climate_preferences"
    _attr_icon = "mdi:car-settings"
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.AUTO]
    _attr_supported_features = ClimateEntityFeature.TARGET_TEMPERATURE | ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF

    def __init__(self, coordinator: LexusAUCoordinator) -> None:
        super().__init__(coordinator, "temperature")

    @property
    def supported(self) -> bool:
        """Report whether saved climate settings support this entity."""
        settings = self.coordinator.climate_settings
        return super().supported and settings is not None and settings.settings_on is not None

    @property
    def hvac_mode(self) -> HVACMode | None:
        """Return the saved preference mode, if it is known."""
        settings = self.coordinator.climate_settings
        if settings is None or settings.settings_on is None:
            return None
        return HVACMode.AUTO if settings.settings_on else HVACMode.OFF

    @property
    def native_temperature_unit(self) -> str:
        """Return the saved temperature unit or Celsius as a fallback."""
        settings = self.coordinator.climate_settings
        return settings.temperature_unit if settings is not None and settings.temperature_unit is not None else UnitOfTemperature.CELSIUS

    @property
    def native_target_temperature(self) -> float | None:
        """Return the saved remote-start target temperature."""
        settings = self.coordinator.climate_settings
        return settings.temperature if settings is not None else None

    @property
    def min_temp(self) -> float:
        """Return the minimum supported saved temperature."""
        settings = self.coordinator.climate_settings
        return settings.min_temperature if settings is not None and settings.min_temperature is not None else super().min_temp

    @property
    def max_temp(self) -> float:
        """Return the maximum supported saved temperature."""
        settings = self.coordinator.climate_settings
        return settings.max_temperature if settings is not None and settings.max_temperature is not None else super().max_temp

    @property
    def target_temperature_step(self) -> float | None:
        """Return the supported increment for the saved target temperature."""
        settings = self.coordinator.climate_settings
        return settings.temperature_step if settings is not None else None

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Stage a saved preference mode without changing the running HVAC."""
        if hvac_mode not in self.hvac_modes:
            raise HomeAssistantError(f"Unsupported preference mode: {hvac_mode}")
        await self.coordinator.async_stage_climate_preferences({"settings_on": hvac_mode == HVACMode.AUTO})

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Stage supplied temperature or mode changes for later application."""
        changes: dict[str, ClimatePreferenceValue] = {}
        if ATTR_TEMPERATURE in kwargs:
            changes["temperature"] = kwargs[ATTR_TEMPERATURE]
        if ATTR_HVAC_MODE in kwargs:
            mode = kwargs[ATTR_HVAC_MODE]
            if mode not in self.hvac_modes:
                raise HomeAssistantError(f"Unsupported preference mode: {mode}")
            changes["settings_on"] = mode == HVACMode.AUTO
        if not changes:
            raise HomeAssistantError("No climate temperature or preference mode was supplied")
        await self.coordinator.async_stage_climate_preferences(changes)

    async def async_turn_on(self) -> None:
        """Stage automatic remote-start climate mode."""
        await self.async_set_hvac_mode(HVACMode.AUTO)

    async def async_turn_off(self) -> None:
        """Stage disabled remote-start climate mode."""
        await self.async_set_hvac_mode(HVACMode.OFF)
