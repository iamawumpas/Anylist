"""Tests for the read-only list's data mapping."""

import importlib.util
from dataclasses import dataclass
from enum import IntFlag
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aioanylist import AuthenticationError, AuthTokens
from aioanylist.proto import ListItem, PBListCategory, PBStore, ShoppingList
import pytest
import voluptuous as vol


@pytest.fixture
def entity_module(monkeypatch):
    """Load the entity against minimal Home Assistant interfaces."""
    modules = {}
    for name in (
        "homeassistant",
        "homeassistant.components",
        "homeassistant.components.todo",
        "homeassistant.config_entries",
        "homeassistant.core",
        "homeassistant.exceptions",
        "homeassistant.helpers",
        "homeassistant.helpers.config_validation",
        "homeassistant.helpers.entity_platform",
        "homeassistant.helpers.update_coordinator",
        "readonly_test",
        "readonly_test.const",
    ):
        module = ModuleType(name)
        modules[name] = module
        monkeypatch.setitem(sys.modules, name, module)

    class CoordinatorEntity:
        def __init__(self, coordinator):
            self.coordinator = coordinator

        @property
        def available(self):
            return self.coordinator.last_update_success

    @dataclass
    class TodoItem:
        summary: str | None = None
        uid: str | None = None
        status: str | None = None
        due: object = None
        description: str | None = None

    class TodoListEntityFeature(IntFlag):
        CREATE_TODO_ITEM = 1
        DELETE_TODO_ITEM = 2
        UPDATE_TODO_ITEM = 4
        SET_DESCRIPTION_ON_ITEM = 64

    modules["homeassistant.components.todo"].TodoItem = TodoItem
    modules["homeassistant.components.todo"].TodoListEntityFeature = TodoListEntityFeature
    modules["homeassistant.components.todo"].TodoItemStatus = SimpleNamespace(
        COMPLETED="completed", NEEDS_ACTION="needs_action"
    )
    modules["homeassistant.components"].persistent_notification = SimpleNamespace(
        async_create=Mock(), async_dismiss=Mock()
    )
    modules["homeassistant.components.todo"].TodoListEntity = type("TodoListEntity", (), {})
    modules["homeassistant.config_entries"].ConfigEntry = object
    modules["homeassistant.core"].HomeAssistant = object
    modules["homeassistant.exceptions"].HomeAssistantError = type(
        "HomeAssistantError", (Exception,), {}
    )
    modules["homeassistant.helpers.entity_platform"].AddEntitiesCallback = object
    modules["homeassistant.helpers.config_validation"].string = str
    modules["homeassistant.helpers.config_validation"].ensure_list = lambda value: value
    modules["homeassistant.helpers.update_coordinator"].CoordinatorEntity = CoordinatorEntity
    modules["readonly_test.const"].CONF_LIST_ID = "list_id"
    modules["readonly_test.const"].CONF_USER_ID = "user_id"
    modules["readonly_test.const"].DOMAIN = "anylist_shopping"
    path = Path(__file__).resolve().parents[2] / "custom_components" / "anylist_shopping" / "todo.py"
    spec = importlib.util.spec_from_file_location("readonly_test.todo", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_list_exposes_items_and_category_metadata(entity_module):
    item = ListItem(identifier="item-1", name="Milk", details="Whole", checked=True)
    item.serverModTime = 123.0
    item.quantityPb.rawQuantity = "2"
    assignment = item.categoryAssignments.add()
    assignment.categoryId = "cat-1"
    assignment.categoryGroupId = "group-1"
    shopping_list = ShoppingList(identifier="list-1", name="Groceries")
    shopping_list.items.append(item)
    category = PBListCategory(
        identifier="cat-1", name="Dairy", categoryGroupId="group-1", sortIndex=2
    )
    state = SimpleNamespace(
        shopping_lists={"list-1": shopping_list},
        list_categories={"list-1": {"cat-1": category}},
        list_stores={},
    )
    coordinator = SimpleNamespace(data=state, last_update_success=True)
    entry = SimpleNamespace(
        data={"list_id": "list-1", "user_id": "user-1"}, title="Old", entry_id="entry-1"
    )
    pending = SimpleNamespace(operations=[], status=lambda operation: "held", test_paused=False)
    entity = entity_module.AnylistShoppingList(coordinator, entry, pending)

    assert entity.available
    assert entity.name == "Groceries"
    assert entity.todo_items[0].status == "completed"
    assert entity.todo_items[0].description == "Whole"
    assert entity.extra_state_attributes["shopping_items"][0]["quantity"] == "2"
    assert entity.extra_state_attributes["shopping_items"][0]["server_mod_time"] == 123.0
    assert entity.extra_state_attributes["shopping_items"][0]["category_assignments"] == [
        {"category_id": "cat-1", "group_id": "group-1"}
    ]
    assert entity.extra_state_attributes["categories"][0]["name"] == "Dairy"
    assert entity.extra_state_attributes["pending_edit_count"] == 0


@pytest.mark.asyncio
async def test_item_fields_action_registers_and_normalizes_inputs(entity_module):
    platform = SimpleNamespace(async_register_entity_service=Mock())
    entity_module.entity_platform.async_get_current_platform = lambda: platform
    pending = SimpleNamespace()
    hass = SimpleNamespace(data={"anylist_shopping": {"entry-1": (object(), object(), pending)}})
    entry = SimpleNamespace(data={"list_id": "list-1", "user_id": "user-1"}, title="Test", entry_id="entry-1")
    await entity_module.async_setup_entry(hass, entry, Mock())
    name, schema, method = platform.async_register_entity_service.call_args.args
    assert (name, method) == ("update_item_fields", "async_update_item_fields")
    data = vol.Schema(schema)({"item_id": "item-1", "quantity": {"amount": "2"}})
    assert data["quantity"] == {"amount": "2", "unit": "", "rawQuantity": ""}


@pytest.mark.asyncio
async def test_item_fields_are_queued_and_invalid_ids_rejected(entity_module):
    shopping_list = ShoppingList(identifier="list-1", name="Groceries")
    shopping_list.items.append(ListItem(identifier="item-1", name="Milk"))
    state = SimpleNamespace(
        shopping_lists={"list-1": shopping_list},
        list_categories={
            "list-1": {"cat-1": PBListCategory(identifier="cat-1", categoryGroupId="group-1")}
        },
        list_stores={"list-1": {"store-1": PBStore(identifier="store-1", name="Shop")}},
    )
    pending = SimpleNamespace(operations=[], async_enqueue=AsyncMock(), test_paused=False)
    entity = entity_module.AnylistShoppingList(
        SimpleNamespace(data=state),
        SimpleNamespace(data={"list_id": "list-1", "user_id": "user-1"}, title="Test", entry_id="1"),
        pending,
    )
    quantity = {"amount": "2", "unit": "", "rawQuantity": ""}
    await entity.async_update_item_fields(
        "item-1", quantity=quantity, category_id="cat-1", store_ids=["store-1"]
    )
    kind, item_id, values, baseline = pending.async_enqueue.await_args.args[0][0]
    assert (kind, item_id) == ("update", "item-1")
    assert values == {
        "quantity": quantity,
        "category_assignment": {"categoryGroupId": "group-1", "categoryId": "cat-1"},
        "store_ids": ["store-1"],
    }
    assert baseline["wire"]
    with pytest.raises(entity_module.HomeAssistantError, match="Category"):
        await entity.async_update_item_fields("item-1", category_id="wrong")
    with pytest.raises(entity_module.HomeAssistantError, match="Stores"):
        await entity.async_update_item_fields("item-1", store_ids=["wrong"])


def test_missing_list_is_unavailable_but_cached_list_remains_available_offline(entity_module):
    state = SimpleNamespace(shopping_lists={}, list_categories={}, list_stores={})
    coordinator = SimpleNamespace(data=state, last_update_success=True)
    entry = SimpleNamespace(
        data={"list_id": "list-1", "user_id": "user-1"}, title="Old", entry_id="entry-1"
    )
    pending = SimpleNamespace(operations=[], status=lambda operation: "held", test_paused=False)
    entity = entity_module.AnylistShoppingList(coordinator, entry, pending)

    assert not entity.available
    assert entity.todo_items is None
    assert entity.extra_state_attributes["pending_edit_count"] == 0
    state.shopping_lists["list-1"] = ShoppingList(identifier="list-1", name="Groceries")
    coordinator.last_update_success = False
    assert entity.available
    assert entity.extra_state_attributes["connection_status"] == "offline"
    pending.test_paused = True
    assert entity.extra_state_attributes["connection_status"] == "paused"


@pytest.mark.asyncio
async def test_todo_edits_are_queued_and_ha_content_takes_priority(entity_module):
    class HeldEdits:
        test_paused = False

        def __init__(self):
            self.operations = []

        async def async_enqueue(self, changes):
            for kind, item_id, values, baseline in changes:
                self.operations.append(
                    {
                        "id": str(len(self.operations)),
                        "kind": kind,
                        "item_id": item_id,
                        "values": values,
                        "baseline": baseline,
                        "created_at": 1,
                    }
                )

        def status(self, operation):
            return "held"

    item = ListItem(identifier="item-1", name="Milk", details="Whole")
    shopping_list = ShoppingList(identifier="list-1", name="Groceries")
    shopping_list.items.append(item)
    state = SimpleNamespace(
        shopping_lists={"list-1": shopping_list}, list_categories={"list-1": {}}, list_stores={}
    )
    coordinator = SimpleNamespace(data=state, last_update_success=False)
    entry = SimpleNamespace(
        data={"list_id": "list-1", "user_id": "user-1"}, title="Groceries", entry_id="entry-1"
    )
    pending = HeldEdits()
    entity = entity_module.AnylistShoppingList(coordinator, entry, pending)

    await entity.async_update_todo_item(entity_module.TodoItem(uid="item-1", description="Oat"))
    assert entity.todo_items[0].description == "Oat"
    assert entity.extra_state_attributes["shopping_items"][0]["notes"] == "Whole"
    assert shopping_list.items[0].details == "Whole"

    await entity.async_create_todo_item(entity_module.TodoItem(summary="Bread"))
    added = next(item for item in entity.todo_items if item.summary == "Bread")
    await entity.async_update_todo_item(
        entity_module.TodoItem(uid=added.uid, status=entity_module.TodoItemStatus.COMPLETED)
    )
    assert next(item for item in entity.todo_items if item.uid == added.uid).status == "completed"
    await entity.async_delete_todo_items([added.uid])
    assert all(item.uid != added.uid for item in entity.todo_items)
    assert len(shopping_list.items) == 1
    assert entity.extra_state_attributes["pending_edit_count"] == 4

    shopping_list.items[0].details = "Soy"
    assert entity.todo_items[0].description == "Oat"
    assert entity.extra_state_attributes["pending_edits"][0]["status"] == "held"


@pytest.mark.asyncio
async def test_invalid_todo_edits_are_rejected_without_queueing(entity_module):
    item = ListItem(identifier="item-1", name="Milk")
    shopping_list = ShoppingList(identifier="list-1", name="Groceries")
    shopping_list.items.append(item)
    state = SimpleNamespace(
        shopping_lists={"list-1": shopping_list}, list_categories={"list-1": {}}, list_stores={}
    )
    coordinator = SimpleNamespace(data=state, last_update_success=True)
    entry = SimpleNamespace(
        data={"list_id": "list-1", "user_id": "user-1"}, title="Groceries", entry_id="entry-1"
    )
    pending = SimpleNamespace(operations=[], async_enqueue=AsyncMock())
    entity = entity_module.AnylistShoppingList(coordinator, entry, pending)

    with pytest.raises(entity_module.HomeAssistantError, match="name"):
        await entity.async_create_todo_item(entity_module.TodoItem(summary=" "))
    with pytest.raises(entity_module.HomeAssistantError, match="Duplicate"):
        await entity.async_delete_todo_items(["item-1", "item-1"])
    with pytest.raises(entity_module.HomeAssistantError, match="missing"):
        await entity.async_update_todo_item(entity_module.TodoItem(uid="missing", summary="Milk"))
    pending.async_enqueue.assert_not_awaited()


def test_duplicate_server_item_ids_are_not_silently_dropped(entity_module):
    shopping_list = ShoppingList(identifier="list-1", name="Groceries")
    shopping_list.items.append(ListItem(identifier="item-1", name="Milk"))
    shopping_list.items.append(ListItem(identifier="item-1", name="Bread"))
    state = SimpleNamespace(
        shopping_lists={"list-1": shopping_list}, list_categories={"list-1": {}}
    )
    coordinator = SimpleNamespace(data=state, last_update_success=True)
    entry = SimpleNamespace(
        data={"list_id": "list-1", "user_id": "user-1"}, title="Groceries", entry_id="entry-1"
    )
    entity = entity_module.AnylistShoppingList(coordinator, entry, SimpleNamespace(operations=[]))

    with pytest.raises(entity_module.HomeAssistantError, match="duplicate item IDs"):
        _ = entity.todo_items


@pytest.mark.asyncio
async def test_full_todo_service_updates_only_changed_fields_and_can_clear_notes(entity_module):
    shopping_list = ShoppingList(identifier="list-1", name="Groceries")
    shopping_list.items.append(ListItem(identifier="item-1", name="Milk", details="Whole"))
    state = SimpleNamespace(
        shopping_lists={"list-1": shopping_list}, list_categories={"list-1": {}}
    )
    coordinator = SimpleNamespace(data=state, last_update_success=True)
    entry = SimpleNamespace(
        data={"list_id": "list-1", "user_id": "user-1"}, title="Groceries", entry_id="entry-1"
    )
    pending = SimpleNamespace(operations=[], async_enqueue=AsyncMock())
    entity = entity_module.AnylistShoppingList(coordinator, entry, pending)

    await entity.async_update_todo_item(
        entity_module.TodoItem(
            uid="item-1", summary="Milk", description="Whole", status="completed"
        )
    )
    assert pending.async_enqueue.await_args.args[0][0][2] == {"checked": True}

    await entity.async_update_todo_item(
        entity_module.TodoItem(
            uid="item-1", summary="Milk", description=None, status="needs_action"
        )
    )
    assert pending.async_enqueue.await_args.args[0][0][2] == {"description": ""}


@pytest.mark.asyncio
async def test_pending_delete_yields_when_item_is_purchased(entity_module):
    shopping_list = ShoppingList(identifier="list-1", name="Groceries")
    shopping_list.items.append(ListItem(identifier="item-1", name="Milk"))
    state = SimpleNamespace(
        shopping_lists={"list-1": shopping_list}, list_categories={"list-1": {}}, list_stores={}
    )
    coordinator = SimpleNamespace(data=state, last_update_success=True)
    entry = SimpleNamespace(
        data={"list_id": "list-1", "user_id": "user-1"}, title="Groceries", entry_id="entry-1"
    )
    pending = SimpleNamespace(operations=[], status=lambda operation: "held", test_paused=False)

    async def enqueue(changes):
        for kind, item_id, values, baseline in changes:
            pending.operations.append(
                {
                    "id": "operation-1",
                    "kind": kind,
                    "item_id": item_id,
                    "values": values,
                    "baseline": baseline,
                    "created_at": 1,
                }
            )

    pending.async_enqueue = enqueue
    entity = entity_module.AnylistShoppingList(coordinator, entry, pending)
    await entity.async_delete_todo_items(["item-1"])
    assert entity.todo_items == []

    shopping_list.items[0].quantityPb.rawQuantity = "2"
    assert entity.todo_items == []
    shopping_list.items[0].checked = True
    assert entity.todo_items[0].summary == "Milk"
    assert entity.extra_state_attributes["pending_edits"][0]["status"] == "conflict"
    assert "baseline" not in entity.extra_state_attributes["pending_edits"][0]


@pytest.fixture
def flow_module(monkeypatch):
    """Load the config flow with minimal Home Assistant interfaces."""
    modules = {}
    for name in (
        "homeassistant",
        "homeassistant.config_entries",
        "homeassistant.const",
        "homeassistant.helpers",
        "homeassistant.helpers.aiohttp_client",
        "homeassistant.helpers.selector",
        "flow_test",
        "flow_test.const",
    ):
        modules[name] = ModuleType(name)
        monkeypatch.setitem(sys.modules, name, modules[name])

    class ConfigFlow:
        def __init_subclass__(cls, **kwargs):
            super().__init_subclass__()

        def async_show_form(self, **kwargs):
            return {"type": "form", **kwargs}

        def async_abort(self, **kwargs):
            return {"type": "abort", **kwargs}

    modules["homeassistant"].config_entries = modules["homeassistant.config_entries"]
    modules["homeassistant.config_entries"].ConfigFlow = ConfigFlow
    modules["homeassistant.const"].CONF_EMAIL = "email"
    modules["homeassistant.const"].CONF_PASSWORD = "password"
    modules["homeassistant.helpers.aiohttp_client"].async_get_clientsession = lambda hass: None
    selector = modules["homeassistant.helpers.selector"]
    selector.TextSelector = lambda config: str
    selector.TextSelectorConfig = lambda **kwargs: kwargs
    selector.TextSelectorType = SimpleNamespace(EMAIL="email", PASSWORD="password")
    const = modules["flow_test.const"]
    for name, value in {
        "CONF_ACCESS_TOKEN": "access_token",
        "CONF_CLIENT_ID": "client_id",
        "CONF_LIST_ID": "list_id",
        "CONF_REFRESH_TOKEN": "refresh_token",
        "CONF_USER_ID": "user_id",
        "CONF_USER_LOCALE": "user_locale",
        "DOMAIN": "anylist_shopping",
    }.items():
        setattr(const, name, value)
    path = Path(__file__).resolve().parents[2] / "custom_components" / "anylist_shopping" / "config_flow.py"
    spec = importlib.util.spec_from_file_location("flow_test.config_flow", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio
async def test_authentication_loads_lists_and_does_not_store_password(flow_module, monkeypatch):
    tokens = AuthTokens(user_id="user-1", access_token="access", refresh_token="refresh")
    state = SimpleNamespace(shopping_lists={"list-1": ShoppingList(name="Groceries")})
    client = SimpleNamespace(
        sign_in=AsyncMock(), load=AsyncMock(return_value=state),
        close=AsyncMock(), tokens=tokens,
    )
    monkeypatch.setattr(flow_module, "AnyListClient", Mock(return_value=client))
    flow = flow_module.AnylistShoppingConfigFlow()
    flow.hass = object()

    await flow._authenticate({"email": "user@example.test", "password": "test-only"})

    assert flow._lists == {"list-1": "Groceries"}
    assert "password" not in flow._data
    assert flow._data["refresh_token"] == "refresh"
    client.load.assert_awaited_once_with(load_tag_data=False, restore_pending=False)
    client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_user_flow_without_user_id_shows_login_form(flow_module):
    flow = flow_module.AnylistShoppingConfigFlow()
    flow.context = {"source": "user"}
    flow._authenticate = AsyncMock()

    result = await flow.async_step_user()

    assert result["type"] == "form"
    assert result["step_id"] == "user"
    flow._authenticate.assert_not_awaited()


@pytest.mark.asyncio
async def test_user_flow_without_user_id_reaches_list_selection(flow_module):
    flow = flow_module.AnylistShoppingConfigFlow()
    flow.context = {"source": "user"}
    flow._lists = {"list-1": "Groceries"}
    flow._authenticate = AsyncMock()

    result = await flow.async_step_user({"email": "user@example.test", "password": "test-only"})

    assert result["type"] == "form"
    assert result["step_id"] == "select_list"
    flow._authenticate.assert_awaited_once()


@pytest.mark.asyncio
async def test_auth_failure_closes_client_and_shows_error(flow_module, monkeypatch):
    client = SimpleNamespace(
        sign_in=AsyncMock(side_effect=AuthenticationError("failed")),
        close=AsyncMock(),
    )
    monkeypatch.setattr(flow_module, "AnyListClient", Mock(return_value=client))
    flow = flow_module.AnylistShoppingConfigFlow()
    flow.context = {"user_id": "admin"}
    flow.hass = SimpleNamespace(
        auth=SimpleNamespace(async_get_user=AsyncMock(return_value=SimpleNamespace(is_admin=True)))
    )

    result = await flow.async_step_user({"email": "user@example.test", "password": "test-only"})

    assert result["errors"] == {"base": "invalid_auth"}
    client.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_no_lists_is_reported_without_creating_one(flow_module):
    flow = flow_module.AnylistShoppingConfigFlow()
    flow.context = {"user_id": "admin"}
    flow.hass = SimpleNamespace(
        auth=SimpleNamespace(async_get_user=AsyncMock(return_value=SimpleNamespace(is_admin=True)))
    )
    flow._authenticate = AsyncMock()

    result = await flow.async_step_user({"email": "x", "password": "y"})

    assert result == {"type": "abort", "reason": "no_lists"}
