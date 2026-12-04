"""Pick the language of text Rudinex writes: Japanese (the default) or English.

Each message is written in both languages where it is used, as t(<Japanese>, <English>),
so a reader sees both at once. The choice is RUDINEX_LANG (saved from Settings, also into os.environ),
so a change applies to the next message without a restart.
"""

import os
import re

LANGS = ("ja", "en")
# Hiragana, katakana, CJK ideographs, full-width forms and Japanese punctuation
JAPANESE = re.compile(r"[぀-ヿ㐀-鿿！-～　-〿]")


def current() -> str | None:
    """The chosen language, or None if none has been chosen yet (or the value is not one we know)."""
    value = os.getenv("RUDINEX_LANG")
    return value if value in LANGS else None


def t(ja: str, en: str) -> str:
    return en if current() == "en" else ja


def both(ja: str, en: str) -> str:
    """For the terminal: before a language is chosen, show both."""
    return t(ja, en) if current() else f"{ja} / {en}"
