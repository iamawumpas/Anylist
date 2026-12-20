"""Temporary actions for testing AnyList category behavior."""

import asyncio
from copy import deepcopy
from dataclasses import dataclass
from time import monotonic
import uuid

from aioanylist import AnyListError
from aioanylist.services.shopping import ShoppingListsService
from aioanylist.state import AnyListState
from aioanylist.proto import ListItem, PBListCategory, PBListItemCategoryAssignment
import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_registry as er

from .const import CONF_LIST_ID, CONF_USER_ID, DOMAIN

SERVICE_MOVE_TEST_CATEGORY = "move_test_category"
SERVICE_CREATE_TEST_CATEGORY = "create_test_category"
SERVICE_ASSIGN_TEST_ITEM_CATEGORY = "assign_test_item_category"
SERVICE_PREPARE_TEST_CONFLICT = "prepare_test_conflict"
SERVICE_PREPARE_TEST_NOTE_CONFLICT = "prepare_test_note_conflict"
SERVICE_SUBMIT_TEST_CONFLICT = "submit_test_conflict"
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
ASSIGN_ITEM_CATEGORY_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_id,
        vol.Required("group_id"): cv.string,
        vol.Required("item_id"): cv.string,
        vol.Required("category_id"): cv.string,
        vol.Required("expected_category_id"): cv.string,
    }
)
PREPARE_TEST_CONFLICT_SCHEMA = ASSIGN_ITEM_CATEGORY_SCHEMA.extend(
    {vol.Optional("intervening_category_id"): cv.string}
)
PREPARE_TEST_NOTE_CONFLICT_SCHEMA = vol.Schema(
    {vol.Required("entity_id"): cv.entity_id, vol.Required("item_id"): cv.string}
)
SUBMIT_TEST_CONFLICT_SCHEMA = vol.Schema({vol.Required("entity_id"): cv.entity_id})


@dataclass
class _PreparedConflictTest:
    list_id: str
    group_id: str
    item_id: str
    category_id: str
    intervening_category_id: str | None
    original: ListItem
    service: ShoppingListsService
    expires_at: float


