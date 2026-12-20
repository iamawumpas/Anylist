"""Tests for the temporary category-order action."""

from copy import deepcopy
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aioanylist import TransportError
from aioanylist.proto import ListItem, PB, PBListCategory, PBListCategoryGroup, ShoppingList
from aioanylist.services.shopping import _CATEGORY_ASSIGNMENT_NAMESPACE, uuid5_hex
from aioanylist.state import AnyListState
import pytest


@pytest.fixture
def action_module(monkeypatch):
    modules = {}
    for name in (
        "homeassistant",
        "homeassistant.core",
        "homeassistant.exceptions",
        "homeassistant.helpers",
        "homeassistant.helpers.config_validation",
        "homeassistant.helpers.entity_registry",
        "category_test",
        "category_test.const",
    ):
        modules[name] = ModuleType(name)
        monkeypatch.setitem(sys.modules, name, modules[name])

    modules["homeassistant.core"].HomeAssistant = object
    modules["homeassistant.core"].ServiceCall = object
    modules["homeassistant.exceptions"].HomeAssistantError = type(
        "HomeAssistantError", (Exception,), {}
    )
    modules["homeassistant.helpers.config_validation"].entity_id = str
    modules["homeassistant.helpers.config_validation"].string = str
    modules["category_test.const"].CONF_LIST_ID = "list_id"
    modules["category_test.const"].CONF_USER_ID = "user_id"
    modules["category_test.const"].DOMAIN = "anylist_shopping"
    path = (
        Path(__file__).resolve().parents[2]
        / "custom_components"
        / "anylist_shopping"
        / "services.py"
    )
    spec = importlib.util.spec_from_file_location("category_test.services", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def setup_action(action_module, monkeypatch):
    list_id, group_id = "list-1", "group-1"
    state = AnyListState(user_id="user-1")
    state.shopping_lists[list_id] = ShoppingList(identifier=list_id, name="Test")
    state.list_category_groups[list_id] = {
        group_id: PBListCategoryGroup(identifier=group_id, listId=list_id)
    }
    state.list_categories[list_id] = {
        category_id: PBListCategory(
            identifier=category_id, categoryGroupId=group_id, sortIndex=index
        )
        for index, category_id in enumerate(("a", "b", "c"))
    }
    item = ListItem(identifier="item-1", listId=list_id, name="Test item", details="Keep")
    item.categoryAssignments.add(
        identifier=uuid5_hex(group_id, _CATEGORY_ASSIGNMENT_NAMESPACE),
        categoryGroupId=group_id,
        categoryId="a",
    )
    item.categoryAssignments.add(
        identifier="other-assignment", categoryGroupId="other-group", categoryId="other-category"
    )
    state.shopping_lists[list_id].items.append(item)
    server_state = deepcopy(state)
    coordinator = SimpleNamespace(data=state, last_update_success=True)

    async def refresh():
        coordinator.data = deepcopy(server_state)

    coordinator.async_refresh = AsyncMock(side_effect=refresh)
    sent = []

    async def post_proto(endpoint, *, fields, response_type):
        operation = fields["operations"].operations[0]
        if endpoint == "/data/shopping-lists/update":
            item = operation.listItem
            server_item = server_state.get_item(list_id, str(operation.listItemId))
            server_item.CopyFrom(item)
            sent.append((endpoint, deepcopy(item)))
            return PB.PBEditOperationResponse(
                processedOperations=[operation.metadata.operationId]
            )
        if hasattr(operation.updatedCategory, "identifier") and str(
            operation.updatedCategory.identifier
        ):
            category = operation.updatedCategory
            server_state.list_categories[list_id][str(category.identifier)] = deepcopy(
                category
            )
            sent.append((endpoint, str(category.name)))
            return PB.PBEditOperationResponse(
                processedOperations=[operation.metadata.operationId]
            )
        ordered = [item.identifier for item in operation.updatedCategoryGroup.categories]
        sent.append((endpoint, list(ordered)))
        for index, category_id in enumerate(ordered):
            server_state.list_categories[list_id][category_id].sortIndex = index
        return PB.PBEditOperationResponse(
            processedOperations=[operation.metadata.operationId]
        )

    transport = SimpleNamespace(post_proto=AsyncMock(side_effect=post_proto))
    client = SimpleNamespace(transport=transport)
    entry = SimpleNamespace(data={"list_id": list_id, "user_id": "user-1"})
    entity = SimpleNamespace(platform="anylist_shopping", config_entry_id="entry-1")
    registry = SimpleNamespace(async_get=Mock(return_value=entity))
    monkeypatch.setattr(action_module.er, "async_get", lambda hass: registry, raising=False)
    hass = SimpleNamespace(
        auth=SimpleNamespace(async_get_user=AsyncMock(return_value=SimpleNamespace(is_admin=True))),
        config_entries=SimpleNamespace(async_get_entry=Mock(return_value=entry)),
        data={"anylist_shopping": {"entry-1": (coordinator, client)}},
        services=SimpleNamespace(async_register=Mock()),
    )
    action_module.async_register_services(hass)
    handler = hass.services.async_register.call_args.args[2]
    call = SimpleNamespace(
        context=SimpleNamespace(user_id="admin"),
        data={
            "entity_id": "todo.test",
            "group_id": group_id,
            "category_id": "c",
            "position": 2,
            "expected_order": ["a", "b", "c"],
        },
    )
    create_registration = next(
        registration
        for registration in hass.services.async_register.call_args_list
        if registration.args[1] == "create_test_category"
    )
    create_handler = create_registration.args[2]
    create_call = SimpleNamespace(
        context=SimpleNamespace(user_id="admin"),
        data={
            "entity_id": "todo.test",
            "group_id": group_id,
            "name": "Frozen",
        },
    )
    assign_handler = next(
        registration.args[2]
        for registration in hass.services.async_register.call_args_list
        if registration.args[1] == "assign_test_item_category"
    )
    assign_call = SimpleNamespace(
        context=SimpleNamespace(user_id="admin"),
        data={
            "entity_id": "todo.test",
            "group_id": group_id,
            "item_id": "item-1",
            "category_id": "b",
            "expected_category_id": "a",
        },
    )
    return SimpleNamespace(
        handler=handler,
        call=call,
        create_handler=create_handler,
        create_call=create_call,
        assign_handler=assign_handler,
        assign_call=assign_call,
        hass=hass,
        coordinator=coordinator,
        transport=transport,
        server_state=server_state,
        registry=registry,
        sent=sent,
    )


@pytest.mark.asyncio
async def test_moves_category_and_confirms_server_readback(setup_action):
    test = setup_action
    await test.handler(test.call)

    assert test.sent == [("/data/shopping-lists/update-v2", ["a", "c", "b"])]
    assert test.coordinator.async_refresh.await_count == 2
    assert test.coordinator.data.list_categories["list-1"]["c"].sortIndex == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason",
    ["non_admin", "wrong_list", "stale", "invalid_group", "invalid_category", "noop"],
)
async def test_rejects_unsafe_requests_before_write(setup_action, action_module, reason):
    test = setup_action
    if reason == "non_admin":
        test.hass.auth.async_get_user.return_value.is_admin = False
    elif reason == "wrong_list":
        test.server_state.shopping_lists["list-1"].name = "Groceries"
    elif reason == "stale":
        test.call.data["expected_order"] = ["b", "a", "c"]
    elif reason == "invalid_group":
        test.call.data["group_id"] = "other"
    elif reason == "invalid_category":
        test.call.data["category_id"] = "other"
    else:
        test.call.data["position"] = 3

    with pytest.raises(action_module.HomeAssistantError):
        await test.handler(test.call)
    test.transport.post_proto.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_ack", [False, True])
