"""Serialize access to an AnyList client and its optimistic operation queues."""
import asyncio

from aioanylist import AnyListClient
from aioanylist.identifiers import uuid4_hex
from aioanylist.item_semantics import quantity_to_deprecated_string
from aioanylist.parsing import parse_quantity_and_package_size
from aioanylist.proto import PB
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_get_clientsession


class AnyListManager:
    def __init__(self, hass, entry):
        self.hass = hass
        self.entry = entry
        self.client = None
        self.lock = asyncio.Lock()
        self.closed = False

    async def connect(self):
        client = AnyListClient(async_get_clientsession(self.hass))
        try:
            await client.sign_in(self.entry.data[CONF_EMAIL], self.entry.data[CONF_PASSWORD])
            await client.load()
        except BaseException:
            await client.clear_session()
            await client.close()
            raise
        self.client = client

    async def _discard(self):
        client, self.client = self.client, None
        if client:
            # Never flush operations whose acknowledgement failed.
            await client.clear_session()
            await client.close()

    async def close(self):
        async with self.lock:
            self.closed = True
            await self._discard()

    async def execute(self, action, data):
        async with self.lock:
            if self.closed:
                raise ValueError("Integration is unloaded")
            if self.client is None:
                await self.connect()
            if action == "read":
                await self.client.refresh()
                return self.snapshot()
            try:
                await self.mutate(action, data)
            except asyncio.CancelledError:
                await self._discard()
                raise
            except Exception:
                # Incremental refresh is insufficient: pending queues block it. Rebuild the
                # session to discard optimistic state and perform a fresh full server load.
                await self._discard()
                try:
                    await self.connect()
                except Exception:
                    pass
                raise
            return self.snapshot()

    def snapshot(self):
        client = self.client
        service = client.lists
        result = []
        for lst in service.all():
            lid = str(lst.identifier)
            group = service._selected_category_group(lid)
            cats = []
            if group:
                cats = sorted(
                    (c for c in client.state.list_categories.get(lid, {}).values()
                     if c.categoryGroupId == group.identifier),
                    key=lambda c: (c.sortIndex, c.name.casefold(), c.identifier),
                )
            items = []
            for item in lst.items:
                category_id = service.category_id_for_group(lid, item, group.identifier) if group else ""
                if group and not category_id:
                    category_id = group.defaultCategoryId
                quantity = item.quantityPb if item.HasField("quantityPb") else None
                text = (quantity.rawQuantity or " ".join(filter(None, (quantity.amount, quantity.unit)))) if quantity else item.deprecatedQuantity
                items.append({"id": item.identifier, "name": item.name, "quantity": text,
                              "checked": item.checked, "category_id": category_id})
            result.append({"id": lid, "name": lst.name, "group_id": group.identifier if group else "",
                           "categories": [{"id": c.identifier, "name": c.name} for c in cats],
                           "items": items})
        return {"lists": sorted(result, key=lambda x: x["name"].casefold())}

    async def mutate(self, action, data):
        client = self.client
        service = client.lists
        lid = data.get("list_id", "")
        item_id = data.get("item_id", "")
        if action == "list_create":
            await service.create(required_name(data))
            return
        lst = service.get(lid)
        if not lst:
            raise ValueError("List not found")
        if action == "list_rename":
            await service.rename(lid, required_name(data))
        elif action == "list_delete":
            parent = next((f for f in client.state.list_folders.values()
                           if any(i.identifier == lid and i.itemType == 0 for i in f.items)), None)
            if not parent:
                raise ValueError("List folder not found")
            await client.folders.delete_list(lid, parent.identifier)
        elif action in ("category_create", "category_rename", "category_reorder", "item_create", "item_update"):
            group = service._selected_category_group(lid)
            categories = {c.identifier: c for c in client.state.list_categories.get(lid, {}).values()
                          if group and c.categoryGroupId == group.identifier}
            if not group:
                raise ValueError("This list has no category group")
            cid = data.get("category_id", "")
            if action == "category_create":
                category = PB.PBListCategory(identifier=uuid4_hex(), listId=lid,
                    categoryGroupId=group.identifier, name=required_name(data),
                    sortIndex=max((c.sortIndex for c in categories.values()), default=-1) + 1)
                await service.save_list_category(category)
            elif action == "category_rename":
                if cid not in categories:
                    raise ValueError("Category not found")
                await service.rename_list_category(categories[cid], required_name(data))
            elif action == "category_reorder":
                ids = data.get("category_ids", [])
                if len(ids) != len(categories) or set(ids) != set(categories):
                    raise ValueError("Category order is stale; refresh and try again")
                await service.set_sorted_category_ids(group, ids)
            elif action == "item_create":
                if cid and cid not in categories:
                    raise ValueError("Category not found")
                item = await service.prepare_item_for_add(lid, required_name(data))
                quantity = make_quantity(data.get("quantity", ""))
                item.quantityPb.CopyFrom(quantity)
                item.deprecatedQuantity = quantity_to_deprecated_string(quantity)
                if cid:
                    service.apply_category_to_prepared_item(lid, item, categories[cid])
                await service.add_prepared_item(lid, item)
            else:
                if not service.item(lid, item_id):
                    raise ValueError("Item not found")
                if cid and cid not in categories:
                    raise ValueError("Category not found")
                name = required_name(data)
                quantity = make_quantity(data.get("quantity", ""))
                await service.rename_item(lid, item_id, name)
                await service.set_quantity(lid, item_id, quantity)
                if cid:
                    await service.assign_category(lid, item_id, PB.PBListItemCategoryAssignment(
                        categoryGroupId=group.identifier, categoryId=cid))
        elif action == "item_delete":
            await service.remove_item(lid, item_id)
        elif action == "item_check":
            if "checked" not in data:
                raise ValueError("Checked state required")
            await service.set_checked(lid, item_id, data["checked"])
        else:
            raise ValueError("Unknown action")


def required_name(data):
    name = data.get("name", "").strip()
    if not name:
        raise ValueError("Name is required")
    return name


def make_quantity(text):
    text = text.strip()
    parsed = parse_quantity_and_package_size(text)
    if parsed and parsed.HasField("quantityPb"):
        quantity = parsed.quantityPb
        # This card edits quantity only, not the separate package-size field.
        quantity.rawQuantity = text
        return quantity
    return PB.PBItemQuantity(rawQuantity=text)
