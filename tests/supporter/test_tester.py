"""Wersja dla testera: pełny zapis, oceny, notatki, jeden plik do analizy i wielkość okna."""

from __future__ import annotations

import json
import os
from pathlib import Path
from zipfile import ZipFile

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest

from eu4_supporter import config, talk_log, tester
from eu4_supporter.contracts import ToolOutcome, ToolUse, TurnFinished, TurnStarted
from eu4_supporter.ui import geometry, texts
from eu4_supporter.ui.main_window import CONVERSATION
from eu4_supporter.ui.settings import UiSettings
from tests.supporter.test_ui_window import control, qapp, win  # noqa: F401

KEY = "sk-ant-" + "a" * 40


@pytest.fixture
def test_mode(monkeypatch, tmp_path):
    monkeypatch.setenv("SUPPORTER_TESTER", "1")
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path / "dane"))
    return tmp_path


def ask(turn: int, question: str, read: str = "raport") -> None:
    talks = talk_log.TalkLog("polecenie")
    talks.event(TurnStarted(turn, question))
    talks.tool(turn, ToolUse("1", "game_report", {"tag": "POL"}),
               ToolOutcome([{"type": "text", "text": read}]), 1.2)
    talks.event(TurnFinished(turn, "Weź sojusz."))


def test_normal_version_records_no_scores(monkeypatch, tmp_path):
    monkeypatch.delenv("SUPPORTER_TESTER", raising=False)
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path))
    assert not tester.record("score", 1, value=5) and not (tmp_path / tester.FILE).exists()
    ask(1, "Co dalej?")
    assert not (tmp_path / "rozmowy").exists()