async def test_uncertain_write_is_reported_without_retry(setup_action, action_module, missing_ack):
    test = setup_action
    if missing_ack:
        async def unconfirmed(*args, **kwargs):
            return PB.PBEditOperationResponse()

        test.transport.post_proto.side_effect = unconfirmed
    else:
        test.transport.post_proto.side_effect = TransportError("network failed")

    with pytest.raises(action_module.HomeAssistantError, match="check AnyList"):
        await test.handler(test.call)
    assert test.transport.post_proto.await_count == 1
    assert test.coordinator.async_refresh.await_count == 2
    assert test.coordinator.data.list_categories["list-1"]["c"].sortIndex == 2


@pytest.mark.asyncio
async def test_acknowledged_write_requires_matching_readback(setup_action, action_module):
    test = setup_action

    async def acknowledged_without_change(endpoint, *, fields, response_type):
        operation = fields["operations"].operations[0]
        return PB.PBEditOperationResponse(
            processedOperations=[operation.metadata.operationId]
        )

    test.transport.post_proto.side_effect = acknowledged_without_change
    with pytest.raises(action_module.HomeAssistantError, match="readback did not confirm"):
        await test.handler(test.call)


@pytest.mark.asyncio
async def test_failed_initial_refresh_prevents_write(setup_action, action_module):
    test = setup_action
    test.coordinator.last_update_success = False

    with pytest.raises(action_module.HomeAssistantError, match="no write was sent"):
        await test.handler(test.call)
    test.transport.post_proto.assert_not_awaited()


