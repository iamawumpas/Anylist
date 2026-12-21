"""Persistent queue for shopping-list edit intentions."""

import asyncio
from copy import deepcopy
from math import isfinite
from time import time
from typing import Any
from uuid import uuid4

from aioanylist.proto import PBListCategory, PBStore, ShoppingList
from aioanylist.state import AnyListState
from google.protobuf.json_format import MessageToDict, ParseDict
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
import voluptuous as vol

from .const import DOMAIN

MAX_AGE = 7 * 24 * 60 * 60
TEST_PAUSE_DURATION = 10 * 60
_ITEM_FIELDS = {
    vol.Required("summary"): str,
    vol.Required("description"): str,
    vol.Required("checked"): bool,
    vol.Optional("wire"): str,
}
_ITEM_VALUES = vol.Schema(
    {
        vol.Optional("summary"): vol.All(str, vol.Length(min=1)),
        vol.Optional("description"): str,
        vol.Optional("checked"): bool,
        vol.Optional("quantity"): {
            vol.Required("amount"): str,
            vol.Required("unit"): str,
            vol.Required("rawQuantity"): str,
        },
        vol.Optional("package_size"): {
            vol.Required("size"): str,
            vol.Required("unit"): str,
            vol.Required("packageType"): str,
            vol.Required("rawPackageSize"): str,
        },
        vol.Optional("category_assignment"): {
            vol.Required("categoryGroupId"): vol.All(str, vol.Length(min=1)),
            vol.Required("categoryId"): vol.All(str, vol.Length(min=1)),
        },
        vol.Optional("store_ids"): [vol.All(str, vol.Length(min=1))],
    }
)


def _validate_operation(operation: dict[str, Any]) -> dict[str, Any]:
    values = _ITEM_VALUES(operation["values"])
    kind = operation["kind"]
    if kind == "create":
        if set(values) != {"summary", "description", "checked"} or operation["baseline"] is not None:
            raise vol.Invalid("Invalid pending creation")
    elif kind == "update" and not values:
        raise vol.Invalid("Invalid pending update")
    elif kind == "delete" and values:
        raise vol.Invalid("Invalid pending deletion")
    if kind == "delete" and operation["baseline"] is not None:
        if "wire" not in operation["baseline"]:
            raise vol.Invalid("Pending deletion is missing its item baseline")
    if not isfinite(operation["created_at"]):
        raise vol.Invalid("Invalid pending edit timestamp")
    operation["values"] = values
    return operation


_OPERATION_SCHEMA = vol.Schema(
    vol.All(
        {
            vol.Required("id"): vol.All(str, vol.Length(min=1)),
            vol.Required("kind"): vol.In(("create", "update", "delete")),
            vol.Required("item_id"): vol.All(str, vol.Length(min=1)),
            vol.Required("values"): dict,
            vol.Required("baseline"): vol.Any(None, _ITEM_FIELDS),
            vol.Required("created_at"): vol.All(vol.Coerce(float), vol.Range(min=0)),
            vol.Optional("attempted", default=False): bool,
        },
        _validate_operation,
    )
)


