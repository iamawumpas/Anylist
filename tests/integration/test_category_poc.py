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
            if operation.metadata.handlerId == "set-list-item-details":
                server_state.get_item(list_id, str(operation.listItemId)).details = (
                    operation.updatedValue
                )
                sent.append((endpoint, deepcopy(operation)))
                return PB.PBEditOperationResponse(
                    processedOperations=[operation.metadata.operationId]
                )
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
    prepare_handler = next(
        registration.args[2]
        for registration in hass.services.async_register.call_args_list
        if registration.args[1] == "prepare_test_conflict"
    )
    prepare_note_handler = next(
        registration.args[2]
        for registration in hass.services.async_register.call_args_list
        if registration.args[1] == "prepare_test_note_conflict"
    )
    submit_handler = next(
        registration.args[2]
        for registration in hass.services.async_register.call_args_list
        if registration.args[1] == "submit_test_conflict"
    )
    conflict_call = SimpleNamespace(
        context=SimpleNamespace(user_id="admin"),
        data=dict(assign_call.data),
    )
    submit_call = SimpleNamespace(
        context=SimpleNamespace(user_id="admin"),
        data={"entity_id": "todo.test"},
    )
    return SimpleNamespace(
        handler=handler,
        call=call,
        create_handler=create_handler,
        create_call=create_call,
        assign_handler=assign_handler,
        assign_call=assign_call,
        prepare_handler=prepare_handler,
        prepare_note_handler=prepare_note_handler,
        submit_handler=submit_handler,
        conflict_call=conflict_call,
        submit_call=submit_call,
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


@pytest.fixture
def conflict_test(setup_action):
    item = setup_action.server_state.get_item("list-1", "item-1")
    item.name = "Concurrency POC"
    item.details = "before"
    item.serverModTime = 10
    return setup_action


@pytest.mark.asyncio
async def test_conflict_sends_captured_item_once_after_note_edit(conflict_test, action_module):
    test = conflict_test
    await test.prepare_handler(test.conflict_call)
    test.transport.post_proto.assert_not_awaited()

    item = test.server_state.get_item("list-1", "item-1")
    item.details = "after"
    item.serverModTime = 20
    await test.submit_handler(test.submit_call)

    assert len(test.sent) == 1
    endpoint, sent_item = test.sent[0]
    assert endpoint == "/data/shopping-lists/update"
    assert sent_item.details == "before"
    assert sent_item.serverModTime == 10
    assert sent_item.categoryAssignments[0].categoryId == "b"
    assert test.coordinator.data.get_item("list-1", "item-1").details == "before"
    with pytest.raises(action_module.HomeAssistantError, match="No current conflict test"):
        await test.submit_handler(test.submit_call)
    assert test.transport.post_proto.await_count == 1


@pytest.mark.asyncio
async def test_same_note_conflict_sends_original_and_prepared_values_once(
    conflict_test, action_module
):
    test = conflict_test
    call = SimpleNamespace(
        context=SimpleNamespace(user_id="admin"),
        data={"entity_id": "todo.test", "item_id": "item-1"},
    )
    assert action_module.PREPARE_TEST_NOTE_CONFLICT_SCHEMA(call.data) == call.data
    await test.prepare_note_handler(call)
    test.transport.post_proto.assert_not_awaited()
    test.server_state.get_item("list-1", "item-1").details = "after"
    await test.submit_handler(test.submit_call)

    endpoint, operation = test.sent[0]
    assert endpoint == "/data/shopping-lists/update"
    assert operation.metadata.handlerId == "set-list-item-details"
    assert operation.originalValue == "before"
    assert operation.updatedValue == "prepared"
    assert not operation.HasField("listItem")
    assert test.coordinator.data.get_item("list-1", "item-1").details == "prepared"
    with pytest.raises(action_module.HomeAssistantError, match="No current conflict test"):
        await test.submit_handler(test.submit_call)
    assert test.transport.post_proto.await_count == 1


@pytest.mark.asyncio
async def test_same_note_conflict_can_show_newer_note_preserved(conflict_test):
    test = conflict_test
    call = SimpleNamespace(
        context=SimpleNamespace(user_id="admin"),
        data={"entity_id": "todo.test", "item_id": "item-1"},
    )
    await test.prepare_note_handler(call)
    test.server_state.get_item("list-1", "item-1").details = "after"

    async def acknowledged_without_applying(endpoint, *, fields, response_type):
        operation = fields["operations"].operations[0]
        return PB.PBEditOperationResponse(processedOperations=[operation.metadata.operationId])

    test.transport.post_proto.side_effect = acknowledged_without_applying
    await test.submit_handler(test.submit_call)
    assert test.coordinator.data.get_item("list-1", "item-1").details == "after"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason", ["non_admin", "wrong_list", "wrong_item", "wrong_note"]
)
async def test_same_note_conflict_prepare_rejects_unsafe_requests(
    conflict_test, action_module, reason
):
    test = conflict_test
    call = SimpleNamespace(
        context=SimpleNamespace(user_id="admin"),
        data={"entity_id": "todo.test", "item_id": "item-1"},
    )
    item = test.server_state.get_item("list-1", "item-1")
    if reason == "non_admin":
        test.hass.auth.async_get_user.return_value.is_admin = False
    elif reason == "wrong_list":
        test.server_state.shopping_lists["list-1"].name = "Other"
    elif reason == "wrong_item":
        item.name = "Another item"
    else:
        item.details = "other"

    with pytest.raises(action_module.HomeAssistantError):
        await test.prepare_note_handler(call)
    test.transport.post_proto.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["unchanged_note", "other_field", "other_user", "expired"])
