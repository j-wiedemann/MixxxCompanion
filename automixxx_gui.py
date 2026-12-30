#!/usr/bin/env python3
"""PySide6 graphical interface for automixxx_cli.py."""

import argparse
import json
import math
import os
import random
import sqlite3
import sys
import threading
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QLocale, QLockFile, QSettings, QSize, Qt, QThread, Signal
from PySide6.QtGui import QAction, QActionGroup, QBrush, QColor, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

import automixxx_cli as core
import automixxx_harmonic_wheel as harmonic_wheel
import automixxx_i18n as i18n
import automixxx_themes as themes
from automixxx_i18n import N_, _, ngettext

DEFAULT_DB = os.path.expanduser("~/.mixxx/mixxxdb.sqlite")
ICON_PATH = Path(__file__).resolve().parent / "assets" / "automixxx.svg"
MIN_TRACKS = 3
BREAK_COLOR = QColor(200, 60, 60)
AUTO_DJ_MODE_LABELS = {
    0: N_("Full Intro + Outro"),
    1: N_("Fade At Outro Start"),
    2: N_("Full Track"),
    3: N_("Skip Silence"),
    4: N_("Skip Silence Start Full Volume"),
}
CUE_RECALL_LABELS = {
    0: N_("Main cue"),
    1: N_("Beginning"),
    2: N_("First sound"),
    3: N_("Intro start"),
    4: N_("First hotcue"),
}


def application_icon():
    return QIcon(str(ICON_PATH))


def create_settings():
    return QSettings(
        QSettings.Format.IniFormat, QSettings.Scope.UserScope,
        "Automixxx", "Automixxx")


def database_key(path):
    return os.path.realpath(os.path.expanduser(path))


PRESET_SETTING = "optimization/presets"
HISTORY_SETTING = "optimization/history"
GENRE_SEPARATOR_SETTING = "genre/separator"
HISTORY_LIMIT = 20
PRESET_STORE_ERROR = N_(
    "Cannot update saved optimization presets. Close other Automixxx windows "
    "and check settings permissions.")
HISTORY_STORE_ERROR = N_(
    "Cannot update optimization history. Close other Automixxx windows "
    "and check settings permissions.")
PRESET_DEFAULTS = {
    "duration": 10.0,
    "seed": "",
    "key": 1.0,
    "bpm": 1.0,
    "genre": 1.0,
    "rating": 0.3,
    "threshold": 6.0,
}
PRESET_RANGES = {
    "duration": (0.1, 3600.0),
    "key": (0.0, 100.0),
    "bpm": (0.0, 100.0),
    "genre": (0.0, 100.0),
    "rating": (0.0, 100.0),
    "threshold": (0.0, 1000.0),
}


def normalize_optimization_options(options):
    if not isinstance(options, dict):
        raise TypeError
    normalized = {}
    for field, default in PRESET_DEFAULTS.items():
        value = options.get(field, default)
        if field == "seed":
            if not isinstance(value, str):
                raise TypeError
            normalized[field] = value.strip()
            if normalized[field]:
                core.parse_seed(normalized[field])
            continue
        if isinstance(value, bool):
            raise TypeError
        value = float(value)
        minimum, maximum = PRESET_RANGES[field]
        if not math.isfinite(value) or not minimum <= value <= maximum:
            raise ValueError
        normalized[field] = value
    return normalized


class PresetStoreError(Exception):
    pass


class PresetExistsError(Exception):
    pass


class OptimizationPresetManager:
    def __init__(self, settings):
        self.settings = settings
        self._presets = self._load()

    def _normalized_options(self, options):
        return normalize_optimization_options(options)

    def _load(self):
        raw = self.settings.value(PRESET_SETTING, "[]")
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError, RecursionError):
            return []
        if not isinstance(data, list):
            return []
        presets = []
        names = set()
        for item in data:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            if not isinstance(name, str):
                continue
            name = name.strip()
            if not name or name in names:
                continue
            try:
                options = self._normalized_options(item.get("options"))
            except (argparse.ArgumentTypeError, TypeError, ValueError, OverflowError):
                continue
            presets.append({"name": name, "options": options})
            names.add(name)
        return presets

    def _lock(self):
        lock_path = Path(self.settings.fileName() + ".presets.lock")
        try:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise PresetStoreError(_(PRESET_STORE_ERROR)) from None
        lock = QLockFile(str(lock_path))
        if not lock.tryLock(1000):
            raise PresetStoreError(_(PRESET_STORE_ERROR))
        return lock

    def _store(self):
        previous = self.settings.value(PRESET_SETTING, "[]")
        self.settings.setValue(
            PRESET_SETTING, json.dumps(self._presets, ensure_ascii=False))
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            self.settings.setValue(PRESET_SETTING, previous)
            raise PresetStoreError(_(PRESET_STORE_ERROR))

    def names(self):
        return [preset["name"] for preset in self._presets]

    def get(self, name):
        for preset in self._presets:
            if preset["name"] == name:
                return dict(preset["options"])
        return None

    def save(self, name, options, overwrite=False):
        if not isinstance(name, str) or not name.strip():
            raise ValueError(_("Preset name cannot be empty."))
        name = name.strip()
        try:
            normalized = self._normalized_options(options)
        except (TypeError, ValueError, OverflowError):
            raise ValueError(_("Invalid optimization preset.")) from None
        preset = {"name": name, "options": normalized}
        lock = self._lock()
        previous = self._presets
        try:
            self._presets = self._load()
            for index, existing in enumerate(self._presets):
                if existing["name"] == name:
                    if not overwrite:
                        raise PresetExistsError(name)
                    self._presets[index] = preset
                    break
            else:
                self._presets.append(preset)
            self._store()
        except (PresetExistsError, PresetStoreError, TypeError, ValueError, OverflowError):
            self._presets = previous
            raise
        finally:
            lock.unlock()

    def delete(self, name):
        lock = self._lock()
        previous = self._presets
        try:
            self._presets = self._load()
            remaining = [p for p in self._presets if p["name"] != name]
            if len(remaining) != len(self._presets):
                self._presets = remaining
                self._store()
        except (PresetStoreError, TypeError, ValueError, OverflowError):
            self._presets = previous
            raise
        finally:
            lock.unlock()


class HistoryStoreError(Exception):
    pass


class OptimizationHistoryManager:
    def __init__(self, settings):
        self.settings = settings
        self._entries = self._load()

    @staticmethod
    def _optional_id(value):
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError
        return value

    def _normalized_entry(self, item):
        if not isinstance(item, dict):
            raise TypeError
        seed = item.get("seed")
        if not isinstance(seed, str):
            raise TypeError
        seed = seed.strip()
        _, iterations = core.parse_seed(seed)
        if iterations is None or iterations < 0:
            raise ValueError
        created = item.get("created")
        if not isinstance(created, str):
            raise TypeError
        datetime.fromisoformat(created)
        playlist_name = item.get("playlist_name", "")
        if not isinstance(playlist_name, str):
            raise TypeError
        db_path = item.get("db_path", "")
        if not isinstance(db_path, str):
            raise TypeError
        genre_separator = item.get(
            "genre_separator", core.DEFAULT_GENRE_SEPARATOR)
        if not isinstance(genre_separator, str) or len(genre_separator) != 1:
            raise TypeError
        options = normalize_optimization_options(item.get("options"))
        options["seed"] = seed
        order = item.get("order", [])
        if not isinstance(order, list) or any(
                isinstance(pt_id, bool) or not isinstance(pt_id, int) for pt_id in order):
            raise TypeError
        if len(set(order)) != len(order):
            raise ValueError
        return {
            "seed": seed,
            "created": created,
            "playlist_id": self._optional_id(item.get("playlist_id")),
            "playlist_name": playlist_name,
            "db_path": db_path,
            "genre_separator": genre_separator,
            "start_id": self._optional_id(item.get("start_id")),
            "options": options,
            "order": order,
        }

    def _load(self):
        raw = self.settings.value(HISTORY_SETTING, "[]")
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError, RecursionError):
            return []
        if not isinstance(data, list):
            return []
        entries = []
        for item in data:
            try:
                entries.append(self._normalized_entry(item))
            except (argparse.ArgumentTypeError, TypeError, ValueError, OverflowError):
                continue
        return entries[:HISTORY_LIMIT]

    def _lock(self):
        lock_path = Path(self.settings.fileName() + ".history.lock")
        try:
            lock_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise HistoryStoreError(_(HISTORY_STORE_ERROR)) from None
        lock = QLockFile(str(lock_path))
        if not lock.tryLock(1000):
            raise HistoryStoreError(_(HISTORY_STORE_ERROR))
        return lock

    def _store(self):
        previous = self.settings.value(HISTORY_SETTING, "[]")
        self.settings.setValue(
            HISTORY_SETTING, json.dumps(self._entries, ensure_ascii=False))
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            self.settings.setValue(HISTORY_SETTING, previous)
            raise HistoryStoreError(_(HISTORY_STORE_ERROR))

    def entries(self):
        return [dict(entry, options=dict(entry["options"]), order=list(entry["order"]))
                for entry in self._entries]

    def count(self):
        return len(self._entries)

    def get(self, index):
        entries = self.entries()
        return entries[index] if 0 <= index < len(entries) else None

    def add(self, entry):
        normalized = self._normalized_entry(entry)
        lock = self._lock()
        previous = self._entries
        try:
            self._entries = self._load()
            self._entries.insert(0, normalized)
            self._entries = self._entries[:HISTORY_LIMIT]
            self._store()
        except (HistoryStoreError, TypeError, ValueError, OverflowError):
            self._entries = previous
            raise
        finally:
            lock.unlock()

    def clear(self):
        lock = self._lock()
        previous = self._entries
        try:
            self._entries = []
            self._store()
        except (HistoryStoreError, TypeError, ValueError, OverflowError):
            self._entries = previous
            raise
        finally:
            lock.unlock()


# --------------------------------------------------------------------------- #
#  Mixxx access (without widgets)
# --------------------------------------------------------------------------- #
class MixxxError(Exception):
    """Error to display to the user."""