def _validate_operations(operations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ids = set()
    created = set()
    for operation in operations:
        if operation["id"] in ids:
            raise vol.Invalid("Duplicate pending edit ID")
        ids.add(operation["id"])
        if operation["kind"] == "create":
            if operation["item_id"] in created:
                raise vol.Invalid("Duplicate pending item ID")
            created.add(operation["item_id"])
        elif operation["baseline"] is None and operation["item_id"] not in created:
            raise vol.Invalid("Pending item creation is missing")
    return operations


def _finite_timestamp(value: float) -> float:
    if not isfinite(value):
        raise vol.Invalid("Invalid test pause timestamp")
    return value


_STORAGE_SCHEMA = vol.Schema(
    {
        vol.Required("user_id"): str,
        vol.Required("list_id"): str,
        vol.Optional("sync_version", default=0): vol.In((0, 1)),
        vol.Optional("test_pause_until", default=0.0): vol.All(
            vol.Coerce(float), vol.Range(min=0), _finite_timestamp
        ),
        vol.Required("snapshot"): vol.Any(
            None,
            {
                vol.Required("list"): dict,
                vol.Required("categories"): [dict],
                vol.Optional("stores", default=[]): [dict],
            },
        ),
        vol.Required("operations"): vol.All([_OPERATION_SCHEMA], _validate_operations),
    }
)


class PendingEdits:
    """Persist intentions and a last successful list snapshot without sending writes."""

    def __init__(self, hass, entry_id: str, user_id: str, list_id: str) -> None:
        self._hass = hass
        self.user_id = user_id
        self.list_id = list_id
        key = f"{DOMAIN}_{entry_id}"
        self._store = Store(hass, 1, key, private=True, atomic_writes=True)
        self._verification_store = Store(hass, 1, key, private=True, atomic_writes=True)
        self._lock = asyncio.Lock()
        self.network_lock = asyncio.Lock()
        self._data: dict[str, Any] = {
            "user_id": user_id,
            "list_id": list_id,
            "sync_version": 1,
            "test_pause_until": 0.0,
            "snapshot": None,
            "operations": [],
        }
        self._listener = None
        self._expiry_handle: asyncio.TimerHandle | None = None
        self._pause_handle: asyncio.TimerHandle | None = None
        self._write_uncertain = False
        self._sync_request = None
        self._inflight: set[str] = set()

    async def async_load(self) -> None:
        raw = await self._store.async_load()
        if raw is not None:
            try:
                data = _STORAGE_SCHEMA(raw)
            except vol.Invalid as err:
                raise HomeAssistantError("Stored AnyList edits are invalid") from err
            if data["user_id"] != self.user_id or data["list_id"] != self.list_id:
                raise HomeAssistantError("Stored AnyList edits belong to a different list")
            if data["sync_version"] == 0:
                data["operations"] = []
                data["sync_version"] = 1
                await self._save(data)
            self._data = data

    def snapshot(self) -> AnyListState | None:
        snapshot = self._data["snapshot"]
        if snapshot is None:
            return None
        shopping_list = ParseDict(snapshot["list"], ShoppingList())
        if str(shopping_list.identifier) != self.list_id:
            raise HomeAssistantError("Stored AnyList snapshot belongs to a different list")
        categories = [ParseDict(data, PBListCategory()) for data in snapshot["categories"]]
        state = AnyListState(user_id=self.user_id)
        state.shopping_lists[self.list_id] = shopping_list
        state.list_categories[self.list_id] = {
            str(category.identifier): category for category in categories
        }
        stores = [ParseDict(data, PBStore()) for data in snapshot["stores"]]
        state.list_stores[self.list_id] = {str(store.identifier): store for store in stores}
        return state

    async def async_save_snapshot(self, state: AnyListState) -> None:
        snapshot = self._snapshot_data(state)
        async with self._lock:
            data = deepcopy(self._data)
            data["snapshot"] = snapshot
            await self._save(data)
            self._data = data

    def _snapshot_data(self, state: AnyListState) -> dict[str, Any] | None:
        shopping_list = state.shopping_lists.get(self.list_id)
        snapshot = None
        if shopping_list is not None:
            snapshot = {
                "list": MessageToDict(shopping_list, preserving_proto_field_name=True),
                "categories": [
                    MessageToDict(category, preserving_proto_field_name=True)
                    for category in state.list_categories.get(self.list_id, {}).values()
                ],
                "stores": [
                    MessageToDict(store, preserving_proto_field_name=True)
                    for store in state.list_stores.get(self.list_id, {}).values()
                ],
            }
        return snapshot

    @property
    def operations(self) -> list[dict[str, Any]]:
        return deepcopy(self._data["operations"])

    async def async_enqueue(
        self, changes: list[tuple[str, str, dict[str, Any], dict[str, Any] | None]]
    ) -> None:
        async with self._lock:
            data = deepcopy(self._data)
            for kind, item_id, values, baseline in changes:
                value_sets = (
                    [{key: value} for key, value in values.items()]
                    if kind == "update" and values
                    else [values]
                )
                for item_values in value_sets:
                    operation = _OPERATION_SCHEMA(
                        {
                            "id": uuid4().hex,
                            "kind": kind,
                            "item_id": item_id,
                            "values": item_values,
                            "baseline": baseline,
                            "created_at": time(),
                        }
                    )
                    data["operations"].append(operation)
            _validate_operations(data["operations"])
            await self._save(data)
            self._data = data
        self._changed()
        if self._sync_request is not None:
            self._sync_request()

    def set_sync_request(self, callback) -> None:
        self._sync_request = callback
        self._schedule_pause_expiry()

    @property
    def test_paused(self) -> bool:
        return time() < self._data["test_pause_until"]

    async def async_set_test_pause(self, paused: bool) -> None:
        try:
            async with self._lock:
                data = deepcopy(self._data)
                data["test_pause_until"] = time() + TEST_PAUSE_DURATION if paused else 0.0
                await self._save(data)
                self._data = data
        finally:
            self._schedule_pause_expiry()
            self._changed()
            if self._sync_request is not None:
                self._sync_request()

    def _schedule_pause_expiry(self) -> None:
        if self._pause_handle is not None:
            self._pause_handle.cancel()
            self._pause_handle = None
        remaining = self._data["test_pause_until"] - time()
        if self._sync_request is not None and remaining > 0:
            self._pause_handle = asyncio.get_running_loop().call_later(
                remaining, self._test_pause_expired
            )

    def _test_pause_expired(self) -> None:
        self._pause_handle = None
        if self.test_paused:
            self._schedule_pause_expiry()
            return
        self._changed()
        if self._sync_request is not None:
            self._sync_request()

    async def async_mark_attempted(self, operation_id: str) -> bool:
        async with self._lock:
            data = deepcopy(self._data)
            operation = next(
                (op for op in data["operations"] if op["id"] == operation_id), None
            )
            if operation is None:
                return False
            operation["attempted"] = True
            await self._save(data)
            self._data = data
            self._inflight.add(operation_id)
        self._changed()
        return True

    def finish_attempt(self, operation_id: str) -> None:
        self._inflight.discard(operation_id)

    async def async_complete(self, operation_id: str, state: AnyListState) -> None:
        async with self._lock:
            data = deepcopy(self._data)
            operations = data["operations"]
            operation = next((op for op in operations if op["id"] == operation_id), None)
            if operation is None:
                raise HomeAssistantError("Pending edit changed while syncing")
            if operation["kind"] == "create":
                shopping_list = state.shopping_lists.get(self.list_id)
                item = next(
                    (item for item in shopping_list.items
                     if str(item.identifier) == operation["item_id"]),
                    None,
                ) if shopping_list is not None else None
                if item is None:
                    raise HomeAssistantError("Created item is not present in the refreshed list")
                baseline = {
                    "summary": str(item.name),
                    "description": str(item.details),
                    "checked": bool(item.checked),
                    "wire": item.SerializeToString(deterministic=True).hex(),
                }
                for later in operations[operations.index(operation) + 1:]:
                    if later["item_id"] == operation["item_id"] and later["baseline"] is None:
                        later["baseline"] = deepcopy(baseline)
            elif operation["kind"] == "update" and "checked" in operation["values"]:
                for later in operations[operations.index(operation) + 1:]:
                    if (later["item_id"] == operation["item_id"]
                            and later["baseline"] is not None):
                        later["baseline"]["checked"] = operation["values"]["checked"]
            operations.remove(operation)
            _validate_operations(operations)
            data["snapshot"] = self._snapshot_data(state)
            await self._save(data)
            self._data = data
        self._changed()

    async def async_discard(self, operation_id: str) -> None:
        async with self._lock:
            data = deepcopy(self._data)
            operations = data["operations"]
            index = next(
                (index for index, operation in enumerate(operations) if operation["id"] == operation_id),
                None,
            )
            if index is None:
                raise HomeAssistantError("Pending edit not found")
            if operation_id in self._inflight:
                raise HomeAssistantError("This edit is currently syncing")
            if any(
                operation["item_id"] == operations[index]["item_id"]
                for operation in operations[index + 1 :]
            ):
                raise HomeAssistantError("Discard later edits to this item first")
            del operations[index]
            _validate_operations(operations)
            await self._save(data)
            self._data = data
        self._changed()

    async def async_remove(self) -> None:
        await self._store.async_remove()

    async def _save(self, data: dict[str, Any]) -> None:
        if self._hass.is_stopping:
            raise HomeAssistantError("Home Assistant is stopping; the edit was not saved")
        if self._write_uncertain:
            raise HomeAssistantError("AnyList storage is uncertain; reload the integration")

        task = asyncio.create_task(self._save_verified(data))
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
            except Exception:
                break
        try:
            task.result()
        except BaseException:
            self._write_uncertain = True
            raise
        if cancelled:
            self._data = data
            self._changed()
            raise asyncio.CancelledError

    async def _save_verified(self, data: dict[str, Any]) -> None:
        if self._hass.is_stopping:
            raise HomeAssistantError("Home Assistant is stopping; the edit was not saved")
        await self._store.async_save(data)
        if await self._verification_store.async_load() != data:
            raise HomeAssistantError("Unable to verify that AnyList data was saved")

    def status(self, operation: dict[str, Any]) -> str:
        if time() >= operation["created_at"] + MAX_AGE:
            return "expired"
        return "uncertain" if operation.get("attempted") else "held"

    def set_listener(self, listener) -> None:
        self._listener = listener
        self._schedule_expiry()

    def close(self) -> None:
        self._listener = None
        self._sync_request = None
        if self._expiry_handle is not None:
            self._expiry_handle.cancel()
            self._expiry_handle = None
        if self._pause_handle is not None:
            self._pause_handle.cancel()
            self._pause_handle = None

    def _changed(self) -> None:
        self._schedule_expiry()
        if self._listener is not None:
            self._listener()

    def _schedule_expiry(self) -> None:
        if self._expiry_handle is not None:
            self._expiry_handle.cancel()
            self._expiry_handle = None
        if self._listener is None:
            return
        now = time()
        deadlines = [
            operation["created_at"] + MAX_AGE
            for operation in self._data["operations"]
            if operation["created_at"] + MAX_AGE > now
        ]
        if deadlines:
            self._expiry_handle = asyncio.get_running_loop().call_later(
                max(0, min(deadlines) - now), self._changed
            )
