"""Fixed texts (texts.py): language choice, fallback to English, and the translations' keys and placeholders."""
from __future__ import annotations

import string

import pytest

from custom_components.enet_bridge import texts
from custom_components.enet_bridge.texts_nb import TEXTS_NB
from custom_components.enet_bridge.texts_nl import TEXTS_NL


@pytest.fixture(autouse=True)
def _keep_language():
    before = texts.language()
    yield
    texts._LANG = before


@pytest.mark.parametrize(("ha", "lang"), [("de-CH", "de"), ("nb", "nb"), ("no", "nb"), ("nl-BE", "nl"),
                                          ("fr", "en"), (None, "en")])
def test_language_choice(ha: str | None, lang: str) -> None:
    texts.set_language(ha)
    assert texts.language() == lang and texts.german() == (lang == "de")


def test_fallback_to_english(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(texts.TEXTS, "_probe", ("Hallo {name}", "Hello {name}"))  # not translated yet
    expected = {"de": "Hallo X", "en": "Hello X", "nb": "Hello X", "nl": "Hello X"}
    for lang, text in expected.items():
        texts.set_language(lang)
        assert texts.tr("_probe", name="X") == text
    texts.set_language("nl")
    assert texts.tr("unbekannt") == TEXTS_NL["unbekannt"]
    texts.set_language("nb")
    assert texts.tr("unbekannt") == TEXTS_NB["unbekannt"]


def _fields(text: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(text) if f}


@pytest.mark.parametrize("translation", [TEXTS_NB, TEXTS_NL], ids=["nb", "nl"])
def test_translations_match_the_keys(translation: dict[str, str]) -> None:
    unknown = set(translation) - set(texts.TEXTS)
    assert not unknown, f"keys without a German/English text: {sorted(unknown)}"
    wrong = [k for k, t in translation.items() if _fields(t) != _fields(texts.TEXTS[k][1])]
    assert not wrong, f"placeholders differ from English: {wrong}"
