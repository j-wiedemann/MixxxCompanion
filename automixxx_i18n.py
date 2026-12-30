import gettext
import locale
import os
from pathlib import Path

DOMAIN = "automixxx"
SYSTEM = "system"
DEFAULT_LANGUAGE = "en"
LOCALE_DIR = Path(__file__).resolve().parent / "locales"

_translations = gettext.NullTranslations()
active_language = DEFAULT_LANGUAGE
requested_language = SYSTEM


def _(message):
    return _translations.gettext(message)


def N_(message):
    return message


def ngettext(singular, plural, number):
    return _translations.ngettext(singular, plural, number)


def available_languages(localedir=None):
    directory = Path(localedir) if localedir is not None else LOCALE_DIR
    languages = {DEFAULT_LANGUAGE}
    if directory.is_dir():
        for child in directory.iterdir():
            catalog = child / "LC_MESSAGES" / (DOMAIN + ".mo")
            if child.is_dir() and catalog.is_file():
                languages.add(child.name)
    return sorted(languages)


def _candidates(name):
    if not name:
        return []
    normalized = name.strip().replace("-", "_").split(".", 1)[0].split("@", 1)[0]
    if not normalized or normalized.upper() in {"C", "POSIX"}:
        return []
    result = [normalized]
    language = normalized.split("_", 1)[0]
    if language != normalized:
        result.append(language)
    return result


def _match(name, languages):
    by_lower = {language.lower(): language for language in languages}
    for candidate in _candidates(name):
        match = by_lower.get(candidate.lower())
        if match is not None:
            return match
    return None


def system_locale_names():
    names = []
    for variable in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(variable)
        if value:
            names = value.split(":")
            break
    if not names:
        try:
            category = locale.LC_MESSAGES
        except AttributeError:
            category = locale.LC_CTYPE
        try:
            name = locale.getlocale(category)[0]
        except (locale.Error, ValueError):
            name = locale.getlocale()[0]
        if name:
            names.append(name)
    return names


def _resolve(requested: object, localedir=None):
    languages = available_languages(localedir)
    requested = str(requested or SYSTEM)
    if requested != SYSTEM:
        match = _match(requested, languages)
        if match is not None:
            return match, match
    for name in system_locale_names():
        normalized = name.strip().replace("-", "_").split(".", 1)[0].split("@", 1)[0]
        if normalized.upper() in {"C", "POSIX"}:
            break
        match = _match(name, languages)
        if match is not None:
            return SYSTEM, match
    return SYSTEM, DEFAULT_LANGUAGE


def resolve_language(requested: object = SYSTEM, localedir=None):
    return _resolve(requested, localedir)[1]


def set_language(requested: object = SYSTEM, localedir=None):
    global _translations, active_language, requested_language
    selected, resolved = _resolve(requested, localedir)
    directory = Path(localedir) if localedir is not None else LOCALE_DIR
    try:
        translations = gettext.translation(
            DOMAIN, localedir=str(directory), languages=[resolved])
    except (OSError, EOFError):
        translations = gettext.NullTranslations()
        resolved = DEFAULT_LANGUAGE
    _translations = translations
    active_language = resolved
    requested_language = selected
    return resolved
