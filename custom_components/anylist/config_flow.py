"""Authenticate AnyList accounts through Home Assistant."""

import voluptuous as vol
from aioanylist import AnyListClient, AuthenticationError
from homeassistant import config_entries
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DOMAIN


class AnyListConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        return await self._authenticate(user_input, "user")

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        return await self._authenticate(user_input, "reauth_confirm")

    async def _authenticate(self, user_input, step_id):
        errors = {}
        if user_input is not None:
            client = AnyListClient(async_get_clientsession(self.hass))
            try:
                tokens = await client.sign_in(user_input[CONF_EMAIL], user_input[CONF_PASSWORD])
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except Exception:
                errors["base"] = "cannot_connect"
            finally:
                await client.clear_session()
                await client.close()
            if not errors:
                if step_id == "reauth_confirm":
                    entry = self._get_reauth_entry()
                    if tokens.user_id != entry.unique_id:
                        return self.async_abort(reason="wrong_account")
                    return self.async_update_reload_and_abort(entry, data=user_input)
                await self.async_set_unique_id(tokens.user_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=user_input[CONF_EMAIL], data=user_input)
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema({vol.Required(CONF_EMAIL): str, vol.Required(CONF_PASSWORD): str}),
            errors=errors,
        )
