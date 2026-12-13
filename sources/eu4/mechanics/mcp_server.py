"""Dostęp tylko do odczytu do lokalnej bazy EU4 przez MCP stdio."""

import argparse
import asyncio
from pathlib import Path

from ask import resolve_db_path
from search import context, find_symbol, guide_context, read_record, trace_flag, trade_route
import tools

try:
    from retrieve import hybrid_context
except ImportError:  # keep the server usable with only the base modules
    hybrid_context = None


def create_server(db_path: Path):
    if db_path.with_name("semantic").joinpath("manifest.json").is_file():
        # Load native libraries before stdio creates worker threads on Windows.
        try:
            import semantic
        except ImportError:
            pass
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    server = FastMCP("EU4 — źródła gry")

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def search_eu4(query: str, limit: int = 4) -> list[dict]:
        """Wyszukaj krótkie fragmenty źródeł EU4. Pełny wpis otworzysz przez read_eu4_record."""
        return await asyncio.to_thread(find_passages, db_path, query, limit)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def read_eu4_record(chunk_id: str) -> dict | None:
        """Odczytaj pełny fragment po identyfikatorze chunk_id z wyników wyszukiwania."""
        return read_record(db_path, chunk_id)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def find_eu4_symbol(symbol: str, family: str | None = None) -> list[dict]:
        """Odczytaj definicję po dokładnym identyfikatorze skryptu i opcjonalnej rodzinie."""
        return find_symbol(db_path, symbol, family)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def trace_eu4_flag(flag: str) -> list[dict]:
        """Pokaż skrypty ustawiające, sprawdzające lub usuwające flagę i dokładny wiersz."""
        return trace_flag(db_path, flag)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def trace_eu4_trade(origin: str, destination: str) -> list[dict]:
        """Pokaż trasę handlu między węzłami po identyfikatorach, np. krakow i english_channel."""
        return trade_route(db_path, origin, destination)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def explain_eu4_conditions(symbol: str, facts: dict | None = None) -> dict:
        """Objaśnij po polsku warunki misji, decyzji lub wydarzenia. Z `facts` (stan kraju gracza, np.
        {"tag": "POL", "adm_tech": 10}) sprawdź je w trzech stanach: spełniony, niespełniony, nieznany."""
        return tools.explain_conditions(db_path, symbol, facts)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def eu4_modifier_sources(name: str, limit: int = 25, choices_only: bool = True) -> dict:
        """Skąd wziąć modyfikator (np. „dyscyplina”, „discipline”, „ae_impact”): idee, reformy, polityki,
        przywileje i inne źródła z wartościami. `choices_only` pomija modyfikatory zdarzeń i statyczne."""
        return tools.modifier_sources(db_path, name, limit, choices_only)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def eu4_province(name_or_id: str) -> dict:
        """Prowincja w dniu startu 1444: obszar, region, węzeł handlu, właściciel, rozwój i sąsiedzi."""
        return tools.province(db_path, name_or_id)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def eu4_province_route(origin: str, destination: str, allow_sea: bool = False) -> dict:
        """Najkrótsza droga między prowincjami po lądzie i cieśninach (opcjonalnie także morzem)."""
        return tools.province_route(db_path, origin, destination, allow_sea)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def eu4_mission_path(symbol: str) -> dict:
        """Misje poprzedzające w kolejności wykonania oraz misje odblokowywane przez daną misję."""
        return tools.mission_path(db_path, symbol)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def eu4_script_term(name: str, kind: str | None = None) -> list[dict] | dict:
        """Znaczenie warunku, efektu, modyfikatora lub zakresu skryptu (słownik cwtools, licencja MIT)."""
        return tools.script_term(db_path, name, kind)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def eu4_why_connected(source: str, target: str, max_hops: int = 4) -> dict:
        """Najkrótszy łańcuch odwołań w skryptach, np. decyzja → flaga → misja, z plikami i wierszami."""
        return tools.why_connected(db_path, source, target, max_hops)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def eu4_choice_effects(kind: str, names: list[str]) -> dict:
        """Porównaj do 8 opcji z ekranu wyboru: `kind` = idea_groups, policies, advisors,
        estate_privileges lub government_reforms; `names` = identyfikatory skryptu albo nazwy (angielskie
        lub polskie, np. „Jakość”). Modyfikatory z wartościami jak w grze, warunki, część wspólna i różnice."""
        return tools.choice_effects(db_path, kind, names)

    return server


def find_passages(db_path, query, limit):
    query = query.strip()
    if not query or len(query) > 1200 or not 1 <= limit <= 8:
        raise ValueError("Wpisz pytanie do 1200 znaków i wybierz od 1 do 8 fragmentów.")
    guides = guide_context(db_path, query)
    matches = (hybrid_context or context)(db_path, query, limit)
    guide_ids = {item["chunk_id"] for item in guides}
    records = guides + [item for item in matches if item["chunk_id"] not in guide_ids]
    fields = ("chunk_id", "title", "symbol", "source_type", "game_version", "source_path", "source_url",
              "citation_url", "lines", "game_refs", "parent_conditions")
    result = []
    for record in records[:limit]:
        text = record["text"]
        if len(text) > 1100:
            text = text[:1080].rsplit("\n", 1)[0] or text[:1080]
            text += "\n[…] Pełny fragment jest dostępny przez read_eu4_record."
        result.append({**{key: record[key] for key in fields if key in record and record[key]}, "text": text})
    return result


def main():
    parser = argparse.ArgumentParser(description="Udostępnij lokalne źródła EU4 przez MCP.")
    parser.add_argument("--db", metavar="PLIK", help="ścieżka do bazy EU4")
    args = parser.parse_args()
    try:
        server = create_server(resolve_db_path(args.db))
    except FileNotFoundError as exc:
        parser.exit(2, f"{exc}\n")
    except ModuleNotFoundError as exc:
        if exc.name != "mcp":
            raise
        parser.exit(2, "Brakuje pakietu mcp. Zainstaluj go w środowisku Pythona tego projektu.\n")
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
