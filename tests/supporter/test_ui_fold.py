"""„Zwiń” zostawia sam mały pasek, „S” przywraca resztę; odpowiedź od początku; przesuwanie wszystkich okien naraz."""

from __future__ import annotations

import pytest

from PySide6.QtCore import QEvent, QPoint, QRect
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QWidget

from tests.supporter.overlay import (  # noqa: F401 - qapp i make to fixtury
    Core, answered, finish_talking, line_text, make, mouse, qapp, settle, started,
)

from eu4_supporter.contracts import (  # noqa: E402
    AnswerDelta, Progress, ProposalShown, Spoken, StatusChanged, TurnFailed, TurnFinished, TurnStarted, TurnStopped,
)
from eu4_supporter.ui import geometry, main_window, texts  # noqa: E402
from eu4_supporter.ui.line import LineMessage  # noqa: E402
from eu4_supporter.ui.scroll import CONVERSATION, SETTINGS, ScrollPage  # noqa: E402
from eu4_supporter.ui.settings import UiSettings  # noqa: E402
from eu4_supporter.ui.widgets import AutoHeightBrowser, discard  # noqa: E402

SMALL = (geometry.PILL_W, geometry.BAR_H)
NO_GAME = StatusChanged("no_game", "Uruchom EU4 przez Anvil, a potem kliknij Połącz ponownie.")
LONG = "Nadaj przywilej.\n\n" + "\n\n".join(f"Akapit {i}: " + "bardzo długie wyjaśnienie, " * 8 for i in range(6))


def size(w) -> tuple[int, int]:
    return w.ribbon.width(), w.ribbon.height()


def starts_at_top(w) -> bool:
    """Ostatnia karta zaczyna się na górze widoku (z odstępem nad pierwszą kartą albo bez niego)."""
    card = w.scroll.cards[-1]
    return card.y() > 100 and 0 <= card.y() - w.scroll.conversation.verticalScrollBar().value() <= 4


# --------------------------------------------------------------------------- jeden klik z każdego stanu

def listening(w):
    w.talk()


def stopping(w):
    started(w)
    w.stop()


def stopped(w):
    stopping(w)
    w.handle_event(TurnStopped(1, (), "Zrobione:\n\n- jedno"))


def failed(w):
    started(w)
    w.handle_event(TurnFailed(1, "Brak połączenia z internetem. Spróbuj za chwilę."))


def speaking(w):
    started(w)
    w.handle_event(Spoken(1, "Bierz doradcę."))
    w.handle_event(TurnFinished(1, "Bierz doradcę."))
    assert w.speaking


def talk_while_working(w):
    started(w)
    w.open_scroll(CONVERSATION)


STATES = {
    "start": lambda w: None,
    "słucham": listening,
    "praca": started,
    "zatrzymuję się": stopping,
    "zatrzymany": stopped,
    "błąd": failed,
    "odpowiedź": answered,
    "mówię": speaking,
    "rozmowa": lambda w: w.on_seal_clicked(),
    "rozmowa w czasie pracy": talk_while_working,
    "ustawienia": lambda w: w.open_settings(),
    "menu gry": lambda w: w.handle_event(StatusChanged("menu", "Wczytaj kampanię w EU4.")),
    "karta zgody": lambda w: answered(w, lines=("Nadać przywilej",)),
}


@pytest.mark.parametrize("state", STATES)
def test_one_click_leaves_only_the_small_bar(make, state):
    w = make()
    STATES[state](w)
    corner = w.layout.pill
    assert w.ribbon.fold.isVisible() and size(w) != SMALL
    w.ribbon.fold.click()
    settle(w)
    assert w.visible_windows() == ["ribbon"] and size(w) == SMALL
    assert (w.ribbon.x(), w.ribbon.y()) == (corner.x, corner.y)
    assert not w.ribbon.fold.isVisible()


