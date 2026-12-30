# Plan

One section per action: goal, steps, and how it is checked.

## Development actions

### 1. Import the CLI
- Copy `automixxx_cli.py` into the repository; it stays a stdlib-only script.
- Add only opt-in parameters: `should_stop`, `on_progress`, `playlist_id`.
- Check: CLI self-test, and a seeded run replayed with the same result.

### 2. Build the GUI
- `automixxx_gui.py` imports the CLI module and never reimplements costs, search or SQL writes.
- Check: offscreen tests and a screenshot.

### 3. Document
- `README.md` for users, `AGENTS.md` for contributors and coding agents.

### 4. Translate the CLI and GUI
- Use English source messages with the shared standard-library gettext helpers.
- Ship complete English and French source catalogs and compiled runtime catalogs.
- Follow the OS locale in the CLI and fall back to English for unsupported locales.
- Check catalog completeness, placeholders, plurals, and localized CLI/GUI output.

### 5. Select unique CLI inputs
1. Preserve legacy playlist-name and track-title selectors only when exactly one row matches; refuse missing or ambiguous input.
2. Add opt-in `--playlist-id` and `--start-id` selectors for duplicate names and entries, with `pt_id` membership validation.
3. Treat legacy playlist `LIKE` wildcard characters literally and keep both selector pairs mutually exclusive.
4. Check duplicates, literal wildcards, unknown and cross-playlist ids, no-match input, legacy compatibility, localized errors, and seeded replay.

## GUI actions

### Load a database
1. List visible playlists through a read-only connection.
2. On error, show a message and keep the window usable.

### Select a playlist
1. Open it by id (names may be duplicated), read its tracks, close the connection.
2. Show the current order, costs and breaks; discard any previous result.
3. Fill the first-track list; disable optimisation below 3 tracks.

### Optimise
1. Sort tracks by `pt_id`, as the CLI does, so seeds are interchangeable.
2. Run `optimize` in a `QThread`; the worker receives plain data, never widgets or SQLite.
3. Show progress, then the new order next to the current one.

### Rating-aware energy boosts
1. Keep the existing Camelot costs for ordinary transitions and for lower-rated or unrated energy boosts.
2. For same-letter `+2` and `+7` boosts, return zero key cost when the source is rated and the destination rating is equal or higher.
3. Keep costs non-negative and expose the resulting key component through the existing transition breakdown.
4. Check equal, higher, lower, and missing ratings for both boost intervals, plus ordinary transitions and seeded replay tests.

### Explain a selected track's cost
1. Keep transition cost calculations in the engine and expose each raw component, weight, and weighted contribution.
2. When a row is selected in either order view, show the previous-to-selected transition and its key, BPM, genre, and rating details.
3. Preserve the selected track when refreshing costs or changing language; the first track has no incoming cost.
4. Check: engine component totals and offscreen GUI selection, refresh, and translation tests.

### Reuse generated seeds and optimization history
1. After a successful run, put the canonical `SEED-ITERATIONS` value in the editable seed field and provide a button that selects and copies it.
2. Store the last 20 completed runs in `QSettings`, including database path, playlist id/name, first track, options, seed, timestamp, and generated `pt_id` order.
3. Validate and lock history writes, ignore malformed entries, and keep cancelled or failed runs out of history.
4. Load the original playlist and options from a selected entry in the same database; restore its saved order only when the current `pt_id` set matches, otherwise clear the order for a fresh optimization.
5. Confirm history clearing and check copying, persistence, restoration, and reproducibility with offscreen tests.

### Manage optimization presets
1. Save the duration, seed, weights, and break threshold as a named preset in `QSettings`.
2. Apply a preset immediately from the selector without changing the playlist-specific first track, current result, or worker state.
3. Confirm replacement and deletion; validate saved values, ignore malformed stored entries, and report settings write failures.
4. Serialize concurrent writers with a settings-side lock, keep presets available across sessions, and preserve the selection and options when retranslating.
5. Check: offscreen tests for switching, persistence, validation, confirmation, and language changes.

### Stop
1. Set a flag that the search polls.
2. Keep the best order from completed iterations; the seed stays replayable.
3. If no first result exists yet, report the cancellation.

### Change theme
1. Apply the palette and stylesheet to the whole application; "System" restores the original look.
2. Recolour the breaks; keep the current result.
3. Save the choice with `QSettings`; an unknown saved name falls back to "System".