@pytest.mark.asyncio
async def test_creates_category_and_confirms_server_readback(setup_action, action_module):
    test = setup_action

    await test.create_handler(test.create_call)

    assert len(test.sent) == 1
    assert test.sent[0][0] == "/data/shopping-lists/update-v2"
    assert test.sent[0][1] == "Frozen"
    created = next(
        category
        for category in test.server_state.list_categories["list-1"].values()
        if str(category.name) == "Frozen"
    )
    assert str(created.categoryGroupId) == "group-1"
    assert created.sortIndex == 3
    assert test.coordinator.async_refresh.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["non_admin", "wrong_list", "duplicate", "invalid_group"])
async def test_create_rejects_unsafe_requests_before_write(
    setup_action, action_module, reason
):
    test = setup_action
    if reason == "non_admin":
        test.hass.auth.async_get_user.return_value.is_admin = False
    elif reason == "wrong_list":
        test.server_state.shopping_lists["list-1"].name = "Groceries"
    elif reason == "duplicate":
        test.server_state.list_categories["list-1"]["a"].name = "Frozen"
    else:
        test.create_call.data["group_id"] = "other"

    with pytest.raises(action_module.HomeAssistantError):
        await test.create_handler(test.create_call)
    test.transport.post_proto.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_ack", [False, True])
async def test_create_uncertain_write_is_reported_without_retry(
    setup_action, action_module, missing_ack
):
    test = setup_action
    if missing_ack:
        async def unconfirmed(*args, **kwargs):
            return PB.PBEditOperationResponse()

        test.transport.post_proto.side_effect = unconfirmed
    else:
        test.transport.post_proto.side_effect = TransportError("network failed")

    with pytest.raises(action_module.HomeAssistantError, match="check AnyList"):
        await test.create_handler(test.create_call)
    assert test.transport.post_proto.await_count == 1


@pytest.mark.asyncio
async def test_assign_item_category_confirms_readback_and_preserves_item(setup_action):
    test = setup_action
    await test.assign_handler(test.assign_call)

    assert len(test.sent) == 1
    endpoint, item = test.sent[0]
    assert endpoint == "/data/shopping-lists/update"
    assert item.name == "Test item"
    assert item.details == "Keep"
    assert [(a.categoryGroupId, a.categoryId) for a in item.categoryAssignments] == [
        ("group-1", "b"),
        ("other-group", "other-category"),
    ]
    assert test.coordinator.data.get_item("list-1", "item-1") == item
    assert test.coordinator.async_refresh.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason",
    [
        "non_admin",
        "wrong_list",
        "group",
        "category",
        "wrong_category_group",
        "item",
        "stale",
        "duplicate_assignment",
        "noop",
        "identifier",
        "refresh",
    ],
)
async def test_assign_item_rejects_unsafe_requests_before_write(
    setup_action, action_module, reason
):
    test = setup_action
    if reason == "non_admin":
        test.hass.auth.async_get_user.return_value.is_admin = False
    elif reason == "wrong_list":
        test.server_state.shopping_lists["list-1"].name = "Groceries"
    elif reason == "group":
        test.assign_call.data["group_id"] = "missing"
    elif reason == "category":
        test.assign_call.data["category_id"] = "missing"
    elif reason == "wrong_category_group":
        test.server_state.list_categories["list-1"]["b"].categoryGroupId = "other"
    elif reason == "item":
        test.assign_call.data["item_id"] = "missing"
    elif reason == "stale":
        test.assign_call.data["expected_category_id"] = "c"
    elif reason == "duplicate_assignment":
        test.server_state.get_item("list-1", "item-1").categoryAssignments.add(
            identifier="duplicate", categoryGroupId="group-1", categoryId="a"
        )
    elif reason == "noop":
        test.assign_call.data["category_id"] = "a"
    elif reason == "identifier":
        test.server_state.get_item("list-1", "item-1").categoryAssignments[0].identifier = (
            "unexpected"
        )
    else:
        test.coordinator.last_update_success = False

    with pytest.raises(action_module.HomeAssistantError):
        await test.assign_handler(test.assign_call)
    test.transport.post_proto.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["timeout", "missing_ack", "wrong_readback"])
async def test_assign_item_reports_uncertain_or_unconfirmed_write(
    setup_action, action_module, outcome
):
    test = setup_action
    if outcome == "timeout":
        test.transport.post_proto.side_effect = TransportError("network failed")
    else:
        async def unconfirmed(endpoint, *, fields, response_type):
            operation = fields["operations"].operations[0]
            return PB.PBEditOperationResponse(
                processedOperations=(
                    [operation.metadata.operationId] if outcome == "wrong_readback" else []
                )
            )

        test.transport.post_proto.side_effect = unconfirmed

    with pytest.raises(action_module.HomeAssistantError, match="check AnyList"):
        await test.assign_handler(test.assign_call)
    assert test.transport.post_proto.await_count == 1
