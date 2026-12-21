"""AnyList shopping integration."""

from datetime import timedelta
import logging

from aioanylist import AnyListClient, AnyListError, AuthenticationError, AuthTokens

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
import voluptuous as vol

from .const import (
    CONF_ACCESS_TOKEN,
    CONF_CLIENT_ID,
    CONF_LIST_ID,
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
    CONF_USER_LOCALE,
    DOMAIN,
)
from .pending import PendingEdits
from .sync import async_replay

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.TODO]


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register administrator actions."""

    async def selected_pending(call: ServiceCall) -> PendingEdits:
        user = await hass.auth.async_get_user(call.context.user_id) if call.context.user_id else None
        if user is None or not user.is_admin:
            raise HomeAssistantError("Only an administrator can manage AnyList edits")
        entity = er.async_get(hass).async_get(call.data["entity_id"])
        if entity is None or entity.platform != DOMAIN or not entity.config_entry_id:
            raise HomeAssistantError("Select an Anylist Shopping entity")
        runtime = hass.data.get(DOMAIN, {}).get(entity.config_entry_id)
        if runtime is None:
            raise HomeAssistantError("The selected integration is not loaded")
        _, _, pending = runtime
        return pending

    async def discard_pending_edit(call: ServiceCall) -> None:
        pending = await selected_pending(call)
        await pending.async_discard(call.data["operation_id"])

    async def pause_test_sync(call: ServiceCall) -> None:
        pending = await selected_pending(call)
        async with pending.network_lock:
            await pending.async_set_test_pause(True)

    async def resume_test_sync(call: ServiceCall) -> None:
        pending = await selected_pending(call)
        async with pending.network_lock:
            await pending.async_set_test_pause(False)

    hass.services.async_register(
        DOMAIN,
        "discard_pending_edit",
        discard_pending_edit,
        schema=vol.Schema(
            {
                vol.Required("entity_id"): cv.entity_id,
                vol.Required("operation_id"): cv.string,
            }
        ),
    )
    for action, handler in (
        ("pause_test_sync", pause_test_sync),
        ("resume_test_sync", resume_test_sync),
    ):
        hass.services.async_register(
            DOMAIN, action, handler, schema=vol.Schema({vol.Required("entity_id"): cv.entity_id})
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Connect using the stored session and load the selected list."""

    pending = PendingEdits(hass, entry.entry_id, entry.data[CONF_USER_ID], entry.data[CONF_LIST_ID])
    await pending.async_load()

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

    def report_sync(synced: int, preserved: int) -> None:
        parts = []
        if synced:
            parts.append(f"{synced} shopping edit(s) synchronized with AnyList.")
        if preserved:
            parts.append(
                f"{preserved} deletion(s) were discarded because the shopper "
                "marked the item purchased."
            )
        persistent_notification.async_create(
            hass, " ".join(parts), "AnyList shopping", f"{DOMAIN}_{entry.entry_id}_sync"
        )

    async def update_data():
        async with pending.network_lock:
            if pending.test_paused:
                raise UpdateFailed("AnyList synchronization is paused for testing")
            try:
                if not client.state.loaded_once:
                    state = await client.load(load_tag_data=False, restore_pending=False)
                else:
                    state = await client.refresh()
                await async_replay(client, pending, report_sync)
            except AuthenticationError as err:
                raise ConfigEntryAuthFailed("AnyList authentication failed") from err
            except (AnyListError, TimeoutError, HomeAssistantError) as err:
                raise UpdateFailed("Unable to synchronize AnyList data") from err
            await pending.async_save_snapshot(state)
            return state

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        config_entry=entry,
        name=DOMAIN,
        update_method=update_data,
        update_interval=timedelta(seconds=60),
    )
    pending.set_sync_request(
        lambda: hass.async_create_task(coordinator.async_request_refresh())
    )
    setup_complete = False
    try:
        try:
            await coordinator.async_config_entry_first_refresh()
        except ConfigEntryNotReady as err:
            if not isinstance(err.__cause__, UpdateFailed):
                raise
            snapshot = pending.snapshot()
            if snapshot is None:
                raise
            coordinator.data = snapshot
            _LOGGER.warning("AnyList is unavailable; using the last saved shopping list")
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = (coordinator, client, pending)
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        setup_complete = True
    finally:
        if not setup_complete:
            hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
            pending.close()
            await client.close()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload the entity and close the client."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    _, client, pending = hass.data[DOMAIN].pop(entry.entry_id)
    pending.close()
    await client.close()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove cached list data and held edits when the entry is deleted."""
    pending = PendingEdits(hass, entry.entry_id, entry.data[CONF_USER_ID], entry.data[CONF_LIST_ID])
    await pending.async_remove()
