"""State edicts (``game_edicts``, ``game_edict_set``) over the macro builder's States > State Edicts page.

NOT measured live: the selectors and texts come from the game's .gui and localisation files
(docs/ui-map-1.37.md, "Edykty stanów", has the checklist). So every stage gives up after ``STAGE_S``, with two
reads per step instead of the usual four, and the player's screen is put back whatever happens.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from eu4_supporter.contracts import ToolOutcome
from eu4_supporter.game import ui_reader
from eu4_supporter.game.country_setup import CountrySetup, _index, _one_line, _rect, _rows
from eu4_supporter.game.procedures import (
    CLEANUP_UNKNOWN,
    CONFIRM,
    COUNTRY_VIEWS,
    COUNTRYVIEW,
    EDICTS_WINDOW,
    MACRO,
    MULTI_UNIT,
    POLL_TRIES,
    PROVINCEVIEW,
    SINGLE_UNIT,
    WAIT_OPEN,
    WAIT_SHORT,
    _child,
    _enabled,
    _Fail,
    _failure,
    _moved_on,
    _not_allowed,
    _outcome,
    _point,
    _RegistryBroken,
    _Run,
    _text,
    _visible,
    fold,
    says,
)
from eu4_supporter.game.setup_specs import EDICTS, NO_EDICT

MACRO_KEY = "b"                                  # topbar.gui: the button's shortcut; it toggles
MACRO_BUTTON = "topbar/open_build_interface_button"
MACRO_PARKED_X = -20                             # hidden at x = -400, slides to 0 in 250 ms
STATES_BUTTON = MACRO + "/states_button"         # a check box; never its key "9" (Decisions in the country view)
STATES_TABS = MACRO + "/states_header/tabs_gridbox"
EDICT_TAB_SPRITE = "gfx_macro_states_tab_edict"
STATE_PAGE = MACRO + "/states_tab_edicts"        # its own visible flag says which page is up
STATE_LIST = STATE_PAGE + "/listbox"
EDICTS_ANYWHERE = "//" + EDICTS_WINDOW           # a child of the macro builder or a window of its own: not known
DIALOG_TITLE = "confirm state edict"
SWITCHED_PL = "Twoje okno budowy zostało na karcie edyktów"

CAP_EDICTS = 120
STAGE_S = 4.0              # s for one stage (the builder, its page, the rows, the edict list): unmeasured, so short
READ_S = 12.0              # s for a whole read; putting the screen back comes on top
TRIES = 2                  # reads while waiting for something to show
MAX_WHEEL = 12
EDICT_MONTHS = 12          # defines.lua NEconomy.EDICTS_DURATION_MONTHS

# windows on the left that opening the macro builder would close: a read leaves them alone
IN_THE_WAY = {PROVINCEVIEW: "okno prowincji", SINGLE_UNIT: "zaznaczoną armię", MULTI_UNIT: "zaznaczone armie",
              "estate_privileges_window": "okno przywilejów", "parliament_window": "okno parlamentu"}
HINT_PL = ("Nie powtarzaj tego odczytu. Poproś gracza, żeby sam otworzył w grze okno budowy (klawisz B), potem stany "
           "i kartę edyktów, i dał znać. Dopiero wtedy wywołaj game_edicts jeszcze raz.")
BY_HAND_PL = "Powiedz graczowi, żeby ustawił edykt sam: okno budowy (klawisz B), stany, karta edyktów."
GIVE_UP_PL = f"To już kolejna nieudana próba, więc nie czytaj edyktów więcej w tej grze i nie proś o otwieranie okien. {BY_HAND_PL}"
RULE_PL = ("Zasada: jeden edykt na stan, podnosi utrzymanie tego stanu o 200%, przez 12 miesięcy nie da się go zmienić "
           "ani zdjąć.")


def state_name(text: Any) -> str:
    return re.sub(r"^(State|Territory) of ", "", ui_reader.clean_text(str(text or "")), flags=re.I).strip()


def no_edict(text: Any) -> bool:
    """ "No Edict!" (the macro builder, the removing row of the list), "No Current Edict" (province view), ""."""
    return re.sub(r"[^a-z ]", "", fold(text)).strip() in ("", "no edict", "no current edict")


def edict_effect(name: str) -> str:
    return next((effect for title, effect in EDICTS.values() if fold(title) == fold(name)), "")


def edict_pl(name: str) -> str:
    effect = edict_effect(name)
    return f"{name} ({effect})" if effect else name


@dataclass
class StateRow:
    index: int
    state: str
    edict: str                 # "" = none
    since: str                 # "3m", "2y"
    button: str | None
    visible: bool
    enabled: bool
    mid: float | None = None   # the row's middle y (client px)

    @property
    def locked(self) -> bool | None:
        """Younger than 12 months. None when the text does not say."""
        if not self.edict:
            return False
        m = re.fullmatch(r"\s*(?:(\d+)y)?\s*(?:(\d+)m)?\s*(?:(\d+)d)?\s*", self.since)
        if not m or not any(m.groups()):
            return None
        return int(m.group(1) or 0) * 12 + int(m.group(2) or 0) < EDICT_MONTHS

    def line(self) -> str:
        if not self.edict:
            return f"- {self.state}: brak edyktu"
        lock = {True: ", jeszcze zablokowany (12 miesięcy od wydania)", False: ", można zmienić", None: ""}[self.locked]
        return f"- {self.state}: {edict_pl(self.edict)}, od {self.since or '?'}{lock}"


@dataclass
class Choice:
    index: int
    name: str                  # "" = the row that removes the edict
    effect: str
    button: str
    point: tuple[int, int] | None
    visible: bool
    enabled: bool

    def line(self) -> str:
        key = next((k for k, (title, _) in EDICTS.items() if fold(title) == fold(self.name)), None)
        return (f"- {edict_pl(self.name)}" + (f" [{key}]" if key else "") + (f" | {self.effect}" if self.effect else "")
                + ("" if self.enabled else " [niedostępny]"))


@dataclass
class _Screen:
    """What the player had on screen, to be put back."""

    map_mode: Any
    builder: bool = False      # the macro builder was open
    parked: bool = False       # closed, but the tree listed it (beside the screen)
    listed: bool = False       # an edict list was open
    opened: bool = False       # this run opened one
    country: bool = False      # the country view was open, and not left by our previous step
    touched: bool = False      # this run pressed something
    switched: bool = False     # the player's own builder went to the edict page


class Edicts(CountrySetup):
    def __init__(self, procs: Any) -> None:
        super().__init__(procs)
        self.screen = _Screen(None)

    async def call(self, name: str, args: Mapping[str, Any]) -> ToolOutcome:
        if name == "game_edicts":
            return await self.edicts(args.get("state"))
        return await self.edict_set(args["state"], args["edict"], bool(args.get("replace")))

    # ================================================================ the macro builder

    async def _nodes(self, run: _Run, selector: str, depth: int) -> list[dict[str, Any]]:
        """An all=true tree read, once more when nothing is there yet."""
        nodes = await run.tree(selector, depth=depth, every=True)
        if not nodes:
            await run.wait(WAIT_SHORT)
            nodes = await run.tree(selector, depth=depth, every=True)
        return nodes

    @staticmethod
    def _slid_in(node: Mapping[str, Any] | None) -> bool:
        rect = _rect(node)
        return node is not None and (rect is None or rect[0] > MACRO_PARKED_X)

    async def _builder_shown(self, run: _Run, tries: int = 1) -> bool:
        """The macro builder is there and has slid in."""
        for attempt in range(tries):
            if self._slid_in(next(iter(await run.tree(MACRO, depth=0)), None)):
                return True
            if attempt + 1 < tries:
                await run.wait(WAIT_OPEN)
        return False

    async def _open_states(self, run: _Run, reading: bool) -> list[StateRow]:
        """The macro builder on the edict page, and its rows. ``reading``: refuses instead of closing or
        switching something the player has open."""
        run.within(STAGE_S)
        screen = self.screen = _Screen((await run.call("tongs_state")).get("map_mode"))
        run.undo = lambda: self._put_back(run)
        roots = run.roots
        for window, what_pl in IN_THE_WAY.items() if reading else ():
            if window in roots and await self.p._node_drawn(run, roots[window]):
                raise _Fail(f"Nie otwieram listy edyktów, bo zamknąłbym {what_pl}.", f"{window} is open")
        if reading:
            self.p.seen.edicts_failed += 1  # until the list of states is read
        screen.builder = self._slid_in(roots.get(MACRO))
        screen.parked = MACRO in roots and not screen.builder
        screen.listed = (screen.builder or EDICTS_WINDOW in roots) and await self._edict_window(run) is not None
        if not await self._page_shown(run):
            if reading and screen.builder:
                raise _Fail("Okno budowy jest otwarte na innej karcie niż edykty.", f"{STATE_PAGE} not shown")
            screen.touched, screen.switched = True, screen.builder
            await self._leave_country_view(run, roots)
            await self._open_page(run)
        run.within(STAGE_S)
        return await self._states(run)

    async def _leave_country_view(self, run: _Run, roots: Mapping[str, Any]) -> None:
        """It covers the left edge. The player's own is opened again at the end, one of our steps left is not."""
        if COUNTRYVIEW not in roots or not await self.p._country_drawn(run, roots):
            return
        self.screen.country = self.p._kept_view() is None
        await self.p._leave_country(run, next((v for v in roots if v != COUNTRYVIEW and v in COUNTRY_VIEWS), None), False)
        run.cleanup = False

    async def _page_shown(self, run: _Run) -> bool:
        return self.screen.builder and bool(await run.tree(STATE_PAGE, depth=0))

    async def _open_page(self, run: _Run) -> None:
        if not self.screen.builder:
            run.within(STAGE_S)
            if not (await run.key(MACRO_KEY) and await self._builder_shown(run, TRIES)):
                await run.click(MACRO_BUTTON, "okno budowy (młotek pod herbem)", retry=False)
                if not await self._builder_shown(run, TRIES):
                    raise _Fail("Nie otworzyło się okno budowy (młotek pod herbem).", f"{MACRO} not shown")
        run.within(STAGE_S)
        if await run.tree(STATE_PAGE, depth=0):
            return
        boxes = await run.find_all(STATES_BUTTON, limit=2)
        if not boxes:
            raise _Fail("Nie widzę zakładki stanów w oknie budowy.", "states_button missing")
        if boxes[0].get("checked") is not True:
            await run.click(STATES_BUTTON, "zakładka stanów", retry=False)
            await run.wait(WAIT_SHORT)
        run.within(STAGE_S)
        entries = _rows(await self._nodes(run, STATES_TABS, depth=2), "tab_entry")
        sprites = [str((_child(e, "button") or {}).get("sprite") or "").lower() for e in entries]
        if EDICT_TAB_SPRITE not in sprites:
            raise _Fail("Nie widzę karty edyktów w oknie budowy.", f"tab sprites {sprites}")
        entry = entries[sprites.index(EDICT_TAB_SPRITE)]
        await self._click_row(run, str((_child(entry, "button") or {}).get("path")), _index(entry),
                              [_index(e) for e in entries if _visible(e)], "karta edyktów", segment="tab_entry")
        await run.wait(WAIT_SHORT)
        if not await self.p._drawn(run, STATE_PAGE, TRIES):
            raise _Fail("Karta edyktów się nie otworzyła.", "states_tab_edicts not shown")

    async def _put_back(self, run: _Run) -> list[str]:
        """Closes what this run opened and shows again what it closed. Returns the windows left open."""
        run.cleanup = True
        screen = self.screen
        if run.broken or not screen.touched:
            return []
        try:
            window = await self._edict_window(run) if screen.opened else None
            if window:
                await run.click(f"{window}/close_edicts_button", "zamknij listę edyktów", soft=True, retry=False)
            left = [] if screen.builder else await self._hide_builder(run)
            mode = (await run.call("tongs_state")).get("map_mode") if screen.map_mode is not None else None
            if mode not in (None, screen.map_mode):
                await run.call("tongs_map_mode", {"mode": str(screen.map_mode)})
            if screen.country:
                await self.p._show_country(run)
            return left
        except _RegistryBroken:
            return []  # the caller answers with the one message for it
        except _Fail as f:
            run.trace.append(f"cleanup: {f.detail or f.message_pl}")
            return [CLEANUP_UNKNOWN]

    async def _hide_builder(self, run: _Run) -> list[str]:
        """Closes the builder this run opened. The key toggles, so it is pressed only when the builder is there:
        shown, or listed now and not before (its rect may not say what we think)."""
        if not await self._builder_shown(run) and (self.screen.parked or MACRO not in await self.p._roots(run)):
            return []
        if await run.key(MACRO_KEY):
            await run.wait(WAIT_OPEN)  # slides out in 250 ms
            if not await self._builder_shown(run):
                return []
        await run.click(f"{MACRO}/close_button", "zamknij okno budowy", soft=True, retry=False)
        await run.wait(WAIT_OPEN)
        return [MACRO] if await self._builder_shown(run) else []

    # ================================================================ the states

    async def _states(self, run: _Run) -> list[StateRow]:
        rows = []
        for node in _rows(await self._nodes(run, STATE_LIST, depth=3), "states_tab_edicts_entry"):
            name = state_name((_child(node, "state_name") or {}).get("text"))
            if not name:
                continue
            edict = ui_reader.clean_text((_child(node, "current_edict") or {}).get("text"))
            button = _child(node, "pick_edict")
            rect = _rect(node)
            rows.append(StateRow(
                index=_index(node), state=name, edict="" if no_edict(edict) else edict, since=_text(_child(node, "time")),
                button=str(button["path"]) if button and button.get("path") else None, visible=_visible(node),
                enabled=_enabled(button), mid=rect[1] + rect[3] / 2 if rect else None,
            ))
        if not rows:
            raise _Fail("Nie widzę listy stanów z edyktami.", "no states_tab_edicts_entry")
        return rows

    @staticmethod
    def _match_state(rows: list[StateRow], wanted: str) -> StateRow:
        found = [r for r in rows if fold(r.state) == fold(state_name(wanted))]
        if len(found) != 1:
            raise _Fail(f"Nie mam stanu „{wanted}”. Twoje stany: {', '.join(r.state for r in rows)}.",
                        "state not in the macro builder's list")
        return found[0]

    async def _reveal_state(self, run: _Run, state: str, scroll: bool) -> tuple[StateRow, list[int]]:
        """The state's row inside the list's frame. A smoothListbox scrolls by pixels, so rows outside it may still
        say visible: judged by rect, moved with the wheel (measured for the estates list, the same kind).
        Returns (row, indices of the rows that say visible)."""
        lists = await run.find_all(STATE_LIST, limit=1)
        frame, centre = (_rect(lists[0]), _point(lists[0])) if lists else (None, None)
        for _ in range(MAX_WHEEL):
            rows = await self._states(run)
            row = self._match_state(rows, state)
            above = frame is not None and row.mid is not None and row.mid < frame[1] + 10
            below = frame is not None and row.mid is not None and row.mid > frame[1] + frame[3] - 10
            if row.visible and not above and not below:
                return row, [r.index for r in rows if r.visible]
            if centre is None or not scroll:
                break
            await run.call("tongs_scroll", {"steps": 3 if above else -3, "x": centre[0], "y": centre[1]})
            await run.wait(WAIT_SHORT)
            run.within(STAGE_S)
        raise _Fail(f"Stan {state} jest poza widoczną częścią listy.", f"row out of {STATE_LIST}")

    # ================================================================ the list of edicts

    async def _edict_window(self, run: _Run, tries: int = 1) -> str | None:
        """Path of the open edict list, wherever the game hangs it."""
        for attempt in range(tries):
            found = await run.find(EDICTS_ANYWHERE, limit=3)
            if found:
                return str(found[0].get("path") or EDICTS_WINDOW)
            if attempt + 1 < tries:
                await run.wait(WAIT_SHORT)
        return None

    async def _open_choices(self, run: _Run, state: str, states: list[str], scroll: bool) -> tuple[str, bool]:
        """Opens the edict list of one state. Returns (its path, whether its title names the state)."""
        run.within(STAGE_S)
        stale = await self._edict_window(run) if self.screen.listed else None
        if stale:
            await run.click(f"{stale}/close_edicts_button", "zamknij listę edyktów", soft=True, retry=False)
            await run.wait(WAIT_SHORT)
        row, shown = await self._reveal_state(run, state, scroll)
        if not row.button or not row.enabled:
            raise _Fail(f"Gra nie pozwala teraz wybrać edyktu dla stanu {state}.", "pick_edict missing or disabled")
        self.screen.touched = self.screen.opened = True
        await self._click_row(run, row.button, row.index, shown, f"wybór edyktu: {state}",
                              segment="states_tab_edicts_entry")
        await run.wait(WAIT_SHORT)
        run.within(STAGE_S)
        window = await self._edict_window(run, TRIES)
        if window is None:
            raise _Fail("Nie otworzyła się lista edyktów.", f"{EDICTS_WINDOW} not shown")
        title = await run.text(f"{window}/edicts_list_title") or ""
        return window, self._names(title, state, states, "Otworzyła się lista edyktów innego stanu")

    @staticmethod
    def _names(text: str, state: str, states: list[str], wrong_pl: str) -> bool:
        """The game's text names this state. Another of our states in it, and not ours, stops the step."""
        if says(text, state, states):
            return True
        other = next((s for s in states if says(text, s, states)), None)
        if other:
            raise _Fail(f"{wrong_pl} ({other}), a nie {state}. Niczego nie zmieniłem.", f"text {text!r}")
        return False

    async def _choices(self, run: _Run, window: str) -> list[Choice]:
        out = []
        for node in _rows(await self._nodes(run, f"{window}/edicts_listbox", depth=2), "state_edict_entry"):
            button = _child(node, "select_edicts_button")
            if button is None or not button.get("path"):
                continue
            name = ui_reader.clean_text(button.get("text"))
            out.append(Choice(
                index=_index(node), name="" if no_edict(name) else name,
                effect=ui_reader.clean_text((_child(node, "edicts_eff") or {}).get("text")), button=str(button["path"]),
                point=_point(button), visible=_visible(node), enabled=_enabled(button),
            ))
        if not out:
            raise _Fail("Lista edyktów jest pusta.", "no state_edict_entry")
        return out

    # ================================================================ game_edicts

    async def edicts(self, state: str | None) -> ToolOutcome:
        async def body(run: _Run) -> ToolOutcome:
            notes: list[str] = []
            choices: list[Choice] = []
            target: StateRow | None = None
            cost = ""
            seen = self.p.seen
            run.ends_in(READ_S)
            try:
                rows = await self._open_states(run, reading=True)
            except _Fail as f:
                await self._put_back(run)
                return _failure(f.message_pl, f.detail, run, [HINT_PL if seen.edicts_failed < 2 else GIVE_UP_PL])
            seen.states, seen.edicts_failed = rows, 0
            try:
                target = self._match_state(rows, state) if state else \
                    next((r for r in rows if r.locked is False and r.enabled and r.visible), rows[0])
            except _Fail as f:
                notes.append(f.message_pl)
            try:
                if target is not None:
                    choices, cost = await self._offer(run, target, rows, with_cost=bool(state))
            except _RegistryBroken:
                raise
            except _Fail as f:
                seen.edicts_failed = 1  # a proposal would only send the model back here (``proposals._edict``)
                notes.append(f"Edyktów do wyboru nie odczytałem: {f.message_pl} Nie powtarzaj tego odczytu. {BY_HAND_PL}")
            if choices and target is not None and not target.locked:
                seen.edicts = [c for c in choices if c.name]
            left = await self._put_back(run)
            lines = [f"Edykty w stanach ({len(rows)}):", *(r.line() for r in rows)]
            if choices and target is not None:
                lines.append(f"Edykty do wyboru (lista dla stanu {target.state}):")
                lines += [c.line() for c in choices if c.name]
            lines.append(RULE_PL)
            if cost and target is not None:
                lines.append(f"Dokładny koszt w stanie {target.state} (tekst gry): {_one_line(cost, 300)}")
            if left:
                notes.append(f"Zostały otwarte okna: {', '.join(left)}.")
            return _outcome(lines + notes, "Sprawdziłem edykty")

        return await self.p._guarded(CAP_EDICTS, body, acts=True)

    async def _offer(self, run: _Run, target: StateRow, rows: list[StateRow],
                     with_cost: bool) -> tuple[list[Choice], str]:
        """(edicts on the target's list, the game's own words about the cost of one of them). A list the player has
        open is read as it is, and his own macro builder is not scrolled."""
        states = [r.state for r in rows]
        if self.screen.listed:
            window = await self._edict_window(run) or EDICTS_WINDOW
            title = await run.text(f"{window}/edicts_list_title") or ""
            self._names(title, target.state, states, "W grze jest otwarta lista edyktów innego stanu")
        else:
            window, _ = await self._open_choices(run, target.state, states, scroll=not self.screen.builder)
        choices = await self._choices(run, window)
        free = next((c for c in choices if c.name and c.enabled and c.visible and fold(c.name) != fold(target.edict)), None)
        if not with_cost or free is None:
            return choices, ""
        try:
            run.within(STAGE_S)
            return choices, await run.tooltip_at(free.point)
        except _RegistryBroken:
            raise
        except _Fail:
            return choices, ""

    # ================================================================ game_edict_set

    async def edict_set(self, state: str, edict: str, replace: bool = False,
                        expect: Mapping[str, str] | None = None) -> ToolOutcome:
        wanted = "" if edict == NO_EDICT else EDICTS[edict][0]

        async def body(run: _Run) -> ToolOutcome:
            facts: list[str] = []
            try:
                before = await self._open_states(run, reading=False)
                row = self._match_state(before, state)
                if expect is not None and fold(row.edict) != fold(expect["before"]):
                    raise _moved_on(f"w stanie {row.state} jest teraz edykt {row.edict}" if row.edict else
                                    f"w stanie {row.state} nie ma już edyktu", f"current_edict {row.edict!r}")
                if fold(row.edict) == fold(wanted):
                    await self._put_back(run)
                    have = f"ma już edykt {edict_pl(row.edict)}" if wanted else "nie ma żadnego edyktu"
                    return _outcome([f"Stan {row.state} {have}, niczego nie zmieniałem."], f"Sprawdziłem edykt: {row.state}")
                if row.edict and wanted and not replace and expect is None:
                    raise _Fail(f"Stan {row.state} ma już edykt {edict_pl(row.edict)}. Zastąpię go tylko, gdy gracz "
                                "wyraźnie się na to zgodzi (replace: true).", "occupied, replace not set")
                await self._pick(run, row, wanted, [r.state for r in before], facts)
                after = await self._verify(run, before, row.state, wanted)
            except _Fail as f:
                await self.p._cancel(run)
                left = await self._put_back(run)
                return _failure(f.message_pl, f.detail, run, facts + self._left_lines(left))
            left = await self._put_back(run)
            old, now = (edict_pl(r.edict) if r.edict else "brak edyktu" for r in (row, after))
            head = f"Wydałem edykt {wanted} w stanie {row.state}" if wanted else \
                f"Zdjąłem edykt {row.edict} ze stanu {row.state}"
            lines = [f"{head}.", f"Edykt stanu {row.state}: {old} → {now}.", *facts]
            if wanted:
                lines.append("Przez 12 miesięcy gra nie pozwoli go zmienić ani zdjąć.")
            return _outcome(lines + self._left_lines(left), head + (f". {SWITCHED_PL}" if self.screen.switched else ""))

        return await self.p._guarded(CAP_EDICTS, body, acts=True)

    def _left_lines(self, left: list[str]) -> list[str]:
        """What is not on the screen as the player had it."""
        return ([f"Zostały otwarte okna: {', '.join(left)}."] if left else []) + \
            ([f"{SWITCHED_PL}."] if self.screen.switched else [])

    async def _pick(self, run: _Run, row: StateRow, wanted: str, states: list[str], facts: list[str]) -> None:
        """Chooses the edict on the state's list and agrees when the game asks about exactly that."""
        window, titled = await self._open_choices(run, row.state, states, scroll=True)
        shown: list[int] = []
        names: list[str] = []

        async def read() -> list[Choice]:
            run.within(STAGE_S)
            rows = await self._choices(run, window)
            shown[:] = [c.index for c in rows if c.visible]
            names[:] = [c.name for c in rows if c.name]
            return rows

        pick = await self._reveal(run, f"{window}/edicts_listbox", read,
                                  lambda cs: next((c for c in cs if fold(c.name) == fold(wanted)), None))
        what = f"wydać edyktu {wanted}" if wanted else f"zdjąć edyktu {row.edict}"
        if pick is None:
            raise _Fail(f"Nie mogę {what} w stanie {row.state}: nie ma tego na liście. Dostępne: {', '.join(names) or 'nic'}.",
                        f"choices: {names}")
        if not pick.enabled:
            raise _not_allowed(f"Gra nie pozwala teraz {what} w stanie {row.state}", await run.tooltip_at(pick.point), facts,
                               "select_edicts_button disabled")
        run.picks(CONFIRM)
        await self._click_row(run, pick.button, pick.index, shown, wanted or "zdjęcie edyktu", segment="state_edict_entry")
        run.within(None)
        asked = await self._asked(run, CONFIRM)
        if asked is None:  # whether the game always asks is not measured: the list of states tells what it did
            facts.append("Po wyborze edyktu nie pojawiło się okno potwierdzenia.")
            return
        title, desc = asked
        self._check_dialog(title, desc, row.state, wanted, states, names, titled)
        facts.append(f"Okno gry: {_one_line(ui_reader.clean_text(desc, one_line=False, limit=None), 400)}")
        await run.confirm(CONFIRM, "Ok w oknie edyktu", "Okno potwierdzenia edyktu nie zamknęło się po kliknięciu Ok.",
                          expect=desc)

    def _check_dialog(self, title: str, desc: str, state: str, wanted: str, states: list[str], edicts: list[str],
                      titled: bool) -> None:
        """Enacting names the edict and the state. Removing names neither, so then the list must have named the state."""
        asked = fold(desc).split(" will grant ")[0]  # the effects below may name anything
        if fold(title) != DIALOG_TITLE:
            raise _Fail("Gra pyta o coś innego niż edykt.", f"DefaultConfirm title {title!r}")
        named = self._names(asked, state, states, "Gra pyta o edykt innego stanu")
        if not (says(asked, "enacting") and says(asked, wanted, edicts) if wanted else
                says(asked, "removing the current edict")):
            raise _Fail(f"Gra pyta o inny edykt niż {wanted or 'zdjęcie edyktu'}.", f"description {desc!r}")
        if not (named or (titled and not wanted)):
            raise _Fail(f"Nie mam pewności, że to edykt stanu {state}.", f"description {desc!r}")

    async def _verify(self, run: _Run, before: list[StateRow], state: str, wanted: str) -> StateRow:
        """The list again, by name (it may be sorted by edict): our state has it, no other state changed."""
        was = {r.state: r.edict for r in before}
        for attempt in range(POLL_TRIES):
            rows = await self._states(run)
            other = next((r for r in rows if r.state != state and r.state in was and fold(r.edict) != fold(was[r.state])), None)
            if other is not None:
                raise _Fail(f"Zmienił się edykt innego stanu: {other.state} ({other.edict or 'brak'}). Sprawdź go w grze.",
                            f"was {was[other.state]!r}")
            mine = next((r for r in rows if r.state == state), None)
            if mine is not None and fold(mine.edict) == fold(wanted):
                run.took()
                return mine
            if attempt + 1 < POLL_TRIES:
                await run.wait(WAIT_OPEN)
        raise _Fail(f"Wybrałem edykt, ale gra nie pokazuje zmiany w stanie {state}.",
                    f"current_edict {mine.edict if mine else None!r}")
