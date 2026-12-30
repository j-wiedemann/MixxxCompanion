import json
import sqlite3
import time
from pathlib import Path
from typing import Optional, TypeVar

import pytest
from PySide6.QtCore import QRectF, QSettings, Qt
from PySide6.QtGui import QImage, QPainter, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenuBar, QMessageBox, QToolButton, QWidget

import automixxx_cli as core
import automixxx_gui as gui
import automixxx_harmonic as harmonic
import automixxx_harmonic_wheel as harmonic_wheel
import automixxx_i18n as i18n
import automixxx_themes as themes

T = TypeVar("T")


def require_not_none(value: Optional[T]) -> T:
    """Return a required test value or fail with a clear assertion."""
    assert value is not None
    return value


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def mixxx_closed(monkeypatch):
    monkeypatch.setattr(gui, "mixxx_running", lambda: False)


@pytest.fixture(autouse=True)
def isolated_settings(app, tmp_path, monkeypatch):
    """Neither read nor write the user's preferences."""
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      str(tmp_path / "config"))
    monkeypatch.setenv("LANGUAGE", "en")
    monkeypatch.setenv("LC_ALL", "en_US.UTF-8")
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    monkeypatch.delenv("LC_MESSAGES", raising=False)
    yield
    i18n.set_language("en")
    themes.apply_theme(app, themes.SYSTEM)


@pytest.fixture
def errors(monkeypatch):
    messages = []
    monkeypatch.setattr(gui.MainWindow, "show_error", lambda self, m: messages.append(m))
    return messages


@pytest.fixture
def window(app, db, errors):
    win = gui.MainWindow(db)
    yield win
    win.close()


def select(window, playlist_id):
    for row in range(window.playlist_list.count()):
        item = window.playlist_list.item(row)
        if item.data(Qt.ItemDataRole.UserRole) == playlist_id:
            window.playlist_list.setCurrentItem(item)
            return
    raise AssertionError("missing playlist")


def wait_idle(window, timeout=20):
    limit = time.monotonic() + timeout
    while window.worker is not None:
        assert time.monotonic() < limit, "optimization took too long"
        QApplication.processEvents()
        time.sleep(0.005)


def optimize(window, seed="3-10"):
    window.seed_edit.setText(seed)
    window.optimize_button.click()
    wait_idle(window)


def choose_write(monkeypatch, text):
    def exec_dialog(dialog):
        button = next(button for button in dialog.buttons() if button.text() == text)
        button.click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", exec_dialog)


def ids(tracks):
    return [t.pt_id for t in tracks]


def backups(db):
    return list(Path(db).parent.glob("*.bak-*"))


def test_application_icon_is_loaded(app, window):
    icon = gui.application_icon()
    assert gui.ICON_PATH.is_file()
    assert not icon.isNull()
    assert not icon.pixmap(64, 64).isNull()
    assert not window.windowIcon().isNull()


def test_lists_only_visible_playlists(db):
    assert [p["name"] for p in gui.list_playlists(db)] == ["Locked", "Set", "Short"]


def test_browse_db(window, db, monkeypatch):
    window.activity_actions["settings"].trigger()
    monkeypatch.setattr(
        gui.QFileDialog, "getOpenFileName",
        lambda *args: (str(db), "SQLite database (*.sqlite)"))
    window.browse_button.click()
    assert window.db_edit.text() == str(db)


def test_config_path_defaults_to_database_directory(window, db, tmp_path):
    assert window.config_edit.text() == str(Path(db).with_name("mixxx.cfg"))
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    window.db_edit.setText(str(other_dir / "mixxxdb.sqlite"))
    window.reload_playlists()
    expected = str(other_dir / "mixxx.cfg")
    assert window.config_edit.text() == expected
    assert window.config_path == expected
    assert window.statistics_page.config_path == expected


def test_missing_and_invalid_db(app, tmp_path):
    missing = tmp_path / "none.sqlite"
    win = gui.MainWindow(str(missing))
    assert "not found" in win.warning_label.text()
    assert not missing.exists()
    bad = tmp_path / "bad.sqlite"
    bad.write_text("not a database, just some text" * 10)
    with pytest.raises(gui.MixxxError):
        gui.list_playlists(str(bad))


def test_short_playlist_cannot_be_optimized(window):
    select(window, 4)
    assert not window.optimize_button.isEnabled()


def test_optimize_matches_core(window):
    select(window, 1)
    window.start_combo.setCurrentIndex(5)
    start = window.start_combo.currentData()
    optimize(window)
    pool = sorted(window.tracks, key=lambda t: t.pt_id)
    expected, _ = core.optimize(
        pool, core.Weights(), start_index=ids(pool).index(start), seed=3, iterations=10)
    assert ids(window.new_order) == ids(expected)
    assert window.new_order[0].pt_id == start
    assert "3-10" in window.result_label.text()
    assert window.new_view.table.rowCount() == 20


def test_generated_seed_is_saved_and_copyable(window, monkeypatch):
    select(window, 1)
    monkeypatch.setattr(gui.random, "randrange", lambda _maximum: 42)
    window.time_spin.setValue(0.1)
    optimize(window, "")
    seed_text = window.seed_edit.text()
    seed, iterations = core.parse_seed(seed_text)
    assert seed == 42
    assert iterations is not None
    assert window.history_manager.count() == 1
    entry = window.history_manager.get(0)
    assert entry["seed"] == seed_text
    assert entry["options"]["seed"] == seed_text
    assert window.history_combo.count() == 1
    window.copy_seed_button.click()
    assert QApplication.clipboard().text() == seed_text
    assert window.seed_edit.selectedText() == seed_text


def test_history_restores_run_context(window):
    select(window, 1)
    window.start_combo.setCurrentIndex(5)
    start = window.start_combo.currentData()
    window.key_spin.setValue(2.5)
    window.time_spin.setValue(12.5)
    optimize(window, "3-10")
    expected_order = ids(window.new_order)
    select(window, 2)
    window.key_spin.setValue(9)
    window.history_combo.setCurrentIndex(0)
    window.history_combo.activated.emit(0)
    assert window.playlist_id == 1
    assert window.seed_edit.text() == "3-10"
    assert window.key_spin.value() == 2.5
    assert window.time_spin.value() == 12.5
    assert window.start_combo.currentData() == start
    assert ids(window.new_order) == expected_order
    assert window.write_button.isEnabled()
    assert "Saved order restored" in window.result_label.text()
    window.language_actions["fr"].trigger()
    assert window.history_combo.currentIndex() == 0
    assert ids(window.new_order) == expected_order
    assert "Historique chargé" in window.result_label.text()


