import os
import random
import sqlite3
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import automixxx_i18n as i18n


@pytest.fixture(autouse=True)
def english_catalog():
    i18n.set_language("en")
    yield
    i18n.set_language("en")


@pytest.fixture
def db(tmp_path):
    """Minimal Mixxx database: 1 = Set, 2 = locked, 3 = hidden, 4 = too short."""
    path = tmp_path / "mixxxdb.sqlite"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE Playlists (id INTEGER PRIMARY KEY, name TEXT,
            hidden INTEGER DEFAULT 0 NOT NULL, locked INTEGER DEFAULT 0);
        CREATE TABLE PlaylistTracks (id INTEGER PRIMARY KEY, playlist_id INTEGER,
            track_id INTEGER, position INTEGER);
        CREATE TABLE library (id INTEGER PRIMARY KEY, title TEXT, artist TEXT,
            genre TEXT, bpm FLOAT, key TEXT, key_id INTEGER, duration FLOAT,
            rating INTEGER, color INTEGER, samplerate FLOAT, cuepoint INTEGER);
        CREATE TABLE cues (id INTEGER PRIMARY KEY, track_id INTEGER,
            type INTEGER, position FLOAT, length FLOAT,
            hotcue INTEGER DEFAULT -1, label TEXT DEFAULT '', color INTEGER);
        INSERT INTO Playlists VALUES
            (1, 'Set', 0, 0), (2, 'Locked', 0, 1), (3, 'Hidden', 2, 0), (4, 'Short', 0, 0);
        """)
    rng = random.Random(1)
    for i in range(1, 21):
        conn.execute(
            """INSERT INTO library
               (id, title, artist, genre, bpm, key, key_id, duration,
                rating, color, samplerate, cuepoint)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (i, f"Title {i}", f"Artist {i}", rng.choice(["House", "Techno", "DnB"]),
             rng.uniform(85, 175), "", rng.randint(0, 24), 200, rng.randint(0, 5),
             None, 44100, 0))
        for playlist in (1, 2):
            conn.execute(
                "INSERT INTO PlaylistTracks (playlist_id, track_id, position) VALUES (?,?,?)",
                (playlist, i, i))
    conn.execute(
        "INSERT INTO PlaylistTracks (playlist_id, track_id, position) VALUES (4, 1, 1)")
    conn.commit()
    conn.close()
    return str(path)
