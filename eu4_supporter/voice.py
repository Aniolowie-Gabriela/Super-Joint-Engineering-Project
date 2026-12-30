"""Mowa na tekst: nagrane pytanie gracza -> OpenAI ``gpt-transcribe`` -> tekst do pola pytania.

Ten sam klucz OpenAI co rady graczy. Nagranie żyje tylko w pamięci: nie zapisujemy go na dysku ani nie
logujemy treści. Cena: 0,0045 USD za minutę (developers.openai.com, 2026-12-27), czyli grosz za kilkanaście pytań.
"""

from __future__ import annotations

import io
import logging
import operator
import time
import wave
from array import array
from typing import Any

import httpx2 as httpx

from eu4_supporter.community.base import scrub
from eu4_supporter.community.subject import ADVISORS

log = logging.getLogger("eu4_supporter.voice")

API_URL = "https://api.openai.com/v1/audio/transcriptions"
MODEL = "gpt-transcribe"
SAMPLE_RATE = 16_000
BYTES_PER_SECOND = SAMPLE_RATE * 2   # mono, 16 bitów
MIN_SECONDS = 0.4
MAX_SECONDS = 30.0
SILENCE_PEAK = 150
"""Najgłośniejsza próbka cichsza niż to (z 32767): mikrofon wyłączony albo zablokowany w Windows.
Ciszy nie wysyłamy, bo model potrafi do niej dopisać zdanie, którego nikt nie powiedział."""
TIMEOUT = 20.0

FRAME = SAMPLE_RATE * 30 // 1000       # próbek w 30 ms
END_SILENCE = 1.5                      # tyle ciszy po ostatnim słowie i pytanie idzie
NO_SPEECH = 7.0                        # tyle bez jednego słowa i przestajemy słuchać
MIN_SPEECH = 0.25
QUIETEST_SPEECH = 90.0
LOUDER_THAN_NOISE = 2.5

HINT = "Pytanie gracza o grę Europa Universalis IV, po polsku, z angielskimi nazwami z gry."
KEYWORDS = (
    *(name.replace("_", " ") for _slot, (_pl, names) in ADVISORS.items() for name in names),
    "EU4", "event", "Reddit", "Rzeczpospolita", "Zakon Krzyżacki", "Osmanie", "Mazowsze", "Moskwa", "Kastylia",
    "parlament", "sejmik stanów", "rywal", "unia personalna", "grupa idei", "przywilej", "dyscyplina", "morale", "dukaty",
)
"""Nazwy, które bez podpowiedzi wychodzą jak „komendant” zamiast „commandant”."""

TOO_SHORT = "Za krótko. Kliknij Zapytaj i powiedz pytanie."
TOO_QUIET = "Nie słyszę Cię. Sprawdź, czy mikrofon jest włączony."
NOTHING_SAID = "Nie usłyszałem pytania. Powiedz je jeszcze raz."
BAD_KEY = "Klucz OpenAI nie działa. Wklej nowy"
"""Klik w ten komunikat otwiera klucze w Ustawieniach."""
NO_CREDIT = "Na koncie OpenAI skończyły się środki. Napisz pytanie."
TOO_MANY = "Za dużo pytań naraz. Spróbuj za minutę."
NO_NETWORK = "Brak połączenia z internetem. Spróbuj za chwilę."
FAILED = "Nie udało się. Powiedz jeszcze raz albo napisz pytanie."


class VoiceError(Exception):
    """``message_pl``: jedna linijka dla gracza."""

    def __init__(self, message_pl: str, detail: str = "") -> None:
        self.message_pl = message_pl
        self.detail = detail
        super().__init__(detail or message_pl)


