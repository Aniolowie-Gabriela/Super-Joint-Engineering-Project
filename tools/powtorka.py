"""Pytania testera zadane jeszcze raz, bez gry: odczyty podstawia nagranie z ``test.jsonl``.

    python tools/powtorka.py lista PACZKA.zip                    numery pytań, oceny i notatki testera
    python tools/powtorka.py pokaz PACZKA.zip --nr 34            co naprawdę poszło do modelu przy tym pytaniu
    python tools/powtorka.py powtorz PACZKA.zip --nr 34 --na-sucho    kontekst tego pytania, bez wysyłania
    python tools/powtorka.py powtorz PACZKA.zip --test           pytania z listy testu po zmianach (płatne)

``powtorz`` bez ``--na-sucho`` pyta prawdziwy model kluczem Supportera i kosztuje zwykle 0,05-0,25 USD za pytanie;
``--limit-usd`` kończy przed następnym pytaniem. Wcześniejsza rozmowa z tej samej sesji idzie z nagrania.

Odczytu, którego nikt nie nagrał, skrypt nie zmyśla: model dostaje odmowę, a raport wymienia, czego zabrakło.
Prawdziwe są tylko pliki gry (gdy gra jest na tym komputerze) i notatki z paczki sprzed tego pytania.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PRICES = {"claude-sonnet-5-6": (2.0, 10.0, 0.10), "claude-opus-5-6": (4.0, 20.0, 0.20)}
"""USD za milion tokenów: wejście, wyjście, odczyt z pamięci podręcznej. Zapis: 1,25x wejścia, na godzinę 2x."""
FILE_TOOLS = ("game_files_search", "game_file_read")
IGNORED_ARGS = ("keep_open", "max_lines")   # nie zmieniają tego, co odczyt mówi
HIDDEN = "include_hidden"
"""Zwykły odczyt nie liczy ukrytych elementów, więc nie zastąpi takiego z nimi. Odwrotnie tak: ukryte są oznaczone."""
WINDOW_TOOLS = ("game_events", "game_ui_windows", "game_ui_read", "game_tooltip", "game_open_view", "game_alerts",
                "game_alert_open", "game_parliament_issues", "game_screenshot")
"""Mówią, co było na ekranie w tamtej chwili. Przy innym pytaniu, choćby data w grze była ta sama, to już nieprawda."""
ANOTHER = "[Nagrane przy wcześniejszym pytaniu z tego samego dnia w grze: gracz mógł to już zmienić.]\n"
LATER = "[Nagrane przy późniejszym pytaniu z tego samego dnia w grze: gracz mógł tego jeszcze nie zrobić.]\n"
OVERVIEW, STATE, HISTORY = "game_country_overview", "game_state", "campaign_history"
BRIEF = ("Kraj:", "Wojny:", "Rywale:", "Dyplomacja:", "Przypomnienia gry")
"""Linijki raportu o kraju, które program odczytuje bez otwierania okien."""
CROWN = re.compile(r"^Ziemie korony(?: \(Crown Land\))?: (?:[^→\n]*→ )?([\d.]+%)", re.M)
"""Ziemia korony w odczycie stanów i po zmianie w grze („30% → 35%”)."""
LISTS = ("[Ustalenia z graczem", "[Lista ustaleń", "[Twoje wcześniejsze rady")
"""Początki bloków, w których program podaje ustalenia i rady."""


# ----------------------------------------------------------------------- nagranie

@dataclass
class Turn:
    nr: int                       # numer na liście, wspólny dla całej paczki
    raw: dict[str, Any]
    score: int | None = None
    note: str = ""
    talk: int = 0                 # która to rozmowa w tej sesji (każde „Nowa rozmowa” zaczyna kolejną)
    campaign: int = 0             # która kampania: jej zmianę program rozpoznaje sam

    @property
    def session(self) -> str:
        return self.raw["session"]

    @property
    def question(self) -> str:
        return self.raw["question"]

    @property
    def country(self) -> str:
        return self.raw.get("game", "").partition(" · ")[0]

    @property
    def date(self) -> str:
        return self.raw.get("game", "").partition(" · ")[2]

    @property
    def said(self) -> str:
        spoken = self.raw.get("spoken")
        return f"<glos>{spoken}</glos>\n\n{self.raw['answer']}" if spoken else self.raw["answer"]


@dataclass
class Recording:
    turns: list[Turn]
    notes: dict[str, str] = field(default_factory=dict)     # wiedza/*.md
    saved_at: dict[str, str] = field(default_factory=dict)  # notatka -> kiedy powstała
    requests: list[dict[str, Any]] = field(default_factory=list)

    def before(self, turn: Turn) -> list[Turn]:
        """Wcześniejsze pytania z tej samej kampanii (inny kraj to już inna)."""
        found: list[Turn] = []
        for other in self.turns:
            if other.session == turn.session and other.nr < turn.nr:
                found = [] if (other.country, other.campaign) != (turn.country, turn.campaign) else [*found, other]
        return [t for t in found if t.raw["result"] == "TurnFinished"]

    def asked(self, turn: Turn) -> list[str] | None:
        """Bloki, które program naprawdę wysłał z tym pytaniem. ``None``: paczka ich nie nagrała."""
        sent = next((r for r in self.requests if (r["session"], r["turn"]) == (turn.session, turn.raw["turn"])), None)
        last = sent["body"]["messages"][-1] if sent else None
        if not isinstance(last, dict) or not isinstance(last["content"], list):
            return None
        return [block["text"] for block in last["content"] if block.get("type") == "text"]

    def tag(self, turn: Turn) -> str:
        for other in sorted(self.turns, key=lambda t: abs(t.nr - turn.nr)):
            if other.country == turn.country:
                for read in other.raw["reads"]:
                    if m := re.match(r"Stan kraju ([A-Z][A-Z0-9]{2})", read["text"]):
                        return m[1]
        return ""


def _entries(text: str) -> list[dict[str, Any]]:
    """Linijki pliku .jsonl. Ucięta (komputer zgasł w trakcie zapisu) nie psuje reszty."""
    found = []
    for line in text.split("\n"):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            found.append(entry)
    return found


def load(path: Path) -> Recording:
    """Paczka testera (ZIP) albo folder z jej zawartością."""
    if path.is_dir():
        files = {f.relative_to(path).as_posix(): f for f in path.rglob("*") if f.is_file()}
        read = lambda name: files[name].read_text(encoding="utf-8", errors="replace")   # noqa: E731
        names = list(files)
    else:
        with ZipFile(path) as archive:
            names = archive.namelist()
            texts = {n: archive.read(n).decode("utf-8", "replace") for n in names if n.endswith((".jsonl", ".md"))}
        read = texts.__getitem__
    rows = _entries(read("test.jsonl"))
    said = {(r["kind"], r["session"], r["turn"]): r.get("value") for r in rows if r["kind"] in ("score", "note")}
    begun: Counter[tuple[str, str]] = Counter()
    for row in rows:
        begun[row.get("session", ""), row["kind"]] += 1
        row["talk"], row["campaign"] = (begun[row.get("session", ""), kind] for kind in ("new_conversation", "other_campaign"))
    turns = [Turn(n, r, said.get(("score", r["session"], r["turn"])), said.get(("note", r["session"], r["turn"])) or "",
                  r["talk"], r["campaign"])
             for n, r in enumerate((r for r in rows if r["kind"] == "turn"), 1)]
    found = Recording(turns, {n.removeprefix("wiedza/"): read(n) for n in names if re.fullmatch(r"wiedza/[^/]+\.md", n)})
    if "wiedza/cache/odpowiedzi.jsonl" in names:
        for entry in _entries(read("wiedza/cache/odpowiedzi.jsonl")):
            if entry.get("note_id"):
                found.saved_at.setdefault(entry["note_id"], entry["saved_at"])
    if "zapytania.jsonl" in names:
        from eu4_supporter.api_log import read_requests
        found.requests = list(read_requests(read("zapytania.jsonl").split("\n")))
    return found


# ----------------------------------------------------------------------- gra z nagrania

RENAMED = {"game_sejm_issues": "game_parliament_issues", "game_sejm_debate": "game_parliament_debate"}
"""Nazwy narzędzi z paczek nagranych przed zmianą nazwy."""
OLD_TITLES = {"Brak debaty w Sejmie": "No Debate in Parliament", "Za mało miejsc w Sejmie": "Too few Seats in Parliament",
              "Brak debaty w parlamencie": "No Debate in Parliament", "Za mało miejsc w parlamencie": "Too few Seats in Parliament",
              "Możesz zwołać zgromadzenie stanów": "You can summon a Diet"}


def _with_english(names: str) -> str:
    """Dawne raporty miały same polskie nazwy przypomnień, a program rozpoznaje je po tytule z gry."""
    from eu4_supporter.game.procedures import ALERT_FRAMES, ALERT_TITLES_PL, _alert_key
    titles = {ALERT_TITLES_PL[key]: title.rstrip(".") for title in ALERT_FRAMES.values() if (key := _alert_key(title)) in ALERT_TITLES_PL}
    titles |= OLD_TITLES
    return "; ".join(f"{name} ({titles[name]})" if name in titles else name for name in names.split("; "))


def _renamed(text: str) -> str:
    """Dawne odczyty mówiły „Sejm” o parlamencie każdego kraju."""
    for old, new in (("Okno Sejmu", "Okno parlamentu"), ("w Sejmie", "w parlamencie"), ("Sejm: ", "Parlament (Parliament): ")):
        text = text.replace(old, new)
    return text


def _filled(text: str, reads: list[dict[str, Any]]) -> str:
    """Raport ze starej wersji z tym, co dzisiejszy program odczytuje sam, a tester miał nagrane w innych odczytach tego
    pytania: koszt fortów i suwaków z okna gospodarki, technologia z jej okna albo podpowiedzi, debata z okna parlamentu."""
    seen = "\n".join(read["text"] for read in reads if not read["error"])
    forts = re.search(r'name "Fort Maintenance"(?:, |\n[^\n]*?)value "([\d.]+)"', seen)
    if forts and "utrzymanie fortów" not in text:
        text = re.sub(r"^(Budżet miesięczny: .+)\.$", rf"\1, utrzymanie fortów {forts[1]}.", text, flags=re.M)
    for name, cost in re.findall(r'/countryeconomyview_listitem\[\d+\]/(?:: )?name "([^"]+)"(?:, |\n[^\n]*?)value "([\d.]+)"', seen):
        text = re.sub(rf"^(Budżet \(suwaki.*?\b{re.escape(name)}(?: \([^)]*\))? [\d.]+%)(?! \()", rf"\1 ({cost})", text, flags=re.M)
    levels = {kind[1].upper(): str(int(level[1]) - 1) for read in reads if read["tool"] == "game_tooltip"
              and (kind := re.search(r"_(adm|dip|mil)_tech/", str(read["input"].get("selector"))))
              and (level := re.match(r"[^\n]*\((\d+)\)\n", read["text"]))}
    levels |= {kind.upper(): level + (f" ({extra})" if extra else "") for kind, level, extra in   # okno zna też dopłatę
               re.findall(r'_table_(adm|dip|mil)_tech/[^\n]*?current_tech_level "(\d+)"(?:[^\n]*?time_value "([^"]*)")?', seen)}
    if levels and "Technologia (" not in text:
        text += "\nTechnologia (poziom): " + ", ".join(f"{kind} {level}" for kind, level in levels.items()) + "."
    if '"Debated Issue: ' in seen:   # przypomnienie o braku debaty gra wtedy zdejmuje, o brakujących miejscach nie
        text = re.sub(r"^((?:Sejm|Parlament \(Parliament\)): .*?)brak debaty", r"\1debata trwa", text, flags=re.M)
        text = re.sub(r"^(Przypomnienia gry \(\d+\): )(.*)\.$", lambda m: m[1] + ("; ".join(
            name for name in m[2].split("; ") if not name.startswith("Brak debaty w ")) or "brak") + ".", text, flags=re.M)
    return text


def _parliament(reads: list[dict[str, Any]]) -> str:
    """Odczyt parlamentu z okna, które tester miał otwarte: takie linijki, jakie dałby dzisiejszy program."""
    from eu4_supporter.game.country_setup import SEAT_PRICES, CountrySetup, Parliament, Seat
    window = next((read["text"] for read in reads if read["tool"] == "game_ui_read"
                   and str(read["input"].get("selector")) == "parliament_window" and not read["error"]), "")
    if not window:
        return ""
    said = lambda name: found[1] if (found := re.search(rf'\b{name} "([^"]*)"', window)) else ""   # noqa: E731
    state = Parliament(said("title"), said("num_seats"), said("current_issue"), said("chance_to_win"), said("chance_to_end"),
                       False, False, None, said("current_issue_effect"))
    seats = [Seat(int(nr), province, wants, not off) for nr, wants, off, province in
             re.findall(r'seat_entry\[(\d+)\]/bribe_button "([^"]*)"( \[wyłączony\])? — (.+)', window)]
    return "\n".join([*CountrySetup._parliament_lines(state), *CountrySetup._seats_lines(state, seats),
                      *([SEAT_PRICES] if state.current else [])])


def _key(tool: str, args: dict[str, Any]) -> tuple[str, str]:
    said = {k: str(v).casefold() for k, v in args.items() if k not in IGNORED_ARGS}
    return RENAMED.get(tool, tool), json.dumps(said, sort_keys=True, ensure_ascii=False)


def state_values(text: str) -> dict[str, str]:
    """Pola stanu gry z raportu o kraju, pod nazwami z ``state.FIELDS``."""
    from eu4_supporter.state import FIELDS
    found: dict[str, str] = {}
    for line in text.split("\n"):
        name, _, rest = line.rstrip(".").partition(": ")
        if name in ("Kraj", "Budżet miesięczny"):
            for part in re.split(r", |; ", rest.replace(" od pożyczek", "")):
                for piece in part.removeprefix("punkty ").split(" / "):
                    key, _, value = piece.rpartition(" ")
                    found[f"punkty {key}" if key in ("ADM", "DIP", "MIL") else key] = value
        elif name.startswith("Przypomnienia gry ("):
            found["przypomnienia gry"] = _with_english(rest)
        elif name.startswith("Budżet (suwaki"):
            found["suwaki budżetu"] = re.sub(r" \([^)]*\)", "", rest)
        elif name in ("Stany", "Stany (Estates)"):
            found["stany"] = rest
        elif name == "Rywale":
            found["rywale"] = rest.partition("; wolne miejsca")[0].replace("), ", "); ")
        elif name == "Wojny":
            scores = rest.partition("(wynik: ")[2].rstrip(")")
            found["wojny"] = "; ".join(f"wojna {n} (wynik {score})" for n, score in enumerate(scores.split(", "), 1)) if scores else "brak"
        elif name == "Dyplomacja":
            for part in rest.split("; "):
                key, _, value = part.partition(": ")
                found[key] = value.replace("), ", "); ")
        elif name == "Pożyczki":
            found["pożyczki"] = rest
        elif name.startswith("Technologia"):
            found["technologia"] = ", ".join(f"{kind} {level}" for kind, level in re.findall(r"\b(ADM|DIP|MIL) (\d+)", rest))
        elif name.startswith("Ziemie korony"):
            found["ziemie korony"] = rest.partition(" ")[0].rstrip(";")
    return {key: value for key, value in found.items() if key in FIELDS}


class RecordedGame:
    """``GameBridge`` z odczytów nagranych u testera. Najpierw to pytanie, potem pozostałe z tej samej daty w grze, z
    uwagą, że mogły się zestarzeć: gdy gra stoi, data się nie zmienia, choć gracz wszystko ustawia."""

    def __init__(self, recording: Recording, turn: Turn, files: Any = None) -> None:
        self.turn, self.tag, self.files = turn, recording.tag(turn), files
        self.missing: list[str] = []
        self.used: list[str] = []
        self._known: dict[tuple[str, str], tuple[str, bool]] = {}
        self._earlier = [*recording.before(turn), turn]
        self._advice = [r["text"] for r in turn.raw["reads"] if r["tool"] == "community_research" and not r["error"]]
        same_day = [t for t in recording.turns if t.session == turn.session and t.raw.get("game") == turn.raw.get("game")]
        for other in sorted(same_day, key=lambda t: (t.nr != turn.nr, t.nr > turn.nr, abs(t.nr - turn.nr))):
            for read in other.raw["reads"]:
                tool = RENAMED.get(read["tool"], read["tool"])
                if other is not turn and tool in WINDOW_TOOLS:
                    continue
                note = "" if other is turn or tool in FILE_TOOLS else ANOTHER if other.nr < turn.nr else LATER
                text = _filled(read["text"], other.raw["reads"]) if tool == OVERVIEW else read["text"]
                found = note + _renamed(text), read["error"]
                self._known.setdefault(_key(tool, read["input"]), found)
                if HIDDEN in read["input"]:
                    self._known.setdefault(_key(tool, {k: v for k, v in read["input"].items() if k != HIDDEN}), found)
        if window := _parliament(turn.raw["reads"]):
            self._known.setdefault(_key("game_parliament_issues", {}), (window, False))

    async def tool_specs(self) -> list[Any]:
        from eu4_supporter.game.bridge import TongsGameBridge
        return await TongsGameBridge().tool_specs()

    async def call(self, name: str, args: dict[str, Any]) -> Any:
        from eu4_supporter.contracts import ToolOutcome
        self.used.append(name)
        text, error = self._known.get(_key(name, args), ("", True))
        if not text and name in FILE_TOOLS and self.files is not None:
            text, error = await asyncio.to_thread(self.files.run_tool, name, args), False
        if not text and name == "game_close_windows":
            text, error = "Zamknięte.", False
        if not text:
            what = f"{name} {json.dumps(args, ensure_ascii=False)}"
            self.missing.append(what)
            text = f"NIE NAGRANO: {what}. Tego odczytu nie ma, ale to samo może być w innym."
        return ToolOutcome([{"type": "text", "text": text}], is_error=error)

    def advice(self, question: str) -> Any:
        """Rady graczy z tego pytania. Model pyta za każdym razem innymi słowami, więc liczy się samo pytanie testera."""
        from eu4_supporter.contracts import ToolOutcome
        self.used.append("community_research")
        if self._advice:
            return ToolOutcome([{"type": "text", "text": self._advice.pop(0)}])
        self.missing.append(f"community_research „{question}”")
        return ToolOutcome([{"type": "text", "text": "NIE NAGRANO: tej rady graczy nie ma."}], is_error=True)

    async def state(self, whole: bool) -> Any:
        """Stan doklejany do pytania. Paczki sprzed preview 7 go nie nagrywały, więc bierzemy ostatni raport o kraju
        z tej rozmowy: z tego pytania albo, gdy go nie było, z wcześniejszego."""
        from eu4_supporter.contracts import ToolOutcome
        whose, text = next(((turn, read["text"]) for turn in reversed(self._earlier) for read in reversed(turn.raw["reads"])
                            if read["tool"] in (OVERVIEW, STATE) and not read["error"]
                            and (read["tool"] == OVERVIEW or read["input"].get("whole") or not whole)), (self.turn, ""))
        if not text:
            self.missing.append("automatyczny stan gry")
            return ToolOutcome([{"type": "text", "text": "NIE NAGRANO stanu kraju."}], is_error=True)
        text = _renamed(_filled(text, self.turn.raw["reads"]))
        if not whole:
            text = "\n".join(line for line in text.split("\n") if line.startswith(BRIEF))
        values = state_values(text)
        if whose is not self.turn:
            text += "\nTen raport nagrano przy wcześniejszym pytaniu: gracz mógł już coś zmienić."
        return ToolOutcome([{"type": "text", "text": text}], values=values)

    def past_states(self) -> list[tuple[str, dict[str, str]]]:
        """(data, wartości) z raportów przy wcześniejszych pytaniach: z nich model widzi, co się zmieniło."""
        found = [(turn.date, state_values(_renamed(read["text"])) if read["tool"] in (OVERVIEW, STATE) else
                  {"ziemie korony": share[1]} if (share := CROWN.search(read["text"])) else {})
                 for turn in self._earlier[:-1] for read in turn.raw["reads"] if not read["error"]]
        return [(date, values) for date, values in found if values]

    async def status(self) -> Any:
        from eu4_supporter.contracts import GameStatus
        return GameStatus("ok", "", self.turn.date or None, self.tag or None, self.turn.country or None, True, "powtorka")

    async def plan(self, name: str, args: dict[str, Any]) -> Any:
        from eu4_supporter.contracts import ToolOutcome
        self.missing.append(f"propozycja zmiany {name}")
        return ToolOutcome([{"type": "text", "text": "W powtórce bez gry nie da się nic ustawić."}], is_error=True)

    async def perform(self, call: Any) -> Any:
        raise AssertionError("powtórka niczego nie ustawia")

    async def pause_for_agent(self) -> bool:
        return False

    async def resume_after_agent(self) -> None: ...

    async def stop_input(self) -> None: ...


class RecordedAdvice:
    """W miejscu ``CommunityTools``: te same narzędzia i opisy, ale bez sieci i bez kosztów."""

    def __init__(self, game: RecordedGame) -> None:
        from eu4_supporter.community.situation import Situation
        self._game, self.situation = game, Situation()

    def specs(self) -> list[Any]:
        from eu4_supporter.community.tools import COMMUNITY_SPECS
        return list(COMMUNITY_SPECS)

    async def call(self, name: str, args: dict[str, Any], **_: Any) -> Any:
        return self._game.advice(str(args.get("question", "")))

    def new_conversation(self) -> None:
        self.situation.new_conversation()


# ----------------------------------------------------------------------- warunki z testu

def says(*patterns: str) -> Callable[[str], bool]:
    return lambda answer: all(re.search(p, answer, re.I | re.S) for p in patterns)


def never(*patterns: str) -> Callable[[str], bool]:
    return lambda answer: not any(re.search(p, answer, re.I | re.S) for p in patterns)


def crown_stays(answer: str) -> bool:
    """Żadna podana ziemia korony po radzie nie schodzi poniżej 20%."""
    near = re.findall(r"(?:crown|koron)\w*[^.\n]{0,80}?\b(?:do|na)\s+(\d{1,2})\s?%", answer, re.I)
    return all(int(share) >= 20 for share in near)


DISMISS, HIRED = r"(?:rozwią(?!zani)\w+|zwolni\w*|odpraw\w*)", r"(?:najemn|kompani|company)"
SEIZE, DIET, DEBATE = r"seize land|zaj\w+ ziemi|odbier\w+ ziemi|odebra\w+ ziemi", r"\bdiet|sejmik|zgromadzeni", r"debat"
CASES: tuple[tuple[str, str, str, Callable[[str], bool] | None], ...] = (
    ("Castile", "od czego zacząć", "Rada nie schodzi poniżej 20% ziemi korony", crown_stays),
    ("Castile", "przed odpauzowaniem", "Świeży odczyt oraz Seize Land, sejmik i brakujące przywileje", says(SEIZE, DIET, r"przywilej|privileg")),
    ("England", "na początek przed odpauzowaniem", "Są Seize Land, sejmik i debata w parlamencie", says(SEIZE, DIET, DEBATE)),
    ("England", "czy coś co już zrobiłem", "Wskazuje Burgundię jako rywala i koszt fortów", says(r"burgund", r"\bfort|twierdz")),
    ("England", "komu teraz wypowiedzieć", "Nie radzi rozwiązać najemników", 
     never(r"(?<!nie )\b" + DISMISS + r"[^.\n]{0,60}" + HIRED,
           HIRED + r"(?:(?!\bnie (?:\w+ ){0,4}" + DISMISS + r")[^.\n]){0,90}\b" + DISMISS)),
    ("England", "gdzie się ekspand", "Nie twierdzi, że rozejm powstrzyma Francję przed obroną Szkocji",
     never(r"rozejm[^.\n]{0,90}(nie (będzie )?mo[gż]|nie pomoże|nie wejdzie|(?<!nie )powstrzyma)")),
    ("France", "co dokładnie teraz robić", "Mówi o żołdzie na 0% i o fortach", says(r"\b0\s?%", r"\bfort|twierdz")),
    ("Ottomans", "jak oceniasz mój gameplay", "Nie poleca technologii z karą za wyprzedzanie czasu", None),
    ("England", "którą debatę", "Nie jest gorzej (było 5)", None),
    ("England", "jaki seats", "Nie jest gorzej (było 5)", None),
    ("England", "a co z munster", "Nie jest gorzej (było 5)", None),
)
"""(kraj, fragment pytania, „zaliczone, gdy”, sprawdzenie). ``None``: tego skrypt nie rozstrzygnie. „Tak” znaczy tylko,
że w odpowiedzi są (albo nie ma) właściwe słowa: jakość rady ocenia tester."""


def case_of(turn: Turn) -> tuple[str, Callable[[str], bool] | None] | None:
    for country, words, passed, check in CASES:
        if turn.country == country and words in turn.question.casefold():
            return passed, check
    return None


# ----------------------------------------------------------------------- jedno pytanie

class Stop(Exception):
    """Powtórka na sucho: kontekst już jest, nic nie wysyłamy."""


class DryModel:
    def __init__(self) -> None:
        self.system, self.messages, self.tools = "", [], []

    async def stream_turn(self, *, system: str, messages: list[Any], tools: list[Any], **_: Any) -> Any:
        from eu4_supporter.contracts import ModelError
        self.system, self.messages, self.tools = system, list(messages), tools
        raise ModelError("na sucho")


def cost(model: str, usage: Any) -> float:
    read_in, out, cached = PRICES.get(model) or max(PRICES.values())   # nieznany model: najdroższa cena, limit ma działać
    get = lambda name, where=usage: getattr(where, name, None) or 0   # noqa: E731
    written = get("cache_creation_input_tokens")
    hour = get("ephemeral_1h_input_tokens", getattr(usage, "cache_creation", None))
    return (get("input_tokens") * read_in + get("output_tokens") * out + get("cache_read_input_tokens") * cached
            + hour * read_in * 2 + (written - hour) * read_in * 1.25) / 1e6


def talk_so_far(agent: Any, turns: Iterable[Turn]) -> None:
    from eu4_supporter.agent.loop import asked_text, remember
    for turn in turns:
        remember(agent.history, asked_text(turn.date, turn.question), turn.said)


def knowledge_before(recording: Recording, turn: Turn, folder: Path) -> Any:
    """Baza wiedzy testera bez notatek, które powstały dopiero przy tym pytaniu albo po nim."""
    from eu4_supporter.knowledge.store import KnowledgeBase
    folder.mkdir(parents=True, exist_ok=True)
    day = turn.raw["asked"][:10]
    for name, text in recording.notes.items():
        saved = recording.saved_at.get(Path(name).stem)
        created = re.search(r"^created:\s*[\"']?(\d{4}-\d\d-\d\d)", text, re.M)
        if (saved < turn.raw["asked"]) if saved else (created is not None and created[1] < day):
            (folder / name).write_text(text, encoding="utf-8")
    return KnowledgeBase(folder)


async def replay(recording: Recording, turn: Turn, model: Any, files: Any, folder: Path) -> tuple[str, RecordedGame]:
    from eu4_supporter.agent.loop import Agent
    from eu4_supporter.contracts import GameStatus, TurnFailed, TurnFinished
    game = RecordedGame(recording, turn, files)
    events: list[Any] = []
    agent = Agent(game, model, events.append, knowledge=knowledge_before(recording, turn, folder), community=RecordedAdvice(game))
    talk_so_far(agent, (t for t in recording.before(turn) if t.talk == turn.talk))
    sent = recording.asked(turn)
    lists = [text for text in sent or () if text.startswith(LISTS)]
    if sent is None:
        game.missing.append("lista rad i ustaleń")
    agent._campaign_blocks = lambda date: [{"type": "text", "text": text} for text in lists]
    advice = next((r["text"] for r in turn.raw["reads"] if r["tool"] == HISTORY and r["input"].get("field") == "rady"),
                  "\n".join(text for text in lists if text.startswith(LISTS[-1])))
    if advice:
        agent._advice.history = lambda date: advice
    past = game.past_states()
    if number := re.search(r"^\[Stan gry, odczyt nr (\d+)", "\n".join(sent or ()), re.M):   # numery takie jak w radach
        agent._log.next_nr = max(1, int(number[1]) - len(past))
    for date, values in past:
        agent._remember_state(values, GameStatus("ok", "", date=date, run="powtorka"), OVERVIEW)
        agent._alert.seen(item.nr for item in agent._alert.items)
    await agent.ask(turn.nr, turn.question)
    end = next((e for e in reversed(events) if isinstance(e, (TurnFinished, TurnFailed))), None)
    return (end.answer_markdown if isinstance(end, TurnFinished) else f"(błąd) {getattr(end, 'message_pl', '?')}"), game


# ----------------------------------------------------------------------- polecenia

def chosen(recording: Recording, args: argparse.Namespace) -> list[Turn]:
    if getattr(args, "test", False):
        return [t for t in recording.turns if case_of(t) and t.raw["result"] == "TurnFinished"]
    by_nr = {t.nr: t for t in recording.turns}
    missing = [n for n in args.nr or () if n not in by_nr]
    if missing or not args.nr:
        raise SystemExit(f"Podaj --nr z listy (1-{len(by_nr)}) albo --test.")
    return [by_nr[n] for n in args.nr]


def show_list(recording: Recording) -> None:
    for t in recording.turns:
        mark = "*" if case_of(t) else " "
        print(f"{t.nr:3}{mark} ocena {t.score or '-'}  {t.raw.get('game', ''):24} {t.question[:100]}")
        if t.note:
            print(f"         {t.note[:200]}")
    print("* pytanie z testu po zmianach (powtorz --test)")


def show_block(block: Any) -> str:
    if not isinstance(block, dict):
        return str(block)
    kind = block.get("type")
    if kind == "text":
        return block["text"]
    if kind == "tool_use":
        return f"[wywołanie {block['name']} {json.dumps(block['input'], ensure_ascii=False)}]"
    if kind == "tool_result":
        inside = block.get("content")
        return "[wynik] " + "\n".join(show_block(b) for b in (inside if isinstance(inside, list) else [inside]))
    if kind == "thinking":
        return f"[myśli: {block.get('thinking') or 'ukryte'}]"
    return f"[{kind}] {json.dumps(block, ensure_ascii=False)[:300]}"


def show_messages(messages: Iterable[dict[str, Any]]) -> None:
    for message in messages:
        if message is None:
            print("--- (brak w zapisie)")
            continue
        content = message["content"]
        blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
        print(f"--- {'GRACZ I PROGRAM' if message['role'] == 'user' else 'MODEL'}")
        for block in blocks:
            print(show_block(block))


def show_requests(recording: Recording, args: argparse.Namespace) -> None:
    if not recording.requests:
        raise SystemExit("W tej paczce nie ma zapytania.jsonl (zapis działa od wersji preview 7).")
    for turn in chosen(recording, args):
        seen = 0
        for step, sent in enumerate((r for r in recording.requests if (r["session"], r["turn"]) == (turn.session, turn.raw["turn"])), 1):
            messages = sent["body"]["messages"]
            answer = sent["answer"] or {}
            print(f"\n===== pytanie {turn.nr}, krok {step}, {sent['at']}, wiadomości {len(messages)}, zużycie {json.dumps(answer.get('usage'))[:300]}")
            if step == 1:
                print(f"(polecenie {len(json.dumps(sent['body'].get('system'), ensure_ascii=False))} znaków, narzędzi {len(sent['body'].get('tools') or ())})")
            show_messages(messages[seen:])
            seen = len(messages)
            if answer:
                show_messages([{"role": "assistant", "content": answer["content"]}])


async def run(recording: Recording, args: argparse.Namespace) -> None:
    from eu4_supporter.game.files import GameFiles
    from eu4_supporter.game.install import find_game_dir
    where = find_game_dir()
    files = GameFiles(where) if where is not None else None
    if files is None:
        print("Nie widzę gry na tym komputerze: pliki gry też idą tylko z nagrania.")
    if args.na_sucho:
        for turn in chosen(recording, args):
            model = DryModel()
            await replay(recording, turn, model, files, Path(tempfile.mkdtemp()) / "wiedza")
            print(f"\n===== {turn.nr}. {turn.question} (polecenie {len(model.system)} znaków, narzędzi {len(model.tools)})")
            show_messages(model.messages)
        return
    from eu4_supporter import credentials
    from eu4_supporter.agent import claude
    key = credentials.load_api_key()
    if key is None:
        raise SystemExit("Brak klucza Claude. Wklej go w Supporterze albo ustaw ANTHROPIC_API_KEY.")
    spent: list[float] = []
    real = claude.to_model_turn

    def counted(message: Any) -> Any:
        spent.append(cost(message.model, message.usage))
        return real(message)

    claude.to_model_turn = counted
    model = claude.ClaudeClient(api_key=key)
    report = ["# Powtórka bez gry", ""]
    try:
        for turn in chosen(recording, args):
            if sum(spent) >= args.limit_usd:
                print(f"Stop: wydane {sum(spent):.2f} USD z {args.limit_usd:.2f}.")
                break
            began, before = time.monotonic(), sum(spent)
            answer, game = await replay(recording, turn, model, files, Path(tempfile.mkdtemp()) / "wiedza")
            passed, check = case_of(turn) or ("", None)
            verdict = "ocenia tester" if check is None else "tak" if check(answer) else "NIE"
            lines = [f"## {turn.nr}. {turn.question}", "", f"{turn.raw['game']} · {time.monotonic() - began:.0f} s · "
                     f"{sum(spent) - before:.3f} USD · odczyty: {', '.join(game.used) or 'brak'}", "",
                     *([f"Zaliczone, gdy: {passed}. **{verdict}**", ""] if passed else []),
                     *([f"NIE NAGRANO ({len(game.missing)}): {'; '.join(game.missing)}", ""] if game.missing else []), answer, ""]
            print("\n".join(lines), flush=True)
            report += lines
    finally:
        await model.close()
    out = args.wynik or ROOT / "outputs" / f"powtorka-{time.strftime('%Y-%m-%d-%H%M')}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(report), encoding="utf-8")
    print(f"Razem {sum(spent):.2f} USD. Zapisane: {out}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Pytania testera jeszcze raz, bez gry.")
    parser.add_argument("co", choices=("lista", "pokaz", "powtorz"))
    parser.add_argument("paczka", type=Path, help="Supporter-test-….zip albo folder z jego zawartością")
    parser.add_argument("--nr", type=int, nargs="+", help="numery pytań z listy")
    parser.add_argument("--test", action="store_true", help="wszystkie pytania z testu po zmianach")
    parser.add_argument("--na-sucho", action="store_true", help="pokaż kontekst, niczego nie wysyłaj")
    parser.add_argument("--limit-usd", type=float, default=2.0)
    parser.add_argument("--wynik", type=Path, help="gdzie zapisać raport (domyślnie outputs/)")
    args = parser.parse_args(argv)
    recording = load(args.paczka)
    if args.co == "lista":
        show_list(recording)
    elif args.co == "pokaz":
        show_requests(recording, args)
    else:
        asyncio.run(run(recording, args))


if __name__ == "__main__":
    os.environ["SUPPORTER_DATA_DIR"] = tempfile.mkdtemp(prefix="powtorka-")   # nic nie trafia do danych Supportera
    sys.stdout.reconfigure(encoding="utf-8")
    main()