async def test_same_note_conflict_submit_rejects_unsafe_requests(
    conflict_test, action_module, monkeypatch, reason
):
    test = conflict_test
    call = SimpleNamespace(
        context=SimpleNamespace(user_id="admin"),
        data={"entity_id": "todo.test", "item_id": "item-1"},
    )
    monkeypatch.setattr(action_module, "monotonic", lambda: 100)
    await test.prepare_note_handler(call)
    item = test.server_state.get_item("list-1", "item-1")
    if reason != "unchanged_note":
        item.details = "after"
    if reason == "other_field":
        item.checked = True
    elif reason == "other_user":
        test.submit_call.context.user_id = "another-admin"
    elif reason == "expired":
        monkeypatch.setattr(action_module, "monotonic", lambda: 700)

    with pytest.raises(action_module.HomeAssistantError):
        await test.submit_handler(test.submit_call)
    test.transport.post_proto.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_ack", [False, True])
async def test_same_note_conflict_uncertain_write_cannot_be_submitted_twice(
    conflict_test, action_module, missing_ack
):
    test = conflict_test
    call = SimpleNamespace(
        context=SimpleNamespace(user_id="admin"),
        data={"entity_id": "todo.test", "item_id": "item-1"},
    )
    await test.prepare_note_handler(call)
    test.server_state.get_item("list-1", "item-1").details = "after"
    if missing_ack:
        async def unconfirmed(*args, **kwargs):
            return PB.PBEditOperationResponse()

        test.transport.post_proto.side_effect = unconfirmed
    else:
        test.transport.post_proto.side_effect = TransportError("network failed")

    with pytest.raises(action_module.HomeAssistantError, match="check AnyList"):
        await test.submit_handler(test.submit_call)
    with pytest.raises(action_module.HomeAssistantError, match="No current conflict test"):
        await test.submit_handler(test.submit_call)
    assert test.transport.post_proto.await_count == 1


@pytest.mark.asyncio
async def test_failed_note_prepare_discards_previous_conflict_snapshot(conflict_test, action_module):
    test = conflict_test
    await test.prepare_handler(test.conflict_call)
    test.server_state.get_item("list-1", "item-1").details = "after"
    call = SimpleNamespace(
        context=SimpleNamespace(user_id="admin"),
        data={"entity_id": "todo.test", "item_id": "item-1"},
    )

    with pytest.raises(action_module.HomeAssistantError, match="note 'before'"):
        await test.prepare_note_handler(call)
    with pytest.raises(action_module.HomeAssistantError, match="No current conflict test"):
        await test.submit_handler(test.submit_call)
    test.transport.post_proto.assert_not_awaited()


@pytest.mark.asyncio
async def test_conflict_readback_can_show_server_preserved_newer_item(conflict_test):
    test = conflict_test
    await test.prepare_handler(test.conflict_call)
    test.server_state.get_item("list-1", "item-1").details = "after"

    async def acknowledged_without_applying(endpoint, *, fields, response_type):
        operation = fields["operations"].operations[0]
        return PB.PBEditOperationResponse(processedOperations=[operation.metadata.operationId])

    test.transport.post_proto.side_effect = acknowledged_without_applying
    await test.submit_handler(test.submit_call)

    assert test.coordinator.data.get_item("list-1", "item-1").details == "after"
    assert test.coordinator.data.get_item("list-1", "item-1").categoryAssignments[0].categoryId == "a"