def test_link_on_the_fix_card_does_the_same(make):
    w = make(NO_GAME)
    assert w.fix.fold_link.text() == texts.FOLD == w.ribbon.fold.text()
    w.fix.fold_link.click()
    assert w.visible_windows() == ["ribbon"] and size(w) == SMALL
    w.handle_event(StatusChanged("menu", "Wczytaj kampanię w EU4."))
    w.handle_event(NO_GAME)
    assert w.visible_windows() == ["ribbon"] and size(w) == SMALL


def test_escape_alt_f4_and_the_shortcut_fold_too(make):
    for way in (lambda w: w.scroll.field.escaped.emit(), lambda w: w.scroll.close_requested.emit(),
                lambda w: w.on_hotkey_ask()):
        w = make(voice=False)
        w.open_scroll(CONVERSATION)
        way(w)
        assert w.folded and w.visible_windows() == ["ribbon"] and size(w) == SMALL
    w = make(NO_GAME)
    w.fix.close_requested.emit()
    assert w.folded and size(w) == SMALL


def test_key_card_keeps_its_own_way_out(make):
    w = make(StatusChanged("no_key", "Wklej klucz Claude, żeby zacząć."))
    assert w.visible_windows() == ["key"] and w.key.later.text() == texts.LATER
    w._key_later()
    w.fold()
    w.on_seal_clicked()
    assert w.visible_windows() == ["key"]


# --------------------------------------------------------------------------- co rozwija, a co nie

def test_seal_brings_back_the_conversation_at_the_last_answer(make):
    w = make()
    answered(w, 1, "Pierwsze", answer=LONG)
    answered(w, 2, "Drugie", answer=LONG)
    w.fold()
    w.ribbon.seal.click()
    settle(w)
    assert w.visible_windows() == ["ribbon", "scroll"] and w.scroll.view == CONVERSATION
    assert starts_at_top(w)
    w.ribbon.seal.click()
    assert w.visible_windows() == ["ribbon"] and size(w) == SMALL


def test_seal_shows_a_folded_consent_card_before_the_conversation(make):
    w = make()
    answered(w, lines=("Nadać przywilej",))
    w.fold()
    assert w.ribbon.seal.unread                   # „Zwiń” to nie „Nie”: propozycja czeka
    assert ("decline", 1) not in w.control.calls
    w.ribbon.seal.click()
    assert w.visible_windows() == ["ribbon"] and w.ribbon.proposal.isVisible() and not w.ribbon.seal.unread
    w.ribbon.seal.click()
    assert w.scroll_open and w.ribbon.proposal.isVisible()


def test_nothing_unfolds_by_itself(make):
    w = make()
    started(w)
    w.fold()
    for event in (Progress(1, "Sprawdzam skarbiec…"), StatusChanged("menu", "Wczytaj kampanię w EU4."),
                  StatusChanged("offline", "Brak internetu."), StatusChanged("ready", "Gotowy."),
                  Spoken(1, "Bierz doradcę.")):
        w.handle_event(event)
        assert w.visible_windows() == ["ribbon"] and size(w) == SMALL and not w.ribbon.seal.unread, event
    w.handle_event(TurnFinished(1, "Bierz doradcę."))
    assert size(w) == SMALL and w.ribbon.seal.unread
    assert w.speaker.said == ["Bierz doradcę."]   # głos i tak czyta


def test_error_while_folded_leaves_a_mark_too(make):
    w = make()
    started(w)
    w.fold()
    w.handle_event(TurnFailed(1, "Brak internetu."))
    assert size(w) == SMALL and w.ribbon.seal.unread


def test_answer_read_before_folding_leaves_no_mark(make):
    w = make()
    answered(w)
    w.fold()
    w._collapse_line()                            # zegar linii tyka dalej
    assert not w.ribbon.seal.unread