def test_tester_has_a_folder_of_its_own(monkeypatch, tmp_path):
    monkeypatch.delenv("SUPPORTER_DATA_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("SUPPORTER_TESTER", "1")
    assert config.data_dir() == tmp_path / "EU4 Supporter Test"
    monkeypatch.delenv("SUPPORTER_TESTER")
    assert config.data_dir() == tmp_path / "EU4 Supporter"


def test_the_pack_holds_everything_without_keys_or_the_user_name(test_mode):
    desktop = test_mode / "pulpit"
    desktop.mkdir()
    assert tester.export(desktop) is None
    long = "x" * (talk_log.MAX_RESULT + 500)
    ask(1, "Kogo na rywala?", long)
    ask(2, "=Co dalej?")
    tester.record("score", 1, value=2)
    tester.record("score", 1, value=4)
    tester.record("note", 1, value="Francja ma rozejm")
    tester.record("note", 0, value="okno znikło")
    data = config.data_dir()
    (data / "supporter.log").write_text(f"{Path.home()}\\gra {KEY}", encoding="utf-8")
    (data / "wiedza").mkdir()
    (data / "wiedza" / "rada.md").write_text("rada", encoding="utf-8")
    path, unrated = tester.export(desktop)
    assert unrated == 1
    with ZipFile(path) as archive:
        names = set(archive.namelist())
        texts_ = {n: archive.read(n).decode("utf-8-sig") for n in names}
    assert {"oceny.csv", "test.jsonl", "supporter.log", "wiedza/rada.md", "polecenie.txt", "wersja.txt"} <= names
    assert any(n.startswith("rozmowy/") for n in names)
    assert not any(KEY in t or str(Path.home()) in t for t in texts_.values())
    turn = json.loads(texts_["test.jsonl"].splitlines()[0])
    assert turn["reads"][0]["text"] == long and turn["question"] == "Kogo na rywala?"
    rows = texts_["oceny.csv"].splitlines()
    assert ";4;Francja ma rozejm;" in rows[1] and "'=Co dalej?" in rows[2] and "okno znikło" in rows[3]
    assert [f.name for f in desktop.iterdir()] == [path.name]


def answered(win, turn: int = 1):  # noqa: F811
    win.handle_event(TurnStarted(turn, "Kogo na rywala?"))
    win.handle_event(TurnFinished(turn, "Weź Austrię."))
    return win.scroll.cards[-1]


def written(kind: str) -> list:
    return [(e["turn"], e["value"]) for e in tester._entries() if e["kind"] == kind]


@pytest.fixture
def twin(test_mode, qapp, request):  # noqa: F811
    return request.getfixturevalue("win")


def test_score_and_note_are_saved_and_never_sent_to_the_model(twin, control):  # noqa: F811
    twin.submit("Kogo na rywala?")
    card = answered(twin)
    before = list(control.calls)
    card.rating.buttons[1].click()
    card.rating.buttons[3].click()
    assert written("score") == [(1, 2), (1, 4)] and card.rating.title.text() == texts.RATED.format(score=4)
    assert [b.property("chosen") for b in card.rating.buttons] == [False, False, False, True, False]
    card.rating.note.field.setPlainText("Lepiej Austria")
    card.rating.note.save()
    card.rating.note.save()
    assert written("note") == [(1, "Lepiej Austria")] and card.rating.note.saved.text() == texts.NOTE_SAVED
    assert control.calls == before


def test_a_dictated_note_goes_to_the_note_only(twin, control):  # noqa: F811
    twin.submit("Kogo na rywala?")
    note = answered(twin).rating.note
    before = list(control.calls)
    for text in ("Pierwsza myśl.", "Druga myśl."):
        twin.voice_state, twin.note_box = "writing", note
        twin._on_voice_heard(text)
    assert note.field.toPlainText() == "Pierwsza myśl. Druga myśl."
    assert written("note")[-1] == (1, "Pierwsza myśl. Druga myśl.")
    assert control.calls == before and twin.note_box is None
    twin.voice_state, twin.note_box = "listening", note
    twin._on_voice_failed("Nic nie usłyszałem.")
    assert twin.note_box is None   # następne nagranie znów jest pytaniem


def test_tester_starts_with_a_bigger_window_and_can_make_it_smaller(twin):
    assert twin.scroll.width() == geometry.SIZES[2][0]
    twin.open_scroll(CONVERSATION)
    twin.scroll.smaller.click()
    assert UiSettings.load(twin.ui_settings_path).size == geometry.SIZE
    twin.scroll.smaller.click()
    assert twin.scroll.quick_bar.isHidden()


def test_normal_window_has_no_scores(win, monkeypatch):  # noqa: F811
    win.submit("Kogo na rywala?")
    card = answered(win)
    assert card.turn_id == 1 and card.rating is None and win.scroll.settings_view.test_note is None


def test_window_grows_and_shrinks_and_remembers_it(win):  # noqa: F811
    win.open_scroll(CONVERSATION)
    start = win.scroll.width()
    assert start == geometry.WIDTH
    win.scroll.bigger.click()
    assert win.scroll.width() > start and win.layout.scroll_max >= geometry.SCROLL_MAX
    for _ in range(9):
        win.scroll.bigger.click()
    assert not win.scroll.bigger.isEnabled()
    assert UiSettings.load(win.ui_settings_path).size == len(geometry.SIZES) - 1
    for _ in range(9):
        win.scroll.smaller.click()
    assert win.scroll.width() == geometry.MIN_WIDTH and not win.scroll.smaller.isEnabled()
    win.scroll.bigger.click()
    assert win.scroll.width() == start


@pytest.mark.parametrize("size", range(len(geometry.SIZES)))
@pytest.mark.parametrize("area", [(0, 0, 1920, 1080), (0, 0, 1280, 720)])
def test_every_size_stays_on_the_screen(size, area):
    places = [geometry.compute(area, area, 1.0, size)]
    places += [geometry.dragged(area, (x, y), True, size) for x in (0.0, 0.5, 1.0) for y in (0.0, 0.5, 1.0)]
    for layout in places:
        box = layout.scroll(5000)
        assert area[0] <= box.x and box.right <= area[2] and area[1] <= box.y and box.bottom <= area[3]
