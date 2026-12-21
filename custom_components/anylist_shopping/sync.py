"""Best-effort replay of persisted shopping-list edits."""

from copy import deepcopy

from aioanylist.proto import (
    ListItem, PBItemPackageSize, PBItemQuantity, PBListItemCategoryAssignment,
)
from aioanylist.services.shopping import ShoppingListsService
from homeassistant.exceptions import HomeAssistantError


def _item(state, list_id, item_id):
    shopping_list = state.shopping_lists.get(list_id)
    if shopping_list is None:
        raise HomeAssistantError("The AnyList shopping list is unavailable")
    matches = [item for item in shopping_list.items if str(item.identifier) == item_id]
    if len(matches) > 1:
        raise HomeAssistantError("AnyList returned duplicate item IDs")
    return matches[0] if matches else None


def _matches(operation, item):
    if operation["kind"] == "delete":
        return item is None
    if item is None:
        return False
    if operation["kind"] == "create":
        return (
            str(item.name) == operation["values"]["summary"]
            and str(item.details) == operation["values"]["description"]
            and (not operation["values"]["checked"] or item.checked)
        )
    fields = {
        "summary": str(item.name),
        "description": str(item.details),
        "checked": bool(item.checked),
        "quantity": {
            key: str(getattr(item.quantityPb, key)) for key in ("amount", "unit", "rawQuantity")
        },
        "package_size": {
            key: str(getattr(item.packageSizePb, key))
            for key in ("size", "unit", "packageType", "rawPackageSize")
        },
        "store_ids": set(item.storeIds),
    }
    for key, value in operation["values"].items():
        if key == "category_assignment":
            if not any(
                assignment.categoryGroupId == value["categoryGroupId"]
                and assignment.categoryId == value["categoryId"]
                for assignment in item.categoryAssignments
            ):
                return False
        elif key == "store_ids":
            if fields[key] != set(value):
                return False
        elif fields[key] != value:
            return False
    return True


async def _submit_field(service, list_id, item_id, field, value):
    if field == "summary":
        await service.rename_item(list_id, item_id, value, flush=False)
    elif field == "description":
        await service.set_details(list_id, item_id, value, flush=False)
    elif field == "checked":
        await service.set_checked(list_id, item_id, value, flush=False)
    elif field == "quantity":
        await service.set_quantity(list_id, item_id, PBItemQuantity(**value), flush=False)
    elif field == "package_size":
        await service.set_package_size(list_id, item_id, PBItemPackageSize(**value), flush=False)
    elif field == "category_assignment":
        await service.assign_category(
            list_id, item_id, PBListItemCategoryAssignment(**value), flush=False
        )
    elif field == "store_ids":
        item = _item(service.state, list_id, item_id)
        if item is None:
            raise HomeAssistantError("The AnyList shopping item is unavailable")
        for store_id in set(item.storeIds) - set(value):
            await service.remove_store(list_id, item_id, store_id, flush=False)
        for store_id in set(value) - set(item.storeIds):
            await service.add_store(list_id, item_id, store_id, flush=False)
    else:
        raise HomeAssistantError("Unsupported shopping item field")


async def _submit(client, pending, operation):
    state = deepcopy(client.state)
    service = ShoppingListsService(
        client.transport,
        state,
        user_id=pending.user_id,
        user_email=client.lists.user_email,
        user_locale=client.lists.user_locale,
    )
    service.on_classify_grocery_item = client.lists.on_classify_grocery_item
    list_id = pending.list_id
    item_id = operation["item_id"]
    values = operation["values"]
    item = _item(state, list_id, item_id)
    if operation["kind"] == "create":
        if item is None:
            item = await service.prepare_item_for_add(list_id, values["summary"], item_id=item_id)
            item.details = values["description"]
            item.checked = values["checked"]
            await service.add_prepared_item(list_id, item, flush=False)
        elif str(item.name) != values["summary"]:
            await service.rename_item(list_id, item_id, values["summary"], flush=False)
        elif str(item.details) != values["description"]:
            await service.set_details(list_id, item_id, values["description"], flush=False)
        else:
            await service.set_checked(list_id, item_id, True, flush=False)
    elif operation["kind"] == "delete":
        await service.remove_item(list_id, item_id, flush=False)
    elif item is None:
        baseline = operation["baseline"]
        if baseline is None or "wire" not in baseline:
            raise HomeAssistantError("Cannot restore an item without its original data")
        restored = ListItem()
        restored.ParseFromString(bytes.fromhex(baseline["wire"]))
        field, value = next(iter(values.items()))
        if field in ("summary", "description", "checked"):
            setattr(restored, {"summary": "name", "description": "details"}.get(field, field), value)
            await service.add_prepared_item(list_id, restored, flush=False)
        else:
            await service.add_prepared_item(list_id, restored, flush=False)
            await _submit_field(service, list_id, item_id, field, value)
    else:
        field, value = next(iter(values.items()))
        await _submit_field(service, list_id, item_id, field, value)
    acknowledgement = await service.legacy_queue.flush()
    if acknowledgement is None or service.legacy_queue.pending_count:
        raise HomeAssistantError("AnyList did not acknowledge the edit")


async def async_replay(client, pending, on_result=None):
    """Reconcile and send each eligible edit once per refresh."""
    synced = 0
    preserved = 0
    blocked = set()
    for queued in pending.operations:
        operation = next(
            (op for op in pending.operations if op["id"] == queued["id"]), None
        )
        if operation is None:
            continue
        item_id = operation["item_id"]
        if item_id in blocked:
            continue
        if pending.status(operation) == "expired":
            blocked.add(item_id)
            continue
        current = _item(client.state, pending.list_id, item_id)
        baseline = operation["baseline"]
        if (
            operation["kind"] == "delete"
            and baseline is not None
            and not baseline["checked"]
            and current is not None
            and current.checked
        ):
            await pending.async_complete(operation["id"], client.state)
            preserved += 1
            if on_result is not None:
                on_result(synced, preserved)
            continue
        if operation["kind"] == "create" and current is not None and not operation["attempted"]:
            raise HomeAssistantError("The new item ID already exists in AnyList")
        if _matches(operation, current):
            await pending.async_complete(operation["id"], client.state)
            synced += 1
            if on_result is not None:
                on_result(synced, preserved)
            continue
        if operation["kind"] != "create" and baseline is None:
            blocked.add(item_id)
            continue
        if not await pending.async_mark_attempted(operation["id"]):
            continue
        try:
            await _submit(client, pending, operation)
            await client.refresh()
            current = _item(client.state, pending.list_id, item_id)
            if _matches(operation, current):
                await pending.async_complete(operation["id"], client.state)
                synced += 1
                if on_result is not None:
                    on_result(synced, preserved)
            else:
                blocked.add(item_id)
        finally:
            pending.finish_attempt(operation["id"])
    return synced, preserved
