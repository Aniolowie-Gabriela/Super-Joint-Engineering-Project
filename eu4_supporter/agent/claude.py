"""Klient Claude: strumieniowa pętla rozmowy (Sonnet) i szybkie decyzje JSON (Haiku)."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any, Callable

import anthropic

from eu4_supporter.config import COMMUNITY_DOMAINS, EFFORT, FAST_MODEL, MAIN_MODEL
from eu4_supporter.contracts import ModelError, ModelTurn, Source, ToolUse

if TYPE_CHECKING:
    from eu4_supporter.api_log import ApiLog

log = logging.getLogger("supporter.claude")

BETAS = [
    "server-side-fallback-2026-07-01",   # fallbacks="default": odmowa modelu -> inny model w tym samym wywołaniu
    "thinking-display-updates-2026-08-18",  # krótkie notatki modelu między narzędziami
    "compact-2026-09-04",                 # streszczanie rozmowy na żądanie; potrzebne też, gdy wraca samo streszczenie
]

COMPACTION_INSTRUCTIONS = """\
Streść tę rozmowę wewnątrz znaczników <summary></summary>. Streszczenie zastąpi całą dotychczasową rozmowę: \
dalej będziesz mieć tylko je i nowe wiadomości gracza, więc czego tu nie zapiszesz, to przepadnie.

Nie wywołuj żadnych narzędzi. Odpowiedz samym tekstem streszczenia: bez rady dla gracza i bez znaczników \
<glos> i <ustalenie>.

Zapisz po kolei (punkt bez treści pomiń):
1. Kampania: kraj z tagiem i data w grze z ostatniej wiadomości gracza.
2. Plan: cel kampanii, tylko jeśli podał go gracz, jego słowami, i to, co sam teraz robi. Celu, który to ty \
proponowałeś, tu nie wpisuj.
3. Decyzje gracza: co postanowił, kiedy (data w grze) i dlaczego. Tylko to, co sam powiedział albo potwierdził. \
Twoja rada, na którą nie odpowiedział albo rzucił tylko „ok” czy „dzięki”, nie jest jego decyzją: jej miejsce \
jest w punkcie 7. Znacznik <ustalenie> w twojej odpowiedzi to tylko próba zapisu, a nie dowód decyzji.
4. Zmiany, które wykonałeś w grze za jego zgodą, i te, których nie chciał.
5. Odrzucone: czego gracz nie chciał i z jakiego powodu, żebyś nie proponował tego znowu.
6. Styl: jak gracz lubi grać, o co prosił w sprawie twoich odpowiedzi i które pojęcia z gry już mu wyjaśniłeś.
7. Ostatnia rada: co poleciłeś, dlaczego, skąd to wiesz (pliki gry, rady graczy, twoja ocena) i czy wiadomo, \
że gracz to zrobił.
8. Otwarte sprawy: tylko to, o co gracz prosił i na co nadal czeka. Swoich rad nie zamieniaj w listę zadań.

Pomiń:
- odczyty, które się starzeją: dukaty, siłę ludzką, stabilność, punkty władzy, armie, oblężenia, alerty, listy \
kandydatów, otwarte okna. Gdy będą potrzebne, odczytasz je z gry od nowa. Liczbę zostaw tylko wtedy, gdy była \
powodem decyzji, i podaj przy niej datę z gry;
- surowe wyniki narzędzi, treść plików gry i notatek, przebieg szukania;
- sprawy zakończone, które nie wpływają na dalszą grę.

