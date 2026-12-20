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

## Held edits and offline use

Add, rename, check, uncheck, edit notes, and remove items using Home Assistant's
to-do actions. These edits are **held locally and are not sent to AnyList**,
even when connected. A persistent notification reports held edits and a
synchronization outage. There is no automatic replay until a safe conditional
write is established.

The displayed to-do list previews held edits. The `shopping_items` attribute
shows the last retrieved AnyList state instead. `pending_edits` lists the edit
IDs, intended values and statuses; it is excluded from recorder history but is
visible to users who can access the entity. An edit whose target changed in
AnyList is marked `conflict` and omitted from the preview. Conflicted edits
remain available for review rather than being sent.

Edits older than seven days are marked `expired` and retained until discarded;
they are never sent. An administrator can discard a held, conflicted or expired
edit with:

```yaml
action: anylist_shopping.discard_pending_edit
data:
  entity_id: todo.test
  operation_id: "replace-with-id-from-pending_edits"
```

For multiple held edits to the same item, discard the newest one first.

Edits are stored in Home Assistant's private storage and survive restarts.
The last successfully retrieved list and categories are also stored so the
entity can start offline after at least one successful connection. While
disconnected, the cached list may be stale. Authentication failures still
require reauthentication. If a storage write cannot be verified, further
edits are blocked; reload the integration to recover its saved state.
Creating lists, item quantities and category changes
are not supported by these to-do actions. Removing the integration entry deletes
its cached list and held edits.

## Proof-of-concept findings

The temporary proof-of-concept actions have been removed. Earlier live tests
showed category creation, item assignment, and category reordering reflected
in AnyList. Two tested lists used different category groups and retained
independent orders.

After release 0.1.9, a captured category assignment replaced a newer AnyList
assignment. After release 0.1.10, a captured note replaced a newer AnyList
note despite carrying the previous note value. These individual observations
do not establish general conflict behavior, atomicity or retry safety.
