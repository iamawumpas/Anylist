# AnyList Dashboard for Home Assistant

An unofficial Home Assistant custom integration and Lovelace card for AnyList shopping lists. It uses the reverse-engineered `aioanylist` 1.0.4 client; it is not affiliated with AnyList and can break if the service changes.

## Install

1. Copy `custom_components/anylist` to `<config>/custom_components/anylist`, and `www/anylist-card.js` to `<config>/www/anylist-card.js`. Restart Home Assistant. The integration installs its pinned Python dependency automatically.
2. In **Settings → Devices & services → Add integration**, choose **AnyList Dashboard** and sign in. HA stores the email and password in its config entry storage so it can sign in again after restart; protect and back up your HA configuration accordingly. The password and tokens are never sent to the card. Reauthentication is requested on a setup authentication failure.
3. Find the config entry ID. As an HA administrator, open your browser's developer console while viewing HA and run:
   ```js
   await document.querySelector('home-assistant').hass.callWS({type: 'config_entries/get', domain: 'anylist'})
   ```
   Copy the `entry_id` of the desired account from the result. Do not share the result publicly.
4. Add a JavaScript module resource at `/local/anylist-card.js` under **Settings → Dashboards → Resources**, then add a manual card:
   ```yaml
   type: custom:anylist-dashboard-card
   entry_id: YOUR_CONFIG_ENTRY_ID
   ```
   Refresh the browser if the card is not found. Multiple accounts may be configured; select an entry in each card.

## Use and access

Choose a list; administrators can create, rename and delete lists; add, edit, check and delete items; and create, rename and reorder categories in the list's currently selected category group. Quantity is free text. When editing an item, leave the category number blank to keep its current category. Use the drag handle with a mouse, or the labeled up/down buttons with touch or keyboard. Refresh reloads from AnyList; the card also polls every 30 seconds when not focused. Controls are temporarily disabled while requests run. List deletion is destructive; the card asks for confirmation.

All authenticated HA users who can access the websocket API can read configured accounts' lists, even without the card. Only HA administrators can mutate them; dashboard visibility is not an authorization boundary. Never put AnyList credentials in dashboard YAML.

## Limits and troubleshooting

- This is not a full AnyList replacement. Recipes, shopping list sharing, category deletion, multiple category group selection, package sizes and many native features are not managed here. Lists without a category group cannot be edited through the item form. Editing a quantity does not edit the separate package-size field; recipe-derived quantities may behave differently in AnyList.
- Changes are sent to AnyList immediately, not queued for offline use. Item edits can involve multiple operations; if a later operation fails, earlier ones may already have succeeded. On write failure the integration discards its optimistic SDK state and attempts a fresh sign-in and full load; refresh to see server state before retrying. An uncertain network failure does not prove a write failed on the server.
- The card shows a generic error on connectivity, permission, and server failures to avoid exposing sensitive responses. Check connectivity, credentials and AnyList permissions/subscription; retry after refreshing. If authentication fails after setup, reload the integration to trigger reauthentication, or remove and add it again.
- The SDK's list-category methods have independent live conformance coverage, but this integration/card has not been tested against every HA release, list type, account, or live AnyList service. No real-time push or offline sync is provided.

## Development

Run `python -m unittest discover -s tests -v`, `node --test tests/test_card.cjs`, `python -m compileall -q custom_components`, and `node --check www/anylist-card.js`. The offline tests use SDK/HA and DOM stand-ins; they do not prove live service compatibility.
