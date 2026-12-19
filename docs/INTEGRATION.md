# Anylist Shopping Integration

The custom integration scaffold is in `custom_components/anylist_shopping/`.

## Manual setup

Version 0.1.1 has not yet been tested against a live AnyList account or Home
Assistant installation. To test it manually:

1. Back up Home Assistant before changing your production installation.
2. Download the 0.1.1 source archive from the GitHub release. Copy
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

Creating lists, changing items or categories, and offline writes are not yet
implemented. Category fields depend on the data supplied by AnyList and have
not yet been verified against a live account.