@pytest.mark.asyncio
async def test_conflict_readback_can_show_server_merged_newer_note(conflict_test):
    test = conflict_test
    await test.prepare_handler(test.conflict_call)
    test.server_state.get_item("list-1", "item-1").details = "after"

    async def merge_note(endpoint, *, fields, response_type):
        operation = fields["operations"].operations[0]
        item = test.server_state.get_item("list-1", "item-1")
        item.categoryAssignments[0].categoryId = operation.listItem.categoryAssignments[0].categoryId
        return PB.PBEditOperationResponse(processedOperations=[operation.metadata.operationId])

    test.transport.post_proto.side_effect = merge_note
    await test.submit_handler(test.submit_call)

    result = test.coordinator.data.get_item("list-1", "item-1")
    assert result.details == "after"
    assert result.categoryAssignments[0].categoryId == "b"


@pytest.mark.asyncio
async def test_same_category_conflict_sends_captured_assignment_once(
    conflict_test, action_module
):
    test = conflict_test
    test.conflict_call.data["intervening_category_id"] = "c"
    test.server_state.get_item("list-1", "item-1").categoryMatchId = "original-match"
    assert action_module.PREPARE_TEST_CONFLICT_SCHEMA(test.conflict_call.data)[
        "intervening_category_id"
    ] == "c"
    await test.prepare_handler(test.conflict_call)
    test.transport.post_proto.assert_not_awaited()

    item = test.server_state.get_item("list-1", "item-1")
    item.categoryAssignments[0].categoryId = "c"
    item.categoryMatchId = "intervening-match"
    item.serverModTime = 20
    await test.submit_handler(test.submit_call)

    endpoint, sent_item = test.sent[0]
    assert endpoint == "/data/shopping-lists/update"
    assert sent_item.categoryAssignments[0].categoryId == "b"
    assert sent_item.categoryMatchId == "original-match"
    assert sent_item.details == "before"
    assert test.coordinator.data.get_item("list-1", "item-1").categoryAssignments[0].categoryId == "b"
    with pytest.raises(action_module.HomeAssistantError, match="No current conflict test"):
        await test.submit_handler(test.submit_call)
    assert test.transport.post_proto.await_count == 1


@pytest.mark.asyncio
async def test_same_category_conflict_can_show_newer_assignment_preserved(conflict_test):
    test = conflict_test
    test.conflict_call.data["intervening_category_id"] = "c"
    await test.prepare_handler(test.conflict_call)
    test.server_state.get_item("list-1", "item-1").categoryAssignments[0].categoryId = "c"

    async def acknowledged_without_applying(endpoint, *, fields, response_type):
        operation = fields["operations"].operations[0]
        return PB.PBEditOperationResponse(processedOperations=[operation.metadata.operationId])

    test.transport.post_proto.side_effect = acknowledged_without_applying
    await test.submit_handler(test.submit_call)
    assert test.coordinator.data.get_item("list-1", "item-1").categoryAssignments[0].categoryId == "c"


@pytest.mark.asyncio
@pytest.mark.parametrize("intervening", ["a", "b", "missing", "other-group-category"])
async def test_same_category_conflict_rejects_invalid_intervening_category(
    conflict_test, action_module, intervening
):
    test = conflict_test
    test.server_state.list_categories["list-1"]["other-group-category"] = PBListCategory(
        identifier="other-group-category", categoryGroupId="other-group"
    )
    test.conflict_call.data["intervening_category_id"] = intervening
    with pytest.raises(action_module.HomeAssistantError, match="intervening category"):
        await test.prepare_handler(test.conflict_call)
    test.transport.post_proto.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["unchanged", "wrong_category", "note", "other_assignment"])
async def test_same_category_conflict_rejects_unexpected_changes(
    conflict_test, action_module, reason
):
    test = conflict_test
    test.conflict_call.data["intervening_category_id"] = "c"
    await test.prepare_handler(test.conflict_call)
    item = test.server_state.get_item("list-1", "item-1")
    if reason != "unchanged":
        item.categoryAssignments[0].categoryId = "b" if reason == "wrong_category" else "c"
        item.categoryMatchId = "intervening-match"
    if reason == "note":
        item.details = "after"
    elif reason == "other_assignment":
        item.categoryAssignments[1].categoryId = "changed"

    with pytest.raises(action_module.HomeAssistantError, match="no write was sent"):
        await test.submit_handler(test.submit_call)
    test.transport.post_proto.assert_not_awaited()


@pytest.mark.asyncio
async def test_note_conflict_still_rejects_changed_category_match_id(conflict_test, action_module):
    test = conflict_test
    await test.prepare_handler(test.conflict_call)
    item = test.server_state.get_item("list-1", "item-1")
    item.details = "after"
    item.categoryMatchId = "changed"

    with pytest.raises(action_module.HomeAssistantError, match="categoryMatchId"):
        await test.submit_handler(test.submit_call)
    test.transport.post_proto.assert_not_awaited()