Jeśli rozmowa zaczyna się od wcześniejszego streszczenia albo ostatnich pytań sprzed przerwy, przenieś z nich \
wszystko, co nadal obowiązuje, a gdy coś się zmieniło, zapisz tylko nową wersję. List ustaleń i rad nie \
przepisuj: dostajesz je osobno, aktualne. Słowa gracza \
oddawaj blisko tego, jak je powiedział; swoje wyjaśnienia skracaj do wniosku. Nie dopisuj niczego, czego nie \
było w rozmowie. Po polsku, w krótkich punktach, najwyżej 600 słów. Gdy brakuje miejsca, skracaj najpierw \
punkt 7, nigdy 2, 3 i 5.
"""
"""Zastępuje domyślne polecenie API. Streszczenia nigdy nie pokazujemy graczowi: może powtórzyć wszystko z rozmowy."""

CACHE: dict[str, Any] = {"type": "ephemeral", "ttl": "1h"}
"""Polecenie i opis narzędzi (ok. 18 tys. tokenów, zmierzone 2026-12-28) są stałe, więc trzymamy je godzinę: gracz
czasem pyta co kilkanaście minut."""
TALK_CACHE: dict[str, Any] = {"type": "ephemeral"}
"""Rozmowa i odczyty: 5 minut. Zapis na godzinę kosztuje 2x cenę wejścia zamiast 1,25x, a odczyty i tak znikają
po odpowiedzi. Dłuższe znaczniki muszą stać przed krótszymi: polecenie jest zawsze pierwsze."""

COMMUNITY_TOOLS: list[dict[str, Any]] = [
    {
        "type": "web_search_20260318",
        "name": "web_search",
        "max_uses": 5,
        "allowed_domains": list(COMMUNITY_DOMAINS),
        "allowed_callers": ["direct"],   # bez tego API dokłada narzędzie do kodu: 3,6 tys. tokenów w każdym kroku
        "defer_loading": True,
    },
    {
        "type": "web_fetch_20260318",
        "name": "web_fetch",
        "max_uses": 4,
        "allowed_domains": list(COMMUNITY_DOMAINS),
        "allowed_callers": ["direct"],
        "defer_loading": True,
        "max_content_tokens": 8000,
    },
]

TOOL_SEARCH: dict[str, Any] = {"type": "tool_search_tool_regex_20251119", "name": "tool_search_tool_regex"}
"""Narzędzia z ``defer_loading`` nie zajmują miejsca w rozmowie, dopóki model nie poszuka ich po nazwie
(nazwy zna z polecenia). Szukanie robi serwer API w ramach tej samej odpowiedzi."""

SEARCH_NOTE = "Szukam na wiki i forum…"
FETCH_NOTE = "Czytam stronę…"


NO_CREDIT = "Na koncie Claude skończyły się środki. Doładuj je na platform.claude.com/spending/billing."


def _out_of_credit(exc: Exception) -> bool:
    if isinstance(exc, (anthropic.PaymentRequiredError, anthropic.EnforcedSpendLimitReachedError,
                        anthropic.ContractSpendLimitReachedError)):
        return True
    if getattr(exc, "type", None) == "billing_error":
        return True
    # to samo bywa zwykłym 400; bez tego gracz czytałby „Zacznij nową rozmowę” i kręcił się w kółko
    return isinstance(exc, anthropic.BadRequestError) and "credit balance" in str(exc).lower()


def player_message(exc: Exception) -> str:
    """Jedna linijka dla gracza: co się stało i co zrobić."""
    if _out_of_credit(exc):
        return NO_CREDIT
    if isinstance(exc, anthropic.AuthenticationError):
        return "Klucz Claude nie działa. Wklej nowy klucz."
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "Ten klucz nie ma dostępu do Claude. Sprawdź konto w konsoli Anthropic."
    if isinstance(exc, anthropic.NotFoundError):
        return "Model Claude jest niedostępny dla tego klucza."
    if isinstance(exc, anthropic.RateLimitError):
        return "Za dużo pytań naraz. Spróbuj za minutę."
    if isinstance(exc, (anthropic.APITimeoutError, anthropic.APIConnectionError)):
        return "Brak połączenia z internetem. Spróbuj za chwilę."
    if isinstance(exc, (anthropic.InternalServerError, anthropic.OverloadedError)):
        return "Claude jest teraz przeciążony. Spróbuj za chwilę."
    if isinstance(exc, anthropic.BadRequestError):
        return "Coś poszło nie tak w rozmowie. Zacznij nową rozmowę."
    return "Coś poszło nie tak. Spróbuj jeszcze raz."


def request_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Cała lista narzędzi zapytania. Musi być taka sama w każdym kroku rozmowy i w streszczeniu: inaczej przepada
    cache, a odesłane myśli modelu kończą się błędem 400."""
    return [TOOL_SEARCH, *tools, *COMMUNITY_TOOLS]