def test_history_persists_and_can_be_cleared(window, db, monkeypatch):
    select(window, 1)
    optimize(window, "3-10")
    expected_order = ids(window.new_order)
    again = gui.MainWindow(db)
    try:
        assert again.history_manager.count() == 1
        assert again.history_combo.count() == 1
        again.history_combo.activated.emit(0)
        assert again.playlist_id == 1
        assert again.start_combo.currentData() is None
        assert ids(again.new_order) == expected_order
        monkeypatch.setattr(
            QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
        again.clear_history_button.click()
        assert again.history_manager.count() == 0
        assert again.history_combo.count() == 0
    finally:
        again.close()


def test_history_write_failure_keeps_result(window, monkeypatch, errors):
    select(window, 1)
    monkeypatch.setattr(QSettings, "sync", lambda self: None)
    monkeypatch.setattr(
        QSettings, "status", lambda self: QSettings.Status.AccessError)
    optimize(window, "3-10")
    assert window.new_order
    assert window.history_manager.count() == 0
    assert json.loads(window.settings.value(gui.HISTORY_SETTING, "[]")) == []
    assert "optimization history" in errors[-1]


def test_history_ignores_malformed_entries(window):
    select(window, 1)
    optimize(window, "3-10")
    valid = window.history_manager.get(0)
    window.settings.setValue(gui.HISTORY_SETTING, json.dumps([
        None,
        {"seed": "not-a-seed"},
        dict(valid, order=[1, 1]),
        valid,
    ]))
    manager = gui.OptimizationHistoryManager(window.settings)
    assert manager.count() == 1
    assert require_not_none(manager.get(0))["seed"] == "3-10"


def test_history_does_not_restore_changed_playlist(window, db):
    select(window, 1)
    optimize(window, "3-10")
    conn = sqlite3.connect(db)
    conn.execute("DELETE FROM PlaylistTracks WHERE playlist_id = 1 AND position = 1")
    conn.commit()
    conn.close()
    window.reload_playlists()
    assert len(window.tracks) == 19
    window.history_combo.activated.emit(0)
    assert not window.new_order
    assert not window.write_button.isEnabled()
    assert "Click Optimize" in window.result_label.text()


def test_history_refuses_a_different_database(window, db, tmp_path, errors):
    select(window, 1)
    optimize(window, "3-10")
    other = tmp_path / "other.sqlite"
    source = sqlite3.connect(db)
    destination = sqlite3.connect(other)
    source.backup(destination)
    destination.close()
    source.close()
    window.db_edit.setText(str(other))
    window.reload_playlists()
    window.history_combo.activated.emit(0)
    assert "Open the database" in errors[-1]
    assert "History loaded" not in window.result_label.text()


def test_selected_track_explains_transition_cost(window):
    select(window, 1)
    view = window.current_view
    assert "Select a track" in view.cost_details.text()
    view.table.selectRow(1)
    previous, track = window.tracks[:2]
    parts = core.transition_cost_breakdown(previous, track, window.weights())
    text = view.cost_details.text()
    assert previous.label() in text
    assert track.label() in text
    assert "Total cost: {:.2f}".format(core.transition_cost(
        previous, track, window.weights())) in text
    for name, component in (("key", "Key"), ("bpm", "BPM"),
                            ("genre", "Genre"), ("rating", "Rating")):
        value, weight, contribution = parts[name]
        assert component in text
        assert "{:.2f}".format(value) in text
        assert "{:g}".format(weight) in text
        assert "{:.2f}".format(contribution) in text
    assert view.selected_pt_id == track.pt_id

    window.key_spin.setValue(2.0)
    assert view.table.selectionModel().selectedRows()[0].row() == 1
    updated = core.transition_cost_breakdown(previous, track, window.weights())
    assert "{:.2f}".format(updated["key"][2]) in view.cost_details.text()

    window.language_actions["fr"].trigger()
    assert view.table.selectionModel().selectedRows()[0].row() == 1
    assert "Coût total" in view.cost_details.text()
    assert "Clé (" in view.cost_details.text()
    assert "× poids" in view.cost_details.text()
    window.language_actions["en"].trigger()

    view.table.selectRow(0)
    assert "first track" in view.cost_details.text()
    assert "Total cost" not in view.cost_details.text()


def test_invalid_seed(window, errors):
    select(window, 1)
    optimize(window, "abc")
    assert errors and not window.new_order


def test_save_switch_and_reload_presets(window, db, monkeypatch):
    select(window, 1)
    window.start_combo.setCurrentIndex(5)
    start = window.start_combo.currentData()
    names = iter([("Harmonic", True), ("BPM", True)])
    monkeypatch.setattr(gui.QInputDialog, "getText", lambda *args: next(names))

    window.time_spin.setValue(15)
    window.seed_edit.setText("7-20")
    window.key_spin.setValue(4)
    window.bpm_spin.setValue(0.5)
    window.genre_spin.setValue(2)
    window.rating_spin.setValue(0)
    window.threshold_spin.setValue(8)
    harmonic = window.optimization_options()
    window.save_preset_button.click()

    window.time_spin.setValue(30)
    window.seed_edit.setText("8-30")
    window.key_spin.setValue(1)
    window.bpm_spin.setValue(5)
    window.genre_spin.setValue(0)
    window.rating_spin.setValue(1.5)
    window.threshold_spin.setValue(3)
    bpm = window.optimization_options()
    window.save_preset_button.click()
    assert window.preset_manager.names() == ["Harmonic", "BPM"]

    optimize(window)
    expected_order = ids(window.new_order)
    index = window.preset_combo.findText("Harmonic")
    window.preset_combo.setCurrentIndex(index)
    window.preset_combo.activated.emit(index)
    assert window.optimization_options() == harmonic
    assert window.start_combo.currentData() == start
    assert ids(window.new_order) == expected_order
    assert "3-10" in window.result_label.text()

    index = window.preset_combo.findText("BPM")
    window.preset_combo.setCurrentIndex(index)
    window.preset_combo.activated.emit(index)
    assert window.optimization_options() == bpm

    again = gui.MainWindow(db)
    try:
        assert again.preset_manager.names() == ["Harmonic", "BPM"]
        index = again.preset_combo.findText("Harmonic")
        again.preset_combo.setCurrentIndex(index)
        again.preset_combo.activated.emit(index)
        assert again.optimization_options() == harmonic
    finally:
        again.close()


def test_update_and_delete_preset_require_confirmation(window, monkeypatch):
    monkeypatch.setattr(gui.QInputDialog, "getText", lambda *args: ("Mix", True))
    answers = iter([
        QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.Yes,
        QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.Yes,
    ])
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *args: next(answers))
    window.key_spin.setValue(2)
    window.save_preset_button.click()

    window.key_spin.setValue(3)
    window.save_preset_button.click()
    assert window.preset_manager.get("Mix")["key"] == 2
    window.save_preset_button.click()
    assert window.preset_manager.get("Mix")["key"] == 3
    assert window.preset_manager.names() == ["Mix"]

    window.delete_preset_button.click()
    assert window.preset_manager.names() == ["Mix"]
    window.delete_preset_button.click()
    assert window.preset_manager.names() == []
    assert window.preset_combo.count() == 0
    assert not window.delete_preset_button.isEnabled()


def test_updating_preset_preserves_order(window):
    manager = window.preset_manager
    manager.save("First", gui.PRESET_DEFAULTS)
    manager.save("Second", gui.PRESET_DEFAULTS)
    manager.save("First", dict(gui.PRESET_DEFAULTS, key=2), overwrite=True)
    assert manager.names() == ["First", "Second"]
    assert manager.get("First")["key"] == 2


