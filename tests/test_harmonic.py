import pytest

import automixxx_harmonic as harmonic


def test_every_key_and_mode_is_deterministic_and_valid():
    for key in harmonic.CAMELOT_KEYS:
        for mode in harmonic.MODES:
            keys = harmonic.highlighted_keys(key, mode)
            assert keys == harmonic.highlighted_keys(key, mode)
            assert keys == harmonic.relationships.highlighted_keys(key, mode)
            assert keys[0] == key
            assert len(keys) == len(set(keys))
            assert set(keys) <= set(harmonic.CAMELOT_KEYS)


@pytest.mark.parametrize("key", [None, 1, "", "0A", "13A", "1C", "1a"])
def test_unknown_keys_are_rejected(key):
    with pytest.raises(ValueError):
        harmonic.relationships.parse(key)
    with pytest.raises(ValueError):
        harmonic.highlighted_keys(key)
    with pytest.raises(ValueError):
        harmonic.pitch_name(key)
    with pytest.raises(ValueError):
        harmonic.is_minor(key)


@pytest.mark.parametrize("mode", [None, "", "ALL", "Main", "unknown"])
def test_unknown_modes_are_rejected(mode):
    with pytest.raises(ValueError):
        harmonic.highlighted_keys("1A", mode)
    with pytest.raises(ValueError):
        harmonic.relationships.highlighted_keys("1A", mode)


def test_default_mode_is_compatible_and_energy_boost():
    assert harmonic.DEFAULT_MODE == "compatibleAndEnergyBoost"
    assert harmonic.highlighted_keys("1A") == harmonic.highlighted_keys(
        "1A", "compatibleAndEnergyBoost")


def test_main_mode_matches_reference():
    assert set(harmonic.highlighted_keys("1A", "main")) == {"1A", "1B", "12A", "2A"}
    assert set(harmonic.highlighted_keys("12A", "main")) == {"12A", "12B", "11A", "1A"}
    assert set(harmonic.highlighted_keys("11A", "main")) == {"11A", "11B", "10A", "12A"}


def test_compatible_mode_matches_reference():
    assert set(harmonic.highlighted_keys("1A", "compatible")) == {
        "1A", "1B", "2A", "4B", "10B", "12A",
    }
    assert set(harmonic.highlighted_keys("7B", "compatible")) == {
        "7B", "7A", "6B", "8B", "10A", "4A",
    }


def test_energy_boost_mode_matches_reference_and_wraps():
    assert set(harmonic.highlighted_keys("1A", "energyBoost")) == {
        "1A", "3A", "6A", "8A",
    }
    assert set(harmonic.highlighted_keys("12A", "energyBoost")) == {
        "12A", "2A", "5A", "7A",
    }


def test_compatible_and_energy_boost_is_exact_union_for_every_key():
    for key in harmonic.CAMELOT_KEYS:
        compatible = set(harmonic.highlighted_keys(key, "compatible"))
        energy = set(harmonic.highlighted_keys(key, "energyBoost"))
        combined = set(harmonic.highlighted_keys(key, "compatibleAndEnergyBoost"))
        assert combined == compatible | energy
    assert "11A" not in harmonic.highlighted_keys("7B", "compatibleAndEnergyBoost")
    assert "11B" not in harmonic.highlighted_keys("7B", "compatibleAndEnergyBoost")


def test_close_enough_preserves_reference_asymmetry():
    expected = {
        f"{number}{letter}"
        for number in (11, 12, 1, 2, 3, 4)
        for letter in ("A", "B")
    }
    assert set(harmonic.highlighted_keys("1A", "closeEnough")) == expected
    wrapped = set(harmonic.highlighted_keys("12A", "closeEnough"))
    assert {"10A", "10B", "3A", "3B"} <= wrapped
    assert "4A" not in wrapped


def test_semitone_and_whole_tone_match_reference():
    assert set(harmonic.highlighted_keys("1A", "semitone")) == {
        "1A", "4B", "6A", "8A",
    }
    assert set(harmonic.highlighted_keys("1A", "wholeTone")) == {
        "1A", "11A", "3A",
    }
    assert set(harmonic.highlighted_keys("12B", "semitone")) == {
        "12B", "3A", "5B", "7B",
    }


def test_pitch_names_and_quality_cover_all_keys():
    expected = {
        "A": ("A♭", "E♭", "B♭", "F", "C", "G", "D", "A", "E", "B", "F♯", "D♭"),
        "B": ("B", "F♯", "D♭", "A♭", "E♭", "B♭", "F", "C", "G", "D", "A", "E"),
    }
    for key in harmonic.CAMELOT_KEYS:
        number = int(key[:-1])
        letter = key[-1]
        assert harmonic.pitch_name(key) == expected[letter][number - 1]
        assert harmonic.is_minor(key) == (letter == "A")


def test_wheel_order_contains_each_key_once():
    assert len(harmonic.WHEEL_KEYS) == 24
    assert set(harmonic.WHEEL_KEYS) == set(harmonic.CAMELOT_KEYS)
    assert harmonic.WHEEL_KEYS[:2] == ("12B", "11B")
    assert harmonic.WHEEL_KEYS[-2:] == ("2A", "1A")


def test_shared_instance_round_trips_every_canonical_key():
    assert isinstance(harmonic.relationships, harmonic.HarmonicRelationships)
    for key in harmonic.CAMELOT_KEYS:
        parts = harmonic.relationships.parse(key)
        assert parts == (int(key[:-1]), key[-1])
        assert harmonic.relationships.format(parts) == key


@pytest.mark.parametrize("parts", [
    None, (), (1,), (1, "A", "extra"), (0, "A"), (13, "A"),
    (1, "C"), (True, "A"), (1.0, "A"), "1A",
])
def test_invalid_key_parts_are_rejected(parts):
    with pytest.raises(ValueError):
        harmonic.relationships.format(parts)


def test_shared_shift_wraps_and_switches_quality():
    relationships = harmonic.relationships
    assert relationships.format(relationships.shift(relationships.parse("12A"), 1)) == "1A"
    assert relationships.format(relationships.shift(relationships.parse("1A"), -1)) == "12A"
    assert relationships.format(
        relationships.shift(relationships.parse("1A"), 0, True)) == "1B"


def test_shared_distance_is_directed_for_every_ordered_pair():
    relationships = harmonic.relationships
    for source in harmonic.CAMELOT_KEYS:
        for destination in harmonic.CAMELOT_KEYS:
            expected = (int(destination[:-1]) - int(source[:-1])) % 12
            assert relationships.distance(
                relationships.parse(source), relationships.parse(destination)) == expected
    assert relationships.distance((1, "A"), (1, "B")) == 0