def test_new_proposal_unfolds_because_it_asks_something(make):
    w = make()
    started(w)
    w.fold()
    w.handle_event(ProposalShown(1, ("Nadać przywilej",)))
    w.handle_event(TurnFinished(1, "Nadam przywilej."))
    assert w.ribbon.proposal.isVisible() and size(w)[0] == geometry.WIDTH


def test_microphone_unfolds_the_bar(make):
    w = make(NO_GAME)
    w.fold()
    w.ribbon.ask.click()
    assert size(w)[0] == geometry.WIDTH and line_text(w) == texts.LISTENING
    assert not w.fix.isVisible()                  # zwinięta karta nie wraca przy okazji


# --------------------------------------------------------------------------- samo się zmniejsza

@pytest.mark.parametrize("state, seconds, mark", [
    ("start", 8, False), ("menu gry", 8, False), ("odpowiedź", 30, True), ("błąd", 30, True), ("zatrzymany", 30, True),
])
def test_line_shrinks_by_itself(make, state, seconds, mark):
    w = make()
    STATES[state](w)
    assert w.collapse_timer.interval() == seconds * 1000 and w.collapse_timer.isActive()
    w._collapse_line()
    assert size(w) == SMALL and w.ribbon.seal.unread is mark


def test_expired_message_does_not_open_the_small_bar_again(make):
    w = make()
    w.line.set("confirm", LineMessage("Klucz zapisany ✓"), timeout_ms=60)
    w._collapse_line()
    assert size(w) == SMALL
    settle(w, 100)
    assert w.line.current_slot() == "recent" and size(w) == SMALL
    w.line.set("confirm", LineMessage("Coś nowego"))
    assert size(w) != SMALL


def test_line_waits_for_the_player(make, monkeypatch):
    w = make()
    answered(w)
    monkeypatch.setattr(w.ribbon, "underMouse", lambda: True)
    w.collapse_timer.stop()
    w._collapse_line()
    assert size(w) != SMALL and w.collapse_timer.isActive()
    monkeypatch.undo()
    for state in ("praca", "słucham", "karta zgody", "zatrzymuję się"):
        w = make()
        STATES[state](w)
        w._collapse_line()
        assert size(w) != SMALL, state


# --------------------------------------------------------------------------- miejsce przycisku

@pytest.mark.parametrize("place", [(0.95, 0.9), (0.02, 0.9), (0.6, 0.0)])
def test_second_click_on_the_microphone_never_hits_fold(make, place):
    w = make()
    w.ui_settings.bar_position = place
    w.fold()

    def on_screen(button) -> QRect:
        return QRect(button.mapToGlobal(QPoint(0, 0)), button.size())
    small = on_screen(w.ribbon.ask)
    assert small.width() == 127
    w.ribbon.ask.click()
    settle(w)
    assert on_screen(w.ribbon.ask).contains(small) and on_screen(w.ribbon.ask).width() == 219
    fold = on_screen(w.ribbon.fold)
    assert not fold.intersects(small) and fold.width() == 60
    right = w.layout.pill.x > w.layout.x
    assert (fold.x() < on_screen(w.ribbon.seal).x()) is right


# --------------------------------------------------------------------------- odpowiedź nad paskiem i od początku

def test_answer_is_readable_without_opening_anything(make):
    w = make()
    answered(w, said="x" * 40 + " " + "Powiedziane zdanie. " * 8)
    row = w.ribbon.heard
    assert row.isVisible() and row.label.text().endswith("Powiedziane zdanie. ") and not row.link.isVisible()
    assert row.label.height() >= row.label.heightForWidth(row.label.width())     # nic nie ucięte
    assert line_text(w) == "Cała odpowiedź ›"
    mouse(row, QEvent.Type.MouseButtonPress, row.mapToGlobal(QPoint(20, 10)))
    mouse(row, QEvent.Type.MouseButtonRelease, row.mapToGlobal(QPoint(20, 10)), pressed=False)
    assert w.scroll_open and not row.isVisible()


