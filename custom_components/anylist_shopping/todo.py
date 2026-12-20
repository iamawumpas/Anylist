"""Read-only shopping list entity."""

from homeassistant.components.todo import TodoItem, TodoItemStatus, TodoListEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_LIST_ID, CONF_USER_ID, DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Expose the selected list."""
    coordinator, _ = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([AnylistShoppingList(coordinator, entry)])


class AnylistShoppingList(CoordinatorEntity, TodoListEntity):
    """An AnyList shopping list with read-only metadata."""

    _attr_supported_features = 0
    _unrecorded_attributes = frozenset({"shopping_items", "categories"})

    def __init__(self, coordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._list_id = entry.data[CONF_LIST_ID]
        self._attr_unique_id = f"{entry.data[CONF_USER_ID]}_{self._list_id}"
        self._attr_name = entry.title

    @property
    def available(self) -> bool:
        return super().available and self._list_id in self.coordinator.data.shopping_lists

    @property
    def name(self) -> str:
        shopping_list = self.coordinator.data.shopping_lists.get(self._list_id)
        return str(shopping_list.name) if shopping_list is not None else self._attr_name

    @property
    def todo_items(self) -> list[TodoItem] | None:
        shopping_list = self.coordinator.data.shopping_lists.get(self._list_id)
        if shopping_list is None:
            return None
        return [
            TodoItem(
                uid=str(item.identifier),
                summary=str(item.name),
                description=str(item.details) or None,
                status=(
                    TodoItemStatus.COMPLETED
                    if item.checked
                    else TodoItemStatus.NEEDS_ACTION
                ),
            )
            for item in shopping_list.items
        ]

    @property
    def extra_state_attributes(self) -> dict:
        state = self.coordinator.data
        shopping_list = state.shopping_lists.get(self._list_id)
        if shopping_list is None:
            return {}
        categories = state.list_categories.get(self._list_id, {})
        return {
            "categories": [
                {
                    "id": str(category.identifier),
                    "name": str(category.name),
                    "group_id": str(category.categoryGroupId),
                    "sort_index": category.sortIndex,
                }
                for category in categories.values()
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
