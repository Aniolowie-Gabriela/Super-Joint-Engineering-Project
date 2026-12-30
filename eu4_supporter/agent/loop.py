"""Pętla rozmowy: pytanie gracza -> model -> narzędzia w grze -> odpowiedź."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Sequence
from datetime import datetime
from typing import Any, Callable

import jsonschema

from eu4_supporter import api_log
from eu4_supporter.agent.marks import MarkFilter, split_marks
from eu4_supporter.agent.prompts import SYSTEM_PROMPT, game_context_line
from eu4_supporter.agent.spoken import SpokenSplitter, first_words, split_spoken
from eu4_supporter.community.tools import (
    COMMUNITY_NAMES, PROGRESS_NOTES as COMMUNITY_NOTES, CommunityTools, not_configured as community_not_configured,
)
from eu4_supporter.config import MAX_AGENT_STEPS
from eu4_supporter.contracts import (
    ActionDone, AnswerDelta, ConversationReset, EventSink, GameBridge, GameStatus, JournalEntry, ModelClient, ModelError, PlannedCall,
    Progress, Proposal, ProposalClosed, ProposalShown, Spoken, ToolOutcome, ToolSpec, ToolUse, TurnFailed,
    TurnFinished, TurnStarted, TurnStopped,
)
from eu4_supporter.knowledge.store import KnowledgeBase
from eu4_supporter.knowledge.tools import KNOWLEDGE_NAMES, PROGRESS_NOTES as KNOWLEDGE_NOTES, KnowledgeTools
from eu4_supporter.memory import LIST_EMPTIED, CampaignMemory
from eu4_supporter.reddit.tools import PROGRESS_NOTES as REDDIT_NOTES, REDDIT_NAMES, RedditTools, not_configured
from eu4_supporter.state import (
    HISTORY_SPEC, HISTORY_TOOL, STATE_TOOL, StateLog, about_the_whole, head as state_head, said_outcome,
)

log = logging.getLogger("eu4_supporter.agent")

SPEED_TOOLS = frozenset({"tongs_pause", "tongs_resume", "tongs_speed"})
"""Gdy model sam steruje czasem gry, Supporter nie wznawia gry po turze."""

FILE_TOOLS = frozenset({"game_files_search", "game_file_read"})

READ_NOTES = {
    "game_screenshot": "Patrzę na ekran gry…",
    "game_files_search": "Sprawdzam w plikach gry…",
    "game_file_read": "Sprawdzam w plikach gry…",
    "game_ui_read": "Czytam okno gry…",
    "game_ui_windows": "Sprawdzam, jakie okna są otwarte…",
    "game_tooltip": "Czytam podpowiedź w grze…",
    "game_alerts": "Sprawdzam alerty gry…",
    "game_events": "Czytam wydarzenie…",
    "game_advisor_candidates": "Oglądam kandydatów na doradcę…",
    "game_edicts": "Oglądam edykty…",
    "game_open_view": "Otwieram zakładkę, żeby ją przeczytać…",
    HISTORY_TOOL: "Sprawdzam, jak to się zmieniało…",
    **KNOWLEDGE_NOTES,
    **COMMUNITY_NOTES,
    **REDDIT_NOTES,
}
"""Linijka postępu przed narzędziem (bez linijki: gracz widzi tylko notatkę modelu)."""
GAME_READ_NOTE = "Sprawdzam w grze…"
"""Dla procedur odczytu gry (``game_*``, typ ``read``) spoza ``READ_NOTES``, np. nowych procedur
ustawiania kraju: lista procedur rośnie w ``game/**``, a gracz i tak ma widzieć, że coś się dzieje."""
MAX_JSON_RETRIES = 2

COMPACT_AT = 40_000
"""Od ilu tokenów streszczamy rozmowę. Robimy to po odpowiedzi, gdy gracz czyta, więc na nic nie czeka. Polecenie
i narzędzia to ok. 18 tys., więc na rozmowę zostają ok. 22 tys.; rozmowa testera streszczałaby się co trzy, cztery pytania."""
TIDYING_NOTE = "Porządkuję długą rozmowę…"
PAUSE_SECONDS = 59 * 60
"""Cache rozmowy żyje godzinę. Po dłuższej przerwie płacimy za całą od nowa (4 USD za milion tokenów), a odczyty
z gry i tak są stare, więc zaczynamy nową rozmowę: ustalenia z kampanii i ostatnie pytania niesie ze sobą."""
PAUSE_MIN_TOKENS = 32_000
"""Krótszą rozmowę zostawiamy w całości: ponad stały wsad ma tylko kilkanaście tysięcy tokenów."""
RECENT = 3
RECENT_QUESTION, RECENT_ANSWER, LAST_ANSWER = 500, 1500, 3000
RESUMED = "[Wznowienie rozmowy."
LAST_EXCHANGE = "[Ostatnie pytanie gracza i twoja odpowiedź, dosłownie. Wcześniejsza rozmowa jest w streszczeniu.]"

MAX_CALLS = 5
PROPOSAL_SECONDS = 600
PREPARING_NOTE = "Przygotowuję zmianę do Twojej zgody…"
CARRYING_OUT = "Zrób to"
GONE = "Ta propozycja już przepadła. Powiedz jeszcze raz, co mam ustawić."
OTHER_GAME = "To już inna gra, więc nic nie ustawiam. Powiedz jeszcze raz, co mam zrobić."
PAUSE_FIRST = "Zatrzymaj grę spacją i powiedz jeszcze raz: zrób to."
STATE_FAILED = "[Automatyczny odczyt stanu kraju się nie udał. Odczytaj sam to, od czego zależy odpowiedź.]"
OTHER_CAMPAIGN = "To inna kampania, więc zaczynam nową rozmowę."
NOTHING_SET = "Nic nie ustawiłem."
LEFT_PAUSED = "Zostawiłem grę zatrzymaną."
RESEND = ((0, "", False),)
"""Zamiast odcisku listy ustaleń, gdy to, co model ma w rozmowie, mogło się rozminąć z listą: nie równa się żadnej
prawdziwej, więc przy następnym pytaniu lista pójdzie jeszcze raz, także pusta."""


def read_note(name: str, spec: ToolSpec) -> str | None:
    if spec.kind == "propose":
        return PREPARING_NOTE
    note = READ_NOTES.get(name)
    if note is None and spec.kind == "read" and name.startswith("game_"):
        return GAME_READ_NOTE
    return note


class Agent:
    """Jedna rozmowa z graczem. Historia rośnie tylko na końcu (wymóg zachowania myślenia
    modelu i cache promptu); przy błędzie wracamy do stanu sprzed tury."""

    def __init__(
        self,
        bridge: GameBridge,
        model: ModelClient,
        sink: EventSink,
        *,
        clock: Callable[[], datetime] = datetime.now,
        max_steps: int = MAX_AGENT_STEPS,
        knowledge: KnowledgeBase | None = None,
        reddit: RedditTools | None = None,
        community: CommunityTools | None = None,
        on_tool: Callable[[int, ToolUse, ToolOutcome, float], None] | None = None,
        memory: CampaignMemory | None = None,
        on_note: Callable[[int, str], None] | None = None,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self.bridge = bridge
        self.model = model
        self.sink = sink
        self.clock = clock
        self.max_steps = max_steps
        self.knowledge = KnowledgeTools(knowledge) if knowledge is not None else None
        self.reddit = reddit  # None: Reddit nie jest skonfigurowany, model nie widzi narzędzi reddit_*
        self.community = community  # None: brak kluczy Gemini/OpenAI, model nie widzi community_research
        self.on_tool = on_tool      # (tura, wywołanie, wynik, sekundy) → zapis rozmów
        self.memory = memory        # ustalenia z graczem w tej kampanii
        self.on_note = on_note      # (tura, linijka) → zapis rozmów
        self.wall = wall
        self.proposal: Proposal | None = None
        self.busy = False
        self._tidy: asyncio.Task | None = None
        self._switches = memory.switches if memory is not None else 0   # której kampanii dotyczy rozmowa
        self._start_over()

    def _start_over(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self._memory_sent: tuple[tuple[int, str, bool], ...] = ()   # którą listę ustaleń model już widział
        self._before_next: list[str] = []   # co dopisać przed następnym pytaniem (wynik zmian w grze, wznowienie)
        self._recent: list[tuple[str, str, str]] = []         # (data w grze, pytanie, odpowiedź)
        self._settled: list[str] = []       # co się stało z propozycjami zmian: dopiski, które model już dostał
        self._context = 0
        self._asked_at = self.wall()
        self._failed_summaries = 0
        self._log = StateLog()   # odczyty, gdy nie widać kampanii

    def reset(self) -> None:
        self._stop_tidying()
        self.drop_proposal("")
        self._start_over()
        self._switches = self.memory.switches if self.memory is not None else 0
        if self.community is not None:
            self.community.new_conversation()  # id badań (follow_up_of) żyją tylko w jednej rozmowie

    async def follow_campaign(self, status: GameStatus, *, asking: bool = False) -> None:
        """Rozmowa należy do jednej kampanii, tak jak pamięć. Pytanie w toku sprawdza to samo za siebie
        (``asking``), więc podgląd stanu gry co kilka sekund mu nie przeszkadza."""
        if self.memory is None:
            return
        try:
            await self.memory.observe(status)
        except Exception:  # noqa: BLE001 - bez pamięci Supporter dalej radzi
            log.exception("Rozpoznanie kampanii nie powiodło się")
        if self.busy and not asking:
            return
        self.watch_game(status)
        if self.memory.switches != self._switches:
            talked = bool(self.messages or self._recent)
            self.reset()
            if talked:
                self.sink(ConversationReset(OTHER_CAMPAIGN))

    # ------------------------------------------------------------------ długość rozmowy

    def _stop_tidying(self) -> None:
        if self._tidy is not None and not self._tidy.done():
            self._tidy.cancel()
        self._tidy = None

    async def _summarise(self, tools: list[dict[str, Any]]) -> None:
        """Zamienia rozmowę na jej streszczenie. Każda porażka zostawia rozmowę taką, jaka była."""
        history, size = self.messages, len(self.messages)
        try:
            summary = await self.model.compact(system=SYSTEM_PROMPT, messages=list(history), tools=tools)
        except Exception:  # noqa: BLE001 - gracz nic o tym nie wie i nie musi
            log.exception("Streszczenie rozmowy nie powiodło się")
            summary = None
        if self.messages is not history or len(history) != size:
            return
        if summary:
            self.messages = [{"role": "assistant", "content": summary}]
            self._memory_sent = RESEND if self._memory_sent else ()
            self._context, self._failed_summaries, self._settled = 0, 0, []
            self._recent = self._recent[-1:]   # starsze pytania i to, co z nich wynikło, są w streszczeniu
            if self._recent:   # gracz odpowie „to drugie” albo „czemu?”: streszczenie nie zna tych słów
                self._before_next.insert(0, "\n".join([LAST_EXCHANGE, *exchange(self._recent[-1], LAST_ANSWER)]))
            log.info("rozmowa streszczona")
            return
        self._failed_summaries += 1
        if self._failed_summaries >= 2:
            self._continue_short()

    def _continue_short(self) -> None:
        """Nowa, krótka rozmowa, która pamięta wątek: ustalenia z kampanii i ostatnie pytania zwykłym tekstem."""
        lines = [f"{RESUMED} Niżej ostatnie pytania i odpowiedzi. Twoje odpowiedzi to były rady: nie wiadomo, "
                 "czy gracz je wykonał. Stan gry mógł się zmienić, więc potrzebne odczyty zrób od nowa.]"]
        for entry in self._recent:
            lines += exchange(entry, RECENT_ANSWER)
        if self._settled:
            lines += ["Co się stało z propozycjami zmian w grze z tej rozmowy, od najstarszej:", *self._settled]
        first = self.messages[:1]
        kept = first if first and first[0]["role"] == "assistant" else []   # wcześniejsze streszczenie idzie dalej bez zmian
        recent, settled, notes, sent = self._recent, self._settled, self._before_next, self._memory_sent
        self._start_over()
        self.messages, self._recent, self._settled, self._memory_sent = kept, recent, settled, RESEND if sent else ()
        if recent:
            notes.insert(0, "\n".join(lines))
        self._before_next = notes   # ta sama lista: wykonywana właśnie zmiana dopisze do niej wynik
        if self.community is not None:
            self.community.new_conversation()
        log.info("rozmowa zaczęta od nowa po przerwie, z %s ostatnimi pytaniami", len(recent))

    def _told(self, notes: list[str], count: int) -> None:
        """Model dostał te dopiski razem z pytaniem. Wynik zmian w grze pamiętamy dalej: pytania sprzed przerwy
        powtarzamy mu jako rady, a wtedy bez tego nie wiedziałby, co już ustawił i czego gracz nie chciał."""
        if notes is self._before_next:   # inna lista: gracz zaczął nową rozmowę, zanim ta odpowiedź się skończyła
            news = [note for note in notes[:count] if not note.startswith((RESUMED, LAST_EXCHANGE))]
            self._settled = [*self._settled, *news][-MAX_CALLS:]
        del notes[:count]

    def _memory_block(self, date: str | None) -> list[dict[str, Any]]:
        if self.memory is None:
            return []
        mark, text = self.memory.for_model(date)
        if not self.memory.live and not (text and self._memory_sent == RESEND):
            return []   # gra wyłączona: ostatnia wysłana lista dalej obowiązuje, o ile model ją jeszcze ma
        if mark == self._memory_sent:
            return []
        self._memory_sent = mark
        return [text_block(text or LIST_EMPTIED)]

    @property
    def _states(self) -> StateLog:
        return self.memory.book.state if self.memory is not None and self.memory.live and self.memory.book else self._log

    def _remember_state(self, values: dict[str, str], status: GameStatus, source: str) -> tuple[int, str]:
        return self._states.add(values, date=status.date, run=status.run, source=source,
                                at=self.clock().isoformat(timespec="seconds"))

    async def _state_block(self, turn_id: int, status: GameStatus, country: str | None, question: str) -> str:
        """Świeży stan gry przy każdym pytaniu, żeby model nie odpowiadał z pamięci. Czyta program, nie model."""
        if status.code != "ok":
            return game_context_line(date=status.date, country=country, paused=status.paused, problem=status.message_pl)
        whole = about_the_whole(question)
        if whole:
            self.sink(Progress(turn_id, GAME_READ_NOTE))
        began = time.monotonic()
        outcome = await self.bridge.state(whole)
        text = outcome_text(outcome)
        if self.on_tool is not None:
            self.on_tool(turn_id, ToolUse("", STATE_TOOL, {"whole": whole}), outcome, time.monotonic() - began)
        if outcome.is_error or not text:
            log.warning("Automatyczny odczyt stanu gry się nie udał: %s", text[:200])
            line = game_context_line(date=status.date, country=country, paused=status.paused)
            return f"{line}\n{STATE_FAILED}"
        nr, changes = self._remember_state(outcome.values, status, STATE_TOOL)
        if self.community is not None:
            self.community.situation.state(text, whole)
        return "\n".join(part for part in (
            state_head(nr, date=status.date, country=country, paused=status.paused, whole=whole), text,
            self._states.older(status.run, outcome.values), changes) if part)

    async def ask(self, turn_id: int, question: str) -> None:
        """Obsługuje jedno pytanie. Wszystko, co gracz ma zobaczyć, idzie przez ``sink``."""
        self.busy = True
        api_log.turn.set(turn_id)
        if self._context < 2 * COMPACT_AT:   # inaczej poczekamy: rozmowa rosłaby bez końca, gdy gracz pyta szybko
            self._stop_tidying()
        self.drop_proposal("[Propozycja czekała na zgodę i przepadła, nic nie zostało ustawione: {lines}. Jeśli gracz "
                           "pyta właśnie o nią, wyjaśnij i przygotuj ją jeszcze raz.]")
        if self._context >= PAUSE_MIN_TOKENS and self.wall() - self._asked_at >= PAUSE_SECONDS:
            self._continue_short()
        start, told, memory_sent, before, size = len(self.messages), 0, self._memory_sent, self._before_next, self._context
        draft: dict[str, PlannedCall] = {}
        tools: list[dict[str, Any]] = []
        actions: list[JournalEntry] = []
        self._asked_aloud = False
        paused_by_luna = False
        speed_touched = False
        self.sink(TurnStarted(turn_id, question))
        try:
            if self._tidy is not None:
                self.sink(Progress(turn_id, TIDYING_NOTE))
                await asyncio.wait({self._tidy})
            specs = self._with_local_tools(await self.bridge.tool_specs())
            by_name = {spec.name: spec for spec in specs}
            tools = [api_tool(spec) for spec in specs]
            status = await self.bridge.status()
            await self.follow_campaign(status, asking=True)
            book = self.memory.book if self.memory is not None and self.memory.live else None
            start, memory_sent, before, size = len(self.messages), self._memory_sent, self._before_next, self._context
            if self.community is not None:
                self.community.situation.new_turn(status.date, status.player_tag)
            country = status.player_name or status.player_tag
            if status.player_name and status.player_tag and status.player_tag not in status.player_name:
                country = f"{status.player_name} ({status.player_tag})"  # tag dla narzędzi (community_research)
            context = await self._state_block(turn_id, status, country, question)
            agreed = self._memory_block(status.date)
            if agreed:
                self._note(turn_id, "USTALENIA DLA MODELU: " + (", ".join(f"nr {entry[0]}" for entry in self._memory_sent) or "pusta lista"))
            self.messages.append({"role": "user", "content": [
                *agreed, *(text_block(text) for text in before), text_block(f"{context}\n\n{question}"),
            ]})
            told = len(before)

            answer, sources, marks, asks, last_text = "", (), [], False, ""
            for _ in range(self.max_steps):
                turn = await self._model_turn(turn_id, tools, draft)
                last_text = turn.text or last_text
                if turn.content:
                    self.messages.append({"role": "assistant", "content": turn.content})
                elif not last_text:   # pustej wiadomości API nie przyjęłoby z powrotem
                    raise ModelError("Coś poszło nie tak. Spróbuj jeszcze raz.", "pusta odpowiedź")

                if turn.stop_reason == "pause_turn":
                    continue
                if turn.stop_reason == "refusal":
                    raise ModelError("Supporter nie może pomóc w tej sprawie. Zapytaj inaczej.", "refusal")
                if not turn.tool_uses:
                    text, marks = split_marks(last_text)   # model mógł wyjaśnić wszystko już przy propozycji
                    answer, spoken = split_spoken(text)
                    sources = tuple(turn.sources)
                    asks = "?" in answer or "?" in spoken
                    if answer and (not spoken or draft and not self._asked_aloud):
                        self._say(turn_id, spoken or first_words(answer), draft)
                    break
                if turn.stop_reason == "max_tokens":
                    raise ModelError("Odpowiedź była za długa. Zapytaj o mniejszą rzecz.", "max_tokens z tool_use")

                async def run(use: ToolUse) -> dict[str, Any]:
                    nonlocal paused_by_luna, speed_touched
                    spec = by_name.get(use.name)
                    if spec is not None and spec.kind == "act":
                        if use.name in SPEED_TOOLS:
                            speed_touched = True
                        elif not paused_by_luna and not speed_touched:
                            paused_by_luna = await self.bridge.pause_for_agent()
                    began = time.monotonic()
                    outcome = await self._run_tool(turn_id, use, spec, draft, status.date)
                    if outcome.values:
                        nr, _ = self._remember_state(outcome.values, status, use.name)
                        outcome.content = [*outcome.content, text_block(f"[To odczyt nr {nr}.]")]
                    if self.community is not None and not outcome.is_error:
                        self.community.situation.add(use.name, use.input, outcome_text(outcome))
                    if self.on_tool is not None:
                        self.on_tool(turn_id, use, outcome, time.monotonic() - began)
                    if spec is not None and spec.kind == "act" and not outcome.is_error:
                        entry = JournalEntry(
                            at=self.clock(), who="supporter", text_pl=outcome.summary or "Zmieniłem coś w grze",
                            game_date=status.date, tool=use.name,
                        )
                        actions.append(entry)
                        self.sink(ActionDone(turn_id, entry))
                    return tool_result(use, outcome)

                results = await run_in_lanes(turn.tool_uses, run)
                self.messages.append({"role": "user", "content": results})
            else:
                answer = "Zatrzymałem się, bo to zadanie wymagało zbyt wielu kroków. Napisz, co dalej."
                self._drop_waiting_search(start)
                if draft:
                    draft.clear()
                    before.append("[Przygotowana propozycja przepadła, nic nie zostało ustawione.]")

            self._told(before, told)
            if book is not None:
                self.memory.keep_state(book)
            self._recent = [*self._recent, (status.date or "", question, answer)][-RECENT:]
            if self.memory is not None:
                for line in self.memory.apply(turn_id, question, marks, book):
                    self._note(turn_id, f"PAMIĘĆ: {line}")
                if marks:
                    self._memory_sent = RESEND   # gracz może to zaraz cofnąć, a znacznik zostaje w rozmowie
            if draft:
                calls = tuple(draft.values())
                self.proposal = Proposal(turn_id, calls, status.run, status.player_tag, time.monotonic(), not asks)
                self._note(turn_id, "PROPOZYCJA: " + "; ".join(call.line_pl for call in calls))
                self.sink(ProposalShown(turn_id, tuple(call.line_pl for call in calls), plain_yes=not asks))
            self.sink(TurnFinished(turn_id, answer, sources, tuple(actions)))
            if self._context >= COMPACT_AT:
                self._tidy = asyncio.create_task(self._summarise(tools))
        except asyncio.CancelledError:
            self._told(before, told)   # pytanie zostaje w historii razem z dopiskami
            await self._after_stop(start)
            self.sink(TurnStopped(turn_id, tuple(actions)))
            raise
        except ModelError as exc:
            self._rollback(start, actions, memory_sent, size)
            self.sink(TurnFailed(turn_id, exc.message_pl, exc.detail))
        except Exception as exc:  # noqa: BLE001 - gracz musi dostać komunikat, a nie zawieszony stan
            log.exception("Nieoczekiwany błąd w turze %s", turn_id)
            self._rollback(start, actions, memory_sent, size)
            self.sink(TurnFailed(turn_id, "Coś poszło nie tak. Spróbuj jeszcze raz.", repr(exc)))
        finally:
            self.busy = False
            if paused_by_luna and not speed_touched:
                await self._resume_game()

    # ------------------------------------------------------------------ zmiany w grze za zgodą gracza

    def drop_proposal(self, note: str, message_pl: str = "") -> None:
        """Propozycja przestaje czekać. ``note`` ({lines}: co to było) przeczyta model przy następnym pytaniu."""
        proposal, self.proposal = self.proposal, None
        if proposal is None:
            return
        if note:
            self._before_next.append(note.format(lines="; ".join(call.line_pl for call in proposal.calls)))
        self.sink(ProposalClosed(proposal.id, message_pl))

    def decline(self, proposal_id: int) -> None:
        if self.proposal is not None and self.proposal.id == proposal_id:
            self.drop_proposal("[Gracz nie zgodził się na: {lines}. Nic nie zostało ustawione.]")

    def watch_game(self, status: GameStatus) -> None:
        """Gracz wczytał inną grę: zgoda dotyczyłaby czegoś, czego już nie ma."""
        if self.proposal is not None and not self.busy and self._other_game(self.proposal, status):
            self.drop_proposal("[Propozycja przepadła, bo gracz wczytał inną grę: {lines}.]", OTHER_GAME)

    @staticmethod
    def _other_game(proposal: Proposal, status: GameStatus) -> bool:
        return bool(status.run and status.run != proposal.run
                    or status.player_tag and status.player_tag != proposal.player_tag)

    async def carry_out(self, turn_id: int, proposal_id: int) -> None:
        """Wykonuje dokładnie to, na co gracz się zgodził, po kolei i do pierwszej porażki. Bez modelu."""
        self.busy = True
        self.sink(TurnStarted(turn_id, CARRYING_OUT))
        before, actions = self._before_next, []
        groups: dict[str, list[str]] = {name: [] for name in REPORT}
        date: str | None = None
        paused = False
        try:
            proposal = self.proposal
            if proposal is None or proposal.id != proposal_id:
                self.sink(ProposalClosed(proposal_id))
                self.sink(TurnFailed(turn_id, GONE))
                return
            if time.monotonic() - proposal.made_at > PROPOSAL_SECONDS:
                self.drop_proposal("[Propozycja przepadła, bo czekała za długo: {lines}.]")
                self.sink(TurnFailed(turn_id, GONE))
                return
            status = await self.bridge.status()
            if self._other_game(proposal, status):
                self.drop_proposal("[Propozycja przepadła, bo gracz wczytał inną grę: {lines}.]")
                self.sink(TurnFailed(turn_id, OTHER_GAME))
                return
            problem = "" if status.code == "ok" else status.message_pl
            if not problem:
                pausing = asyncio.ensure_future(self.bridge.pause_for_agent())
                try:
                    paused = await asyncio.shield(pausing)
                except asyncio.CancelledError:
                    paused = await pausing   # żeby było wiadomo, czy trzeba ją puścić z powrotem
                    raise
                status = await self.bridge.status()   # False z pauzy znaczy też „odmówiono”
                problem = "" if status.paused else PAUSE_FIRST
            if self.proposal is not proposal:   # „nie” tuż po „zrób to”
                self.sink(TurnStopped(turn_id, (), NOTHING_SET))
                return
            if problem:
                self.sink(ProposalShown(proposal.id, tuple(call.line_pl for call in proposal.calls), proposal.plain_yes, problem))
                self.sink(TurnFailed(turn_id, problem))
                return
            date = status.date
            self.proposal = None    # drugi klik niczego już nie uruchomi
            self.sink(ProposalClosed(proposal.id))
            groups["left"] = [call.line_pl for call in proposal.calls]
            if self.community is not None:
                self.community.situation.forget()   # od tej chwili wcześniejsze odczyty mogą być nieprawdziwe
            for call in proposal.calls:
                self.sink(Progress(turn_id, f"{call.line_pl}…"))
                groups["unknown"].append(groups["left"].pop(0))   # przerwane w połowie: nie wiadomo
                began = time.monotonic()
                outcome = await self.bridge.perform(call)
                groups["unknown"].pop()
                if self.on_tool is not None:
                    self.on_tool(turn_id, ToolUse("", call.tool, json.loads(call.args_json)), outcome, time.monotonic() - began)
                said = (outcome.summary or call.line_pl).rstrip(".")
                name = "done" if outcome.changed == "yes" and not outcome.is_error else \
                    "failed" if outcome.changed == "no" else "unknown"
                groups[name].append(said)
                if outcome.changed != "no":
                    entry = JournalEntry(at=self.clock(), who="supporter", text_pl=said, game_date=date, tool=call.tool)
                    actions.append(entry)
                    self.sink(ActionDone(turn_id, entry))
                if name != "done":
                    break
            before.append(for_model(groups, date))
            report = for_player(groups)
            if all_done(groups):
                self.sink(Spoken(turn_id, "Zrobione."))
            else:   # kto tylko słucha, musi usłyszeć o kłopocie, a nie o tym, co się udało
                trouble = first_words(for_player({**groups, "done": []}))
                self.sink(Spoken(turn_id, f"Nie wszystko się udało. {trouble}" if groups["done"] else trouble))
                report += f"\n\n{LEFT_PAUSED}" if paused else ""
            self.sink(TurnFinished(turn_id, report, (), tuple(actions)))
        except asyncio.CancelledError:
            try:
                await asyncio.shield(self.bridge.stop_input())
            except Exception:  # noqa: BLE001
                log.exception("stop_input nie powiódł się")
            if any(groups.values()):
                before.append(for_model(groups, date))
                message = for_player(groups) + (f"\n\n{LEFT_PAUSED}" if paused else "")
            else:
                self.drop_proposal("[Gracz zatrzymał, zanim cokolwiek zostało ustawione: {lines}.]")
                message = NOTHING_SET
            self.sink(TurnStopped(turn_id, tuple(actions), message))
            raise
        except Exception as exc:  # noqa: BLE001
            log.exception("Nieoczekiwany błąd przy zmianie w grze")
            if any(groups.values()):
                before.append(for_model(groups, date))
            self.sink(TurnFailed(turn_id, "Coś poszło nie tak. Sprawdź w grze, co się zmieniło.", repr(exc)))
        finally:
            self.busy = False
            if paused and (all_done(groups) or not any(groups.values())):
                await self._resume_game()

    async def _resume_game(self) -> None:
        try:
            await asyncio.shield(self.bridge.resume_after_agent())   # „stop” w tej chwili zostawiłby grę zatrzymaną
        except Exception:  # noqa: BLE001
            log.exception("Nie udało się wznowić gry")

    async def _propose(self, use: ToolUse, draft: dict[str, PlannedCall]) -> ToolOutcome:
        planned = await self.bridge.plan(use.name, use.input)
        if isinstance(planned, ToolOutcome):
            return planned
        if planned.key not in draft and len(draft) >= MAX_CALLS:
            return ToolOutcome([text_block(f"NOTHING DONE. At most {MAX_CALLS} changes in one proposal; leave the rest for later.")],
                               is_error=True)
        draft[planned.key] = planned
        return ToolOutcome([text_block(
            f"NIC NIE ZROBIONE. Gracz zobaczy pod odpowiedzią: „{planned.line_pl}” z przyciskami Zrób to i Nie. Wyjaśnij mu "
            "teraz, co to da i dlaczego. Nie pisz, że to zrobione, i nie pytaj o zgodę: zapyta o nią program.")])

    def _say(self, turn_id: int, spoken: str, draft: dict[str, PlannedCall]) -> None:
        self._asked_aloud = bool(draft)
        self.sink(Spoken(turn_id, with_question(spoken, draft)))

    def _note(self, turn_id: int, line: str) -> None:
        if self.on_note is not None:
            self.on_note(turn_id, line)

    # ------------------------------------------------------------------ model i narzędzia

    async def _model_turn(self, turn_id: int, tools: list[dict[str, Any]], draft: dict[str, PlannedCall]):
        retries = 0

        def show(delta: str, splitter: SpokenSplitter, marks: MarkFilter) -> None:
            text, spoken = splitter.feed(delta)
            if spoken:
                self._say(turn_id, split_marks(spoken)[0], draft)
            if text := marks.feed(text):
                self.sink(AnswerDelta(turn_id, text))

        while True:
            splitter, marks = SpokenSplitter(), MarkFilter()
            self._asked_at = self.wall()
            try:
                turn = await self.model.stream_turn(
                    system=SYSTEM_PROMPT,
                    messages=self.messages,
                    tools=tools,
                    on_progress=lambda text: self.sink(Progress(turn_id, text)),
                    on_text=lambda text, splitter=splitter, marks=marks: show(text, splitter, marks),
                )
                self._context = turn.context_tokens or self._context
                return turn
            except ValueError:
                # Model wysłał wejście narzędzia, którego nie da się sparsować; ponawiamy turę.
                retries += 1
                if retries > MAX_JSON_RETRIES:
                    raise ModelError("Coś poszło nie tak. Spróbuj jeszcze raz.", "nieczytelne wejście narzędzia")

    def _with_local_tools(self, specs: list[ToolSpec]) -> list[ToolSpec]:
        """Narzędzia gry + lokalne narzędzia wiedzy, rad graczy i Reddita (na końcu, w stałej kolejności,
        żeby nie psuć cache)."""
        local = [
            HISTORY_SPEC,
            *(self.knowledge.specs() if self.knowledge else []),
            *(self.community.specs() if self.community else []),
            *(self.reddit.specs() if self.reddit else []),
        ]
        names = {spec.name for spec in local}
        return [spec for spec in specs if spec.name not in names] + local

    async def _run_tool(self, turn_id: int, use: ToolUse, spec: ToolSpec | None,
                        draft: dict[str, PlannedCall], date: str | None = None) -> ToolOutcome:
        if spec is None:
            if use.name in REDDIT_NAMES:
                return not_configured()
            if use.name in COMMUNITY_NAMES:
                return community_not_configured()
            return ToolOutcome([text_block(f"Unknown tool: {use.name}")], is_error=True)
        problem = schema_problem(use.input, spec.input_schema)
        if problem:
            return ToolOutcome([text_block(f"Invalid input for {use.name}: {problem}")], is_error=True)
        note = read_note(use.name, spec)
        if note:
            self.sink(Progress(turn_id, note))
        try:
            if spec.kind == "propose":
                return await self._propose(use, draft)
            if use.name == HISTORY_TOOL:
                return said_outcome(self._states.history(use.input["field"], date))
            if self.knowledge is not None and use.name in KNOWLEDGE_NAMES:
                # Zapis notatek i liczników to IO na dysku: poza pętlą zdarzeń.
                return await asyncio.to_thread(self.knowledge.call, use.name, use.input)
            if self.community is not None and use.name in COMMUNITY_NAMES:
                # Natywnie async (sieć); pamięć, notatki i liczniki idą przez to_thread w serwisie.
                # „Sprawdzam w pamięci…” poszło wyżej; „Pytam społeczność…” dopiero przed płatnym zapytaniem.
                return await self.community.call(use.name, use.input, turn_id=turn_id,
                                                 progress=lambda text: self.sink(Progress(turn_id, text)))
            if self.reddit is not None and use.name in REDDIT_NAMES:
                return await self.reddit.call(use.name, use.input)
            return await self.bridge.call(use.name, use.input)
        except Exception as exc:  # noqa: BLE001 - most nie powinien rzucać, ale model musi dostać wynik
            log.exception("Narzędzie %s rzuciło wyjątek", use.name)
            return ToolOutcome([text_block(f"Tool failed: {exc}")], is_error=True)

    async def _after_stop(self, start: int) -> None:
        """Gracz zatrzymał Supportera: oddajemy mysz i zamykamy historię tak, żeby była poprawna."""
        try:
            await asyncio.shield(self.bridge.stop_input())
        except Exception:  # noqa: BLE001
            log.exception("stop_input nie powiódł się")
        self._drop_waiting_search(start)
        pending = pending_tool_uses(self.messages)
        if pending:
            self.messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": tool_id, "is_error": True,
                 "content": [text_block("Gracz zatrzymał Supportera przed wykonaniem tego kroku.")]}
                for tool_id in pending
            ]})
        if self.messages and self.messages[-1]["role"] == "user":
            self.messages.append({"role": "assistant", "content": [
                text_block("(Gracz zatrzymał mnie w trakcie. Niczego w grze nie zmieniłem, a jeśli przygotowałem propozycję, "
                           "to przepadła.)"),
            ]})

    def _drop_waiting_search(self, start: int) -> None:
        """Wyszukiwania bez wyniku API nie przyjmie z powrotem, nawet gdy po nim są już wyniki innych narzędzi."""
        while len(self.messages) > start + 1 and waiting_for_search(self.messages[start:]):
            self.messages.pop()

    def _rollback(self, start: int, actions: list[JournalEntry], memory_sent: tuple[tuple[int, str, bool], ...],
                  size: int) -> None:
        """Błąd modelu: usuwamy niedokończoną turę. Jeśli Supporter zdążył coś zmienić w grze,
        zostawiamy po tym ślad, żeby następna odpowiedź o tym wiedziała."""
        del self.messages[start:]
        self._memory_sent, self._context = memory_sent, size
        if actions:
            done = "; ".join(entry.text_pl for entry in actions)
            self.messages.append({"role": "user", "content": [text_block(
                f"[Poprzednia prośba przerwana błędem. Zdążyłem już: {done}.]")]})
            self.messages.append({"role": "assistant", "content": [text_block("Rozumiem.")]})


REPORT = {
    "done": ("Zrobione", "ZROBIONE"),
    "unknown": ("Nie wiem, czy gra to przyjęła, sprawdź w grze", "NIE WIADOMO, CZY SIĘ UDAŁO"),
    "failed": ("Nie udało się", "NIE UDAŁO SIĘ"),
    "left": ("Tego nie zacząłem", "NIE ZACZĘTE"),
}
"""Co się stało z każdą zmianą: (nagłówek dla gracza, nagłówek dla modelu)."""


def all_done(groups: dict[str, list[str]]) -> bool:
    return bool(groups["done"]) and not (groups["unknown"] or groups["failed"] or groups["left"])


def for_player(groups: dict[str, list[str]]) -> str:
    if all_done(groups) and len(groups["done"]) == 1:
        return f"{groups['done'][0]}."
    return "\n\n".join(f"{title}:\n\n" + "\n".join(f"- {line}" for line in groups[name])
                       for name, (title, _) in REPORT.items() if groups[name])


def for_model(groups: dict[str, list[str]], date: str | None) -> str:
    parts = [f"{title}: {'; '.join(groups[name])}." for name, (_, title) in REPORT.items() if groups[name]]
    return f"[Supporter wykonał za zgodą gracza, {date or 'data nieznana'}. {' '.join(parts)}]"


def with_question(spoken: str, draft: dict[str, PlannedCall]) -> str:
    """Kto tylko słucha, zgadza się na to, co usłyszał, więc pytanie o zgodę układa kod z prawdziwych argumentów."""
    if not draft:
        return spoken
    calls = list(draft.values())
    what = calls[0].spoken_pl if len(calls) == 1 else f"zrobić te {len(calls)} rzeczy, które widzisz na ekranie"
    return f"{spoken} Mam {what}? Powiedz: zrób to, albo: nie."


def short(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def lane_of(name: str) -> str:
    """Narzędzia z jednego pasa idą po kolei, różne pasy naraz."""
    if name in FILE_TOOLS:
        return "files"
    if name in COMMUNITY_NAMES or name in REDDIT_NAMES or name in KNOWLEDGE_NAMES:
        return "advice"
    return "game"  # okna i mysz: „otwórz zakładkę” musi się skończyć przed „przeczytaj zakładkę”


async def run_in_lanes(uses: Sequence[ToolUse], run: Callable[[ToolUse], Awaitable[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Gdy model prosi naraz o odczyt gry i rady graczy, gracz czeka na dłuższe z nich, nie na sumę.
    Wyniki wracają w kolejności wywołań. Przerwanie tury przerywa wszystkie pasy.
    Wyjątek: rady graczy czekają na odczyty gry (zwykle ok. 1 s), bo idzie z nimi sytuacja gracza."""
    lanes: dict[str, list[int]] = {}
    for position, use in enumerate(uses):
        lanes.setdefault(lane_of(use.name), []).append(position)
    results: list[dict[str, Any]] = [{} for _ in uses]

    game_read = asyncio.Event()
    if "game" not in lanes:
        game_read.set()

    async def work(lane: str, positions: list[int]) -> None:
        for position in positions:
            if uses[position].name in COMMUNITY_NAMES:
                await game_read.wait()
            results[position] = await run(uses[position])
        if lane == "game":
            game_read.set()

    async with asyncio.TaskGroup() as group:
        for lane, positions in lanes.items():
            group.create_task(work(lane, positions))
    return results


ON_DEMAND = frozenset({
    "tongs_state", "tongs_player", "tongs_units", "tongs_selection", "tongs_cursor", "tongs_ui_find",
    "tongs_province_open", "tongs_province_goto", "tongs_map_mode", "tongs_scroll",
    "game_alert_open", "game_sejm_issues", "knowledge_save", "knowledge_list_tags",
})
"""Rzadkie narzędzia, których opis model wczytuje dopiero, gdy ich potrzebuje: tester użył z nich dwóch, po razie, a
wszystkie razem zajmują ok. 5 tys. tokenów w każdym kroku. Nie ma tu narzędzi, które ustawiają coś w grze, ani
odczytów, z których model bierze do nich nazwy. Każda nazwa musi stać w poleceniu, inaczej model o niej nie wie."""


def api_tool(spec: ToolSpec) -> dict[str, Any]:
    tool: dict[str, Any] = {
        "name": spec.name,
        "description": spec.description,
        "input_schema": spec.input_schema,
        "eager_input_streaming": True,
    }
    if spec.name in ON_DEMAND:
        tool["defer_loading"] = True
    return tool


def exchange(entry: tuple[str, str, str], limit: int) -> list[str]:
    date, question, answer = entry
    return [f"Gracz ({date or 'data nieznana'}): {short(question, RECENT_QUESTION)}", f"Ty: {short(answer, limit)}"]


def text_block(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def outcome_text(outcome: ToolOutcome) -> str:
    return "\n".join(str(block.get("text", "")) for block in outcome.content if block.get("type") == "text")


def tool_result(use: ToolUse, outcome: ToolOutcome) -> dict[str, Any]:
    block: dict[str, Any] = {
        "type": "tool_result",
        "tool_use_id": use.id,
        "content": outcome.content or [text_block("(no output)")],
    }
    if outcome.is_error:
        block["is_error"] = True
    return block


def schema_problem(value: Any, schema: dict[str, Any]) -> str | None:
    """Wejście z eager streaming nie jest sprawdzane przez API: sprawdzamy sami."""
    if not isinstance(value, dict):
        return "input must be a JSON object"
    try:
        jsonschema.validate(value, schema)
    except jsonschema.ValidationError as exc:
        return exc.message
    except jsonschema.SchemaError:
        log.warning("Zły schemat narzędzia: %s", json.dumps(schema)[:300])
    return None


def waiting_for_search(messages: list[dict[str, Any]]) -> bool:
    """Czy zostało wyszukiwanie w sieci bez wyniku."""
    asked, answered = set(), set()
    for message in messages:
        for block in message["content"]:
            get = block.get if isinstance(block, dict) else lambda name, block=block: getattr(block, name, None)
            if get("type") == "server_tool_use":
                asked.add(get("id"))
            answered.add(get("tool_use_id"))
    return bool(asked - answered)


def pending_tool_uses(messages: list[dict[str, Any]]) -> list[str]:
    """Id wywołań narzędzi z ostatniej odpowiedzi modelu, które nie dostały wyniku."""
    if not messages or messages[-1]["role"] != "assistant":
        return []
    ids = []
    for block in messages[-1]["content"]:
        kind = block.get("type") if isinstance(block, dict) else getattr(block, "type", None)
        if kind == "tool_use":
            ids.append(block["id"] if isinstance(block, dict) else block.id)
    return ids