### Change language
1. Discover available compiled catalogs and offer System plus their native language names.
2. Resolve System through the OS locale, including regional variants, with English fallback.
3. Save the requested choice with `QSettings` and activate the shared catalog.
4. Retranslate static controls and regenerate data-derived messages from stored state.
5. Keep the selected playlist, current and new orders, inputs, and worker running.

### Write to Mixxx
1. Refuse if Mixxx is running or the playlist is locked. If process detection is unknown, require a separate explicit confirmation in the GUI or CLI.
2. Ask whether to create a playlist copy or write in place; cancel without writing.
3. Keep the GUI's early check for track-count or exact `pt_id` membership changes since loading; position-only and metadata changes with unchanged membership are not detected.
4. Create a unique, exclusive backup, then revalidate the lock and exact `pt_id` membership in the engine's `BEGIN IMMEDIATE` transaction. Check affected rows and roll back on mismatch for both copy and in-place writes.
5. Reload and select the target playlist, preserving the optimization result and backup details.

### Add an application icon
1. Store the original scalable artwork in `assets/automixxx.svg`.
2. Load it relative to `automixxx_gui.py` and apply it to the application and main window.
3. Check that the icon loads and renders in the offscreen GUI tests.

### Add an activity ribbon and Mixxx library utilities
1. Replace top-level tabs with a large icon ribbon through `MainWindow.add_activity`; keep each page alive in a stacked container and support optional `activate` and `retranslate` hooks so future activities only need one registration call.
2. Keep the playlist optimizer on the first page without changing its options, CLI behavior, seeded search, or worker state.
3. Add engine-owned library queries that exclude soft-deleted tracks, sum durations, count valid Camelot keys, and calculate whole-library percentages.
4. Show total tracks and length, keyed/missing summaries, and a 24-key color and distribution table in the third activity.
5. Generate a deterministic color for every Camelot key and write Mixxx's integer `0xRRGGBB` values transactionally; clear colors for unknown keys and keep repeated writes idempotent.
6. Confirm library color writes, refuse them while Mixxx is open or an optimization is running, require separate confirmation when its status is unknown, and create a unique backup before writing.
7. Check engine statistics, old schemas, palette writes, backups, declined/running writes, ribbon icons and extensibility, translation, and optimizer state preservation with offscreen tests.

### Add a settings activity
1. Add a fourth ribbon activity containing the Mixxx database and configuration path, browse, and reload controls; leave playlist filtering and selection in the optimizer.
2. Move the theme and language choices from the View menu into checkable buttons on the settings page and remove the menu bar content.
3. Keep database controls disabled during optimization while allowing theme and language changes, and preserve all existing settings and optimizer state.
4. Update English/French catalogs and check activity switching, control placement, database browsing, translation, and running-worker behavior with offscreen tests.

### Add playlist statistics and AutoDJ timing
1. Add a second ribbon activity without changing CLI options or optimizer search behavior; keep its loaded statistics alive across activity and language changes.
2. Read saved-order entries through the engine, count duplicates separately from unique tracks, and calculate raw duration, BPM, missing metadata, cue coverage, and key/genre/rating distributions.
3. Read `[Auto DJ]` `Transition` and `TransitionMode`, plus `[Controls]` `CueRecall`, from the configuration path applied in Settings (by default `mixxx.cfg` beside the database); use Mixxx defaults with a visible warning when it is absent.
4. Convert intro, outro, main-cue, hotcue, and sound-range positions from the `cues` table using stereo sample positions and `library.samplerate`; support older schemas without those columns or table.
5. Simulate each transition with Mixxx's full intro/outro, outro-start, fixed full-track, and silence-skipping rules, including one-ended cues, fixed-time fallback, negative gaps, first-track cue recall, and sub-0.2-second skips.
6. Show estimated AutoDJ duration and its difference from raw duration, total overlap/gap, and per-transition fade details; disclose normal-rate, available-file, no-manual-edit, raw-unquantized-cue, and final-track-end assumptions.
7. Check fixed and cue-based timing, negative transitions, silence ranges, duplicates, old schemas, missing sample rates, configuration parsing, selection invalidation, translation, and optimizer-state preservation with engine and offscreen GUI tests.
8. Keep configuration editing and browsing in Settings, retain only statistics refresh in the statistics activity, and verify default-path updates plus statistics invalidation when either path changes.

