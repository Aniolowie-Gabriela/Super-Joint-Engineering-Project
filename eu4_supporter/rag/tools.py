"""Narzędzia bazy RAG z plików gry dla modelu (``game_facts_search``, ``game_conditions``, …).

Obsługuje je agent lokalnie, synchronicznie (SQLite, ~0,5 s): z pętli zdarzeń przez
``asyncio.to_thread``. Są typu ``read``, więc nie pauzują gry. Wyniki są zwięzłe: przycięty tekst
i zawsze cytat ``plik:linia`` (pliki gry) albo adres (wiki, strategie)."""

from __future__ import annotations

import json
import logging
from typing import Any

from eu4_supporter.contracts import ToolOutcome, ToolSpec
from eu4_supporter.rag.index import RagIndex, is_game_file

log = logging.getLogger("eu4_supporter.rag")

SEARCH_TOOL = "game_facts_search"
CONDITIONS_TOOL = "game_conditions"
MODIFIER_TOOL = "game_modifier_sources"
MISSION_TOOL = "game_mission_path"
PROVINCE_TOOL = "game_province"
ROUTE_TOOL = "game_province_route"
WHY_TOOL = "game_why_connected"
CHOICE_TOOL = "game_choice_effects"

MAX_LIMIT = 8
MAX_TEXT = 1100
"""Jak ``find_passages`` w ``sources/eu4/mechanics/mcp_server.py``."""
MAX_OUTPUT = 12000
MAX_DICT_KEYS = 40
MAX_REPORT = 10000
"""Raport warunków (wszystkie bloki: potential, allow, …) w jednym kawałku."""
"""Przy cięciu (``fit``) słownik zachowuje najwyżej tyle pól."""
"""Górna granica znaków jednego wyniku (koszt tokenów)."""
MAX_LIST = 30
MAX_MODIFIER_LIMIT = 25
MAX_CHOICES = 8
CHOICE_KINDS = ("idea_groups", "policies", "advisors", "estate_privileges", "government_reforms")

GAME_FILE_LABEL = "[fakt z plików gry · indeks]"
LABELS = {
    "checked_game_rule": "[reguła sprawdzona w plikach gry]",
    "game_fact": "[fakt z plików gry · karta]",
    "derived_index": "[zestawienie z plików gry]",
    "game_tooltip": "[podpowiedź z gry]",
    "cwtools_config": "[słownik skryptów cwtools]",
    "wiki": "[wiki EU4]",
    "curated_strategy": "[strategia graczy]",
    "youtube": "[film graczy · YouTube]",
    "patch_notes": "[notatki do patcha]",
    "user_source": "[własne źródło]",
}
GAME_DERIVED_LABEL = "[zestawienie z plików gry]"
PATH_KEYS = ("source_path", "file", "path")
OTHER_LABEL = "[baza plików gry]"

NOISE_KEYS = frozenset({
    "chunk_id", "document_id", "related", "other_sections", "retrieval", "source_sha256", "encoding",
    "label_ref", "aliases", "cx", "cy", "pixels", "game_version", "scope", "section",
})

FACTS_DESCRIPTION = (
    "Optional state of the player's country read from the game; with it every condition is checked as "
    "met / not met / unknown (a missing key is unknown, never false). Every key is optional: tag, religion, "
    "religion_group, primary_culture, culture_group, government, technology_group, capital (province id); "
    "numbers in script units: adm_tech, dip_tech, mil_tech, treasury, stability, prestige, legitimacy, "
    "manpower (thousands), army_size (regiments), num_of_cities, total_development, ...; booleans: is_at_war, "
    "is_subject, is_emperor, has_regency, ai, is_great_power, ...; lists: owned_provinces, core_provinces "
    "(ids), flags, modifiers, reforms, ideas, completed_missions, estate_privileges, advisors, allies, "
    "junior_partners, previous_tags; ruler: {adm, dip, mil, age}, heir: {age}; idea_groups: {group: ideas "
    "taken}; estate_loyalty / estate_influence: {estate: number}; global: year, month, dlc, existing_tags, "
    "countries: {TAG: country facts}. Example: {\"tag\": \"POL\", \"adm_tech\": 9, \"stability\": 1, "
    "\"year\": 1470, \"ruler\": {\"adm\": 3}}. After game_country_overview in this conversation its values "
    "(tag, year, stability, treasury, prestige, legitimacy, manpower, adm/dip/mil_power, rivals, advisors, "
    "estates) are added automatically (only for the same country, until your next action in the game: then read the "
    "overview again); keys you pass override them."
)