@dataclass
class _PreparedNoteConflictTest:
    list_id: str
    item_id: str
    original: ListItem
    service: ShoppingListsService
    expires_at: float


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
    conflict_tests: dict[
        tuple[str, str], _PreparedConflictTest | _PreparedNoteConflictTest
    ] = {}

    def store_conflict_test(
        key: tuple[str, str], prepared: _PreparedConflictTest | _PreparedNoteConflictTest
    ) -> None:
        conflict_tests[key] = prepared

        def expire_conflict_test() -> None:
            pending = conflict_tests.get(key)
            if pending is not None and monotonic() >= pending.expires_at:
                conflict_tests.pop(key, None)

        asyncio.get_running_loop().call_later(600, expire_conflict_test)

    async def conflict_context(call: ServiceCall, *, clear_prepared: bool = False):
        user_id = call.context.user_id
        user = await hass.auth.async_get_user(user_id) if user_id else None
        if user is None or not user.is_admin:
            raise HomeAssistantError("Only an administrator can run the category test")
        entity = er.async_get(hass).async_get(call.data["entity_id"])
        if entity is None or entity.platform != DOMAIN or not entity.config_entry_id:
            raise HomeAssistantError("Select an Anylist Shopping entity")
        entry_id = entity.config_entry_id
        entry = hass.config_entries.async_get_entry(entry_id)
        runtime = hass.data.get(DOMAIN, {}).get(entry_id)
        if entry is None or runtime is None:
            raise HomeAssistantError("The selected integration is not loaded")
        coordinator, client = runtime
        list_id = entry.data[CONF_LIST_ID]
        if clear_prepared:
            conflict_tests.pop((entry_id, user_id), None)
        await coordinator.async_refresh()
        if not coordinator.last_update_success:
            raise HomeAssistantError("Unable to refresh AnyList; no write was sent")
        shopping_list = coordinator.data.shopping_lists.get(list_id)
        if shopping_list is None or str(shopping_list.name) != "Test":
            raise HomeAssistantError("This test action only works on a list named Test")
        return user_id, entry_id, entry, coordinator, client, list_id, shopping_list

    async def prepare_test_conflict(call: ServiceCall) -> None:
        async with lock:
            user_id, entry_id, entry, coordinator, client, list_id, shopping_list = (
                await conflict_context(call, clear_prepared=True)
            )
            group_id = call.data["group_id"]
            category_id = call.data["category_id"]
            intervening_category_id = call.data.get("intervening_category_id")
            item_id = call.data["item_id"]
            state = coordinator.data
            group = state.list_category_groups.get(list_id, {}).get(group_id)
            category = state.list_categories.get(list_id, {}).get(category_id)
            if group is None or str(group.listId) != list_id:
                raise HomeAssistantError("The category group is not part of this list")
            if category is None or str(category.categoryGroupId) != group_id:
                raise HomeAssistantError("The category is not part of this group")
            items = [item for item in shopping_list.items if str(item.identifier) == item_id]
            if (
                len(items) != 1
                or str(items[0].name) != "Concurrency POC"
                or str(items[0].details) != "before"
            ):
                raise HomeAssistantError(
                    "Select the disposable item named Concurrency POC with note 'before'"
                )
            original = deepcopy(items[0])
            assignments = [
                value for value in original.categoryAssignments
                if str(value.categoryGroupId) == group_id
            ]
            if len(assignments) != 1 or str(assignments[0].categoryId) != call.data[
                "expected_category_id"
            ]:
                raise HomeAssistantError("Item category changed; refresh it and try again")
            if str(assignments[0].categoryId) == category_id:
                raise HomeAssistantError("The item is already assigned to that category")
            if intervening_category_id is not None:
                intervening = state.list_categories.get(list_id, {}).get(
                    intervening_category_id
                )
                if (
                    intervening is None
                    or str(intervening.categoryGroupId) != group_id
                    or intervening_category_id in (str(assignments[0].categoryId), category_id)
                ):
                    raise HomeAssistantError(
                        "The intervening category must be a different category in this group"
                    )

            test_state = AnyListState(user_id=entry.data[CONF_USER_ID])
            test_list = deepcopy(shopping_list)
            del test_list.items[:]
            test_list.items.append(original)
            test_state.shopping_lists[list_id] = test_list
            test_state.list_categories[list_id] = deepcopy(state.list_categories[list_id])
            test_state.list_category_groups[list_id] = {group_id: deepcopy(group)}
            service = ShoppingListsService(
                client.transport, test_state, user_id=entry.data[CONF_USER_ID]
            )
            await service.assign_category(
                list_id,
                item_id,
                PBListItemCategoryAssignment(
                    categoryGroupId=group_id, categoryId=category_id
                ),
                flush=False,
            )
            prepared = test_state.get_item(list_id, item_id)
            if prepared is None:
                raise HomeAssistantError(
                    "Item disappeared from the test operation; no write was sent"
                )
            prepared_assignments = [
                value for value in prepared.categoryAssignments
                if str(value.categoryGroupId) == group_id
            ]
            if len(prepared_assignments) != 1 or str(
                prepared_assignments[0].categoryId
            ) != category_id:
                raise HomeAssistantError(
                    "Item assignment could not be prepared safely; no write was sent"
                )
            key = (entry_id, user_id)
            store_conflict_test(
                key,
                _PreparedConflictTest(
                    list_id,
                    group_id,
                    item_id,
                    category_id,
                    intervening_category_id,
                    original,
                    service,
                    monotonic() + 600,
                ),
            )

    async def prepare_test_note_conflict(call: ServiceCall) -> None:
        async with lock:
            user_id, entry_id, entry, _, client, list_id, shopping_list = (
                await conflict_context(call, clear_prepared=True)
            )
            item_id = call.data["item_id"]
            items = [item for item in shopping_list.items if str(item.identifier) == item_id]
            if (
                len(items) != 1
                or str(items[0].name) != "Concurrency POC"
                or str(items[0].details) != "before"
            ):
                raise HomeAssistantError(
                    "Select the disposable item named Concurrency POC with note 'before'"
                )
            original = deepcopy(items[0])
            test_state = AnyListState(user_id=entry.data[CONF_USER_ID])
            test_list = deepcopy(shopping_list)
            del test_list.items[:]
            test_list.items.append(original)
            test_state.shopping_lists[list_id] = test_list
            service = ShoppingListsService(
                client.transport, test_state, user_id=entry.data[CONF_USER_ID]
            )
            await service.set_details(list_id, item_id, "prepared", flush=False)
            store_conflict_test(
                (entry_id, user_id),
                _PreparedNoteConflictTest(
                    list_id, item_id, original, service, monotonic() + 600
                ),
            )

    async def submit_test_conflict(call: ServiceCall) -> None:
        async with lock:
            user_id, entry_id, _, coordinator, _, list_id, shopping_list = (
                await conflict_context(call)
            )
            key = (entry_id, user_id)
            prepared = conflict_tests.get(key)
            if prepared is None or monotonic() >= prepared.expires_at:
                conflict_tests.pop(key, None)
                raise HomeAssistantError("No current conflict test; prepare it again")
            if prepared.list_id != list_id:
                conflict_tests.pop(key, None)
                raise HomeAssistantError("The selected list changed; no write was sent")
            items = [
                item for item in shopping_list.items
                if str(item.identifier) == prepared.item_id
            ]
            if len(items) != 1:
                raise HomeAssistantError("The disposable item is not uniquely present in this list")
            current = deepcopy(items[0])
            original = deepcopy(prepared.original)
            if (
                isinstance(prepared, _PreparedNoteConflictTest)
                or prepared.intervening_category_id is None
            ):
                if str(current.details) != "after":
                    raise HomeAssistantError(
                        "Change the disposable item's note to 'after' in AnyList first"
                    )
                for item in (current, original):
                    item.ClearField("details")
            else:
                current_assignments = [
                    value for value in current.categoryAssignments
                    if str(value.categoryGroupId) == prepared.group_id
                ]
                original_assignments = [
                    value for value in original.categoryAssignments
                    if str(value.categoryGroupId) == prepared.group_id
                ]
                if (
                    len(current_assignments) != 1
                    or len(original_assignments) != 1
                    or str(current_assignments[0].categoryId)
                    != prepared.intervening_category_id
                ):
                    raise HomeAssistantError(
                        "Change the disposable item to the intervening category "
                        "in AnyList first; no write was sent"
                    )
                current_assignments[0].categoryId = original_assignments[0].categoryId
                for item in (current, original):
                    item.ClearField("categoryMatchId")
            for item in (current, original):
                item.ClearField("serverModTime")
            if current != original:
                current_fields = {field.name: value for field, value in current.ListFields()}
                original_fields = {field.name: value for field, value in original.ListFields()}
                missing = object()
                changed_fields = sorted(
                    name
                    for name in current_fields.keys() | original_fields.keys()
                    if current_fields.get(name, missing) != original_fields.get(name, missing)
                )
                field_names = ", ".join(changed_fields) or "unrecognized fields"
                raise HomeAssistantError(
                    f"Other item fields changed ({field_names}); no write was sent"
                )
            if isinstance(prepared, _PreparedConflictTest):
                state = coordinator.data
                group = state.list_category_groups.get(list_id, {}).get(prepared.group_id)
                category = state.list_categories.get(list_id, {}).get(prepared.category_id)
                intervening = (
                    state.list_categories.get(list_id, {}).get(prepared.intervening_category_id)
                    if prepared.intervening_category_id is not None
                    else None
                )
                if (
                    group is None
                    or str(group.listId) != list_id
                    or category is None
                    or str(category.categoryGroupId) != prepared.group_id
                    or (
                        prepared.intervening_category_id is not None
                        and (
                            intervening is None
                            or str(intervening.categoryGroupId) != prepared.group_id
                        )
                    )
                ):
                    raise HomeAssistantError("A test category changed; no write was sent")

            # Consume the captured operation before the single allowed submission.
            conflict_tests.pop(key)
            try:
                await prepared.service.legacy_queue.flush()
            except (AnyListError, TimeoutError) as err:
                await coordinator.async_refresh()
                raise HomeAssistantError(
                    "Conflict test failed or timed out; check AnyList before retrying"
                ) from err
            if prepared.service.legacy_queue.pending_count:
                await coordinator.async_refresh()
                raise HomeAssistantError(
                    "Conflict test was not acknowledged; check AnyList before retrying"
                )
            await coordinator.async_refresh()
            if not coordinator.last_update_success or coordinator.data.get_item(
                list_id, prepared.item_id
            ) is None:
                raise HomeAssistantError(
                    "Conflict test was sent but readback failed; check AnyList"
                )

    async def assign_test_item_category(call: ServiceCall) -> None:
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
            category_id = call.data["category_id"]
            category = state.list_categories.get(list_id, {}).get(category_id)
            if category is None or str(category.categoryGroupId) != group_id:
                raise HomeAssistantError("The category is not part of this group")
            item_id = call.data["item_id"]
            items = [item for item in shopping_list.items if str(item.identifier) == item_id]
            if len(items) != 1:
                raise HomeAssistantError("The item is not uniquely present in this list")
            assignments = [
                assignment
                for assignment in items[0].categoryAssignments
                if str(assignment.categoryGroupId) == group_id
            ]
            if len(assignments) != 1 or str(assignments[0].categoryId) != call.data[
                "expected_category_id"
            ]:
                raise HomeAssistantError("Item category changed; refresh it and try again")
            if str(assignments[0].categoryId) == category_id:
                raise HomeAssistantError("The item is already assigned to that category")

            test_state = AnyListState(user_id=entry.data[CONF_USER_ID])
            test_state.shopping_lists[list_id] = deepcopy(shopping_list)
            test_state.list_categories[list_id] = deepcopy(state.list_categories[list_id])
            test_state.list_category_groups[list_id] = {group_id: deepcopy(group)}
            service = ShoppingListsService(
                client.transport, test_state, user_id=entry.data[CONF_USER_ID]
            )
            assignment = PBListItemCategoryAssignment(
                categoryGroupId=group_id, categoryId=category_id
            )
            # Check the locally prepared item before sending the whole item.
            await service.assign_category(list_id, item_id, assignment, flush=False)
            updated_item = test_state.get_item(list_id, item_id)
            if updated_item is None:
                raise HomeAssistantError(
                    "Item disappeared from the test operation; no write was sent"
                )
            updated_assignments = [
                value
                for value in updated_item.categoryAssignments
                if str(value.categoryGroupId) == group_id
            ]
            if len(updated_assignments) != 1 or str(
                updated_assignments[0].categoryId
            ) != category_id:
                raise HomeAssistantError(
                    "Item assignment could not be updated safely; no write was sent"
                )
            try:
                await service.legacy_queue.flush()
            except (AnyListError, TimeoutError) as err:
                await coordinator.async_refresh()
                raise HomeAssistantError(
                    "Item category write failed or timed out; check AnyList before retrying"
                ) from err
            if service.legacy_queue.pending_count:
                await coordinator.async_refresh()
                raise HomeAssistantError(
                    "Item category write was not acknowledged; check AnyList before retrying"
                )

            await coordinator.async_refresh()
            if not coordinator.last_update_success:
                raise HomeAssistantError(
                    "Item category write was sent but readback failed; check AnyList"
                )
            refreshed_list = coordinator.data.shopping_lists.get(list_id)
            refreshed_items = (
                [item for item in refreshed_list.items if str(item.identifier) == item_id]
                if refreshed_list is not None
                else []
            )
            refreshed_assignments = (
                [
                    value
                    for value in refreshed_items[0].categoryAssignments
                    if str(value.categoryGroupId) == group_id
                ]
                if len(refreshed_items) == 1
                else []
            )
            if len(refreshed_assignments) != 1 or str(
                refreshed_assignments[0].categoryId
            ) != category_id:
                raise HomeAssistantError(
                    "Item category write was sent but readback did not confirm it; "
                    "check AnyList"
                )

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
        SERVICE_PREPARE_TEST_CONFLICT,
        prepare_test_conflict,
        schema=PREPARE_TEST_CONFLICT_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_PREPARE_TEST_NOTE_CONFLICT,
        prepare_test_note_conflict,
        schema=PREPARE_TEST_NOTE_CONFLICT_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SUBMIT_TEST_CONFLICT,
        submit_test_conflict,
        schema=SUBMIT_TEST_CONFLICT_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_ASSIGN_TEST_ITEM_CATEGORY,
        assign_test_item_category,
        schema=ASSIGN_ITEM_CATEGORY_SCHEMA,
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
