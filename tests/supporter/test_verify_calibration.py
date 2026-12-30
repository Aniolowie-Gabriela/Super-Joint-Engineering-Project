"""Poprawki z kalibracji weryfikatora na żywo (2026-12-10, gpt-6-luna na plikach gry 1.37.5).

Każdy test odpowiada błędowi, który wyszedł na prawdziwym modelu: stałe silnika z ``common/defines.lua``,
słowa tematu całej rady, fałszywe „sprawdzone w plikach”, kolizje tytułów faktów, ocena „z pamięci”
w twierdzeniu. Atrapy jak w ``test_verify``: bez sieci i kluczy.
"""

from __future__ import annotations

from pathlib import Path

from eu4_supporter.community.verify import (
    CONTEXT_ID, EXTRACT_SCHEMA, JUDGE_EFFORT, JUDGE_SCHEMA, MAX_BLOCK_LINES, MAX_VERIFY_USD, RETRY_MAX_TOKENS, GameFileSnippets,
    _parse_ref,
)
from eu4_supporter.game.files import GameFiles
from eu4_supporter.knowledge.store import SHELF_FACTS, STATUS_CORRECTED, STATUS_UNCHECKED, STATUS_VERIFIED
from tests.supporter.test_verify import (
    CLAIMS, CONTRADICTING, FakeModel, claim, game_dir, make_kb, make_service, make_verifier, save_advice,
    verdict,
)

__all__ = ["game_dir"]  # fixture z test_verify

DEFINES = """\
NDefines = {
NDiplomacy = {
\tINTEGRATE_UNION_MIN_YEARS = 50,\t\t\t\t\t-- Number of years before a union can be integrated
\tINTEGRATE_VASSAL_MIN_YEARS = 10,\t\t\t\t-- Number of years before a vassal can be integrated
\tDIPLOANNEX_LIBERTY_THRESHOLD = 50,\t\t\t\t-- If a vassal has >= this much liberty desire
\tMAX_ANNEX_SIZE = 10000,
},
}
"""
UNION = "- Do aneksji Litwy przez dyplomację potrzebujesz 10 lat unii i opinii 190."
UNION_CLAIMS = [
    claim(1, "10 lat unii", "Do aneksji Litwy przez dyplomację potrzeba 10 lat unii.", "fakt",
          ["INTEGRATE_UNION"]),
    claim(2, "opinii 190", "Do aneksji Litwy przez dyplomację potrzeba opinii 190.", "fakt", ["opinion"]),
]


def with_defines(game_dir: Path) -> Path:
    (game_dir / "common" / "defines.lua").write_text(DEFINES, encoding="cp1252")
    return game_dir


def test_engine_rules_come_from_defines_lua(game_dir) -> None:
    snippets = GameFileSnippets(GameFiles(with_defines(game_dir)))
    by_fragment = snippets.gather([(1, ["INTEGRATE_UNION"])])
    assert [(s.path, s.start) for s in by_fragment] == [("common/defines.lua", 3)]
    assert "INTEGRATE_UNION_MIN_YEARS = 50" in by_fragment[0].render()
    # bez nazwy stałej: wystarczą dwa słowa twierdzenia w nazwie (integrate + union)
    by_words = snippets.gather([(1, ["integrate", "union"])])
    assert ("common/defines.lua", 3) in {(s.path, s.start) for s in by_words}
    assert _parse_ref("common/defines.lua:3") == ("common/defines.lua", 3, 3)
    assert _parse_ref("decisions/TheCommonwealth.txt:58-61") == ("decisions/TheCommonwealth.txt", 58, 61)
    assert _parse_ref("decisions/TheCommonwealth.txt:61-58") is None


async def test_contradiction_proven_by_defines_lua_is_kept(tmp_path, game_dir) -> None:
    # błąd z kalibracji: ref „common/defines.lua:N” nie przechodził parsera i werdykt spadał do „nie znalezione”
    kb = make_kb(tmp_path)
    note_id = save_advice(kb, UNION)
    verdicts = [verdict(1, "sprzeczne", "common/defines.lua:3", "Integracja unii wymaga 50 lat.",
                        "Unia personalna: lata do integracji", "Integracja unii jest możliwa po 50 latach."),
                verdict(2, "nie znalezione")]
    service = make_service(tmp_path, kb, make_verifier(FakeModel(UNION_CLAIMS, verdicts), with_defines(game_dir)))
    updated = await service.verify_note(note_id)
    assert updated.status == STATUS_CORRECTED
    assert "50 lat" in updated.body and "common/defines.lua:3" in updated.body
    assert updated.verification["counts"] == {"zgodne": 0, "sprzeczne": 1, "nie znalezione": 1, "stan": 0, "porada": 0}


