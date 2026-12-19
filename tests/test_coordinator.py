"""Offline adapter tests with an in-memory SDK stand-in."""
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch


class Message:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)

    def CopyFrom(self, other):
        self.__dict__.update(other.__dict__)

    def HasField(self, name):
        return hasattr(self, name)


sdk = types.ModuleType("aioanylist")
sdk.AnyListClient = object
identifiers = types.ModuleType("aioanylist.identifiers")
identifiers.uuid4_hex = lambda: "new-id"
semantics = types.ModuleType("aioanylist.item_semantics")
semantics.quantity_to_deprecated_string = lambda q: q.rawQuantity
parsing = types.ModuleType("aioanylist.parsing")
parsing.parse_quantity_and_package_size = lambda text: None
proto = types.ModuleType("aioanylist.proto")
proto.PB = types.SimpleNamespace(PBListCategory=Message, PBItemQuantity=Message, PBListItemCategoryAssignment=Message)
ha = types.ModuleType("homeassistant")
ha_const = types.ModuleType("homeassistant.const")
ha_const.CONF_EMAIL, ha_const.CONF_PASSWORD = "email", "password"
helpers = types.ModuleType("homeassistant.helpers")
aio = types.ModuleType("homeassistant.helpers.aiohttp_client")
aio.async_get_clientsession = lambda hass: None
spec = importlib.util.spec_from_file_location("anylist_coordinator", Path(__file__).parents[1] / "custom_components/anylist/coordinator.py")
adapter = importlib.util.module_from_spec(spec)
modules = {module.__name__: module for module in (sdk, identifiers, semantics, parsing, proto, ha, ha_const, helpers, aio)}
with patch.dict(sys.modules, modules):
    spec.loader.exec_module(adapter)


class CoordinatorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = adapter.AnyListManager(None, Message(data={}))
        self.group = Message(identifier="group", defaultCategoryId="a")
        self.categories = {
            "a": Message(identifier="a", categoryGroupId="group", sortIndex=0, name="A"),
            "b": Message(identifier="b", categoryGroupId="group", sortIndex=1, name="B"),
        }
        self.service = types.SimpleNamespace(
            get=lambda lid: Message(identifier=lid),
            _selected_category_group=lambda lid: self.group,
            set_sorted_category_ids=AsyncMock(), save_list_category=AsyncMock(),
        )
        self.client = types.SimpleNamespace(lists=self.service,
            state=Message(list_categories={"list": self.categories}))
        self.manager.client = self.client

    async def test_order_must_be_complete_and_unique(self):
        with self.assertRaises(ValueError):
            await self.manager.mutate("category_reorder", {"list_id": "list", "category_ids": ["a", "a"]})
        self.service.set_sorted_category_ids.assert_not_awaited()
        await self.manager.mutate("category_reorder", {"list_id": "list", "category_ids": ["b", "a"]})
        self.service.set_sorted_category_ids.assert_awaited_once_with(self.group, ["b", "a"])

    async def test_category_creation_targets_selected_group(self):
        await self.manager.mutate("category_create", {"list_id": "list", "name": " Pantry "})
        category = self.service.save_list_category.await_args.args[0]
        self.assertEqual((category.name, category.listId, category.categoryGroupId, category.sortIndex), ("Pantry", "list", "group", 2))

    async def test_item_update_without_category_preserves_assignment(self):
        self.service.item = lambda lid, item_id: Message(identifier=item_id)
        self.service.rename_item = AsyncMock()
        self.service.set_quantity = AsyncMock()
        self.service.assign_category = AsyncMock()
        await self.manager.mutate("item_update", {
            "list_id": "list", "item_id": "item", "name": "Milk", "quantity": "3",
        })
        self.service.rename_item.assert_awaited_once_with("list", "item", "Milk")
        self.assertEqual(self.service.set_quantity.await_args.args[2].rawQuantity, "3")
        self.service.assign_category.assert_not_awaited()

    async def test_failed_optimistic_write_discards_and_reloads(self):
        self.manager.mutate = AsyncMock(side_effect=RuntimeError("failure"))
        self.manager._discard = AsyncMock()
        self.manager.connect = AsyncMock()
        with self.assertRaises(RuntimeError):
            await self.manager.execute("item_delete", {})
        self.manager._discard.assert_awaited_once()
        self.manager.connect.assert_awaited_once()

    async def test_failed_recovery_does_not_hide_original_error(self):
        self.manager.mutate = AsyncMock(side_effect=RuntimeError("write"))
        self.manager._discard = AsyncMock()
        self.manager.connect = AsyncMock(side_effect=RuntimeError("reconnect"))
        with self.assertRaisesRegex(RuntimeError, "write"):
            await self.manager.execute("item_delete", {})

    async def test_unloaded_manager_rejects_work(self):
        self.manager.closed = True
        with self.assertRaises(ValueError):
            await self.manager.execute("read", {})

    def test_quantity_preserves_free_text_and_can_be_cleared(self):
        self.assertEqual(adapter.make_quantity("  2 bags ").rawQuantity, "2 bags")
        self.assertEqual(adapter.make_quantity(" ").rawQuantity, "")


if __name__ == "__main__":
    unittest.main()
