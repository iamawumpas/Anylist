"""AnyList shopping integration."""

from datetime import timedelta
import logging

from aioanylist import AnyListClient, AnyListError, AuthenticationError, AuthTokens

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_ACCESS_TOKEN,
    CONF_CLIENT_ID,
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
    CONF_USER_LOCALE,
    DOMAIN,
)
from .services import async_register_services

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.TODO]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register the temporary category-order proof-of-concept action."""
    async_register_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Connect using the stored session and load the selected list."""

    async def save_tokens(tokens: AuthTokens | None) -> None:
        if tokens is not None:
            hass.config_entries.async_update_entry(
                entry,
                data={
                    **entry.data,
                    CONF_ACCESS_TOKEN: tokens.access_token,
                    CONF_REFRESH_TOKEN: tokens.refresh_token,
                },
            )

    client = AnyListClient(
        async_get_clientsession(hass),
        tokens=AuthTokens(
            user_id=entry.data[CONF_USER_ID],
            access_token=entry.data[CONF_ACCESS_TOKEN],
            refresh_token=entry.data[CONF_REFRESH_TOKEN],
            user_locale=entry.data.get(CONF_USER_LOCALE),
        ),
        user_email=entry.data[CONF_EMAIL],
        client_id=entry.data[CONF_CLIENT_ID],
        token_callback=save_tokens,
    )

    async def update_data():
        try:
            if not client.state.loaded_once:
                return await client.load(load_tag_data=False, restore_pending=False)
            return await client.refresh()
        except AuthenticationError as err:
            raise ConfigEntryAuthFailed("AnyList authentication failed") from err
        except (AnyListError, TimeoutError) as err:
            raise UpdateFailed("Unable to refresh AnyList data") from err

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        config_entry=entry,
        name=DOMAIN,
        update_method=update_data,
        update_interval=timedelta(seconds=60),
    )
    setup_complete = False
    try:
        await coordinator.async_config_entry_first_refresh()
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = (coordinator, client)
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        setup_complete = True
    finally:
        if not setup_complete:
            hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
            await client.close()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the entity and close the client."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    _, client = hass.data[DOMAIN].pop(entry.entry_id)
    await client.close()
    return True
