"""Queued seat heating and ventilation preferences."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity  # type: ignore
from homeassistant.config_entries import ConfigEntry  # type: ignore
from homeassistant.core import HomeAssistant  # type: ignore
from homeassistant.exceptions import HomeAssistantError  # type: ignore
from homeassistant.helpers.entity_platform import AddEntitiesCallback  # type: ignore

from .api.models import CLIMATE_SEATS
from .const import DOMAIN
from .coordinator import LexusAUCoordinator
from .entity import LexusAUClimatePreferenceEntity, setup_climate_entities


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: LexusAUCoordinator = hass.data[DOMAIN][entry.entry_id]
    setup_climate_entities(
        coordinator,
        entry,
        async_add_entities,
        [LexusAUSeatPreference(coordinator, key) for key in CLIMATE_SEATS],
    )


class LexusAUSeatPreference(LexusAUClimatePreferenceEntity, SelectEntity):
    _attr_icon = "mdi:car-seat"

    def __init__(self, coordinator: LexusAUCoordinator, preference_key: str) -> None:
        super().__init__(coordinator, preference_key)
        self._attr_translation_key = f"climate_{preference_key}"

    @property
    def options(self) -> list[str]:
        """Return the available modes for this seat preference."""
        settings = self.coordinator.climate_settings
        return list(settings.seat_options(self.preference_key)) if settings is not None else []

    @property
    def current_option(self) -> str | None:
        """Return the currently selected seat preference."""
        settings = self.coordinator.climate_settings
        value = settings.preference_value(self.preference_key) if settings is not None else None
        return value if isinstance(value, str) else None

    async def async_select_option(self, option: str) -> None:
        """Stage a supported seat heating or ventilation mode."""
        if option not in ("off", "heat", "vent") or option not in self.options:
            raise HomeAssistantError(f"Unsupported seat preference: {option}")
        await self.coordinator.async_stage_climate_preferences({self.preference_key: option})
