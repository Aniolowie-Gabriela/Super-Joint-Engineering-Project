"""Mikrofon dla pytań głosem: nagrywa od ``start`` do ``stop``, potem w osobnym wątku zamienia mowę na tekst."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

from eu4_supporter import voice
from eu4_supporter.community import credentials

log = logging.getLogger("eu4_supporter.ui.voice")


def load_key() -> str | None:
    return credentials.load_key("openai")


class VoiceInput(QObject):
    """Sygnały przychodzą zawsze w wątku okien. Po ``stop`` przychodzi dokładnie jedno z: ``heard``, ``failed``;
    po ``cancel`` nic."""

    heard = Signal(str)
    failed = Signal(str)
    level = Signal(float)          # głośność 0..1, do fali na przycisku
    over = Signal()                # gracz skończył mówić (albo milczy, albo minęło ``voice.MAX_SECONDS``)
    _done = Signal(int, str, str)  # (numer nagrania, tekst, błąd) z wątku sieci

    def __init__(self, parent: QObject | None = None, *, key: Callable[[], str | None] = load_key,
                 transcribe: Callable[[bytes, str], str] = voice.transcribe) -> None:
        super().__init__(parent)
        self._key = key
        self._transcribe = transcribe
        self._source = None
        self._device = None
        self._pcm = bytearray()
        self._listener = voice.Listener()
        self._over = False
        self.wait_for_release = False   # klawisz trzymany: koniec wyznacza puszczenie, a nie cisza
        self._take = 0
        self._started = 0.0
        self._done.connect(self._finish)

    def available(self) -> bool:
        """Jest klucz OpenAI. Bez niego nakładka w ogóle nie wspomina o głosie."""
        try:
            return self._key() is not None
        except Exception:  # noqa: BLE001 - keyring niedostępny
            log.exception("Nie można odczytać klucza OpenAI")
            return False

    def warm_up(self) -> None:
        """Wczytuje obsługę dźwięku przed pierwszym użyciem, żeby nie uciął się początek pytania."""
        try:
            from PySide6.QtMultimedia import QMediaDevices
            QMediaDevices.defaultAudioInput()
        except Exception:  # noqa: BLE001
            log.exception("Obsługa dźwięku nie wstała")

    def start(self) -> None:
        self._close()
        self._take += 1
        self._pcm.clear()
        self._listener = voice.Listener()
        self._over = False
        self._started = time.monotonic()
        try:
            self._open()
        except Exception:  # noqa: BLE001 - sterownik dźwięku; gracz dostaje „Nie słyszę Cię”
            log.exception("Nie można włączyć mikrofonu")
            self._close()

    def _open(self) -> None:
        from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices
        microphone = QMediaDevices.defaultAudioInput()
        if microphone.isNull():
            log.warning("Windows nie widzi żadnego mikrofonu")
            return
        wanted = QAudioFormat()
        wanted.setSampleRate(voice.SAMPLE_RATE)
        wanted.setChannelCount(1)
        wanted.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        self._source = QAudioSource(microphone, wanted, self)
        self._device = self._source.start()
        if self._device is None:
            log.warning("Mikrofon nie ruszył: %s", self._source.error())
            return
        self._device.readyRead.connect(self._read)

    def _read(self) -> None:
        if self._device is None:
            return
        self.feed(bytes(self._device.readAll().data()))

    def feed(self, pcm: bytes) -> None:
        limit = int(voice.MAX_SECONDS * voice.BYTES_PER_SECOND)
        if len(self._pcm) >= limit:
            return
        pcm = pcm[:limit - len(self._pcm)]
        self._pcm += pcm
        self.level.emit(self._listener.feed(pcm))
        ended = len(self._pcm) >= limit or (not self.wait_for_release and self._listener.verdict())
        if ended and not self._over:
            self._over = True
            self.over.emit()

    def cancel(self) -> None:
        """Gracz się rozmyślił: nagranie znika, nic nie wysyłamy."""
        self._take += 1
        self._close()
        self._pcm.clear()

    def stop(self) -> None:
        """Koniec nagrania: tekst albo powód porażki przyjdzie sygnałem."""
        self._over = True
        self._read()
        held = time.monotonic() - self._started
        self._close()
        take, pcm = self._take, bytes(self._pcm)
        self._pcm.clear()
        if not pcm and held >= voice.MIN_SECONDS:
            # brak mikrofonu albo Windows go blokuje: gracz mówił, a nie przyszła ani jedna próbka
            self._done.emit(take, "", voice.TOO_QUIET)
            return
        threading.Thread(target=self._work, args=(take, pcm), name="supporter-voice", daemon=True).start()

    def _work(self, take: int, pcm: bytes) -> None:
        text = problem = ""
        try:
            text = self._transcribe(pcm, self._key() or "")
        except voice.VoiceError as exc:
            problem = exc.message_pl
            log.info("Pytanie głosem: %s", exc)
        except Exception:  # noqa: BLE001 - gracz musi dostać odpowiedź, a nie wieczne „Zapisuję…”
            log.exception("Mowa na tekst nie powiodła się")
            problem = voice.FAILED
        try:
            self._done.emit(take, text, problem)
        except RuntimeError:   # okna zamknięte w trakcie
            pass

    def _finish(self, take: int, text: str, problem: str) -> None:
        if take != self._take:
            return   # odpowiedź na porzucone nagranie
        if text:
            self.heard.emit(text)
        else:
            self.failed.emit(problem or voice.FAILED)

    def _close(self) -> None:
        source, self._source, self._device = self._source, None, None
        if source is not None:
            source.stop()
            source.deleteLater()

    def shutdown(self) -> None:
        self.cancel()
