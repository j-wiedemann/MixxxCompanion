#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
automixxx - reorder a Mixxx playlist to minimize "breaks".

Principle
---------
Each transition A -> B gets a cost (0 = perfect transition) made up of:
  * harmonic key (Camelot / Lancelot wheel, with rating-aware "energy boost" +2 and +7)
  * BPM (relative difference, including half-time / double-time)
  * genre (penalty when moving from one family to another, e.g. House -> DnB)
  * rating (rating difference, low weight)

We then search for the order of ALL tracks that minimizes the sum of transition
costs (asymmetric traveling salesman problem):
nearest neighbor  ->  2-opt + or-opt  ->  iterated local search (ILS).

Genre / BPM: Drum & Bass tracks whose BPM is half notated
(e.g. 87 instead of 174) are automatically doubled. More generally, an
x2 / x0.5 transition is accepted (with a small penalty).

Usage
-----
    python3 automixxx_cli.py -p "My playlist"                  # simulation (nothing is written)
    python3 automixxx_cli.py -p "My playlist" -s "Title"       # force the first track
    python3 automixxx_cli.py -p "My playlist" --seed 1234-567  # replay a previous order
    python3 automixxx_cli.py -p "My playlist" --write          # write to Mixxx (auto backup)

Close Mixxx before using --write.
"""

import argparse
import colorsys
import csv
import math
import os
import random
import sqlite3 as sq
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Optional

import automixxx_harmonic as harmonic
from automixxx_i18n import _, ngettext, set_language

# --------------------------------------------------------------------------- #
#  Keys: Mixxx internal numbering (key_id 1..24) -> Camelot notation
# --------------------------------------------------------------------------- #
key_list = [
    None,
    '8B', '3B', '10B', '5B', '12B', '7B', '2B', '9B', '4B', '11B', '6B', '1B',
    '5A', '12A', '7A', '2A', '9A', '4A', '11A', '6A', '1A', '8A', '3A', '10A',
]


def camelot_from_key_id(key_id):
    """Mixxx key_id -> (number 1..12, letter 'A'/'B') or None if unknown."""
    if not key_id or not (0 < key_id < len(key_list)):
        return None
    label = key_list[key_id]
    return harmonic.relationships.parse(label)


def harmonic_color(key_id):
    camelot = camelot_from_key_id(key_id)
    if camelot is None:
        return None
    number, letter = camelot
    saturation, value = (0.72, 0.78) if letter == "A" else (0.48, 1.0)
    red, green, blue = colorsys.hsv_to_rgb((number - 1) / 12.0, saturation, value)
    return ((round(red * 255) << 16) | (round(green * 255) << 8)
            | round(blue * 255))


class LibraryStats:
    def __init__(self, total_tracks, total_duration, key_counts, color_supported):
        self.total_tracks = total_tracks
        self.total_duration = total_duration
        self.key_counts = dict(key_counts)
        self.color_supported = color_supported

    @property
    def keyed_tracks(self):
        return sum(self.key_counts.values())

    @property
    def missing_tracks(self):
        return self.total_tracks - self.keyed_tracks

    def percentage(self, count):
        return 100.0 * count / self.total_tracks if self.total_tracks else 0.0


def format_duration(seconds):
    remaining = int(round(max(0.0, seconds)))
    days, remaining = divmod(remaining, 86400)
    hours, remaining = divmod(remaining, 3600)
    minutes, seconds = divmod(remaining, 60)
    parts = []
    if days:
        parts.append(ngettext(
            "{count} day", "{count} days", days).format(count=days))
    if hours:
        parts.append(ngettext(
            "{count} hour", "{count} hours", hours).format(count=hours))
    if minutes:
        parts.append(ngettext(
            "{count} minute", "{count} minutes", minutes).format(count=minutes))
    if seconds or not parts:
        parts.append(ngettext(
            "{count} second", "{count} seconds", seconds).format(count=seconds))
    return " ".join(parts)


class AutoDJSettings:
    def __init__(self, config_path, loaded=False, transition=10.0, mode=0, cue_recall=3):
        self.config_path = config_path
        self.loaded = loaded
        self.transition = transition
        self.mode = mode
        self.cue_recall = cue_recall


def read_auto_dj_settings(config_path):
    path = os.path.expanduser(config_path)
    settings = AutoDJSettings(path)
    if not os.path.isfile(path):
        return settings
    values = {}
    section = ""
    try:
        with open(path, encoding="utf-8") as stream:
            for raw_line in stream:
                line = raw_line.strip()
                if not line or line.startswith(("#", ";")):
                    continue
                if line.startswith("[") and line.endswith("]"):
                    section = line[1:-1].strip()
                    continue
                if section not in ("Auto DJ", "Controls"):
                    continue
                if "=" in line:
                    key, value = line.split("=", 1)
                elif ":" in line:
                    key, value = line.split(":", 1)
                else:
                    parts = line.split(None, 1)
                    key = parts[0]
                    value = parts[1] if len(parts) > 1 else ""
                key = key.strip()
                if ((section == "Auto DJ" and key in ("Transition", "TransitionMode"))
                        or (section == "Controls" and key == "CueRecall")):
                    values[key] = value.strip()
        settings.transition = float(values.get("Transition") or 10.0)
        settings.mode = int(values.get("TransitionMode") or 0)
        settings.cue_recall = int(values.get("CueRecall") or 3)
        if not math.isfinite(settings.transition):
            raise ValueError("non-finite transition")
    except (OSError, UnicodeError, ValueError, OverflowError) as e:
        sys.exit(_("Cannot read Mixxx configuration {path}: {error}").format(
            path=path, error=e))
    settings.loaded = True
    return settings


def track_duration(track):
    try:
        value = float(track.duration or 0.0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return value if math.isfinite(value) and value > 0.0 else 0.0


class PlaylistStats:
    def __init__(self, tracks, settings, cues_supported, autodj_duration,
                 transitions, skipped_short_tracks, genre_separator=","):
        self.settings = settings
        self.genre_separator = normalize_genre_separator(genre_separator)
        self.cues_supported = cues_supported
        self.total_tracks = len(tracks)
        self.unique_tracks = len({track.id for track in tracks})
        self.total_duration = sum(track_duration(track) for track in tracks)
        self.autodj_duration = autodj_duration
        self.transitions = transitions
        self.skipped_short_tracks = skipped_short_tracks
        self.key_counts = {}
        self.key_durations = {}
        self.genre_counts = {}
        self.genre_names = {}
        self.rating_counts = {}
        self.missing_counts = {
            name: 0 for name in (
                "artist", "title", "genre", "bpm", "key", "rating", "duration")
        }
        self.intro_tracks = 0
        self.complete_intro_tracks = 0
        self.outro_tracks = 0
        self.complete_outro_tracks = 0
        self.hotcue_tracks = 0
        self.cue_sample_rate_missing = len({
            track.id for track in tracks if track.cues_missing_sample_rate})
        bpms = []
        for track in tracks:
            duration = track_duration(track)
            key_id = track.key_id if track.camelot is not None else None
            if key_id is not None:
                self.key_counts[key_id] = self.key_counts.get(key_id, 0) + 1
                self.key_durations[key_id] = self.key_durations.get(key_id, 0.0) + duration
            else:
                self.missing_counts["key"] += 1
            genres = split_genres(track.genre, self.genre_separator)
            if not genres:
                self.missing_counts["genre"] += 1
                self.genre_counts[""] = self.genre_counts.get("", 0) + 1
            for genre in genres:
                folded = genre.casefold()
                display = self.genre_names.setdefault(folded, genre)
                self.genre_counts[display] = self.genre_counts.get(display, 0) + 1
            rating = int(track.rating or 0)
            self.rating_counts[rating] = self.rating_counts.get(rating, 0) + 1
            if rating <= 0:
                self.missing_counts["rating"] += 1
            if not track.artist.strip():
                self.missing_counts["artist"] += 1
            if not track.title.strip():
                self.missing_counts["title"] += 1
            if not math.isfinite(track.bpm) or track.bpm <= 0.0:
                self.missing_counts["bpm"] += 1
            else:
                bpms.append(track.bpm)
            if duration <= 0.0:
                self.missing_counts["duration"] += 1
            intro_start_valid = valid_cue_time(track.intro_start, duration)
            intro_end_valid = valid_cue_time(track.intro_end, duration)
            outro_start_valid = valid_cue_time(track.outro_start, duration)
            outro_end_valid = valid_cue_time(track.outro_end, duration)
            has_intro = intro_start_valid or intro_end_valid
            has_outro = outro_start_valid or outro_end_valid
            self.intro_tracks += has_intro
            self.outro_tracks += has_outro
            self.complete_intro_tracks += bool(
                intro_start_valid and intro_end_valid
                and track.intro_end > track.intro_start)
            self.complete_outro_tracks += bool(
                outro_start_valid and outro_end_valid
                and track.outro_end > track.outro_start)
            self.hotcue_tracks += track.has_hotcues
        self.bpm_minimum = min(bpms) if bpms else None
        self.bpm_maximum = max(bpms) if bpms else None
        self.bpm_average = sum(bpms) / len(bpms) if bpms else None
        self.unique_genres = len(self.genre_names)

    @property
    def keyed_tracks(self):
        return sum(self.key_counts.values())

    @property
    def missing_tracks(self):
        return self.total_tracks - self.keyed_tracks

    @property
    def average_duration(self):
        return self.total_duration / self.total_tracks if self.total_tracks else 0.0

    @property
    def duration_difference(self):
        return self.total_duration - self.autodj_duration

    @property
    def total_overlap(self):
        return sum(transition["overlap"] for transition in self.transitions)

    @property
    def total_gap(self):
        return sum(transition["gap"] for transition in self.transitions)

    def percentage(self, count):
        return 100.0 * count / self.total_tracks if self.total_tracks else 0.0


# --------------------------------------------------------------------------- #
#  Genres
# --------------------------------------------------------------------------- #
GENRE_FAMILIES = [
    ("dnb", ("drum & bass", "drum and bass", "drum'n'bass", "drum n bass",
             "drumnbass", "drum&bass", "d&b", "dnb", "d'n'b", "jungle",
             "neurofunk", "liquid funk", "jump up", "jumpup")),
    ("hiphop", ("hip hop", "hip-hop", "hiphop", "rap", "trap", "boom bap")),
    ("house", ("house", "garage", "disco")),
    ("techno", ("techno", "trance")),
    ("breaks", ("breakbeat", "breaks", "electro")),
    ("downtempo", ("downtempo", "chill", "ambient", "trip hop", "trip-hop")),
]


DEFAULT_GENRE_SEPARATOR = ","


def normalize_genre_separator(value):
    return (value if isinstance(value, str) and len(value) == 1
            else DEFAULT_GENRE_SEPARATOR)


def split_genres(genre, separator=DEFAULT_GENRE_SEPARATOR):
    separator = normalize_genre_separator(separator)
    genres = []
    seen = set()
    for value in str(genre or "").split(separator):
        value = value.strip()
        folded = value.casefold()
        if value and folded not in seen:
            genres.append(value)
            seen.add(folded)
    return genres


def genre_families(genre, separator=DEFAULT_GENRE_SEPARATOR):
    families = set()
    for value in split_genres(genre, separator):
        lowered = value.lower()
        for family, keywords in GENRE_FAMILIES:
            if any(keyword in lowered for keyword in keywords):
                families.add(family)
    return families


def primary_genre_family(families):
    for family, _keywords in GENRE_FAMILIES:
        if family in families:
            return family
    return None


def genre_family(genre, separator=DEFAULT_GENRE_SEPARATOR):
    return primary_genre_family(genre_families(genre, separator))


def set_track_genres(track, separator=DEFAULT_GENRE_SEPARATOR):
    track.genre_separator = normalize_genre_separator(separator)
    track.genres = split_genres(track.genre, track.genre_separator)
    track.families = genre_families(track.genre, track.genre_separator)
    track.family = primary_genre_family(track.families)
    track.eff_bpm = track.bpm
    track.bpm_fixed = False
    if track.family == "dnb" and 0 < track.bpm < 110:
        track.eff_bpm = track.bpm * 2
        track.bpm_fixed = True


# --------------------------------------------------------------------------- #
#  Tracks
# --------------------------------------------------------------------------- #
class Track:
    genre_separator: str
    genres: list[str]
    families: set[str]
    family: Optional[str]
    eff_bpm: float
    bpm_fixed: bool

    def __init__(self, row, genre_separator=DEFAULT_GENRE_SEPARATOR):
        self.pt_id = row["pt_id"]            # PlaylistTracks row id
        self.id = row["id"]                  # library id
        self.title = row["title"] or ""
        self.artist = row["artist"] or ""
        self.genre = row["genre"] or ""
        self.bpm = float(row["bpm"] or 0.0)
        self.key_id = row["key_id"] or 0
        self.rating = row["rating"] or 0
        self.duration = row["duration"] or 0
        self.camelot = camelot_from_key_id(self.key_id)
        columns = row.keys()
        self.samplerate = (float(row["samplerate"] or 0.0)
                           if "samplerate" in columns else 0.0)
        self.cuepoint = (float(row["cuepoint"] or 0.0)
                         if "cuepoint" in columns else 0.0)
        self.intro_start = None
        self.intro_end = None
        self.outro_start = None
        self.outro_end = None
        self.first_sound = None
        self.last_sound = None
        self.main_cue = None
        self.first_hotcue = None
        self.has_hotcues = False
        self.cues_missing_sample_rate = False
        set_track_genres(self, genre_separator)

    @property
    def key_label(self):
        return key_list[self.key_id] if self.camelot else "--"

    def label(self):
        return "{} - {}".format(self.artist, self.title) if self.artist else self.title


def valid_cue_time(value, duration):
    return (value is not None and math.isfinite(value)
            and value <= duration)


def first_sound_seconds(track):
    duration = track_duration(track)
    return (track.first_sound if valid_cue_time(track.first_sound, duration)
            else 0.0)


def last_sound_seconds(track):
    duration = track_duration(track)
    return (track.last_sound if track.last_sound is not None
            and track.last_sound > 0.0
            and valid_cue_time(track.last_sound, duration) else duration)


def intro_start_seconds(track, settings):
    duration = track_duration(track)
    if valid_cue_time(track.intro_start, duration):
        return track.intro_start
    if valid_cue_time(track.intro_end, duration):
        if settings.transition >= 0.0:
            return track.intro_end - settings.transition
        return track.intro_end
    return first_sound_seconds(track)


def intro_end_seconds(track, settings):
    duration = track_duration(track)
    if valid_cue_time(track.intro_end, duration):
        return track.intro_end
    return intro_start_seconds(track, settings)


def outro_end_seconds(track, settings):
    duration = track_duration(track)
    if valid_cue_time(track.outro_end, duration):
        return track.outro_end
    last_sound = last_sound_seconds(track)
    if not valid_cue_time(track.outro_start, duration):
        return last_sound
    if settings.transition >= 0.0 and last_sound > track.outro_start:
        from_transition = track.outro_start + settings.transition
        return min(last_sound, from_transition)
    return track.outro_start


def outro_start_seconds(track, settings):
    duration = track_duration(track)
    if valid_cue_time(track.outro_start, duration):
        return track.outro_start
    return outro_end_seconds(track, settings)


def first_track_start(track, settings):
    duration = track_duration(track)
    if settings.cue_recall == 0:
        position = track.main_cue
    elif settings.cue_recall == 2:
        return first_sound_seconds(track)
    elif settings.cue_recall == 3:
        position = track.intro_start
    elif settings.cue_recall == 4:
        position = track.first_hotcue
    else:
        return 0.0
    return position if valid_cue_time(position, duration) else 0.0


def fixed_fade(from_track, to_track, from_position, fade_end, to_start,
               to_fade_begin, to_fade_end, settings):
    transition = settings.transition
    if transition > 0.0:
        outro_start = to_fade_begin
        if to_fade_begin >= to_fade_end:
            outro_start -= transition
        if outro_start <= to_start + 0.2:
            end = outro_end_seconds(to_track, settings)
            if end <= to_start + 0.2:
                end = track_duration(to_track)
                if end <= to_start + 0.2:
                    to_start = end - 0.2
            outro_start = (end - to_start) / 2.0 + to_start
        length = min(outro_start - to_start, transition)
        length = max(0.1, length)
        return max(fade_end - length, from_position), fade_end, to_start
    return fade_end, fade_end, to_start + transition


def calculate_autodj_transition(from_track, to_track, from_position, settings):
    from_duration = track_duration(from_track)
    to_duration = track_duration(to_track)
    mode = settings.mode
    outro_end = min(outro_end_seconds(from_track, settings), from_duration)
    outro_start = outro_start_seconds(from_track, settings)
    if from_position > outro_start:
        outro_start = from_position
        if from_position > outro_end:
            outro_end = min(
                from_position + abs(settings.transition), from_duration)
    outro_length = outro_end - outro_start
    to_fade_end = outro_end_seconds(to_track, settings)
    to_outro_start = outro_start_seconds(to_track, settings)
    if to_fade_end == to_outro_start:
        to_outro_start -= settings.transition
    to_fade_begin = to_outro_start

    if mode in (0, 1):
        to_start = intro_start_seconds(to_track, settings)
        intro_start = intro_start_seconds(to_track, settings)
        intro_end = intro_end_seconds(to_track, settings)
        intro_length = 0.0
        if to_start < intro_end and intro_start < intro_end:
            intro_length = intro_end - to_start
        if mode == 0:
            length = intro_length
            if outro_length > 0.0 and (length <= 0.0 or length > outro_length):
                length = outro_length
            if length > 0.0:
                if to_start + length > to_fade_begin:
                    length = to_fade_begin - to_start
                    if length <= 0.0:
                        length = 1.0
                return {
                    "fade_begin": outro_end - length,
                    "fade_end": outro_end,
                    "to_start": to_start,
                    "cue_based": True,
                }
        else:
            length = outro_length
            if length > 0.0:
                if intro_length > 0.0:
                    length = min(length, intro_length)
                if to_start + length > to_fade_begin:
                    length = to_fade_begin - to_start
                    if length <= 0.0:
                        length = 1.0
                return {
                    "fade_begin": outro_start,
                    "fade_end": outro_start + length,
                    "to_start": to_start,
                    "cue_based": True,
                }
            if intro_length > 0.0:
                return {
                    "fade_begin": outro_end - intro_length,
                    "fade_end": outro_end,
                    "to_start": to_start,
                    "cue_based": True,
                }
        fade_begin, fade_end, to_start = fixed_fade(
            from_track, to_track, from_position, outro_end, to_start,
            to_fade_begin, to_fade_end, settings)
        return {
            "fade_begin": fade_begin,
            "fade_end": fade_end,
            "to_start": to_start,
            "cue_based": False,
            "gap": max(0.0, -settings.transition),
        }

    if mode in (3, 4):
        to_fade_begin = last_sound_seconds(to_track)
        to_start = first_sound_seconds(to_track)
        fade_end = last_sound_seconds(from_track)
    else:
        to_fade_begin = to_duration
        to_start = 0.0
        fade_end = from_duration
    fade_begin, fade_end, to_start = fixed_fade(
        from_track, to_track, from_position, fade_end, to_start,
        to_fade_begin, to_fade_end, settings)
    return {
        "fade_begin": fade_begin,
        "fade_end": fade_end,
        "to_start": to_start,
        "cue_based": False,
        "gap": max(0.0, -settings.transition),
    }


def estimate_autodj_timeline(tracks, settings):
    playable = [track for track in tracks if track_duration(track) >= 0.2]
    skipped = len(tracks) - len(playable)
    if not playable:
        return 0.0, [], skipped
    elapsed = 0.0
    from_position = first_track_start(playable[0], settings)
    transitions = []
    for from_track, to_track in zip(playable, playable[1:]):
        values = calculate_autodj_transition(
            from_track, to_track, from_position, settings)
        values["fade_begin"] = min(
            max(values["fade_begin"], from_position), values["fade_end"])
        overlap = max(0.0, values["fade_end"] - values["fade_begin"])
        gap = values.get("gap", 0.0)
        transitions.append(dict(
            values,
            from_track=from_track,
            to_track=to_track,
            overlap=overlap,
            gap=gap,
        ))
        elapsed += max(0.0, values["fade_end"] - from_position)
        from_position = values["to_start"] + overlap
    duration = elapsed + max(0.0, track_duration(playable[-1]) - from_position)
    return max(0.0, duration), transitions, skipped


def build_playlist_stats(tracks, settings, cues_supported,
                         genre_separator=DEFAULT_GENRE_SEPARATOR):
    autodj_duration, transitions, skipped = estimate_autodj_timeline(tracks, settings)
    return PlaylistStats(
        tracks, settings, cues_supported, autodj_duration, transitions, skipped,
        genre_separator)


# --------------------------------------------------------------------------- #
#  Transition costs
# --------------------------------------------------------------------------- #
class Weights:
    def __init__(self, key=1.0, bpm=1.0, genre=1.0, rating=0.3):
        self.key = key
        self.bpm = bpm
        self.genre = genre
        self.rating = rating


KEY_UNKNOWN = 4.0        # missing key: "average" cost
BPM_UNKNOWN = 6.0        # missing BPM
BPM_SCALE = 1.5          # BPM difference percentage worth 1 point (cost grows quadratically)
BPM_CAP = 100.0
RATIO_PENALTY = 1.0      # penalty for an x2 / x0.5 mix
GENRE_PENALTY = 3.0      # genre family change


def key_cost(a, b):
    """
    0   same key, or rated energy boost to an equal/higher rated track
    1   neighboring (+/-1 on the wheel) or relative (same number, A<->B)
    2   energy boost +2 (or +7 = one semitone above) to a lower/unrated track
    3+  increasingly dissonant
    """
    if a.camelot is None or b.camelot is None:
        return KEY_UNKNOWN
    (_, la), (_, lb) = a.camelot, b.camelot
    d = harmonic.relationships.distance(a.camelot, b.camelot)
    if la == lb:
        table = {0: 0.0, 1: 1.0, 11: 1.0, 2: 2.0, 7: 2.5, 10: 3.0, 5: 4.0}
        if d in table:
            if d in (2, 7) and a.rating > 0 and b.rating >= a.rating:
                return 0.0
            return table[d]
        return 5.0 + min(d, 12 - d)
    if d == 0:
        return 1.0                      # relative major/minor
    if d in (1, 11):
        return 3.0                      # diagonal
    return 6.0 + min(d, 12 - d)


def bpm_cost(a, b):
    if a.eff_bpm <= 0 or b.eff_bpm <= 0:
        return BPM_UNKNOWN
    best = BPM_CAP
    for ratio, pen in ((1.0, 0.0), (2.0, RATIO_PENALTY), (0.5, RATIO_PENALTY)):
        diff_pct = abs(b.eff_bpm * ratio - a.eff_bpm) / a.eff_bpm * 100.0
        best = min(best, (diff_pct / BPM_SCALE) ** 2 + pen)
    return min(best, BPM_CAP)


def genre_cost(a, b):
    a_families = getattr(a, "families", None)
    b_families = getattr(b, "families", None)
    if a_families is None:
        a_families = {a.family} if a.family is not None else set()
    if b_families is None:
        b_families = {b.family} if b.family is not None else set()
    if not a_families or not b_families or a_families.intersection(b_families):
        return 0.0
    return GENRE_PENALTY


def rating_cost(a, b):
    return abs(a.rating - b.rating)


def transition_cost_breakdown(a, b, w):
    key = key_cost(a, b)
    bpm = bpm_cost(a, b)
    genre = genre_cost(a, b)
    rating = rating_cost(a, b)
    return {
        "key": (key, w.key, w.key * key),
        "bpm": (bpm, w.bpm, w.bpm * bpm),
        "genre": (genre, w.genre, w.genre * genre),
        "rating": (rating, w.rating, w.rating * rating),
    }


def transition_cost(a, b, w):
    parts = transition_cost_breakdown(a, b, w)
    return (parts["key"][2] + parts["bpm"][2]
            + parts["genre"][2] + parts["rating"][2])


# --------------------------------------------------------------------------- #
#  Optimization (open path, asymmetric)
# --------------------------------------------------------------------------- #
EPS = 1e-9
BIG = 1e6


class Cancelled(Exception):
    """Optimization interrupted before producing a first result."""


def check_stop(should_stop):
    if should_stop is not None and should_stop():
        raise Cancelled()


def build_matrix(tracks, w, start_index=None):
    """
    (n+1)x(n+1) matrix. Node n is a fictitious node placed at the head of the path:
      - free start: cost 0 to every track
      - forced start: cost BIG to every track except the starting track
    """
    n = len(tracks)
    C = [[0.0] * (n + 1) for _ in range(n + 1)]
    for i in range(n):
        for j in range(n):
            if i != j:
                C[i][j] = transition_cost(tracks[i], tracks[j], w)
    if start_index is not None:
        for j in range(n):
            C[n][j] = 0.0 if j == start_index else BIG
    return C


def path_cost(p, C):
    return sum(C[p[i]][p[i + 1]] for i in range(len(p) - 1))


def nearest_neighbor(n, C, rng):
    path = [n]
    left = set(range(n))
    cur = n
    while left:
        # small random tie-breaker
        cur = min(left, key=lambda j: (C[cur][j], rng.random()))
        left.remove(cur)
        path.append(cur)
    return path


def two_opt(p, C, should_stop=None):
    """Segment reversal, O(1) delta via prefix sums (asymmetric costs)."""
    N = len(p)
    improved_any = False
    improved = True
    while improved:
        improved = False
        f = [0.0] * N
        b = [0.0] * N
        for t in range(N - 1):
            f[t + 1] = f[t] + C[p[t]][p[t + 1]]
            b[t + 1] = b[t] + C[p[t + 1]][p[t]]
        for i in range(1, N - 1):
            check_stop(should_stop)
            for j in range(i + 1, N):
                nxt = p[j + 1] if j + 1 < N else None
                old = C[p[i - 1]][p[i]] + (C[p[j]][nxt] if nxt is not None else 0.0)
                new = C[p[i - 1]][p[j]] + (C[p[i]][nxt] if nxt is not None else 0.0)
                delta = new - old + (b[j] - b[i]) - (f[j] - f[i])
                if delta < -EPS:
                    p[i:j + 1] = reversed(p[i:j + 1])
                    improved = improved_any = True
                    # recompute prefixes
                    for t in range(N - 1):
                        f[t + 1] = f[t] + C[p[t]][p[t + 1]]
                        b[t + 1] = b[t] + C[p[t + 1]][p[t]]
    return improved_any


def or_opt(p, C, should_stop=None):
    """Move a segment of 1 to 3 tracks (possibly reversed) elsewhere."""
    N = len(p)
    improved_any = False
    for L in (1, 2, 3):
        i = 1
        while i <= N - L:
            check_stop(should_stop)
            seg = p[i:i + L]
            a = p[i - 1]
            nxt = p[i + L] if i + L < N else None
            s0, s1 = seg[0], seg[-1]
            rem = C[a][s0] + (C[s1][nxt] - C[a][nxt] if nxt is not None else 0.0)
            fwd_int = sum(C[seg[t]][seg[t + 1]] for t in range(L - 1))
            rev_int = sum(C[seg[t + 1]][seg[t]] for t in range(L - 1))
            q = p[:i] + p[i + L:]
            Q = len(q)
            applied = False
            for k in range(Q):
                if k == i - 1:
                    continue
                u = q[k]
                v = q[k + 1] if k + 1 < Q else None
                base = -(C[u][v] if v is not None else 0.0)
                d_fwd = C[u][s0] + (C[s1][v] if v is not None else 0.0) + base - rem
                if d_fwd < -EPS:
                    p[:] = q[:k + 1] + seg + q[k + 1:]
                    applied = True
                    break
                if L > 1:
                    d_rev = (C[u][s1] + (C[s0][v] if v is not None else 0.0)
                             + base - rem + rev_int - fwd_int)
                    if d_rev < -EPS:
                        p[:] = q[:k + 1] + seg[::-1] + q[k + 1:]
                        applied = True
                        break
            if applied:
                improved_any = True
            i += 1
    return improved_any


def local_search(p, C, should_stop=None):
    while True:
        a = two_opt(p, C, should_stop)
        b = or_opt(p, C, should_stop)
        if not (a or b):
            return


def perturb(p, rng):
    """Local double-bridge (the fictitious node at position 0 never moves)."""
    N = len(p)
    if N < 6:
        return p[:]
    span = max(2, min(12, (N - 1) // 3))
    a = rng.randint(1, N - 3)
    b = min(N - 1, a + rng.randint(1, span))
    c = min(N, b + rng.randint(1, span))
    if not (a < b < c):
        return p[:]
    return p[:a] + p[b:c] + p[a:b] + p[c:]


def optimize(tracks, w, start_index=None, time_budget=10.0, seed=None,
             iterations=None, should_stop=None, on_progress=None):
    """
    Return (order, iteration count).
    If `iterations` is given, exactly that many are performed (time is
    ignored): same seed + same iteration count = same result.

    `should_stop()` -> True interrupts the search: the best order from
    completed iterations is returned, or Cancelled is raised if there are none.
    `on_progress(iterations, cost)` is called after each iteration.
    """
    n = len(tracks)
    rng = random.Random(seed)
    C = build_matrix(tracks, w, start_index)
    deadline = time.time() + time_budget

    best = nearest_neighbor(n, C, rng)
    local_search(best, C, should_stop)
    best_cost = path_cost(best, C)

    done = 0
    if on_progress is not None:
        on_progress(done, best_cost)
    while (done < iterations) if iterations is not None else (time.time() < deadline):
        cand = perturb(best, rng)
        try:
            check_stop(should_stop)
            local_search(cand, C, should_stop)
        except Cancelled:
            break  # incomplete iteration, not counted: the seed stays replayable
        done += 1
        c = path_cost(cand, C)
        if c < best_cost - EPS:
            best, best_cost = cand, c
        if on_progress is not None:
            on_progress(done, best_cost)

    order = [tracks[i] for i in best[1:]]
    return order, done


# --------------------------------------------------------------------------- #
#  Mixxx: reading / writing
# --------------------------------------------------------------------------- #
def _process_result(command):
    options = {}
    if sys.platform == "win32":
        options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        return subprocess.run(
            command, capture_output=True, text=True, timeout=5, check=False, **options)
    except (OSError, subprocess.SubprocessError):
        return None


def mixxx_running():
    if sys.platform.startswith("linux"):
        proc = "/proc"
        if not os.path.exists(os.path.join(proc, "self", "comm")):
            return None
        try:
            entries = list(os.scandir(proc))
        except OSError:
            return None
        for entry in entries:
            if not entry.name.isdigit():
                continue
            try:
                with open(
                        os.path.join(entry.path, "comm"), encoding="utf-8",
                        errors="replace") as stream:
                    name = stream.read().strip().lower()
            except (FileNotFoundError, ProcessLookupError):
                continue
            except OSError:
                return None
            if name.startswith("mixxx"):
                return True
        return None
    if sys.platform == "darwin":
        result = _process_result(["pgrep", "-x", "-i", "mixxx"])
        if result is None or result.returncode not in (0, 1):
            return None
        return result.returncode == 0
    if sys.platform in ("win32", "cygwin"):
        result = _process_result([
            "tasklist", "/FI", "IMAGENAME eq mixxx.exe", "/FO", "CSV", "/NH"])
        if result is None or result.returncode != 0:
            return None
        try:
            return any(
                row and row[0].strip().lower() == "mixxx.exe"
                for row in csv.reader(result.stdout.splitlines()))
        except csv.Error:
            return None
    return None


def confirm_write_process(running, confirmed=False):
    if running:
        sys.exit(_("Mixxx is open. Close it before writing the playlist."))
    if running is False or confirmed:
        return
    try:
        answer = input(_(
            "Cannot determine whether Mixxx is running. "
            "Type 'yes' to confirm that Mixxx is closed: "))
    except (EOFError, KeyboardInterrupt):
        sys.exit(_("Write cancelled; the database was not changed."))
    if answer.strip().lower() not in ("yes", "y", "oui", "o"):
        sys.exit(_("Write cancelled; the database was not changed."))


class MixxxDatabase:
    def __init__(self, db_path):
        if not os.path.exists(db_path):
            sys.exit(_("Mixxx database not found: {path}").format(path=db_path))
        self.db_path = db_path
        self.conn = sq.connect(db_path)
        self.conn.row_factory = sq.Row

    def backup(self):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        prefix = "{}.bak-{}-".format(os.path.basename(self.db_path), stamp)
        directory = os.path.dirname(os.path.abspath(self.db_path))
        fd, path = tempfile.mkstemp(prefix=prefix, dir=directory)
        os.close(fd)
        try:
            dst = sq.connect(path)
            try:
                with dst:
                    self.conn.backup(dst)
            finally:
                dst.close()
        except BaseException:
            try:
                os.unlink(path)
            except OSError:
                pass
            raise
        return path


class MixxxLibrary(MixxxDatabase):
    def __init__(self, db_path):
        super().__init__(db_path)
        self.columns = {
            row["name"] for row in self.conn.execute("PRAGMA table_info(library)")}
        self.color_supported = "color" in self.columns
        self.deleted_column = next(
            (name for name in ("mixxx_deleted", "mixxxdeleted") if name in self.columns),
            None)

    @property
    def visible_filter(self):
        return " WHERE {} = 0".format(self.deleted_column) if self.deleted_column else ""

    def read_stats(self):
        rows = self.conn.execute(
            "SELECT key_id, duration FROM library" + self.visible_filter).fetchall()
        key_counts = {}
        total_duration = 0.0
        for row in rows:
            key_id = row["key_id"] or 0
            if camelot_from_key_id(key_id) is not None:
                key_counts[key_id] = key_counts.get(key_id, 0) + 1
            total_duration += max(0.0, float(row["duration"] or 0.0))
        return LibraryStats(
            len(rows), total_duration, key_counts, self.color_supported)

    def write_key_colors(self):
        if not self.color_supported:
            sys.exit(_("This Mixxx database does not support track colors."))
        rows = self.conn.execute(
            "SELECT id, key_id, color FROM library" + self.visible_filter).fetchall()
        updates = []
        colored = 0
        cleared = 0
        for row in rows:
            color = harmonic_color(row["key_id"])
            if color is None:
                cleared += 1
            else:
                colored += 1
            if row["color"] != color:
                updates.append((color, row["id"]))
        try:
            with self.conn:
                self.conn.executemany(
                    "UPDATE library SET color = ? WHERE id = ?", updates)
        except sq.OperationalError as e:
            sys.exit(_("Cannot write ({error}). Is Mixxx closed?").format(error=e))
        return {
            "tracks": len(rows),
            "changed": len(updates),
            "colored": colored,
            "cleared": cleared,
        }


class MixxxPlaylist(MixxxDatabase):
    def __init__(self, db_path, playlist_name=None, playlist_id=None):
        super().__init__(db_path)
        self.columns = {
            row["name"] for row in self.conn.execute("PRAGMA table_info(library)")}

        cur = self.conn.cursor()
        if playlist_id is not None:
            cur.execute("SELECT id, name FROM Playlists WHERE id = ?", (playlist_id,))
            row = cur.fetchone()
            if row is None:
                sys.exit(_("Playlist #{playlist_id} not found.").format(playlist_id=playlist_id))
            self.playlist_id, self.playlist_name = row["id"], row["name"]
            return
        if playlist_name is None:
            sys.exit(_("Playlist name or id is required."))
        escaped = (playlist_name.replace("\\", "\\\\")
                   .replace("%", "\\%").replace("_", "\\_"))
        rows = cur.execute(
            "SELECT id, name FROM Playlists WHERE name LIKE ? ESCAPE '\\'",
            (escaped,)).fetchall()
        if not rows:
            names = [r["name"] for r in cur.execute("SELECT name FROM Playlists ORDER BY name")]
            sys.exit(_("Playlist '{name}' not found. Available playlists:\n  {names}").format(
                name=playlist_name, names="\n  ".join(names)))
        if len(rows) != 1:
            sys.exit(_(
                "Playlist name '{name}' is ambiguous. "
                "Use --playlist-id with one of these ids: {ids}").format(
                    name=playlist_name,
                    ids=", ".join(str(row["id"]) for row in rows)))
        row = rows[0]
        self.playlist_id = row["id"]
        self.playlist_name = row["name"]

    def read_tracks(self, genre_separator=DEFAULT_GENRE_SEPARATOR):
        optional = "".join(
            ", l.{}".format(name) for name in ("samplerate", "cuepoint")
            if name in self.columns)
        cur = self.conn.execute(
            """
            SELECT pt.id AS pt_id, l.id AS id, l.title, l.artist, l.genre,
                   l.bpm, l.key, l.key_id, l.duration, l.rating{}
            FROM PlaylistTracks pt
            JOIN library l ON l.id = pt.track_id
            WHERE pt.playlist_id = ?
            ORDER BY pt.position
            """.format(optional),
            (self.playlist_id,),
        )
        return [Track(r, genre_separator) for r in cur.fetchall()]

    @staticmethod
    def cue_times(track, position, length):
        if not math.isfinite(track.samplerate) or track.samplerate <= 0.0:
            return None, None
        try:
            position = float(position)
            length = float(length)
        except (TypeError, ValueError, OverflowError):
            return None, None
        scale = 2.0 * track.samplerate
        start = (position / scale if math.isfinite(position) and position != -1.0
                 else None)
        end = None
        if math.isfinite(length) and length != 0.0:
            base = position if start is not None else 0.0
            end = (base + length) / scale
        return start, end

    def read_cues(self, tracks):
        for track in tracks:
            if track.main_cue is None and track.cuepoint:
                track.main_cue, _ = self.cue_times(track, track.cuepoint, 0.0)
        table = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'cues'"
        ).fetchone()
        if table is None:
            return False
        columns = {
            row["name"] for row in self.conn.execute("PRAGMA table_info(cues)")}
        if not {"track_id", "type", "position", "length"}.issubset(columns):
            return False
        hotcue = "c.hotcue" if "hotcue" in columns else "-1 AS hotcue"
        color = "c.color" if "color" in columns else "NULL AS color"
        order = " ORDER BY c.id" if "id" in columns else ""
        rows = self.conn.execute(
            """
            SELECT c.track_id, c.type, c.position, c.length, {}, {}
            FROM cues c
            WHERE c.track_id IN (
                SELECT track_id FROM PlaylistTracks WHERE playlist_id = ?)
            {}
            """.format(hotcue, color, order),
            (self.playlist_id,),
        ).fetchall()
        grouped = {}
        for row in rows:
            grouped.setdefault(row["track_id"], []).append(row)
        for track in tracks:
            filtered = []
            latest_numbered = {}
            for row in grouped.get(track.id, []):
                cue_type = row["type"]
                if "color" in columns and row["color"] is None:
                    continue
                if cue_type == 4 and not row["length"]:
                    continue
                if cue_type == 1 and row["position"] == 0.0 and row["color"] == 0:
                    continue
                number = row["hotcue"] if row["hotcue"] is not None else -1
                if number != -1:
                    if number in latest_numbered:
                        filtered[latest_numbered[number]] = None
                    latest_numbered[number] = len(filtered)
                filtered.append(row)
            cue_rows = [row for row in filtered if row is not None]
            track.cues_missing_sample_rate = bool(
                cue_rows and (not math.isfinite(track.samplerate)
                              or track.samplerate <= 0.0))
            sound_range_seen = False
            hotcues = {}
            for row in cue_rows:
                cue_type = row["type"]
                start, end = self.cue_times(
                    track, row["position"], row["length"])
                number = row["hotcue"] if row["hotcue"] is not None else -1
                if cue_type in (1, 4) and 0 <= number < 36:
                    hotcues[number] = start
                if cue_type == 8:
                    if sound_range_seen:
                        continue
                    sound_range_seen = True
                    track.first_sound = start
                    track.last_sound = end if (row["length"] or 0.0) > 0.0 else None
                elif cue_type == 2:
                    track.main_cue = start
                elif cue_type == 6:
                    track.intro_start, track.intro_end = start, end
                elif cue_type == 7:
                    track.outro_start, track.outro_end = start, end
            duration = track_duration(track)
            track.has_hotcues = any(
                valid_cue_time(position, duration) for position in hotcues.values())
            first_hotcue = hotcues.get(0)
            if valid_cue_time(first_hotcue, duration):
                track.first_hotcue = first_hotcue
        return True

    def read_stats(self, config_path, genre_separator=DEFAULT_GENRE_SEPARATOR):
        settings = read_auto_dj_settings(config_path)
        tracks = self.read_tracks(genre_separator)
        cues_supported = self.read_cues(tracks)
        return build_playlist_stats(
            tracks, settings, cues_supported, genre_separator)

    @staticmethod
    def _fail_order_changed():
        sys.exit(_(
            "The playlist has changed since it was loaded. "
            "Reload it and run the optimization again."))

    @contextmanager
    def _order_write(self, tracks):
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            playlist_row = self.conn.execute(
                "SELECT * FROM Playlists WHERE id = ?",
                (self.playlist_id,)).fetchone()
            if playlist_row is None:
                sys.exit(_("Playlist #{playlist_id} not found.").format(
                    playlist_id=self.playlist_id))
            if playlist_row["locked"]:
                sys.exit(_("This playlist is locked in Mixxx."))
            track_rows = self.conn.execute(
                "SELECT * FROM PlaylistTracks WHERE playlist_id = ?",
                (self.playlist_id,)).fetchall()
            rows_by_id = {row["id"]: row for row in track_rows}
            if (len(tracks) != len(track_rows)
                    or len({track.pt_id for track in tracks}) != len(tracks)
                    or any(track.pt_id not in rows_by_id for track in tracks)):
                self._fail_order_changed()
            yield playlist_row, rows_by_id
            self.conn.commit()
        except SystemExit:
            self.conn.rollback()
            raise
        except sq.OperationalError as e:
            self.conn.rollback()
            sys.exit(_("Cannot write ({error}). Is Mixxx closed?").format(error=e))
        except BaseException:
            self.conn.rollback()
            raise

    def write_order(self, tracks):
        with self._order_write(tracks):
            for pos, track in enumerate(tracks, start=1):
                cursor = self.conn.execute(
                    "UPDATE PlaylistTracks SET position = ? WHERE id = ? AND playlist_id = ?",
                    (pos, track.pt_id, self.playlist_id))
                if cursor.rowcount != 1:
                    self._fail_order_changed()

    @staticmethod
    def _insert_copy(conn, table, source, overrides):
        columns = [name for name in source.keys() if name != "id"]
        names = ", ".join(
            '"{}"'.format(name.replace('"', '""')) for name in columns)
        placeholders = ", ".join("?" for _name in columns)
        values = [overrides.get(name, source[name]) for name in columns]
        return conn.execute(
            "INSERT INTO {} ({}) VALUES ({})".format(
                table, names, placeholders),
            values)

    def copy_order(self, tracks):
        with self._order_write(tracks) as (playlist_row, rows_by_id):
            name = _("{name} (optimized)").format(name=self.playlist_name)
            number = 2
            while self.conn.execute(
                    "SELECT 1 FROM Playlists WHERE name = ?", (name,)).fetchone():
                name = _("{name} (optimized {number})").format(
                    name=self.playlist_name, number=number)
                number += 1
            cursor = self._insert_copy(
                self.conn, "Playlists", playlist_row,
                {"name": name, "locked": 0})
            if cursor.rowcount != 1:
                self._fail_order_changed()
            playlist_id = cursor.lastrowid
            for position, track in enumerate(tracks, start=1):
                cursor = self._insert_copy(
                    self.conn, "PlaylistTracks", rows_by_id[track.pt_id],
                    {"playlist_id": playlist_id, "position": position})
                if cursor.rowcount != 1:
                    self._fail_order_changed()
        return playlist_id, name


# --------------------------------------------------------------------------- #
#  Display
# --------------------------------------------------------------------------- #
def fmt_bpm(t):
    if t.bpm <= 0:
        return "  ?  "
    if t.bpm_fixed:
        return "{:.0f}>{:.0f}".format(t.bpm, t.eff_bpm)
    return "{:.1f}".format(t.bpm)


def report(tracks, w, threshold, title):
    print("\n=== {} ===".format(title))
    print("{:>3}  {:<42} {:>4} {:>8} {:<10} {:>6}".format(
        "#", _("Track"), _("Key"), "BPM", _("Genre"), _("Cost")))
    total, breaks = 0.0, 0
    for i, t in enumerate(tracks):
        cost = ""
        flag = ""
        if i > 0:
            c = transition_cost(tracks[i - 1], t, w)
            total += c
            cost = "{:.1f}".format(c)
            if c > threshold:
                breaks += 1
                flag = "  <== " + _("break")
        print("{:>3}  {:<42} {:>4} {:>8} {:<10} {:>6}{}".format(
            i + 1, t.label()[:42], t.key_label, fmt_bpm(t),
            (t.genre or "")[:10], cost, flag))
    print(_("Total cost: {total:.1f} | breaks (> {threshold:g}): {breaks} | average: {average:.2f}").format(
        total=total, threshold=threshold, breaks=breaks,
        average=total / max(1, len(tracks) - 1)))
    return total, breaks


# --------------------------------------------------------------------------- #
#  Self-test
# --------------------------------------------------------------------------- #
def self_test():
    class T:  # minimal fake track
        def __init__(self, key_id, bpm, genre="", rating=0):
            self.key_id, self.bpm, self.genre, self.rating = key_id, bpm, genre, rating
            self.camelot = camelot_from_key_id(key_id)
            self.family = genre_family(genre)
            self.eff_bpm = bpm * 2 if self.family == "dnb" and 0 < bpm < 110 else bpm

    c = lambda k: key_list.index(k)
    assert key_cost(T(c('8A'), 0), T(c('8A'), 0)) == 0
    assert key_cost(T(c('8A'), 0), T(c('9A'), 0)) == 1
    assert key_cost(T(c('8A'), 0), T(c('8B'), 0)) == 1
    assert key_cost(T(c('8A'), 0), T(c('10A'), 0)) == 2     # energy boost
    assert key_cost(T(c('8A'), 0, rating=3), T(c('10A'), 0, rating=3)) == 0
    assert key_cost(T(c('8A'), 0, rating=3), T(c('3A'), 0, rating=4)) == 0
    assert key_cost(T(c('1A'), 0), T(c('12A'), 0)) == 1     # wheel wraparound
    assert key_cost(T(c('8A'), 0), T(c('2A'), 0)) > 5       # tritone: dissonant
    a, b = T(1, 174, "Drum & Bass"), T(1, 87, "Drum & Bass")
    assert bpm_cost(a, b) == 0, "Half-time DnB BPM not corrected"
    assert bpm_cost(T(1, 128), T(1, 64)) == RATIO_PENALTY
    assert genre_family("Deep House") == "house"
    print(_("Self-test OK"))


def parse_seed(text):
    """'SEED' or 'SEED-ITERATIONS' -> (seed, iterations or None)."""
    seed, sep, iterations = text.partition("-")
    try:
        return int(seed), int(iterations) if sep else None
    except ValueError:
        raise argparse.ArgumentTypeError(_("invalid seed: {text}").format(text=text))


def find_start_index(pool, title=None, pt_id=None):
    if pt_id is not None:
        for index, track in enumerate(pool):
            if track.pt_id == pt_id:
                return index
        sys.exit(_("Starting track id {pt_id} was not found in this playlist.").format(
            pt_id=pt_id))
    if title is None:
        return None
    wanted = title.lower()
    matches = [index for index, track in enumerate(pool)
               if wanted in track.title.lower()]
    if not matches:
        sys.exit(_("Starting title '{title}' was not found in this playlist.").format(
            title=title))
    if len(matches) != 1:
        sys.exit(_(
            "Starting title '{title}' is ambiguous. "
            "Use --start-id with one of these ids: {ids}").format(
                title=title,
                ids=", ".join(str(pool[index].pt_id) for index in matches)))
    return matches[0]


# --------------------------------------------------------------------------- #
#  Main
# --------------------------------------------------------------------------- #
def main():
    set_language()
    ap = argparse.ArgumentParser(description=_("Optimize the transitions in a Mixxx playlist."))
    playlist_group = ap.add_mutually_exclusive_group()
    playlist_group.add_argument("-p", "--playlist", help=_("Mixxx playlist name"))
    playlist_group.add_argument(
        "--playlist-id", type=int, help=_("Mixxx playlist id (for duplicate names)"))
    ap.add_argument("-d", "--db", default=os.path.expanduser("~/.mixxx/mixxxdb.sqlite"),
                    help=_("path to mixxxdb.sqlite"))
    start_group = ap.add_mutually_exclusive_group()
    start_group.add_argument(
        "-s", "--start", help=_("title of the track to place first (default: free)"))
    start_group.add_argument(
        "--start-id", type=int,
        help=_("playlist entry id (pt_id) of the track to place first"))
    ap.add_argument("--write", action="store_true",
                    help=_("write the new order to Mixxx (automatic backup)"))
    ap.add_argument(
        "--i-confirm-mixxx-closed", action="store_true",
        help=_("confirm Mixxx is closed when its process status cannot be detected"))
    ap.add_argument("--time", type=float, default=10.0,
                    help=_("optimization duration in seconds (default: 10)"))
    ap.add_argument("--seed", type=parse_seed, default=None,
                    help=_("seed displayed by a previous run, to reproduce the same order"))
    ap.add_argument("--threshold", type=float, default=6.0,
                    help=_("cost above which a transition is reported as a break"))
    ap.add_argument("--w-key", type=float, default=1.0, help=_("key weight (default: 1)"))
    ap.add_argument("--w-bpm", type=float, default=1.0, help=_("BPM weight (default: 1)"))
    ap.add_argument("--w-genre", type=float, default=1.0, help=_("genre weight (default: 1)"))
    ap.add_argument("--w-rating", type=float, default=0.3,
                    help=_("rating weight (default: 0.3, 0 = ignore)"))
    ap.add_argument("-t", "--test", action="store_true",
                    help=_("run the self-test and exit"))
    args = ap.parse_args()

    if args.test:
        self_test()
        return
    if args.playlist is None and args.playlist_id is None:
        ap.error(_("--playlist or --playlist-id is required"))

    w = Weights(args.w_key, args.w_bpm, args.w_genre, args.w_rating)

    pl = MixxxPlaylist(args.db, args.playlist, args.playlist_id)
    tracks = pl.read_tracks()
    count = len(tracks)
    print(ngettext(
        "Playlist '{name}': {count} track", "Playlist '{name}': {count} tracks", count
    ).format(name=pl.playlist_name, count=count))
    if count < 3:
        sys.exit(_("Not enough tracks to reorder."))

    missing_key = sum(1 for t in tracks if t.camelot is None)
    missing_bpm = sum(1 for t in tracks if t.bpm <= 0)
    fixed = sum(1 for t in tracks if t.bpm_fixed)
    if missing_key or missing_bpm:
        print(_("Warning: {missing_key} without a key, {missing_bpm} without BPM "
                "(neutral cost applied).").format(
            missing_key=missing_key, missing_bpm=missing_bpm))
    if fixed:
        print(ngettext(
            "{count} DnB track with half-time BPM: doubled automatically.",
            "{count} DnB tracks with half-time BPM: doubled automatically.", fixed
        ).format(count=fixed))

    # stable order, independent of current positions (modified by --write)
    pool = sorted(tracks, key=lambda t: t.pt_id)

    start_index = None
    if args.start is not None or args.start_id is not None:
        start_index = find_start_index(pool, args.start, args.start_id)

    report(tracks, w, args.threshold, _("Current order"))

    seed, iterations = args.seed or (None, None)
    if seed is None:
        seed = random.randrange(1000000)

    if iterations is None:
        print(_("\nOptimization ({time:.0f} s)...").format(time=args.time))
    else:
        print(ngettext(
            "\nOptimization ({count} iteration)...",
            "\nOptimization ({count} iterations)...", iterations
        ).format(count=iterations))
    new_order, done = optimize(pool, w, start_index, args.time, seed, iterations)

    report(new_order, w, args.threshold, _("New order"))

    if args.write:
        confirm_write_process(mixxx_running(), args.i_confirm_mixxx_closed)
        bak = pl.backup()
        pl.write_order(new_order)
        print(_("\nPlaylist updated in Mixxx. Backup: {backup}").format(backup=bak))
    else:
        print(_("\n(Simulation: nothing was written. Add --write to apply.)"))

    print(_("\nSeed: {seed}-{done}  (reproduce this order: same options + "
            "--seed {seed}-{done})").format(seed=seed, done=done))


if __name__ == "__main__":
    main()