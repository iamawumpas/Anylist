# Anylist Shopping Card

Anylist Shopping Card is an initial Lovelace custom-card and Home Assistant
integration repository for shopping-list synchronization.

The initial implementation focuses exclusively on shopping lists. Recipe and
meal-plan features are deferred.

## Repository layout

- `custom_components/anylist_shopping/` — custom Home Assistant integration.
- `www/anylist-shopping-card/` — Lovelace card entry point.
- `src/` — TypeScript source.
- `tests/` — integration and card structure tests.
- `docs/` — setup and implementation documentation.

## Installation

Version `0.2.3` of the integration can be installed manually. See
[integration setup](docs/INTEGRATION.md). HACS and Home Assistant Marketplace
installation are not yet supported.

## Development status

The integration exposes one selected shopping list as a Home Assistant to-do
entity. To-do edits are queued locally and synchronized with AnyList on a
best-effort basis; see the integration setup for offline behavior and
limitations. A temporary administrator-only sync pause supports offline
testing without disconnecting Home Assistant. An integration action supports
item quantity, package size, category and store assignments. The card is not
yet implemented.
