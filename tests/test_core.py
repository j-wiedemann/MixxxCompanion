import os
import re
import sqlite3
import stat
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

import automixxx_cli as core

SCRIPT = Path(core.__file__)


def pool(db):
    playlist = core.MixxxPlaylist(db, "Set")
    tracks = sorted(playlist.read_tracks(), key=lambda t: t.pt_id)
    playlist.conn.close()
    return tracks


def ids(tracks):
    return [t.pt_id for t in tracks]


def cli(*args, language="en"):
    env = os.environ.copy()
    env["LANGUAGE"] = language
    env["LC_ALL"] = "en_US.UTF-8"
    env["LANG"] = "en_US.UTF-8"
    env.pop("LC_MESSAGES", None)
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True, env=env)


def test_self_test():
    core.self_test()


def test_split_genres_uses_separator_and_deduplicates_case_insensitively():
    assert core.split_genres(" House, techno; House,house ", ",") == [
        "House", "techno; House"]
    assert core.split_genres("House; techno; house;", ";") == ["House", "techno"]
    assert core.split_genres(" , ", ",") == []
    assert core.split_genres("House||Techno", "|") == ["House", "Techno"]
    assert core.normalize_genre_separator("") == ","
    assert core.normalize_genre_separator("||") == ","


def test_multi_genre_family_cost_uses_any_shared_family():
    multi = SimpleNamespace(families={"house", "dnb"}, family="dnb")
    house = SimpleNamespace(families={"house"}, family="house")
    techno = SimpleNamespace(families={"techno"}, family="techno")
    assert core.genre_cost(multi, house) == 0.0
    assert core.genre_cost(multi, techno) == core.GENRE_PENALTY


def test_energy_boost_uses_destination_rating():
    def track(number, rating):
        return SimpleNamespace(camelot=(number, "A"), rating=rating)

    for destination, base_cost in ((10, 2.0), (3, 2.5)):
        assert core.key_cost(track(8, 3), track(destination, 3)) == 0.0
        assert core.key_cost(track(8, 3), track(destination, 4)) == 0.0
        assert core.key_cost(track(8, 4), track(destination, 3)) == base_cost
        assert core.key_cost(track(8, 0), track(destination, 3)) == base_cost
        assert core.key_cost(track(8, 3), track(destination, 0)) == base_cost
    assert core.key_cost(track(8, 3), track(9, 4)) == 1.0


def test_optimizer_uses_shared_harmonic_primitives(monkeypatch):
    relationships = core.harmonic.relationships
    original_parse = relationships.parse
    original_distance = relationships.distance
    calls = []

    def parse(key):
        calls.append(("parse", key))
        return original_parse(key)

    def distance(source, destination):
        calls.append(("distance", source, destination))
        return original_distance(source, destination)

    monkeypatch.setattr(relationships, "parse", parse)
    monkeypatch.setattr(relationships, "distance", distance)
    assert core.camelot_from_key_id(core.key_list.index("8A")) == (8, "A")
    source = SimpleNamespace(camelot=(8, "A"), rating=0)
    destination = SimpleNamespace(camelot=(9, "A"), rating=0)
    assert core.key_cost(source, destination) == 1.0
    assert calls == [
        ("parse", "8A"),
        ("distance", (8, "A"), (9, "A")),
    ]


def test_transition_cost_breakdown(db):
    tracks = pool(db)
    a, b = tracks[:2]
    weights = core.Weights(key=2.0, bpm=3.0, genre=4.0, rating=0.5)
    parts = core.transition_cost_breakdown(a, b, weights)
    assert set(parts) == {"key", "bpm", "genre", "rating"}
    for name, raw_cost, weight in (
            ("key", core.key_cost(a, b), weights.key),
            ("bpm", core.bpm_cost(a, b), weights.bpm),
            ("genre", core.genre_cost(a, b), weights.genre),
            ("rating", core.rating_cost(a, b), weights.rating)):
        value, actual_weight, contribution = parts[name]
        assert value == raw_cost
        assert actual_weight == weight
        assert contribution == pytest.approx(value * weight)
    assert sum(part[2] for part in parts.values()) == pytest.approx(
        core.transition_cost(a, b, weights))


def test_hooks_do_not_change_result(db):
    tracks, w = pool(db), core.Weights()
    plain, _ = core.optimize(tracks, w, seed=3, iterations=20)
    assert ids(plain) == [
        11, 23, 17, 33, 27, 3, 7, 31, 13, 35,
        37, 39, 9, 29, 15, 5, 21, 1, 19, 25,
    ]
    calls = []
    hooked, done = core.optimize(
        tracks, w, seed=3, iterations=20, should_stop=lambda: False,
        on_progress=lambda n, cost: calls.append(n))
    assert ids(hooked) == ids(plain)
    assert done == 20
    assert calls == list(range(21))


def test_stopped_run_is_replayable(db):
    tracks, w = pool(db), core.Weights()
    seen, polls = [0], [0]

    def should_stop():
        # stop in the middle of the 6th iteration
        if seen[0] == 5:
            polls[0] += 1
        return polls[0] > 10

    order, done = core.optimize(
        tracks, w, seed=3, time_budget=60, should_stop=should_stop,
        on_progress=lambda n, cost: seen.__setitem__(0, n))
    assert done == 5
    replay, _ = core.optimize(tracks, w, seed=3, iterations=5)
    assert ids(order) == ids(replay)


