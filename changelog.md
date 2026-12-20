# Changelog

## 0.1.4

### Added

- Add a temporary administrator-only `create_test_category` action for a list
  named `Test`, allowing custom category creation to be tested before the card
  is implemented.
- The action refreshes category data, rejects duplicate names and invalid
  category groups, creates one category using the category POC operation, and
  verifies it through a server readback.
- Live custom-category creation and application propagation have not yet been
  verified against an AnyList account. The action does not support offline
  writes or automatic retry.

## 0.1.3

### Added

- Add a temporary, administrator-only category-order action for a list named
  Test, to verify changes made in Home Assistant appear in AnyList.
- This action has not yet been verified against a live AnyList account and
  does not support offline writes.

## 0.1.2

### Fixed

- Fix the setup flow incorrectly rejecting Home Assistant administrators.

## 0.1.1

### Added

- Connect an AnyList account and inspect an existing shopping list and available
  category data through a read-only Home Assistant to-do entity.
- This integration has not yet been tested against a live AnyList account or
  Home Assistant installation.

## 0.1.0

### Added

- Established an initial card and Home Assistant integration scaffold for
  future shopping-list development. Account connection, synchronization, and
  shopping-list operations are not yet implemented.
