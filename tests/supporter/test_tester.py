"""Wersja dla testera: pełny zapis, oceny, notatki, jeden plik do analizy i wielkość okna."""

from __future__ import annotations

import json
import os
import re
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
    assert ";;4;Francja ma rozejm;" in rows[1] and "'=Co dalej?" in rows[2] and "okno znikło" in rows[3]
    assert [f.name for f in desktop.iterdir()] == [path.name]


def test_keys_and_the_user_name_are_cut_out_however_deep_the_escaping(test_mode):
    missing = Path.home() / "Documents" / "zrzut.png"
    ask(1, "Co widać?", f"cannot read the screenshot {str(missing)!r}")   # repr podwaja ukośniki, JSON jeszcze raz
    tester.record("note", 1, value=f"wkleiłem klucz:\n{KEY}")
    (config.data_dir() / "supporter.log").write_text(f"{missing.as_posix()}\t{KEY} risk-{'a' * 30}", encoding="utf-8")
    path, _ = tester.export(test_mode)
    with ZipFile(path) as archive:
        packed = {n: archive.read(n).decode("utf-8") for n in archive.namelist()}
    for name, content in packed.items():
        assert KEY not in content and not re.search(rf"[\\/]{re.escape(Path.home().name)}[\\/]", content), name
    assert "zrzut.png" in packed["test.jsonl"] and f"risk-{'a' * 30}" in packed["supporter.log"]
    assert json.loads(packed["test.jsonl"].splitlines()[1])["value"] == "wkleiłem klucz:\nsk-…"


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
    twin.submit("Kogo na rywala?")
    twin.open_scroll(CONVERSATION)
    twin._place()
    assert twin.scroll.width() == geometry.SIZES[2][0]
    for _ in geometry.SIZES:
        twin.scroll.smaller.click()
    assert UiSettings.load(twin.ui_settings_path).size == 0 and twin.scroll.quick_bar.isHidden()


def test_normal_window_has_no_scores(win, monkeypatch):  # noqa: F811
    win.submit("Kogo na rywala?")
    card = answered(win)
    assert card.turn_id == 1 and card.rating is None and win.scroll.settings_view.test_note is None


def test_window_grows_and_shrinks_and_remembers_it(win):  # noqa: F811
    win.open_scroll(CONVERSATION)
    start = win.scroll.width()
    assert start == geometry.WIDTH and not win.scroll.bigger.isEnabled()   # samo się dopasowuje
    for _ in range(9):
        win.scroll.smaller.click()
    assert win.scroll.width() == geometry.MIN_WIDTH and not win.scroll.smaller.isEnabled()
    assert UiSettings.load(win.ui_settings_path).size == 0
    for wide, _tall in geometry.SIZES[1:geometry.FITTED]:
        win.scroll.bigger.click()
        assert win.scroll.width() == wide
    win.scroll.bigger.click()
    assert win.scroll.width() == start and not win.scroll.bigger.isEnabled()
    assert UiSettings.load(win.ui_settings_path).size == geometry.FITTED


@pytest.mark.parametrize("size", range(len(geometry.SIZES)))
@pytest.mark.parametrize("area", [(0, 0, 1920, 1080), (0, 0, 1280, 720)])
def test_every_size_stays_on_the_screen(size, area):
    places = [geometry.compute(area, area, 1.0, size, full) for full in (False, True)]
    places += [geometry.dragged(area, (x, y), True, size, full)
               for x in (0.0, 0.5, 1.0) for y in (0.0, 0.5, 1.0) for full in (False, True)]
    for layout in places:
        box = layout.scroll(5000)
        assert area[0] <= box.x and box.right <= area[2] and area[1] <= box.y and box.bottom <= area[3]


def test_own_view_is_asked_before_the_answer_and_locked_after_it(twin, control):  # noqa: F811
    twin.submit("Kogo na rywala?")
    twin.handle_event(TurnStarted(1, "Kogo na rywala?"))
    card = twin.scroll.cards[-1]
    assert twin.scroll_open and not card.own_view.isHidden()
    before = list(control.calls)
    card.own_view.field.setPlainText("Austrię")
    twin.handle_event(TurnFinished(1, "Weź Czechy."))
    assert written("own_view") == [(1, "Austrię")] and card.own_view.field.isReadOnly()
    assert control.calls == before   # Supporter tego nie dostaje
    twin.submit("A sojusz?")
    twin.handle_event(TurnStarted(2, "A sojusz?"))
    twin.handle_event(TurnFinished(2, "Kastylia."))
    assert twin.scroll.cards[-1].own_view.isHidden() and len(written("own_view")) == 1   # puste nie zawadza