def test_concurrent_managers_reload_before_writing(window):
    first = window.preset_manager
    second = gui.OptimizationPresetManager(gui.create_settings())
    first.save("First", gui.PRESET_DEFAULTS)
    second.save("Second", gui.PRESET_DEFAULTS)
    assert gui.OptimizationPresetManager(gui.create_settings()).names() == [
        "First", "Second"]

    first.delete("First")
    second.delete("Second")
    assert gui.OptimizationPresetManager(gui.create_settings()).names() == []


def test_concurrent_replacement_still_requires_confirmation(window, monkeypatch):
    first = window.preset_manager
    second = gui.OptimizationPresetManager(gui.create_settings())
    second.save("Shared", dict(gui.PRESET_DEFAULTS, key=2))
    assert first.get("Shared") is None
    monkeypatch.setattr(gui.QInputDialog, "getText", lambda *args: ("Shared", True))
    questions = []

    def decline(*args):
        questions.append(args)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(gui.QMessageBox, "question", decline)
    window.save_preset_button.click()
    assert len(questions) == 1
    shared = require_not_none(
        gui.OptimizationPresetManager(gui.create_settings()).get("Shared"))
    assert shared["key"] == 2


def test_settings_write_failure_rolls_back(window, monkeypatch):
    manager = window.preset_manager
    manager.save("Existing", gui.PRESET_DEFAULTS)
    before = window.settings.value(gui.PRESET_SETTING, "[]")
    monkeypatch.setattr(gui.QSettings, "sync", lambda self: None)
    monkeypatch.setattr(
        gui.QSettings, "status", lambda self: gui.QSettings.Status.AccessError)

    with pytest.raises(gui.PresetStoreError):
        manager.save("New", gui.PRESET_DEFAULTS)
    assert manager.names() == ["Existing"]
    assert window.settings.value(gui.PRESET_SETTING, "[]") == before

    with pytest.raises(gui.PresetStoreError):
        manager.delete("Existing")
    assert manager.names() == ["Existing"]
    assert window.settings.value(gui.PRESET_SETTING, "[]") == before


def test_preset_store_errors_are_reported(window, monkeypatch, errors):
    original_save = window.preset_manager.save
    monkeypatch.setattr(gui.QInputDialog, "getText", lambda *args: ("New", True))

    def fail_save(_name, _options, **_kwargs):
        raise gui.PresetStoreError("write failed")

    monkeypatch.setattr(window.preset_manager, "save", fail_save)
    window.save_preset_button.click()
    assert errors[-1] == "write failed"
    assert window.preset_combo.count() == 0

    original_save("Existing", gui.PRESET_DEFAULTS)
    window.reload_presets("Existing")

    def fail_delete(_name):
        raise gui.PresetStoreError("delete failed")

    monkeypatch.setattr(window.preset_manager, "delete", fail_delete)
    monkeypatch.setattr(
        gui.QMessageBox, "question",
        lambda *args: QMessageBox.StandardButton.Yes)
    window.delete_preset_button.click()
    assert errors[-1] == "delete failed"
    assert window.preset_combo.currentText() == "Existing"
    assert window.preset_manager.names() == ["Existing"]


def test_preset_validation_and_cancelled_save(window, monkeypatch, errors):
    names = iter([("", True), ("Bad", True), ("Cancelled", False)])
    monkeypatch.setattr(gui.QInputDialog, "getText", lambda *args: next(names))
    window.save_preset_button.click()
    assert "cannot be empty" in errors[-1]

    window.seed_edit.setText("abc")
    window.save_preset_button.click()
    assert "invalid seed" in errors[-1]
    window.seed_edit.clear()
    window.save_preset_button.click()
    assert window.preset_manager.names() == []
    assert len(errors) == 2


def test_invalid_saved_presets_are_ignored(window):
    window.settings.setValue("optimization/presets", json.dumps([
        {"name": "Valid", "options": {"key": 2}},
        {"name": "Bad range", "options": {"key": 101}},
        {"name": "Bad seed", "options": {"seed": 4}},
        {"name": "Bad seed text", "options": {"seed": "abc"}},
        {"name": "Valid", "options": {"key": 3}},
        "bad",
    ]))
    manager = gui.OptimizationPresetManager(window.settings)
    assert manager.names() == ["Valid"]
    valid = require_not_none(manager.get("Valid"))
    assert valid["key"] == 2
    assert valid["duration"] == 10


def test_deeply_nested_saved_presets_are_ignored(window):
    window.settings.setValue(gui.PRESET_SETTING, "[" * 100000 + "]" * 100000)
    assert gui.OptimizationPresetManager(window.settings).names() == []


def test_preset_language_change_preserves_selection_and_options(window):
    window.preset_manager.save("Harmium", dict(gui.PRESET_DEFAULTS, key=2.5))
    window.reload_presets("Harmium")
    window.apply_preset(0)
    expected = window.optimization_options()
    window.language_actions["fr"].trigger()
    assert window.preset_label.text() == "Préréglage"
    assert window.save_preset_button.text() == "Enregistrer…"
    assert window.delete_preset_button.text() == "Supprimer"
    assert window.preset_combo.currentText() == "Harmium"
    assert window.optimization_options() == expected


def test_stop_keeps_result(window):
    select(window, 1)
    window.time_spin.setValue(600)
    window.seed_edit.setText("3")
    window.optimize_button.click()
    worker = window.worker
    limit = time.monotonic() + 10
    while "Iterations" not in window.result_label.text():
        assert time.monotonic() < limit
        QApplication.processEvents()
    window.language_actions["fr"].trigger()
    assert window.worker is worker
    assert not window.settings_page.database_box.isEnabled()
    assert not window.settings_page.configuration_box.isEnabled()
    assert not window.settings_page.genre_box.isEnabled()
    assert window.settings_page.theme_box.isEnabled()
    assert "Itérations" in window.result_label.text()
    window.stop_button.click()
    wait_idle(window)
    assert window.settings_page.database_box.isEnabled()
    assert window.settings_page.configuration_box.isEnabled()
    assert window.settings_page.genre_box.isEnabled()
    assert len(window.new_order) == 20
    assert window.write_button.isEnabled()
    assert "Graine" in window.result_label.text()


def test_write(window, db, monkeypatch, errors):
    choose_write(monkeypatch, "Write in place")
    select(window, 1)
    optimize(window)
    expected = ids(window.new_order)
    window.write_button.click()
    assert not errors
    assert ids(gui.load_tracks(db, 1)) == expected == ids(window.tracks)
    assert ids(gui.load_tracks(db, 2)) == sorted(ids(gui.load_tracks(db, 2)))
    assert len(backups(db)) == 1
    assert not window.write_button.isEnabled()
    window.language_actions["fr"].trigger()
    assert "Playlist mise à jour. Backup :" in window.result_label.text()
    assert "Graine : 3-10" in window.result_label.text()


