"""Położenie okien Supportera względem okna EU4 (docs/ux-spec.md, p. 1).

Wszystko w pikselach logicznych Qt. Stałe marginesów są do zmierzenia na zrzutach z gry
(1920×1080 i 1920×1200) — trzymamy je tylko tutaj.
"""

from __future__ import annotations

from dataclasses import dataclass

WIDTH = 340            # S
MIN_WIDTH = 300
LEFT_MARGIN = 620      # panele F1–F12 po lewej
RIGHT_MARGIN = 344     # outliner z minimapą po prawej
TOP_MARGIN = 80        # górny pasek gry
BOTTOM_MARGIN = 96     # dolny pasek wiadomości
BAR_H = 52
LINE_H = 32
SCROLL_GAP = 8
SCROLL_MAX = 560
FIX_H = 72
KEY_H = 224
NO_GAME_MARGIN = 16


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h


@dataclass(frozen=True)
class Layout:
    width: int
    x: int
    bar: Rect            # pasek główny
    line: Rect           # linia zmian (nad paskiem)
    scroll_bottom: int   # dół zwoju (stały, także gdy linia zwinięta)
    scroll_max: int      # maks. wysokość zwoju
    fix: Rect            # karta naprawy (nad linią zmian)
    key: Rect            # karta klucza (dół na dole paska)
    on_game: bool

    def scroll(self, height: int) -> Rect:
        h = max(80, min(height, self.scroll_max))
        return Rect(self.x, self.scroll_bottom - h, self.width, h)

    def ribbon(self, line_visible: bool) -> Rect:
        """Okno wstęgi: linia zmian + pasek główny, dół zakotwiczony."""
        top = self.line.y if line_visible else self.bar.y
        return Rect(self.x, top, self.width, self.bar.bottom - top)


def compute(client: tuple[int, int, int, int] | None, work_area: tuple[int, int, int, int],
            game_scale: float = 1.0) -> Layout:
    """``client`` = (L, T, R, B) obszaru klienta okna EU4 w pikselach logicznych albo None (gry nie ma);
    ``work_area`` = (L, T, R, B) obszaru roboczego głównego monitora.

    ``game_scale`` = piksele logiczne na jeden piksel ekranu (1 / devicePixelRatio). Marginesy to panele
    gry zmierzone na zrzutach w pikselach ekranu, więc przy skalowaniu Windows 125–150 % maleją razem
    z nim; szerokość i wysokości okien Supportera są logiczne (Qt sam je skaluje)."""
    if client is not None:
        left, top, right, bottom = client
        s = game_scale if game_scale > 0 else 1.0
        band_left, band_right = left + round(LEFT_MARGIN * s), right - round(RIGHT_MARGIN * s)
        band_top, band_bottom = top + round(TOP_MARGIN * s), bottom - round(BOTTOM_MARGIN * s)
        on_game = True
    else:
        left, top, right, bottom = work_area
        band_left, band_right = left + NO_GAME_MARGIN, right - NO_GAME_MARGIN
        band_top, band_bottom = top + NO_GAME_MARGIN, bottom - NO_GAME_MARGIN
        on_game = False
    band = band_right - band_left
    width = WIDTH if band >= WIDTH + 20 else max(MIN_WIDTH, band - 20)
    x = band_right - width
    bar = Rect(x, band_bottom - BAR_H, width, BAR_H)
    line = Rect(x, bar.y - LINE_H, width, LINE_H)
    scroll_bottom = line.y - SCROLL_GAP
    scroll_max = max(160, min(SCROLL_MAX, scroll_bottom - band_top))
    fix = Rect(x, scroll_bottom - FIX_H, width, FIX_H)
    key = Rect(x, bar.bottom - KEY_H, width, KEY_H)
    return Layout(width, x, bar, line, scroll_bottom, scroll_max, fix, key, on_game)