### Sort playlist statistics columns
1. Enable header sorting for the harmonic-key, genre, rating, and AutoDJ transition tables, retaining the genre table's initial frequency order.
2. Sort formatted values by their raw counts, percentages, durations, ratings, or transition positions, with natural Camelot-key order and case-insensitive text.
3. Disable sorting while rows are rebuilt, then restore the active column and direction after refreshes and language changes.
4. Check every column in both directions, numeric rather than lexicographic ordering, and sort preservation with offscreen GUI tests.

### Split multiple genre metadata
1. Add a persisted one-character genre separator in Settings, defaulting to comma and rejecting empty values.
2. Split and trim individual tags in the engine, deduplicate them case-insensitively within each entry, and aggregate display names case-insensitively across entries.
3. Show the distinct-genre total and per-genre entry counts/percentages in playlist statistics, explaining that multi-genre percentages can exceed 100%.
4. Give each track a genre-family set and remove the optimizer genre penalty when any family is shared; re-parse loaded tracks when the separator changes without mutating a running worker.
5. Store the separator in optimization history, restore it with saved orders, and check custom separators, duplicate tags, persistence, validation, statistics, and replay with engine and offscreen GUI tests.

### Add an offline harmonic wheel activity
1. Register a fifth activity before Settings, leaving the optimizer first and all existing pages and workers alive.
2. Bundle the pinned reference SVG, MIT license, and attribution; use local font fallbacks and no browser, service worker, network, or new runtime dependency.
3. Keep the 24 keys, pitch names, and seven reference relationship modes in a standard-library harmonic module, independent of SQLite and the optimizer's cost policy; default to Compatible + Energy Boost.
4. Port every visible reference mapping, include the selected key once, and make Compatible + Energy Boost the exact union of its component modes; derive major/minor from A/B.
5. Render and hit-test the SVG natively with Qt using LateNight's active, related, and focus colors in every theme; split the right panel evenly between relationship-mode radio buttons above and key details/Clear below. Support mouse and keyboard selection, mode changes, double-click, and Escape without stale selection state.
6. Show localized selected-key and highlighted-key details, preserve mode/selection across activity, theme, and language changes, and isolate artwork failures to the new page.
7. Update English/French catalogs and user/contributor documentation.
8. Check all 24 keys × 7 modes against the reference, the union invariant, wraparound, SVG hit-testing and rendering, mouse/keyboard interaction, resizing, translation, theme/activity state, database non-mutation, offline behavior, and the unchanged CLI with engine and offscreen GUI tests.

### Share harmonic primitives and extract the wheel UI
1. Encapsulate Camelot parsing/formatting, validated key parts, shifting, directed distance, pitch details, and relationship discovery in the standard-library `HarmonicRelationships` class; retain module-level delegates for compatibility.
2. Reuse the shared parser and directed distance in the engine while leaving the key-cost table, rating-aware boosts, weights, seeded search, and SQL writes unchanged.
3. Move the SVG widget and page into `automixxx_harmonic_wheel.py`; keep activity registration in the main GUI and avoid imports from the wheel module back into the GUI or engine.
4. Preserve wheel rendering, interaction, translation, theme, selection, and artwork-failure behavior while using the same shared harmonic instance as the optimizer.
5. Update source scanning, catalogs, contributor layout, and user documentation to distinguish shared key primitives from independent relationship and cost policies.
6. Check direct class behavior, all existing reference mappings, exact before/after key costs and seeded order, offscreen GUI behavior, catalog completeness, and CLI operation with PySide6 unavailable.

### Prepare a public release
1. Replace documentation captures with offscreen images from a temporary synthetic database, generic metadata and paths, isolated `QSettings`, and a fixed demo seed; re-encode them and inspect visual content and PNG metadata.
2. Ignore local databases and sidecars, backups, caches, environment files, Kilo/OpenCode state and worktrees, editor settings, and OS files without ignoring sanitized release assets.
3. Keep GPL-2.0-or-later for original code, CC BY-SA 3.0 for `automixxx_themes.py`, and MIT for the pinned wheel artwork. Record authors, exact upstream revisions, changes, and license links.
4. Embed the sanitized screenshots in README and update selectors, write safeguards, seed preconditions, headless tests, and licensing. Keep English/French catalogs synchronized.
5. Run engine, CLI, offscreen GUI, translation, privacy, link, code-review, and documentation-review gates before constructing the release.
6. Build `public-release` as a parentless one-commit branch from an explicit allowlist using a temporary index. Preserve local `main`, exclude all local state and prior history, and do not push without a repository URL and explicit request.
