import ast
import gettext
from pathlib import Path
from string import Formatter

import pytest

import automixxx_i18n as i18n

ROOT = Path(__file__).resolve().parent.parent


def source_messages():
    messages = {}
    for filename in (
            "automixxx_cli.py", "automixxx_gui.py", "automixxx_harmonic_wheel.py"):
        tree = ast.parse((ROOT / filename).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            name = node.func.id
            if name in {"_", "N_"} and node.args and isinstance(node.args[0], ast.Constant):
                value = node.args[0].value
                if isinstance(value, str):
                    messages.setdefault((value, None), []).append((filename, node.lineno))
            elif name == "ngettext" and len(node.args) >= 2:
                singular, plural = node.args[:2]
                if isinstance(singular, ast.Constant) and isinstance(plural, ast.Constant):
                    key = (singular.value, plural.value)
                    messages.setdefault(key, []).append((filename, node.lineno))
    return messages


def load_catalog(language):
    path = i18n.LOCALE_DIR / language / "LC_MESSAGES" / "automixxx.mo"
    with path.open("rb") as stream:
        return gettext.GNUTranslations(stream)


def catalog_keys(catalog):
    return {key[0] if isinstance(key, tuple) else key
            for key in catalog._catalog if key}


def placeholders(text):
    return {field for _, field, _, _ in Formatter().parse(text) if field is not None}


def test_available_languages():
    assert i18n.available_languages() == ["en", "fr"]
    assert i18n.available_languages(Path("/does/not/exist")) == ["en"]


def test_catalogs_are_complete_and_preserve_placeholders():
    expected = source_messages()
    assert expected
    for language in ("en", "fr"):
        catalog = load_catalog(language)
        assert catalog_keys(catalog) == {singular for singular, _ in expected}
        for singular, plural in expected:
            if plural is None:
                translated = catalog.gettext(singular)
                assert translated
                assert placeholders(translated) == placeholders(singular)
                if language == "en":
                    assert translated == singular
            else:
                one = catalog.ngettext(singular, plural, 1)
                many = catalog.ngettext(singular, plural, 2)
                assert one and many
                assert placeholders(one) == placeholders(singular)
                assert placeholders(many) == placeholders(plural)
                if language == "en":
                    assert one == singular
                    assert many == plural


@pytest.mark.parametrize("language,button,one,many", [
    ("en", "Optimize", "1 track", "2 tracks"),
    ("fr", "Optimiser", "1 morceau", "2 morceaux"),
])
def test_explicit_language_and_plurals(language, button, one, many):
    assert i18n.set_language(language) == language
    assert i18n.requested_language == language
    assert i18n._("Optimize") == button
    assert i18n.ngettext("{count} track", "{count} tracks", 1).format(count=1) == one
    assert i18n.ngettext("{count} track", "{count} tracks", 2).format(count=2) == many
    assert i18n._("Missing source message") == "Missing source message"


def test_regional_system_locale(monkeypatch):
    monkeypatch.setenv("LANGUAGE", "fr_CA.UTF-8")
    monkeypatch.setenv("LC_ALL", "en_US.UTF-8")
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    assert i18n.resolve_language() == "fr"
    assert i18n.set_language() == "fr"
    assert i18n.requested_language == "system"
    assert i18n._("System") == "Système"


def test_system_locale_variable_precedence(monkeypatch):
    monkeypatch.setenv("LANGUAGE", "fr_FR.UTF-8")
    monkeypatch.setenv("LC_ALL", "en_US.UTF-8")
    assert i18n.resolve_language() == "fr"
    monkeypatch.delenv("LANGUAGE")
    monkeypatch.setenv("LC_ALL", "fr_FR.UTF-8")
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    assert i18n.resolve_language() == "fr"


def test_unsupported_system_locale_falls_back_to_english(monkeypatch):
    monkeypatch.setenv("LANGUAGE", "de_DE.UTF-8")
    monkeypatch.setenv("LC_ALL", "de_DE.UTF-8")
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    assert i18n.set_language() == "en"
    assert i18n.requested_language == "system"
    assert i18n._("Optimize") == "Optimize"


def test_first_locale_variable_and_c_locale_take_precedence(monkeypatch):
    monkeypatch.setenv("LANGUAGE", "de_DE.UTF-8")
    monkeypatch.setenv("LC_ALL", "fr_FR.UTF-8")
    assert i18n.resolve_language() == "en"
    monkeypatch.setenv("LANGUAGE", "C:fr_FR.UTF-8")
    assert i18n.resolve_language() == "en"


def test_unknown_explicit_language_uses_system(monkeypatch):
    monkeypatch.setenv("LANGUAGE", "fr_FR.UTF-8")
    assert i18n.set_language("unknown") == "fr"
    assert i18n.requested_language == "system"
    assert i18n._("Optimize") == "Optimiser"


def test_missing_catalog_falls_back_to_english(tmp_path, monkeypatch):
    monkeypatch.setenv("LANGUAGE", "fr_FR.UTF-8")
    assert i18n.set_language("fr", localedir=tmp_path) == "en"
    assert i18n.active_language == "en"
    assert i18n._("Optimize") == "Optimize"


def test_french_zero_uses_singular():
    i18n.set_language("fr")
    assert i18n.ngettext("{count} track", "{count} tracks", 0).format(count=0) == "0 morceau"
