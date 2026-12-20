"""Temporary action for testing AnyList category ordering."""

import asyncio
from copy import deepcopy
import uuid

from aioanylist import AnyListError
from aioanylist.services.shopping import ShoppingListsService
from aioanylist.state import AnyListState
from aioanylist.proto import PBListCategory
import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_registry as er

from .const import CONF_LIST_ID, CONF_USER_ID, DOMAIN

SERVICE_MOVE_TEST_CATEGORY = "move_test_category"
SERVICE_CREATE_TEST_CATEGORY = "create_test_category"
SERVICE_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_id,
        vol.Required("group_id"): cv.string,
        vol.Required("category_id"): cv.string,
        vol.Required("position"): vol.All(vol.Any(int, str), vol.Coerce(int), vol.Range(min=1)),
        vol.Required("expected_order"): vol.All([cv.string], vol.Length(min=1)),
    }
)
CREATE_CATEGORY_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_id,
        vol.Required("group_id"): cv.string,
        vol.Required("name"): vol.All(cv.string, vol.Length(min=1)),
    }
)


def _category_order(state, list_id: str, group_id: str) -> list[str]:
    categories = [
        category
        for category in state.list_categories.get(list_id, {}).values()
        if str(category.categoryGroupId) == group_id
    ]
    return [
        str(category.identifier)
        for category in sorted(categories, key=lambda category: category.sortIndex)
    ]