def test_context_keywords_bring_the_whole_decision_first(game_dir) -> None:
    # słowa twierdzenia nic nie znajdują (nazwy prowincji), ale temat rady prowadzi do całej decyzji
    snippets = GameFileSnippets(GameFiles(game_dir)).gather(
        [(1, ["Vilna", "Minsk"])], context=["Form Polish-Lithuanian Commonwealth"])
    starts = {(s.path, s.start, s.end) for s in snippets}
    assert ("decisions/TheCommonwealth.txt", 2, 15) in starts  # cały blok pol_commonwealth z allow
    assert CONTEXT_ID == 0 and "context_keywords" in EXTRACT_SCHEMA["required"]


def test_long_definitions_outside_decisions_are_capped(game_dir) -> None:
    body = "\n".join(f"\tline_{i} = {i}" for i in range(200))
    (game_dir / "common" / "buildings" / "01_big.txt").write_text(f"big_building = {{\n\tcost = 7\n{body}\n}}\n",
                                                                  encoding="cp1252")
    snippets = GameFileSnippets(GameFiles(game_dir)).gather([(1, ["big_building"])])
    block = next(s for s in snippets if s.path.endswith("01_big.txt"))
    assert block.start == 1 and block.end - block.start + 1 == MAX_BLOCK_LINES
    assert "cost = 7" in block.render()


async def test_unchecked_factual_claim_blocks_checked_in_files(tmp_path, game_dir) -> None:
    # błąd z kalibracji: błędne rdzenie i technologia „nie znalezione” + prawdziwa unia = „sprawdzone”
    kb = make_kb(tmp_path)
    note_id = save_advice(kb)
    only_one = [verdict(2, "zgodne", "decisions/TheCommonwealth.txt:9", "", "Rzeczpospolita (decyzja): stabilność",
                        "Decyzja pol_commonwealth wymaga stabilności 1.")]
    service = make_service(tmp_path, kb, make_verifier(FakeModel(CLAIMS, only_one), game_dir))
    updated = await service.verify_note(note_id)
    assert updated.status == STATUS_UNCHECKED
    assert updated.verification["counts"] == {"zgodne": 1, "sprzeczne": 0, "nie znalezione": 1, "stan": 0, "porada": 1}
    # fakt ze zgodnego twierdzenia i tak trafia na półkę faktów
    assert [n.title for n in kb.notes() if n.shelf == SHELF_FACTS] == ["Rzeczpospolita (decyzja): stabilność"]