def test_write_copy(window, db, monkeypatch, errors):
    choose_write(monkeypatch, "Create a copy")
    select(window, 1)
    original = ids(gui.load_tracks(db, 1))
    optimize(window)
    expected = [track.id for track in window.new_order]
    window.write_button.click()
    assert not errors
    copy = next(p for p in gui.list_playlists(db) if p["name"] == "Set (optimized)")
    assert window.playlist_id == copy["id"]
    assert ids(gui.load_tracks(db, 1)) == original
    assert [track.id for track in gui.load_tracks(db, copy["id"])] == expected
    assert [track.id for track in window.tracks] == expected
    assert len(backups(db)) == 1
    assert not window.write_button.isEnabled()
    window.language_actions["fr"].trigger()
    assert "Copie de playlist créée : Set (optimized). Backup :" in window.result_label.text()
    assert "Graine : 3-10" in window.result_label.text()


def test_declined_write_changes_nothing(window, db, monkeypatch):
    choose_write(monkeypatch, "Cancel")
    select(window, 1)
    optimize(window)
    before = Path(db).read_bytes()
    window.write_button.click()
    assert Path(db).read_bytes() == before
    assert not backups(db)


@pytest.mark.parametrize("case", ["running", "locked", "changed"])
@pytest.mark.parametrize("create_copy", [False, True])
def test_unsafe_write_is_refused(db, monkeypatch, case, create_copy):
    playlist_id = 2 if case == "locked" else 1
    order = gui.load_tracks(db, playlist_id)[::-1]
    if case == "running":
        monkeypatch.setattr(gui, "mixxx_running", lambda: True)
    if case == "changed":
        with sqlite3.connect(db) as conn:
            conn.execute("DELETE FROM PlaylistTracks WHERE playlist_id = 1 AND position = 1")
        conn.close()
    before = Path(db).read_bytes()
    with pytest.raises(gui.MixxxError):
        gui.write_order(db, playlist_id, order, create_copy=create_copy)
    assert Path(db).read_bytes() == before
    assert not backups(db)


@pytest.mark.parametrize("create_copy", [False, True])
def test_unknown_write_status_requires_confirmation(db, monkeypatch, create_copy):
    order = gui.load_tracks(db, 1)[::-1]
    monkeypatch.setattr(gui, "mixxx_running", lambda: None)
    before = Path(db).read_bytes()
    with pytest.raises(gui.MixxxError):
        gui.write_order(db, 1, order, create_copy=create_copy)
    assert Path(db).read_bytes() == before
    assert not backups(db)

    backup, _, _ = gui.write_order(
        db, 1, order, create_copy=create_copy, mixxx_closed_confirmed=True)
    assert Path(backup).is_file()


@pytest.mark.parametrize(
    "answer,written",
    [(QMessageBox.StandardButton.No, False), (QMessageBox.StandardButton.Yes, True)])
def test_unknown_write_status_has_separate_gui_confirmation(
        window, db, monkeypatch, errors, answer, written):
    choose_write(monkeypatch, "Write in place")
    monkeypatch.setattr(gui, "mixxx_running", lambda: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: answer)
    select(window, 1)
    optimize(window)
    before = Path(db).read_bytes()
    window.write_button.click()
    assert not errors
    assert len(backups(db)) == int(written)
    if not written:
        assert Path(db).read_bytes() == before


def test_unknown_write_status_rechecks_process_after_confirmation(
        window, db, monkeypatch, errors):
    choose_write(monkeypatch, "Write in place")
    states = iter([None, True])
    monkeypatch.setattr(gui, "mixxx_running", lambda: next(states))
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    select(window, 1)
    optimize(window)
    before = Path(db).read_bytes()
    window.write_button.click()
    assert errors
    assert Path(db).read_bytes() == before
    assert not backups(db)


def test_close_while_running(window):
    select(window, 1)
    window.time_spin.setValue(600)
    window.optimize_button.click()
    worker = window.worker
    window.close()
    assert worker.isFinished()


@pytest.mark.parametrize("name", list(themes.THEMES))
def test_theme_is_applied_and_remembered(app, window, db, name):
    theme = themes.THEMES[name]
    select(window, 1)
    window.threshold_spin.setValue(0)
    window.theme_actions[name].trigger()
    assert app.palette().color(QPalette.ColorRole.Window).name() == theme.window
    assert "$" not in app.styleSheet()
    colors = {window.current_view.table.item(row, 0).foreground().color().name()
              for row in range(1, 20)}
    assert theme.broken in colors
    again = gui.MainWindow(db)
    assert again.theme_actions[name].isChecked()
    again.close()


def test_system_theme_restores_appearance(app, window):
    style = app.style().objectName()
    color = app.palette().color(QPalette.ColorRole.Window)
    window.theme_actions["deere"].trigger()
    window.theme_actions["latenight"].trigger()
    window.theme_actions[themes.SYSTEM].trigger()
    assert app.styleSheet() == ""
    assert app.style().objectName() == style
    assert app.palette().color(QPalette.ColorRole.Window) == color


def test_unknown_saved_theme_falls_back_to_system(window, db):
    window.settings.setValue("theme", "inconnu")
    window.settings.sync()
    again = gui.MainWindow(db)
    assert again.theme_actions[themes.SYSTEM].isChecked()
    again.close()


def test_theme_change_keeps_result(window):
    select(window, 1)
    optimize(window)
    expected = ids(window.new_order)
    window.theme_actions["latenight"].trigger()
    assert ids(window.new_order) == expected
    assert window.write_button.isEnabled()


def test_language_change_retranslates_static_and_dynamic_text(window):
    select(window, 1)
    assert set(window.language_actions) == {"system", "en", "fr"}
    assert window.language_actions["en"].text() == "English"
    assert window.language_actions["fr"].text() == "Français"
    window.language_actions["fr"].trigger()
    assert window.optimize_button.text() == "Optimiser"
    assert window.stop_button.text() == "Arrêter"
    assert window.write_button.text() == "Écrire dans Mixxx…"
    assert window.activity_actions["settings"].text() == "Paramètres"
    assert window.settings_page.theme_box.title() == "Thème"
    assert window.settings_page.language_box.title() == "Langue"
    assert window.option_labels[0].text() == "Premier morceau"
    assert window.current_view.title() == "Ordre actuel"
    assert window.current_view.table.horizontalHeaderItem(0).text() == "Morceau"
    assert window.start_combo.itemText(0) == "(libre)"
    assert "20 morceaux" in window.warning_label.text()
    assert "Coût total" in window.current_view.summary.text()
    assert window.settings.value("language") == "fr"
    locked = next(window.playlist_list.item(row) for row in range(window.playlist_list.count())
                  if window.playlist_list.item(row).data(Qt.ItemDataRole.UserRole) == 2)
    assert "[verrouillée]" in locked.text()
    window.language_actions["en"].trigger()
    assert window.optimize_button.text() == "Optimize"
    assert window.current_view.table.horizontalHeaderItem(0).text() == "Track"
    assert "20 tracks" in window.warning_label.text()
    assert "[locked]" in locked.text()