def async_register_services(hass: HomeAssistant) -> None:
    """Register the explicitly invoked, administrator-only test actions."""
    lock = asyncio.Lock()

    async def create_test_category(call: ServiceCall) -> None:
        user_id = call.context.user_id
        user = await hass.auth.async_get_user(user_id) if user_id else None
        if user is None or not user.is_admin:
            raise HomeAssistantError("Only an administrator can run the category test")

        async with lock:
            entity = er.async_get(hass).async_get(call.data["entity_id"])
            if entity is None or entity.platform != DOMAIN or not entity.config_entry_id:
                raise HomeAssistantError("Select an Anylist Shopping entity")
            entry = hass.config_entries.async_get_entry(entity.config_entry_id)
            runtime = hass.data.get(DOMAIN, {}).get(entity.config_entry_id)
            if entry is None or runtime is None:
                raise HomeAssistantError("The selected integration is not loaded")
            coordinator, client = runtime
            list_id = entry.data[CONF_LIST_ID]

            await coordinator.async_refresh()
            if not coordinator.last_update_success:
                raise HomeAssistantError("Unable to refresh AnyList; no write was sent")
            state = coordinator.data
            shopping_list = state.shopping_lists.get(list_id)
            if shopping_list is None or str(shopping_list.name) != "Test":
                raise HomeAssistantError("This test action only works on a list named Test")

            group_id = call.data["group_id"]
            group = state.list_category_groups.get(list_id, {}).get(group_id)
            if group is None or str(group.listId) != list_id:
                raise HomeAssistantError("The category group is not part of this list")

            name = call.data["name"].strip()
            if not name:
                raise HomeAssistantError("Category name cannot be blank")
            categories = [
                category
                for category in state.list_categories.get(list_id, {}).values()
                if str(category.categoryGroupId) == group_id
            ]
            if any(str(category.name).strip().casefold() == name.casefold() for category in categories):
                raise HomeAssistantError("A category with that name already exists in this group")

            test_state = AnyListState(user_id=entry.data[CONF_USER_ID])
            test_state.shopping_lists[list_id] = deepcopy(shopping_list)
            test_state.list_categories[list_id] = deepcopy(state.list_categories[list_id])
            test_state.list_category_groups[list_id] = {group_id: deepcopy(group)}
            category = PBListCategory(
                identifier=str(uuid.uuid4()),
                listId=list_id,
                categoryGroupId=group_id,
                name=name,
                sortIndex=max(
                    (category.sortIndex for category in categories),
                    default=-1,
                ) + 1,
            )
            service = ShoppingListsService(
                client.transport, test_state, user_id=entry.data[CONF_USER_ID]
            )
            try:
                await service.save_list_category(category)
            except (AnyListError, TimeoutError) as err:
                await coordinator.async_refresh()
                raise HomeAssistantError(
                    "Category write failed or timed out; check AnyList before retrying"
                ) from err
            if service.queue.pending_count:
                await coordinator.async_refresh()
                raise HomeAssistantError(
                    "Category write was not acknowledged; check AnyList before retrying"
                )

            await coordinator.async_refresh()
            if not coordinator.last_update_success:
                raise HomeAssistantError(
                    "Category write was sent but readback failed; check AnyList"
                )
            created = next(
                (
                    item
                    for item in coordinator.data.list_categories
                    .get(list_id, {})
                    .values()
                    if str(item.identifier) == category.identifier
                    and str(item.categoryGroupId) == group_id
                    and str(item.name) == name
                ),
                None,
            )
            if created is None:
                raise HomeAssistantError(
                    "Category write was sent but readback did not confirm it; check AnyList"
                )

    async def move_test_category(call: ServiceCall) -> None:
        user_id = call.context.user_id
        user = await hass.auth.async_get_user(user_id) if user_id else None
        if user is None or not user.is_admin:
            raise HomeAssistantError("Only an administrator can run the category test")

        async with lock:
            entity = er.async_get(hass).async_get(call.data["entity_id"])
            if entity is None or entity.platform != DOMAIN or not entity.config_entry_id:
                raise HomeAssistantError("Select an Anylist Shopping entity")
            entry = hass.config_entries.async_get_entry(entity.config_entry_id)
            runtime = hass.data.get(DOMAIN, {}).get(entity.config_entry_id)
            if entry is None or runtime is None:
                raise HomeAssistantError("The selected integration is not loaded")
            coordinator, client = runtime
            list_id = entry.data[CONF_LIST_ID]

            await coordinator.async_refresh()
            if not coordinator.last_update_success:
                raise HomeAssistantError("Unable to refresh AnyList; no write was sent")
            state = coordinator.data
            shopping_list = state.shopping_lists.get(list_id)
            if shopping_list is None or str(shopping_list.name) != "Test":
                raise HomeAssistantError("This test action only works on a list named Test")

            group_id = call.data["group_id"]
            group = state.list_category_groups.get(list_id, {}).get(group_id)
            if group is None or str(group.listId) != list_id:
                raise HomeAssistantError("The category group is not part of this list")
            current = _category_order(state, list_id, group_id)
            expected = call.data["expected_order"]
            if len(current) != len(set(current)) or current != expected:
                raise HomeAssistantError("Category order changed; refresh it and try again")
            category_id = call.data["category_id"]
            position = call.data["position"]
            if category_id not in current or position > len(current):
                raise HomeAssistantError("Category or position is not valid for this group")
            ordered = current.copy()
            ordered.remove(category_id)
            ordered.insert(position - 1, category_id)
            if ordered == current:
                raise HomeAssistantError("The category is already in that position")

            # Keep failed writes out of the integration's long-lived operation queue.
            test_state = AnyListState(user_id=entry.data[CONF_USER_ID])
            test_state.shopping_lists[list_id] = deepcopy(shopping_list)
            test_state.list_categories[list_id] = deepcopy(state.list_categories[list_id])
            test_state.list_category_groups[list_id] = {group_id: deepcopy(group)}
            service = ShoppingListsService(
                client.transport, test_state, user_id=entry.data[CONF_USER_ID]
            )
            try:
                await service.set_sorted_category_ids(
                    test_state.list_category_groups[list_id][group_id], ordered
                )
            except (AnyListError, TimeoutError) as err:
                await coordinator.async_refresh()
                raise HomeAssistantError(
                    "Category write failed or timed out; check AnyList before retrying"
                ) from err
            if service.queue.pending_count:
                await coordinator.async_refresh()
                raise HomeAssistantError(
                    "Category write was not acknowledged; check AnyList before retrying"
                )

            await coordinator.async_refresh()
            if not coordinator.last_update_success or _category_order(
                coordinator.data, list_id, group_id
            ) != ordered:
                raise HomeAssistantError(
                    "Category write was sent but readback did not confirm it; check AnyList"
                )

    hass.services.async_register(
        DOMAIN,
        SERVICE_CREATE_TEST_CATEGORY,
        create_test_category,
        schema=CREATE_CATEGORY_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_MOVE_TEST_CATEGORY, move_test_category, schema=SERVICE_SCHEMA
    )
