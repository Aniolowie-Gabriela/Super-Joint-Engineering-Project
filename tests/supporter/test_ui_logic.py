"""UI Supportera: czyste funkcje (klucze, geometria, teksty, ustawienia UI, pełny ekran)."""

from __future__ import annotations

import json

import pytest

from eu4_supporter.ui import geometry, texts
from eu4_supporter.ui.keys import classify_key, clean_key
from eu4_supporter.ui.settings import UiSettings
from eu4_supporter.ui.win32 import exclusive_fullscreen

ANTHROPIC = "sk-ant-api03-" + "Ab1_" * 20


# --------------------------------------------------------------------------- klucze

@pytest.mark.parametrize("raw", [
    ANTHROPIC,
    f"  {ANTHROPIC}\n",
    ANTHROPIC[:30] + "\r\n" + ANTHROPIC[30:],            # klucz złamany na dwie linijki (lekcja z terminala)
    ANTHROPIC[:20] + "\n   " + ANTHROPIC[20:50] + "\t" + ANTHROPIC[50:],
    f'"{ANTHROPIC}"',
    f"`{ANTHROPIC}`",
    "﻿" + ANTHROPIC[:10] + "​" + ANTHROPIC[10:] + " ",
    f"“{ANTHROPIC}”",
])
def test_clean_key_strips_all_whitespace_and_invisible_characters(raw):
    assert clean_key(raw) == ANTHROPIC


def test_clean_key_empty():
    assert clean_key(None) == ""
    assert clean_key(" \n\t ") == ""


@pytest.mark.parametrize(("key", "kind"), [
    (ANTHROPIC, "anthropic"),
    ("sk-ant-api03-abc", "anthropic_truncated"),
    ("sk-proj-" + "a1B2c3D4" * 6, "openai"),
    ("AIza" + "SyD3x" * 7, "gemini"),
    ("AIzaShort", "unknown"),
    ("hello", "unknown"),
    ("", "empty"),
])
def test_classify_key(key, kind):
    assert classify_key(key) == kind


# --------------------------------------------------------------------------- geometria (docs/ux-spec.md, p. 1)

def test_geometry_1920x1080_matches_spec_table():
    lay = geometry.compute((0, 0, 1920, 1080), (0, 0, 1920, 1040))
    assert lay.on_game
    assert (lay.x, lay.x + lay.width) == (1236, 1576)
    assert (lay.bar.y, lay.bar.bottom) == (932, 984)
    assert (lay.line.y, lay.line.bottom) == (900, 932)
    assert lay.scroll_bottom == 892
    s = lay.scroll(10_000)
    assert (s.y, s.bottom) == (532, 892)
    assert (lay.fix.y, lay.fix.bottom) == (820, 892)
    assert (lay.key.y, lay.key.bottom) == (760, 984)
    assert lay.ribbon(True) == geometry.Rect(1236, 900, 340, 84)
    assert lay.ribbon(False) == geometry.Rect(1392, 932, 184, 52)      # w spoczynku sam mały pasek
    assert lay.ribbon(True, 60) == geometry.Rect(1236, 840, 340, 144)  # podyktowane pytanie rośnie w górę
    assert lay.beside(72, True, 60).bottom == 840 - geometry.SCROLL_GAP
    high = geometry.dragged((0, 0, 1920, 1080), (0.5, 0.0), True)      # przy górnej krawędzi: w dół
    assert high.ribbon(True, 60) == geometry.Rect(high.x, 0, high.width, 144)
    assert high.beside(72, True, 60).y == 144 + geometry.SCROLL_GAP


def test_geometry_1920x1200():
    lay = geometry.compute((0, 0, 1920, 1200), (0, 0, 1920, 1160))
    assert (lay.bar.y, lay.line.y, lay.scroll_bottom) == (1052, 1020, 1012)
    assert lay.scroll(10_000).y == 652


def test_geometry_narrow_band_shrinks_width_but_not_below_minimum():
    lay = geometry.compute((0, 0, 1320, 900), (0, 0, 1320, 900))
    assert lay.width == 1320 - 344 - 620 - 20          # pas 356 px < S+20 → S = pas − 20
    assert lay.x + lay.width == 1320 - 344
    lay = geometry.compute((0, 0, 1264, 900), (0, 0, 1264, 900))
    assert lay.width == geometry.MIN_WIDTH


SCREEN = (0, 0, 1920, 1080)


@pytest.mark.parametrize("x, y", [(0, 0), (1900, 1070), (900, 500), (0, 1000), (1700, 40), (-300, 5000)])
def test_dragged_bar_keeps_every_window_on_the_screen(x, y):
    lay = geometry.dragged(SCREEN, geometry.position_of(x, y, SCREEN), True)
    for rect in (lay.pill, lay.ribbon(True), lay.scroll(10_000), lay.beside(72), lay.beside(72, False), lay.instead(224)):
        assert 0 <= rect.x and rect.right <= 1920 and 0 <= rect.y and rect.bottom <= 1080, rect
    # rozwinięcie nie rusza paska spod kursora i nic się na niego nie nakłada
    wide = lay.ribbon(True)
    assert wide.x <= lay.pill.x and lay.pill.right <= wide.right and wide.bottom == lay.pill.bottom
    scroll = lay.scroll(400)
    assert scroll.bottom <= wide.y or scroll.y >= wide.bottom