def test_stop_before_first_result(db):
    with pytest.raises(core.Cancelled):
        core.optimize(pool(db), core.Weights(), should_stop=lambda: True)


def test_cli_simulation_then_write(db, monkeypatch):
    before = Path(db).read_bytes()
    run = cli("-d", db, "-p", "Set", "--seed", "3-10")
    assert run.returncode == 0, run.stderr
    assert re.search(r"Seed: 3-10\b", run.stdout)
    assert Path(db).read_bytes() == before

    monkeypatch.setattr(core, "mixxx_running", lambda: False)
    monkeypatch.setattr(sys, "argv", [
        str(SCRIPT), "-d", db, "-p", "Set", "--seed", "3-10", "--write"])
    core.main()
    expected, _ = core.optimize(pool(db), core.Weights(), seed=3, iterations=10)
    playlist = core.MixxxPlaylist(db, "Set")
    assert ids(playlist.read_tracks()) == ids(expected)
    playlist.conn.close()


def test_playlist_selector_rejects_duplicates_and_escapes_wildcards(db):
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO Playlists VALUES (5, 'Set', 0, 0)")
    with pytest.raises(SystemExit):
        core.MixxxPlaylist(db, "Set")
    playlist = core.MixxxPlaylist(db, playlist_id=1)
    assert playlist.playlist_id == 1
    playlist.conn.close()

    literal = "Set%_" + "\\"
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE Playlists SET name = ? WHERE id = 1", (literal,))
        conn.execute("INSERT INTO Playlists VALUES (6, ?, 0, 0)", ("SetXabc" + "\\",))
    playlist = core.MixxxPlaylist(db, "set%_" + "\\")
    assert playlist.playlist_id == 1
    playlist.conn.close()
    with pytest.raises(SystemExit):
        core.MixxxPlaylist(db, "e")


def test_playlist_selector_rejects_case_variant_candidates(db):
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO Playlists VALUES (5, 'set', 0, 0)")
    with pytest.raises(SystemExit):
        core.MixxxPlaylist(db, "Set")
    playlist = core.MixxxPlaylist(db, playlist_id=1)
    assert playlist.playlist_name == "Set"
    playlist.conn.close()


def test_start_selector_rejects_exact_and_substring_candidates():
    tracks = [
        SimpleNamespace(title="Foo", pt_id=1),
        SimpleNamespace(title="Foo bar", pt_id=2),
    ]
    with pytest.raises(SystemExit):
        core.find_start_index(tracks, title="Foo")
    assert core.find_start_index(tracks, title="Foo bar") == 1


def test_start_selector_rejects_ambiguity_and_unknown_ids(db):
    tracks = pool(db)
    expected = next(i for i, track in enumerate(tracks) if track.title == "Title 20")
    assert core.find_start_index(tracks, title="Title 20") == expected
    assert core.find_start_index(tracks, pt_id=tracks[expected].pt_id) == expected

    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE library SET title = 'Same' WHERE id IN (1, 2)")
    tracks = pool(db)
    with pytest.raises(SystemExit):
        core.find_start_index(tracks, title="Same")
    with pytest.raises(SystemExit):
        core.find_start_index(tracks, title="Missing")
    with pytest.raises(SystemExit):
        core.find_start_index(tracks, pt_id=999999)

    other = core.MixxxPlaylist(db, playlist_id=4)
    other_pt_id = other.read_tracks()[0].pt_id
    other.conn.close()
    with pytest.raises(SystemExit):
        core.find_start_index(tracks, pt_id=other_pt_id)


def test_cli_id_selectors_and_mutual_exclusion(db):
    tracks = pool(db)
    start_index = 4
    run = cli(
        "-d", db, "--playlist-id", "1", "--start-id",
        str(tracks[start_index].pt_id), "--seed", "3-10")
    assert run.returncode == 0, run.stderr
    expected, _ = core.optimize(
        tracks, core.Weights(), start_index=start_index, seed=3, iterations=10)
    new_report = run.stdout.split("=== New order ===", 1)[1]
    assert expected[0].label()[:42] in new_report

    run = cli("-d", db, "-p", "Set", "--playlist-id", "1")
    assert run.returncode != 0
    assert "not allowed with" in run.stderr