class ClaudeClient:
    """Implementacja ``ModelClient``."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        main_model: str = MAIN_MODEL,
        fast_model: str = FAST_MODEL,
        client: anthropic.AsyncAnthropic | None = None,
        api_log: ApiLog | None = None,
    ) -> None:
        self._api_log = api_log   # tylko w wersji dla testera
        if client is None:
            # Bez klucza SDK sam szuka ANTHROPIC_API_KEY / profilu `ant auth login`.
            options: dict[str, Any] = {"api_key": api_key} if api_key else {}
            if api_log is not None:
                options["http_client"] = anthropic.DefaultAsyncHttpxClient(event_hooks={"request": [api_log.on_request]})
            client = anthropic.AsyncAnthropic(**options)
        self._client = client
        self.main_model = main_model
        self.fast_model = fast_model

    async def close(self) -> None:
        await self._client.close()

    async def stream_turn(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_progress: Callable[[str], None],
        on_text: Callable[[str], None],
    ) -> ModelTurn:
        try:
            async with self._client.beta.messages.stream(
                model=self.main_model,
                max_tokens=64000,
                system=[{"type": "text", "text": system, "cache_control": CACHE}],
                messages=messages,
                tools=request_tools(tools),
                betas=BETAS,
                fallbacks="default",
                thinking={"type": "adaptive", "display": "updates"},
                output_config={"effort": EFFORT},
                cache_control=TALK_CACHE,
            ) as stream:
                async for event in stream:
                    self._forward(event, on_progress, on_text)
                message = await stream.get_final_message()
        except ValueError:
            # Wejście narzędzia, którego SDK nie umiało sparsować (eager streaming): pętla ponowi turę.
            raise
        except anthropic.APIError as exc:
            log.warning("Błąd API (%s): %s", type(exc).__name__, exc)
            raise ModelError(player_message(exc), f"{type(exc).__name__}: {exc}") from exc

        log.info(
            "tura: stop=%s model=%s usage=%s", message.stop_reason, message.model,
            getattr(message, "usage", None),
        )
        for block in message.content:
            if getattr(block, "type", "") == "server_tool_use":
                log.info("na serwerze: %s %s", block.name, getattr(block, "input", None))
        if self._api_log is not None:
            self._api_log.answer(message)
        return to_model_turn(message)

    async def compact(
        self, *, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> list[Any] | None:
        """Streszczenie całej rozmowy jednym zapytaniem. Model, polecenie, narzędzia i znaczniki cache jak w
        ``stream_turn``: inaczej zapłacilibyśmy za całą rozmowę od nowa, zamiast odczytać ją z cache."""
        try:
            async with self._client.beta.messages.stream(
                model=self.main_model,
                max_tokens=16000,
                system=[{"type": "text", "text": system, "cache_control": CACHE}],
                messages=messages,
                tools=request_tools(tools),
                betas=BETAS,
                thinking={"type": "adaptive", "display": "updates"},
                output_config={"effort": EFFORT},
                cache_control=TALK_CACHE,
                compaction={"type": "summarize", "instructions": COMPACTION_INSTRUCTIONS},
            ) as stream:
                message = await stream.get_final_message()
        except (anthropic.APIError, ValueError) as exc:
            log.warning("Streszczenie rozmowy nie powiodło się (%s): %s", type(exc).__name__, exc)
            return None
        log.info("streszczenie: stop=%s usage=%s", message.stop_reason, getattr(message, "usage", None))
        if self._api_log is not None:
            self._api_log.answer(message)
        if message.stop_reason != "compaction" or not message.content or not message.content[0].content:
            return None
        return list(message.content)

    @staticmethod
    def _forward(event: Any, on_progress: Callable[[str], None], on_text: Callable[[str], None]) -> None:
        kind = getattr(event, "type", "")
        if kind == "content_block_delta" and getattr(event.delta, "type", "") == "text_delta":
            on_text(event.delta.text)
        elif kind == "content_block_start":
            block = event.content_block
            if getattr(block, "type", "") == "server_tool_use" and block.name in ("web_search", "web_fetch"):
                on_progress(FETCH_NOTE if block.name == "web_fetch" else SEARCH_NOTE)
        elif kind == "content_block_stop":
            block = getattr(event, "content_block", None)
            if getattr(block, "type", "") == "thinking":
                note = (getattr(block, "thinking", "") or "").strip()
                if note:
                    on_progress(first_line(note))

    async def decide_json(
        self, *, system: str, content: list[dict[str, Any]], schema: dict[str, Any]
    ) -> dict[str, Any]:
        try:
            message = await self._client.messages.create(
                model=self.fast_model,
                max_tokens=4000,
                system=system,
                messages=[{"role": "user", "content": content}],
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            )
        except anthropic.APIError as exc:
            log.warning("Błąd API przy decyzji (%s): %s", type(exc).__name__, exc)
            raise ModelError(player_message(exc), f"{type(exc).__name__}: {exc}") from exc
        if message.stop_reason == "refusal":
            raise ModelError("Supporter nie podjął tej decyzji. Zdecyduj sam.", "refusal")
        text = next((b.text for b in message.content if getattr(b, "type", "") == "text"), "")
        try:
            value = json.loads(text)
        except ValueError as exc:
            raise ModelError("Supporter nie podjął tej decyzji. Zdecyduj sam.", f"zły JSON: {text[:200]}") from exc
        if not isinstance(value, dict):
            raise ModelError("Supporter nie podjął tej decyzji. Zdecyduj sam.", f"nie obiekt: {text[:200]}")
        return value


def first_line(text: str, limit: int = 140) -> str:
    line = text.strip().splitlines()[0].strip() if text.strip() else ""
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def kept_blocks(content: list[Any]) -> list[Any]:
    """Gdy model odmówił w połowie i dokończył zapasowy, jego urwanych myśli i wywołań narzędzi nie wykonujemy
    ani nie odsyłamy (dokumentacja: „Send the turn back”). Zwykła odpowiedź przechodzi bez zmian."""
    kinds = [getattr(block, "type", "") for block in content]
    if "fallback" not in kinds:
        return list(content)
    last = len(kinds) - 1 - kinds[::-1].index("fallback")
    answered = {getattr(block, "tool_use_id", None) for block in content}
    return [block for n, (kind, block) in enumerate(zip(kinds, content)) if n >= last
            or kind not in ("tool_use", "thinking", "redacted_thinking", "connector_text", "server_tool_use")
            or kind == "server_tool_use" and block.id in answered]


def to_model_turn(message: Any) -> ModelTurn:
    content = kept_blocks(message.content)
    tool_uses: list[ToolUse] = []
    texts: list[str] = []
    cited: dict[str, Source] = {}
    found: dict[str, Source] = {}
    for block in content:
        kind = getattr(block, "type", "")
        if kind == "tool_use":
            raw = block.input if isinstance(block.input, dict) else {}
            tool_uses.append(ToolUse(id=block.id, name=block.name, input=dict(raw)))
        elif kind == "text":
            texts.append(block.text)
            for citation in getattr(block, "citations", None) or []:
                url = getattr(citation, "url", None)
                if url:
                    cited.setdefault(url, Source(getattr(citation, "title", None) or url, url))
        elif kind == "web_search_tool_result":
            results = getattr(block, "content", None)
            if isinstance(results, list):  # lista = wyniki; obiekt = błąd wyszukiwania
                for item in results:
                    url = getattr(item, "url", None)
                    if url:
                        found.setdefault(url, Source(getattr(item, "title", None) or url, url))
    # Pokazujemy źródła, na które odpowiedź się powołuje; bez cytatów - kilka pierwszych wyników.
    sources = list(cited.values()) or list(found.values())[:MAX_UNCITED_SOURCES]
    return ModelTurn(
        content=content,
        stop_reason=message.stop_reason,
        tool_uses=tool_uses,
        text="".join(texts).strip(),
        sources=sources,
        context_tokens=context_tokens(getattr(message, "usage", None)),
    )


def context_tokens(usage: Any) -> int:
    """Ile tokenów ma rozmowa po tej odpowiedzi. Z ostatniego przebiegu modelu: suma na górze liczy ten sam cache
    kilka razy, gdy w jednej odpowiedzi było wyszukiwanie w sieci."""
    passes = [step for step in getattr(usage, "iterations", None) or []
              if getattr(step, "type", "") in ("message", "fallback_message")]
    last = passes[-1] if passes else usage
    return sum(getattr(last, name, None) or 0 for name in
               ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens"))


MAX_UNCITED_SOURCES = 4
