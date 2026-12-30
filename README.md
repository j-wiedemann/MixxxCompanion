# Automixxx

Reorders a [Mixxx](https://mixxx.org) playlist so that each track flows into the
next. Every transition gets a cost based on harmonic key, BPM, genre and rating,
and the tool searches for the order with the lowest total. Rated energy boosts
(`+2` and `+7`) have zero key cost when the next track has an equal or higher
rating; lower-rated and unrated transitions keep the standard key penalty.

It comes as a command-line script and a PySide6 GUI that share the same engine.
Both are available in English and French. The CLI follows the operating system
locale; the GUI has a persistent language setting.

![Automixxx playlist optimizer using synthetic demonstration data](docs/playlist_optimizer.png)

*All screenshots in this document use synthetic demonstration data and generic paths.*

## Requirements

- Python 3.9+
- PySide6, for the GUI only: `pip install -r requirements.txt`

## GUI

```sh
python3 automixxx_gui.py                          # ~/.mixxx/mixxxdb.sqlite
python3 automixxx_gui.py -d /path/to/mixxxdb.sqlite
```

1. In **Settings**, choose the Mixxx database, then return to **Playlist optimizer** and pick a playlist. Its current order is shown, with breaks in red.
2. Optionally choose the first track, duration, seed and weights.
3. Click **Optimize**. **Stop** keeps the best order found so far.
4. Compare both orders, then click **Write to Mixxx…**. Choose **Create a copy** to keep the original playlist unchanged and select a new, uniquely named copy, or **Write in place** to replace the original order. **Cancel** leaves the database unchanged.

Changing a weight updates the displayed costs. Run the optimisation again to
search with the new weights. Select a track row to see the incoming transition's
key, BPM, genre, and rating contributions, including their weights and values.
Multiple genres are split with the configured separator, and tracks sharing any
genre family have no genre-change penalty. History remembers the separator for
replay; the CLI uses a comma.

After a successful run, **Seed** contains the canonical `SEED-ITERATIONS` value.
**Copy seed** selects and copies that complete value. **History** stores the last
20 completed optimizations with their playlist, options, seed, and generated
order. For an entry from the same database, selecting it restores the saved
order when the playlist tracks match; if they differ, it loads the settings so
**Optimize** can reproduce the run. Entries from another database are refused.
**Clear** removes the stored history after confirmation.

The **Preset** selector saves and quickly reapplies the duration, seed, weights,
and break threshold. **Save…** creates a named preset or updates an existing
one; choosing a preset applies it immediately. **Delete** removes the selected
preset after confirmation. Presets are remembered between sessions. The first
track is not saved because it is specific to the selected playlist.

## Playlist statistics

The second large button in the icon ribbon opens **Playlist statistics** for the
selected playlist. It counts every entry, including duplicates, and shows unique
tracks, total and average track time, estimated AutoDJ time, the difference
between them, BPM range and average, missing metadata, intro/outro/hotcue
coverage, short entries skipped by AutoDJ, and the number of unique genres.
Tabs provide per-Camelot-key, individual-genre, and rating distributions, plus
the overlap, gap, fade positions, and incoming start position for every
transition. Genre matching is case-insensitive and repeated tags within one
entry are counted once, so genre percentages can total more than 100%.
Every column in these tables is sortable. Counts, percentages, durations,
ratings, and transition times use their underlying numeric values rather than
their formatted text.

![Playlist statistics and AutoDJ transitions using synthetic demonstration data](docs/playlist_statistics.png)

The configuration path is managed in **Settings** and defaults to `mixxx.cfg`
beside the selected database. **Refresh statistics** reloads both the playlist
and the applied configuration. The relevant saved settings are:

- `[Auto DJ]` → `Transition`: fixed transition time in seconds; a negative value
  adds silence instead of overlapping tracks.
- `[Auto DJ]` → `TransitionMode`: Full Intro + Outro (0), Fade At Outro Start
  (1), Full Track (2), Skip Silence (3), or Skip Silence Start Full Volume (4).
- `[Controls]` → `CueRecall`: starting position of the first track.

Intro, outro, main-cue, hotcue, and sound-range positions come from Mixxx's
`cues` table. Their stereo sample positions are converted to seconds with each
track's `library.samplerate`. The estimate follows the saved playlist order and
Mixxx's transition fallback rules when only one intro/outro endpoint exists.

This is an estimate, not a recording of a live AutoDJ session. It assumes normal
playback rate, available audio files, no manual seeks or edits, and playback of
the last track to its stored end. Cue positions are used as stored, without
beat-grid quantization. Missing configuration, unavailable cue data, and missing
sample rates are reported on the page; Mixxx defaults are used when the
configuration file cannot be found.

## Harmonic wheel

The fourth large button in the icon ribbon opens **Harmonic wheel**, a standalone
interactive reference based on [Camelot Wheel](https://github.com/mxmilkiib/camelot-wheel).
It works entirely offline and does not read or write the Mixxx database or a playlist.

![Offline harmonic wheel with synthetic key selection](docs/harmonic_wheel.png)

The upper-right panel offers seven relationship-mode radio buttons: **Main (rel, dom,
sub-dom)**, **Compatible**, **Energy Boost**, **Compatible + Energy Boost**, **Close
Enough**, **Semi-tone**, and **Whole Tone**. Click a key to highlight it and its
relationships; changing the mode keeps the selected key. The lower-right panel shows
its musical name and the highlighted Camelot keys, plus **Clear**. Double-click or
**Escape** also clears the selection. Keyboard users can navigate with the arrow keys
and select with **Enter** or **Space**.

**Compatible + Energy Boost** is selected by default. Active, related, and keyboard-focus
highlight colors always use LateNight's colors, including in System and Deere.

These highlights reproduce the reference application's guide, with the documented
Compatible + Energy Boost union correction. The wheel and optimizer share Camelot
parsing and wheel-distance primitives through `HarmonicRelationships`, but the
highlights remain independent of the optimizer's directed, rating-aware key-cost
policy. The wheel uses bundled SVG artwork and local font fallbacks, with no browser,
service worker, or network requests. The reference source and modifications are
recorded in [`assets/camelot-wheel-ATTRIBUTION.txt`](assets/camelot-wheel-ATTRIBUTION.txt), and its
MIT license is in [`assets/camelot-wheel-LICENSE.txt`](assets/camelot-wheel-LICENSE.txt).

## Settings

The fifth large button in the icon ribbon contains the Mixxx database and
Mixxx configuration paths, their **Browse…** controls, and **Reload**. The
configuration defaults to `mixxx.cfg` beside the database and can point to
another Mixxx profile. Changing or reloading the database updates the playlists
and library utilities. Applying a configuration path invalidates loaded playlist
statistics so the next visit or refresh uses it; neither action replaces the
optimizer page.

![Settings with generic example paths](docs/settings.png)

**Genres → Separator** sets the single character used to split multiple genre
tags in track metadata. It defaults to a comma, is remembered between sessions,
and is applied to statistics and loaded optimizer tracks. Applying a new value
invalidates loaded statistics without replacing the current orders.

**Theme** switches between the system look and two dark themes based on the Mixxx
skins Deere and LateNight. The choice is remembered.

**Language** chooses **System**, **English**, or **Français**. System matches
regional OS locales such as `fr_CA` to an available translation and falls back to
English when the OS language is unsupported. The requested choice is remembered
and applied immediately without losing the selected playlist, current result, or
a running optimization.

## Mixxx library utilities

The third large button in the icon ribbon at the top contains library-wide tools. **Library
statistics** covers every visible track, excluding tracks marked as deleted in
Mixxx. It shows the track count, total length, the number and percentage
of tracks with and without a valid harmonic key, and a per-Camelot-key breakdown
with percentages of the whole library.

![Mixxx library statistics and harmonic color tools using synthetic demonstration data](docs/mixxx_library_statistics_tools.png)

The color table previews the deterministic 24-color Camelot palette. Key numbers
use different positions on the color wheel; minor (A) and major (B) keys use
different saturation and brightness. **Apply harmonic colors…** writes Mixxx's
24-bit `0xRRGGBB` track colors and clears colors from tracks without a valid key.
It asks for confirmation, refuses to write while Mixxx is running, and requires a
separate confirmation if the process status cannot be determined. A unique backup
is created first. **Refresh statistics** reloads the library after external changes.

## CLI

```sh
python3 automixxx_cli.py -p "My playlist"                  # simulation
python3 automixxx_cli.py -p "My playlist" -s "Title"       # force the first track
python3 automixxx_cli.py -p "My playlist" --seed 1234-567  # replay an order
python3 automixxx_cli.py -p "My playlist" --write          # apply it
python3 automixxx_cli.py --playlist-id 42 --start-id 123   # unambiguous ids
python3 automixxx_cli.py --help
```

`-p` accepts a unique playlist name; duplicate or ambiguous matches are refused.
Use `--playlist-id` for duplicate names. `-s` accepts a unique exact or substring
title match; missing and ambiguous titles are refused. Use `--start-id` with the
entry's `PlaylistTracks.id` (`pt_id`) to select an exact row. The id options are
mutually exclusive with their corresponding name/title options. Legacy playlist
`LIKE` wildcard characters are treated literally.

A complete canonical `SEED-ITERATIONS` value gives the same order in the CLI and
the GUI, provided the same `pt_id`-identified entries and metadata, weights, first
track, and genre separator are used. The CLI uses a comma as its genre separator.
A bare `SEED` remains time-budget dependent and does not guarantee replay across
different time budgets. CLI help, reports, warnings, and errors follow the standard
`LANGUAGE`, `LC_ALL`, `LC_MESSAGES`, and `LANG` locale settings.

## Writing to your library

**Close Mixxx before writing.**

- Both tools create a unique `mixxxdb.sqlite.bak-DATE-TIME-XXXXXX` backup in the
  same folder before writing, with restrictive permissions where supported. Old
  backups are never deleted, and partial backup files are removed after failure.
- A confirmed running Mixxx process blocks playlist and library writes. Process
  detection is best-effort; on Linux, not finding Mixxx in the current process
  namespace is reported as unknown rather than closed. If the status is unknown,
  the GUI requires a separate **Confirm Mixxx is closed** dialog. The CLI asks
  interactively, or accepts `--i-confirm-mixxx-closed` for a non-interactive write.
  Unknown status is not treated as proof that Mixxx is closed, and confirmation
  does not eliminate the check/write race.
- The GUI refuses locked playlists and playlists whose track count or exact `pt_id`
  membership changed since loading. Position-only or metadata changes that preserve
  that membership are not detected. For both GUI and CLI writes, the engine then
  revalidates the lock and exact `pt_id` membership inside the same `BEGIN IMMEDIATE`
  transaction as the write. Missing or ignored row writes roll back the transaction.
- Creating a copy preserves the source playlist and its metadata; writing in place
  replaces only its track order. Library color writes use the same process guard
  and backup behavior.

To restore, close Mixxx, verify the backup, and copy it over `mixxxdb.sqlite`.

## License

Unless a file states otherwise, original Automixxx code and documentation are
licensed under the GNU General Public License, version 2 or (at your option) any
later version. See [`LICENSE`](LICENSE).

`automixxx_themes.py` is the per-file exception: its adapted Mixxx Deere and
LateNight color values are licensed under Creative Commons Attribution-ShareAlike
3.0 Unported (CC BY-SA 3.0). The required authors, pinned source revision,
changes, and license link are recorded in
[`assets/mixxx-themes-ATTRIBUTION.txt`](assets/mixxx-themes-ATTRIBUTION.txt).
The separate harmonic wheel artwork retains its MIT license and attribution in
`assets/camelot-wheel-LICENSE.txt` and `assets/camelot-wheel-ATTRIBUTION.txt`.

## Development

```sh
pip install pytest
QT_QPA_PLATFORM=offscreen pytest
```

### Adding an activity

Call `MainWindow.add_activity(name, title_key, page, icon=None)` with a unique internal
name, an English message key wrapped in `N_()`, a QWidget, and an optional QIcon. The
method adds a large icon button to the top ribbon and includes the title in language
changes. Without an icon, a standard contents icon is used. A page can optionally
provide `activate()` to refresh when selected and `retranslate()` to redraw its
own static and data-derived text. Existing pages remain alive when switching
activities, so playlist results and running workers are preserved.

### Translations

Application source messages are English and use the shared standard-library
gettext helpers in `automixxx_i18n.py`. Editable catalogs are in `po/`; compiled
catalogs loaded at runtime are in `locales/<language>/LC_MESSAGES/`.

After changing source messages, regenerate the template, update both catalogs,
and compile them with the gettext development tools:

```sh
xgettext --language=Python --keyword=_ --keyword=N_ \
  --keyword=ngettext:1,2 --output=po/automixxx.pot \
  automixxx_cli.py automixxx_gui.py automixxx_harmonic_wheel.py
msgmerge --update po/en.po po/automixxx.pot
msgmerge --update po/fr.po po/automixxx.pot
msgfmt po/en.po --output-file=locales/en/LC_MESSAGES/automixxx.mo
msgfmt po/fr.po --output-file=locales/fr/LC_MESSAGES/automixxx.mo
```

These tools are only needed to maintain catalogs, not to run Automixxx. Tests
check that both compiled catalogs contain every source message and preserve its
placeholders.

See [AGENTS.md](AGENTS.md) for conventions and [docs/PLAN.md](docs/PLAN.md) for
the plan behind each action.