def test_cli_runs_without_pyside6(db):
    script = textwrap.dedent(
        """
        import builtins
        import runpy
        import sys

        root = sys.argv[1]
        sys.path.insert(0, root)
        sys.argv = [root + "/automixxx_cli.py"] + sys.argv[2:]
        real_import = builtins.__import__

        def blocked(name, *args, **kwargs):
            if name == "PySide6" or name.startswith("PySide6."):
                raise ImportError("PySide6 blocked")
            return real_import(name, *args, **kwargs)

        builtins.__import__ = blocked
        try:
            runpy.run_path(sys.argv[0], run_name="__main__")
        except SystemExit as error:
            if error.code not in (None, 0):
                raise
        """
    )
    env = dict(os.environ, LANGUAGE="en")
    help_run = subprocess.run(
        [sys.executable, "-c", script, str(SCRIPT.parent), "--help"],
        capture_output=True, text=True, env=env)
    assert help_run.returncode == 0, help_run.stderr
    assert "usage:" in help_run.stdout

    simulation = subprocess.run(
        [sys.executable, "-c", script, str(SCRIPT.parent),
         "-d", db, "--playlist-id", "1", "--seed", "3-10"],
        capture_output=True, text=True, env=env)
    assert simulation.returncode == 0, simulation.stderr
    assert "=== New order ===" in simulation.stdout


def test_process_confirmation_is_explicit(monkeypatch):
    answers = []
    monkeypatch.setattr("builtins.input", lambda prompt: answers.append(prompt) or "no")
    with pytest.raises(SystemExit):
        core.confirm_write_process(None)
    assert len(answers) == 1
    core.confirm_write_process(None, confirmed=True)
    core.confirm_write_process(False)
    assert len(answers) == 1
    with pytest.raises(SystemExit):
        core.confirm_write_process(True)
    assert len(answers) == 1


def test_cli_unknown_process_decline_preserves_database(db, monkeypatch):
    monkeypatch.setattr(core, "mixxx_running", lambda: None)
    monkeypatch.setattr("builtins.input", lambda prompt: "no")
    monkeypatch.setattr(sys, "argv", [
        str(SCRIPT), "-d", db, "--playlist-id", "1", "--seed", "3-10", "--write"])
    before = Path(db).read_bytes()
    with pytest.raises(SystemExit):
        core.main()
    assert Path(db).read_bytes() == before
    assert not list(Path(db).parent.glob("*.bak-*"))


def test_cli_unknown_process_noninteractive_flag(db, monkeypatch):
    monkeypatch.setattr(core, "mixxx_running", lambda: None)
    monkeypatch.setattr(
        "builtins.input", lambda prompt: (_ for _ in ()).throw(AssertionError(prompt)))
    monkeypatch.setattr(sys, "argv", [
        str(SCRIPT), "-d", db, "--playlist-id", "1", "--seed", "3-10", "--write",
        "--i-confirm-mixxx-closed"])
    core.main()
    assert len(list(Path(db).parent.glob("*.bak-*"))) == 1


def test_backups_are_unique_private_and_preserve_each_recovery_point(db):
    playlist = core.MixxxPlaylist(db, playlist_id=1)
    original = playlist.read_tracks()
    with mock.patch.object(core, "datetime") as frozen:
        frozen.now.return_value.strftime.return_value = "20260101-000000"
        first = playlist.backup()
        playlist.write_order(original[::-1])
        second = playlist.backup()
    playlist.conn.close()

    assert first != second
    assert stat.S_IMODE(Path(first).stat().st_mode) == 0o600
    assert stat.S_IMODE(Path(second).stat().st_mode) == 0o600
    with sqlite3.connect(first) as conn:
        rows = conn.execute(
            "SELECT id FROM PlaylistTracks WHERE playlist_id = 1 ORDER BY position").fetchall()
        assert [row[0] for row in rows] == ids(original)
    with sqlite3.connect(second) as conn:
        rows = conn.execute(
            "SELECT id FROM PlaylistTracks WHERE playlist_id = 1 ORDER BY position").fetchall()
        assert [row[0] for row in rows] == ids(original[::-1])


def test_backup_failure_removes_partial_file(db, monkeypatch):
    playlist = core.MixxxPlaylist(db, playlist_id=1)
    playlist.conn.close()

    def fail_connect(path):
        raise sqlite3.OperationalError("backup failed")

    monkeypatch.setattr(core.sq, "connect", fail_connect)
    with pytest.raises(sqlite3.OperationalError):
        playlist.backup()
    assert not list(Path(db).parent.glob("*.bak-*"))


@pytest.mark.parametrize("method", ["write_order", "copy_order"])
@pytest.mark.parametrize("change", ["locked", "deleted", "inserted", "replaced"])
def test_order_write_revalidates_lock_and_membership(db, method, change):
    playlist = core.MixxxPlaylist(db, playlist_id=1)
    order = playlist.read_tracks()[::-1]
    with sqlite3.connect(db) as conn:
        if change == "locked":
            conn.execute("UPDATE Playlists SET locked = 1 WHERE id = 1")
        elif change == "deleted":
            conn.execute("DELETE FROM PlaylistTracks WHERE id = ?", (order[0].pt_id,))
        elif change == "inserted":
            conn.execute(
                "INSERT INTO PlaylistTracks (playlist_id, track_id, position) VALUES (1, 1, 99)")
        else:
            conn.execute(
                "UPDATE PlaylistTracks SET id = 999999 WHERE id = ?", (order[0].pt_id,))
    before = Path(db).read_bytes()
    with pytest.raises(SystemExit):
        getattr(playlist, method)(order)
    playlist.conn.close()
    assert Path(db).read_bytes() == before


