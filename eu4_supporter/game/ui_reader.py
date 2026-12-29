"""Zwięzły odczyt interfejsu gry dla modelu (czysta logika, bez Tongs).

``tongs_ui_tree`` daje zagnieżdżone widżety z prostokątami, ikonami i tłami: jedno okno to
łatwo 24 000 znaków. Tu spłaszczamy je do linijek, po jednej na przydatny widżet:

    przycisk countrycourtview/close_button
    tekst topbar/text_gold "58"
    przycisk countrycourtview/court_select/court_select_slider/advisor_selection_entry[1]/advisor_button [wyłączony] — Jan Judycki | +1 | 15.2¤

Ścieżka w linijce to zawsze pełny selektor, który przyjmuje ``tongs_ui_click``. Kilka widżetów z jednego
miejsca dzieli linijkę, bo powtarzane ścieżki zajmowały większość odczytu; selektor to ścieżka sprzed
dwukropka z dopisaną nazwą (tu ``countryeconomyview/balance``):

    tekst countryeconomyview/: balance "+2.44", inflation_info "0.00%"

Wiersze list
(kontener z indeksem ``[n]`` w ścieżce i dokładnie jednym przyciskiem w środku) dają jedną
linijkę: przycisk z tekstami wiersza po " — ". Teksty z gry zostają w oryginale (angielskie UI).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import groupby
from typing import Any

DEFAULT_MAX_LINES = 150
MAX_MAX_LINES = 400
MAX_TEXT_CHARS = 300
LINE_TEXT_CHARS = 1200   # treść okna dialogowego w całości: ucięta kosztowała drugi odczyt
NO_TOOLTIP = "brak podpowiedzi"

KIND_BUTTON = "przycisk"
KIND_TEXT = "tekst"
KIND_EDIT = "pole tekstowe"
KIND_CHECK = "pole wyboru"

_COLOUR = re.compile(r"§.")          # kolory EU4: §Y...§!
_FILTER = re.compile(r"\[[^\]]*\]")  # [3], [type=button], [text~=a/b]...


# --------------------------------------------------------------------------- małe narzędzia

def clean_text(value: Any, *, one_line: bool = True, limit: int | None = MAX_TEXT_CHARS) -> str:
    """Tekst widżetu bez kodów kolorów; wiele linijek -> jedna z " | " (gdy one_line)."""
    if not isinstance(value, str):
        return ""
    parts = [" ".join(line.split()) for line in _COLOUR.sub("", value).splitlines()]
    parts = [p for p in parts if p]
    text = " | ".join(parts) if one_line else "\n".join(parts)
    if limit is not None and len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def base_name(name: Any) -> str:
    """Nazwa bez filtrów i indeksów, małymi literami: 'fort_mapicon[3]' -> 'fort_mapicon'."""
    return _FILTER.sub("", str(name or "")).strip().lower()


def path_names(selector: Any) -> list[str]:
    """Nazwy z selektora/ścieżki bez filtrów, małymi literami, bez pustych (// daje pusty)."""
    return [n for n in (base_name(p) for p in _FILTER.sub("", str(selector or "")).split("/")) if n]


def is_map_icon(name: Any) -> bool:
    return "mapicon" in base_name(name)


def is_tooltip(name: Any) -> bool:
    return base_name(name) == "tooltip"


def targets_map_icons(selector: str | None) -> bool:
    return bool(selector) and "mapicon" in str(selector).lower()


def widget_name(widget: Mapping[str, Any]) -> str:
    name = widget.get("name")
    if isinstance(name, str) and name:
        return name
    path = widget.get("path")
    return str(path).rstrip("/").rsplit("/", 1)[-1] if isinstance(path, str) else ""


def widget_path(widget: Mapping[str, Any], parent_path: str = "") -> str:
    path = widget.get("path")
    if isinstance(path, str) and path:
        return path
    name = widget_name(widget)
    return f"{parent_path}/{name}" if parent_path else name


def widget_kind(widget: Mapping[str, Any]) -> str | None:
    """przycisk / pole wyboru / pole tekstowe / tekst, albo None dla ikon, teł i kontenerów."""
    kind = str(widget.get("type") or "").lower()
    if "check" in kind:
        return KIND_CHECK
    if "edit" in kind:
        return KIND_EDIT
    if "button" in kind or "shield" in kind:
        return KIND_BUTTON
    if clean_text(widget.get("text")):
        return KIND_TEXT
    return None


def _children(widget: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    kids = widget.get("children")
    return [k for k in kids if isinstance(k, Mapping)] if isinstance(kids, list) else []


def _is_scrollbar(widget: Mapping[str, Any]) -> bool:
    return "scrollbar" in str(widget.get("type") or "").lower() or "scrollbar" in base_name(widget_name(widget))


def _subtree_size(widget: Mapping[str, Any]) -> int:
    return 1 + sum(_subtree_size(k) for k in _children(widget))


def _is_list_row(path: str) -> bool:
    return path.endswith("]")


# --------------------------------------------------------------------------- linijki

@dataclass
class UiLine:
    kind: str
    path: str
    text: str = ""
    enabled: bool | None = None
    visible: bool | None = None
    checked: bool | None = None
    context: list[str] = field(default_factory=list)

    @property
    def place(self) -> str:
        """Ścieżka do okna albo wiersza, w którym leży widżet, z ukośnikiem na końcu."""
        return self.path[: self.path.rfind("/") + 1]

    def render(self) -> str:
        line = f"{self.kind} {self.described(self.path)}"
        if self.context:
            line += " — " + " | ".join(self.context)
        return line

    def described(self, name: str) -> str:
        parts = [name]
        if self.text:
            parts.append(f'"{self.text}"')
        if self.kind == KIND_CHECK and self.checked is not None:
            parts.append("[zaznaczone]" if self.checked else "[niezaznaczone]")
        if self.enabled is False:
            parts.append("[wyłączony]")
        if self.visible is False:
            parts.append("[ukryty]")
        return " ".join(parts)


def render_lines(lines: Sequence[UiLine]) -> list[str]:
    """Sąsiednie widżety tego samego rodzaju z jednego miejsca w jednej linijce: ``rodzaj miejsce/: a "1", b "2"``."""
    out: list[str] = []
    for (kind, place, _), same in groupby(lines, key=lambda n: (n.kind, n.place, n.path if n.context or not n.place else "")):
        group = list(same)
        if len(group) == 1:
            out.append(group[0].render())
        else:
            out.append(f"{kind} {place}: " + ", ".join(line.described(line.path[len(place):]) for line in group))
    return out


def _line_for(widget: Mapping[str, Any], path: str, kind: str) -> UiLine:
    enabled = widget.get("enabled")
    visible = widget.get("visible")
    checked = widget.get("checked")
    return UiLine(
        kind=kind,
        path=path,
        text=clean_text(widget.get("text"), limit=LINE_TEXT_CHARS),
        enabled=enabled if isinstance(enabled, bool) else None,
        visible=visible if isinstance(visible, bool) else None,
        checked=checked if isinstance(checked, bool) else None,
    )


@dataclass
class UiRead:
    windows: list[tuple[str, list[UiLine]]] = field(default_factory=list)
    plain: int = 0          # ikony, tła, kontenery bez tekstu
    hidden: int = 0
    stale: int = 0
    scrollbars: int = 0
    map_icons: int = 0      # okna ikon mapy (unit_mapicon, fort_mapicon...)
    deep: int = 0           # widżety poniżej depth (tylko children_count)
    cut: int = 0            # linijki ponad max_lines
    truncated: bool = False  # Tongs uciął odpowiedź (limit)

    @property
    def lines(self) -> list[UiLine]:
        return [line for _, lines in self.windows for line in lines]

    def texts(self) -> dict[str, str]:
        """ścieżka -> własny tekst widżetu (do opisów w dzienniku)."""
        return {line.path: line.text for line in self.lines if line.text}

    def render(self) -> str:
        out: list[str] = []
        for window, lines in self.windows:
            if not lines:
                continue
            out.append(f"[okno: {window}]")
            out.extend(render_lines(lines))
        if not out:
            out.append("Brak przycisków ani tekstów do pokazania.")
        notes = []
        if self.plain:
            notes.append(f"{self.plain} widżetów bez tekstu (ikony, tła, kontenery)")
        if self.scrollbars:
            notes.append(f"{self.scrollbars} widżetów pasków przewijania (przewijaj kółkiem: tongs_scroll)")
        if self.hidden:
            notes.append(f"{self.hidden} ukrytych, część gra i tak rysuje (include_hidden=true pokaże je)")
        if self.stale:
            notes.append(f"{self.stale} nieaktualnych")
        if self.map_icons:
            notes.append(f"{self.map_icons} okien ikon na mapie")
        if self.deep:
            notes.append(f"{self.deep} widżetów za głęboko w drzewie")
        if notes:
            out.append("Pominięto: " + "; ".join(notes) + ".")
        if self.cut:
            out.append(f"Ucięto {self.cut} linijek ponad max_lines: zawęź selektor albo zwiększ max_lines.")
        if self.truncated:
            out.append("Gra ucięła odpowiedź (za dużo widżetów): zawęź selektor.")
        return "\n".join(out)


class _Flattener:
    def __init__(self, read: UiRead, include_hidden: bool) -> None:
        self.read = read
        self.include_hidden = include_hidden

    def skip(self, widget: Mapping[str, Any]) -> bool:
        """True (i policzone) dla widżetów, których nie pokazujemy razem z poddrzewem."""
        if widget.get("stale") is True:
            self.read.stale += _subtree_size(widget)
            return True
        if widget.get("visible") is False and not self.include_hidden:
            self.read.hidden += _subtree_size(widget)
            return True
        if _is_scrollbar(widget):
            self.read.scrollbars += _subtree_size(widget)
            return True
        return False

    def walk(self, widget: Mapping[str, Any], parent_path: str, out: list[UiLine]) -> None:
        if self.skip(widget):
            return
        path = widget_path(widget, parent_path)
        children = _children(widget)
        count = widget.get("children_count")
        if not children and isinstance(count, int) and count > 0:
            self.read.deep += count
        if children and _is_list_row(path) and self.row(widget, path, out):
            return
        kind = widget_kind(widget)
        if kind is None:
            self.read.plain += 1
        else:
            out.append(_line_for(widget, path, kind))
        for child in children:
            self.walk(child, path, out)

    def row(self, widget: Mapping[str, Any], path: str, out: list[UiLine]) -> bool:
        """Wiersz listy z jednym przyciskiem: jedna linijka z tekstami wiersza. False: zwykły spacer."""
        found: list[tuple[Mapping[str, Any], str, str]] = []  # (widżet, ścieżka, rodzaj)
        plain = 0

        def collect(node: Mapping[str, Any], parent: str) -> None:
            nonlocal plain
            if self.skip(node):
                return
            node_path = widget_path(node, parent)
            kind = widget_kind(node)
            if kind is None:
                plain += 1
            else:
                found.append((node, node_path, kind))
            for kid in _children(node):
                collect(kid, node_path)

        # Liczymy pominięte dopiero, gdy wiersz faktycznie się zwija.
        saved = (self.read.stale, self.read.hidden, self.read.scrollbars)
        collect(widget, path.rsplit("/", 1)[0] if "/" in path else "")
        clickable = [f for f in found if f[2] != KIND_TEXT]
        if len(clickable) != 1:
            self.read.stale, self.read.hidden, self.read.scrollbars = saved
            return False
        node, node_path, kind = clickable[0]
        line = _line_for(node, node_path, kind)
        line.context = [clean_text(n.get("text")) for n, _, k in found if k == KIND_TEXT]
        line.context = [t for t in line.context if t]
        out.append(line)
        self.read.plain += plain
        return True


def flatten(
    roots: Iterable[Mapping[str, Any]],
    *,
    include_hidden: bool = False,
    max_lines: int = DEFAULT_MAX_LINES,
    keep_map_icons: bool = False,
    truncated: bool = False,
) -> UiRead:
    """Drzewo z tongs_ui_tree (lista ``widgets``) -> linijki pogrupowane po oknach."""
    read = UiRead(truncated=truncated)
    walker = _Flattener(read, include_hidden)
    for root in roots:
        if not isinstance(root, Mapping):
            continue
        name = widget_name(root)
        if is_map_icon(name) and not keep_map_icons:
            read.map_icons += 1
            continue
        lines: list[UiLine] = []
        walker.walk(root, "", lines)
        read.windows.append((widget_path(root), lines))
    budget = max(1, max_lines)
    kept: list[tuple[str, list[UiLine]]] = []
    for window, lines in read.windows:
        take = lines[:budget]
        read.cut += len(lines) - len(take)
        budget -= len(take)
        kept.append((window, take))
    read.windows = kept
    return read


# --------------------------------------------------------------------------- okna na ekranie
#
# tongs_ui_tree (depth 0) lists top-level windows the game no longer draws: views the player closed
# (countrydiplomacyview, countryview) and list-item templates left over after a UI reload
# (estate_item, crown_land_interaction_item...). Over such a window tongs_cursor says widget null
# and tongs_ui_click answers "covered" with covered_by null (measured 2026-12-10, EU4 1.37.5).
# The signals, cheapest first: the node's own visible flag, the name of a list-item template, then
# a probe (tongs_move + tongs_cursor at the window's centre) for windows not always on screen.

ALWAYS_SHOWN = frozenset({
    "topbar", "outliner", "speed_controls", "menubar", "minimap_panel", "message_icons",
    "diplomessageicons_window", "alerts_parent",
})
UNSURE = "niepewne"
_ORPHAN = re.compile(
    r"^(estate_item|estate_dev_share_item|crown_land_interaction_item|\w*_entry|\w*_item)(\[\d+\])?$", re.I
)


def is_orphan(name: Any) -> bool:
    """A list-item template left at the top level (``estate_item``, ``foo_entry[3]``), not a window."""
    return bool(_ORPHAN.match(str(name or "").strip()))


def needs_probe(name: Any) -> bool:
    """True for windows that may be in the tree without being drawn (not the HUD, not ToolTip)."""
    base = base_name(name)
    return base not in ALWAYS_SHOWN and not is_tooltip(base)


def probe_point(widget: Mapping[str, Any]) -> tuple[int, int] | None:
    """Centre of the widget's rect ({x, y, w, h}), else its click_point, else None."""
    rect = widget.get("rect")
    if isinstance(rect, Mapping):
        x, y = rect.get("x"), rect.get("y")
        width = rect.get("w", rect.get("width"))
        height = rect.get("h", rect.get("height"))
        values = (x, y, width, height)
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values) and width > 0 and height > 0:
            return round(x + width / 2), round(y + height / 2)
    return click_point(widget)


def probe_verdict(cursor: Any) -> bool | None:
    """What a tongs_cursor read right after tongs_move says about the window under the point:
    True drawn (some widget takes the pointer there: the window or one covering it), False not drawn
    (Tongs holds the pointer and no widget is there), None unknown (the real mouse has the pointer,
    the point is outside the window or the read failed)."""
    if not isinstance(cursor, Mapping) or cursor.get("ok") is False or cursor.get("pointer") != "tongs":
        return None
    if cursor.get("inside") is False:
        return None
    widget = cursor.get("widget")
    return bool(isinstance(widget, str) and widget.strip())


# --------------------------------------------------------------------------- okna i podpowiedź

@dataclass
class WindowsRead:
    windows: list[str] = field(default_factory=list)
    tooltip: str = ""
    map_icons: int = 0
    unsure: set[str] = field(default_factory=set)  # kept, but the probe could not tell
    off_screen: int = 0                             # in the tree, not on screen

    def render(self) -> str:
        names = [f"{n} ({UNSURE})" if n in self.unsure else n for n in self.windows]
        out = ["Otwarte okna: " + (", ".join(names) if names else "brak")]
        if self.tooltip:
            out.append(f"Podpowiedź (ToolTip): {self.tooltip}")
        if self.map_icons:
            out.append(f"Pominięto {self.map_icons} okien ikon na mapie (armie, forty).")
        if self.off_screen:
            out.append(f"Pominięto {self.off_screen} okien, których gra nie rysuje (zostały w pamięci).")
        return "\n".join(out)


def top_windows(roots: Iterable[Mapping[str, Any]]) -> WindowsRead:
    """Okna najwyższego poziomu: nazwy bez ikon mapy i szablonów wierszy; ToolTip tylko z tekstem."""
    read = WindowsRead()
    seen: set[str] = set()
    for root in roots:
        if not isinstance(root, Mapping) or root.get("visible") is False or root.get("stale") is True:
            continue
        name = widget_name(root)
        if not name:
            continue
        if is_map_icon(name):
            read.map_icons += 1
            continue
        if is_tooltip(name):
            text = clean_text(root.get("text"), limit=None)
            if text:
                read.tooltip = text
            continue
        if is_orphan(widget_path(root)) or is_orphan(name):
            read.off_screen += 1
            continue
        if name not in seen:
            seen.add(name)
            read.windows.append(name)
    return read


def window_selectors(roots: Iterable[Mapping[str, Any]]) -> list[str]:
    """Nazwy okien do osobnych odczytów drzewa (bez ikon mapy, szablonów wierszy i pustego
    ToolTipa), bez powtórzeń."""
    names: list[str] = []
    for root in roots:
        if not isinstance(root, Mapping) or root.get("stale") is True or root.get("visible") is False:
            continue
        name = widget_name(root)
        if not name or name in names or is_map_icon(name) or is_orphan(name):
            continue
        if is_tooltip(name) and not clean_text(root.get("text")):
            continue
        names.append(name)
    return names


def tooltip_text(matches: Sequence[Mapping[str, Any]]) -> str:
    """Pełny tekst podpowiedzi (wiele linijek) z trafień ToolTip, albo ''."""
    for match in matches:
        if not isinstance(match, Mapping) or match.get("visible") is False:
            continue
        text = clean_text(match.get("text"), one_line=False, limit=None)
        if text:
            return text
    return ""


def click_point(match: Mapping[str, Any]) -> tuple[int, int] | None:
    """click_point widżetu jako (x, y): Tongs daje listę [x, y] albo słownik {x, y}."""
    point = match.get("click_point")
    if isinstance(point, Mapping):
        x, y = point.get("x"), point.get("y")
    elif isinstance(point, (list, tuple)) and len(point) == 2:
        x, y = point
    else:
        return None
    if isinstance(x, (int, float)) and isinstance(y, (int, float)) and not isinstance(x, bool):
        return round(x), round(y)
    return None