def test_own_view_still_being_dictated_is_not_lost(twin):
    twin.submit("Kogo na rywala?")
    twin.handle_event(TurnStarted(1, "Kogo na rywala?"))
    card = twin.scroll.cards[-1]
    twin.voice_state, twin.note_box = "writing", card.own_view
    twin.handle_event(TurnFinished(1, "Weź Czechy."))
    twin._on_voice_heard("Austrię.")
    assert written("own_view") == [(1, "Austrię.")] and not card.own_view.isHidden()
    assert card.own_view.field.isReadOnly()   # po przeczytaniu odpowiedzi zdania już się nie zmienia


def test_an_empty_own_view_goes_away_when_its_dictation_fails_after_the_answer(twin):
    twin.submit("Kogo na rywala?")
    twin.handle_event(TurnStarted(1, "Kogo na rywala?"))
    card = twin.scroll.cards[-1]
    twin.voice_state, twin.note_box = "writing", card.own_view
    twin.handle_event(TurnFinished(1, "Weź Czechy."))
    twin._on_voice_failed("Nic nie usłyszałem.")
    assert card.own_view.isHidden() and card.own_view.field.isReadOnly()


def test_words_typed_just_before_closing_are_saved(twin):
    twin.submit("Kogo na rywala?")
    card = answered(twin)
    card.rating.note.field.setPlainText("Lepiej Austria")
    twin.scroll.settings_view.test_note.field.setPlainText("okno znika")
    twin.submit("A sojusz?")
    twin.handle_event(TurnStarted(2, "A sojusz?"))
    twin.scroll.cards[-1].own_view.field.setPlainText("Kastylia")
    twin.shutdown()
    assert written("note") == [(0, "okno znika"), (1, "Lepiej Austria")] and written("own_view") == [(2, "Kastylia")]


@pytest.mark.parametrize(("said", "kept"), [
    ("Front Smoleńsk-Moscow-Novgorod-Pskov: gdzie armia?", None), ("Śląsk-Opole-Raciborz-Nysa", None),
    ("risk-management-of-everything", None), ("klucz: sk-" + "a1" * 12, "klucz: sk-…"), (f"ą{KEY}", "ąsk-…"),
    ("x\\nsk-" + "a1" * 12, "x\\nsk-…"), ("kluczAIza" + "B" * 30, "kluczAIza…"),
])
def test_only_keys_are_cut_not_polish_names(said, kept):
    assert talk_log.KEYS.sub(r"\1…", said) == (kept or said)


@pytest.mark.parametrize("home", ["H:\\", "D:\\Jan", "\\\\serwer\\profile\\jan"])
def test_an_unusual_profile_folder_does_not_spoil_the_text(test_mode, monkeypatch, home):
    monkeypatch.setattr(tester.Path, "home", lambda: Path(home))
    ask(1, "Weź Janczarzy?", f"plik {home}\\zrzut.png a\u2028b")
    path, _ = tester.export(test_mode)
    with ZipFile(path) as archive:
        turn = json.loads(archive.read("test.jsonl").decode("utf-8").split("\n")[0])
    assert turn["question"] == "Weź Janczarzy?" and tester.summary()[0]["question"] == "Weź Janczarzy?"
    assert len(home) < 4 or "~\\zrzut.png" in turn["reads"][0]["text"]


def test_a_note_on_the_oldest_card_is_saved_when_the_card_goes(twin, monkeypatch):
    from eu4_supporter.ui import scroll
    monkeypatch.setattr(scroll, "MAX_TURNS", 1)
    twin.submit("Kogo na rywala?")
    answered(twin).rating.note.field.setPlainText("Lepiej Austria")
    twin.submit("A sojusz?")
    assert written("note") == [(1, "Lepiej Austria")]


def test_packing_waits_for_a_note_still_being_written_down(twin, test_mode, monkeypatch):
    ask(1, "Czekać?")
    packed = []
    monkeypatch.setattr(tester, "export", lambda _desktop: packed.append(tester.summary()[0]["bad_note"]) or (test_mode, 0))
    twin.open_settings()
    review = twin.scroll.settings_view.review
    twin.scroll.settings_view.test_export.click()
    review.links[0].click()
    for end in (lambda: twin._on_voice_failed("Nic nie usłyszałem."), lambda: twin._on_voice_heard("Austria weszła do wojny.")):
        assert not packed and not review.isHidden()   # nieudane nagranie zostawia listę, żeby je powtórzyć
        twin.voice_state, twin.note_box = "writing", review.notes[0]
        review.ready.click()
        assert not packed and not review.isHidden()
        note = review.notes[0]
        end()
        assert packed or twin.line.get("confirm").text == "Nic nie usłyszałem."
    assert packed == ["Austria weszła do wojny."] and review.isHidden() and note.saved.text() == texts.NOTE_SAVED
    assert twin.line.get("confirm").text.startswith(texts.TEST_EXPORTED)