def test_stopped_changes_say_what_was_done_on_the_bar_and_in_the_card(make):
    w = make()
    started(w)
    w.stop()
    w.handle_event(TurnStopped(1, (), "Zrobione:\n\n- jedno\n\nTego nie zacząłem:\n\n- drugie"))
    assert w.ribbon.heard.label.text() == "Zrobione:\n- jedno\nTego nie zacząłem:\n- drugie"
    assert line_text(w) == texts.STOPPED
    card = w.scroll.cards[-1]
    assert card.verdict == "Zrobione:" and "drugie" in card.body.toPlainText()
    w = make()
    stopping(w)
    w.handle_event(TurnStopped(1))
    assert w.line.current_slot() == "confirm" and not w.ribbon.heard.isVisible()


def test_streamed_answer_stays_at_its_start_until_the_player_scrolls(make):
    w = make()
    answered(w, 1, "Pierwsze", answer=LONG)
    w.open_scroll(CONVERSATION)
    started(w, 2, "Drugie")
    card, bar = w.scroll.cards[-1], w.scroll.conversation.verticalScrollBar()
    for at in range(0, len(LONG), 200):
        w.handle_event(AnswerDelta(2, LONG[at:at + 200]))
        card._render_answer()
        settle(w)
    w.handle_event(TurnFinished(2, LONG))
    settle(w, 20)
    assert starts_at_top(w)
    w.scroll.smaller.click()                      # w dopasowanym oknie nie ma czego przewijać
    settle(w, 20)
    bar.setValue(card.y() + 90)                   # gracz czyta dalej
    card.set_suggestions(["<div>Google</div>"])
    settle(w, 20)
    assert bar.value() == card.y() + 90


def test_blocks_have_air_between_them(qapp):
    browser = AutoHeightBrowser()
    browser.set_markdown("Akapit\n\n- raz\n- dwa\n\nKoniec")
    block, margins = browser.document().begin(), []
    while block.isValid():
        margins.append((block.blockFormat().topMargin(), block.blockFormat().bottomMargin()))
        block = block.next()
    assert margins == [(0, 8), (0, 8), (0, 8), (0, 0)]


def test_card_removed_from_the_conversation_does_not_break_scrolling(make):
    w = make()
    started(w)
    w.open_scroll(CONVERSATION)
    w.submit("Do usunięcia")
    w.scroll.cards[-1].meta_link.click()
    settle(w, 20)
    w.handle_event(TurnFinished(1, LONG))
    settle(w, 20)
    assert len(w.scroll.cards) == 1


def test_page_forgets_a_widget_that_no_longer_exists(qapp):
    page = ScrollPage(QWidget())
    gone = QWidget(page.inner)
    page.show_from(gone)
    QTest.qWait(10)
    discard(gone)
    QTest.qWait(10)
    page._hold()                                  # bez RuntimeError „C++ object already deleted”
    assert page._first is None


# --------------------------------------------------------------------------- przesuwanie

@pytest.mark.parametrize("handle", ["seal", "header", "title", "fold"])
def test_open_conversation_moves_as_one_piece(make, tmp_path, handle):
    w = make()
    answered(w)
    w.open_scroll(CONVERSATION)
    settle(w)
    widget = {"seal": w.ribbon.seal, "fold": w.ribbon.fold, "header": w.scroll.header, "title": w.scroll.title}[handle]
    bar, talk = w.ribbon.pos(), w.scroll.pos()
    grab = widget.mapToGlobal(widget.rect().center())
    mouse(widget, QEvent.Type.MouseButtonPress, grab)
    for step in (QPoint(-30, -10), QPoint(-400, -200), QPoint(-900, -700)):
        mouse(widget, QEvent.Type.MouseMove, grab + step)
        w.handle_event(StatusChanged("menu", "Wczytaj kampanię w EU4."))     # w trakcie nic nie skacze
        w._place()
        assert (w.ribbon.pos(), w.scroll.pos()) == (bar + step, talk + step)
    assert w.ui_settings.bar_position is None
    mouse(widget, QEvent.Type.MouseButtonRelease, grab + QPoint(-900, -700), pressed=False)
    assert w.scroll_open and w.ui_settings.bar_position is not None
    assert UiSettings.load().bar_position == pytest.approx(w.ui_settings.bar_position, abs=1e-3)
    screen = QRect(0, 0, 1920, 1080)
    assert screen.contains(w.ribbon.geometry()) and screen.contains(w.scroll.geometry())
    assert not w.ribbon.geometry().intersects(w.scroll.geometry())