class Listener:
    """Śledzi głośność nagrania i mówi, czy gracz skończył.

    Próg liczymy od najcichszego miejsca całego nagrania, a nie od jego początku: gracz często mówi od
    pierwszej chwili, a w tle może grać muzyka z gry. Gdy tło jest za głośne, koniec wykrywa klik gracza."""

    def __init__(self) -> None:
        self._rest = b""
        self._loudness: list[float] = []
        self._quietest = float("inf")

    def feed(self, pcm: bytes) -> float:
        """Dokłada dźwięk; zwraca głośność ostatniego kawałka, 0..1, do rysowania fali."""
        self._rest += pcm
        size = FRAME * 2
        whole = len(self._rest) // size * size
        samples, self._rest = array("h", self._rest[:whole]), self._rest[whole:]
        for start in range(0, len(samples), FRAME):
            frame = samples[start:start + FRAME]
            self._loudness.append((sum(map(operator.mul, frame, frame)) / FRAME) ** 0.5)
            if len(self._loudness) >= 5:
                self._quietest = min(self._quietest, sum(self._loudness[-5:]) / 5)
        return min(1.0, self._loudness[-1] / 4000) ** 0.5 if self._loudness else 0.0

    def verdict(self) -> str:
        """"" (słucham dalej), ``done`` (koniec pytania) albo ``nothing`` (nikt nic nie mówi)."""
        threshold = max(QUIETEST_SPEECH, self._quietest * LOUDER_THAN_NOISE) if self._quietest < 1e9 else 1e9
        loud = [i for i, value in enumerate(self._loudness) if value >= threshold]
        seconds = FRAME / SAMPLE_RATE
        if len(loud) * seconds < MIN_SPEECH:
            return "nothing" if len(self._loudness) * seconds >= NO_SPEECH else ""
        return "done" if (len(self._loudness) - 1 - loud[-1]) * seconds >= END_SILENCE else ""


def check_recording(pcm: bytes) -> None:
    """Rzuca ``VoiceError``, gdy nagrania nie ma po co wysyłać."""
    if len(pcm) < MIN_SECONDS * BYTES_PER_SECOND:
        raise VoiceError(TOO_SHORT)
    samples = array("h", pcm[:len(pcm) - len(pcm) % 2])
    if max(max(samples), -min(samples)) < SILENCE_PEAK:
        raise VoiceError(TOO_QUIET)


def to_wav(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(SAMPLE_RATE)
        file.writeframes(pcm)
    return out.getvalue()


def transcribe(pcm: bytes, key: str, *, transport: Any = None) -> str:
    """Tekst nagrania. Blokuje do ``TIMEOUT`` s: wołać poza wątkiem okien."""
    check_recording(pcm)
    started = time.monotonic()
    try:
        with httpx.Client(transport=transport, timeout=TIMEOUT, follow_redirects=False) as client:
            response = client.post(
                API_URL, headers={"Authorization": f"Bearer {key}"},
                files={"file": ("pytanie.wav", to_wav(pcm), "audio/wav")},
                data={"model": MODEL, "prompt": HINT, "languages[]": ["pl"], "keywords[]": list(KEYWORDS)},
            )
    except httpx.HTTPError as exc:
        raise VoiceError(NO_NETWORK, type(exc).__name__) from exc
    log.info("Mowa na tekst: %.1f s nagrania, HTTP %s w %.1f s", len(pcm) / BYTES_PER_SECOND, response.status_code,
             time.monotonic() - started)
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    payload = payload if isinstance(payload, dict) else {}
    if response.status_code != 200:
        raise _error(response.status_code, payload.get("error"), key)
    text = payload.get("text")
    if not isinstance(text, str):
        raise VoiceError(FAILED, "odpowiedź bez pola text")
    text = " ".join(text.split())
    if not text:
        raise VoiceError(NOTHING_SAID)
    return text


def _error(status: int, error: Any, key: str) -> VoiceError:
    error = error if isinstance(error, dict) else {}
    detail = scrub(f"HTTP {status} {error.get('code') or error.get('type')} {error.get('message')}", key)
    if status in (401, 403):
        return VoiceError(BAD_KEY, detail)
    if status == 429:
        broke = error.get("code") in ("insufficient_quota", "billing_hard_limit_reached")
        return VoiceError(NO_CREDIT if broke else TOO_MANY, detail)
    return VoiceError(FAILED, detail)
