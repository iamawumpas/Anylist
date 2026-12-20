# Anylist Shopping Integration

The custom integration scaffold is in `custom_components/anylist_shopping/`.

## Manual setup

To install version 0.1.4 manually:

1. Back up Home Assistant before changing your production installation.
2. Download the 0.1.4 source archive from the GitHub release. Copy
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

Creating lists, changing items, and offline writes are not yet implemented.

## Category-order proof of concept

Version 0.1.4 includes temporary `anylist_shopping.move_test_category` and
`anylist_shopping.create_test_category` actions. They only accept
administrator requests for a configured AnyList list named exactly `Test`.
The move action changes one category within its category group. The create
action adds a named category to the selected category group.
Other people sharing the list will see successful changes.

If updating manually, back up Home Assistant, copy the entire
`custom_components/anylist_shopping/` folder from the 0.1.4 release over the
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
groups, then checks the server readback for the generated category ID. Creation
is not yet live-verified and may report uncertainty after a timeout or missing
acknowledgement. Check AnyList before retrying.
