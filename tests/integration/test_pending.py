"""Tests for held shopping-list edits and cached data."""

from copy import deepcopy
import asyncio
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

from aioanylist import TransportError
from aioanylist.proto import ListItem, PB, PBListCategory, PBStore, ShoppingList
from aioanylist.state import AnyListState
import pytest

HASS = SimpleNamespace(is_stopping=False)


@pytest.fixture
def pending_module(monkeypatch):
    modules = {}
    for name in (
        "homeassistant",
        "homeassistant.exceptions",
        "homeassistant.helpers",
        "homeassistant.helpers.storage",
        "pending_test",
        "pending_test.const",
    ):
        modules[name] = ModuleType(name)
        monkeypatch.setitem(sys.modules, name, modules[name])

    class FakeStore:
        saved = {}
        fail = False
        fail_silently = False

        def __init__(self, hass, version, key, **kwargs):
            self.key = key
            assert kwargs == {"private": True, "atomic_writes": True}

        async def async_load(self):
            return deepcopy(self.saved.get(self.key))

        async def async_save(self, data):
            if self.fail:
                raise OSError("storage failure")
            if self.fail_silently:
                return
            self.saved[self.key] = deepcopy(data)

    modules["homeassistant.exceptions"].HomeAssistantError = type(
        "HomeAssistantError", (Exception,), {}
    )
    modules["homeassistant.helpers.storage"].Store = FakeStore
    modules["pending_test.const"].DOMAIN = "anylist_shopping"
    path = (
        Path(__file__).resolve().parents[2]
        / "custom_components"
        / "anylist_shopping"
        / "pending.py"
    )
    spec = importlib.util.spec_from_file_location("pending_test.pending", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.FakeStore = FakeStore
    return module


def make_state():
    state = AnyListState(user_id="user-1")
    shopping_list = ShoppingList(identifier="list-1", name="Groceries")
    shopping_list.items.append(
        ListItem(identifier="item-1", name="Milk", details="Whole", checked=False)
    )
    state.shopping_lists["list-1"] = shopping_list
    state.list_categories["list-1"] = {
        "cat-1": PBListCategory(identifier="cat-1", name="Dairy", categoryGroupId="group-1")
    }
    state.list_stores["list-1"] = {"store-1": PBStore(identifier="store-1", name="Shop")}
    return state


@pytest.mark.asyncio
async def test_queue_and_snapshot_survive_restart_and_stay_isolated(pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await pending.async_load()
    await pending.async_save_snapshot(make_state())
    baseline = {"summary": "Milk", "description": "Whole", "checked": False}
    await pending.async_enqueue([("update", "item-1", {"checked": True}, baseline)])

    restored = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await restored.async_load()
    assert restored.operations[0]["values"] == {"checked": True}
    assert restored.snapshot().shopping_lists["list-1"].items[0].name == "Milk"
    assert restored.snapshot().list_categories["list-1"]["cat-1"].name == "Dairy"
    assert restored.status(restored.operations[0]) == "held"

    other = pending_module.PendingEdits(HASS, "entry-2", "user-1", "list-2")
    await other.async_load()
    assert other.operations == []
    assert other.snapshot() is None
    wrong_account = pending_module.PendingEdits(HASS, "entry-1", "other", "list-1")
    with pytest.raises(pending_module.HomeAssistantError, match="different list"):
        await wrong_account.async_load()


@pytest.mark.asyncio
async def test_failed_storage_does_not_accept_or_lose_edit(pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await pending.async_load()
    await pending.async_enqueue(
        [("create", "local-1", {"summary": "Milk", "description": "", "checked": False}, None)]
    )
    before = pending.operations
    pending._store.fail = True
    with pytest.raises(OSError, match="storage failure"):
        await pending.async_enqueue([("delete", "local-1", {}, None)])
    assert pending.operations == before
    assert pending._store.saved[pending._store.key]["operations"] == before


@pytest.mark.asyncio
async def test_silently_failed_store_write_is_reported(pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await pending.async_load()
    pending._store.fail_silently = True
    with pytest.raises(pending_module.HomeAssistantError, match="verify"):
        await pending.async_enqueue(
            [
                (
                    "create",
                    "local-1",
                    {"summary": "Milk", "description": "", "checked": False},
                    None,
                )
            ]
        )
    assert pending.operations == []


@pytest.mark.asyncio
async def test_uncertain_write_blocks_further_saves_until_reload(pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await pending.async_load()

    async def failed_verification():
        raise OSError("read failure")

    pending._verification_store.async_load = failed_verification
    change = [("create", "local-1", {"summary": "Milk", "description": "", "checked": False}, None)]
    with pytest.raises(OSError, match="read failure"):
        await pending.async_enqueue(change)
    with pytest.raises(pending_module.HomeAssistantError, match="uncertain"):
        await pending.async_enqueue(change)
    restored = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await restored.async_load()
    assert len(restored.operations) == 1


@pytest.mark.asyncio
async def test_edit_is_rejected_when_home_assistant_is_stopping(pending_module):
    pending = pending_module.PendingEdits(
        SimpleNamespace(is_stopping=True), "entry-1", "user-1", "list-1"
    )
    await pending.async_load()
    with pytest.raises(pending_module.HomeAssistantError, match="stopping"):
        await pending.async_enqueue(
            [
                (
                    "create",
                    "local-1",
                    {"summary": "Milk", "description": "", "checked": False},
                    None,
                )
            ]
        )
    assert pending.operations == []


@pytest.mark.asyncio
async def test_cancelled_save_does_not_leave_memory_and_storage_out_of_sync(pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await pending.async_load()
    started = asyncio.Event()
    release = asyncio.Event()
    original_save = pending._store.async_save

    async def delayed_save(data):
        started.set()
        await release.wait()
        await original_save(data)

    pending._store.async_save = delayed_save
    task = asyncio.create_task(
        pending.async_enqueue(
            [
                (
                    "create",
                    "local-1",
                    {"summary": "Milk", "description": "", "checked": False},
                    None,
                )
            ]
        )
    )
    await started.wait()
    task.cancel()
    await asyncio.sleep(0)
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    restored = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await restored.async_load()
    assert restored.operations == pending.operations
    assert len(restored.operations) == 1


@pytest.mark.asyncio
async def test_test_pause_survives_restart_expires_and_keeps_edits(pending_module, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(pending_module, "time", lambda: now[0])
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await pending.async_enqueue(
        [("create", "local-1", {"summary": "Milk", "description": "", "checked": False}, None)]
    )
    await pending.async_set_test_pause(True)
    assert pending.test_paused
    pending.close()

    restored = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await restored.async_load()
    request = Mock()
    restored.set_sync_request(request)
    assert restored.test_paused
    assert len(restored.operations) == 1
    other = pending_module.PendingEdits(HASS, "entry-2", "user-1", "list-2")
    await other.async_load()
    assert not other.test_paused

    restored._pause_handle.cancel()
    now[0] = 699.999
    assert restored.test_paused
    now[0] = 700.0
    restored._test_pause_expired()
    assert not restored.test_paused
    request.assert_called_once()
    restored.close()


@pytest.mark.asyncio
async def test_early_resume_is_persisted_and_requests_sync(pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    request = Mock()
    pending.set_sync_request(request)
    await pending.async_set_test_pause(True)
    await pending.async_set_test_pause(False)
    assert not pending.test_paused
    assert pending._pause_handle is None
    assert request.call_count == 2
    restored = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await restored.async_load()
    assert not restored.test_paused
    pending.close()


@pytest.mark.asyncio
async def test_expired_edits_remain_stored_and_can_be_discarded(pending_module, monkeypatch):
    monkeypatch.setattr(pending_module, "time", lambda: 100.0)
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await pending.async_load()
    await pending.async_enqueue(
        [("create", "local-1", {"summary": "Milk", "description": "", "checked": False}, None)]
    )
    operation = pending.operations[0]
    monkeypatch.setattr(pending_module, "time", lambda: 100.0 + pending_module.MAX_AGE)
    assert pending.status(operation) == "expired"
    restored = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await restored.async_load()
    assert restored.operations == [operation]
    await restored.async_discard(operation["id"])
    assert restored.operations == []
    with pytest.raises(pending_module.HomeAssistantError, match="not found"):
        await restored.async_discard(operation["id"])


@pytest.mark.asyncio
async def test_cannot_discard_create_before_dependent_edits(pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await pending.async_load()
    await pending.async_enqueue(
        [
            ("create", "local-1", {"summary": "Milk", "description": "", "checked": False}, None),
            ("update", "local-1", {"checked": True}, None),
        ]
    )
    create, update = pending.operations
    with pytest.raises(pending_module.HomeAssistantError, match="later edits"):
        await pending.async_discard(create["id"])
    await pending.async_discard(update["id"])
    await pending.async_discard(create["id"])
    assert pending.operations == []


@pytest.mark.asyncio
async def test_concurrent_snapshot_and_edits_do_not_overwrite_each_other(pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await pending.async_load()
    await asyncio.gather(
        pending.async_save_snapshot(make_state()),
        *(
            pending.async_enqueue(
                [
                    (
                        "create",
                        f"local-{index}",
                        {"summary": f"Item {index}", "description": "", "checked": False},
                        None,
                    )
                ]
            )
            for index in range(5)
        ),
    )
    restored = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await restored.async_load()
    assert len(restored.operations) == 5
    assert restored.snapshot().shopping_lists["list-1"].name == "Groceries"


@pytest.mark.asyncio
async def test_invalid_stored_edit_is_reported_instead_of_discarded(pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await pending.async_load()
    await pending.async_enqueue(
        [("create", "local-1", {"summary": "Milk", "description": "", "checked": False}, None)]
    )
    saved = pending._store.saved[pending._store.key]
    saved["operations"][0]["values"]["unsupported"] = "value"
    restored = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    with pytest.raises(pending_module.HomeAssistantError, match="invalid"):
        await restored.async_load()
    assert saved["operations"][0]["values"]["unsupported"] == "value"


@pytest.mark.asyncio
async def test_upgrade_discards_legacy_edits_but_preserves_snapshot(pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await pending.async_save_snapshot(make_state())
    await pending.async_enqueue(
        [("create", "local-1", {"summary": "Test", "description": "", "checked": False}, None)]
    )
    saved = pending._store.saved[pending._store.key]
    del saved["sync_version"]
    restored = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await restored.async_load()
    assert restored.operations == []
    assert restored.snapshot().shopping_lists["list-1"].items[0].name == "Milk"
    assert saved is not pending._store.saved[pending._store.key]
    assert pending._store.saved[pending._store.key]["sync_version"] == 1


@pytest.fixture
def replay_module(pending_module):
    path = (
        Path(__file__).resolve().parents[2]
        / "custom_components"
        / "anylist_shopping"
        / "sync.py"
    )
    spec = importlib.util.spec_from_file_location("pending_test.sync", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ReplayClient:
    def __init__(self, state):
        self.state = deepcopy(state)
        self.server = deepcopy(state)
        self.transport = self
        self.lists = SimpleNamespace(
            user_email=None, user_locale="en", on_classify_grocery_item=None
        )
        self.calls = []
        self.fail_after_write = False
        self.fail_before_write = False

    async def refresh(self):
        self.state.shopping_lists["list-1"].CopyFrom(self.server.shopping_lists["list-1"])
        return self.state

    async def post_proto(self, endpoint, *, fields, response_type):
        if self.fail_before_write:
            self.fail_before_write = False
            raise TransportError("test offline")
        operations = fields["operations"].operations
        response = PB.PBEditOperationResponse()
        for operation in operations:
            handler = operation.metadata.handlerId
            self.calls.append(handler)
            items = self.server.shopping_lists["list-1"].items
            item = next((x for x in items if x.identifier == operation.listItemId), None)
            if handler == "add-shopping-list-item":
                items.add().CopyFrom(operation.listItem)
            elif handler == "remove-shopping-list-item":
                del items[next(i for i, x in enumerate(items) if x.identifier == operation.listItemId)]
            elif handler == "set-list-item-name":
                item.name = operation.updatedValue
            elif handler == "set-list-item-details":
                item.details = operation.updatedValue
            elif handler == "set-list-item-checked":
                item.checked = operation.updatedValue == "y"
            elif handler == "set-list-item-quantity-v2":
                item.quantityPb.CopyFrom(operation.listItem.quantityPb)
            elif handler == "set-list-item-package-size":
                item.packageSizePb.CopyFrom(operation.listItem.packageSizePb)
            elif handler == "update-list-item-category-assignment":
                item.CopyFrom(operation.listItem)
            elif handler == "add-list-item-store-id":
                item.storeIds.append(operation.updatedValue)
            elif handler == "remove-list-item-store-id":
                item.storeIds.remove(operation.updatedValue)
            else:
                raise AssertionError(handler)
            response.processedOperations.append(operation.metadata.operationId)
        if self.fail_after_write:
            self.fail_after_write = False
            raise TransportError("test timeout")
        return response


@pytest.mark.asyncio
async def test_replay_create_and_dependent_update(replay_module, pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    client = ReplayClient(make_state())
    await pending.async_enqueue(
        [
            ("create", "local-1", {"summary": "Bread", "description": "", "checked": False}, None),
            ("update", "local-1", {"description": "Sliced"}, None),
        ]
    )
    assert await replay_module.async_replay(client, pending) == (2, 0)
    assert pending.operations == []
    assert client.server.shopping_lists["list-1"].items[-1].details == "Sliced"
    assert client.calls == ["add-shopping-list-item", "set-list-item-details"]
    restored = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await restored.async_load()
    assert restored.operations == []
    assert restored.snapshot().shopping_lists["list-1"].items[-1].name == "Bread"


@pytest.mark.asyncio
async def test_item_fields_survive_restart_and_replay(replay_module, pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    client = ReplayClient(make_state())
    item = client.state.shopping_lists["list-1"].items[0]
    item.storeIds.append("old-store")
    client.server.shopping_lists["list-1"].items[0].CopyFrom(item)
    baseline = {
        "summary": "Milk", "description": "Whole", "checked": False,
        "wire": item.SerializeToString(deterministic=True).hex(),
    }
    values = {
        "quantity": {"amount": "2", "unit": "", "rawQuantity": ""},
        "package_size": {"size": "500", "unit": "ml", "packageType": "", "rawPackageSize": ""},
        "category_assignment": {"categoryGroupId": "group-1", "categoryId": "cat-1"},
        "store_ids": ["store-1"],
    }
    await pending.async_save_snapshot(client.state)
    await pending.async_enqueue([("update", "item-1", values, baseline)])
    restored = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await restored.async_load()
    assert restored.snapshot().list_stores["list-1"]["store-1"].name == "Shop"
    assert await replay_module.async_replay(client, restored) == (4, 0)
    item = client.server.shopping_lists["list-1"].items[0]
    assert item.quantityPb.amount == "2"
    assert item.packageSizePb.size == "500"
    assert item.categoryAssignments[0].categoryId == "cat-1"
    assert list(item.storeIds) == ["store-1"]
    assert restored.operations == []


@pytest.mark.asyncio
async def test_item_field_update_after_queued_creation(replay_module, pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    client = ReplayClient(make_state())
    await pending.async_enqueue([
        ("create", "local-1", {"summary": "Bread", "description": "", "checked": False}, None),
        ("update", "local-1", {"store_ids": ["store-1"]}, None),
    ])
    assert await replay_module.async_replay(client, pending) == (2, 0)
    assert list(client.server.shopping_lists["list-1"].items[-1].storeIds) == ["store-1"]


@pytest.mark.asyncio
async def test_uncertain_store_change_is_not_sent_again(replay_module, pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    client = ReplayClient(make_state())
    item = client.state.shopping_lists["list-1"].items[0]
    baseline = {
        "summary": "Milk", "description": "Whole", "checked": False,
        "wire": item.SerializeToString(deterministic=True).hex(),
    }
    await pending.async_enqueue([("update", "item-1", {"store_ids": ["store-1"]}, baseline)])
    client.fail_after_write = True
    with pytest.raises(TransportError):
        await replay_module.async_replay(client, pending)
    await client.refresh()
    assert await replay_module.async_replay(client, pending) == (1, 0)
    assert client.calls == ["add-list-item-store-id"]


@pytest.mark.asyncio
async def test_item_field_update_restores_deleted_item(replay_module, pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    client = ReplayClient(make_state())
    item = client.state.shopping_lists["list-1"].items[0]
    baseline = {
        "summary": "Milk", "description": "Whole", "checked": False,
        "wire": item.SerializeToString(deterministic=True).hex(),
    }
    value = {"size": "500", "unit": "ml", "packageType": "", "rawPackageSize": ""}
    await pending.async_enqueue([("update", "item-1", {"package_size": value}, baseline)])
    del client.server.shopping_lists["list-1"].items[0]
    await client.refresh()
    assert await replay_module.async_replay(client, pending) == (1, 0)
    assert client.server.shopping_lists["list-1"].items[0].packageSizePb.size == "500"


@pytest.mark.asyncio
async def test_paused_edit_survives_restart_and_replays_after_resume(replay_module, pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    client = ReplayClient(make_state())
    await pending.async_save_snapshot(client.state)
    await pending.async_set_test_pause(True)
    await pending.async_enqueue(
        [("create", "local-1", {"summary": "Bread", "description": "", "checked": False}, None)]
    )
    pending.close()
    restored = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await restored.async_load()
    assert restored.test_paused
    assert len(restored.operations) == 1
    assert client.calls == []
    await restored.async_set_test_pause(False)
    assert await replay_module.async_replay(client, restored) == (1, 0)
    assert client.server.shopping_lists["list-1"].items[-1].name == "Bread"
    restored.close()


@pytest.mark.asyncio
async def test_replay_ha_note_preserves_app_purchase_and_purchase_beats_delete(
    replay_module, pending_module
):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    client = ReplayClient(make_state())
    original = client.state.shopping_lists["list-1"].items[0]
    baseline = {
        "summary": "Milk", "description": "Whole", "checked": False,
        "wire": original.SerializeToString(deterministic=True).hex(),
    }
    await pending.async_enqueue(
        [("update", "item-1", {"description": "Oat"}, baseline),
         ("delete", "item-1", {}, baseline)]
    )
    server_item = client.server.shopping_lists["list-1"].items[0]
    server_item.details = "Soy"
    server_item.checked = True
    await client.refresh()
    assert await replay_module.async_replay(client, pending) == (1, 1)
    assert server_item.details == "Oat"
    assert server_item.checked
    assert pending.operations == []
    assert client.calls == ["set-list-item-details"]


@pytest.mark.asyncio
async def test_uncertain_create_is_reconciled_without_duplicate(replay_module, pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    client = ReplayClient(make_state())
    await pending.async_enqueue(
        [("create", "local-1", {"summary": "Bread", "description": "", "checked": False}, None)]
    )
    client.fail_after_write = True
    with pytest.raises(TransportError):
        await replay_module.async_replay(client, pending)
    assert pending.status(pending.operations[0]) == "uncertain"
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    await pending.async_load()
    await client.refresh()
    assert await replay_module.async_replay(client, pending) == (1, 0)
    assert client.calls == ["add-shopping-list-item"]
    assert pending.operations == []


@pytest.mark.asyncio
async def test_offline_failure_retries_after_reconnect(replay_module, pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    client = ReplayClient(make_state())
    await pending.async_enqueue(
        [("create", "local-1", {"summary": "Bread", "description": "", "checked": False}, None)]
    )
    client.fail_before_write = True
    with pytest.raises(TransportError):
        await replay_module.async_replay(client, pending)
    await client.refresh()
    assert await replay_module.async_replay(client, pending) == (1, 0)
    assert client.calls == ["add-shopping-list-item"]


@pytest.mark.asyncio
async def test_uncertain_create_reconciles_name_without_unchecking_purchase(
    replay_module, pending_module
):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    client = ReplayClient(make_state())
    await pending.async_enqueue(
        [("create", "local-1", {"summary": "Bread", "description": "", "checked": False}, None)]
    )
    client.fail_after_write = True
    with pytest.raises(TransportError):
        await replay_module.async_replay(client, pending)
    item = client.server.shopping_lists["list-1"].items[-1]
    item.name = "Toast"
    item.checked = True
    await client.refresh()
    assert await replay_module.async_replay(client, pending) == (1, 0)
    assert item.name == "Bread"
    assert item.checked
    assert client.calls == ["add-shopping-list-item", "set-list-item-name"]


@pytest.mark.asyncio
async def test_replay_does_not_send_expired_edits(replay_module, pending_module, monkeypatch):
    monkeypatch.setattr(pending_module, "time", lambda: 100.0)
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    client = ReplayClient(make_state())
    await pending.async_enqueue(
        [("create", "local-1", {"summary": "Bread", "description": "", "checked": False}, None)]
    )
    monkeypatch.setattr(pending_module, "time", lambda: 100.0 + pending_module.MAX_AGE)
    assert await replay_module.async_replay(client, pending) == (0, 0)
    assert pending.status(pending.operations[0]) == "expired"
    assert client.calls == []


@pytest.mark.asyncio
async def test_explicit_delete_of_previously_purchased_item_is_sent(replay_module, pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    state = make_state()
    item = state.shopping_lists["list-1"].items[0]
    item.checked = True
    baseline = {
        "summary": "Milk", "description": "Whole", "checked": True,
        "wire": item.SerializeToString(deterministic=True).hex(),
    }
    client = ReplayClient(state)
    await pending.async_enqueue([("delete", "item-1", {}, baseline)])
    assert await replay_module.async_replay(client, pending) == (1, 0)
    assert client.calls == ["remove-shopping-list-item"]
    assert not client.server.shopping_lists["list-1"].items


@pytest.mark.asyncio
async def test_ha_update_restores_item_deleted_in_app(replay_module, pending_module):
    pending = pending_module.PendingEdits(HASS, "entry-1", "user-1", "list-1")
    client = ReplayClient(make_state())
    item = client.state.shopping_lists["list-1"].items[0]
    item.quantityPb.rawQuantity = "2"
    baseline = {
        "summary": "Milk", "description": "Whole", "checked": False,
        "wire": item.SerializeToString(deterministic=True).hex(),
    }
    await pending.async_enqueue([("update", "item-1", {"summary": "Oat milk"}, baseline)])
    del client.server.shopping_lists["list-1"].items[0]
    await client.refresh()
    assert await replay_module.async_replay(client, pending) == (1, 0)
    restored = client.server.shopping_lists["list-1"].items[0]
    assert restored.identifier == "item-1"
    assert restored.name == "Oat milk"
    assert restored.quantityPb.rawQuantity == "2"
