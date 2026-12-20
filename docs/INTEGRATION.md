# Anylist Shopping Integration

The custom integration scaffold is in `custom_components/anylist_shopping/`.

## Manual setup

To install version 0.1.10 manually:

1. Back up Home Assistant before changing your production installation.
2. Download the 0.1.10 source archive from the GitHub release. Copy
   `custom_components/anylist_shopping/` from the archive into Home Assistant's
   `config/custom_components/anylist_shopping/`.
3. Restart Home Assistant and add **Anylist Shopping** under **Settings >
   Devices & services**.
4. As an administrator, enter your AnyList account credentials and select an
   existing shopping list. The password is not stored; the integration stores
   session tokens in the Home Assistant configuration entry.

The integration creates one read-only `todo` entity for the selected list. Its
state is the number of unchecked items. Use Home Assistant's to-do list view to
inspect items; the entity's `shopping_items` and `categories` attributes expose
the additional data received from AnyList. These attributes are excluded from
recorder history, but remain visible to users who can access the entity.

AnyList is polled every 60 seconds. A missing list or connectivity failure
causes the entity to become unavailable. Authentication failures require
reauthentication. The integration uses AnyList's unofficial API and needs
internet access.

Creating lists, general item editing, and offline writes are not yet implemented.

## Category proof of concept

Version 0.1.10 includes temporary `anylist_shopping.move_test_category`,
`anylist_shopping.create_test_category`, and
`anylist_shopping.assign_test_item_category` actions. They only accept
administrator requests for a configured AnyList list named exactly `Test`.
The move action changes one category within its category group. The create
action adds a named category to the selected category group.
Other people sharing the list will see successful changes.

If updating manually, back up Home Assistant, copy the entire
`custom_components/anylist_shopping/` folder from the 0.1.10 release over the
installed integration, and restart Home Assistant.

Use Developer Tools > Template to generate the current order. Replace the
entity and group ID with values from the entity's `categories` attribute:

```jinja
{% for category in state_attr('todo.test', 'categories')
   | selectattr('group_id', 'eq', 'replace-with-group-id')
   | sort(attribute='sort_index') %}
    - "{{ category.id }}"
{% endfor %}
```

In Developer Tools > Actions, select YAML mode, replace the entity and IDs
below, and paste the template output under `expected_order`. Position 1 is the
first position.

```yaml
action: anylist_shopping.move_test_category
data:
  entity_id: todo.test
  group_id: "replace-with-group-id"
  category_id: "replace-with-category-id"
  position: 2
  expected_order:
    - "first-category-id"
    - "second-category-id"
    # Include every category ID in the group, in its current order.
```

The action refreshes before writing and rejects an out-of-date expected order.
It then checks the server readback. Avoid simultaneous edits: AnyList does not
provide an atomic compare-and-swap here, so a change between the check and write
can still be overwritten. No offline queue or automatic retry is provided.
After a failure or timeout, the result may be uncertain: check the app before
retrying. A successful action still needs visual confirmation in the app.

To test custom category creation, use Developer Tools > Actions with a category
group ID and a name:

```yaml
action: anylist_shopping.create_test_category
data:
  entity_id: todo.test
  group_id: "replace-with-group-id"
  name: "Frozen"
```

The action refreshes AnyList first, rejects blank or duplicate names and invalid
groups, then checks the server readback for the generated category ID. After
release 0.1.4, two created categories were verified in AnyList and retained
their IDs following a Home Assistant restart. A timeout or missing
acknowledgement may leave an uncertain result; check AnyList before retrying.

### Item category assignment

The temporary `anylist_shopping.assign_test_item_category` action moves an
existing item that has one explicit assignment in the selected group. It is
restricted to administrators and the list named exactly `Test`. After release
0.1.5, a Home Assistant-to-AnyList category assignment was verified live.

Find the item ID and current category ID in the entity's `shopping_items`
attribute, and the destination category and group IDs in `categories`. Replace
all placeholders below:

```yaml
action: anylist_shopping.assign_test_item_category
data:
  entity_id: todo.test
  item_id: "replace-with-item-id"
  group_id: "replace-with-group-id"
  expected_category_id: "replace-with-current-category-id"
  category_id: "replace-with-destination-category-id"
```

The action refreshes before writing, rejects a changed assignment, and checks
the server readback. It sends the entire item, not just its category. Avoid
simultaneous edits: the refresh and write are not atomic, so concurrent item
changes can be overwritten. There is no offline queue or automatic retry.
After a failure, timeout, or unconfirmed readback, check AnyList before retrying.

### Controlled item conflict test

