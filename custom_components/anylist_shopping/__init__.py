"""The Anylist Shopping custom integration."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

DOMAIN = "anylist_shopping"


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the Anylist Shopping integration."""
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Anylist Shopping from a config entry."""
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = {}
    await hass.config_entries.async_forward_entry_setups(entry, ["todo"])
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload an Anylist Shopping config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, ["todo"])
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unloaded
