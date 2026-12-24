"""Home Assistant setup for Lexus Connected AU."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry  # type: ignore
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD  # type: ignore
from homeassistant.core import HomeAssistant  # type: ignore
from homeassistant.helpers.httpx_client import create_async_httpx_client  # type: ignore

from .api import LexusAUToken
from .api.brands import BRAND_LEXUS, DEFAULT_BRAND
from .api.polling_client import LexusAUPollingClient
from .const import CONF_BRAND, CONF_DEVICE_ID, CONF_TOKEN, CONF_VIN, DOMAIN, PLATFORMS
from .live_coordinator import LexusAULiveCoordinator
from .token_storage import export_token_data, restore_token

LexusAUConfigEntry = ConfigEntry


async def async_setup_entry(hass: HomeAssistant, entry: LexusAUConfigEntry) -> bool:  # type: ignore
    def persist_refreshed_token(token: LexusAUToken) -> None:
        hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, CONF_TOKEN: export_token_data(token)},
        )

    client = LexusAUPollingClient(
        username=entry.data[CONF_EMAIL],
        password=entry.data[CONF_PASSWORD],
        vin=entry.data[CONF_VIN],
        device_id=entry.data[CONF_DEVICE_ID],
        brand=entry.data.get(CONF_BRAND, DEFAULT_BRAND),
        http_client=create_async_httpx_client(
            hass,
            follow_redirects=False,
            timeout=30.0,
        ),
        allow_full_login=False,
        token_refresh_callback=persist_refreshed_token,
    )
    restore_token(client, entry.data.get(CONF_TOKEN))
    coordinator = LexusAULiveCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: LexusAUConfigEntry) -> bool:  # type: ignore
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    coordinator: LexusAULiveCoordinator = hass.data[DOMAIN].pop(entry.entry_id)
    await coordinator.async_shutdown()
    if not hass.data[DOMAIN]:
        hass.data.pop(DOMAIN)
    return unload_ok


async def async_migrate_entry(hass: HomeAssistant, entry: LexusAUConfigEntry) -> bool:
    """Add the Lexus brand to entries created before brand selection."""
    from .config_flow import LexusAUConfigFlow

    if entry.version >= LexusAUConfigFlow.VERSION:
        return True

    data = {**entry.data, CONF_BRAND: entry.data.get(CONF_BRAND, BRAND_LEXUS)}
    unique_id = entry.unique_id
    if unique_id and not unique_id.startswith(f"{data[CONF_BRAND]}::"):
        unique_id = f"{data[CONF_BRAND]}::{unique_id}"
    hass.config_entries.async_update_entry(
        entry,
        data=data,
        unique_id=unique_id,
        version=LexusAUConfigFlow.VERSION,
    )
    return True