@pytest.mark.asyncio
async def test_same_category_conflict_rejects_removed_intervening_category(
    conflict_test, action_module
):
    test = conflict_test
    test.conflict_call.data["intervening_category_id"] = "c"
    await test.prepare_handler(test.conflict_call)
    test.server_state.get_item("list-1", "item-1").categoryAssignments[0].categoryId = "c"
    del test.server_state.list_categories["list-1"]["c"]

    with pytest.raises(action_module.HomeAssistantError, match="test category changed"):
        await test.submit_handler(test.submit_call)
    test.transport.post_proto.assert_not_awaited()


@pytest.mark.asyncio
async def test_failed_prepare_discards_previous_conflict_snapshot(conflict_test, action_module):
    test = conflict_test
    await test.prepare_handler(test.conflict_call)
    test.server_state.get_item("list-1", "item-1").details = "after"
    with pytest.raises(action_module.HomeAssistantError, match="note 'before'"):
        await test.prepare_handler(test.conflict_call)
    with pytest.raises(action_module.HomeAssistantError, match="No current conflict test"):
        await test.submit_handler(test.submit_call)
    test.transport.post_proto.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason", ["non_admin", "wrong_list", "wrong_item", "wrong_note", "stale", "bad_category"]
)
async def test_conflict_prepare_rejects_unsafe_requests(
    conflict_test, action_module, reason
):
    test = conflict_test
    item = test.server_state.get_item("list-1", "item-1")
    if reason == "non_admin":
        test.hass.auth.async_get_user.return_value.is_admin = False
    elif reason == "wrong_list":
        test.server_state.shopping_lists["list-1"].name = "Other"
    elif reason == "wrong_item":
        item.name = "Another item"
    elif reason == "wrong_note":
        item.details = "private note"
    elif reason == "stale":
        test.conflict_call.data["expected_category_id"] = "c"
    else:
        test.conflict_call.data["category_id"] = "missing"

    with pytest.raises(action_module.HomeAssistantError):
        await test.prepare_handler(test.conflict_call)
    test.transport.post_proto.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["unchanged_note", "other_field", "other_user", "expired"])
async def test_conflict_submit_rejects_unexpected_changes(
    conflict_test, action_module, monkeypatch, reason
):
    test = conflict_test
    monkeypatch.setattr(action_module, "monotonic", lambda: 100)
    await test.prepare_handler(test.conflict_call)
    item = test.server_state.get_item("list-1", "item-1")
    if reason != "unchanged_note":
        item.details = "after"
    if reason == "other_field":
        item.checked = True
    elif reason == "other_user":
        test.submit_call.context.user_id = "another-admin"
    elif reason == "expired":
        monkeypatch.setattr(action_module, "monotonic", lambda: 700)

    with pytest.raises(action_module.HomeAssistantError):
        await test.submit_handler(test.submit_call)
    test.transport.post_proto.assert_not_awaited()


@pytest.mark.asyncio
async def test_conflict_reports_changed_field_names_without_values(conflict_test, action_module):
    test = conflict_test
    await test.prepare_handler(test.conflict_call)
    item = test.server_state.get_item("list-1", "item-1")
    item.details = "after"
    item.serverModTime = 20
    item.name = "other item name"
    item.checked = True
    item.quantityPb.rawQuantity = "3"
    item.categoryAssignments[1].categoryId = "changed-category"

    with pytest.raises(action_module.HomeAssistantError) as error:
        await test.submit_handler(test.submit_call)
    assert str(error.value) == (
        "Other item fields changed (categoryAssignments, checked, name, quantityPb); "
        "no write was sent"
    )
    test.transport.post_proto.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_ack", [False, True])
async def test_conflict_uncertain_write_cannot_be_submitted_twice(
    conflict_test, action_module, missing_ack
):
    test = conflict_test
    await test.prepare_handler(test.conflict_call)
    test.server_state.get_item("list-1", "item-1").details = "after"
    if missing_ack:
        async def unconfirmed(*args, **kwargs):
            return PB.PBEditOperationResponse()

        test.transport.post_proto.side_effect = unconfirmed
    else:
        test.transport.post_proto.side_effect = TransportError("network failed")

    with pytest.raises(action_module.HomeAssistantError, match="check AnyList"):
        await test.submit_handler(test.submit_call)
    with pytest.raises(action_module.HomeAssistantError, match="No current conflict test"):
        await test.submit_handler(test.submit_call)
    assert test.transport.post_proto.await_count == 1
