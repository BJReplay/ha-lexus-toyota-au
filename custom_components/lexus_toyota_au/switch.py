"""Switch platform for Lexus Connected AU."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity  # type: ignore
from homeassistant.config_entries import ConfigEntry  # type: ignore
from homeassistant.core import HomeAssistant  # type: ignore
from homeassistant.helpers.entity_platform import AddEntitiesCallback  # type: ignore

from .api.models import CLIMATE_SWITCHES
from .const import DOMAIN
from .coordinator import LexusAUCoordinator
from .entity import LexusAUClimatePreferenceEntity, LexusAUEntity, setup_climate_entities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Lexus vehicle switch entities."""
    coordinator: LexusAUCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([LexusAUVehicleEngineSwitch(coordinator)])
    setup_climate_entities(
        coordinator,
        entry,
        async_add_entities,
        [LexusAUClimatePreferenceSwitch(coordinator, key) for key in (*CLIMATE_SWITCHES, "extended_runtime")],
    )


class LexusAUClimatePreferenceSwitch(LexusAUClimatePreferenceEntity, SwitchEntity):
    _attr_icon = "mdi:car-settings"

    def __init__(self, coordinator: LexusAUCoordinator, preference_key: str) -> None:
        super().__init__(coordinator, preference_key)
        self._attr_translation_key = f"climate_{preference_key}"

    @property
    def is_on(self) -> bool | None:
        """Return the staged or confirmed boolean preference value."""
        settings = self.coordinator.climate_settings
        value = settings.preference_value(self.preference_key) if settings is not None else None
        return value if isinstance(value, bool) else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Stage this climate preference as enabled."""
        await self.coordinator.async_stage_climate_preferences({self.preference_key: True})

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stage this climate preference as disabled."""
        await self.coordinator.async_stage_climate_preferences({self.preference_key: False})


class LexusAUVehicleEngineSwitch(LexusAUEntity, SwitchEntity):
    """Represents the vehicle's remote engine start/stop capability."""

    _attr_translation_key = "vehicle_engine"

    def __init__(self, coordinator: LexusAUCoordinator) -> None:
        """Initialize the vehicle engine switch."""
        super().__init__(coordinator, "vehicle_engine")

    @property
    def is_on(self) -> bool | None:
        """Return engine state from the latest coordinator snapshot."""
        return self.coordinator.data.status.engine_running

    @property
    def icon(self) -> str:
        """Return an icon reflecting the current engine state."""
        if self.is_on is True:
            return "mdi:engine"
        return "mdi:engine-off"

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Start the vehicle engine."""
        await self.coordinator.async_engine_start()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop the vehicle engine."""
        await self.coordinator.async_engine_stop()
