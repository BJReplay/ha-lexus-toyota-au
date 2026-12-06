"""Button entities for Lexus Connected AU."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription  # type: ignore
from homeassistant.config_entries import ConfigEntry  # type: ignore
from homeassistant.core import HomeAssistant  # type: ignore
from homeassistant.helpers.entity_platform import AddEntitiesCallback  # type: ignore

from .const import DOMAIN
from .coordinator import LexusAUCoordinator
from .entity import LexusAUClimatePreferenceEntity, LexusAUEntity, setup_climate_entities


@dataclass(frozen=True, kw_only=True)
class LexusAUButtonDescription(ButtonEntityDescription):
    """Description of a Lexus AU action button."""

    method_name: str
    capability_key: str | None = None


BUTTONS: tuple[LexusAUButtonDescription, ...] = (
    LexusAUButtonDescription(
        key="refresh_vehicle",
        translation_key="refresh_vehicle",
        icon="mdi:refresh",
        method_name="async_refresh_vehicle",
    ),
    LexusAUButtonDescription(
        key="wake_vehicle",
        translation_key="wake_vehicle",
        icon="mdi:car-key",
        method_name="async_wake_vehicle",
    ),
    LexusAUButtonDescription(
        key="lock_doors",
        translation_key="lock_doors",
        icon="mdi:lock",
        method_name="async_lock_doors",
        capability_key="dlockUnlockCapable",
    ),
    LexusAUButtonDescription(
        key="unlock_doors",
        translation_key="unlock_doors",
        icon="mdi:lock-open-variant",
        method_name="async_unlock_doors",
        capability_key="dlockUnlockCapable",
    ),
    LexusAUButtonDescription(
        key="flash_hazards",
        translation_key="flash_hazards",
        icon="mdi:car-light-alert",
        method_name="async_flash_hazards",
    ),
    LexusAUButtonDescription(
        key="engine_start",
        translation_key="engine_start",
        icon="mdi:engine-outline",
        method_name="async_engine_start",
    ),
    LexusAUButtonDescription(
        key="engine_stop",
        translation_key="engine_stop",
        icon="mdi:engine-off-outline",
        method_name="async_engine_stop",
    ),
    LexusAUButtonDescription(
        key="lock_boot_trial",
        translation_key="lock_boot_trial",
        icon="mdi:car-back",
        method_name="async_lock_boot_trial",
    ),
    LexusAUButtonDescription(
        key="unlock_boot_trial",
        translation_key="unlock_boot_trial",
        icon="mdi:car-back",
        method_name="async_unlock_boot_trial",
    ),
    LexusAUButtonDescription(
        key="flash_headlights_trial",
        translation_key="flash_headlights_trial",
        icon="mdi:car-light-high",
        method_name="async_flash_headlights_trial",
    ),
    LexusAUButtonDescription(
        key="sound_horn_trial",
        translation_key="sound_horn_trial",
        icon="mdi:bullhorn",
        method_name="async_sound_horn_trial",
    ),
    LexusAUButtonDescription(
        key="buzzer_warning_trial",
        translation_key="buzzer_warning_trial",
        icon="mdi:volume-high",
        method_name="async_buzzer_warning_trial",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up button entities from a config entry."""
    coordinator: LexusAUCoordinator = hass.data[DOMAIN][entry.entry_id]
    descriptions = (
        description
        for description in BUTTONS
        if description.capability_key is None
        or coordinator.data.vehicle.supports_remote_capability(description.capability_key) is not False
    )
    async_add_entities(LexusAUButton(coordinator, description) for description in descriptions)
    setup_climate_entities(coordinator, entry, async_add_entities, [LexusAUApplyClimatePreferences(coordinator)])


class LexusAUApplyClimatePreferences(LexusAUClimatePreferenceEntity, ButtonEntity):
    _attr_translation_key = "apply_climate_preferences"
    _attr_icon = "mdi:content-save-check"

    def __init__(self, coordinator: LexusAUCoordinator) -> None:
        super().__init__(coordinator, "apply_preferences")

    @property
    def supported(self) -> bool:
        return self.coordinator.climate_settings is not None

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.pending_climate_count > 0

    async def async_press(self) -> None:
        await self.coordinator.async_apply_climate_preferences()


class LexusAUButton(LexusAUEntity, ButtonEntity):
    """A button that triggers a Lexus AU remote action."""

    entity_description: LexusAUButtonDescription

    def __init__(
        self,
        coordinator: LexusAUCoordinator,
        description: LexusAUButtonDescription,
    ) -> None:
        """Initialize the button."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    async def async_press(self) -> None:
        """Execute the configured coordinator action."""
        await getattr(self.coordinator, self.entity_description.method_name)()