def test_language_change_preserves_completed_result(window):
    select(window, 1)
    window.start_combo.setCurrentIndex(5)
    start = window.start_combo.currentData()
    window.time_spin.setValue(12.5)
    optimize(window)
    expected = ids(window.new_order)
    current = ids(window.tracks)
    window.language_actions["fr"].trigger()
    assert window.playlist_id == 1
    assert ids(window.tracks) == current
    assert ids(window.new_order) == expected
    assert window.start_combo.currentData() == start
    assert window.seed_edit.text() == "3-10"
    assert window.time_spin.value() == 12.5
    assert window.new_view.table.rowCount() == 20
    assert window.write_button.isEnabled()
    assert "Graine : 3-10" in window.result_label.text()
    assert "Coût total" in window.new_view.summary.text()


def test_language_is_remembered(window, db):
    window.language_actions["fr"].trigger()
    again = gui.MainWindow(db)
    try:
        assert again.language_choice == "fr"
        assert again.language_actions["fr"].isChecked()
        assert again.optimize_button.text() == "Optimiser"
    finally:
        again.close()


@pytest.mark.parametrize("locale_name,language,text", [
    ("fr_CA.UTF-8", "fr", "Optimiser"),
    ("de_DE.UTF-8", "en", "Optimize"),
])
def test_system_language_and_fallback(window, monkeypatch, locale_name, language, text):
    monkeypatch.setenv("LANGUAGE", locale_name)
    window.language_actions["system"].trigger()
    assert window.settings.value("language") == "system"
    assert window.language_actions["system"].isChecked()
    assert i18n.active_language == language
    assert window.optimize_button.text() == text


def test_unknown_saved_language_uses_system(window, db, monkeypatch):
    monkeypatch.setenv("LANGUAGE", "fr_FR.UTF-8")
    window.settings.setValue("language", "unknown")
    window.settings.sync()
    again = gui.MainWindow(db)
    try:
        assert again.language_choice == "system"
        assert again.language_actions["system"].isChecked()
        assert i18n.active_language == "fr"
        assert again.optimize_button.text() == "Optimiser"
    finally:
        again.close()


def test_activity_ribbon_preserves_optimizer_and_show_library_stats(window):
    select(window, 1)
    optimize(window)
    expected = ids(window.new_order)
    assert window.activity_stack.count() == 5
    assert window.activity_ribbon.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextUnderIcon
    assert not window.activity_ribbon.isMovable()
    actions = [
        window.activity_actions[name]
        for name in ("optimizer", "statistics", "library", "harmonic", "settings")
    ]
    assert [action.text() for action in actions] == [
        "Playlist optimizer", "Playlist statistics", "Mixxx library utilities",
        "Harmonic wheel", "Settings"]
    for action in actions:
        assert action.isCheckable()
        assert not action.icon().isNull()
        assert not action.icon().pixmap(40, 40).isNull()
    assert window.activity_actions["optimizer"].isChecked()
    assert not window.activity_actions["statistics"].isChecked()
    assert not window.activity_actions["library"].isChecked()
    assert not window.activity_actions["harmonic"].isChecked()
    assert not window.activity_actions["settings"].isChecked()

    window.activity_actions["library"].trigger()
    assert window.activity_stack.currentWidget() is window.library_page
    assert window.activity_actions["library"].isChecked()
    page = window.library_page
    stats = gui.load_library_stats(window.db_path)
    assert page.stats.total_tracks == stats.total_tracks == 20
    assert page.stat_values[0].text() == "20 tracks"
    assert page.stat_values[1].text() == core.format_duration(20 * 200)
    assert page.key_table.rowCount() == 25
    assert sum(int(page.key_table.item(row, 2).text()) for row in range(24)) == stats.keyed_tracks
    assert int(page.key_table.item(24, 2).text()) == stats.missing_tracks
    assert page.key_table.item(0, 1).background().color().isValid()

    window.activity_actions["settings"].trigger()
    assert window.activity_stack.currentWidget() is window.settings_page
    window.activity_actions["optimizer"].trigger()
    assert window.activity_actions["optimizer"].isChecked()
    assert ids(window.new_order) == expected
    assert window.write_button.isEnabled()


def test_settings_activity_contains_database_configuration_theme_and_language_controls(window):
    page = window.settings_page
    assert window.findChild(QMenuBar) is None
    assert page.isAncestorOf(window.db_edit)
    assert page.isAncestorOf(window.browse_button)
    assert page.isAncestorOf(window.reload_button)
    assert page.isAncestorOf(window.config_edit)
    assert page.isAncestorOf(window.browse_config_button)
    assert page.isAncestorOf(window.genre_separator_edit)
    assert page.isAncestorOf(window.genre_separator_apply)
    assert not window.optimizer_page.isAncestorOf(window.db_edit)
    assert not window.statistics_page.isAncestorOf(window.config_edit)
    assert not window.statistics_page.isAncestorOf(window.genre_separator_edit)
    assert not hasattr(window.statistics_page, "config_edit")
    assert not hasattr(window.statistics_page, "browse_config_button")
    assert window.source_box.title() == "Playlists"
    actions = list(window.theme_actions.values()) + list(window.language_actions.values())
    for action in actions:
        widgets = [obj for obj in action.associatedObjects() if isinstance(obj, QWidget)]
        assert widgets
        assert all(page.isAncestorOf(widget) for widget in widgets)

    window.activity_actions["settings"].trigger()
    assert window.activity_stack.currentWidget() is page
    assert window.activity_actions["settings"].isChecked()
    assert page.database_box.title() == "Mixxx database"
    assert page.configuration_box.title() == "Mixxx configuration"
    assert page.genre_box.title() == "Genres"
    assert page.genre_separator_label.text() == "Separator"
    assert page.theme_box.title() == "Theme"
    assert page.language_box.title() == "Language"

    theme_button = next(
        obj for obj in window.theme_actions["deere"].associatedObjects()
        if isinstance(obj, QToolButton))
    theme_button.click()
    assert window.theme_actions["deere"].isChecked()
    language_button = next(
        obj for obj in window.language_actions["fr"].associatedObjects()
        if isinstance(obj, QToolButton))
    language_button.click()
    assert window.activity_actions["settings"].text() == "Paramètres"
    assert page.configuration_box.title() == "Configuration de Mixxx"
    assert page.genre_box.title() == "Genres"
    assert page.genre_separator_label.text() == "Séparateur"
    assert page.genre_separator_apply.text() == "Appliquer"
    assert page.theme_box.title() == "Thème"
    assert page.language_box.title() == "Langue"