def test_advice_can_be_marked_as_bad_after_its_effects(twin, test_mode, monkeypatch):
    for turn, question in ((1, "Czekać?"), (2, "Kogo na rywala?")):
        ask(turn, question)
    tester.record("score", 1, value=5)
    packed = []
    export = tester.export
    monkeypatch.setattr(tester, "export", lambda _desktop: packed.append(export(test_mode)) or packed[-1])
    twin.open_settings()
    sv = twin.scroll.settings_view
    sv.test_export.click()
    assert not packed and not sv.review.isHidden() and sv.test_export.isHidden() and len(sv.review.links) == 2
    assert sv.review.notes[1].isHidden()
    sv.review.links[1].click()   # najnowsza jest na górze, więc druga to tura 1
    sv.review.notes[1].field.setPlainText("rozejm na pięć lat")
    sv.review.ready.click()
    assert sv.review.isHidden() and not sv.test_export.isHidden()
    with ZipFile(packed[0][0]) as archive:
        rows = archive.read("oceny.csv").decode("utf-8-sig").splitlines()
    assert ";5;;tak;rozejm na pięć lat;" in rows[1] and "tak" not in rows[2]
    sv.test_export.click()
    assert sv.review.links[1].text() == texts.REVIEW_UNDO   # zaznaczenie i notatka zostają na następny raz
    assert sv.review.notes[1].field.toPlainText() == "rozejm na pięć lat"
    sv.review.links[1].click()
    assert written("bad") == [(1, True), (1, False)]


def test_a_dead_saved_key_is_said_at_the_start(win, monkeypatch, fake_keyring):  # noqa: F811
    from eu4_supporter import credentials

    class Checker:
        def __init__(self):
            self.then = {}

        def run(self, kind, key, then):
            self.then[kind] = then

    new = "sk-ant-api03-" + "Ab1_" * 23
    monkeypatch.setattr(credentials, "load_api_key", lambda: "stary")
    fake_keyring.store[("EU4 Supporter", "openai")] = "sk-proj-" + "x" * 40
    win.key_checker = checker = Checker()
    win.check_saved_keys()
    checker.then["openai"]("unknown")   # brak sieci to nie zły klucz
    assert not win.dead_keys
    checker.then["anthropic"]("rejected")
    assert win.line.current().text == texts.KEY_DEAD.format(name="Claude")
    win.open_settings(section="keys")
    sv = win.scroll.settings_view
    assert sv.keys.name.text().startswith(texts.KEY_DEAD_SHORT.format(name="Claude"))
    win._handle_key(new, "paste", "settings")
    checker.then["anthropic"]("ok")
    assert sv.key_question.isHidden()   # martwego klucza nie ma czego żałować
    assert ("save_api_key", new) in win.control.calls and not win.dead_keys
    assert win.line.get("error") is None and texts.KEY_DEAD_SHORT.format(name="Claude") not in sv.keys.name.text()


def test_a_removed_dead_key_is_no_longer_complained_about(win, fake_keyring):  # noqa: F811
    key = fake_keyring.store[("EU4 Supporter", "openai")] = "sk-proj-" + "x" * 40
    win._saved_key_checked("openai", "rejected", key)
    win.open_settings(section="keys")
    sv = win.scroll.settings_view
    assert win.line.get("error") is not None and texts.KEY_STATE_DEAD in sv.community_labels["openai"].text()
    win._delete_community_key("openai")
    assert not win.dead_keys and win.line.get("error") is None
    assert texts.KEY_STATE_DEAD not in sv.community_labels["openai"].text()
    assert texts.KEY_DEAD_SHORT.format(name="OpenAI") not in sv.keys.name.text()
    win._saved_key_checked("openai", "rejected", key)   # odpowiedź na sprawdzenie sprzed usunięcia
    assert not win.dead_keys


def test_replacing_one_dead_key_keeps_the_word_about_the_other(win, monkeypatch, fake_keyring):  # noqa: F811
    from eu4_supporter import credentials
    from eu4_supporter.ui.line import LineMessage
    monkeypatch.setattr(credentials, "load_api_key", lambda: "stary")
    openai = fake_keyring.store[("EU4 Supporter", "openai")] = "sk-proj-" + "x" * 40
    win._saved_key_checked("anthropic", "rejected", "stary")
    win._saved_key_checked("openai", "rejected", openai)
    win._handle_key("sk-ant-api03-" + "Ab1_" * 23, "paste", "settings", checked="ok")
    assert win.dead_keys == {"openai"} and win.line.get("error").text == texts.KEY_DEAD.format(name="OpenAI")
    other = LineMessage("Rdzeń nie działa")
    win.line.set("error", other)
    win._delete_community_key("openai")
    assert win.line.get("error") is other
