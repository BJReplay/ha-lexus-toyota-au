"""Common entity helpers for Lexus Connected AU."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry  # type: ignore
from homeassistant.core import callback  # type: ignore
from homeassistant.helpers.device_registry import DeviceInfo  # type: ignore
from homeassistant.helpers.entity_platform import AddEntitiesCallback  # type: ignore
from homeassistant.helpers.update_coordinator import CoordinatorEntity  # type: ignore

from .const import DOMAIN
from .coordinator import LexusAUCoordinator


class LexusAUEntity(CoordinatorEntity[LexusAUCoordinator]):
    """Base Lexus Connected AU entity."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: LexusAUCoordinator, unique_key: str) -> None:
        """Initialize the base entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.entry.entry_id}_{unique_key}"

    @property
    def available(self) -> bool:
        """Retain last-known state during temporary cloud outages."""
        return super().available or self.coordinator.has_cached_data_for_transient_failure

    @property
    def device_info(self) -> DeviceInfo:
        """Return Home Assistant device metadata."""
        snapshot = self.coordinator.data
        return DeviceInfo(
            identifiers={(DOMAIN, self.coordinator.client.vin)},
            manufacturer=self.coordinator.client.brand_name,
            model=snapshot.vehicle.model_name,
            name=snapshot.vehicle.display_name,
            serial_number=snapshot.vehicle.redacted_vin,
        )


class LexusAUClimatePreferenceEntity(LexusAUEntity):
    """A draft climate preference, with capabilities from confirmed cloud data."""

    def __init__(self, coordinator: LexusAUCoordinator, preference_key: str) -> None:
        super().__init__(coordinator, f"climate_{preference_key}")
        self.preference_key = preference_key

    @property
    def supported(self) -> bool:
        """Report whether confirmed settings expose this preference."""
        settings = self.coordinator.climate_settings
        return settings is not None and settings.supports_preference(self.preference_key)

    @property
    def available(self) -> bool:
        """Require both entity availability and preference support."""
        return super().available and self.supported

    @property
    def extra_state_attributes(self) -> dict[str, bool | int | str | None]:
        """Expose validation and count details for staged preferences."""
        return self.coordinator.climate_pending_attributes


def setup_climate_entities(
    coordinator: LexusAUCoordinator,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
    entities: list[LexusAUClimatePreferenceEntity],
) -> None:
    """Discover recovered climate capabilities without requiring a reload."""
    added: set[str] = set()

    @callback
    def discover() -> None:
        new_entities = [entity for entity in entities if entity.preference_key not in added and entity.supported]
        if new_entities:
            added.update(entity.preference_key for entity in new_entities)
            async_add_entities(new_entities)

    entry.async_on_unload(coordinator.async_add_listener(discover))
    discover()