def test_drag_broken_by_hiding_the_window_does_not_freeze_the_bar(make):
    w = make()
    grab = w.ribbon.seal.mapToGlobal(QPoint(20, 20))
    mouse(w.ribbon.seal, QEvent.Type.MouseButtonPress, grab)
    mouse(w.ribbon.seal, QEvent.Type.MouseMove, grab + QPoint(-200, -100))
    w.hide_overlay()                              # gra zminimalizowana, puszczenie przycisku już nie przyjdzie
    w.show_overlay()
    assert w.drag_from == {}
    w.fold()
    assert size(w) == SMALL


# --------------------------------------------------------------------------- ustawienia rozwijają potrzebny wiersz

def test_paste_new_key_on_a_failed_turn_takes_the_clipboard_at_once(make, qapp):
    key = "sk-ant-api03-" + "Ab1_" * 20
    w = make()
    started(w)
    w.handle_event(TurnFailed(1, "Klucz Claude nie działa. Wklej nowy klucz."))
    qapp.clipboard().setText(key + "\n")
    w.scroll.cards[-1].error_button.click()
    qapp.clipboard().clear()
    sv = w.scroll.settings_view
    assert w.scroll.view == SETTINGS and not sv.keys.body.isHidden()
    assert ("save_api_key", key) in w.control.calls and sv.key_result.text() == texts.MAIN_KEY_SAVED_MSG


def test_rows_unfold_and_missing_key_is_unfolded_from_the_start(make):
    w = make(StatusChanged("no_key", "Wklej klucz Claude, żeby zacząć."))
    w._key_later()
    w.open_settings()
    sv = w.scroll.settings_view
    assert sv.keys.name.text() == "Brak głównego klucza ▾" and not sv.keys.body.isHidden()
    w = make()
    w.open_settings()
    sv = w.scroll.settings_view
    assert sv.keys.name.text() == "Klucze: brakuje OpenAI ›" and sv.keys.body.isHidden()
    assert sv.quick.name.text() == "Przyciski w rozmowie: 3 ›" and sv.quick.body.isHidden()
    sv.quick.name.click()
    assert sv.quick.name.text() == "Przyciski w rozmowie: 3 ▾" and not sv.quick.body.isHidden()
    w._remove_quick("Co teraz?")
    assert sv.quick.name.text() == "Przyciski w rozmowie: 2 ▾"
    assert sv.open_talks.isHidden()
    sv.save_talks.setChecked(True)
    assert not sv.open_talks.isHidden() and not sv.export_talks.isHidden()


def test_settings_fit_without_scrolling_at_first(make):
    w = make()
    w.open_settings()
    settle(w)
    assert w.scroll.desired_height() <= geometry.SCROLL_MAX


def test_talk_started_before_folding_goes_on(make):
    w = make()
    w.talk()
    w.fold()
    assert w.voice_state == "listening" and w.ribbon.ask.listening
    finish_talking(w, "Kogo na rywala?")
    assert w.control.sent() == [("ask", "Kogo na rywala?")] and size(w) == SMALL
    w.handle_event(TurnStarted(1, "Kogo na rywala?"))
    assert size(w) == SMALL and main_window.theme.WORKING == w.ribbon.seal.ring
    assert isinstance(w.control, Core)