def test_genre_separator_setting_updates_stats_and_persists(window, db):
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE library SET genre = ''")
        conn.execute("UPDATE library SET genre = 'House, Techno' WHERE id = 1")
        conn.execute("UPDATE library SET genre = 'House' WHERE id = 2")
        conn.execute("UPDATE library SET genre = 'Techno;House' WHERE id = 3")
    window.reload_playlists()
    select(window, 1)
    window.activity_actions["statistics"].trigger()
    page = window.statistics_page
    assert page.stats.genre_counts == {
        "House": 2, "Techno": 1, "Techno;House": 1, "": 17}
    assert page.stats.unique_genres == 3
    assert page.stat_values[13].text() == "3"

    window.activity_actions["settings"].trigger()
    window.genre_separator_edit.setText(";")
    window.genre_separator_apply.click()
    assert window.genre_separator == ";"
    assert window.settings.value(gui.GENRE_SEPARATOR_SETTING) == ";"
    assert page.stats is None
    assert window.tracks[0].genres == ["House, Techno"]
    assert window.tracks[2].genres == ["Techno", "House"]
    again = gui.MainWindow(db)
    try:
        assert again.genre_separator == ";"
        assert again.genre_separator_edit.text() == ";"
    finally:
        again.close()

    window.activity_actions["statistics"].trigger()
    stats = require_not_none(page.stats)
    assert stats.genre_counts == {
        "House, Techno": 1, "House": 2, "Techno": 1, "": 17}
    assert stats.unique_genres == 3


def test_genre_separator_rejects_invalid_values(window, errors):
    original = window.genre_separator
    for value in ("", "||"):
        window.genre_separator_edit.setText(value)
        window.genre_separator_apply.click()
        assert errors[-1] == "Genre separator must be exactly one character."
        assert window.genre_separator == original
        assert window.genre_separator_edit.text() == original


def test_history_restores_genre_separator(window):
    select(window, 1)
    window.genre_separator_edit.setText(";")
    window.genre_separator_apply.click()
    optimize(window, "3-10")
    expected = ids(window.new_order)
    assert window.history_manager.get(0)["genre_separator"] == ";"
    window.set_genre_separator(",")
    window.history_combo.setCurrentIndex(0)
    window.history_combo.activated.emit(0)
    assert window.genre_separator == ";"
    assert window.settings.value(gui.GENRE_SEPARATOR_SETTING) == ";"
    assert ids(window.new_order) == expected


def test_add_activity_supports_retranslation(window):
    page = window.add_activity("extra", gui.N_("History"), QWidget())
    action = window.activity_actions["extra"]
    assert window.activity_stack.currentWidget() is not page
    assert action.text() == "History"
    assert action.toolTip() == "History"
    window.language_actions["fr"].trigger()
    assert action.text() == "Historique"
    assert action.toolTip() == "Historique"


def test_library_stats_are_retranslated_without_losing_data(window):
    page = window.library_page
    stats = page.stats
    window.language_actions["fr"].trigger()
    assert window.activity_actions["optimizer"].text() == "Optimiseur de playlist"
    assert window.activity_actions["library"].text() == "Utilitaires de bibliothèque Mixxx"
    assert window.activity_actions["settings"].text() == "Paramètres"
    assert window.settings_page.database_box.title() == "Base Mixxx"
    assert window.settings_page.configuration_box.title() == "Configuration de Mixxx"
    assert window.settings_page.genre_separator_label.text() == "Séparateur"
    assert window.settings_page.theme_box.title() == "Thème"
    assert window.settings_page.language_box.title() == "Langue"
    assert page.stats is stats
    assert page.stats_box.title() == "Statistiques de la bibliothèque"
    assert page.key_table.horizontalHeaderItem(1).text() == "Couleur"
    assert page.stat_values[0].text() == "20 morceaux"
    assert page.stat_values[1].text() == "1 heure 6 minutes 40 secondes"
    assert page.key_table.item(24, 0).text() == "Sans clé"


def test_library_color_write_creates_backup_and_applies_palette(window, db, monkeypatch, errors):
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE library SET color = 0")
    window.library_page.apply_button.click()
    assert not errors
    assert len(backups(db)) == 1
    with sqlite3.connect(backups(db)[0]) as conn:
        assert conn.execute("SELECT DISTINCT color FROM library").fetchall() == [(0,)]
    assert "Backup" in window.library_page.result_label.text()
    with sqlite3.connect(db) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT key_id, color FROM library").fetchall()
    for row in rows:
        assert row["color"] == core.harmonic_color(row["key_id"])


def test_declined_library_color_write_changes_nothing(window, db, monkeypatch):
    monkeypatch.setattr(
        QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No)
    before = Path(db).read_bytes()
    window.library_page.apply_button.click()
    assert Path(db).read_bytes() == before
    assert not backups(db)


def test_library_color_write_refuses_running_mixxx(db, monkeypatch):
    monkeypatch.setattr(gui, "mixxx_running", lambda: True)
    before = Path(db).read_bytes()
    with pytest.raises(gui.MixxxError):
        gui.write_library_colors(db)
    assert Path(db).read_bytes() == before
    assert not backups(db)


def test_library_color_write_refuses_unknown_status_without_confirmation(db, monkeypatch):
    monkeypatch.setattr(gui, "mixxx_running", lambda: None)
    before = Path(db).read_bytes()
    with pytest.raises(gui.MixxxError):
        gui.write_library_colors(db)
    assert Path(db).read_bytes() == before
    assert not backups(db)


@pytest.mark.parametrize(
    "answer,written",
    [(QMessageBox.StandardButton.No, False), (QMessageBox.StandardButton.Yes, True)])
def test_library_color_write_has_separate_unknown_status_confirmation(
        window, db, monkeypatch, errors, answer, written):
    monkeypatch.setattr(gui, "mixxx_running", lambda: None)
    answers = iter([QMessageBox.StandardButton.Yes, answer])
    calls = []

    def question(*args):
        calls.append(args)
        return next(answers)

    monkeypatch.setattr(QMessageBox, "question", question)
    before = Path(db).read_bytes()
    window.library_page.apply_button.click()
    assert len(calls) == 2
    assert not errors
    assert len(backups(db)) == int(written)
    if not written:
        assert Path(db).read_bytes() == before


def test_library_write_is_disabled_during_optimization(window):
    assert window.library_page.apply_button.isEnabled()
    window.library_page.set_optimizer_busy(True)
    assert not window.library_page.apply_button.isEnabled()
    assert not window.library_page.refresh_button.isEnabled()
    window.library_page.set_optimizer_busy(False)
    assert window.library_page.apply_button.isEnabled()


