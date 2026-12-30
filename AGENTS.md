# AGENTS.md

## Layout

- `automixxx_cli.py`: engine and CLI. Standard library only.
- `automixxx_harmonic.py`: shared `HarmonicRelationships` class for Camelot parsing,
  wheel math, and offline reference relationships. Standard library only; independent
  of SQLite and the optimizer's cost policy.
- `automixxx_harmonic_wheel.py`: PySide6 harmonic wheel widget and page. Uses the
  shared harmonic instance, themes, and translations without importing the engine.
- `automixxx_gui.py`: PySide6 GUI. Imports the engine as `core` and the wheel page
  from `automixxx_harmonic_wheel`.
- `automixxx_i18n.py`: shared standard-library gettext setup and locale fallback.
- `automixxx_themes.py`: GUI themes (colours, palette, stylesheet). Its adapted
  Mixxx colors use the per-file CC BY-SA 3.0 license documented in
  `assets/mixxx-themes-ATTRIBUTION.txt`.
- `assets/`: application icons and bundled offline wheel artwork, attribution, and license.
- `po/`: editable English/French catalogs; `locales/`: compiled runtime catalogs.
- `tests/`: `test_core.py` (engine, CLI), `test_harmonic.py` (Camelot reference),
  `test_gui.py` (offscreen GUI), `test_i18n.py` (catalogs and locale selection).
- `docs/PLAN.md`: plan for each action. Update it when a flow changes.

## Commands

- Tests: `QT_QPA_PLATFORM=offscreen pytest`
- GUI: `python3 automixxx_gui.py -d COPY.sqlite`
- CLI: `python3 automixxx_cli.py -d COPY.sqlite -p NAME`
- CLI with duplicate names or entries: use `--playlist-id ID` and `--start-id PT_ID`

## Rules

- Never develop or test against `~/.mixxx/mixxxdb.sqlite`. Use the `db` fixture
  or a copy made with the SQLite backup API.
- Keep the CLI working without PySide6 and localize its output through the shared
  catalogs. Preserve legacy selectors for unambiguous inputs, provide id selectors
  for duplicates, and refuse ambiguous or missing selections instead of choosing
  the first row.
- Costs, search and SQL writes belong in the engine; do not duplicate them in
  the GUI. The wheel and optimizer share Camelot primitives, but wheel highlight
  sets must not replace or redefine the engine's cost policy.
- Seeds must stay replayable. Do not add or reorder `rng` calls, sort tracks by
  `pt_id` before `optimize`, and count only completed iterations.
- `should_stop` and `on_progress` must not affect the result of a full run.
- Always create a unique, exclusive backup before writing and remove partial
  backups after failure. Keep the GUI checks in `write_order`.
- Revalidate playlist locks and exact `pt_id` membership in the engine's write
  transaction for both CLI and GUI. Check affected rows and roll back on mismatch.
- A confirmed running Mixxx process blocks writes. Unknown process status requires
  a separate explicit confirmation in both frontends; never silently treat it as
  a closed process.
- The engine reports errors with `sys.exit`; `with_playlist` turns them into
  `MixxxError` for the GUI.
- `OptimizeWorker` must not touch widgets or SQLite. Communicate with signals.
- UI source text, comments and docstrings are in English; documentation is in
  English. Wrap runtime messages with `_`, `N_`, or `ngettext` and keep the
  editable and compiled English/French catalogs in sync.
- The CLI follows the OS locale. The GUI stores its language in `QSettings` and
  retranslates immediately without losing playlist, result, or worker state.
- When a coding task is done, commit the changes on the current branch.

## Mixxx schema

- `Playlists.hidden = 0` marks user playlists; other values are Auto DJ and
  history. `locked = 1` means the user locked the playlist.
- Playlist names may be duplicated, so the GUI and CLI provide id selectors.
- `PlaylistTracks.id` (`pt_id`) identifies an entry; a track can appear twice.
