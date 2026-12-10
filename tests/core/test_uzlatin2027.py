"""Uzbek Latin in the 2027 alphabet (Law OʻRQ-1184, in force 22.04.2027; DECISIONS D-115)."""

from __future__ import annotations

import datetime as dt
import re

import pytest
from django.test import Client, override_settings

from apps.core.uzcyrl import transliterate
from apps.core.uzlatin2027 import (
    LAW_IN_FORCE,
    convert,
    convert_html,
    convert_json_value,
    is_enabled,
    to_1995,
)
from apps.search.translit import normalise_apostrophes, script_variants


@pytest.mark.parametrize(
    ("old", "new"),
    [
        # the examples published with the law
        ("oʻzbek", "özbek"),
        ("bogʻcha", "boğça"),
        ("shahar", "şahar"),
        ("chiroyli", "çiroyli"),
        ("tong", "tong"),  # ng is plain n + g — no change
        # apostrophe forms editors type
        ("ko'krak", "kökrak"),
        ("ko‘krak", "kökrak"),
        ("koʻkrak", "kökrak"),
        ("bog'", "boğ"),  # word-final gʻ
        ("to&#x27;g&#x27;ri", "töğri"),  # Django-escaped ASCII apostrophe
        # case
        ("Oʻzbekiston", "Özbekiston"),
        ("OʻZBEKISTON", "ÖZBEKISTON"),
        ("Shifokor", "Şifokor"),
        ("SHIFOKOR", "ŞIFOKOR"),
        ("Chaqaloq", "Çaqaloq"),
        ("Gʻamxoʻrlik", "Ğamxörlik"),
        # tutuq belgisi stays a sign of its own (normalised to U+02BC)
        ("maʼno", "maʼno"),
        ("ma'no", "maʼno"),
        ("ta’lim", "taʼlim"),
        ("Isʼhoq", "Isʼhoq"),  # sʼh: s and h stay apart, no ş
        # words without the four letters, foreign words, numerals
        ("Erta aniqla", "Erta aniqla"),
        ("Telegram", "Telegram"),
        ("WhatsApp", "WhatsApp"),
        ("HPV-test", "HPV-test"),
        ("II bosqich", "II bosqiç"),  # Roman numeral kept
        ("PQ-402 boʻyicha", "PQ-402 böyiça"),
        ("tekshiruv", "tekşiruv"),
        ("oʻchoq", "öçoq"),
        # already in the new alphabet: idempotent
        ("Özbekiston şahri", "Özbekiston şahri"),
    ],
)
def test_word_rules(old: str, new: str) -> None:
    assert convert(old) == new


def test_protected_chunks_are_untouched() -> None:
    text = (
        "[[TODO: content — copywriter]] shifokor https://t.me/erta_aniqla?ch=1 "
        "info@shifo.uz @shifo_chat #shifokor shifo.uz"
    )
    assert convert(text) == (
        "[[TODO: content — copywriter]] şifokor https://t.me/erta_aniqla?ch=1 "
        "info@shifo.uz @shifo_chat #shifokor shifo.uz"
    )


def test_html_converts_visible_text_only() -> None:
    html = (
        '<a href="/uz/shifokorlar/" class="chip shadow" title="Shifokorlar roʻyxati">'
        "Shifokorlar</a>"
        '<img src="/media/chaqaloq.png" alt="Chaqaloq">'
        '<meta name="description" content="Koʻkrak bezi saratoni">'
        "<script>var shahar = 'Toshkent';</script>"
        "<code>shell</code>"
        '<span translate="no">Shohruh</span>'
        '<script type="application/ld+json">{"name": "Oʻzbekiston", "url": "/uz/shahar/"}</script>'
    )
    assert convert_html(html) == (
        '<a href="/uz/shifokorlar/" class="chip shadow" title="Şifokorlar röyxati">'
        "Şifokorlar</a>"
        '<img src="/media/chaqaloq.png" alt="Çaqaloq">'
        '<meta name="description" content="Kökrak bezi saratoni">'
        "<script>var shahar = 'Toshkent';</script>"
        "<code>shell</code>"
        '<span translate="no">Shohruh</span>'
        '<script type="application/ld+json">{"name": "Özbekiston", "url": "/uz/shahar/"}</script>'
    )