def test_playlist_statistics_loads_saved_autodj_config_and_preserves_optimizer(window, db):
    select(window, 1)
    optimize(window)
    expected = ids(window.new_order)
    Path(db).with_name("mixxx.cfg").write_text(
        "[Auto DJ]\nTransition 2\nTransitionMode 0\n"
        "[Controls]\nCueRecall 1\n", encoding="utf-8")
    window.activity_actions["statistics"].trigger()
    page = window.statistics_page
    assert window.activity_stack.currentWidget() is page
    assert page.stats.total_tracks == 20
    assert page.stats.unique_tracks == 20
    assert page.stats.total_duration == pytest.approx(4000.0)
    assert page.stats.autodj_duration == pytest.approx(3962.0)
    assert page.stats.settings.loaded
    assert page.stat_values[0].text() == "20 entries (20 unique)"
    assert page.stat_values[1].text() == core.format_duration(4000)
    assert page.stat_values[2].text() == core.format_duration(3962)
    assert page.stat_values[8].text() == "Full Intro + Outro"
    assert page.stat_values[9].text() == "2 s"
    assert page.stat_values[10].text() == "Beginning"
    assert page.key_table.rowCount() == 25
    assert sum(int(page.key_table.item(row, 1).text()) for row in range(25)) == 20
    assert page.genre_table.rowCount() > 0
    genre_counts = [int(page.genre_table.item(row, 1).text())
                    for row in range(page.genre_table.rowCount())]
    assert genre_counts == sorted(genre_counts, reverse=True)
    assert page.rating_table.rowCount() > 0
    assert page.transition_table.rowCount() == 19
    assert "Configuration file not found" not in page.result_label.text()
    window.activity_actions["optimizer"].trigger()
    assert ids(window.new_order) == expected
    assert window.write_button.isEnabled()


def test_playlist_statistics_sort_every_column(window):
    select(window, 1)
    window.activity_actions["statistics"].trigger()
    page = window.statistics_page
    tables = (page.key_table, page.genre_table,
              page.rating_table, page.transition_table)
    for table in tables:
        assert table.isSortingEnabled()
        header = table.horizontalHeader()
        assert header.sectionsClickable()
        for column in range(table.columnCount()):
            for order in (Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder):
                table.sortItems(column, order)
                values = [
                    table.item(row, column).data(Qt.ItemDataRole.UserRole)
                    for row in range(table.rowCount())
                ]
                assert values == sorted(
                    values, reverse=order == Qt.SortOrder.DescendingOrder)
                assert header.sortIndicatorSection() == column
                assert header.sortIndicatorOrder() == order


def test_playlist_statistics_numeric_sort_uses_raw_values(window, db):
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE library SET key_id = CASE "
            "WHEN id <= 10 THEN 1 WHEN id <= 12 THEN 2 ELSE 0 END")
    select(window, 1)
    window.activity_actions["statistics"].trigger()
    table = window.statistics_page.key_table
    table.sortItems(1, Qt.SortOrder.AscendingOrder)
    counts = [int(table.item(row, 1).text()) for row in range(table.rowCount())]
    assert counts == sorted(counts)
    assert 2 in counts and 10 in counts


def test_playlist_statistics_sort_survives_refresh_and_retranslation(window):
    select(window, 1)
    window.activity_actions["statistics"].trigger()
    page = window.statistics_page
    table = page.key_table
    table.sortItems(3, Qt.SortOrder.DescendingOrder)
    expected = [
        table.item(row, 3).data(Qt.ItemDataRole.UserRole)
        for row in range(table.rowCount())
    ]
    page.refresh_button.click()
    assert table.horizontalHeader().sortIndicatorSection() == 3
    assert table.horizontalHeader().sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
    assert [table.item(row, 3).data(Qt.ItemDataRole.UserRole)
            for row in range(table.rowCount())] == expected
    window.language_actions["fr"].trigger()
    assert table.horizontalHeader().sortIndicatorSection() == 3
    assert table.horizontalHeader().sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
    assert [table.item(row, 3).data(Qt.ItemDataRole.UserRole)
            for row in range(table.rowCount())] == expected


def test_playlist_statistics_uses_settings_config_and_selection_invalidation(window, db, monkeypatch):
    select(window, 1)
    window.activity_actions["statistics"].trigger()
    page = window.statistics_page
    assert page.stats is not None
    assert "Configuration file not found" in page.result_label.text()
    select(window, 2)
    assert page.stats is None
    assert page.playlist_id == 2
    assert page.playlist_name == "Locked"
    page.refresh_button.click()
    stats = require_not_none(page.stats)
    assert stats.total_tracks == 20
    config = Path(db).with_name("custom.cfg")
    config.write_text(
        "[Auto DJ]\nTransition 4\nTransitionMode 2\n"
        "[Controls]\nCueRecall 1\n", encoding="utf-8")
    monkeypatch.setattr(
        gui.QFileDialog, "getOpenFileName", lambda *args: (str(config), ""))
    window.activity_actions["settings"].trigger()
    window.browse_config_button.click()
    assert window.config_edit.text() == str(config)
    assert window.config_path == str(config)
    assert page.config_path == str(config)
    assert page.stats is None
    window.activity_actions["statistics"].trigger()
    stats = require_not_none(page.stats)
    assert stats.settings.transition == 4.0
    assert stats.settings.mode == 2
    assert stats.autodj_duration == pytest.approx(3924.0)


def test_playlist_statistics_are_retranslated_without_losing_data(window, db):
    select(window, 1)
    Path(db).with_name("mixxx.cfg").write_text(
        "[Auto DJ]\nTransition 2\nTransitionMode 0\n"
        "[Controls]\nCueRecall 1\n", encoding="utf-8")
    window.activity_actions["statistics"].trigger()
    page = window.statistics_page
    stats = page.stats
    window.language_actions["fr"].trigger()
    assert page.stats is stats
    assert window.activity_actions["statistics"].text() == "Statistiques de playlist"
    assert page.summary_box.title() == "Vue d’ensemble de la playlist"
    assert page.stat_values[0].text() == "20 entrées (20 uniques)"
    assert page.key_table.horizontalHeaderItem(0).text() == "Clé"
    assert page.tabs.tabText(2) == "Transitions AutoDJ"
    window.language_actions["en"].trigger()
    assert page.stats is stats
    assert page.stat_values[0].text() == "20 entries (20 unique)"


def test_playlist_statistics_errors_are_retranslated(window, db):
    select(window, 1)
    Path(db).with_name("mixxx.cfg").write_text(
        "[Auto DJ]\nTransition nope\n", encoding="utf-8")
    window.activity_actions["statistics"].trigger()
    page = window.statistics_page
    assert page.stats is None
    assert "Cannot read Mixxx configuration" in page.result_label.text()
    window.language_actions["fr"].trigger()
    assert page.stats is None
    assert "Impossible de lire la configuration Mixxx" in page.result_label.text()
    window.language_actions["en"].trigger()
    assert "Cannot read Mixxx configuration" in page.result_label.text()


def test_harmonic_right_panel_split_and_radio_layout(window):
    page = window.harmonic_page
    assert page.right_panel.orientation() == Qt.Orientation.Vertical
    assert page.right_panel.widget(0) is page.mode_box
    assert page.right_panel.widget(1) is page.details_box
    assert page.details_box.isAncestorOf(page.clear_button)
    assert not hasattr(page, "mode_combo")
    for button in page.mode_buttons.values():
        assert page.mode_box.isAncestorOf(button)
    page.resize(1100, 750)
    page.show()
    QApplication.processEvents()
    sizes = page.right_panel.sizes()
    assert len(sizes) == 2
    assert abs(sizes[0] - sizes[1]) <= sum(sizes) * 0.05
    page.hide()


