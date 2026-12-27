"""Pytanie głosem: nagranie, zamiana mowy na tekst i klawisz F8 w nakładce (bez mikrofonu i bez sieci)."""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import sys
import threading
import time
import wave
from array import array

import httpx2 as httpx
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

if QApplication.instance() is None:   # testy bez okien na ekranie
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["SUPPORTER_NO_WEBENGINE"] = "1"
if sys.platform == "win32":
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

from eu4_supporter import speech as speech_api, voice  # noqa: E402
from eu4_supporter.contracts import Progress, Spoken, StatusChanged, TurnFinished, TurnStarted  # noqa: E402
from eu4_supporter.ui import geometry, main_window, texts, theme, win32  # noqa: E402
from eu4_supporter.ui.main_window import HOTKEY_VOICE, MainWindow  # noqa: E402
from eu4_supporter.ui.scroll import SETTINGS  # noqa: E402
from eu4_supporter.ui.settings import UiSettings  # noqa: E402
from eu4_supporter.ui.speech import Speaker  # noqa: E402
from eu4_supporter.ui.voice import VoiceInput  # noqa: E402

KEY = "sk-proj-" + "a1B2" * 10


def speech(seconds: float = 1.0, peak: int = 8000) -> bytes:
    return array("h", [peak, -peak] * int(seconds * voice.SAMPLE_RATE / 2)).tobytes()


# --------------------------------------------------------------------------- zamiana mowy na tekst

def answer(status: int = 200, **payload):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        request.read()
        seen.append(request)
        return httpx.Response(status, json=payload)
    return httpx.MockTransport(handler), seen


def test_sends_polish_wav_with_game_words():
    transport, seen = answer(text=" Kogo wybrać:\ncommandant czy army reformer? ")
    assert voice.transcribe(speech(), KEY, transport=transport) == "Kogo wybrać: commandant czy army reformer?"
    request = seen[0]
    assert str(request.url) == voice.API_URL and request.headers["authorization"] == f"Bearer {KEY}"
    body = request.content
    for field, value in (("model", "gpt-transcribe"), ("languages[]", "pl"), ("keywords[]", "commandant"),
                         ("keywords[]", "Zakon Krzyżacki")):
        assert f'name="{field}"\r\n\r\n{value}\r\n'.encode() in body
    start = body.index(b"RIFF")
    with wave.open(io.BytesIO(body[start:start + 44 + len(speech())])) as sent:
        assert (sent.getnchannels(), sent.getsampwidth(), sent.getframerate()) == (1, 2, voice.SAMPLE_RATE)
        assert sent.readframes(sent.getnframes()) == speech()


def test_keywords_are_accepted_by_the_api():
    """Jedno słowo ze znakiem < > albo nową linią i OpenAI odrzuca całe zapytanie."""
    assert len(set(voice.KEYWORDS)) == len(voice.KEYWORDS)
    assert not [word for word in voice.KEYWORDS if not word.strip() or set(word) & set("<>\r\n")]


@pytest.mark.parametrize("pcm, message", [
    (b"", voice.TOO_SHORT),
    (speech(0.2), voice.TOO_SHORT),
    (speech(2, peak=40), voice.TOO_QUIET),
    (bytes(2 * voice.BYTES_PER_SECOND), voice.TOO_QUIET),
])
def test_nothing_worth_sending_is_not_sent(pcm, message):
    transport, seen = answer(text="Dziękuję za oglądanie.")
    with pytest.raises(voice.VoiceError) as error:
        voice.transcribe(pcm, KEY, transport=transport)
    assert error.value.message_pl == message and seen == []


@pytest.mark.parametrize("status, payload, message", [
    (401, {"error": {"code": "expired_secret_key", "message": "Your API key has expired."}}, voice.BAD_KEY),
    (401, {"error": {"code": "invalid_api_key", "message": f"Incorrect API key provided: {KEY}"}}, voice.BAD_KEY),
    (429, {"error": {"code": "insufficient_quota", "message": "quota"}}, voice.NO_CREDIT),
    (429, {"error": {"code": "rate_limit_exceeded", "message": "slow down"}}, voice.TOO_MANY),
    (500, {"error": {"message": "server"}}, voice.FAILED),
    (400, {"error": "zły kształt"}, voice.FAILED),
    (200, {"text": "  "}, voice.NOTHING_SAID),
    (200, {"inne": 1}, voice.FAILED),
])
def test_failure_is_one_line_and_never_shows_the_key(status, payload, message, caplog):
    caplog.set_level(logging.DEBUG)
    transport, _ = answer(status, **payload)
    with pytest.raises(voice.VoiceError) as error:
        voice.transcribe(speech(), KEY, transport=transport)
    assert error.value.message_pl == message
    assert KEY not in str(error.value) and KEY not in caplog.text


