"""Położenie okien Supportera względem okna EU4 (docs/ux-spec.md, p. 1).

Wszystko w pikselach logicznych Qt. Stałe marginesów są do zmierzenia na zrzutach z gry
(1920×1080 i 1920×1200) — trzymamy je tylko tutaj.
"""

from __future__ import annotations

from dataclasses import dataclass

WIDTH = 340            # S
PILL_W = 184           # sam pasek główny w spoczynku: pieczęć i „Zapytaj”
MIN_WIDTH = 300
LEFT_MARGIN = 620      # panele F1–F12 po lewej
RIGHT_MARGIN = 344     # outliner z minimapą po prawej
TOP_MARGIN = 80        # górny pasek gry
BOTTOM_MARGIN = 96     # dolny pasek wiadomości
BAR_H = 52
LINE_H = 32
SCROLL_GAP = 8
SCROLL_MAX = 360       # rozmowa ma zostawić widok na grę; dłuższa treść się przewija
SCROLL_MIN = 160
SIZES = ((MIN_WIDTH, 280), (WIDTH, SCROLL_MAX), (420, 480), (500, 620), (600, 780))
"""(szerokość, najwyższa rozmowa). Wielkości poniżej ``FITTED`` gracz wybiera sam przyciskami „−” i „+”."""
START = 1              # okno, dopóki odpowiedź powstaje
FITTED = len(SIZES) - 1
"""Domyślnie okno dopasowuje się do gotowej odpowiedzi: rośnie w górę, ile jest miejsca, a gdy to za mało, także wszerz."""
ALL_ROOM = 100_000
ROWS_ROOM = 280        # tyle miejsca zabiera zwojowi karta zgody z pięcioma zmianami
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
    top: int             # góra obszaru: wyżej wstęga nie urośnie
    bar: Rect            # pasek główny na całą szerokość (gdy widać linię zmian)
    pill: Rect           # pasek główny w spoczynku
    line: Rect           # linia zmian (nad paskiem)
    scroll_bottom: int   # dół zwoju nad paskiem (stały, także gdy linia zwinięta)
    above: bool          # zwój i karty stoją nad paskiem; False: pasek przeciągnięty na górę, więc pod nim
    room: int            # wolne piksele po tej stronie paska, po której otwiera się zwój
    fix: Rect            # karta naprawy (nad linią zmian)
    key: Rect            # karta klucza (dół na dole paska)
    on_game: bool
    tall: int = SCROLL_MAX   # najwyższa rozmowa przy wybranej wielkości

    def scroll_limit(self, rows: int) -> int:
        """Maks. wysokość zwoju, gdy rzędy nad linią (karta zgody) zabierają mu ``rows`` pikseli."""
        return max(SCROLL_MIN, min(self.room - rows, max(240, self.tall - rows)))

    @property
    def scroll_max(self) -> int:
        return self.scroll_limit(0)

    def scroll(self, height: int, line_visible: bool = True, rows: int = 0) -> Rect:
        return self.beside(max(80, min(height, self.scroll_limit(rows))), line_visible, rows)

    def beside(self, height: int, line_visible: bool = True, rows: int = 0) -> Rect:
        """Okno przy pasku: nad nim albo pod nim."""
        ribbon = self.ribbon(line_visible, rows)
        y = ribbon.y - SCROLL_GAP - height if self.above else ribbon.bottom + SCROLL_GAP
        return Rect(self.x, y, self.width, height)

    def instead(self, height: int) -> Rect:
        """Okno w miejscu paska (karta klucza)."""
        return Rect(self.x, self.bar.bottom - height if self.above else self.line.y, self.width, height)

    def ribbon(self, line_visible: bool, rows: int = 0) -> Rect:
        """Okno wstęgi: sam mały pasek albo linia zmian z paskiem na całą szerokość. Dół stoi w miejscu.

        ``rows``: wysokość rzędów nad linią (pytanie, odpowiedź, karta zgody). Przy górnej krawędzi nie ma dokąd
        rosnąć w górę, więc wtedy wstęga na chwilę rośnie w dół."""
        if not line_visible:
            return self.pill
        return Rect(self.x, max(self.top, self.line.y - rows), self.width, self.bar.bottom - self.line.y + rows)


