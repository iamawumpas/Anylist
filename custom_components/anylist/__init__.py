"""AnyList dashboard integration."""
from aioanylist import AuthenticationError
from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady

from .const import DOMAIN
from .coordinator import AnyListManager
from .websocket import register_websocket


async def async_setup(hass, config):
    hass.data.setdefault(DOMAIN, {})
    register_websocket(hass)
    return True


async def async_setup_entry(hass, entry: ConfigEntry):
    manager = AnyListManager(hass, entry)
    try:
        await manager.connect()
    except AuthenticationError as err:
        raise ConfigEntryAuthFailed("AnyList authentication failed") from err
    except Exception as err:
        raise ConfigEntryNotReady("Unable to connect to AnyList") from err
    hass.data[DOMAIN][entry.entry_id] = manager
    return True


async def async_unload_entry(hass, entry: ConfigEntry):
    manager = hass.data[DOMAIN].pop(entry.entry_id, None)
    if manager:
        await manager.close()
    return True