def test_no_network():
    def down(request):
        raise httpx.ConnectError("brak sieci")
    with pytest.raises(voice.VoiceError) as error:
        voice.transcribe(speech(), KEY, transport=httpx.MockTransport(down))
    assert error.value.message_pl == voice.NO_NETWORK


# --------------------------------------------------------------------------- nakładka

class Microphone(VoiceInput):
    """Prawdziwy ``VoiceInput`` bez sterownika dźwięku: nagranie podaje test przez ``feed``."""

    def __init__(self, text="Kogo na rywala?", key: str | None = KEY):
        self.stored_key = key
        self.sent: list[bytes] = []
        self.result = text
        super().__init__(key=lambda: self.stored_key, transcribe=self._fake)

    def _fake(self, pcm: bytes, key: str) -> str:
        assert threading.current_thread() is not threading.main_thread()   # okna nie zamarzają
        voice.check_recording(pcm)
        self.sent.append(pcm)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def _open(self) -> None:
        pass


class Core:
    def __init__(self) -> None:
        self.asked: list[str] = []

    def ask(self, text):
        self.asked.append(text)

    def __getattr__(self, name):
        return lambda *a: None


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.STYLESHEET)
    return app


@pytest.fixture
def held(monkeypatch):
    state = {"down": True}
    monkeypatch.setattr(win32, "key_down", lambda key: state["down"])
    return state


@pytest.fixture
def make(qapp, held, tmp_path):
    made = []

    def build(mic: Microphone, status: str = "ready", speaker: Speaker | None = None) -> MainWindow:
        w = MainWindow(Core(), tray=False, track_game=False, voice=mic, speaker=speaker,
                       ui_settings_path=tmp_path / "ui.json")
        w.game_client = (0, 0, 1920, 1080)
        w.start()
        w.handle_event(StatusChanged(status, "Gotowy."))
        made.append(w)
        return w
    yield build
    for w in made:
        w.shutdown()
        for window in w.windows().values():
            window.deleteLater()
        w.deleteLater()
    QCoreApplication.processEvents()


def line(w: MainWindow) -> str:
    return w.line.current().text