@pytest.mark.parametrize("method", ["write_order", "copy_order"])
def test_order_write_rolls_back_when_a_row_is_not_written(db, method):
    playlist = core.MixxxPlaylist(db, playlist_id=1)
    order = playlist.read_tracks()[::-1]
    with sqlite3.connect(db) as conn:
        if method == "write_order":
            conn.execute(
                """CREATE TRIGGER ignore_write BEFORE UPDATE OF position ON PlaylistTracks
                   BEGIN SELECT RAISE(IGNORE); END""")
        else:
            conn.execute(
                """CREATE TRIGGER ignore_copy BEFORE INSERT ON PlaylistTracks
                   BEGIN SELECT RAISE(IGNORE); END""")
    before = Path(db).read_bytes()
    with pytest.raises(SystemExit):
        getattr(playlist, method)(order)
    playlist.conn.close()
    assert Path(db).read_bytes() == before


def test_process_detection_handles_platform_results(monkeypatch):
    monkeypatch.setattr(core.sys, "platform", "darwin")
    monkeypatch.setattr(core, "_process_result", lambda command: SimpleNamespace(returncode=0))
    assert core.mixxx_running() is True
    monkeypatch.setattr(core, "_process_result", lambda command: SimpleNamespace(returncode=1))
    assert core.mixxx_running() is False
    monkeypatch.setattr(core, "_process_result", lambda command: SimpleNamespace(returncode=2))
    assert core.mixxx_running() is None

    monkeypatch.setattr(core.sys, "platform", "win32")
    monkeypatch.setattr(core, "_process_result", lambda command: SimpleNamespace(
        returncode=0, stdout='"mixxx.exe","123","Console","1","10,000 K"'))
    assert core.mixxx_running() is True
    monkeypatch.setattr(core, "_process_result", lambda command: SimpleNamespace(
        returncode=0, stdout="INFO: No tasks are running which match the specified criteria."))
    assert core.mixxx_running() is False
    monkeypatch.setattr(core.sys, "platform", "unsupported")
    assert core.mixxx_running() is None


def test_linux_namespace_local_proc_absence_is_unknown(monkeypatch):
    monkeypatch.setattr(core.sys, "platform", "linux")
    monkeypatch.setattr(core.os.path, "exists", lambda path: True)
    monkeypatch.setattr(core.os, "scandir", lambda path: [])
    assert core.mixxx_running() is None


def test_linux_visible_mixxx_is_running(monkeypatch):
    monkeypatch.setattr(core.sys, "platform", "linux")
    monkeypatch.setattr(core.os.path, "exists", lambda path: True)
    entry = SimpleNamespace(name="123", path="/proc/123")
    monkeypatch.setattr(core.os, "scandir", lambda path: [entry])
    monkeypatch.setattr("builtins.open", mock.mock_open(read_data="mixxx\n"))
    assert core.mixxx_running() is True


def test_copy_order_preserves_source_metadata_and_uses_unique_names(db):
    conn = sqlite3.connect(db)
    with conn:
        conn.execute("ALTER TABLE Playlists ADD COLUMN description TEXT")
        conn.execute("ALTER TABLE PlaylistTracks ADD COLUMN note TEXT")
        conn.execute("UPDATE Playlists SET description = 'keep' WHERE id = 1")
        conn.execute("UPDATE PlaylistTracks SET note = 'entry' WHERE playlist_id = 1")
    conn.close()

    playlist = core.MixxxPlaylist(db, playlist_id=1)
    original = playlist.read_tracks()
    order = original[::-1]
    copy_id, copy_name = playlist.copy_order(order)
    second_id, second_name = playlist.copy_order(order)
    assert (copy_name, second_name) == ("Set (optimized)", "Set (optimized 2)")
    assert copy_id != second_id

    source = core.MixxxPlaylist(db, playlist_id=1)
    copied = core.MixxxPlaylist(db, playlist_id=copy_id)
    assert ids(source.read_tracks()) == ids(original)
    assert [track.id for track in copied.read_tracks()] == [track.id for track in order]
    source.conn.close()
    copied.conn.close()
    playlist.conn.close()

    conn = sqlite3.connect(db)
    assert conn.execute(
        "SELECT description FROM Playlists WHERE id = ?", (copy_id,)).fetchone()[0] == "keep"
    assert conn.execute(
        "SELECT COUNT(*) FROM PlaylistTracks WHERE playlist_id = ? AND note = 'entry'",
        (copy_id,)).fetchone()[0] == len(order)
    conn.close()


def test_cli_help_is_translated():
    english = cli("--help", language="en")
    french = cli("--help", language="fr")
    assert english.returncode == french.returncode == 0
    assert "Optimize the transitions in a Mixxx playlist." in english.stdout
    assert "Optimise l'enchaînement d'une playlist Mixxx." in french.stdout
    assert "path to mixxxdb.sqlite" in english.stdout
    assert "chemin de mixxxdb.sqlite" in french.stdout


