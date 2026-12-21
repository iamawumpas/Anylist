"""Shopping list entity with locally queued edits."""

from uuid import uuid4

from homeassistant.components import persistent_notification
from homeassistant.components.todo import TodoItem, TodoItemStatus, TodoListEntity, TodoListEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.update_coordinator import CoordinatorEntity
import voluptuous as vol

from .const import CONF_LIST_ID, CONF_USER_ID, DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Expose the selected list."""
    platform = entity_platform.async_get_current_platform()
    platform.async_register_entity_service(
        "update_item_fields",
        {
            vol.Required("item_id"): cv.string,
            vol.Optional("quantity"): {
                vol.Optional("amount", default=""): cv.string,
                vol.Optional("unit", default=""): cv.string,
                vol.Optional("rawQuantity", default=""): cv.string,
            },
            vol.Optional("package_size"): {
                vol.Optional("size", default=""): cv.string,
                vol.Optional("unit", default=""): cv.string,
                vol.Optional("packageType", default=""): cv.string,
                vol.Optional("rawPackageSize", default=""): cv.string,
            },
            vol.Optional("category_id"): cv.string,
            vol.Optional("store_ids"): vol.All(cv.ensure_list, [cv.string]),
        },
        "async_update_item_fields",
    )
    coordinator, _, pending = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([AnylistShoppingList(coordinator, entry, pending)])


class AnylistShoppingList(CoordinatorEntity, TodoListEntity):
    """An AnyList shopping list with locally queued edits."""

    _attr_supported_features = (
        TodoListEntityFeature.CREATE_TODO_ITEM
        | TodoListEntityFeature.UPDATE_TODO_ITEM
        | TodoListEntityFeature.DELETE_TODO_ITEM
        | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
    )

    _unrecorded_attributes = frozenset({"shopping_items", "categories", "pending_edits", "stores"})

    async def async_update_item_fields(
        self, item_id: str, quantity: dict[str, str] | None = None,
        package_size: dict[str, str] | None = None, category_id: str | None = None,
        store_ids: list[str] | None = None,
    ) -> None:
        items, conflicts = self._project_items()
        if not item_id or items is None or item_id not in items or item_id in conflicts:
            raise HomeAssistantError("Item is missing or has a pending conflict")
        values = {}
        if quantity is not None:
            values["quantity"] = quantity
        if package_size is not None:
            values["package_size"] = package_size
        state = self.coordinator.data
        if category_id is not None:
            category = state.list_categories.get(self._list_id, {}).get(category_id)
            if category is None or not category.categoryGroupId:
                raise HomeAssistantError("Category is not available for this shopping list")
            values["category_assignment"] = {
                "categoryGroupId": str(category.categoryGroupId),
                "categoryId": category_id,
            }
        if store_ids is not None:
            stores = state.list_stores.get(self._list_id, {})
            if len(store_ids) != len(set(store_ids)) or any(
                not store_id or store_id not in stores for store_id in store_ids
            ):
                raise HomeAssistantError("Stores must be distinct and belong to this list")
            values["store_ids"] = store_ids
        if not values:
            raise HomeAssistantError("No item fields were supplied")
        server = self._server_items()
        baseline = server.get(item_id) if server is not None else None
        if baseline is not None:
            shopping_list = state.shopping_lists[self._list_id]
            source = next(item for item in shopping_list.items if str(item.identifier) == item_id)
            baseline = {**baseline, "wire": source.SerializeToString(deterministic=True).hex()}
        await self._pending.async_enqueue([("update", item_id, values, baseline)])

    def __init__(self, coordinator, entry: ConfigEntry, pending) -> None:
        super().__init__(coordinator)
        self._list_id = entry.data[CONF_LIST_ID]
        self._attr_unique_id = f"{entry.data[CONF_USER_ID]}_{self._list_id}"
        self._attr_name = entry.title
        self._pending = pending
        self._notification_id = f"{DOMAIN}_{entry.entry_id}_pending"

    @property
    def available(self) -> bool:
        return self._list_id in self.coordinator.data.shopping_lists

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._pending.set_listener(self._handle_pending_update)
        self.async_on_remove(self._pending.close)
        self._update_notification()

    def _handle_pending_update(self) -> None:
        self.async_write_ha_state()
        self._update_notification()

    def _handle_coordinator_update(self) -> None:
        super()._handle_coordinator_update()
        self._update_notification()

    def _update_notification(self) -> None:
        operations = self._pending.operations
        offline = not self.coordinator.last_update_success
        paused = self._pending.test_paused
        if not operations and not offline and not paused:
            persistent_notification.async_dismiss(self.hass, self._notification_id)
            return
        parts = []
        if paused:
            parts.append("AnyList synchronization is temporarily paused for testing.")
        elif offline:
            parts.append("AnyList synchronization is unavailable; the shown list may be stale.")
        if operations:
            parts.append(
                f"{len(operations)} edit(s) are queued locally for AnyList."
            )
            if any(self._pending.status(operation) == "uncertain" for operation in operations):
                parts.append("Some edits have an uncertain result and will be checked on refresh.")
            if any(self._pending.status(operation) == "expired" for operation in operations):
                parts.append("Some edits are older than seven days and remain available for review.")
            if self._project_items()[1]:
                parts.append("Some edits conflict with the last known AnyList state.")
        persistent_notification.async_create(
            self.hass, " ".join(parts), "AnyList shopping", self._notification_id
        )

    @property
    def name(self) -> str:
        shopping_list = self.coordinator.data.shopping_lists.get(self._list_id)
        return str(shopping_list.name) if shopping_list is not None else self._attr_name

    @property
    def todo_items(self) -> list[TodoItem] | None:
        items, _ = self._project_items()
        if items is None:
            return None
        return [
            TodoItem(
                uid=item_id,
                summary=item["summary"],
                description=item["description"] or None,
                status=(
                    TodoItemStatus.COMPLETED
                    if item["checked"]
                    else TodoItemStatus.NEEDS_ACTION
                ),
            )
            for item_id, item in items.items()
        ]

    def _server_items(self):
        shopping_list = self.coordinator.data.shopping_lists.get(self._list_id)
        if shopping_list is None:
            return None
        items = {}
        for item in shopping_list.items:
            item_id = str(item.identifier)
            if not item_id or item_id in items:
                raise HomeAssistantError("AnyList returned missing or duplicate item IDs")
            items[item_id] = {
                "summary": str(item.name),
                "description": str(item.details),
                "checked": bool(item.checked),
            }
        return items

    def _project_items(self):
        server = self._server_items()
        operations = self._pending.operations
        conflicts = set()
        for operation in operations:
            baseline = operation["baseline"]
            if baseline is None:
                continue
            current = server.get(operation["item_id"]) if server is not None else None
            if current is None:
                conflicts.add(operation["item_id"])
                continue
            if operation["kind"] == "delete":
                if not baseline["checked"] and current["checked"]:
                    conflicts.add(operation["item_id"])
        if server is None:
            return None, conflicts
        items = {item_id: dict(item) for item_id, item in server.items()}
        for operation in operations:
            item_id = operation["item_id"]
            if item_id in conflicts:
                continue
            if operation["kind"] == "create":
                items[item_id] = dict(operation["values"])
            elif operation["kind"] == "delete":
                items.pop(item_id, None)
            elif item_id in items:
                items[item_id].update(operation["values"])
        return items, conflicts

    async def async_create_todo_item(self, item: TodoItem) -> None:
        if self._server_items() is None:
            raise HomeAssistantError("The shopping list is unavailable")
        if not item.summary or not item.summary.strip() or item.due is not None:
            raise HomeAssistantError("A name is required and due dates are not supported")
        if item.status not in (None, TodoItemStatus.NEEDS_ACTION, TodoItemStatus.COMPLETED):
            raise HomeAssistantError("Unsupported item status")
        values = {
            "summary": item.summary,
            "description": item.description or "",
            "checked": item.status == TodoItemStatus.COMPLETED,
        }
        await self._pending.async_enqueue([("create", uuid4().hex, values, None)])

    async def async_update_todo_item(self, item: TodoItem) -> None:
        items, conflicts = self._project_items()
        if not item.uid or items is None or item.uid not in items or item.uid in conflicts:
            raise HomeAssistantError("Item is missing or has a pending conflict")
        if item.due is not None:
            raise HomeAssistantError("Due dates are not supported")
        if item.summary is None and item.description is None and item.status is None:
            raise HomeAssistantError("No supported item changes were supplied")
        current = items[item.uid]
        values = {}
        if item.summary is not None:
            if not item.summary.strip():
                raise HomeAssistantError("An item name is required")
            if item.summary != current["summary"]:
                values["summary"] = item.summary
        if item.description is not None or (item.summary is not None and item.status is not None):
            description = item.description or ""
            if description != current["description"]:
                values["description"] = description
        if item.status is not None:
            if item.status not in (TodoItemStatus.NEEDS_ACTION, TodoItemStatus.COMPLETED):
                raise HomeAssistantError("Unsupported item status")
            checked = item.status == TodoItemStatus.COMPLETED
            if checked != current["checked"]:
                values["checked"] = checked
        if not values:
            return
        server = self._server_items()
        baseline = server.get(item.uid) if server is not None else None
        if baseline is not None:
            shopping_list = self.coordinator.data.shopping_lists[self._list_id]
            source = next(
                server_item for server_item in shopping_list.items
                if str(server_item.identifier) == item.uid
            )
            baseline = {**baseline, "wire": source.SerializeToString(deterministic=True).hex()}
        await self._pending.async_enqueue(
            [("update", item.uid, {key: value}, baseline) for key, value in values.items()]
        )

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        items, conflicts = self._project_items()
        if not uids or items is None or any(uid not in items or uid in conflicts for uid in uids):
            raise HomeAssistantError("An item is missing or has a pending conflict")
        if len(set(uids)) != len(uids):
            raise HomeAssistantError("Duplicate item IDs are not supported")
        server = self._server_items()
        shopping_list = self.coordinator.data.shopping_lists[self._list_id]
        server_wire = {
            str(item.identifier): item.SerializeToString(deterministic=True).hex()
            for item in shopping_list.items
        }
        await self._pending.async_enqueue(
            [
                (
                    "delete",
                    uid,
                    {},
                    {**server[uid], "wire": server_wire[uid]}
                    if server is not None and uid in server
                    else None,
                )
                for uid in uids
            ]
        )

    @property
    def extra_state_attributes(self) -> dict:
        state = self.coordinator.data
        shopping_list = state.shopping_lists.get(self._list_id)
        _, conflicts = self._project_items()
        pending_edits = []
        for operation in self._pending.operations:
            status = self._pending.status(operation)
            expired = status == "expired"
            if operation["item_id"] in conflicts:
                status = "conflict"
            pending_edits.append(
                {key: value for key, value in operation.items() if key != "baseline"}
                | {"status": status, "expired": expired}
            )
        attributes = {
            "connection_status": (
                "paused" if self._pending.test_paused
                else "online" if self.coordinator.last_update_success else "offline"
            ),
            "pending_edit_count": len(pending_edits),
            "pending_edits": pending_edits,
        }
        if shopping_list is None:
            return attributes
        categories = state.list_categories.get(self._list_id, {})
        attributes.update(
            {
                "categories": [
                    {
                        "id": str(category.identifier),
                        "name": str(category.name),
                        "group_id": str(category.categoryGroupId),
                        "sort_index": category.sortIndex,
                    }
                    for category in categories.values()
                ],
                "stores": [
                    {"id": str(store.identifier), "name": str(store.name)}
                    for store in state.list_stores.get(self._list_id, {}).values()
                ],
                "shopping_items": [
                    {
                        "id": str(item.identifier),
                        "name": str(item.name),
                        "notes": str(item.details),
                        "server_mod_time": (
                            item.serverModTime if item.HasField("serverModTime") else None
                        ),
                        "checked": bool(item.checked),
                        "quantity": str(item.quantityPb.rawQuantity),
                        "quantity_amount": str(item.quantityPb.amount),
                        "quantity_unit": str(item.quantityPb.unit),
                        "package_size": {
                            key: str(getattr(item.packageSizePb, key))
                            for key in ("size", "unit", "packageType", "rawPackageSize")
                        },
                        "store_ids": list(item.storeIds),
                        "category": str(item.category),
                        "category_assignments": [
                            {
                                "category_id": str(assignment.categoryId),
                                "group_id": str(assignment.categoryGroupId),
                            }
                            for assignment in item.categoryAssignments
                        ],
                    }
                    for item in shopping_list.items
                ],
            }
        )
        return attributes