async def test_judge_sees_files_first_then_the_advice_quotes(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    note_id = save_advice(kb)
    model = FakeModel(CLAIMS, CONTRADICTING)
    await make_service(tmp_path, kb, make_verifier(model, game_dir)).verify_note(note_id)
    extract, judge = model.calls
    assert "never correct" in extract["system"]  # twierdzenie to słowa rady, nie poprawka modelu
    user = judge["user"]
    assert user.index("### decisions/TheCommonwealth.txt") < user.index("Claims to judge:")
    assert "(advice: „technologię administracyjną 12”)" in user
    assert judge["effort"] == JUDGE_EFFORT == "medium" and extract["effort"] == "low"
    props = list(JUDGE_SCHEMA["properties"]["verdicts"]["items"]["properties"])
    assert props.index("evidence") < props.index("verdict")  # najpierw dowód z plików, potem werdykt


async def test_facts_with_the_same_title_from_different_lines_do_not_overwrite(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    first = save_advice(kb)
    same_title = [
        verdict(1, "sprzeczne", "decisions/TheCommonwealth.txt:8", "Wymaga technologii 10.",
                "Wymagana technologia administracyjna", "Decyzja pol_commonwealth wymaga adm_tech 10."),
        verdict(2, "zgodne", "decisions/TheCommonwealth.txt:9", "", "Wymagana technologia administracyjna",
                "Decyzja pol_commonwealth wymaga stabilności 1."),
    ]
    service = make_service(tmp_path, kb, make_verifier(FakeModel(CLAIMS, same_title), game_dir))
    await service.verify_note(first)
    facts = {n.title: n for n in kb.notes() if n.shelf == SHELF_FACTS}
    assert set(facts) == {"Wymagana technologia administracyjna",
                          "Wymagana technologia administracyjna (TheCommonwealth)"}
    assert "adm_tech 10" in facts["Wymagana technologia administracyjna"].body
    # fakt z plików ma w front-matter status „sprawdzone w plikach”, nie „do sprawdzenia”
    assert all(n.status == STATUS_VERIFIED and n.verification.get("ref") for n in facts.values())
    # ponowne sprawdzenie: te same linie -> te same notatki, bez trzeciej i bez dopisków w historii
    history = {n.id: len(n.history) for n in facts.values()}
    await service.verify_note(first)
    again = {n.id: len(n.history) for n in kb.notes() if n.shelf == SHELF_FACTS}
    assert again == history


async def test_name_only_claim_from_localisation_is_not_saved_as_fact(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    note_id = save_advice(kb, "- Decyzja to Form Polish-Lithuanian Commonwealth.")
    named = [claim(1, "Form Polish-Lithuanian Commonwealth", "Decyzja nazywa się Form Polish-Lithuanian Commonwealth.",
                   "fakt", ["Polish-Lithuanian Commonwealth"])]
    verdicts = [verdict(1, "zgodne", "localisation/decisions_l_english.yml:2", "", "Nazwa decyzji", "Nazwa to ...")]
    updated = await make_service(tmp_path, kb, make_verifier(FakeModel(named, verdicts), game_dir)).verify_note(note_id)
    assert updated.status == STATUS_VERIFIED
    assert not [n for n in kb.notes() if n.shelf == SHELF_FACTS]


async def test_one_fact_per_file_line_even_under_different_titles(tmp_path, game_dir) -> None:
    # z kalibracji: „…technologia administracyjna” i „…warunkowy wymóg technologii” z tej samej linii :53
    kb = make_kb(tmp_path)
    note_id = save_advice(kb)
    twice = [verdict(1, "sprzeczne", "decisions/TheCommonwealth.txt:8", "Wymaga technologii 10.",
                     "Rzeczpospolita (decyzja): technologia", "Decyzja wymaga adm_tech 10."),
             verdict(2, "zgodne", "decisions/TheCommonwealth.txt:8", "", "Rzeczpospolita (decyzja): wymóg technologii",
                     "Decyzja wymaga adm_tech 10.")]
    await make_service(tmp_path, kb, make_verifier(FakeModel(CLAIMS, twice), game_dir)).verify_note(note_id)
    assert [n.title for n in kb.notes() if n.shelf == SHELF_FACTS] == ["Rzeczpospolita (decyzja): technologia"]


def test_judge_prefers_the_default_branch_of_a_conditional() -> None:
    from eu4_supporter.community.verify import JUDGE_SYSTEM
    text = " ".join(JUDGE_SYSTEM.split())
    assert "else (default) branch is zgodne" in text and "only the special branch" in text


class SequencedModel(FakeModel):
    """Kolejne odpowiedzi sędziego z listy; koszt jednego wywołania do ustawienia."""

    def __init__(self, claims, judged, *, usd: float = 0.0004, model: str = "gpt-6-luna") -> None:
        super().__init__(claims)
        self.judged = list(judged)
        self.usd = usd
        self.model = model

    async def complete_json(self, *, system, user, schema, name, max_tokens, effort="low"):
        from eu4_supporter.community.verify_models import CallUsage, JsonReply
        self.calls.append({"system": system, "user": user, "name": name, "max_tokens": max_tokens, "effort": effort})
        data = self.replies["claims"] if name == "claims" else {"verdicts": self.judged.pop(0)}
        return JsonReply(data, CallUsage(1000, 500, usd=self.usd, calls=1))


def lost(i: int, *search: str):
    return {**verdict(i, "nie znalezione"), "search": list(search)}


async def test_second_look_follows_the_words_of_the_judge(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    note_id = save_advice(kb, "- Targ kosztuje 50 dukatów.\n- Decyzja wymaga stabilności 1.")
    claims = [claim(1, "Targ kosztuje 50", "Targ kosztuje 50 dukatów.", "fakt", ["trade_building"]), CLAIMS[1]]
    found = verdict(1, "sprzeczne", "common/buildings/00_buildings.txt:2", "Targ kosztuje 100 dukatów.", "Targ: koszt",
                    "Targ (marketplace) kosztuje 100 dukatów.")
    model = SequencedModel(claims, [[lost(1, "marketplace"), CONTRADICTING[1]], [found]])
    updated = await make_service(tmp_path, kb, make_verifier(model, game_dir)).verify_note(note_id)
    assert [c["name"] for c in model.calls] == ["claims", "verdicts", "verdicts"]
    retry = model.calls[2]
    assert retry["max_tokens"] == RETRY_MAX_TOKENS and retry["effort"] == "medium"
    excerpts, listed = retry["user"].split("Claims to judge:", 1)
    assert "cost = 100" in excerpts and "adm_tech" not in excerpts   # tylko nowe fragmenty
    assert "Targ kosztuje" in listed and "stabilności" not in listed  # tylko nieznalezione
    assert updated.status == STATUS_CORRECTED and "100 dukatów" in updated.body
    assert updated.verification["counts"] == {"zgodne": 1, "sprzeczne": 1, "nie znalezione": 0, "stan": 0, "porada": 0}


async def test_no_second_look_without_anything_new_to_show(tmp_path, game_dir) -> None:
    for number, words in enumerate(((), ("zupelnie_nieznane",), ("pol_commonwealth",))):
        kb = make_kb(tmp_path / str(number))
        model = SequencedModel(CLAIMS, [[lost(1, *words), CONTRADICTING[1]]])
        updated = await make_service(tmp_path / str(number), kb, make_verifier(model, game_dir)).verify_note(save_advice(kb))
        assert [c["name"] for c in model.calls] == ["claims", "verdicts"] and updated.status == STATUS_UNCHECKED


async def test_second_look_is_skipped_when_it_could_exceed_the_cost_cap(tmp_path, game_dir) -> None:
    for usd, name in ((MAX_VERIFY_USD / 2, "gpt-6-luna"), (0.0001, "model-bez-ceny")):
        kb = make_kb(tmp_path / name)
        note_id = save_advice(kb)
        model = SequencedModel(CLAIMS, [[lost(1, "marketplace"), CONTRADICTING[1]]], usd=usd, model=name)
        updated = await make_service(tmp_path / name, kb, make_verifier(model, game_dir)).verify_note(note_id)
        assert [c["name"] for c in model.calls] == ["claims", "verdicts"]
        assert updated.status == STATUS_UNCHECKED  # twierdzenie 1 bez werdyktu: rada nie jest „sprawdzona”


async def test_verdict_with_a_line_range_is_kept_when_the_range_was_shown(tmp_path, game_dir) -> None:
    # z kalibracji: „decisions/TheCommonwealth.txt:58-61” (lista prowincji) kasowało poprawny werdykt
    kb = make_kb(tmp_path)
    note_id = save_advice(kb)
    ranged = [verdict(1, "sprzeczne", "decisions/TheCommonwealth.txt:7-10", "Wymaga technologii 10.",
                      "Rzeczpospolita (decyzja): warunki", "Decyzja wymaga adm_tech 10 i stabilności 1."),
              verdict(2, "zgodne", "decisions/TheCommonwealth.txt:9-400", "", "T", "F")]  # poza fragmentem
    model = SequencedModel(CLAIMS, [ranged, []])
    updated = await make_service(tmp_path, kb, make_verifier(model, game_dir)).verify_note(note_id)
    claims = updated.verification["claims"]
    assert claims[0]["verdict"] == "sprzeczne" and claims[0]["ref"] == "decisions/TheCommonwealth.txt:7-10"
    assert claims[1]["verdict"] == "nie znalezione"
    assert "(decisions/TheCommonwealth.txt:7-10)" in updated.body
    fact = next(n for n in kb.notes() if n.shelf == SHELF_FACTS)
    assert "Plik: decisions/TheCommonwealth.txt:7-10 " in fact.body
    assert fact.sources[0].url == "gra:decisions/TheCommonwealth.txt"
