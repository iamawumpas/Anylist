# Changelog

## 0.2.3

### Added

- Queue item quantity, package size, category and store assignment changes,
  including while disconnected.

### Changed

- After release 0.2.2, live checks confirmed that queued edits survived a
  restart and synchronized after manual resume and after automatic pause expiry.
- The new item-field action passed automated checks before this release but has
  not yet been tested against the live AnyList service. Category assignment
  sends a complete item, so simultaneous changes can race.

## 0.2.2

### Added

- Add temporary administrator-only actions to pause and resume synchronization
  for one shopping list without disconnecting Home Assistant. The pause survives
  restarts and expires automatically after ten minutes.

### Changed

- After release 0.2.1, live checks confirmed adding, renaming and deleting an
  item from Home Assistant and receiving a purchase marked in AnyList.
- The new pause and replay behavior passed automated checks and a simulated
  Home Assistant storage check; it has not yet been validated in a live
  installation and does not reproduce every network failure.

## 0.2.1

### Added

- Synchronize Home Assistant shopping-list edits with AnyList and retry queued
  edits after reconnection for up to seven days.
- Notify users when edits synchronize or a purchase takes priority over a
  competing deletion.

### Changed

- Use best-effort conflict handling: Home Assistant content edits take priority,
  while a newly purchased item is kept instead of being deleted. Simultaneous
  writes may still overwrite changes; retries may produce duplicates.
- Discard edits held under 0.2.0's no-send policy on upgrade rather than sending
  them unexpectedly. The cached list remains available.
- After release 0.2.0, a held test item survived a Home Assistant restart and
  did not appear in AnyList. The new synchronization has passed automated
  checks but has not yet been validated against the live AnyList service.

## 0.2.0

### Added

- Hold shopping-list additions, edits, checks and removals in Home Assistant
  storage, with a local preview and an administrator action to discard edits.
- Cache the last retrieved list and categories for offline startup and show
  connection, pending-edit, conflict and expiry status.

### Changed

- To prevent overwriting newer AnyList data, held edits are not sent to AnyList,
  even when connected. Edits older than seven days remain available for review.
- After release 0.1.10, a live note-conflict test replaced a newer AnyList note
  despite supplying the previous value. This does not establish general
  conflict behavior.
- Automated integration and card structure checks passed. The new queue has
  not yet been validated in a live Home Assistant installation.

### Removed

- Remove the temporary category and conflict proof-of-concept actions.

## 0.1.10

### Added

- Add an administrator-only disposable-item experiment that submits a captured
  note change after a competing note edit in AnyList, to investigate how the
  original note value is handled.
- The experiment can overwrite the newer note and has not yet been verified
  live. It does not provide an offline queue or automatic retry; an individual
  outcome cannot prove atomic conflict protection.

### Changed

- After release 0.1.9, one same-category conflict test replaced a newer AnyList
  category assignment with the captured Home Assistant assignment in both
  readbacks. This observation does not establish general conflict behavior.

## 0.1.9

### Changed

- The disposable same-category conflict test now allows a change to the
  category-matching field while continuing to reject other unexpected item
  changes. After release 0.1.8, a live attempt was blocked without a write
  because this field changed when the category was edited in AnyList.
- The updated test has not yet been verified live. It submits a captured whole
  item and may overwrite the newer category assignment and category-matching
  metadata; effects on other category groups are unknown.

## 0.1.8

### Added

- Extend the administrator-only disposable-item conflict test to stage a
  category change, then submit it after a different category was selected in
  AnyList. This can investigate competing edits to the same category field.
- The new test is not yet live-verified, can overwrite the test item's category,
  and has no offline queue or automatic retry.

### Changed

- After release 0.1.7, a live different-field test left the newer AnyList note
  intact while moving the item to the category requested by Home Assistant. The
  item modification timestamp was unavailable. This does not establish general
  conflict or timestamp behavior.

## 0.1.7

### Changed

- The controlled conflict test reports the names of other changed item fields
  when it blocks a write, without exposing their values. The safety check still
  prevents the write.
- After release 0.1.6, the first live conflict test was blocked before writing
  because another item field had changed. The new diagnostic and the outcome
  of a concurrent write have not yet been verified live.

## 0.1.6

### Added

- Add temporary administrator-only actions for a controlled stale-item write on
  the `Test` list, using a disposable item. The test can reveal whether an
  AnyList note edit survives a category update prepared from older item data.
- The test may overwrite the disposable item's note, has not yet been verified
  live, and does not provide an offline queue or automatic retry.
- Expose the item's server modification timestamp, when available, alongside
  its other shopping-item attributes for comparing observations.

### Changed

- After release 0.1.5, live testing confirmed that an item category change from
  Home Assistant appeared in AnyList. Stale item-category and category-order
  requests were rejected, and two test lists retained independent category
  order during app-to-Home-Assistant tests.
- Observed propagation in a user test was 10-20 seconds; this is not a
  guaranteed delay. Concurrent writes and timestamp semantics remain unverified.

## 0.1.5

### Added

- Add the temporary administrator-only `assign_test_item_category` action to
  move an existing item between categories on the `Test` list. It checks the
  expected current assignment, validates the selected item and category, and
  confirms the result through server readback.
- Home Assistant-to-AnyList item assignment has not yet been tested live. The
  action sends the whole item, so concurrent edits may be overwritten; it has
  no offline queue or automatic retry.

### Changed

- After release 0.1.4, live testing confirmed that two custom categories created
  from Home Assistant appeared in AnyList and retained their IDs after a Home
  Assistant restart. An item assigned in AnyList also appeared with the expected
  category assignment in Home Assistant.
- After release 0.1.3, a category moved from Home Assistant was confirmed in
  the AnyList app; moving categories in the app also updated their order in
  Home Assistant.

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