def test_harmonic_activity_defaults_and_empty_mode_change(window):
    window.activity_actions["harmonic"].trigger()
    page = window.harmonic_page
    assert window.activity_stack.currentWidget() is page
    assert page.mode == "compatibleAndEnergyBoost"
    assert page.mode_buttons["compatibleAndEnergyBoost"].isChecked()
    assert sum(button.isChecked() for button in page.mode_buttons.values()) == 1
    assert page.selected_key is None
    assert not page.clear_button.isEnabled()
    assert page.selected_label.text() == "No key selected."
    assert "offline" in page.description.text()
    for mode in harmonic.MODES:
        page.mode_buttons[mode].click()
        assert page.mode == mode
        assert page.mode_buttons[mode].isChecked()
        assert sum(button.isChecked() for button in page.mode_buttons.values()) == 1
        assert page.selected_key is None
        assert page.highlighted_keys == ()
        assert page.wheel.highlighted == set()


def test_harmonic_selection_details_modes_and_clear_preserve_database(window, db):
    before = Path(db).read_bytes()
    page = window.harmonic_page
    page.select_key("1A")
    expected = harmonic.highlighted_keys("1A", "compatibleAndEnergyBoost")
    assert page.selected_key == "1A"
    assert page.highlighted_keys == expected
    assert page.wheel.selected_key == "1A"
    assert page.wheel.highlighted == set(expected)
    assert page.selected_label.text() == "1A — A♭ minor"
    assert "1B" in page.highlighted_label.text()
    assert page.clear_button.isEnabled()
    page.mode_buttons["energyBoost"].click()
    assert page.selected_key == "1A"
    assert page.mode == "energyBoost"
    assert page.mode_buttons["energyBoost"].isChecked()
    assert page.highlighted_keys == harmonic.highlighted_keys("1A", "energyBoost")
    page.clear_button.click()
    assert page.selected_key is None
    assert page.highlighted_keys == ()
    assert page.wheel.highlighted == set()
    assert not page.clear_button.isEnabled()
    page.select_key("6B")
    assert page.selected_label.text() == "6B — B♭ major"
    page.wheel.cleared.emit()
    assert page.selected_key is None
    assert page.selected_label.text() == "No key selected."
    assert Path(db).read_bytes() == before


def test_harmonic_svg_hit_testing_mouse_and_resize(window):
    window.activity_actions["harmonic"].trigger()
    page = window.harmonic_page
    wheel = page.wheel
    wheel.resize(640, 640)
    wheel.show()
    QApplication.processEvents()
    for key in harmonic.WHEEL_KEYS:
        point = wheel.widget_point(wheel.key_center(key))
        assert wheel.hit_key(point) == key
    before = wheel.grab().toImage()
    point = wheel.widget_point(wheel.key_center("1A")).toPoint()
    QTest.mouseClick(
        wheel, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
    assert page.selected_key == "1A"
    assert wheel.grab().toImage() != before
    QTest.mouseDClick(
        wheel, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
    assert page.selected_key is None
    assert wheel.grab().toImage() == before
    for width, height in ((500, 700), (700, 500)):
        wheel.resize(width, height)
        QApplication.processEvents()
        target = wheel._target_rect()
        assert target.width() == target.height()
        for key in ("12B", "1B", "12A", "1A"):
            point = wheel.widget_point(wheel.key_center(key))
            assert wheel.hit_key(point) == key
    wheel.hide()


def test_harmonic_keyboard_selection_wraparound_and_escape(window):
    window.activity_actions["harmonic"].trigger()
    page = window.harmonic_page
    wheel = page.wheel
    wheel.resize(640, 640)
    wheel.show()
    wheel.setFocus()
    QApplication.processEvents()
    QTest.keyClick(wheel, Qt.Key.Key_Right)
    assert wheel.focused_key == "12B"
    QTest.keyClick(wheel, Qt.Key.Key_Enter)
    assert page.selected_key == "12B"
    QTest.keyClick(wheel, Qt.Key.Key_Left)
    assert wheel.focused_key == "1A"
    QTest.keyClick(wheel, Qt.Key.Key_Space)
    assert page.selected_key == "1A"
    QTest.keyClick(wheel, Qt.Key.Key_Escape)
    assert page.selected_key is None
    assert wheel.focused_key is None
    wheel.hide()


def test_harmonic_theme_language_and_activity_changes_preserve_state(window):
    select(window, 1)
    optimize(window)
    expected_order = ids(window.new_order)
    page = window.harmonic_page
    page.select_key("8A")
    page.mode_buttons["wholeTone"].click()
    expected_keys = page.highlighted_keys
    for theme in (themes.SYSTEM, "deere", "latenight"):
        window.apply_theme(theme)
        assert not page.wheel.grab().isNull()
        assert page.selected_key == "8A"
        assert page.mode == "wholeTone"
        assert page.highlighted_keys == expected_keys
        assert ids(window.new_order) == expected_order
    window.language_actions["fr"].trigger()
    assert window.activity_actions["harmonic"].text() == "Roue harmonique"
    assert page.clear_button.text() == "Effacer"
    assert page.mode_buttons["wholeTone"].text() == "Ton entier"
    assert page.mode_buttons["wholeTone"].isChecked()
    assert "mineur" in page.selected_label.text()
    assert page.selected_key == "8A"
    assert page.highlighted_keys == expected_keys
    window.activity_actions["settings"].trigger()
    window.activity_actions["optimizer"].trigger()
    assert page.selected_key == "8A"
    assert page.mode == "wholeTone"
    assert ids(window.new_order) == expected_order


def test_harmonic_highlight_colors_match_latenight_in_every_theme(window):
    page = window.harmonic_page
    page.select_key("1A")
    wheel = page.wheel
    images = {}
    for name in ("latenight", "deere", themes.SYSTEM):
        window.apply_theme(name)
        wheel.clearFocus()
        QApplication.processEvents()
        image = QImage(640, 640, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        wheel._renderer.render(painter, QRectF(0, 0, 640, 640))
        painter.end()
        images[name] = image
    assert harmonic_wheel.HARMONIC_COLOR_THEME is themes.THEMES["latenight"]
    assert images["deere"] == images["latenight"]
    assert images[themes.SYSTEM] == images["latenight"]


@pytest.mark.parametrize("contents", [None, "<svg>"])
def test_harmonic_artwork_failure_is_isolated(app, db, tmp_path, monkeypatch, contents):
    path = tmp_path / "missing-wheel.svg"
    if contents is not None:
        path.write_text(contents, encoding="utf-8")
    monkeypatch.setattr(harmonic_wheel, "HARMONIC_WHEEL_PATH", path)
    win = gui.MainWindow(db)
    try:
        page = win.harmonic_page
        assert not page.wheel.is_valid
        assert "could not be loaded" in page.error_label.text()
        assert not page.mode_box.isEnabled()
        assert not page.clear_button.isEnabled()
        page.select_key("1A")
        assert page.selected_key is None
        win.activity_actions["settings"].trigger()
        assert win.activity_stack.currentWidget() is win.settings_page
        win.activity_actions["optimizer"].trigger()
        assert win.activity_stack.currentWidget() is win.optimizer_page
    finally:
        win.close()
