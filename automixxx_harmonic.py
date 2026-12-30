CAMELOT_KEYS = tuple(
    f"{number}{letter}"
    for number in range(1, 13)
    for letter in ("A", "B")
)
WHEEL_KEYS = (
    "12B", "11B", "10B", "9B", "8B", "7B",
    "6B", "5B", "4B", "3B", "2B", "1B",
    "12A", "11A", "10A", "9A", "8A", "7A",
    "6A", "5A", "4A", "3A", "2A", "1A",
)
MODES = (
    "main",
    "compatible",
    "energyBoost",
    "compatibleAndEnergyBoost",
    "closeEnough",
    "semitone",
    "wholeTone",
)
DEFAULT_MODE = "compatibleAndEnergyBoost"
ENERGY_BOOST_OFFSETS = (2, 5, 7)
CLOSE_ENOUGH_OFFSETS = (-2, -1, 0, 1, 2, 3)
WHOLE_TONE_OFFSETS = (-2, 2)
PITCHES = {
    "A": ("A♭", "E♭", "B♭", "F", "C", "G", "D", "A", "E", "B", "F♯", "D♭"),
    "B": ("B", "F♯", "D♭", "A♭", "E♭", "B♭", "F", "C", "G", "D", "A", "E"),
}
_KEY_SET = frozenset(CAMELOT_KEYS)
_MODE_SET = frozenset(MODES)


class HarmonicRelationships:
    def _validated_parts(self, parts):
        try:
            number, letter = parts
        except (TypeError, ValueError):
            raise ValueError(f"Invalid Camelot key parts: {parts!r}") from None
        if (not isinstance(number, int) or isinstance(number, bool)
                or not 1 <= number <= 12 or letter not in ("A", "B")):
            raise ValueError(f"Invalid Camelot key parts: {parts!r}")
        return number, letter

    def parse(self, key):
        if not isinstance(key, str) or key not in _KEY_SET:
            raise ValueError(f"Unknown Camelot key: {key!r}")
        return int(key[:-1]), key[-1]

    def format(self, parts):
        number, letter = self._validated_parts(parts)
        return f"{number}{letter}"

    def shift(self, parts, offset, opposite=False):
        number, letter = self._validated_parts(parts)
        if opposite:
            letter = "B" if letter == "A" else "A"
        number = (number - 1 + offset) % 12 + 1
        return number, letter

    def distance(self, source, destination):
        source_number, _ = self._validated_parts(source)
        destination_number, _ = self._validated_parts(destination)
        return (destination_number - source_number) % 12

    def _relationship_parts(self, parts, mode):
        if mode not in _MODE_SET:
            raise ValueError(f"Unknown harmonic mode: {mode!r}")
        parts = self._validated_parts(parts)
        number, letter = parts
        relative = number, "B" if letter == "A" else "A"
        if mode == "main":
            return parts, relative, self.shift(parts, -1), self.shift(parts, 1)
        if mode == "compatible":
            return (
                parts, relative, self.shift(parts, -1), self.shift(parts, 1),
                self.shift(parts, 3, True), self.shift(parts, -3, True),
            )
        if mode == "energyBoost":
            return tuple(
                self.shift(parts, offset) for offset in ENERGY_BOOST_OFFSETS)
        if mode == "compatibleAndEnergyBoost":
            return (
                *self._relationship_parts(parts, "compatible"),
                *self._relationship_parts(parts, "energyBoost"),
            )
        if mode == "closeEnough":
            return tuple(
                self.shift(parts, offset, opposite)
                for offset in CLOSE_ENOUGH_OFFSETS
                for opposite in (False, True)
            )
        if mode == "semitone":
            return (
                self.shift(parts, 3, True),
                self.shift(parts, 5),
                self.shift(parts, 7),
            )
        return tuple(self.shift(parts, offset) for offset in WHOLE_TONE_OFFSETS)

    def highlighted_keys(self, key, mode=DEFAULT_MODE):
        if mode not in _MODE_SET:
            raise ValueError(f"Unknown harmonic mode: {mode!r}")
        parts = self.parse(key)
        related = self._relationship_parts(parts, mode)
        return tuple(dict.fromkeys(
            (key, *(self.format(related_parts) for related_parts in related))))

    def pitch_name(self, key):
        number, letter = self.parse(key)
        return PITCHES[letter][number - 1]

    def is_minor(self, key):
        return self.parse(key)[1] == "A"


relationships = HarmonicRelationships()


def pitch_name(key):
    return relationships.pitch_name(key)


def is_minor(key):
    return relationships.is_minor(key)


def highlighted_keys(key, mode=DEFAULT_MODE):
    return relationships.highlighted_keys(key, mode)