def wait_for(condition, seconds: float = 3.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        QTest.qWait(10)
    assert condition()


def silence(seconds: float) -> bytes:
    return speech(seconds, peak=20)


def say(w: MainWindow, held: dict, pcm: bytes) -> None:
    """Klik, mówienie i cisza na końcu: tyle robi gracz."""
    w.ribbon.ask.click()
    w.voice.feed(pcm)
    w.voice.feed(silence(voice.END_SILENCE + 0.2))
    if w.voice_state == "listening":     # nie było słychać mowy, więc kończy gracz
        w.ribbon.ask.click()
    wait_for(lambda: not w.voice_state)


def test_one_click_speak_and_the_question_goes(make, held):
    mic = Microphone()
    w = make(mic)
    w.ribbon.ask.click()
    assert line(w) == texts.LISTENING and w.ribbon.ask.listening
    assert not w.scroll_open                     # rozmowa nie zasłania gry
    mic.feed(speech())
    mic.feed(silence(1.0))                       # krótka pauza w środku pytania
    mic.feed(speech())
    assert w.voice_state == "listening"
    mic.feed(silence(voice.END_SILENCE + 0.2))   # skończył: nic więcej nie klika
    assert w.voice_state == "writing" and not w.ribbon.ask.listening
    wait_for(lambda: not w.voice_state)
    assert len(mic.sent) == 1 and w.control.asked == ["Kogo na rywala?"]
    assert w.ribbon.heard.label.text() == "„Kogo na rywala?”" and w.ribbon.heard.isVisible()


LONG = ("Mam trzech doradców do wyboru, jeden daje dyscyplinę, drugi morale, a trzeci tańszych najemników, i za "
        "chwilę zaczynam wojnę z sąsiadem, który ma trochę większą armię, więc którego z nich powinienem wziąć?")


def test_the_whole_dictated_question_stays_until_the_answer(make, held):
    """Zgłoszone z gry: z pytania zostawało „Myślę…” i nie było widać, co Supporter zrozumiał."""
    w = make(Microphone(LONG))
    say(w, held, speech())
    heard, bottom = w.ribbon.heard, w.ribbon.geometry().bottom()
    w.handle_event(TurnStarted(1, LONG))
    w.handle_event(Progress(1, "Myślę…"))
    QTest.qWait(30)
    assert heard.isVisible() and heard.label.text() == f"„{LONG}”"
    assert heard.label.height() >= heard.label.heightForWidth(heard.label.width())     # nic nie ucięte
    assert line(w) == "Myślę…" and w.ribbon.line.stop.isVisible()
    assert w.ribbon.height() == heard.height() + 32 + 52
    w._collapse_line()
    assert heard.isVisible()
    w.open_scroll("conversation")
    assert not heard.isVisible()                 # tam pytanie jest w dymku
    w.close_scroll()
    assert heard.isVisible()
    w.handle_event(TurnFinished(1, "**commandant**", ()))
    QTest.qWait(30)
    assert heard.label.text() == "commandant" and not heard.link.isVisible()     # w tym samym miejscu odpowiedź
    assert w.ribbon.height() == heard.height() + 32 + 52 and w.ribbon.geometry().bottom() == bottom


def test_misheard_question_goes_back_to_the_field(make, held):
    w = make(Microphone("Kogo na rybę?"))
    stopped = []
    w.control.stop = lambda: stopped.append(1)
    say(w, held, speech())
    w.ribbon.heard.link.click()                  # „Popraw”
    assert not w.ribbon.heard.isVisible()
    assert stopped and w.scroll_open and w.scroll.field.toPlainText() == "Kogo na rybę?"


def test_misheard_question_from_the_queue_does_not_stop_the_current_one(make, held):
    w = make(Microphone("Kogo na rybę?"))
    stopped = []
    w.control.stop = lambda: stopped.append(1)
    w.submit("Co wybrać?")
    say(w, held, speech())
    assert len(w.queue) == 1
    w.ribbon.heard.link.click()
    assert not stopped and w.queue == [] and w.busy


def test_cancel_drops_the_recording(make, held):
    mic = Microphone()
    w = make(mic)
    w.ribbon.ask.click()
    mic.feed(speech())
    w._on_line_link()                            # „Anuluj”
    QTest.qWait(60)
    assert w.voice_state == "" and mic.sent == [] and w.control.asked == [] and not w.ribbon.ask.listening


def test_holding_f8_ends_with_release_and_ignores_pauses(make, held, monkeypatch):
    monkeypatch.setattr(main_window, "HOLD_S", 0.05)
    mic = Microphone()
    w = make(mic)
    w._on_hotkey(HOTKEY_VOICE)
    mic.feed(speech())
    mic.feed(silence(4))
    QTest.qWait(150)
    assert w.voice_state == "listening" and line(w) == texts.LISTENING_HOLD
    held["down"] = False
    wait_for(lambda: not w.voice_state)
    assert w.control.asked == ["Kogo na rywala?"]


def test_f8_tap_works_like_a_click(make, held):
    held["down"] = False
    mic = Microphone()
    w = make(mic)
    w._on_hotkey(HOTKEY_VOICE)
    QTest.qWait(80)
    assert w.voice_state == "listening"          # puszczony od razu, a dalej słucham
    mic.feed(speech())
    mic.feed(silence(voice.END_SILENCE + 0.2))
    wait_for(lambda: not w.voice_state)
    assert w.control.asked == ["Kogo na rywala?"]


def test_ctrl_shift_a_talks_and_seal_opens_writing(make, held):
    w = make(Microphone())
    w._on_hotkey(main_window.HOTKEY_ASK)
    assert w.voice_state == "listening"
    w.voice_cancel()
    w.ribbon.seal.click()
    assert w.scroll_open and w.voice_state == ""
    w.scroll.field.setPlainText("Piszę zamiast mówić")
    w.ribbon.ask.click()                         # tekst w polu: złoty przycisk go wysyła
    assert w.control.asked == ["Piszę zamiast mówić"] and w.voice_state == ""
    w.ribbon.seal.click()
    assert not w.scroll_open


def test_started_draft_is_not_sent_for_the_player(make, held):
    w = make(Microphone("Mam mało dukatów."))
    w.scroll.field.setPlainText("Kogo na rywala? ")
    say(w, held, speech())
    assert w.scroll.field.toPlainText() == "Kogo na rywala? Mam mało dukatów."
    assert w.scroll.field.textCursor().atEnd() and w.control.asked == []


def test_question_heard_with_full_queue_is_not_lost(make, held):
    w = make(Microphone())
    for i in range(main_window.MAX_QUEUE + 1):
        w.submit(f"Pytanie {i}")
    say(w, held, speech())
    assert w.scroll.field.toPlainText() == "Kogo na rywala?" and w.scroll.hint.text() == texts.QUEUE_FULL


@pytest.mark.parametrize("pcm, result, message", [
    (speech(1, peak=0), "x", voice.TOO_QUIET),
    (speech(), voice.VoiceError(voice.NO_NETWORK), voice.NO_NETWORK),
    (speech(), RuntimeError("coś pękło"), voice.FAILED),
])
def test_failed_recording_says_what_to_do_and_keeps_the_draft(make, held, pcm, result, message):
    w = make(Microphone(result))
    w.scroll.field.setPlainText("Zaczęte pytanie")
    say(w, held, pcm)
    assert line(w) == message
    assert w.scroll.field.toPlainText() == "Zaczęte pytanie" and w.control.asked == []


def test_bad_openai_key_leads_to_the_place_where_it_is_pasted(make, held):
    w = make(Microphone(voice.VoiceError(voice.BAD_KEY)))
    say(w, held, speech())
    assert line(w) == voice.BAD_KEY
    w._on_line_clicked()
    assert w.scroll.view == SETTINGS


def test_microphone_that_gives_no_sound_is_not_called_a_short_press(make, held, monkeypatch):
    monkeypatch.setattr(voice, "MIN_SECONDS", 0.05)
    w = make(Microphone())
    w.talk()
    QTest.qWait(120)
    w.talk()
    wait_for(lambda: not w.voice_state)
    assert line(w) == voice.TOO_QUIET


def test_driver_failure_does_not_block_the_button(make, held, monkeypatch):
    mic = Microphone()
    w = make(mic)

    def broken():
        raise RuntimeError("sterownik")
    monkeypatch.setattr(mic, "_open", broken)
    w.talk()
    w.talk()
    wait_for(lambda: not w.voice_state)
    assert w.line.get("voice") is None


def test_long_recording_ends_by_itself(make, held, monkeypatch):
    monkeypatch.setattr(voice, "MAX_SECONDS", 1.0)
    mic = Microphone()
    w = make(mic)
    w.talk()
    mic.feed(speech(3))
    wait_for(lambda: not w.voice_state)
    assert [len(pcm) for pcm in mic.sent] == [voice.BYTES_PER_SECOND]


def test_line_shows_listening_even_when_supporter_is_working(make, held):
    w = make(Microphone())
    w.submit("Co wybrać?")
    w.talk()
    assert line(w) == texts.LISTENING


def test_without_openai_key_voice_is_not_mentioned(make, held):
    mic = Microphone(key=None)
    w = make(mic)
    sv = w.scroll.settings_view
    assert w.ribbon.ask._hint == texts.ASK_HINT and not w.ribbon.ask._microphone
    assert w.scroll.field.placeholderText() == texts.INPUT_PLACEHOLDER and sv.read_aloud.isHidden()
    w.ribbon.ask.click()
    assert w.voice_state == "" and w.scroll_open  # bez głosu przycisk otwiera pisanie, jak dawniej
    # klucz wklejony w Ustawieniach działa bez ponownego uruchamiania
    mic.stored_key = KEY
    w._refresh_key_status()
    assert w.ribbon.ask._hint == texts.ASK_HINT_VOICE and w.ribbon.ask._microphone
    assert w.scroll.field.placeholderText() == texts.INPUT_PLACEHOLDER_VOICE and not sv.read_aloud.isHidden()


def test_without_claude_key_voice_shows_the_key_card(make, held):
    w = make(Microphone(), status="no_key")
    w.talk()
    assert w.voice_state == "" and "key" in w.visible_windows()


def test_answer_after_shutdown_is_dropped(make, held):
    mic = Microphone()
    w = make(mic)
    w.talk()
    mic.feed(speech())
    w.talk()
    w.shutdown()
    QTest.qWait(80)
    assert w.control is None and w.scroll.cards == []


# --------------------------------------------------------------------------- koniec pytania z ciszy

def verdict(*parts: bytes) -> str:
    listener = voice.Listener()
    for part in parts:
        for i in range(0, len(part), 1234 * 2):   # sterownik oddaje dźwięk w dowolnych kawałkach
            listener.feed(part[i:i + 1234 * 2])
    return listener.verdict()


def test_listener_waits_for_the_end_of_the_question():
    assert verdict(speech(1)) == ""                                      # mówi od pierwszej chwili
    assert verdict(speech(1), silence(1.0)) == ""
    assert verdict(speech(1), silence(1.0), speech(0.5)) == ""
    assert verdict(speech(1), silence(1.7)) == "done"
    assert verdict(silence(2), speech(1), silence(1.7)) == "done"
    assert verdict(silence(3)) == "" and verdict(silence(7.2)) == "nothing"
    assert verdict(silence(2), speech(0.06), silence(3)) == ""           # klik myszy to nie mowa


def test_listener_hears_speech_over_game_music():
    music = speech(1, peak=600)
    assert verdict(music, speech(1), music, music) == "done"
    assert verdict(*[music] * 8) == "nothing"


# --------------------------------------------------------------------------- odpowiedź na głos

class Loudspeaker(Speaker):
    """Prawdziwy ``Speaker`` bez sieci i karty dźwiękowej."""

    def __init__(self) -> None:
        super().__init__(key=lambda: KEY)
        self.said: list[str] = []
        self.prepared = 0

    def prepare(self) -> None:
        self.prepared += 1

    def _connect(self) -> None:
        self.said.append(self._text)

    def _open(self) -> None:
        pass

    def _play(self) -> None:
        pass


def sound(seconds: float = 0.5) -> str:
    pcm = base64.b64encode(bytes(int(seconds * speech_api.BYTES_PER_SECOND))).decode()
    return json.dumps({"type": "response.output_audio.delta", "delta": pcm})


def answering(make, status: str = "ready"):
    speaker = Loudspeaker()
    w = make(Microphone(), status, speaker)
    w.submit("Kogo wziąć?")
    w.handle_event(TurnStarted(1, "Kogo wziąć?"))
    return w, speaker


def test_chosen_words_are_spoken_while_the_answer_is_still_coming(make):
    w, speaker = answering(make)
    assert speaker.prepared == 1                  # łączy się, gdy model dopiero myśli
    w.handle_event(Spoken(1, "Bierz commandanta."))
    assert speaker.said == ["Bierz commandanta."]
    speaker._receive(sound())
    assert line(w) == texts.SPEAKING and w.ribbon.line.link.text() == texts.HUSH     # ucisza się też w trakcie pracy
    w.handle_event(TurnFinished(1, "**commandant**\n\n- powód"))
    assert line(w) == texts.WHOLE_ANSWER and w.ribbon.heard.label.text() == "Bierz commandanta."
    assert w.ribbon.line.link.text() == texts.HUSH
    w._on_line_link()
    assert not speaker.speaking and line(w) == texts.WHOLE_ANSWER         # ucisza głos, odpowiedź zostaje
    assert w.ribbon.heard.label.text() == "Bierz commandanta."


def test_connection_is_ready_before_the_first_word():
    sent = []

    class Socket:
        def sendTextMessage(self, message):  # noqa: N802
            sent.append(json.loads(message)["response"]["input"][0]["content"][0]["text"])

        def __getattr__(self, name):
            return lambda *a: None

    class Prepared(Loudspeaker):
        prepare = Speaker.prepare

        def _connect(self):
            self._socket = Socket()

    speaker = Prepared()
    speaker.prepare()
    speaker._on_connected()
    assert sent == [] and not speaker.speaking
    speaker.say("Pierwsze.")
    assert sent == ["Pierwsze."]
    speaker.stop()
    speaker.prepare()
    speaker.say("Drugie.")                       # jeszcze się łączy: tekst idzie po połączeniu
    assert sent == ["Pierwsze."]
    speaker._on_connected()
    assert sent == ["Pierwsze.", "Drugie."]
    speaker.stop()
    failures = []
    speaker.failed.connect(failures.append)
    speaker.prepare()
    speaker._fail("rozłączone")                  # zerwane na zapas: gracz nic nie widzi
    assert failures == [] and speaker._socket is None


def test_talking_again_or_stopping_hushes_supporter(make, held):
    w, speaker = answering(make)
    w.handle_event(Spoken(1, "Bierz commandanta."))
    w.talk()
    assert not speaker.speaking and w.voice_state == "listening"
    w.handle_event(Spoken(1, "Drugi raz."))                               # nie mówię, gdy mówi gracz
    assert speaker.said == ["Bierz commandanta."]
    w.voice_cancel()
    w.handle_event(Spoken(1, "Trzeci."))
    assert speaker.speaking
    w.stop()
    assert not speaker.speaking


def test_reading_aloud_can_be_turned_off_and_is_remembered(make, tmp_path):
    w, speaker = answering(make)
    w.scroll.settings_view.read_aloud.setChecked(False)
    w.handle_event(Spoken(1, "Bierz commandanta."))
    assert speaker.said == []
    w.handle_event(TurnFinished(1, "**commandant**"))
    assert w.ribbon.heard.label.text() == "Bierz commandanta."   # nie czyta, ale pokazuje te same słowa
    assert UiSettings.load(w.ui_settings_path).read_aloud is False


@pytest.mark.parametrize("message, shown", [
    ({"type": "error", "error": {"code": "invalid_api_key"}}, voice.BAD_KEY),
    ({"type": "error", "error": {"type": "server_error"}}, texts.SPEECH_FAILED),
    ({"type": "response.done", "response": {"status": "failed"}}, texts.SPEECH_FAILED),
    ({"type": "response.done", "response": {"status": "completed"}}, texts.SPEECH_FAILED),   # ani jednego dźwięku
    ({"inne": 1}, texts.SPEECH_FAILED),
])
def test_failed_speech_leaves_the_written_answer(make, message, shown):
    w, speaker = answering(make)
    w.handle_event(Spoken(1, "Bierz commandanta."))
    speaker._receive(json.dumps(message))
    assert not speaker.speaking
    w.handle_event(TurnFinished(1, "commandant"))
    assert w.line.get("confirm").text == shown and w.scroll.cards[-1].answer == "commandant"


def test_speech_request_reads_exactly_the_given_text():
    sent = json.loads(speech_api.request("Kogo na rywala?"))["response"]
    assert sent["conversation"] == "none" and sent["output_modalities"] == ["audio"]
    assert sent["input"][0]["content"] == [{"type": "input_text", "text": "Kogo na rywala?"}]
    assert sent["audio"]["output"]["format"] == {"type": "audio/pcm", "rate": 24_000}


# --------------------------------------------------------------------------- mały, przesuwalny pasek

def drag(widget, dx: int, dy: int) -> None:
    start = widget.mapToGlobal(widget.rect().center())

    def send(kind, at, buttons):
        event = QMouseEvent(kind, QPointF(widget.mapFromGlobal(at)), QPointF(at), Qt.MouseButton.LeftButton, buttons,
                            Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(widget, event)
    send(QEvent.Type.MouseButtonPress, start, Qt.MouseButton.LeftButton)
    for part in (0.3, 1.0):
        send(QEvent.Type.MouseMove, start + QPoint(int(dx * part), int(dy * part)), Qt.MouseButton.LeftButton)
    send(QEvent.Type.MouseButtonRelease, start + QPoint(dx, dy), Qt.MouseButton.NoButton)


def test_idle_bar_is_small_and_the_answer_leaves_a_mark(make):
    w = make(Microphone())
    w._collapse_line()
    assert (w.ribbon.width(), w.ribbon.height()) == (geometry.PILL_W, geometry.BAR_H)
    w.submit("Kogo wziąć?")
    w.handle_event(TurnStarted(1, "Kogo wziąć?"))
    assert w.ribbon.width() == geometry.WIDTH
    w.handle_event(TurnFinished(1, "commandant"))
    w._collapse_line()
    assert w.ribbon.width() == geometry.PILL_W and w.ribbon.seal.unread
    w.ribbon.seal.click()
    assert w.scroll_open and not w.ribbon.seal.unread


@pytest.mark.parametrize("part", ["seal", "ask"])
def test_bar_follows_the_mouse_and_dragging_is_not_a_click(make, part):
    w = make(Microphone())
    w._collapse_line()
    before = w.ribbon.geometry()
    drag(getattr(w.ribbon, part), -400, -300)
    after = w.ribbon.geometry()
    assert abs(after.x() - before.x() + 400) <= 1 and abs(after.y() - before.y() + 300) <= 1
    assert not w.scroll_open and w.voice_state == ""
    saved = UiSettings.load(w.ui_settings_path)
    assert saved.bar_position == pytest.approx(w.ui_settings.bar_position, abs=1e-3) and saved.bar_screen == ""
    getattr(w.ribbon, part).click()              # po przeciągnięciu przycisk dalej działa
    assert w.scroll_open or w.voice_state == "listening"


def test_shaky_click_is_still_a_click(make):
    w = make(Microphone())
    drag(w.ribbon.seal, 2, 1)
    assert w.scroll_open and w.ui_settings.bar_position is None


def test_bar_from_an_unplugged_monitor_comes_back(make):
    w = make(Microphone())
    w.ui_settings.bar_position, w.ui_settings.bar_screen = (1.0, 1.0), "Nie ma mnie"
    w._place()
    assert QRect(0, 0, 1920, 1080).contains(w.ribbon.geometry())


# --------------------------------------------------------------------------- klawisz

class Hotkeys:
    available = True

    def __init__(self, taken=()):
        self.taken, self.on = taken, {}

    def is_registered(self, hotkey_id):
        return hotkey_id in self.on

    def register(self, hotkey_id, key, *, bare=False):
        if key in self.taken:
            return False
        self.on[hotkey_id] = (key, bare)
        return True

    def unregister(self, hotkey_id):
        self.on.pop(hotkey_id, None)

    def unregister_all(self):
        self.on.clear()


def test_f8_is_taken_only_over_the_game_or_our_window(make, monkeypatch):
    w = make(Microphone())
    w.hotkeys = Hotkeys()
    w._sync_hotkeys()
    assert w.hotkeys.on[HOTKEY_VOICE] == ("F8", True)
    monkeypatch.setattr(win32, "find_game_window", lambda: 0)
    monkeypatch.setattr(win32, "foreground_window", lambda: 77)
    monkeypatch.setattr(win32, "is_own_window", lambda hwnd: False)
    w._poll_game_window()                        # gry nie ma, na wierzchu cudzy program
    assert HOTKEY_VOICE not in w.hotkeys.on
    monkeypatch.setattr(win32, "is_own_window", lambda hwnd: True)
    w._poll_game_window()
    assert HOTKEY_VOICE in w.hotkeys.on


def test_taken_f8_is_said_once_and_hints_disappear(make):
    w = make(Microphone())
    w.hotkeys = Hotkeys(taken=("F8",))
    w._sync_hotkeys()
    assert w.line.get("confirm").text == texts.VOICE_HOTKEY_TAKEN
    assert w.ribbon.ask._hint == texts.ASK_HINT_VOICE_ONLY   # klik w „Zapytaj” dalej słucha
    w.ribbon.ask.click()
    assert w.voice_state == "listening"


def test_leaving_the_game_stops_listening(make, monkeypatch):
    w = make(Microphone())
    monkeypatch.setattr(win32, "find_game_window", lambda: 5)
    monkeypatch.setattr(win32, "client_rect", lambda hwnd: (0, 0, 1920, 1080))
    monkeypatch.setattr(win32, "is_minimized", lambda hwnd: False)
    monkeypatch.setattr(win32, "is_own_window", lambda hwnd: False)
    w.talk()
    monkeypatch.setattr(win32, "foreground_window", lambda: 77)
    w._poll_game_window()
    assert w.voice_state == "" and not w.ribbon.isVisible()


def test_key_codes():
    assert win32.key_code("a") == ord("A") and win32.key_code("F8") == 0x77 and win32.key_code("F12") == 0x7B


def test_saving_talks_is_switched_in_settings_and_opens_its_folder(make, monkeypatch, tmp_path):
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path / "dane"))
    opened = []
    monkeypatch.setattr(main_window.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()))
    w = make(Microphone())
    sv = w.scroll.settings_view
    assert not sv.save_talks.isChecked()
    sv.save_talks.setChecked(True)
    assert UiSettings.load(w.ui_settings_path).save_talks is True
    sv.open_talks.click()
    assert opened and opened[0].endswith("dane/rozmowy") and (tmp_path / "dane" / "rozmowy").is_dir()