def list_playlists(db_path):
    """Visible playlists (hidden = 0), through a read-only connection."""
    if not os.path.isfile(db_path):
        raise MixxxError(_("Mixxx database not found: {path}").format(path=db_path))
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            return conn.execute(
                """
                SELECT p.id, p.name, COALESCE(p.locked, 0) AS locked,
                       COUNT(l.id) AS size
                FROM Playlists p
                LEFT JOIN PlaylistTracks pt ON pt.playlist_id = p.id
                LEFT JOIN library l ON l.id = pt.track_id
                WHERE p.hidden = 0
                GROUP BY p.id
                ORDER BY p.name COLLATE NOCASE
                """
            ).fetchall()
    except sqlite3.Error as e:
        raise MixxxError(_("Cannot read: {error}").format(error=e)) from e


def with_playlist(db_path, playlist_id, action):
    """Run action(playlist) and convert CLI sys.exit() to MixxxError."""
    playlist = None
    try:
        playlist = core.MixxxPlaylist(db_path, playlist_id=playlist_id)
        return action(playlist)
    except SystemExit as e:
        raise MixxxError(str(e.code)) from e
    except (sqlite3.Error, OSError) as e:
        raise MixxxError(_("Database error: {error}").format(error=e)) from e
    finally:
        if playlist is not None:
            playlist.conn.close()


def load_tracks(db_path, playlist_id, genre_separator=core.DEFAULT_GENRE_SEPARATOR):
    return with_playlist(
        db_path, playlist_id, lambda pl: pl.read_tracks(genre_separator))


def load_playlist_stats(db_path, playlist_id, config_path,
                        genre_separator=core.DEFAULT_GENRE_SEPARATOR):
    return with_playlist(
        db_path, playlist_id,
        lambda pl: pl.read_stats(config_path, genre_separator))


def default_mixxx_config_path(db_path):
    path = os.path.expanduser(db_path.strip())
    return (os.path.join(os.path.dirname(os.path.abspath(path)), "mixxx.cfg")
            if path else "")


def with_library(db_path, action):
    library = None
    try:
        library = core.MixxxLibrary(db_path)
        return action(library)
    except SystemExit as e:
        raise MixxxError(str(e.code)) from e
    except (sqlite3.Error, OSError) as e:
        raise MixxxError(_("Database error: {error}").format(error=e)) from e
    finally:
        if library is not None:
            library.conn.close()


def load_library_stats(db_path):
    return with_library(db_path, lambda library: library.read_stats())


mixxx_running = core.mixxx_running


def write_library_colors(db_path, mixxx_closed_confirmed=False):
    running = mixxx_running()
    if running:
        raise MixxxError(_("Mixxx is open. Close it before writing library colors."))
    if running is None and not mixxx_closed_confirmed:
        raise MixxxError(_(
            "Mixxx running status is unknown. Confirm that Mixxx is closed before writing."))

    def action(library):
        backup = library.backup()
        result = library.write_key_colors()
        return backup, result

    return with_library(db_path, action)


def is_locked(db_path, playlist_id):
    return any(p["id"] == playlist_id and p["locked"] for p in list_playlists(db_path))


def write_order(db_path, playlist_id, order, create_copy=False,
                mixxx_closed_confirmed=False):
    """Check, back up, then write and return the backup and target playlist."""
    running = mixxx_running()
    if running:
        raise MixxxError(_("Mixxx is open. Close it before writing the playlist."))
    if running is None and not mixxx_closed_confirmed:
        raise MixxxError(_(
            "Mixxx running status is unknown. Confirm that Mixxx is closed before writing."))
    if is_locked(db_path, playlist_id):
        raise MixxxError(_("This playlist is locked in Mixxx."))

    def action(playlist):
        current_tracks = playlist.read_tracks()
        current = {t.pt_id for t in current_tracks}
        if (len(current_tracks) != len(order)
                or current != {t.pt_id for t in order}):
            raise MixxxError(
                _("The playlist has changed since it was loaded. "
                  "Reload it and run the optimization again."))
        backup = playlist.backup()
        if create_copy:
            target_id, target_name = playlist.copy_order(order)
        else:
            playlist.write_order(order)
            target_id, target_name = playlist.playlist_id, playlist.playlist_name
        return backup, target_id, target_name

    return with_playlist(db_path, playlist_id, action)


def ask_write_mode(parent):
    dialog = QMessageBox(parent)
    dialog.setWindowTitle(_("Write to Mixxx"))
    dialog.setIcon(QMessageBox.Icon.Question)
    dialog.setText(_("How should the new order be written to Mixxx?"))
    details = _(
        "Creating a copy leaves the original playlist unchanged. "
        "Write in place replaces its order. "
        "A database backup is created before writing.")
    dialog.setInformativeText(details)
    copy_button = dialog.addButton(
        _("Create a copy"), QMessageBox.ButtonRole.AcceptRole)
    in_place_button = dialog.addButton(
        _("Write in place"), QMessageBox.ButtonRole.DestructiveRole)
    dialog.addButton(QMessageBox.StandardButton.Cancel)
    dialog.setDefaultButton(copy_button)
    dialog.exec()
    selected = dialog.clickedButton()
    if selected is copy_button:
        return "copy"
    if selected is in_place_button:
        return "in_place"
    return None


def confirm_mixxx_closed(parent):
    answer = QMessageBox.question(
        parent, _("Confirm Mixxx is closed"),
        _("Cannot determine whether Mixxx is running.\n"
          "Confirm that Mixxx is closed before writing."),
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No)
    return answer == QMessageBox.StandardButton.Yes


def format_playlist_item(name, size, locked):
    return _("{name} ({size}){locked}").format(
        name=name, size=size, locked=_(" [locked]") if locked else "")


# --------------------------------------------------------------------------- #
#  Background optimization
# --------------------------------------------------------------------------- #
class OptimizeWorker(QThread):
    progress = Signal(int, float)      # iterations, best cost
    succeeded = Signal(object, int)    # order, iterations
    cancelled = Signal()
    failed = Signal(str)

    def __init__(self, pool, weights, start_index, budget, seed, iterations, parent=None):
        super().__init__(parent)
        self.pool = pool
        self.weights = weights
        self.start_index = start_index
        self.budget = budget
        self.seed = seed
        self.iterations = iterations
        self._stop = threading.Event()
        self._last_emit = 0.0

    def stop(self):
        self._stop.set()

    def _on_progress(self, done, cost):
        now = time.monotonic()
        if now - self._last_emit >= 0.1:  # avoid flooding the event loop
            self._last_emit = now
            self.progress.emit(done, cost)

    def run(self):
        try:
            order, done = core.optimize(
                self.pool, self.weights, self.start_index, self.budget,
                self.seed, self.iterations,
                should_stop=self._stop.is_set, on_progress=self._on_progress)
        except core.Cancelled:
            self.cancelled.emit()
        except Exception as e:  # a thread must never fail silently
            self.failed.emit("{}: {}".format(type(e).__name__, e))
        else:
            self.succeeded.emit(order, done)