def test_cli_french_preserves_order_and_seed(db):
    args = ("-d", db, "-p", "Set", "--seed", "3-10")
    english = cli(*args, language="en")
    french = cli(*args, language="fr")
    assert english.returncode == french.returncode == 0
    assert "Playlist 'Set': 20 tracks" in english.stdout
    assert "Playlist 'Set' : 20 morceaux" in french.stdout
    assert "Optimization (10 iterations)..." in english.stdout
    assert "Optimisation (10 itérations)..." in french.stdout
    assert re.search(r"Seed: 3-10\b", english.stdout)
    assert re.search(r"Graine : 3-10\b", french.stdout)
    pattern = r"^\s*\d+\s+(Artist \d+ - Title \d+)"
    assert re.findall(pattern, english.stdout, re.MULTILINE) == re.findall(
        pattern, french.stdout, re.MULTILINE)


def test_harmonic_color_palette_is_deterministic():
    colors = [core.harmonic_color(key_id) for key_id in range(1, 25)]
    assert len(set(colors)) == 24
    for color in colors:
        assert color is not None
        assert 0 <= color <= 0xFFFFFF
    assert colors == [core.harmonic_color(key_id) for key_id in range(1, 25)]
    assert core.harmonic_color(0) is None
    assert core.harmonic_color(25) is None
    assert core.harmonic_color(core.key_list.index("1A")) != core.harmonic_color(
        core.key_list.index("1B"))


def test_library_stats_exclude_deleted_tracks(db):
    first_a = core.key_list.index("1A")
    first_b = core.key_list.index("1B")
    with sqlite3.connect(db) as conn:
        conn.execute("ALTER TABLE library ADD COLUMN mixxx_deleted INTEGER DEFAULT 0")
        conn.execute("UPDATE library SET duration = 60, key_id = 0")
        conn.execute("UPDATE library SET key_id = ? WHERE id IN (1, 2)", (first_a,))
        conn.execute("UPDATE library SET key_id = ? WHERE id = 3", (first_b,))
        conn.execute("UPDATE library SET mixxx_deleted = 1 WHERE id = 4")
    library = core.MixxxLibrary(db)
    try:
        stats = library.read_stats()
    finally:
        library.conn.close()
    assert stats.total_tracks == 19
    assert stats.total_duration == 19 * 60
    assert stats.key_counts == {first_a: 2, first_b: 1}
    assert stats.keyed_tracks == 3
    assert stats.missing_tracks == 16
    assert stats.percentage(3) == pytest.approx(100 * 3 / 19)
    assert stats.color_supported


def test_library_color_write_is_idempotent(db):
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE library SET color = 0")
        keyed = conn.execute(
            "SELECT COUNT(*) FROM library WHERE key_id BETWEEN 1 AND 24").fetchone()[0]
    library = core.MixxxLibrary(db)
    try:
        result = library.write_key_colors()
        rows = library.conn.execute(
            "SELECT id, key_id, color FROM library ORDER BY id").fetchall()
        second = library.write_key_colors()
    finally:
        library.conn.close()
    assert result == {
        "tracks": 20, "changed": 20, "colored": keyed, "cleared": 20 - keyed}
    assert second["changed"] == 0
    for row in rows:
        assert row["color"] == core.harmonic_color(row["key_id"])


def test_library_without_color_column_supports_stats_only(tmp_path):
    path = tmp_path / "old.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE library (id INTEGER PRIMARY KEY, key_id INTEGER, duration REAL)")
        conn.execute("INSERT INTO library VALUES (1, 1, 60)")
    library = core.MixxxLibrary(str(path))
    try:
        assert not library.read_stats().color_supported
        with pytest.raises(SystemExit):
            library.write_key_colors()
    finally:
        library.conn.close()


def test_format_duration_uses_all_nonzero_units():
    assert core.format_duration(90061) == "1 day 1 hour 1 minute 1 second"
    assert core.format_duration(60) == "1 minute"
    assert core.format_duration(0) == "0 seconds"


def timing_track(pt_id, duration=100.0, intro=(None, None), outro=(None, None),
                 first_sound=None, last_sound=None, main_cue=None, first_hotcue=None):
    return SimpleNamespace(
        id=pt_id,
        pt_id=pt_id,
        duration=duration,
        intro_start=intro[0],
        intro_end=intro[1],
        outro_start=outro[0],
        outro_end=outro[1],
        first_sound=first_sound,
        last_sound=last_sound,
        main_cue=main_cue,
        first_hotcue=first_hotcue,
    )


def auto_dj_settings(transition=10.0, mode=2, cue_recall=1):
    return core.AutoDJSettings(
        "", loaded=True, transition=transition, mode=mode, cue_recall=cue_recall)


