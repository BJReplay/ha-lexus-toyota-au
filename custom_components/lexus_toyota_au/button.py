"""Button entities for Lexus Connected AU."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription  # type: ignore
from homeassistant.config_entries import ConfigEntry  # type: ignore
from homeassistant.core import HomeAssistant  # type: ignore
from homeassistant.helpers import entity_registry as er  # type: ignore
from homeassistant.helpers.entity_platform import AddEntitiesCallback  # type: ignore

from .const import DOMAIN
from .coordinator import LexusAUCoordinator
from .entity import LexusAUClimatePreferenceEntity, LexusAUEntity, setup_climate_entities

_LOGGER = logging.getLogger(__name__)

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
        key="lock_boot",
        translation_key="lock_boot",
        icon="mdi:car-back",
        method_name="async_lock_boot",
    ),
    LexusAUButtonDescription(
        key="unlock_boot",
        translation_key="unlock_boot",
        icon="mdi:car-back",
        method_name="async_unlock_boot",
    ),
    LexusAUButtonDescription(
        key="flash_headlights",
        translation_key="flash_headlights",
        icon="mdi:car-light-high",
        method_name="async_flash_headlights",
    ),
    LexusAUButtonDescription(
        key="sound_horn",
        translation_key="sound_horn",
        icon="mdi:bullhorn",
        method_name="async_sound_horn",
    ),
    LexusAUButtonDescription(
        key="buzzer_warning",
        translation_key="buzzer_warning",
        icon="mdi:volume-high",
        method_name="async_buzzer_warning",
    ),
)

# Unique IDs renamed in v0.3.06.
BUTTON_UNIQUE_ID_MIGRATIONS = {
    "lock_boot_trial": "lock_boot",
    "unlock_boot_trial": "unlock_boot",
    "flash_headlights_trial": "flash_headlights",
    "sound_horn_trial": "sound_horn",
    "buzzer_warning_trial": "buzzer_warning",
}

def migrate_button_unique_ids(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> None:
    """Migrate legacy button unique IDs without recreating entities."""
    registry = er.async_get(hass)

    for old_key, new_key in BUTTON_UNIQUE_ID_MIGRATIONS.items():
        old_unique_id = f"{entry.entry_id}_{old_key}"
        new_unique_id = f"{entry.entry_id}_{new_key}"

        old_entity_id = registry.async_get_entity_id(
            "button", DOMAIN, old_unique_id
        )
        if old_entity_id is None:
            # Fresh installation or already migrated.
            continue

        entity = registry.async_get(old_entity_id)
        if entity is None or entity.config_entry_id != entry.entry_id:
            _LOGGER.warning(
                "Skipping button migration for %s: "
                "entity registry ownership mismatch",
                old_entity_id,
            )
            continue

        # Detect an entity already registered with the new unique ID.
        new_entity_id = registry.async_get_entity_id(
            "button", DOMAIN, new_unique_id
        )
        if new_entity_id is not None:
            _LOGGER.warning(
                "Skipping button migration for %s: "
                "new unique ID %s already belongs to %s",
                old_entity_id,
                new_unique_id,
                new_entity_id,
            )
            continue

        registry.async_update_entity(
            old_entity_id,
            new_unique_id=new_unique_id,
        )

        _LOGGER.debug(
            "Migrated button %s: unique ID %s -> %s",
            old_entity_id,
            old_unique_id,
            new_unique_id,
        )

async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up button entities from a config entry."""
    migrate_button_unique_ids(hass, entry)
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
        """Report whether climate settings are available to apply."""
        return self.coordinator.climate_settings is not None

    @property
    def available(self) -> bool:
        """Enable the button only when climate changes are pending."""
        return super().available and self.coordinator.pending_climate_count > 0

    async def async_press(self) -> None:
        """Apply the staged climate preference changes."""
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
