"""Set up a read-only AnyList shopping list."""

from typing import Any
from uuid import uuid4

from aioanylist import AnyListClient, AnyListError, AuthenticationError
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .const import (
    CONF_ACCESS_TOKEN,
    CONF_CLIENT_ID,
    CONF_LIST_ID,
    CONF_REFRESH_TOKEN,
    CONF_USER_ID,
    CONF_USER_LOCALE,
    DOMAIN,
)

LOGIN_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL)
        ),
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
)


class AnylistShoppingConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Authenticate and choose one existing list."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._lists: dict[str, str] = {}

    async def _authenticate(self, user_input: dict[str, str]) -> None:
        client_id = uuid4().hex
        client = AnyListClient(
            async_get_clientsession(self.hass),
            user_email=user_input[CONF_EMAIL],
            client_id=client_id,
        )
        try:
            await client.sign_in(user_input[CONF_EMAIL], user_input[CONF_PASSWORD])
            state = await client.load(load_tag_data=False, restore_pending=False)
            tokens = client.tokens
            if tokens is None:
                raise AuthenticationError("AnyList session is missing")
            self._data = {
                CONF_EMAIL: user_input[CONF_EMAIL],
                CONF_CLIENT_ID: client_id,
                CONF_USER_ID: tokens.user_id,
                CONF_ACCESS_TOKEN: tokens.access_token,
                CONF_REFRESH_TOKEN: tokens.refresh_token,
                CONF_USER_LOCALE: tokens.user_locale,
            }
            self._lists = {
                str(list_id): str(shopping_list.name)
                for list_id, shopping_list in state.shopping_lists.items()
            }
        finally:
            await client.close()

    async def async_step_user(self, user_input=None):
        """Validate administrator credentials without retaining the password."""
        user_id = self.context.get("user_id")
        user = await self.hass.auth.async_get_user(user_id) if user_id else None
        if user is None or not user.is_admin:
            return self.async_abort(reason="admin_required")
        errors = {}
        if user_input is not None:
            try:
                await self._authenticate(user_input)
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except (AnyListError, TimeoutError):
                errors["base"] = "cannot_connect"
            else:
                if not self._lists:
                    return self.async_abort(reason="no_lists")
                return await self.async_step_select_list()
        return self.async_show_form(
            step_id="user", data_schema=LOGIN_SCHEMA, errors=errors
        )

    async def async_step_select_list(self, user_input=None):
        """Select one of the lists retrieved during authentication."""
        if user_input is not None:
            list_id = user_input[CONF_LIST_ID]
            if list_id not in self._lists:
                return self.async_abort(reason="invalid_list")
            await self.async_set_unique_id(f"{self._data[CONF_USER_ID]}_{list_id}")
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=self._lists[list_id], data={**self._data, CONF_LIST_ID: list_id}
            )
        return self.async_show_form(
            step_id="select_list",
            data_schema=vol.Schema({vol.Required(CONF_LIST_ID): vol.In(self._lists)}),
        )

    async def async_step_reauth(self, entry_data):
        """Ask for credentials when the stored session expires."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Restore access without changing the configured account or list."""
        entry = self._get_reauth_entry()
        errors = {}
        if user_input is not None:
            try:
                await self._authenticate(user_input)
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except (AnyListError, TimeoutError):
                errors["base"] = "cannot_connect"
            else:
                if self._data[CONF_USER_ID] != entry.data[CONF_USER_ID]:
                    errors["base"] = "wrong_account"
                else:
                    return self.async_update_reload_and_abort(
                        entry, data_updates=self._data
                    )
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=LOGIN_SCHEMA, errors=errors
        )