# --------------------------------------------------------------------------- #
#  Widgets
# --------------------------------------------------------------------------- #
class OrderView(QGroupBox):
    """Table of a track order, with the cost of each transition."""

    HEADERS = ("Track", "Key", "BPM", "Genre", "Rating", "Cost")

    def __init__(self):
        super().__init__()
        self.break_color = BREAK_COLOR
        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.itemSelectionChanged.connect(self.show_selected_cost)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        # Fixed-width Genre: long text would crush the Track column.
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        self.table.setColumnWidth(3, 90)
        self.summary = QLabel("—")
        self.cost_details = QLabel()
        self.cost_details.setWordWrap(True)
        self.cost_details.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.tracks = []
        self.weights = None
        self.threshold = 0.0
        self.selected_pt_id = None
        layout = QVBoxLayout(self)
        layout.addWidget(self.table)
        layout.addWidget(self.cost_details)
        layout.addWidget(self.summary)

    def retranslate(self):
        self.table.setHorizontalHeaderLabels([
            _("Track"), _("Key"), "BPM", _("Genre"), _("Rating"), _("Cost")])
        self.show_selected_cost()

    def show_order(self, tracks, weights, threshold):
        selected_pt_id = self.selected_pt_id
        selected_row = next(
            (row for row, track in enumerate(tracks) if track.pt_id == selected_pt_id),
            None)
        self.tracks = tracks
        self.weights = weights
        self.threshold = threshold
        self.table.blockSignals(True)
        try:
            self.table.clearSelection()
            self.table.setRowCount(len(tracks))
            total, breaks = 0.0, 0
            for row, track in enumerate(tracks):
                cost, is_break = "", False
                if row:
                    value = core.transition_cost(tracks[row - 1], track, weights)
                    total += value
                    cost = "{:.1f}".format(value)
                    is_break = value > threshold
                    breaks += is_break
                texts = (track.label(), track.key_label, core.fmt_bpm(track).strip(),
                         track.genre, str(track.rating), cost)
                for col, text in enumerate(texts):
                    item = QTableWidgetItem(text)
                    item.setToolTip(
                        _("Break with the previous track") if is_break else text)
                    if is_break:
                        item.setForeground(QBrush(self.break_color))
                    self.table.setItem(row, col, item)
            if selected_row is not None:
                self.table.selectRow(selected_row)
        finally:
            self.table.blockSignals(False)
        self.selected_pt_id = selected_pt_id if selected_row is not None else None
        if tracks:
            self.summary.setText(
                _("Total cost: {total:.1f} | breaks: {breaks} | average: {average:.2f}").format(
                    total=total, breaks=breaks,
                    average=total / max(1, len(tracks) - 1)))
        else:
            self.summary.setText("—")
        self.show_selected_cost()

    def clear_selection(self):
        self.selected_pt_id = None
        self.table.clearSelection()
        self.show_selected_cost()

    def show_selected_cost(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows or self.weights is None:
            self.selected_pt_id = None
            self.cost_details.setText(_("Select a track to see its cost details."))
            return
        row = rows[0].row()
        if not 0 <= row < len(self.tracks):
            self.selected_pt_id = None
            self.cost_details.setText(_("Select a track to see its cost details."))
            return
        track = self.tracks[row]
        self.selected_pt_id = track.pt_id
        if row == 0:
            self.cost_details.setText(
                _("The first track has no incoming transition cost."))
            return
        previous = self.tracks[row - 1]
        parts = core.transition_cost_breakdown(previous, track, self.weights)
        total = sum(part[2] for part in parts.values())
        lines = [
            _("Transition: {previous} → {track}").format(
                previous=previous.label(), track=track.label()),
            _("Total cost: {total:.2f}").format(total=total),
        ]
        values = (
            ("key", _("Key"), previous.key_label, track.key_label),
            ("bpm", "BPM", core.fmt_bpm(previous).strip(), core.fmt_bpm(track).strip()),
            ("genre", _("Genre"), previous.genre or "—", track.genre or "—"),
            ("rating", _("Rating"), str(previous.rating), str(track.rating)),
        )
        for name, component, before, after in values:
            value, weight, contribution = parts[name]
            lines.append(
                _("{component} ({previous} → {current}): {value:.2f} × weight {weight:g} = {cost:.2f}").format(
                    component=component, previous=before, current=after,
                    value=value, weight=weight, cost=contribution))
        self.cost_details.setText("\n".join(lines))


def spin(value, maximum, step=0.1, minimum=0.0, suffix=""):
    box = QDoubleSpinBox()
    box.setRange(minimum, maximum)
    box.setSingleStep(step)
    box.setValue(value)
    box.setSuffix(suffix)
    return box


def option_spin(field, step=0.1, suffix=""):
    minimum, maximum = PRESET_RANGES[field]
    return spin(PRESET_DEFAULTS[field], maximum, step, minimum, suffix)


class StatisticsTableItem(QTableWidgetItem):
    def __lt__(self, other):
        return (self.data(Qt.ItemDataRole.UserRole) <
                other.data(Qt.ItemDataRole.UserRole))


class PlaylistStatisticsPage(QWidget):
    def __init__(self):
        super().__init__()
        self.db_path = ""
        self.config_path = ""
        self.genre_separator = core.DEFAULT_GENRE_SEPARATOR
        self.playlist_id = None
        self.playlist_name = ""
        self.stats = None
        self.error_message = ""

        self.description = QLabel()
        self.description.setWordWrap(True)
        self.playlist_label = QLabel()
        self.playlist_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.refresh_button = QPushButton()

        self.summary_box = QGroupBox()
        form = QFormLayout(self.summary_box)
        self.stat_labels = []
        self.stat_values = []
        for _row in range(14):
            label = QLabel()
            value = QLabel()
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(label, value)
            self.stat_labels.append(label)
            self.stat_values.append(value)

        self.tabs = QTabWidget()
        self.key_table = self.make_table(4, 0)
        self.tabs.addTab(self.key_table, "")
        distributions = QWidget()
        distribution_layout = QHBoxLayout(distributions)
        self.genre_box = QGroupBox()
        genre_layout = QVBoxLayout(self.genre_box)
        self.genre_note = QLabel()
        self.genre_note.setWordWrap(True)
        genre_layout.addWidget(self.genre_note)
        self.genre_table = self.make_table(3, 0)
        self.genre_table.horizontalHeader().setSortIndicator(
            1, Qt.SortOrder.DescendingOrder)
        genre_layout.addWidget(self.genre_table)
        distribution_layout.addWidget(self.genre_box)
        self.rating_box = QGroupBox()
        rating_layout = QVBoxLayout(self.rating_box)
        self.rating_table = self.make_table(3, 0)
        rating_layout.addWidget(self.rating_table)
        distribution_layout.addWidget(self.rating_box)
        self.tabs.addTab(distributions, "")
        self.transition_table = self.make_table(7, 1)
        self.tabs.addTab(self.transition_table, "")

        self.result_label = QLabel()
        self.result_label.setWordWrap(True)
        self.result_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        layout = QVBoxLayout(self)
        layout.addWidget(self.description)
        layout.addWidget(self.playlist_label)
        layout.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self.summary_box)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(self.result_label)

    @staticmethod
    def make_table(columns, stretch_column):
        table = QTableWidget(0, columns)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(stretch_column, QHeaderView.ResizeMode.Stretch)
        header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        table.setSortingEnabled(True)
        return table

    @staticmethod
    def set_row(table, row, values, numeric=(), sort_values=None):
        if sort_values is None:
            sort_values = values
        for column, text in enumerate(values):
            item = StatisticsTableItem(str(text))
            sort_value = sort_values[column]
            if isinstance(sort_value, str):
                sort_value = sort_value.casefold()
            item.setData(Qt.ItemDataRole.UserRole, sort_value)
            if column in numeric:
                item.setTextAlignment(
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            table.setItem(row, column, item)

    def retranslate(self):
        self.description.setText(_(
            "Statistics use the saved playlist order and count repeated entries. "
            "AutoDJ time is an estimate at normal playback rate with available "
            "audio files, without manual seeks or live edits, and uses raw cue "
            "positions without beat-grid quantization; the last track plays to "
            "its stored end."))
        self.refresh_button.setText(_("Refresh statistics"))
        self.summary_box.setTitle(_("Playlist overview"))
        labels = (
            _("Playlist entries"), _("Total track time"),
            _("Estimated AutoDJ time"), _("Track time − AutoDJ time"),
            _("Average entry time"), _("BPM (min / average / max)"),
            _("Missing metadata"), _("Intro / outro / hotcue coverage"),
            _("AutoDJ transition mode"), _("Fixed transition time"),
            _("First-track cue recall"), _("Short entries skipped by AutoDJ"),
            _("Total crossfade / silence"), _("Unique genres"))
        for label, text in zip(self.stat_labels, labels):
            label.setText(text)
        self.key_table.setHorizontalHeaderLabels([
            _("Key"), _("Entries"), _("Percentage"), _("Track time")])
        self.genre_table.setHorizontalHeaderLabels([
            _("Genre"), _("Entries"), _("Percentage")])
        self.rating_table.setHorizontalHeaderLabels([
            _("Rating"), _("Entries"), _("Percentage")])
        self.transition_table.setHorizontalHeaderLabels([
            "#", _("Transition"), _("Overlap"), _("Gap"),
            _("Outgoing fade"), _("Incoming start"), _("Basis")])
        self.genre_box.setTitle(_("Genres"))
        self.genre_note.setText(_(
            "Individual genres are counted at most once per entry. "
            "Percentages use total entries and can total more than 100 %."))
        self.rating_box.setTitle(_("Ratings"))
        self.tabs.setTabText(0, _("Harmonic keys"))
        self.tabs.setTabText(1, _("Genres and ratings"))
        self.tabs.setTabText(2, _("AutoDJ transitions"))
        self.render_playlist()
        if self.error_message and self.playlist_id is not None:
            self.refresh_stats()
        else:
            self.render_stats()
            self.render_result()

    def render_playlist(self):
        if self.playlist_id is None:
            self.playlist_label.setText(
                _("No playlist selected. Select one in Playlist optimizer."))
        else:
            self.playlist_label.setText(
                _("Playlist: {name}").format(name=self.playlist_name))

    def set_playlist(self, db_path, playlist_id, playlist_name, config_path,
                     genre_separator):
        self.db_path = os.path.expanduser(db_path.strip())
        self.config_path = os.path.expanduser(config_path.strip())
        self.genre_separator = core.normalize_genre_separator(genre_separator)
        self.playlist_id = playlist_id
        self.playlist_name = playlist_name
        self.stats = None
        self.error_message = ""
        self.render_playlist()
        self.render_stats()
        self.render_result()

    def set_config_path(self, config_path):
        self.config_path = os.path.expanduser(config_path.strip())
        self.stats = None
        self.error_message = ""
        self.render_stats()
        self.render_result()

    def set_genre_separator(self, separator):
        self.genre_separator = core.normalize_genre_separator(separator)
        self.stats = None
        self.error_message = ""
        self.render_stats()
        self.render_result()

    def activate(self):
        if self.stats is None and self.playlist_id is not None:
            self.refresh_stats()

    def refresh_stats(self):
        if not self.db_path or self.playlist_id is None:
            self.stats = None
            self.error_message = ""
            self.render_stats()
            self.render_result()
            return
        try:
            self.stats = load_playlist_stats(
                self.db_path, self.playlist_id, self.config_path,
                self.genre_separator)
        except MixxxError as e:
            self.stats = None
            self.error_message = str(e)
        else:
            self.error_message = ""
        self.render_stats()
        self.render_result()

    def render_result(self):
        if self.error_message:
            self.result_label.setText(self.error_message)
            return
        notes = []
        if self.stats is not None:
            stats = self.stats
            if not stats.settings.loaded:
                notes.append(_(
                    "Configuration file not found; using Mixxx defaults for "
                    "AutoDJ and first-track cue recall."))
            if not stats.cues_supported:
                notes.append(_(
                    "The database has no usable cues table; cue-based timing "
                    "is unavailable."))
            if stats.cue_sample_rate_missing:
                notes.append(ngettext(
                    "{count} track has cues but no valid sample rate; its cue times are unavailable.",
                    "{count} tracks have cues but no valid sample rate; their cue times are unavailable.",
                    stats.cue_sample_rate_missing).format(
                        count=stats.cue_sample_rate_missing))
            if stats.skipped_short_tracks:
                notes.append(ngettext(
                    "{count} entry shorter than 0.2 seconds is skipped in the AutoDJ estimate.",
                    "{count} entries shorter than 0.2 seconds are skipped in the AutoDJ estimate.",
                    stats.skipped_short_tracks).format(
                        count=stats.skipped_short_tracks))
        self.result_label.setText("\n".join(notes))

    def render_stats(self):
        tables = (self.key_table, self.genre_table,
                  self.rating_table, self.transition_table)
        sort_states = [
            (table, table.horizontalHeader().sortIndicatorSection(),
             table.horizontalHeader().sortIndicatorOrder())
            for table in tables
        ]
        for table in tables:
            table.setSortingEnabled(False)
        try:
            self._render_stats()
        finally:
            for table, column, order in sort_states:
                table.setSortingEnabled(True)
                table.sortItems(column, order)

    def _render_stats(self):
        if self.stats is None:
            for value in self.stat_values:
                value.setText("—")
            for table in (self.key_table, self.genre_table,
                          self.rating_table, self.transition_table):
                table.setRowCount(0)
            return
        stats = self.stats
        settings = stats.settings
        entries = ngettext(
            "{count} entry ({unique} unique)",
            "{count} entries ({unique} unique)", stats.total_tracks).format(
                count=stats.total_tracks, unique=stats.unique_tracks)
        difference_sign = "+" if stats.duration_difference >= 0.0 else "−"
        difference = _("{sign}{duration}").format(
            sign=difference_sign,
            duration=core.format_duration(abs(stats.duration_difference)))
        if stats.bpm_average is None:
            bpm = "—"
        else:
            bpm = _("{minimum:.1f} / {average:.1f} / {maximum:.1f} BPM").format(
                minimum=stats.bpm_minimum, average=stats.bpm_average,
                maximum=stats.bpm_maximum)
        missing = _(
            "Artist: {artist} | Title: {title} | Genre: {genre} | "
            "Rating: {rating} | Key: {key} | BPM: {bpm} | Duration: {duration}"
        ).format(**stats.missing_counts)
        coverage = _(
            "Intro: {intro} ({intro_complete} complete) | "
            "Outro: {outro} ({outro_complete} complete) | Hotcues: {hotcues}"
        ).format(
            intro=stats.intro_tracks, intro_complete=stats.complete_intro_tracks,
            outro=stats.outro_tracks, outro_complete=stats.complete_outro_tracks,
            hotcues=stats.hotcue_tracks)
        if settings.mode in AUTO_DJ_MODE_LABELS:
            mode = _(AUTO_DJ_MODE_LABELS[settings.mode])
        else:
            mode = _("Unknown mode ({mode}); Full Track behavior").format(
                mode=settings.mode)
        if settings.cue_recall in CUE_RECALL_LABELS:
            cue_recall = _(CUE_RECALL_LABELS[settings.cue_recall])
        else:
            cue_recall = _("Unknown cue recall ({mode}); Beginning").format(
                mode=settings.cue_recall)
        skipped = ngettext(
            "{count} entry", "{count} entries", stats.skipped_short_tracks).format(
                count=stats.skipped_short_tracks)
        values = (
            entries,
            core.format_duration(stats.total_duration),
            core.format_duration(stats.autodj_duration),
            difference,
            core.format_duration(stats.average_duration),
            bpm,
            missing,
            coverage,
            mode,
            _("{seconds:g} s").format(seconds=settings.transition),
            cue_recall,
            skipped,
            _("{overlap} / {gap}").format(
                overlap=core.format_duration(stats.total_overlap),
                gap=core.format_duration(stats.total_gap)),
            str(stats.unique_genres),
        )
        for value, text in zip(self.stat_values, values):
            value.setText(text)
        self.render_keys(stats)
        self.render_genres(stats)
        self.render_ratings(stats)
        self.render_transitions(stats)

    def render_keys(self, stats: core.PlaylistStats):
        keys: list[tuple[Optional[int], str]] = [
            (core.key_list.index(label), label)
            for number in range(1, 13)
            for label in ("{}A".format(number), "{}B".format(number))
        ]
        keys.append((None, _("No key")))
        self.key_table.setRowCount(len(keys))
        missing_duration = stats.total_duration - sum(stats.key_durations.values())
        for row, (key_id, label) in enumerate(keys):
            count = (stats.key_counts.get(key_id, 0) if key_id is not None
                     else stats.missing_tracks)
            duration = (stats.key_durations.get(key_id, 0.0) if key_id is not None
                        else missing_duration)
            percentage = stats.percentage(count)
            self.set_row(
                self.key_table, row,
                (label, count, "{:.1f} %".format(percentage),
                 core.format_duration(duration)),
                numeric=(1, 2, 3),
                sort_values=(row, count, percentage, duration))

    def render_genres(self, stats: core.PlaylistStats):
        genres = sorted(
            stats.genre_counts.items(), key=lambda item: (-item[1], item[0].casefold()))
        self.genre_table.setRowCount(len(genres))
        for row, (genre, count) in enumerate(genres):
            label = genre or _("No genre")
            percentage = stats.percentage(count)
            self.set_row(
                self.genre_table, row,
                (label, count, "{:.1f} %".format(percentage)),
                numeric=(1, 2),
                sort_values=(label, count, percentage))

    def render_ratings(self, stats: core.PlaylistStats):
        ratings = sorted(stats.rating_counts.items())
        self.rating_table.setRowCount(len(ratings))
        for row, (rating, count) in enumerate(ratings):
            label = (_("Unrated") if rating <= 0 else ngettext(
                "{count} star", "{count} stars", rating).format(count=rating))
            percentage = stats.percentage(count)
            self.set_row(
                self.rating_table, row,
                (label, count, "{:.1f} %".format(percentage)),
                numeric=(1, 2),
                sort_values=(rating, count, percentage))

    def render_transitions(self, stats: core.PlaylistStats):
        transitions = stats.transitions
        self.transition_table.setRowCount(len(transitions))
        for row, transition in enumerate(transitions, start=1):
            values = transition
            basis = _("Intro/outro") if values["cue_based"] else _("Fixed time")
            transition_label = _("{previous} → {track}").format(
                previous=values["from_track"].label(),
                track=values["to_track"].label())
            self.set_row(
                self.transition_table, row - 1,
                (row,
                 transition_label,
                 _("{seconds:.2f} s").format(seconds=values["overlap"]),
                 _("{seconds:.2f} s").format(seconds=values["gap"]),
                 _("{begin:.2f} – {end:.2f} s").format(
                     begin=values["fade_begin"], end=values["fade_end"]),
                 _("{start:.2f} s").format(start=values["to_start"]),
                 basis),
                numeric=(0, 2, 3, 4, 5),
                sort_values=(
                    row, transition_label, values["overlap"], values["gap"],
                    (values["fade_begin"], values["fade_end"]),
                    values["to_start"], basis))


class LibraryUtilitiesPage(QWidget):
    error = Signal(str)

    def __init__(self):
        super().__init__()
        self.db_path = ""
        self.stats = None
        self.optimizer_busy = False
        self.result_state = (None, {})

        self.description = QLabel()
        self.description.setWordWrap(True)
        self.refresh_button = QPushButton()
        self.apply_button = QPushButton()
        buttons = QHBoxLayout()
        buttons.addWidget(self.refresh_button)
        buttons.addWidget(self.apply_button)
        buttons.addStretch(1)

        self.stats_box = QGroupBox()
        stats_layout = QVBoxLayout(self.stats_box)
        form = QFormLayout()
        stats_layout.addLayout(form)
        self.stat_labels = []
        self.stat_values = []
        for _row in range(4):
            label = QLabel()
            value = QLabel()
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(label, value)
            self.stat_labels.append(label)
            self.stat_values.append(value)

        self.key_table = QTableWidget(0, 4)
        self.key_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.key_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.key_table.setAlternatingRowColors(True)
        header = self.key_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.key_table.setColumnWidth(1, 180)
        self.key_table.setMaximumWidth(640)
        self.key_table.verticalHeader().setVisible(False)
        stats_layout.addWidget(self.key_table)

        self.result_label = QLabel()
        self.result_label.setWordWrap(True)
        self.result_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        layout = QVBoxLayout(self)
        layout.addWidget(self.description)
        layout.addLayout(buttons)
        layout.addWidget(self.stats_box, 1)
        layout.addWidget(self.result_label)

    def retranslate(self):
        self.description.setText(_(
            "Statistics include every visible track in the Mixxx library. "
            "Harmonic colors follow the Camelot wheel; applying them clears "
            "the color of tracks without a valid key."))
        self.refresh_button.setText(_("Refresh statistics"))
        self.apply_button.setText(_("Apply harmonic colors…"))
        self.stats_box.setTitle(_("Library statistics"))
        self.key_table.setHorizontalHeaderLabels([
            _("Key"), _("Color"), _("Tracks"), _("Percentage")])
        self.render_stats()
        self.render_result()
        self.update_buttons()

    @staticmethod
    def qt_color(code):
        return QColor.fromRgb((code >> 16) & 0xff, (code >> 8) & 0xff, code & 0xff)

    def render_stats(self):
        labels = (
            _("Total tracks"), _("Total length"),
            _("With harmonic key"), _("Without harmonic key"))
        for label, text in zip(self.stat_labels, labels):
            label.setText(text)
        if self.stats is None:
            for value in self.stat_values:
                value.setText("—")
            self.key_table.setRowCount(0)
            return

        stats = self.stats
        count_text = ngettext(
            "{count} track", "{count} tracks", stats.total_tracks).format(
                count=stats.total_tracks)
        percentage_text = _("{count} ({percent:.1f} %)")
        values = (
            count_text,
            core.format_duration(stats.total_duration),
            percentage_text.format(
                count=stats.keyed_tracks,
                percent=stats.percentage(stats.keyed_tracks)),
            percentage_text.format(
                count=stats.missing_tracks,
                percent=stats.percentage(stats.missing_tracks)),
        )
        for value, text in zip(self.stat_values, values):
            value.setText(text)

        keys: list[tuple[Optional[int], str]] = [
            (core.key_list.index(label), label)
            for number in range(1, 13)
            for label in ("{}A".format(number), "{}B".format(number))
        ]
        keys.append((None, _("No key")))
        self.key_table.setRowCount(len(keys))
        for row, (key_id, label) in enumerate(keys):
            count = (stats.key_counts.get(key_id, 0) if key_id is not None
                     else stats.missing_tracks)
            values = (label, "", str(count), "{:.1f} %".format(stats.percentage(count)))
            items = []
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if column >= 2:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                items.append(item)
                self.key_table.setItem(row, column, item)
            code = core.harmonic_color(key_id) if key_id is not None else None
            color_item = items[1]
            if code is None:
                color_item.setText("—")
                color_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                continue
            color = self.qt_color(code)
            red, green, blue = color.red(), color.green(), color.blue()
            luminance = 0.299 * red + 0.587 * green + 0.114 * blue
            foreground = (QColor(0, 0, 0) if luminance > 150
                          else QColor(255, 255, 255))
            color_item.setText("#{:06X}".format(code))
            color_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            color_item.setBackground(QBrush(color))
            color_item.setForeground(QBrush(foreground))

    def set_result(self, message_key=None, **args):
        self.result_state = (message_key, args)
        self.render_result()

    def render_result(self):
        key, args = self.result_state
        if key is None:
            self.result_label.clear()
        elif key == "raw":
            self.result_label.setText(args["message"])
        else:
            self.result_label.setText(_(key).format(**args))

    def set_database(self, db_path):
        self.db_path = os.path.expanduser(db_path.strip())
        self.stats = None
        self.set_result()
        self.refresh_stats()

    def activate(self):
        if self.stats is None and not self.optimizer_busy:
            self.refresh_stats()

    def refresh_stats(self):
        try:
            self.stats = load_library_stats(self.db_path)
        except MixxxError as e:
            self.stats = None
            self.set_result("raw", message=str(e))
        else:
            self.set_result()
        self.render_stats()
        self.update_buttons()

    def set_optimizer_busy(self, busy):
        self.optimizer_busy = busy
        self.update_buttons()

    def update_buttons(self):
        available = bool(self.db_path) and not self.optimizer_busy
        self.refresh_button.setEnabled(available)
        supported = self.stats is not None and self.stats.color_supported
        self.apply_button.setEnabled(available and supported)
        self.apply_button.setToolTip(
            "" if supported else _("This Mixxx database does not support track colors."))

    def apply_colors(self):
        if not self.apply_button.isEnabled():
            return
        running = mixxx_running()
        if running:
            self.error.emit(_("Mixxx is open. Close it before writing library colors."))
            return
        question = _(
            "Apply harmonic colors to the entire Mixxx library?\n"
            "Tracks without a valid key will have their color cleared.\n"
            "A database backup is created before writing.")
        answer = QMessageBox.question(self, _("Apply harmonic colors"), question)
        if answer != QMessageBox.StandardButton.Yes:
            return
        confirmed = False
        if running is None:
            if not confirm_mixxx_closed(self):
                return
            confirmed = True
        try:
            backup, result = write_library_colors(
                self.db_path, mixxx_closed_confirmed=confirmed)
        except MixxxError as e:
            self.set_result("raw", message=str(e))
            self.error.emit(str(e))
            return
        self.set_result(N_(
            "Library colors updated: {changed} changed, {colored} colored, "
            "{cleared} cleared.\nBackup: {backup}"),
            backup=backup, **result)


class SettingsPage(QWidget):
    def __init__(self, db_path, config_path, genre_separator):
        super().__init__()
        self.db_edit = QLineEdit(db_path)
        self.browse_button = QPushButton()
        self.reload_button = QPushButton()
        db_row = QHBoxLayout()
        db_row.addWidget(self.db_edit, 1)
        db_row.addWidget(self.browse_button)
        db_row.addWidget(self.reload_button)
        self.database_box = QGroupBox()
        database_layout = QVBoxLayout(self.database_box)
        database_layout.addLayout(db_row)

        self.config_edit = QLineEdit(config_path)
        self.browse_config_button = QPushButton()
        config_row = QHBoxLayout()
        config_row.addWidget(self.config_edit, 1)
        config_row.addWidget(self.browse_config_button)
        self.configuration_box = QGroupBox()
        configuration_layout = QVBoxLayout(self.configuration_box)
        configuration_layout.addLayout(config_row)

        self.genre_separator_label = QLabel()
        self.genre_separator_edit = QLineEdit(genre_separator)
        self.genre_separator_edit.setMaximumWidth(80)
        self.genre_separator_apply = QPushButton()
        genre_row = QHBoxLayout()
        genre_row.addWidget(self.genre_separator_edit)
        genre_row.addWidget(self.genre_separator_apply)
        genre_row.addStretch(1)
        self.genre_box = QGroupBox()
        genre_layout = QFormLayout(self.genre_box)
        genre_layout.addRow(self.genre_separator_label, genre_row)

        self.theme_box = QGroupBox()
        self.theme_layout = QVBoxLayout(self.theme_box)
        self.language_box = QGroupBox()
        self.language_layout = QVBoxLayout(self.language_box)
        layout = QVBoxLayout(self)
        layout.addWidget(self.database_box)
        layout.addWidget(self.configuration_box)
        layout.addWidget(self.genre_box)
        layout.addWidget(self.theme_box)
        layout.addWidget(self.language_box)
        layout.addStretch(1)

    @staticmethod
    def _add_action(layout, action):
        button = QToolButton()
        button.setDefaultAction(action)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        layout.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)

    def add_theme_action(self, action):
        self._add_action(self.theme_layout, action)

    def add_language_action(self, action):
        self._add_action(self.language_layout, action)

    def retranslate(self):
        self.database_box.setTitle(_("Mixxx database"))
        self.browse_button.setText(_("Browse…"))
        self.reload_button.setText(_("Reload"))
        self.configuration_box.setTitle(_("Mixxx configuration"))
        self.browse_config_button.setText(_("Browse…"))
        self.genre_box.setTitle(_("Genres"))
        self.genre_separator_label.setText(_("Separator"))
        self.genre_separator_edit.setToolTip(_(
            "Character used to separate multiple genres in track metadata."))
        self.genre_separator_apply.setText(_("Apply"))
        self.theme_box.setTitle(_("Theme"))
        self.language_box.setTitle(_("Language"))