def test_read_auto_dj_settings_and_defaults(tmp_path):
    path = tmp_path / "mixxx.cfg"
    settings = core.read_auto_dj_settings(str(path))
    assert not settings.loaded
    assert settings.transition == 10.0
    assert settings.mode == 0
    assert settings.cue_recall == 3
    path.write_text(
        "[Auto DJ]\nTransition 2.5\nTransitionMode 1\n"
        "[Controls]\nCueRecall 4\n", encoding="utf-8")
    settings = core.read_auto_dj_settings(str(path))
    assert settings.loaded
    assert settings.transition == 2.5
    assert settings.mode == 1
    assert settings.cue_recall == 4
    path.write_text("[Auto DJ]\nTransition nope\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        core.read_auto_dj_settings(str(path))


def test_autodj_fixed_full_track_overlap_and_negative_gap():
    tracks = [timing_track(1), timing_track(2), timing_track(3)]
    duration, transitions, skipped = core.estimate_autodj_timeline(
        tracks, auto_dj_settings(transition=10.0, mode=2))
    assert duration == pytest.approx(280.0)
    assert [transition["overlap"] for transition in transitions] == [10.0, 10.0]
    assert skipped == 0
    duration, transitions, _ = core.estimate_autodj_timeline(
        tracks, auto_dj_settings(transition=-5.0, mode=2))
    assert duration == pytest.approx(310.0)
    assert [transition["gap"] for transition in transitions] == [5.0, 5.0]


def test_autodj_full_intro_outro_uses_shorter_section():
    tracks = [
        timing_track(1, outro=(80.0, 100.0)),
        timing_track(2, intro=(0.0, 10.0)),
    ]
    duration, transitions, _ = core.estimate_autodj_timeline(
        tracks, auto_dj_settings(transition=2.0, mode=0))
    assert duration == pytest.approx(190.0)
    assert transitions[0]["fade_begin"] == pytest.approx(90.0)
    assert transitions[0]["fade_end"] == pytest.approx(100.0)
    assert transitions[0]["overlap"] == pytest.approx(10.0)
    duration, transitions, _ = core.estimate_autodj_timeline(
        tracks, auto_dj_settings(transition=2.0, mode=1))
    assert duration == pytest.approx(180.0)
    assert transitions[0]["fade_begin"] == pytest.approx(80.0)
    assert transitions[0]["fade_end"] == pytest.approx(90.0)


def test_autodj_intro_or_outro_alone_sets_transition_length():
    outro_only = [timing_track(1, outro=(80.0, 100.0)), timing_track(2)]
    duration, transitions, _ = core.estimate_autodj_timeline(
        outro_only, auto_dj_settings(transition=2.0, mode=0))
    assert duration == pytest.approx(180.0)
    assert transitions[0]["overlap"] == pytest.approx(20.0)
    intro_only = [timing_track(1), timing_track(2, intro=(0.0, 10.0))]
    duration, transitions, _ = core.estimate_autodj_timeline(
        intro_only, auto_dj_settings(transition=2.0, mode=0))
    assert duration == pytest.approx(190.0)
    assert transitions[0]["overlap"] == pytest.approx(10.0)


def test_autodj_uses_effective_overlap_when_start_is_inside_fade():
    tracks = [
        timing_track(1, main_cue=95.0),
        timing_track(2, intro=(0.0, 100.0)),
    ]
    duration, transitions, _ = core.estimate_autodj_timeline(
        tracks, auto_dj_settings(transition=10.0, mode=0, cue_recall=0))
    assert duration == pytest.approx(100.0)
    assert transitions[0]["fade_begin"] == pytest.approx(95.0)
    assert transitions[0]["fade_end"] == pytest.approx(100.0)
    assert transitions[0]["overlap"] == pytest.approx(5.0)


def test_autodj_effective_overlap_across_consecutive_cue_transitions():
    tracks = [
        timing_track(1, main_cue=95.0),
        timing_track(2, intro=(0.0, 100.0), outro=(80.0, 100.0)),
        timing_track(3, intro=(0.0, 100.0)),
    ]
    duration, transitions, _ = core.estimate_autodj_timeline(
        tracks, auto_dj_settings(transition=10.0, mode=0, cue_recall=0))
    assert duration == pytest.approx(180.0)
    assert [transition["overlap"] for transition in transitions] == [5.0, 20.0]


def test_autodj_skip_silence_uses_sound_range():
    tracks = [
        timing_track(1, first_sound=10.0, last_sound=90.0),
        timing_track(2, first_sound=10.0, last_sound=90.0),
    ]
    duration, transitions, _ = core.estimate_autodj_timeline(
        tracks, auto_dj_settings(transition=5.0, mode=3, cue_recall=2))
    assert duration == pytest.approx(165.0)
    assert transitions[0]["fade_begin"] == pytest.approx(85.0)
    assert transitions[0]["fade_end"] == pytest.approx(90.0)
    assert transitions[0]["to_start"] == pytest.approx(10.0)


def test_autodj_negative_gap_with_nonzero_incoming_start():
    tracks = [
        timing_track(1, first_sound=10.0, last_sound=90.0),
        timing_track(2, first_sound=10.0, last_sound=90.0),
    ]
    duration, transitions, _ = core.estimate_autodj_timeline(
        tracks, auto_dj_settings(transition=-5.0, mode=3, cue_recall=2))
    assert duration == pytest.approx(175.0)
    assert transitions[0]["gap"] == pytest.approx(5.0)
    assert transitions[0]["to_start"] == pytest.approx(5.0)


def test_autodj_accepts_negative_preroll_but_not_nonpositive_last_sound():
    track = timing_track(1, main_cue=-5.0, last_sound=-5.0)
    duration, _, _ = core.estimate_autodj_timeline(
        [track], auto_dj_settings(mode=2, cue_recall=0))
    assert duration == pytest.approx(105.0)
    assert core.last_sound_seconds(track) == pytest.approx(100.0)


def test_cue_times_use_only_the_exact_legacy_sentinel_as_invalid():
    track = SimpleNamespace(samplerate=1000.0)
    assert core.MixxxPlaylist.cue_times(track, -20000, 0) == (-10.0, None)
    assert core.MixxxPlaylist.cue_times(track, -1, 2000) == (None, 1.0)
    assert core.MixxxPlaylist.cue_times(track, -2, 2000) == (-0.001, 0.999)


def test_autodj_first_track_cue_recall():
    track = timing_track(
        1, intro=(20.0, 30.0), first_sound=5.0,
        main_cue=15.0, first_hotcue=25.0)
    expected = {0: 85.0, 1: 100.0, 2: 95.0, 3: 80.0, 4: 75.0}
    for cue_recall, duration in expected.items():
        actual, transitions, _ = core.estimate_autodj_timeline(
            [track], auto_dj_settings(mode=2, cue_recall=cue_recall))
        assert actual == pytest.approx(duration)
        assert transitions == []


def test_autodj_skips_short_entries():
    tracks = [timing_track(1, duration=0.1), timing_track(2), timing_track(3)]
    duration, transitions, skipped = core.estimate_autodj_timeline(
        tracks, auto_dj_settings(transition=10.0, mode=2))
    assert duration == pytest.approx(190.0)
    assert len(transitions) == 1
    assert skipped == 1


def test_playlist_stats_reads_stereo_cue_frames_and_config(db, tmp_path):
    config = tmp_path / "mixxx.cfg"
    config.write_text(
        "[Auto DJ]\nTransition 2\nTransitionMode 0\n"
        "[Controls]\nCueRecall 1\n", encoding="utf-8")
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE library SET duration = 100, samplerate = 1000")
        conn.execute(
            "INSERT INTO cues VALUES (1, 1, 7, 160000, 40000, -1, '', 0)")
        conn.execute(
            "INSERT INTO cues VALUES (2, 2, 6, 0, 20000, -1, '', 0)")
        conn.execute(
            "INSERT INTO cues VALUES (3, 2, 1, 10000, 0, 0, '', 0)")
    playlist = core.MixxxPlaylist(db, playlist_id=1)
    try:
        stats = playlist.read_stats(str(config))
    finally:
        playlist.conn.close()
    assert stats.total_tracks == 20
    assert stats.unique_tracks == 20
    assert stats.total_duration == pytest.approx(2000.0)
    assert stats.autodj_duration == pytest.approx(1954.0)
    assert stats.duration_difference == pytest.approx(46.0)
    assert stats.total_overlap == pytest.approx(46.0)
    assert len(stats.transitions) == 19
    first = stats.transitions[0]
    assert first["fade_begin"] == pytest.approx(90.0)
    assert first["fade_end"] == pytest.approx(100.0)
    assert first["to_start"] == pytest.approx(0.0)
    assert first["overlap"] == pytest.approx(10.0)
    assert first["cue_based"]
    assert stats.complete_intro_tracks == 1
    assert stats.complete_outro_tracks == 1
    assert stats.hotcue_tracks == 1
    assert stats.cue_sample_rate_missing == 0
    assert stats.settings.loaded
    assert stats.settings.transition == 2.0


def test_playlist_stats_count_duplicate_entries_and_missing_metadata(db, tmp_path):
    with sqlite3.connect(db) as conn:
        conn.execute(
            "INSERT INTO PlaylistTracks (playlist_id, track_id, position) VALUES (1, 1, 21)")
        conn.execute(
            """UPDATE library SET artist = '', title = '', genre = '', bpm = 0,
               key_id = 0, rating = 0 WHERE id = 1""")
    playlist = core.MixxxPlaylist(db, playlist_id=1)
    try:
        stats = playlist.read_stats(str(tmp_path / "missing.cfg"))
    finally:
        playlist.conn.close()
    assert stats.total_tracks == 21
    assert stats.unique_tracks == 20
    assert stats.total_duration == pytest.approx(4200.0)
    assert stats.autodj_duration == pytest.approx(4000.0)
    assert stats.missing_counts == {
        "artist": 2,
        "title": 2,
        "genre": 2,
        "bpm": 2,
        "key": stats.missing_tracks,
        "rating": sum(1 for track in pool(db) if track.rating <= 0),
        "duration": 0,
    }
    assert stats.genre_counts[""] == 2
    assert stats.percentage(stats.total_tracks) == 100.0


def test_playlist_stats_count_individual_genres_with_configured_separator(db, tmp_path):
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE library SET genre = ''")
        conn.execute(
            "UPDATE library SET genre = 'House, Techno, house' WHERE id = 1")
        conn.execute("UPDATE library SET genre = 'house' WHERE id = 2")
        conn.execute("UPDATE library SET genre = 'Techno; House' WHERE id = 3")
    playlist = core.MixxxPlaylist(db, playlist_id=1)
    try:
        comma = playlist.read_stats(str(tmp_path / "missing.cfg"), ",")
        semicolon = playlist.read_stats(str(tmp_path / "missing.cfg"), ";")
    finally:
        playlist.conn.close()
    assert comma.genre_counts == {
        "House": 2, "Techno": 1, "Techno; House": 1, "": 17}
    assert comma.unique_genres == 3
    assert comma.missing_counts["genre"] == 17
    assert comma.percentage(comma.genre_counts["House"]) == pytest.approx(10.0)
    assert semicolon.genre_counts == {
        "House, Techno, house": 1, "house": 2, "Techno": 1, "": 17}
    assert semicolon.unique_genres == 3
    assert semicolon.missing_counts["genre"] == 17


def test_playlist_stats_support_old_schema_without_cues_or_samplerate(db, tmp_path):
    with sqlite3.connect(db) as conn:
        conn.execute("DROP TABLE cues")
        conn.execute("ALTER TABLE library DROP COLUMN samplerate")
        conn.execute("ALTER TABLE library DROP COLUMN cuepoint")
    playlist = core.MixxxPlaylist(db, playlist_id=1)
    try:
        stats = playlist.read_stats(str(tmp_path / "missing.cfg"))
    finally:
        playlist.conn.close()
    assert not stats.cues_supported
    assert stats.total_duration == pytest.approx(4000.0)
    assert stats.autodj_duration == pytest.approx(3810.0)
    assert stats.cue_sample_rate_missing == 0


def test_playlist_stats_use_legacy_main_cue_without_cues_table(db, tmp_path):
    config = tmp_path / "mixxx.cfg"
    config.write_text(
        "[Auto DJ]\nTransition 2\nTransitionMode 2\n"
        "[Controls]\nCueRecall 0\n", encoding="utf-8")
    with sqlite3.connect(db) as conn:
        conn.execute("DROP TABLE cues")
        conn.execute("UPDATE library SET duration = 100, samplerate = 1000, cuepoint = 0")
        conn.execute("UPDATE library SET cuepoint = 20000 WHERE id = 1")
    playlist = core.MixxxPlaylist(db, playlist_id=1)
    try:
        stats = playlist.read_stats(str(config))
    finally:
        playlist.conn.close()
    assert not stats.cues_supported
    assert stats.autodj_duration == pytest.approx(1952.0)


def test_playlist_stats_filter_then_deduplicate_numbered_cues(db):
    with sqlite3.connect(db) as conn:
        conn.execute(
            "UPDATE library SET duration = 100, samplerate = 1000 WHERE id IN (2, 3, 4)")
        conn.executemany(
            "INSERT INTO cues VALUES (?, ?, ?, ?, ?, ?, '', ?)",
            [
                (1, 2, 1, 10000, 0, 0, 1),
                (2, 2, 5, 20000, 2000, 0, 1),
                (3, 2, 1, 30000, 0, 1, 1),
                (4, 2, 4, 40000, 0, 1, 1),
                (5, 2, 1, 0, 0, 1, 0),
                (6, 2, 1, 50000, 0, 1, 1),
                (7, 3, 5, 10000, 2000, 0, 1),
                (8, 4, 1, 0, 0, 0, 0),
            ])
    playlist = core.MixxxPlaylist(db, playlist_id=1)
    try:
        tracks = playlist.read_tracks()
        assert playlist.read_cues(tracks)
    finally:
        playlist.conn.close()
    assert tracks[1].has_hotcues
    assert tracks[1].first_hotcue is None
    assert not tracks[2].has_hotcues
    assert tracks[2].first_hotcue is None
    assert not tracks[3].has_hotcues


def test_playlist_stats_use_last_main_intro_outro_and_first_sound_range(db):
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE library SET duration = 100, samplerate = 1000 WHERE id = 2")
        conn.executemany(
            "INSERT INTO cues VALUES (?, 2, ?, ?, ?, -1, '', 1)",
            [
                (1, 2, 10000, 0),
                (2, 2, 30000, 0),
                (3, 6, 0, 20000),
                (4, 6, 20000, 20000),
                (5, 7, 140000, 20000),
                (6, 7, 160000, 20000),
                (7, 8, 0, 20000),
                (8, 8, 20000, 20000),
            ])
    playlist = core.MixxxPlaylist(db, playlist_id=1)
    try:
        tracks = playlist.read_tracks()
        assert playlist.read_cues(tracks)
    finally:
        playlist.conn.close()
    track = tracks[1]
    assert track.main_cue == pytest.approx(15.0)
    assert (track.intro_start, track.intro_end) == (10.0, 20.0)
    assert (track.outro_start, track.outro_end) == (80.0, 90.0)
    assert (track.first_sound, track.last_sound) == (0.0, 10.0)


def test_playlist_stats_report_cues_with_missing_sample_rate(db, tmp_path):
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE library SET samplerate = 0 WHERE id = 1")
        conn.execute(
            "INSERT INTO cues VALUES (1, 1, 6, 0, 20000, -1, '', 0)")
    playlist = core.MixxxPlaylist(db, playlist_id=1)
    try:
        stats = playlist.read_stats(str(tmp_path / "missing.cfg"))
    finally:
        playlist.conn.close()
    assert stats.cues_supported
    assert stats.cue_sample_rate_missing == 1
