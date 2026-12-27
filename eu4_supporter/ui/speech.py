"""Głośnik Supportera: zdanie idzie do OpenAI przez WebSocket, a dźwięk gra od pierwszego kawałka."""

from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, QUrl, Signal

from eu4_supporter import speech
from eu4_supporter.ui.voice import load_key

log = logging.getLogger("eu4_supporter.ui.speech")

SILENT_MS = 12_000   # tyle bez żadnego dźwięku i odpuszczamy
PUSH_MS = 20
HEAD_START = speech.BYTES_PER_SECOND // 5   # 0,2 s zapasu, żeby pierwsze słowo się nie zacięło


class Speaker(QObject):
    """``say`` zawsze przerywa poprzednie zdanie. Po ``say`` przychodzi ``finished`` albo ``failed``; po ``stop`` nic."""

    started = Signal()          # słychać pierwszy dźwięk
    finished = Signal()
    failed = Signal(bool)       # True: winny jest klucz OpenAI

    def __init__(self, parent: QObject | None = None, *, key: Callable[[], str | None] = load_key) -> None:
        super().__init__(parent)
        self._key = key
        self._socket = None
        self._connected = False
        self._sink = None
        self._out = None
        self._text = ""
        self._pcm = bytearray()
        self._received = 0
        self._complete = False
        self.speaking = False
        self._push = QTimer(self)
        self._push.setInterval(PUSH_MS)
        self._push.timeout.connect(self._play)
        self._patience = QTimer(self)
        self._patience.setSingleShot(True)
        self._patience.setInterval(SILENT_MS)
        self._patience.timeout.connect(lambda: self._fail("brak dźwięku na czas"))

    # ------------------------------------------------------------------ sterowanie

    def prepare(self) -> None:
        """Połączenie na zapas, gdy model zaczyna myśleć: skraca ciszę przed pierwszym słowem. Nic nie kosztuje."""
        if self._socket is not None:
            return
        try:
            self._connect()
        except Exception:  # noqa: BLE001 - spróbujemy jeszcze raz przy mówieniu
            log.exception("Nie można przygotować głosu")
            self.stop()

    def say(self, text: str) -> None:
        if self.speaking:
            self.stop()
        if not text.strip():
            return
        self._text, self.speaking = text.strip(), True
        self._patience.start()
        try:
            if self._socket is None:
                self._connect()
            elif self._connected:
                self._send()
        except Exception as exc:  # noqa: BLE001 - brak modułu, TLS, klucza; gracz ma odpowiedź na ekranie
            log.exception("Nie można mówić")
            self._fail(type(exc).__name__)

    def stop(self) -> None:
        self.speaking = False
        self._push.stop()
        self._patience.stop()
        self._pcm.clear()
        self._received, self._complete, self._connected = 0, False, False
        socket, self._socket = self._socket, None
        if socket is not None:
            socket.blockSignals(True)
            socket.abort()
            socket.deleteLater()
        sink, self._sink, self._out = self._sink, None, None
        if sink is not None:
            sink.stop()
            sink.deleteLater()

    # ------------------------------------------------------------------ sieć

    def _connect(self) -> None:
        from PySide6.QtNetwork import QNetworkRequest
        from PySide6.QtWebSockets import QWebSocket
        request = QNetworkRequest(QUrl(speech.URL))
        request.setRawHeader(b"Authorization", f"Bearer {self._key() or ''}".encode())
        self._socket = QWebSocket(parent=self)
        self._socket.connected.connect(self._on_connected)
        self._socket.textMessageReceived.connect(self._receive)
        self._socket.errorOccurred.connect(
            lambda error: self._fail(f"połączenie: {error.name}", bad_key="401" in self._socket_error()))
        self._socket.disconnected.connect(lambda: None if self._complete else self._fail("rozłączone"))
        self._socket.open(request)

    def _socket_error(self) -> str:
        return self._socket.errorString() if self._socket is not None else ""

    def _on_connected(self) -> None:
        self._connected = True
        if self.speaking:
            self._send()

    def _send(self) -> None:
        self._socket.sendTextMessage(speech.request(self._text))

    def _receive(self, message: str) -> None:
        if not self.speaking:
            return
        try:
            chunk, last = speech.read_event(message)
        except speech.SpeechError as exc:
            self._fail(str(exc), bad_key=exc.bad_key)
            return
        if chunk:
            room = speech.MAX_SECONDS * speech.BYTES_PER_SECOND - self._received
            self._pcm += chunk[:max(0, room)]
            self._received += len(chunk)
        if last:
            if not self._received:
                self._fail("odpowiedź bez dźwięku")
                return
            self._complete = True
        if self._sink is None and self._pcm and (self._complete or len(self._pcm) >= HEAD_START):
            self._patience.stop()
            self._open()
            self._push.start()
            self.started.emit()

    # ------------------------------------------------------------------ dźwięk

    def _open(self) -> None:
        from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
        sound = QAudioFormat()
        sound.setSampleRate(speech.SAMPLE_RATE)
        sound.setChannelCount(1)
        sound.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        self._sink = QAudioSink(QMediaDevices.defaultAudioOutput(), sound, self)
        self._sink.setBufferSize(speech.BYTES_PER_SECOND // 2)
        self._out = self._sink.start()

    def _play(self) -> None:
        if self._sink is None or self._out is None:
            self._fail("głośnik nie ruszył")
            return
        free = self._sink.bytesFree() & ~1
        if self._pcm and free:
            written = self._out.write(bytes(self._pcm[:free]))
            if written < 0:
                self._fail("głośnik zniknął")
                return
            del self._pcm[:written]
        elif self._complete and not self._pcm and self._drained():
            self.stop()
            self.finished.emit()

    def _drained(self) -> bool:
        return self._sink.bytesFree() >= self._sink.bufferSize() - 2

    def _fail(self, detail: str, bad_key: bool = False) -> None:
        if not self.speaking:
            self.stop()   # zerwało się połączenie na zapas: gracz nic nie traci, połączymy się przy mówieniu
            return
        log.warning("Czytanie na głos nie powiodło się: %s", detail)
        self.stop()
        self.failed.emit(bad_key)