class MainWindow(QMainWindow):
    def __init__(self, db_path=DEFAULT_DB, settings=None):
        super().__init__()
        self.setWindowTitle("Automixxx")
        self.setWindowIcon(application_icon())
        self.resize(1280, 780)
        self.playlist_id = None
        self.tracks = []
        self.new_order = []
        self.worker = None
        self.started_at = 0.0
        self.warning_state = (None, {})
        self.result_state = (None, {})
        self.run_context = None
        self.config_db_path = os.path.expanduser(db_path.strip())
        self.config_path = default_mixxx_config_path(db_path)

        self.settings = settings if settings is not None else create_settings()
        self.genre_separator = core.normalize_genre_separator(
            self.settings.value(
                GENRE_SEPARATOR_SETTING, core.DEFAULT_GENRE_SEPARATOR))
        self.preset_manager = OptimizationPresetManager(self.settings)
        self.history_manager = OptimizationHistoryManager(self.settings)
        i18n.set_language(self.settings.value("language", i18n.SYSTEM))
        self.language_choice = i18n.requested_language

        self._build_ui(db_path)
        self.reload_presets()
        self.reload_history()
        self.retranslate_ui()
        self._connect()
        self.apply_theme(self.settings.value("theme", themes.SYSTEM))
        self.reload_playlists()

    # ---- construction ---------------------------------------------------- #
    def _build_ui(self, db_path):
        self.filter_edit = QLineEdit()
        self.filter_edit.setClearButtonEnabled(True)
        self.playlist_list = QListWidget()

        self.source_box = QGroupBox()
        source = QVBoxLayout(self.source_box)
        source.addWidget(self.filter_edit)
        source.addWidget(self.playlist_list)

        self.start_combo = QComboBox()
        self.start_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.start_combo.setMinimumContentsLength(18)
        self.time_spin = option_spin("duration", 5.0, " s")
        self.seed_edit = QLineEdit()
        self.copy_seed_button = QPushButton()
        self.key_spin = option_spin("key")
        self.bpm_spin = option_spin("bpm")
        self.genre_spin = option_spin("genre")
        self.rating_spin = option_spin("rating")
        self.threshold_spin = option_spin("threshold", 0.5)
        self.history_label = QLabel()
        self.history_combo = QComboBox()
        self.history_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.history_combo.setMinimumContentsLength(18)
        self.clear_history_button = QPushButton()
        self.options_box = QGroupBox()
        form = QFormLayout(self.options_box)
        self.preset_label = QLabel()
        self.preset_combo = QComboBox()
        self.save_preset_button = QPushButton()
        self.delete_preset_button = QPushButton()
        preset_controls = QWidget()
        preset_row = QHBoxLayout(preset_controls)
        preset_row.setContentsMargins(0, 0, 0, 0)
        preset_row.addWidget(self.preset_combo, 1)
        preset_row.addWidget(self.save_preset_button)
        preset_row.addWidget(self.delete_preset_button)
        form.addRow(self.preset_label, preset_controls)
        seed_controls = QWidget()
        seed_row = QHBoxLayout(seed_controls)
        seed_row.setContentsMargins(0, 0, 0, 0)
        seed_row.addWidget(self.seed_edit, 1)
        seed_row.addWidget(self.copy_seed_button)
        self.option_labels = []
        for widget in (self.start_combo, self.time_spin, seed_controls,
                       self.key_spin, self.bpm_spin, self.genre_spin,
                       self.rating_spin, self.threshold_spin):
            label = QLabel()
            form.addRow(label, widget)
            self.option_labels.append(label)
        history_controls = QWidget()
        history_row = QHBoxLayout(history_controls)
        history_row.setContentsMargins(0, 0, 0, 0)
        history_row.addWidget(self.history_combo, 1)
        history_row.addWidget(self.clear_history_button)
        form.addRow(self.history_label, history_controls)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(self.source_box, 1)
        left_layout.addWidget(self.options_box)

        self.current_view = OrderView()
        self.new_view = OrderView()
        tables = QSplitter(Qt.Orientation.Horizontal)
        tables.addWidget(self.current_view)
        tables.addWidget(self.new_view)

        self.warning_label = QLabel()
        self.warning_label.setWordWrap(True)
        self.result_label = QLabel()
        self.result_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(False)
        self.optimize_button = QPushButton()
        self.stop_button = QPushButton()
        self.write_button = QPushButton()
        actions = QHBoxLayout()
        actions.addWidget(self.optimize_button)
        actions.addWidget(self.stop_button)
        actions.addWidget(self.progress_bar, 1)
        actions.addWidget(self.write_button)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.addWidget(self.warning_label)
        right_layout.addWidget(tables, 1)
        right_layout.addWidget(self.result_label)
        right_layout.addLayout(actions)

        root = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(left)
        root.addWidget(right)
        root.setStretchFactor(1, 1)
        root.setSizes([320, 960])
        self.optimizer_page = root

        self.activity_ribbon = QToolBar()
        self.activity_ribbon.setObjectName("activityRibbon")
        self.activity_ribbon.setMovable(False)
        self.activity_ribbon.setFloatable(False)
        self.activity_ribbon.setContextMenuPolicy(
            Qt.ContextMenuPolicy.PreventContextMenu)
        self.activity_ribbon.setIconSize(QSize(40, 40))
        self.activity_ribbon.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.activity_ribbon.setStyleSheet("""
            QToolBar#activityRibbon {
                background: palette(window);
                border-bottom: 1px solid palette(mid);
                padding: 6px 10px;
                spacing: 8px;
            }
            QToolBar#activityRibbon QToolButton {
                background: palette(alternate-base);
                color: palette(window-text);
                border: 1px solid palette(mid);
                border-radius: 4px;
                min-width: 180px;
                min-height: 76px;
                padding: 6px 14px;
                font-size: 14px;
                font-weight: bold;
            }
            QToolBar#activityRibbon QToolButton:hover {
                background: palette(button);
                border-color: palette(link);
            }
            QToolBar#activityRibbon QToolButton:checked {
                background: palette(highlight);
                color: palette(highlighted-text);
                border-color: palette(highlight);
            }
            QToolBar#activityRibbon QToolButton:focus {
                border-color: palette(link);
            }
        """)
        self.activity_group = QActionGroup(self)
        self.activity_group.setExclusive(True)
        self.activity_stack = QStackedWidget()
        self.activity_pages = {}
        self.activity_actions = {}
        self.activity_title_keys = {}
        self.add_activity(
            "optimizer", N_("Playlist optimizer"), self.optimizer_page,
            QIcon(str(ICON_PATH.with_name("playlist-optimizer.svg"))))
        self.statistics_page = PlaylistStatisticsPage()
        self.add_activity("statistics", N_("Playlist statistics"), self.statistics_page)
        self.library_page = LibraryUtilitiesPage()
        self.add_activity(
            "library", N_("Mixxx library utilities"), self.library_page,
            QIcon(str(ICON_PATH.with_name("library-utilities.svg"))))
        self.harmonic_page = harmonic_wheel.HarmonicWheelPage()
        self.add_activity(
            "harmonic", N_("Harmonic wheel"), self.harmonic_page,
            QIcon(str(harmonic_wheel.HARMONIC_WHEEL_PATH)))
        self.settings_page = SettingsPage(
            db_path, self.config_path, self.genre_separator)
        self.db_edit = self.settings_page.db_edit
        self.browse_button = self.settings_page.browse_button
        self.reload_button = self.settings_page.reload_button
        self.config_edit = self.settings_page.config_edit
        self.browse_config_button = self.settings_page.browse_config_button
        self.genre_separator_edit = self.settings_page.genre_separator_edit
        self.genre_separator_apply = self.settings_page.genre_separator_apply
        self._build_settings_actions()
        self.add_activity("settings", N_("Settings"), self.settings_page)
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.activity_ribbon)
        layout.addWidget(self.activity_stack, 1)
        self.setCentralWidget(central)

    def add_activity(self, name, title_key, page, icon=None):
        if icon is None:
            icon = self.style().standardIcon(
                QStyle.StandardPixmap.SP_FileDialogContentsView)
        self.activity_pages[name] = page
        self.activity_title_keys[name] = title_key
        index = self.activity_stack.addWidget(page)
        action = QAction(icon, _(title_key), self)
        action.setData(name)
        action.setCheckable(True)
        action.setToolTip(_(title_key))
        self.activity_actions[name] = action
        self.activity_group.addAction(action)
        self.activity_ribbon.addAction(action)
        if index == 0:
            action.setChecked(True)
        return page

    def on_activity_action(self, action):
        page = self.activity_pages.get(action.data())
        if page is not None:
            self.activity_stack.setCurrentWidget(page)

    def on_activity_changed(self, index):
        page = self.activity_stack.widget(index)
        if page is None:
            return
        name = next(
            name for name, candidate in self.activity_pages.items()
            if candidate is page)
        self.activity_actions[name].setChecked(True)
        activate = getattr(page, "activate", None)
        if activate is not None:
            activate()

    def _build_settings_actions(self):
        self.theme_group = QActionGroup(self)
        self.theme_actions = {}
        for name in [themes.SYSTEM] + list(themes.THEMES):
            action = QAction("", self)
            action.setCheckable(True)
            action.setData(name)
            self.theme_group.addAction(action)
            self.theme_actions[name] = action
            self.settings_page.add_theme_action(action)
        self.language_group = QActionGroup(self)
        self.language_actions = {}
        for name in [i18n.SYSTEM] + i18n.available_languages():
            action = QAction("", self)
            action.setCheckable(True)
            action.setData(name)
            self.language_group.addAction(action)
            self.language_actions[name] = action
            self.settings_page.add_language_action(action)

    def _connect(self):
        self.theme_group.triggered.connect(self.choose_theme)
        self.language_group.triggered.connect(self.choose_language)
        self.activity_group.triggered.connect(self.on_activity_action)
        self.activity_stack.currentChanged.connect(self.on_activity_changed)
        self.statistics_page.refresh_button.clicked.connect(
            self.statistics_page.refresh_stats)
        self.library_page.error.connect(self.show_error)
        self.library_page.refresh_button.clicked.connect(self.library_page.refresh_stats)
        self.library_page.apply_button.clicked.connect(self.library_page.apply_colors)
        self.harmonic_page.mode_group.idClicked.connect(
            self.harmonic_page.set_mode_index)
        self.harmonic_page.clear_button.clicked.connect(
            self.harmonic_page.clear_selection)
        self.harmonic_page.wheel.keyActivated.connect(
            self.harmonic_page.select_key)
        self.harmonic_page.wheel.cleared.connect(
            self.harmonic_page.clear_selection)
        self.browse_button.clicked.connect(self.browse_db)
        self.reload_button.clicked.connect(self.reload_playlists)
        self.db_edit.returnPressed.connect(self.reload_playlists)
        self.browse_config_button.clicked.connect(self.browse_config)
        self.config_edit.returnPressed.connect(self.apply_config_path)
        self.genre_separator_apply.clicked.connect(self.change_genre_separator)
        self.genre_separator_edit.returnPressed.connect(self.change_genre_separator)
        self.filter_edit.textChanged.connect(self.apply_filter)
        self.playlist_list.currentItemChanged.connect(self.select_playlist)
        self.preset_combo.activated.connect(self.apply_preset)
        self.preset_combo.currentIndexChanged.connect(self.update_preset_buttons)
        self.save_preset_button.clicked.connect(self.save_preset)
        self.delete_preset_button.clicked.connect(self.delete_preset)
        self.copy_seed_button.clicked.connect(self.copy_seed)
        self.seed_edit.textChanged.connect(self.update_seed_buttons)
        self.history_combo.activated.connect(self.apply_history)
        self.clear_history_button.clicked.connect(self.clear_history)
        self.optimize_button.clicked.connect(self.start_optimization)
        self.stop_button.clicked.connect(self.stop_optimization)
        self.write_button.clicked.connect(self.confirm_write)
        for box in (self.key_spin, self.bpm_spin, self.genre_spin,
                    self.rating_spin, self.threshold_spin):
            box.valueChanged.connect(self.refresh_views)

    def retranslate_ui(self):
        for name, title_key in self.activity_title_keys.items():
            page = self.activity_pages[name]
            action = self.activity_actions[name]
            action.setText(_(title_key))
            action.setToolTip(_(title_key))
            retranslate = getattr(page, "retranslate", None)
            if retranslate is not None:
                retranslate()
        self.filter_edit.setPlaceholderText(_("Filter playlists…"))
        self.source_box.setTitle(_("Playlists"))
        self.seed_edit.setPlaceholderText(_("random"))
        self.seed_edit.setToolTip(
            _("SEED or SEED-ITERATIONS, like --seed. With an iteration count, "
              "the duration is ignored."))
        self.copy_seed_button.setText(_("Copy seed"))
        self.copy_seed_button.setToolTip(
            _("Copy the complete seed, including its iteration count."))
        self.options_box.setTitle(_("Options"))
        self.preset_label.setText(_("Preset"))
        self.preset_combo.setPlaceholderText(_("Select a preset…"))
        self.preset_combo.setToolTip(
            _("Apply a saved duration, seed, weights, and break threshold."))
        self.save_preset_button.setText(_("Save…"))
        self.save_preset_button.setToolTip(
            _("Save the current options or update an existing preset."))
        self.delete_preset_button.setText(_("Delete"))
        self.history_label.setText(_("History"))
        self.history_combo.setPlaceholderText(_("Generated optimizations…"))
        self.history_combo.setToolTip(
            _("Select a completed optimization to load its playlist, seed, options, and saved order."))
        self.clear_history_button.setText(_("Clear"))
        self.clear_history_button.setToolTip(_("Clear optimization history"))
        labels = (
            _("First track"), _("Duration"), _("Seed"), _("Key weight"),
            _("BPM weight"), _("Genre weight"), _("Rating weight"),
            _("Break threshold"))
        for label, text in zip(self.option_labels, labels):
            label.setText(text)
        self.current_view.setTitle(_("Current order"))
        self.new_view.setTitle(_("New order"))
        self.current_view.retranslate()
        self.new_view.retranslate()
        self.optimize_button.setText(_("Optimize"))
        self.stop_button.setText(_("Stop"))
        self.write_button.setText(_("Write to Mixxx…"))
        for name, action in self.theme_actions.items():
            action.setText(_("System") if name == themes.SYSTEM else themes.THEMES[name].label)
        self.language_actions[i18n.SYSTEM].setText(_("System"))
        for name, action in self.language_actions.items():
            if name == i18n.SYSTEM:
                continue
            label = "English" if name == "en" else QLocale(name).nativeLanguageName() or name
            action.setText(label[:1].upper() + label[1:])
        selected = self.language_actions.get(
            self.language_choice, self.language_actions[i18n.SYSTEM])
        selected.setChecked(True)
        for row in range(self.playlist_list.count()):
            item = self.playlist_list.item(row)
            data = item.data(Qt.ItemDataRole.UserRole + 1)
            if data is not None:
                item.setText(format_playlist_item(*data))
        if self.start_combo.count():
            self.start_combo.setItemText(0, _("(free)"))
        self.reload_history()
        self.refresh_views()
        self.render_warning()
        self.render_result()

    # ---- theme and language ---------------------------------------------- #
    def choose_theme(self, action):
        self.settings.setValue("theme", action.data())
        self.apply_theme(action.data())

    def apply_theme(self, name):
        name = themes.apply_theme(QApplication.instance(), name)
        self.theme_actions[name].setChecked(True)
        theme = themes.THEMES.get(name)
        color = QColor(theme.broken) if theme else BREAK_COLOR
        for view in (self.current_view, self.new_view):
            view.break_color = color
        self.refresh_views()
        for page in self.activity_pages.values():
            theme_changed = getattr(page, "theme_changed", None)
            if theme_changed is not None:
                theme_changed(name)

    def choose_language(self, action):
        choice = action.data()
        if choice not in self.language_actions:
            return
        self.settings.setValue("language", choice)
        i18n.set_language(choice)
        self.language_choice = i18n.requested_language
        self.retranslate_ui()

    # ---- state ----------------------------------------------------------- #
    def reload_presets(self, selected=None):
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        self.preset_combo.addItems(self.preset_manager.names())
        index = self.preset_combo.findText(selected) if selected is not None else -1
        self.preset_combo.setCurrentIndex(index)
        self.preset_combo.blockSignals(False)
        self.update_preset_buttons()

    def update_preset_buttons(self, _index=None):
        self.delete_preset_button.setEnabled(bool(self.preset_combo.currentText()))

    def history_item_text(self, entry):
        created = entry["created"].replace("T", " ", 1)[:16]
        return _("{created} | {playlist} | {seed}").format(
            created=created, playlist=entry["playlist_name"] or "—", seed=entry["seed"])

    def reload_history(self, selected_index=None):
        if selected_index is None:
            selected_index = self.history_combo.currentIndex()
        entries = self.history_manager.entries()
        self.history_combo.blockSignals(True)
        self.history_combo.clear()
        for entry in entries:
            self.history_combo.addItem(self.history_item_text(entry))
        index = selected_index if 0 <= selected_index < len(entries) else -1
        self.history_combo.setCurrentIndex(index)
        self.history_combo.blockSignals(False)
        self.update_history_buttons()

    def update_seed_buttons(self, _text=None):
        self.copy_seed_button.setEnabled(
            self.worker is None and bool(self.seed_edit.text().strip()))

    def update_history_buttons(self):
        has_history = self.history_manager.count() > 0
        self.history_combo.setEnabled(self.worker is None)
        self.clear_history_button.setEnabled(self.worker is None and has_history)

    def copy_seed(self):
        text = self.seed_edit.text().strip()
        if not text:
            return
        self.seed_edit.setFocus()
        self.seed_edit.selectAll()
        QApplication.clipboard().setText(text)

    def apply_history(self, index):
        if self.worker is not None:
            return
        entry = self.history_manager.get(index)
        if entry is None:
            return
        if entry["db_path"] and database_key(entry["db_path"]) != database_key(self.db_path):
            self.show_error(
                _("Open the database used for this history entry before loading it."))
            return
        playlist_id = entry["playlist_id"]
        if playlist_id is not None and playlist_id != self.playlist_id:
            item = next(
                (self.playlist_list.item(row) for row in range(self.playlist_list.count())
                 if self.playlist_list.item(row).data(Qt.ItemDataRole.UserRole) == playlist_id),
                None)
            if item is None:
                self.show_error(
                    _("The playlist from this history entry is no longer available."))
                return
            self.playlist_list.setCurrentItem(item)
        self.new_order = []
        self.set_genre_separator(entry["genre_separator"])
        options = dict(entry["options"])
        options["seed"] = entry["seed"]
        self.apply_optimization_options(options)
        self.start_combo.setCurrentIndex(0)
        start_index = self.start_combo.findData(entry["start_id"])
        if start_index >= 0:
            self.start_combo.setCurrentIndex(start_index)
        tracks_by_id = {track.pt_id: track for track in self.tracks}
        saved_order = entry["order"]
        if (saved_order and len(saved_order) == len(self.tracks)
                and set(saved_order) == set(tracks_by_id)):
            self.new_order = [tracks_by_id[pt_id] for pt_id in saved_order]
            message = N_("History loaded: {seed}. Saved order restored.")
        else:
            message = N_("History loaded: {seed}. Click Optimize to reproduce it.")
        self.set_result(message, seed=entry["seed"])
        self.refresh_views()
        self.update_buttons()

    def clear_history(self):
        if not self.history_manager.count():
            return
        answer = QMessageBox.question(
            self, _("Clear optimization history"),
            _("Delete all generated optimization history?"))
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.history_manager.clear()
        except HistoryStoreError as e:
            self.show_error(str(e))
            return
        self.reload_history(-1)

    def optimization_options(self):
        return {
            "duration": self.time_spin.value(),
            "seed": self.seed_edit.text().strip(),
            "key": self.key_spin.value(),
            "bpm": self.bpm_spin.value(),
            "genre": self.genre_spin.value(),
            "rating": self.rating_spin.value(),
            "threshold": self.threshold_spin.value(),
        }

    def apply_optimization_options(self, options):
        boxes = (self.time_spin, self.key_spin, self.bpm_spin,
                 self.genre_spin, self.rating_spin, self.threshold_spin)
        for box in boxes:
            box.blockSignals(True)
        try:
            self.time_spin.setValue(options["duration"])
            self.seed_edit.setText(options["seed"])
            self.key_spin.setValue(options["key"])
            self.bpm_spin.setValue(options["bpm"])
            self.genre_spin.setValue(options["genre"])
            self.rating_spin.setValue(options["rating"])
            self.threshold_spin.setValue(options["threshold"])
        finally:
            for box in boxes:
                box.blockSignals(False)
        self.refresh_views()

    def apply_preset(self, index):
        name = self.preset_combo.itemText(index)
        options = self.preset_manager.get(name)
        if options is not None:
            self.apply_optimization_options(options)
            self.update_preset_buttons()

    def save_preset(self):
        selected = self.preset_combo.currentText()
        name, accepted = QInputDialog.getText(
            self, _("Save optimization preset"), _("Preset name"),
            QLineEdit.EchoMode.Normal, selected)
        if not accepted:
            return
        name = name.strip()
        options = self.optimization_options()
        overwrite = False
        while True:
            try:
                self.preset_manager.save(name, options, overwrite=overwrite)
            except PresetExistsError:
                answer = QMessageBox.question(
                    self, _("Replace optimization preset"),
                    _("Replace preset \"{name}\" with the current options?").format(name=name))
                if answer != QMessageBox.StandardButton.Yes:
                    return
                overwrite = True
            except (argparse.ArgumentTypeError, ValueError, PresetStoreError) as e:
                self.show_error(str(e))
                return
            else:
                self.reload_presets(name)
                return

    def delete_preset(self):
        name = self.preset_combo.currentText()
        if not name:
            return
        answer = QMessageBox.question(
            self, _("Delete optimization preset"),
            _("Delete the preset \"{name}\"?").format(name=name))
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.preset_manager.delete(name)
        except PresetStoreError as e:
            self.show_error(str(e))
            return
        self.reload_presets()

    def weights(self):
        return core.Weights(self.key_spin.value(), self.bpm_spin.value(),
                            self.genre_spin.value(), self.rating_spin.value())

    def show_error(self, message):
        QMessageBox.warning(self, "Automixxx", message)

    def set_warning(self, message_key=None, **args):
        self.warning_state = (message_key, args)
        self.render_warning()

    def render_warning(self):
        key, args = self.warning_state
        if key is None:
            self.warning_label.clear()
        elif key == "tracks":
            self.warning_label.setText(self.describe_tracks())
        elif key == "raw":
            self.warning_label.setText(args["message"])
        else:
            self.warning_label.setText(_(key).format(**args))

    def set_result(self, message_key=None, **args):
        self.result_state = (message_key, args)
        self.render_result()

    def result_text(self, state):
        key, args = state
        if key is None:
            return ""
        if key in ("written", "copied"):
            previous = self.result_text(args["previous"])
            if key == "copied":
                text = _("Playlist copy created: {name}. Backup: {backup}").format(
                    name=args["name"], backup=args["backup"])
            else:
                text = _("Playlist updated. Backup: {backup}").format(
                    backup=args["backup"])
            return text + ("\n" + previous if previous else "")
        return _(key).format(**args)

    def render_result(self):
        self.result_label.setText(self.result_text(self.result_state))

    def refresh_views(self):
        weights, threshold = self.weights(), self.threshold_spin.value()
        self.current_view.show_order(self.tracks, weights, threshold)
        self.new_view.show_order(self.new_order, weights, threshold)

    def update_buttons(self):
        busy = self.worker is not None
        self.library_page.set_optimizer_busy(busy)
        self.settings_page.database_box.setEnabled(not busy)
        self.settings_page.configuration_box.setEnabled(not busy)
        self.settings_page.genre_box.setEnabled(not busy)
        self.source_box.setEnabled(not busy)
        self.options_box.setEnabled(not busy)
        self.optimize_button.setEnabled(not busy and len(self.tracks) >= MIN_TRACKS)
        self.stop_button.setEnabled(busy)
        self.write_button.setEnabled(not busy and bool(self.new_order))
        self.update_seed_buttons()
        self.update_history_buttons()

    # ---- database and playlists ------------------------------------------ #
    def browse_db(self):
        path, _selected_filter = QFileDialog.getOpenFileName(
            self, _("Choose mixxxdb.sqlite"), self.db_edit.text(),
            _("SQLite database (*.sqlite);;All files (*)"))
        if path:
            self.db_edit.setText(path)
            self.reload_playlists()

    def browse_config(self):
        path, _selected_filter = QFileDialog.getOpenFileName(
            self, _("Choose Mixxx configuration"), self.config_edit.text(),
            _("Mixxx configuration (*.cfg);;All files (*)"))
        if path:
            self.config_edit.setText(path)
            self.apply_config_path()

    def apply_config_path(self):
        self.config_path = os.path.expanduser(self.config_edit.text().strip())
        self.config_edit.setText(self.config_path)
        self.statistics_page.set_config_path(self.config_path)

    def change_genre_separator(self):
        separator = self.genre_separator_edit.text()
        if len(separator) != 1:
            self.show_error(_("Genre separator must be exactly one character."))
            self.genre_separator_edit.setText(self.genre_separator)
            return
        self.set_genre_separator(separator)

    def set_genre_separator(self, separator):
        self.genre_separator = core.normalize_genre_separator(separator)
        self.genre_separator_edit.setText(self.genre_separator)
        self.settings.setValue(GENRE_SEPARATOR_SETTING, self.genre_separator)
        self.settings.sync()
        seen = set()
        for track in self.tracks + self.new_order:
            if track.pt_id not in seen:
                core.set_track_genres(track, self.genre_separator)
                seen.add(track.pt_id)
        self.statistics_page.set_genre_separator(self.genre_separator)
        self.refresh_views()

    def reload_playlists(self):
        """Reload the database and keep the selected playlist if it still exists."""
        wanted = self.playlist_id
        # Path frozen here: editing the field afterwards does not change the database used.
        db_path = os.path.expanduser(self.db_edit.text().strip())
        if self.config_db_path != db_path:
            self.config_db_path = db_path
            self.config_path = default_mixxx_config_path(db_path)
            self.config_edit.setText(self.config_path)
        self.db_path = db_path
        self.apply_config_path()
        self.library_page.set_database(self.db_path)
        error = None
        try:
            playlists = list_playlists(self.db_path)
        except MixxxError as e:
            playlists, error = [], str(e)

        self.playlist_list.blockSignals(True)
        self.playlist_list.clear()
        selected = None
        for p in playlists:
            item = QListWidgetItem(format_playlist_item(p["name"], p["size"], p["locked"]))
            item.setData(Qt.ItemDataRole.UserRole, p["id"])
            item.setData(Qt.ItemDataRole.UserRole + 1,
                         (p["name"], p["size"], bool(p["locked"])))
            self.playlist_list.addItem(item)
            if p["id"] == wanted:
                selected = item
        if selected is not None:
            self.playlist_list.setCurrentItem(selected)
        self.playlist_list.blockSignals(False)
        self.apply_filter(self.filter_edit.text())
        self.select_playlist(selected)
        if error:
            self.set_warning("raw", message=error)

    def apply_filter(self, text):
        needle = text.strip().lower()
        for row in range(self.playlist_list.count()):
            item = self.playlist_list.item(row)
            item.setHidden(needle not in item.text().lower())

    def select_playlist(self, item, _previous=None):
        self.playlist_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        self.tracks, self.new_order = [], []
        self.current_view.clear_selection()
        self.new_view.clear_selection()
        self.set_result()
        self.set_warning()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        if item is None:
            self.set_warning(N_("Select a playlist."))
        else:
            try:
                self.tracks = load_tracks(
                    self.db_path, self.playlist_id, self.genre_separator)
                self.set_warning("tracks")
            except MixxxError as e:
                self.set_warning("raw", message=str(e))

        self.start_combo.clear()
        self.start_combo.addItem(_("(free)"), None)
        for track in self.tracks:
            self.start_combo.addItem(track.label(), track.pt_id)
        self.refresh_views()
        self.update_buttons()
        playlist_data = item.data(Qt.ItemDataRole.UserRole + 1) if item else None
        self.statistics_page.set_playlist(
            self.db_path, self.playlist_id, playlist_data[0] if playlist_data else "",
            self.config_path, self.genre_separator)

    def describe_tracks(self):
        count = len(self.tracks)
        notes = [ngettext("{count} track", "{count} tracks", count).format(count=count)]
        if count < MIN_TRACKS:
            notes.append(_("not enough tracks to reorder"))
        no_key = sum(t.camelot is None for t in self.tracks)
        no_bpm = sum(t.bpm <= 0 for t in self.tracks)
        fixed = sum(t.bpm_fixed for t in self.tracks)
        if no_key:
            notes.append(ngettext(
                "{count} without a key", "{count} without keys", no_key
            ).format(count=no_key))
        if no_bpm:
            notes.append(_("{count} without BPM").format(count=no_bpm))
        if fixed:
            notes.append(ngettext(
                "{count} DnB track with doubled BPM",
                "{count} DnB tracks with doubled BPM", fixed
            ).format(count=fixed))
        return " | ".join(notes)

    # ---- optimization ---------------------------------------------------- #
    def start_optimization(self):
        if self.worker is not None:
            return
        seed, iterations = None, None
        text = self.seed_edit.text().strip()
        if text:
            try:
                seed, iterations = core.parse_seed(text)
            except argparse.ArgumentTypeError as e:
                self.show_error(str(e))
                return
        if seed is None:
            seed = random.randrange(1000000)

        # Same sorting as the CLI: seeds are interchangeable.
        pool = sorted(self.tracks, key=lambda t: t.pt_id)
        start_id = self.start_combo.currentData()
        start_index = next(
            (i for i, t in enumerate(pool) if t.pt_id == start_id), None)
        item = self.playlist_list.currentItem()
        playlist_data = item.data(Qt.ItemDataRole.UserRole + 1) if item else None
        self.run_context = {
            "playlist_id": self.playlist_id,
            "playlist_name": playlist_data[0] if playlist_data else "",
            "db_path": database_key(self.db_path),
            "genre_separator": self.genre_separator,
            "start_id": start_id,
            "options": self.optimization_options(),
        }

        self.new_order = []
        self.refresh_views()
        self.set_result(N_("Searching for a first order…"))
        self.progress_bar.setRange(0, 0)
        self.started_at = time.monotonic()
        self.worker = OptimizeWorker(
            pool, self.weights(), start_index, self.time_spin.value(),
            seed, iterations, self)
        self.worker.progress.connect(self.on_progress)
        self.worker.succeeded.connect(self.on_succeeded)
        self.worker.cancelled.connect(self.on_cancelled)
        self.worker.failed.connect(self.on_failed)
        self.worker.finished.connect(self.on_finished)
        self.update_buttons()
        self.worker.start()

    def stop_optimization(self):
        if self.worker is not None:
            self.worker.stop()
            self.stop_button.setEnabled(False)

    def on_progress(self, done, cost):
        if self.worker is None:
            return
        if self.worker.iterations is not None:
            ratio = done / max(1, self.worker.iterations)
        else:
            ratio = (time.monotonic() - self.started_at) / self.worker.budget
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(min(100, int(ratio * 100)))
        self.set_result(N_("Iterations: {done} | best cost: {cost:.1f}"),
                        done=done, cost=cost)

    def record_history(self, seed_text, order):
        context = self.run_context or {}
        saved_options = context.get("options")
        if isinstance(saved_options, dict):
            options = dict(saved_options)
        else:
            options = dict(self.optimization_options())
        options["seed"] = seed_text
        entry = {
            "seed": seed_text,
            "created": datetime.now().isoformat(timespec="seconds"),
            "playlist_id": context.get("playlist_id"),
            "playlist_name": context.get("playlist_name", ""),
            "db_path": context.get("db_path", ""),
            "genre_separator": context.get(
                "genre_separator", core.DEFAULT_GENRE_SEPARATOR),
            "start_id": context.get("start_id"),
            "options": options,
            "order": [track.pt_id for track in order],
        }
        try:
            self.history_manager.add(entry)
        except (HistoryStoreError, argparse.ArgumentTypeError,
                TypeError, ValueError, OverflowError) as e:
            self.show_error(str(e))
        else:
            self.reload_history(0)

    def on_succeeded(self, order, done):
        worker = self.worker
        if worker is None:
            return
        self.new_order = order
        w = worker.weights
        seed_text = "{}-{}".format(worker.seed, done)
        self.seed_edit.setText(seed_text)
        self.set_result(
            N_("Seed: {seed}-{done}  (key weight {key:g}, BPM {bpm:g}, "
               "genre {genre:g}, rating {rating:g})"),
            seed=worker.seed, done=done, key=w.key, bpm=w.bpm,
            genre=w.genre, rating=w.rating)
        self.record_history(seed_text, order)
        self.refresh_views()

    def on_cancelled(self):
        self.set_result(N_("Optimization cancelled before a first result."))

    def on_failed(self, message):
        self.set_result(N_("Optimization failed."))
        self.show_error(message)

    def on_finished(self):
        worker = self.worker
        if worker is not None:
            worker.deleteLater()
        self.worker = None
        self.run_context = None
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100 if self.new_order else 0)
        self.update_buttons()

    # ---- writing --------------------------------------------------------- #
    def confirm_write(self):
        running = mixxx_running()
        if running:
            self.show_error(_("Mixxx is open. Close it before writing the playlist."))
            return
        mode = ask_write_mode(self)
        if mode is None:
            return
        confirmed = False
        if running is None:
            if not confirm_mixxx_closed(self):
                return
            confirmed = True
        try:
            backup, target_id, target_name = write_order(
                self.db_path, self.playlist_id, self.new_order,
                create_copy=mode == "copy", mixxx_closed_confirmed=confirmed)
        except MixxxError as e:
            self.show_error(str(e))
            return
        previous_result = self.result_state
        if mode == "copy":
            self.reload_playlists()
            item = next(
                (self.playlist_list.item(row) for row in range(self.playlist_list.count())
                 if self.playlist_list.item(row).data(Qt.ItemDataRole.UserRole) == target_id),
                None)
            if item is None:
                self.show_error(_("The new playlist could not be loaded. Reload the database."))
                return
            self.playlist_list.setCurrentItem(item)
        else:
            self.select_playlist(self.playlist_list.currentItem())
        self.set_result(
            "copied" if mode == "copy" else "written",
            backup=backup, name=target_name, previous=previous_result)

    def closeEvent(self, event):
        if self.worker is not None:
            self.worker.stop()
            self.worker.wait()
        super().closeEvent(event)


def main():
    settings = create_settings()
    i18n.set_language(settings.value("language", i18n.SYSTEM))
    parser = argparse.ArgumentParser(description=_("Automixxx graphical interface."))
    parser.add_argument("-d", "--db", default=DEFAULT_DB,
                        help=_("path to mixxxdb.sqlite"))
    args = parser.parse_args()
    app = QApplication(sys.argv[:1])
    app.setWindowIcon(application_icon())
    window = MainWindow(args.db, settings=settings)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
