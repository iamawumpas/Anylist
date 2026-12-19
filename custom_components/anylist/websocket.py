"""Authenticated Home Assistant websocket API; only administrators may mutate."""
import voluptuous as vol
from homeassistant.components import websocket_api

from .const import DOMAIN


@websocket_api.websocket_command({
    vol.Required("type"): "anylist/dashboard",
    vol.Required("entry_id"): str,
    vol.Required("action"): vol.In(["read", "list_create", "list_rename", "list_delete",
        "item_create", "item_update", "item_delete", "item_check", "category_create",
        "category_rename", "category_reorder"]),
    vol.Optional("list_id"): str,
    vol.Optional("item_id"): str,
    vol.Optional("category_id"): str,
    vol.Optional("category_ids"): [str],
    vol.Optional("name"): str,
    vol.Optional("quantity"): str,
    vol.Optional("checked"): bool,
})
@websocket_api.async_response
async def dashboard(hass, connection, msg):
    if msg["action"] != "read":
        connection.require_admin()
    manager = hass.data[DOMAIN].get(msg["entry_id"])
    if manager is None:
        connection.send_error(msg["id"], "not_found", "AnyList integration is unavailable")
        return
    try:
        result = await manager.execute(msg["action"], msg)
    except ValueError:
        connection.send_error(msg["id"], "invalid_request", "Invalid request or stale data; refresh and try again.")
    except Exception:
        # Do not expose server responses, tokens, credentials, or tracebacks to clients.
        connection.send_error(msg["id"], "anylist_error", "AnyList request failed. Refresh and try again.")
    else:
        connection.send_result(msg["id"], result)


def register_websocket(hass):
    websocket_api.async_register_command(hass, dashboard)