@pytest.mark.parametrize("rows", [0, 60, 205 - 84, 362 - 84])
def test_conversation_and_consent_card_fit_together_wherever_the_bar_stands(rows):
    """362 px to pasek z kartą zgody na pięć zmian."""
    for x in range(0, 1921, 480):
        for y in range(0, 1081, 20):
            lay = geometry.dragged(SCREEN, geometry.position_of(x, y, SCREEN), True)
            bar, scroll = lay.ribbon(True, rows), lay.scroll(10_000, True, rows)
            assert 0 <= bar.y and bar.bottom <= 1080 and 0 <= scroll.y and scroll.bottom <= 1080, (x, y, scroll)
            assert scroll.bottom <= bar.y or scroll.y >= bar.bottom
            assert scroll.h >= geometry.SCROLL_MIN


def test_conversation_gives_way_to_the_consent_card():
    lay = geometry.compute((0, 0, 1920, 1080), (0, 0, 1920, 1040))
    assert (lay.scroll_max, lay.scroll_limit(0), lay.scroll_limit(100), lay.scroll_limit(278)) == (360, 360, 260, 240)
    assert lay.scroll(10_000, True, 278).bottom == lay.ribbon(True, 278).y - geometry.SCROLL_GAP


def test_dragged_bar_lands_where_it_was_dropped():
    lay = geometry.dragged(SCREEN, geometry.position_of(700, 600, SCREEN), True)
    assert abs(lay.pill.x - 700) <= 1 and abs(lay.pill.y - 600) <= 1
    assert geometry.dragged(SCREEN, geometry.position_of(700, 40, SCREEN), True).above is False


def test_geometry_without_game_sits_in_work_area_corner():
    lay = geometry.compute(None, (0, 0, 1920, 1040))
    assert not lay.on_game
    assert lay.x + lay.width == 1920 - 16
    assert lay.bar.bottom == 1040 - 16


# --------------------------------------------------------------------------- teksty

def test_plural_forms():
    assert [texts.things(n) for n in (1, 2, 4, 5, 12, 22)] == ["rzecz", "rzeczy", "rzeczy", "rzeczy", "rzeczy", "rzeczy"]
    assert [texts.buttons_word(n) for n in (1, 2, 5, 13, 23)] == [
        "przycisk", "przyciski", "przycisków", "przycisków", "przyciski"]


def test_game_date_pl():
    assert texts.game_date_pl("1444.11.11") == "11 listopada 1444"
    assert texts.game_date_pl("1445.2.3") == "3 lutego 1445"
    assert texts.game_date_pl("zły") is None
    assert texts.game_date_pl(None) is None


def test_button_label_cuts_on_word_boundary():
    label = texts.button_label("Przygotuj mnie do wojny z Zakonem Krzyżackim")
    assert len(label) <= 28
    assert label == "Przygotuj mnie do wojny z"
    assert texts.button_label("Co teraz?") == "Co teraz?"


def test_ago():
    assert texts.ago(10) == "przed chwilą"
    assert texts.ago(125) == "2 min temu"
    assert texts.ago(7300) == "2 godz. temu"


def test_ui_texts_use_masculine_voice():
    for text in (texts.READY, texts.STOPPED, texts.EMPTY_CONVERSATION, texts.NEW_CONVERSATION_DONE, texts.KEY_TITLE,
                 texts.FOLD_TIP, texts.WHOLE_ANSWER, texts.CONSENT_TITLE, texts.CONSENT_SAY, texts.CONSENT_WAITING,
                 texts.CONSENT_WHY, texts.DO_IT, texts.DONT, texts.DECLINED, texts.NOTHING_CHANGED, texts.SET_MEMORY,
                 texts.MEMORY_EMPTY, texts.MEMORY_UNKNOWN, texts.MEMORY_REMOVED, texts.KEYS_SAVED, texts.KEYS_MISSING):
        assert "łam" not in text and "Gotowa" not in text


# --------------------------------------------------------------------------- ustawienia UI

def test_ui_settings_default_and_persisted(tmp_path):
    path = tmp_path / "ui.json"
    assert UiSettings.load(path).lock_mouse is True
    settings = UiSettings(lock_mouse=False)
    assert settings.save(path)
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "mouse_lock": False, "read_aloud": True, "save_talks": False}   # klucz czytany przez input_guard
    assert UiSettings.load(path).lock_mouse is False


def test_ui_settings_broken_file_gives_defaults(tmp_path):
    path = tmp_path / "ui.json"
    path.write_text("{zepsute", encoding="utf-8")
    assert UiSettings.load(path).lock_mouse is True
    path.write_text('{"lock_mouse": "tak"}', encoding="utf-8")
    assert UiSettings.load(path).lock_mouse is True


def test_ui_settings_default_path_is_in_data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path))
    assert UiSettings.default_path() == tmp_path / "ui.json"


# --------------------------------------------------------------------------- pełny ekran EU4

def test_exclusive_fullscreen_detection():
    assert exclusive_fullscreen("graphics=\n{\n\tfullScreen=yes\n\tborderless=no\n}")
    assert not exclusive_fullscreen("fullScreen=yes\nborderless=yes")
    assert not exclusive_fullscreen("fullScreen=no\nborderless=no")
    assert not exclusive_fullscreen("size={ x=1920 y=1080 }")