def test_json_values_convert_text_not_keys_or_urls() -> None:
    data = {"title": "Shifokor", "url": "/uz/shifokor/", "slug": "shifokor", "items": ["choy"]}
    assert convert_json_value(data) == {
        "title": "Şifokor",
        "url": "/uz/shifokor/",
        "slug": "shifokor",
        "items": ["çoy"],
    }


def test_back_to_1995_spelling() -> None:
    assert to_1995("Özbekiston şahri, boğça, çiroyli") == "Oʻzbekiston shahri, bogʻcha, chiroyli"
    assert to_1995("ŞAHAR") == "SHAHAR"
    assert to_1995("Erta aniqla") == "Erta aniqla"


@pytest.mark.parametrize(
    ("text", "cyrillic"),
    [
        ("Özbekiston", "Ўзбекистон"),
        ("şahar", "шаҳар"),
        ("boğça", "боғча"),
        ("ŞAHAR", "ШАҲАР"),
        ("Kökrak bezi", "Кўкрак бези"),
    ],
)
def test_cyrillic_version_reads_the_new_letters(text: str, cyrillic: str) -> None:
    """An editor may type the 2027 letters; /oz/ still makes proper Cyrillic of them."""
    assert transliterate(text) == cyrillic


def test_search_query_in_new_letters_matches_stored_spelling() -> None:
    assert normalise_apostrophes("kökrak") == "koʻkrak"
    assert normalise_apostrophes("şifokor") == "shifokor"
    assert "кўкрак" in script_variants("kökrak")


@pytest.mark.parametrize(
    ("mode", "today", "expected"),
    [
        ("on", dt.date(2026, 12, 10), True),
        ("off", dt.date(2028, 1, 1), False),
        ("auto", LAW_IN_FORCE - dt.timedelta(days=1), False),
        ("auto", LAW_IN_FORCE, True),
    ],
)
def test_switch(mode: str, today: dt.date, expected: bool) -> None:
    with override_settings(UZ_LATIN_2027=mode):
        assert is_enabled(today) is expected


# --- the middleware ------------------------------------------------------------------------

PAGE = "/uz/ayollar/ogohlik/kokrak-bezi-saratoni/"


def _visible(html: str) -> str:
    return re.sub(r"<[^>]+>", " ", re.sub(r"<script\b.*?</script>", " ", html, flags=re.S))


@pytest.mark.django_db
def test_uz_pages_use_the_new_alphabet_when_on(seeded, client: Client) -> None:
    with override_settings(UZ_LATIN_2027="on"):
        response = client.get(PAGE)
    assert response.status_code == 200
    html = response.content.decode()
    text = _visible(html)
    assert "Kökrak" in text
    assert not re.search(r"\b(?:Ko|ko)ʻkrak", text)
    assert not re.search(r"[A-Za-z][ʻ‘]", text)  # no oʻ / gʻ left in visible text
    assert f'href="{PAGE}"' in html or "/uz/ayollar/" in html  # links unchanged


@pytest.mark.django_db
def test_uz_pages_keep_the_1995_spelling_when_off(seeded, client: Client) -> None:
    with override_settings(UZ_LATIN_2027="off"):
        html = client.get(PAGE).content.decode()
    assert "Koʻkrak" in _visible(html)


@pytest.mark.django_db
def test_cyrillic_and_russian_pages_are_untouched(seeded, client: Client) -> None:
    with override_settings(UZ_LATIN_2027="off"):
        oz_off = client.get("/oz/" + PAGE[4:]).content.decode()
    with override_settings(UZ_LATIN_2027="on"):
        oz_on = client.get("/oz/" + PAGE[4:]).content.decode()
        ru = client.get("/ru/").content.decode()
    assert "Кўкрак" in oz_on
    assert re.sub(r'nonce="[^"]*"', "", oz_on) == re.sub(r'nonce="[^"]*"', "", oz_off)
    assert not re.search(r"[ÖöĞğŞşÇç]", _visible(ru))