The temporary `prepare_test_conflict` and `submit_test_conflict` actions
intentionally submit an item captured before an AnyList edit. **The test may
overwrite the item's note or category.** Use only the disposable `Test` list
and an item named exactly `Concurrency POC`; never use real shopping
information. These actions were introduced in 0.1.6. A live test was blocked before writing;
after release 0.1.7, another test preserved the newer note while changing the
category. This observation does not establish general conflict behavior.

1. In AnyList, create `Concurrency POC` on `Test`, set its note to `before`,
   and assign it to a category. Choose a different destination category in the
   same group.
2. Find the item ID, current and destination category IDs, and group ID in the
   entity attributes. As an administrator, run:

   ```yaml
   action: anylist_shopping.prepare_test_conflict
   data:
     entity_id: todo.test
     item_id: "replace-with-item-id"
     group_id: "replace-with-group-id"
     expected_category_id: "replace-with-current-category-id"
     category_id: "replace-with-destination-category-id"
   ```

3. Record the item's note, category assignment, and `server_mod_time` in the
   `shopping_items` attribute. The timestamp can be absent or unchanged; its
   meaning as a revision marker has not been verified.
4. Change only the item's note to `after` in AnyList. Wait until Home Assistant
   shows that note and record `server_mod_time` again.
5. Within ten minutes of preparation, run this once as the same administrator:

   ```yaml
   action: anylist_shopping.submit_test_conflict
   data:
     entity_id: todo.test
   ```

6. Inspect the note, category assignment, and timestamp in Home Assistant and
   AnyList. An acknowledgement does not prove which version won: compare the
   actual readback. A refresh may be delayed.

The captured operation is in memory only, expires after ten minutes, and is
consumed before a single submission. The note test refuses to send if the note
is not `after`, any other item field has changed, or the destination category
is no longer valid. Another edit between this check and the write can still race.
There is no offline queue or automatic retry; after a timeout, missing
acknowledgement, or failed readback, check AnyList before starting a new test.

From version 0.1.7, the diagnostic reports the names, but not the values, of
other item fields that changed when the test blocks a write.

### Same-category conflict test

The same-field variant, introduced in 0.1.8, uses the same two actions but
deliberately sets **different categories** on the disposable item from the two
clients. A live attempt with 0.1.8 was blocked before writing because the app
also changed `categoryMatchId`. After release 0.1.9, one live test replaced
the newer AnyList category assignment with the captured Home Assistant
assignment in both readbacks. This does not establish general conflict behavior.
Choose three distinct categories in the same group: the current category, the
Home Assistant destination, and the intervening AnyList category.

1. Set the disposable item's note to `before` and assign its current category.
2. Prepare the captured update as an administrator:

   ```yaml
   action: anylist_shopping.prepare_test_conflict
   data:
     entity_id: todo.test
     item_id: "replace-with-item-id"
     group_id: "replace-with-group-id"
     expected_category_id: "replace-with-current-category-id"
     category_id: "replace-with-home-assistant-destination-id"
     intervening_category_id: "replace-with-anylist-category-id"
   ```

3. If preparation succeeds, change only the item's category to the intervening
   category in AnyList. Keep its note as `before`. Wait until Home Assistant
   shows the new category assignment.
4. Within ten minutes, run `anylist_shopping.submit_test_conflict` once using
   the same entity and administrator. Inspect the item in both AnyList and
   Home Assistant to see which category is shown after readback.

The action requires the intervening category to be different from both the
original and prepared categories. From 0.1.9, the same-category
test allows `categoryMatchId` to differ, but still rejects missing or moved
categories and other unexpected item-field changes before writing. The captured
whole-item write may overwrite the newer category-matching metadata as well as
the assignment; its effects, including on other category groups, are unknown.
App-side changes may alter additional fields; if the guard blocks the test,
report the field names instead of retrying automatically. An acknowledgement
alone does not establish which category won. The test has the same ten-minute
expiry, single submission, and uncertain-write precautions as the note test.

### Same-note conflict test

The same-note experiment, introduced in 0.1.10, captures a note update with
original value `before` and destination `prepared`, then submits it after the
note is changed to `after` in AnyList. It may overwrite the disposable item's
newer note.

1. On the `Test` list, set the note of `Concurrency POC` to `before`.
2. As an administrator, prepare the update:

   ```yaml
   action: anylist_shopping.prepare_test_note_conflict
   data:
     entity_id: todo.test
     item_id: "replace-with-item-id"
   ```

3. Change only that item's note to `after` in AnyList and wait for Home Assistant
   to show it. Within ten minutes, run `anylist_shopping.submit_test_conflict`
   once with the same entity and administrator.
4. Compare the note in AnyList and Home Assistant. An acknowledgement does not
   establish which note won. If submission fails or its result is uncertain,
   check AnyList before starting a new test; do not retry the captured write.

The action rejects other item changes, sends no automatic retry, and has not
been tested live. A single outcome cannot prove atomic conflict protection,
retry safety, or behavior for other operations.
