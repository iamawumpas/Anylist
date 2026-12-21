# Anylist Shopping Integration

## Manual setup

1. Back up Home Assistant before changing your installation.
2. Download the latest release source archive and copy
   `custom_components/anylist_shopping/` into Home Assistant's
   `config/custom_components/anylist_shopping/`.
3. Restart Home Assistant and add **Anylist Shopping** under **Settings >
   Devices & services**.
4. As an administrator, enter your AnyList account credentials and select an
   existing shopping list. The password is not stored; the integration stores
   session tokens in the Home Assistant configuration entry.

The integration exposes the selected list as a Home Assistant to-do entity.
Its `shopping_items` and `categories` attributes contain the last retrieved
AnyList data; they are excluded from recorder history but visible to users who
can access the entity.

## Shopping edits and offline use

Add, rename, check, uncheck, edit notes, and remove items using Home Assistant's
to-do actions. Edits are queued locally and sent to AnyList when connected.
If disconnected, the integration retries after reconnecting for up to seven
days. Persistent notifications report synchronization, retained purchases,
pending edits and connection outages.

The displayed to-do list previews queued edits. The `shopping_items` attribute
shows the last retrieved AnyList state. `pending_edits` lists edit IDs, intended
values and statuses; it is excluded from recorder history but visible to users
who can access the entity. Uncertain writes are checked against the refreshed
list before retrying. A timed-out request can still be applied later, so retries
may cause duplicate items or overwrite a concurrent change.

HA content edits take priority over competing AnyList content edits. When the
shopper marks an item purchased while an HA deletion is pending, the purchase
is kept and the deletion is discarded. These rules are best effort: simultaneous
changes can race and overwrite each other, including purchase versus deletion.

Edits older than seven days are marked `expired` and retained until discarded;
they are not automatically sent. An administrator can discard a queued or expired
edit with:

```yaml
action: anylist_shopping.discard_pending_edit
data:
  entity_id: todo.test
  operation_id: "replace-with-id-from-pending_edits"
```

For multiple queued edits to the same item, discard the newest one first. An
edit cannot be discarded while its request is in flight.

On upgrading from 0.2.0, edits held under the previous no-send policy are
discarded rather than unexpectedly sent. The cached list is retained.

Edits are stored in Home Assistant's private storage and survive restarts.
The last successfully retrieved list and categories are also stored so the
entity can start offline after at least one successful connection. While
disconnected, the cached list may be stale. Authentication failures still
require reauthentication. If a storage write cannot be verified, further
edits are blocked; reload the integration to recover its saved state.
Creating lists, item quantities and category changes are not supported by
standard to-do actions. Removing the integration entry deletes its cached list
and held edits.

### Additional item fields

The `anylist_shopping.update_item_fields` action queues item quantity,
package size, category assignment and store assignments. Use an item ID from
`shopping_items` (or from a newly created to-do item), a category ID from
`categories`, and store IDs from `stores` on the selected entity:

```yaml
action: anylist_shopping.update_item_fields
target:
  entity_id: todo.test
data:
  item_id: replace-with-item-id
  quantity:
    amount: "2"
    unit: ""
    rawQuantity: ""
  package_size:
    size: "500"
    unit: ml
    packageType: ""
    rawPackageSize: ""
  category_id: replace-with-category-id
  store_ids:
    - replace-with-store-id
```

Supply only the fields to change. Missing components of a supplied quantity
or package size default to empty strings; sending an empty object clears that
field. `store_ids` replaces the item's store assignments; an empty list removes
them all. Categories and stores must already exist for the selected list.
The existing `shopping_items` attribute shows server state, so queued field
changes are visible in `pending_edits` until synchronization succeeds.
Category assignment sends a complete item, so simultaneous changes can race.

## Temporary offline test mode

An administrator can simulate an AnyList outage for one selected integration
entry without disconnecting Home Assistant or changing its firewall. The pause
lasts up to ten minutes, survives a restart and does not affect other entries.
The entity's `connection_status` shows `paused`; queued edits remain local.
The pause waits for any ongoing synchronization to finish before it starts.
Other AnyList devices and integration entries can still change the same list.

Use **Developer Tools > Actions** in YAML mode, replacing the entity ID:

```yaml
action: anylist_shopping.pause_test_sync
data:
  entity_id: todo.test
```

End the pause early with:

```yaml
action: anylist_shopping.resume_test_sync
data:
  entity_id: todo.test
```

On resume or expiry the integration refreshes and replays eligible queued edits.
If Home Assistant restarts while paused, it starts from the cached list and
resumes at the original deadline. This mode tests queueing and replay; it does
not reproduce all real network failures. These actions are temporary.

## Proof-of-concept findings

The temporary proof-of-concept actions have been removed. Earlier live tests
showed category creation, item assignment, and category reordering reflected
in AnyList. Two tested lists used different category groups and retained
independent orders.

After release 0.1.9, a captured category assignment replaced a newer AnyList
assignment. After release 0.1.10, a captured note replaced a newer AnyList
note despite carrying the previous note value. These individual observations
do not establish general conflict behavior, atomicity or retry safety.