RAG_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name=SEARCH_TOOL,
        kind="read",
        description=(
            "Searches the local index of the EU4 1.37.5 game files (scripts, history, defines, map) plus "
            "checked rules, the EU4 wiki and curated strategy. Use it FIRST for numbers, costs, conditions "
            "and effects: decisions, missions, events, ideas, reforms, privileges, buildings. Query in English "
            "or Polish keywords or a script id, e.g. \"pol_commonwealth\" or \"advisor cost\". Every result "
            "starts with a label: \"[fakt z plików gry · indeks]\" is a passage of a game file (certain), "
            "\"[wiki EU4]\" / \"[strategia graczy]\" are secondary. Each result has cite (file:line or "
            "address); read more of that file with game_file_read when the passage is cut."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 2, "maxLength": 300},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": 5},
                "game_files_only": {"type": "boolean", "default": False,
                                    "description": "Only passages of game files with exact lines."},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name=CONDITIONS_TOOL,
        kind="read",
        description=(
            "Explains in Polish the conditions (potential, allow, trigger) of a decision, mission or event "
            "by its script id, e.g. \"pol_commonwealth\". With facts it checks them against the player's "
            "country and lists what is not met and what is unknown."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "minLength": 2, "maxLength": 120,
                           "description": "Script id of a decision, mission or event."},
                "facts": {"type": "object", "description": FACTS_DESCRIPTION},
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name=MODIFIER_TOOL,
        kind="read",
        description=(
            "Where to get a modifier (e.g. \"discipline\", \"dyscyplina\", \"ae_impact\"): ideas, reforms, "
            "policies, privileges, advisors and other sources with values, conditions and file:line, "
            "sorted by value. choices_only=true (default) skips event and static modifiers."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "minLength": 2, "maxLength": 120},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_MODIFIER_LIMIT, "default": 10},
                "choices_only": {"type": "boolean", "default": True},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name=MISSION_TOOL,
        kind="read",
        description=("Missions that must be completed before a mission (in order) and missions it unlocks, "
                     "by the mission's script id."),
        input_schema={
            "type": "object",
            "properties": {"symbol": {"type": "string", "minLength": 2, "maxLength": 120}},
            "required": ["symbol"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name=PROVINCE_TOOL,
        kind="read",
        description=("A province at the 1444 start (by name or id): area, region, trade node, owner, "
                     "development, trade good and neighbours."),
        input_schema={
            "type": "object",
            "properties": {"name_or_id": {"type": "string", "minLength": 1, "maxLength": 80}},
            "required": ["name_or_id"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name=ROUTE_TOOL,
        kind="read",
        description=("Shortest path between two provinces (names or ids) over land and straits; "
                     "allow_sea=true also uses sea zones."),
        input_schema={
            "type": "object",
            "properties": {
                "origin": {"type": "string", "minLength": 1, "maxLength": 80},
                "destination": {"type": "string", "minLength": 1, "maxLength": 80},
                "allow_sea": {"type": "boolean", "default": False},
            },
            "required": ["origin", "destination"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name=WHY_TOOL,
        kind="read",
        description=("Shortest chain of script references between two script ids (e.g. a decision, a flag "
                     "and a mission), with files and lines: why one thing depends on the other."),
        input_schema={
            "type": "object",
            "properties": {
                "source": {"type": "string", "minLength": 2, "maxLength": 120},
                "target": {"type": "string", "minLength": 2, "maxLength": 120},
            },
            "required": ["source", "target"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name=CHOICE_TOOL,
        kind="read",
        description=(
            "Compares options of a choice screen from the game files: modifiers with values and conditions "
            "of each option. kind: idea_groups, policies, advisors, estate_privileges or government_reforms; "
            "names: script ids or names shown in the game (at most 8)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": list(CHOICE_KINDS)},
                "names": {"type": "array", "minItems": 1, "maxItems": MAX_CHOICES,
                          "items": {"type": "string", "minLength": 1, "maxLength": 120}},
            },
            "required": ["kind", "names"],
            "additionalProperties": False,
        },
    ),
)
RAG_NAMES = frozenset(spec.name for spec in RAG_SPECS)

PROGRESS_NOTES = {
    SEARCH_TOOL: "Sprawdzam w bazie plików gry…",
    CONDITIONS_TOOL: "Sprawdzam warunki w plikach gry…",
    MODIFIER_TOOL: "Szukam, skąd wziąć ten modyfikator…",
    MISSION_TOOL: "Sprawdzam drzewko misji…",
    PROVINCE_TOOL: "Sprawdzam prowincję w plikach gry…",
    ROUTE_TOOL: "Wyznaczam drogę między prowincjami…",
    WHY_TOOL: "Sprawdzam powiązania w skryptach gry…",
    CHOICE_TOOL: "Porównuję opcje według plików gry…",
}

NOT_CONFIGURED = ("Baza plików gry nie jest dostępna (nie zbudowano jej albo jest dla innej wersji gry). "
                  "Użyj game_files_search i game_file_read.")


def not_configured() -> ToolOutcome:
    return ToolOutcome(_text(NOT_CONFIGURED), is_error=True)


# --------------------------------------------------------------------------- formatowanie

def _text(value: Any) -> list[dict[str, Any]]:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return [{"type": "text", "text": text}]


def trim(text: str, limit: int = MAX_TEXT, more: str = "") -> str:
    """Tekst do ``limit`` znaków, cięty na końcu wiersza (jak ``find_passages``)."""
    text = str(text or "")
    if len(text) <= limit:
        return text
    cut = limit - 20
    head = text[:cut].rsplit("\n", 1)[0] or text[:cut]
    return head + "\n[…]" + (f" {more}" if more else "")


def cite(record: dict[str, Any]) -> str | None:
    """``plik:linia`` (albo ``plik:od-do``) dla plików gry, adres dla źródeł z sieci."""
    path = next((value for key in PATH_KEYS if isinstance(value := record.get(key), str) and value), "")
    lines = record.get("lines")
    line = record.get("line")
    if path and not path.startswith(("http://", "https://")):
        if isinstance(lines, (list, tuple)) and len(lines) == 2 and isinstance(lines[0], int) and lines[0] > 0:
            return f"{path}:{lines[0]}" if lines[0] == lines[1] else f"{path}:{lines[0]}-{lines[1]}"
        if isinstance(line, int) and line > 0:
            return f"{path}:{line}"
    url = next((value for key in ("source_url", "citation_url") if isinstance(value := record.get(key), str)
                and value), "") or (path if path.startswith(("http://", "https://")) else "")
    if url:
        return str(url)
    return path or None


def label(record: dict[str, Any]) -> str:
    if is_game_file(record):
        return GAME_FILE_LABEL
    kind = str(record.get("source_type") or "")
    if kind in LABELS:
        return LABELS[kind]
    if kind.startswith("game_") or kind == "engine_parameter":
        return GAME_DERIVED_LABEL
    return OTHER_LABEL


def readable_path(path: str) -> bool:
    """Czy ``game_file_read`` otworzy ten plik (te same reguły co ``GameFiles.resolve``)."""
    from pathlib import PurePosixPath

    from eu4_supporter.game.files import SUFFIXES, GameFileError, normalize_relative
    try:
        rel = normalize_relative(path).rstrip("/")
    except GameFileError:
        return False
    return bool(rel) and PurePosixPath(rel).suffix.lower() in SUFFIXES


def format_record(record: dict[str, Any], limit: int = MAX_TEXT) -> dict[str, Any]:
    """Jeden wynik wyszukiwania: etykieta, tytuł, cytat i przycięty tekst."""
    where = cite(record)
    more = ""
    if is_game_file(record) and where and readable_path(str(record.get("source_path") or "")):
        lines = record["lines"]
        more = f"Doczytaj: game_file_read path=\"{record['source_path']}\" start_line={lines[0]}."
    item: dict[str, Any] = {"label": label(record), "title": record.get("title") or record.get("symbol") or ""}
    if record.get("symbol") and record.get("symbol") != item["title"]:
        item["symbol"] = record["symbol"]
    if where:
        item["cite"] = where
    refs = [cite(ref) for ref in record.get("game_refs") or [] if isinstance(ref, dict)]
    refs = [ref for ref in refs if ref]
    if refs:
        item["game_refs"] = refs[:4]
    item["text"] = trim(record.get("text") or "", limit, more)
    return item


def compact(value: Any, text_limit: int = 600, depth: int = 0, list_limit: int | None = None) -> Any:
    """Wynik adaptera bez pól technicznych, z cytatami ``plik:linia`` i przyciętymi tekstami/listami."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        cited = {key for key in (*PATH_KEYS, "source_url", "citation_url") if isinstance(value.get(key), str)}
        where = cite(value) if cited else None
        kept = 0
        for key, item in value.items():
            if key in NOISE_KEYS or where and (key in cited or key in ("lines", "line")):
                continue
            if list_limit is not None and kept >= max(MAX_DICT_KEYS, list_limit):
                out["…"] = f"jeszcze {len(value) - kept} pól pominiętych"
                break
            kept += 1
            if item is None or item == "" or item == [] or item == {}:
                continue
            out[key] = compact(item, text_limit, depth + 1, list_limit)
        if where:
            out["cite"] = where
        return out
    if isinstance(value, (list, tuple)):
        values = list(value)
        if list_limit is None or len(values) <= list_limit:
            return [compact(item, text_limit, depth + 1, list_limit) for item in values]
        # początek i ostatni element (np. cel trasy, ostatnia misja), środek pominięty
        head = [compact(item, text_limit, depth + 1, list_limit) for item in values[:max(1, list_limit - 1)]]
        items = head + [f"[… pominięto {len(values) - len(head) - 1}]",
                        compact(values[-1], text_limit, depth + 1, list_limit)]
        return items
    if isinstance(value, str):
        return trim(value, text_limit)
    return value


def fit(value: Any) -> str:
    """Poprawny JSON wyniku mieszczący się w ``MAX_OUTPUT``: coraz krótsze teksty, potem krótsze listy,
    na końcu sam przycięty tekst w polu ``text`` (nigdy ucięty w środku JSON)."""
    for list_limit in (None, MAX_LIST, 12, 6, 3):
        for limit in (1500, 800, 400, 200):
            text = json.dumps(compact(value, limit, list_limit=list_limit), ensure_ascii=False)
            if len(text) <= MAX_OUTPUT:
                return text
    note = "Wynik był za długi; zawęź pytanie (mniej opcji lub nazw)."
    keep = MAX_OUTPUT - 300
    while True:  # przycięty tekst jako napis; po escapowaniu musi się zmieścić
        out = json.dumps({"truncated": True, "note": note, "text": text[:keep]}, ensure_ascii=False)
        if len(out) <= MAX_OUTPUT or keep <= 0:
            return out
        keep -= len(out) - MAX_OUTPUT + 50


# --------------------------------------------------------------------------- narzędzia

class RagToolError(Exception):
    """Błąd zgłoszony przez adapter (``{"error": …}``); komunikat po polsku dla modelu."""


class RagTools:
    """Obsługa narzędzi bazy plików gry na otwartym ``RagIndex``."""

    def __init__(self, index: RagIndex) -> None:
        self.index = index
        self.overview_facts: dict[str, Any] = {}
        """Stan kraju z ostatniego ``game_country_overview`` w tej rozmowie (``rag.facts``); czyszczony po
        każdym działaniu w grze (zatrudnienie doradcy, przywilej, wydatki zmieniają stan)."""

    def observe_overview(self, outcome: Any) -> None:
        """Zapamiętuje fakty z wyniku przeglądu kraju; błąd odczytu niczego nie psuje."""
        try:
            from eu4_supporter.rag.facts import facts_from_overview
            facts = facts_from_overview(outcome)
        except Exception:  # noqa: BLE001 - nieznany format: zostają poprzednie fakty
            log.exception("Nie odczytałem faktów z przeglądu kraju")
            return
        if facts:
            self.overview_facts = facts

    def new_conversation(self) -> None:
        self.overview_facts = {}

    def forget_overview(self) -> None:
        """Stan z przeglądu jest nieaktualny (agent coś zrobił w grze)."""
        self.overview_facts = {}

    def specs(self) -> list[ToolSpec]:
        return list(RAG_SPECS)

    def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        handler = {
            SEARCH_TOOL: self._search, CONDITIONS_TOOL: self._conditions, MODIFIER_TOOL: self._modifier,
            MISSION_TOOL: self._mission, PROVINCE_TOOL: self._province, ROUTE_TOOL: self._route,
            WHY_TOOL: self._why, CHOICE_TOOL: self._choice,
        }.get(name)
        if handler is None:
            return ToolOutcome(_text(f"Unknown tool: {name}"), is_error=True)
        try:
            return ToolOutcome(_text(handler(args)))
        except RagToolError as exc:
            return ToolOutcome(_text(f"Baza plików gry: {exc}"), is_error=True)
        except Exception as exc:  # noqa: BLE001 - uszkodzona baza nie może przerwać tury
            log.exception("Narzędzie %s rzuciło wyjątek", name)
            return ToolOutcome(_text(f"Nie udało się odczytać bazy plików gry ({exc}). "
                                     "Sprawdź w plikach gry: game_files_search."), is_error=True)

    # ------------------------------------------------------------------ obsługa

    def _search(self, args: dict[str, Any]) -> str:
        limit = min(MAX_LIMIT, max(1, int(args.get("limit") or 5)))
        records = self.index.search(str(args["query"]), limit, game_files_only=bool(args.get("game_files_only")))
        if not records:
            return json.dumps({"results": [], "hint": (
                "Brak trafień w bazie plików gry. Spróbuj innych słów (po angielsku albo identyfikator "
                "skryptu) albo game_files_search.")}, ensure_ascii=False)
        results = [format_record(record) for record in records[:limit]]
        text = json.dumps({"results": results}, ensure_ascii=False)
        if len(text) > MAX_OUTPUT:  # dużo długich wyników: krótsze fragmenty
            results = [format_record(record, MAX_TEXT // 2) for record in records[:limit]]
            text = json.dumps({"results": results}, ensure_ascii=False)
        return text

    def _conditions(self, args: dict[str, Any]) -> str:
        symbol = str(args["symbol"])
        given = args.get("facts") or None
        facts = given
        state = None
        overview = self.overview_facts
        if overview:
            own = str(overview.get("tag") or "").upper()
            asked = str((given or {}).get("tag") or "").upper()
            if not asked or asked == own:
                from eu4_supporter.rag.facts import merge_facts
                facts = merge_facts(overview, given) or None
                state = (f"game_country_overview ({own or 'kraj gracza'}, rok {overview.get('year', '?')})"
                         + (" + facts" if given else ""))
            else:  # fakty innego kraju: stan gracza nie może się do nich wmieszać
                state = f"facts only (overview is for {own}, not {asked})"
        result = checked(self.index.conditions(symbol, facts))
        out: dict[str, Any] = {"symbol": result.get("symbol", symbol), "mode": result.get("mode")}
        if state:
            out["state_from"] = state
        where = self._symbol_cites(symbol)
        if where:
            out["cite"] = where
        if result.get("note"):
            out["note"] = result["note"]
        # Raport składamy bez ``fit``: jego cięcie tekstów do 1500 znaków gubiło sekcję allow.
        if "report" in result:
            body = {"report": str(result["report"])}
        elif isinstance(result.get("blocks"), dict):
            body = {"blocks": {name: str(text) for name, text in result["blocks"].items()}}
        else:
            body = {}
        for limit in (MAX_REPORT, MAX_REPORT // 2, MAX_REPORT // 4):
            trimmed = {key: (trim(value, limit) if isinstance(value, str)
                             else {k: trim(v, limit // max(1, len(value))) for k, v in value.items()})
                       for key, value in body.items()}
            text = json.dumps({**out, **trimmed}, ensure_ascii=False)
            if len(text) <= MAX_OUTPUT:
                return text
        return fit({**out, **body})

    def _symbol_cites(self, symbol: str) -> list[str]:
        """Gdzie w plikach gry jest definicja symbolu (do cytowania przy warunkach)."""
        try:
            records = self.index.symbol(symbol)
        except Exception:  # noqa: BLE001 - cytat to dodatek, warunki i tak wracają
            log.warning("Nie odczytałem miejsca symbolu %s", symbol, exc_info=True)
            return []
        found: list[str] = []
        for record in records or []:
            where = cite(record) if is_game_file(record) else None
            if where and where not in found:
                found.append(where)
        return found[:3]

    def _modifier(self, args: dict[str, Any]) -> str:
        limit = min(MAX_MODIFIER_LIMIT, max(1, int(args.get("limit") or 10)))
        choices_only = args.get("choices_only")
        result = checked(self.index.modifier_sources(str(args["name"]), limit,
                                                     True if choices_only is None else bool(choices_only)))
        sources = []
        for row in result.get("sources") or []:
            item = {
                "source": row.get("source_title") or row.get("source_symbol"),
                "symbol": row.get("source_symbol"), "family": row.get("family"),
                "value": row.get("raw") if row.get("raw") is not None else row.get("value"),
                "format": row.get("value_format"), "part": row.get("part"),
                "conditions": trim(row.get("conditions") or "", 240), "cite": cite(row),
            }
            sources.append({key: value for key, value in item.items() if value not in (None, "")})
        out: dict[str, Any] = {"modifier": result.get("modifier"), "sources": sources}
        card = result.get("card")
        if isinstance(card, dict) and card.get("text"):
            out["summary"] = {"text": trim(card["text"], 700), "cite": cite(card)}
        return fit(out)

    def _mission(self, args: dict[str, Any]) -> str:
        return fit(checked(self.index.mission_path(str(args["symbol"]))))

    def _province(self, args: dict[str, Any]) -> str:
        return fit(checked(self.index.province(str(args["name_or_id"]))))

    def _route(self, args: dict[str, Any]) -> str:
        return fit(checked(self.index.province_route(str(args["origin"]), str(args["destination"]),
                                                     bool(args.get("allow_sea")))))

    def _why(self, args: dict[str, Any]) -> str:
        return fit(checked(self.index.why_connected(str(args["source"]), str(args["target"]))))

    def _choice(self, args: dict[str, Any]) -> str:
        kind = str(args["kind"])
        if kind not in CHOICE_KINDS:
            raise RagToolError(f"nieznany rodzaj wyboru {kind!r}; dozwolone: {', '.join(CHOICE_KINDS)}.")
        names = [str(name) for name in args.get("names") or []][:MAX_CHOICES]
        return fit(slim_choices(checked(self.index.choice_effects(kind, names))))


def _effect(modifier: dict[str, Any]) -> str:
    """Jeden modyfikator jako krótki napis: „siła piechoty +10% (l. 1249; tylko gdy …)”."""
    text = f"{modifier.get('label_pl') or modifier.get('key')} {modifier.get('shown', modifier.get('value'))}"
    extra = [f"l. {modifier['line']}"] if isinstance(modifier.get("line"), int) else []
    if modifier.get("condition"):
        extra.append(str(modifier["condition"]))
    return text + (f" ({'; '.join(extra)})" if extra else "")


def slim_choices(result: dict[str, Any]) -> dict[str, Any]:
    """Porównanie opcji bez powtórzeń: modyfikatory jako krótkie napisy, suma grupy idei pominięta, gdy są
    części (to te same wartości), różnice jako „etykieta: opcja=wartość, …”. Wszystkie różnice zostają."""
    options = []
    for option in result.get("options") or []:
        item = {key: option[key] for key in ("name", "symbol", "title", "conditions", "cost", "notes",
                                             "also_matches", "also_named") if option.get(key)}
        where = cite(option)
        if where:
            item["cite"] = where
        parts = option.get("parts") or []
        if parts:
            item["parts"] = [{"part": part.get("part"), "title": part.get("title") or part.get("symbol"),
                              "effects": [_effect(m) for m in part.get("modifiers") or []]} for part in parts]
        else:
            item["effects"] = [_effect(m) for m in option.get("modifiers") or []]
        options.append(item)
    out: dict[str, Any] = {"kind": result.get("kind"), "options": options}
    if result.get("shared"):
        out["shared"] = [_effect(m) if isinstance(m, dict) else m for m in result["shared"]]
    differences = []
    for row in result.get("differences") or []:
        values = ", ".join(f"{symbol}={shown if shown is not None else '—'}"
                           for symbol, shown in (row.get("by_option") or {}).items())
        differences.append(f"{row.get('label_pl') or row.get('key')}: {values}")
    if differences:
        out["differences"] = differences
    for key in ("unresolved", "note"):
        if result.get(key):
            out[key] = result[key]
    return out


def checked(result: Any) -> dict[str, Any]:
    """Wynik adaptera albo ``RagToolError`` z jego komunikatem."""
    if not isinstance(result, dict):
        if isinstance(result, list):
            return {"results": result}
        raise RagToolError("nieoczekiwany wynik bazy")
    if result.get("error"):
        raise RagToolError(str(result["error"]))
    return result
