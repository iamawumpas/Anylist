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

This is a development scaffold, not an installable release. HACS and Home
Assistant Marketplace installation and configuration are not yet supported.

## Development status

Version `0.1.0` is a repository skeleton only. Its configuration flow does not
connect an Anylist account, and it does not synchronize data or provide live
shopping-list operations.
