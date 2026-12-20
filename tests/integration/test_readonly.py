"""Tests for the read-only list's data mapping."""

import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aioanylist import AuthenticationError, AuthTokens
from aioanylist.proto import ListItem, PBListCategory, ShoppingList
import pytest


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
        "homeassistant.helpers",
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

    modules["homeassistant.components.todo"].TodoItem = lambda **kw: SimpleNamespace(**kw)
    modules["homeassistant.components.todo"].TodoItemStatus = SimpleNamespace(
        COMPLETED="completed", NEEDS_ACTION="needs_action"
    )
    modules["homeassistant.components.todo"].TodoListEntity = type("TodoListEntity", (), {})
    modules["homeassistant.config_entries"].ConfigEntry = object
    modules["homeassistant.core"].HomeAssistant = object
    modules["homeassistant.helpers.entity_platform"].AddEntitiesCallback = object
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
    )
    coordinator = SimpleNamespace(data=state, last_update_success=True)
    entry = SimpleNamespace(data={"list_id": "list-1", "user_id": "user-1"}, title="Old")
    entity = entity_module.AnylistShoppingList(coordinator, entry)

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
    assert entity._attr_supported_features == 0


def test_missing_list_and_refresh_failure_are_unavailable(entity_module):
    state = SimpleNamespace(shopping_lists={}, list_categories={})
    coordinator = SimpleNamespace(data=state, last_update_success=True)
    entry = SimpleNamespace(data={"list_id": "list-1", "user_id": "user-1"}, title="Old")
    entity = entity_module.AnylistShoppingList(coordinator, entry)

    assert not entity.available
    assert entity.todo_items is None
    assert entity.extra_state_attributes == {}
    state.shopping_lists["list-1"] = ShoppingList(identifier="list-1", name="Groceries")
    coordinator.last_update_success = False
    assert not entity.available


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