Position = tuple[float, float]
"""Gdzie gracz przeciągnął pasek: (0..1, 0..1) wolnego miejsca w obszarze, od lewego górnego rogu."""


def _between(value: int, low: int, high: int) -> int:
    return max(low, min(value, max(low, high)))


def position_of(x: int, y: int, area: tuple[int, int, int, int]) -> Position:
    """Lewy górny róg małego paska → ``Position`` (przycięta do obszaru)."""
    left, top, right, bottom = area
    top += LINE_H   # nad paskiem musi się zmieścić linia zmian
    free_w, free_h = max(1, right - left - PILL_W), max(1, bottom - top - BAR_H)
    return (min(1.0, max(0.0, (x - left) / free_w)), min(1.0, max(0.0, (y - top) / free_h)))


def smaller_than(width: int, height: int) -> int:
    """Pierwsza stała wielkość, która naprawdę zmniejszy okno ``width`` × ``height``."""
    return max((i for i, (w, h) in enumerate(SIZES[:FITTED]) if w <= width and h < height), default=0)


def _size(size: int, all_room: bool) -> tuple[int, int]:
    wide, tall = SIZES[size]
    return wide, ALL_ROOM if all_room else tall


def dragged(area: tuple[int, int, int, int], position: Position, on_game: bool, size: int = START,
            all_room: bool = False, top_margin: int = 0) -> Layout:
    """Układ wokół paska, który gracz sam przestawił. ``top_margin``: górny pasek gry (data, pauza), którego
    rozmowa nie zakrywa."""
    left, top, right, bottom = area
    wide, tall = _size(size, all_room)
    width = max(MIN_WIDTH, min(wide, right - left))
    pill_x = _between(left + round(position[0] * (right - left - PILL_W)), left, right - PILL_W)
    y = _between(top + LINE_H + round(position[1] * (bottom - top - LINE_H - BAR_H)), top + LINE_H, bottom - BAR_H)
    # szerokie okna rosną w stronę środka ekranu, więc pasek pod kursorem nie ucieka
    to_left = pill_x + PILL_W // 2 >= (left + right) // 2
    x = _between(pill_x + PILL_W - width if to_left else pill_x, left, right - width)
    bar, line = Rect(x, y, width, BAR_H), Rect(x, y - LINE_H, width, LINE_H)
    room_above, room_below = line.y - SCROLL_GAP - top, bottom - bar.bottom - SCROLL_GAP
    above = room_above >= min(SCROLL_MIN + ROWS_ROOM, room_below)   # rozmowa i karta zgody mieszczą się razem
    fix_y = line.y - SCROLL_GAP - FIX_H if above else bar.bottom + SCROLL_GAP
    key_y = bar.bottom - KEY_H if above else line.y
    return Layout(width, x, top, bar, Rect(pill_x, y, PILL_W, BAR_H), line, line.y - SCROLL_GAP, above,
                  room_above - top_margin if above else room_below,
                  Rect(x, fix_y, width, FIX_H), Rect(x, key_y, width, KEY_H), on_game, tall)


def compute(client: tuple[int, int, int, int] | None, work_area: tuple[int, int, int, int],
            game_scale: float = 1.0, size: int = START, all_room: bool = False) -> Layout:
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
    wide, tall = _size(size, all_room)
    width = wide if band >= wide + 20 else max(MIN_WIDTH, band - 20)
    x = band_right - width
    bar = Rect(x, band_bottom - BAR_H, width, BAR_H)
    line = Rect(x, bar.y - LINE_H, width, LINE_H)
    scroll_bottom = line.y - SCROLL_GAP
    fix = Rect(x, scroll_bottom - FIX_H, width, FIX_H)
    key = Rect(x, bar.bottom - KEY_H, width, KEY_H)
    pill = Rect(band_right - PILL_W, bar.y, PILL_W, BAR_H)
    return Layout(width, x, band_top, bar, pill, line, scroll_bottom, True, scroll_bottom - band_top, fix, key,
                  on_game, tall)
