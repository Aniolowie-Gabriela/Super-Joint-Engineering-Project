"""Sprawdzanie rad graczy w plikach gry: półki, statusy, ważność po wersji gry, migracja, weryfikator.

Wszystko na atrapach: mały folder gry w ``tmp_path``, model z gotowymi odpowiedziami, bez sieci i kluczy.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx2 as httpx
import pytest

from eu4_supporter.community import __main__ as cli
from eu4_supporter.community import verify_models
from eu4_supporter.community.base import ResearchResult, Source
from eu4_supporter.community.cache import ResultCache
from eu4_supporter.community.harvest import format_report, run_harvest
from eu4_supporter.community.pricing import estimate_cost_usd
from eu4_supporter.community.researcher import to_note
from eu4_supporter.community.service import BACKGROUND_NOTE, CommunityService
from eu4_supporter.community.usage import SearchUsage
from eu4_supporter.community.verify import (
    CHARS_PER_TOKEN, EXTRACT_MAX_TOKENS, JUDGE_MAX_TOKENS, MAX_VERIFY_USD, SNIPPET_BUDGET, GameFileSnippets, NoteVerifier,
    advice_text,
    correction_section,
)
from eu4_supporter.community.verify_models import (
    JUDGE_MODEL, AnthropicJsonModel, CallUsage, JsonReply, OpenAIJsonModel, VerifyModelError, build_json_model,
    build_judge_model,
)
from eu4_supporter.game.files import GameFiles
from eu4_supporter.knowledge.store import (
    CORRECTION_HEADER, SEED_DIR, SHELF_ADVICE, SHELF_FACTS, STATUS_ADVICE, STATUS_CORRECTED, STATUS_UNCHECKED,
    STATUS_VERIFIED, KnowledgeBase, parse_note,
)
from eu4_supporter.knowledge.tools import KnowledgeTools
from eu4_supporter.knowledge.version import canonical_version, read_game_version

REDDIT = "https://www.reddit.com/r/eu4/comments/abc123/poland_plc/"
WIKI = "https://eu4.paradoxwikis.com/Poland"
ADVICE = ("- Rzeczpospolitą tworzysz decyzją, gdy masz technologię administracyjną 12.\n"
          "- Potrzebujesz stabilności co najmniej 1.\n"
          "- Najpierw zrób unię z Litwą i dbaj o dobre relacje z Litwą.")
QUESTION = "Jak utworzyć Rzeczpospolitą?"

DECISION = """\
country_decisions = {
\tpol_commonwealth = {
\t\tmajor = yes
\t\tpotential = {
\t\t\ttag = POL
\t\t}
\t\tallow = {
\t\t\tadm_tech = 10
\t\t\tstability = 1
\t\t\tsenior_union_with = LIT
\t\t}
\t\teffect = {
\t\t\tchange_tag = PLC
\t\t}
\t}
}
"""
LOC = '﻿l_english:\n pol_commonwealth_title:0 "Form Polish-Lithuanian Commonwealth"\n'
BUILDINGS = "marketplace = {\n\tcost = 100\n\ttime = 12\n}\n"


# --------------------------------------------------------------------------- atrapy

@pytest.fixture
def game_dir(tmp_path: Path) -> Path:
    root = tmp_path / "EU4"
    (root / "decisions").mkdir(parents=True)
    (root / "decisions" / "TheCommonwealth.txt").write_text(DECISION, encoding="cp1252")
    (root / "localisation").mkdir()
    (root / "localisation" / "decisions_l_english.yml").write_bytes(LOC.encode("utf-8"))
    (root / "localisation" / "decisions_l_german.yml").write_bytes(
        '﻿l_german:\n pol_commonwealth_title:0 "Polnisch-Litauen"\n'.encode("utf-8"))
    (root / "common" / "buildings").mkdir(parents=True)
    (root / "common" / "buildings" / "00_buildings.txt").write_text(BUILDINGS, encoding="cp1252")
    (root / "launcher-settings.json").write_text(json.dumps({"rawVersion": "v1.37.5.0"}), encoding="utf-8")
    return root


class FakeModel:
    """Odpowiedzi według nazwy schematu (``claims`` / ``verdicts``); zapisuje wywołania."""

    provider = "openai"
    model = "gpt-6-luna"

    def __init__(self, claims: list[dict[str, Any]], verdicts: list[dict[str, Any]] | None = None, *,
                 gate: asyncio.Event | None = None, fail: str | None = None) -> None:
        self.replies = {"claims": {"claims": claims}, "verdicts": {"verdicts": verdicts or []}}
        self.calls: list[dict[str, Any]] = []
        self.gate = gate
        self.fail = fail

    async def complete_json(self, *, system, user, schema, name, max_tokens, effort="low"):
        self.calls.append({"system": system, "user": user, "name": name, "max_tokens": max_tokens, "effort": effort})
        if self.gate is not None:
            await self.gate.wait()
        usage = CallUsage(1200, 900, usd=0.00057, calls=1)
        if self.fail == name:
            raise VerifyModelError("limit tokenów", usage=usage)
        return JsonReply(self.replies[name], usage)


def claim(i: int, quote: str, text: str, kind: str, keywords: list[str]) -> dict[str, Any]:
    return {"id": i, "quote": quote, "claim": text, "type": kind, "keywords": keywords}


def verdict(i: int, v: str, ref: str = "", correct: str = "", title: str = "", fact: str = "") -> dict[str, Any]:
    return {"id": i, "verdict": v, "ref": ref, "correct": correct, "fact_title": title, "fact": fact}


CLAIMS = [
    claim(1, "technologię administracyjną 12", "Decyzja wymaga technologii administracyjnej 12.", "fakt",
          ["Polish-Lithuanian Commonwealth", "adm_tech"]),
    claim(2, "stabilności co najmniej 1", "Decyzja wymaga stabilności 1.", "fakt",
          ["pol_commonwealth", "stability"]),
    claim(3, "dbaj o dobre relacje z Litwą", "Warto dbać o relacje z Litwą.", "porada", []),
]
CONTRADICTING = [
    verdict(1, "sprzeczne", "decisions/TheCommonwealth.txt:8", "Decyzja wymaga technologii administracyjnej 10.",
            "Rzeczpospolita: technologia do decyzji", "Decyzja pol_commonwealth wymaga adm_tech = 10."),
    verdict(2, "zgodne", "decisions/TheCommonwealth.txt:9", "", "Rzeczpospolita: stabilność do decyzji",
            "Decyzja pol_commonwealth wymaga stabilności 1."),
]


def grounded(summary: str = ADVICE) -> ResearchResult:
    return ResearchResult(summary_pl=summary, sources=[Source(REDDIT, "Poland PLC"), Source(WIKI, "Poland")],
                          provider="openai", model="gpt-6-luna", queries=["eu4 form commonwealth"],
                          patch_note="1.37", usage={"searches": 1, "searches_exact": True, "estimated_usd": 0.011})


class FakeResearcher:
    def __init__(self) -> None:
        self.calls = 0

    async def research(self, question, *, country_tag=None, country_name=None, max_sources=6, situation=""):
        self.calls += 1
        return grounded()


TODAY = date(2026, 12, 10)


def make_kb(tmp_path: Path, version: str = "1.37.5") -> KnowledgeBase:
    # z notatkami wbudowanymi: realny korpus dla BM25 (jak w test_community_rag)
    return KnowledgeBase(tmp_path / "wiedza", seed_dir=SEED_DIR, today=lambda: TODAY, game_version=version)


def make_verifier(model: FakeModel | None, game_dir: Path | None) -> NoteVerifier:
    return NoteVerifier(lambda: model, lambda: GameFileSnippets(GameFiles(game_dir)) if game_dir else None,
                        game_version="1.37.5", today=lambda: TODAY)


def make_service(tmp_path: Path, kb: KnowledgeBase, verifier: NoteVerifier | None,
                 researcher: Any = None) -> CommunityService:
    return CommunityService(
        researcher or FakeResearcher(), kb=kb, cache=ResultCache(tmp_path / "wiedza" / "cache",
                                                                 now=lambda: datetime(2026, 12, 10, 12)),
        usage=SearchUsage(tmp_path / "wiedza" / "uzycie_wyszukiwarki.json", today=lambda: TODAY),
        now=lambda: datetime(2026, 12, 10, 12), verifier=verifier,
    )


def save_advice(kb: KnowledgeBase, summary: str = ADVICE) -> str:
    return kb.save(**to_note(grounded(summary), QUESTION, "POL", topics=["rzeczpospolita"])).note.id


# --------------------------------------------------------------------------- wersja gry

def test_canonical_version_and_launcher_settings(game_dir, tmp_path) -> None:
    assert canonical_version("v1.37.5.0") == "1.37.5"
    assert canonical_version("1.37") == "1.37.5"  # stary zapis: projekt zawsze celował w 1.37.5
    assert canonical_version("") == "1.37.5" and canonical_version("1.38") == "1.38"
    assert read_game_version(game_dir) == "1.37.5"
    assert read_game_version(tmp_path / "brak") is None


# --------------------------------------------------------------------------- półki, statusy, migracja

LEGACY_NOTE = """\
---
id: "rady-graczy-pol-rywale"
title: "Rady graczy (POL): których sąsiadów mieć za rywali?"
kind: "strategia"
tags: ["POL", "spolecznosc", "rywale", "reddit"]
patch: "1.37"
confidence: "do sprawdzenia"
sources: [{"title": "Poland Strategy", "url": "https://www.reddit.com/r/eu4/comments/hrbmuh/"}]
created: "2026-12-10"
updated: "2026-12-10"
---
- Moskwa jako rywal po unii z Litwą.
- Dania lub Zakon na początek. ([reddit.com](https://www.reddit.com/r/eu4/comments/hrbmuh?utm_source=openai))

Zebrane przez OpenAI z wyszukiwaniem (gpt-6-luna); sprawdź w grze.
Pytanie: których sąsiadów mieć za rywali?
"""


def test_legacy_notes_get_shelf_status_version_and_lose_tracking_links(tmp_path) -> None:
    folder = tmp_path / "wiedza"
    folder.mkdir()
    (folder / "rady-graczy-pol-rywale.md").write_text(LEGACY_NOTE, encoding="utf-8")
    (folder / "fakt.md").write_text('---\ntitle: "Koszt targu"\nkind: "fakt_z_plikow"\n---\nTarg kosztuje 100.',
                                    encoding="utf-8")
    (folder / "przepis.md").write_text('---\ntitle: "Jak otworzyć okno"\nkind: "jak_w_grze"\n---\nKlawisz F1.',
                                       encoding="utf-8")
    kb = make_kb(tmp_path)
    advice = kb.get("rady-graczy-pol-rywale")
    assert (advice.shelf, advice.status, advice.game_version) == (SHELF_ADVICE, STATUS_UNCHECKED, "1.37.5")
    assert "utm_source" not in advice.body and "([reddit.com]" not in advice.body
    assert advice.body.splitlines()[-1] == "- Dania lub Zakon na początek."   # stopka z pytaniem przeszła do nagłówka
    assert advice.question == "których sąsiadów mieć za rywali?"
    assert advice.label("1.37.5") == "[rada graczy · do sprawdzenia]"
    assert kb.get("fakt").shelf == SHELF_FACTS and kb.get("fakt").label() == "[fakt z plików gry]"
    assert kb.get("przepis").shelf == "" and kb.get("przepis").label() == "[przepis jak w grze]"
    # plik użytkownika zmienia się dopiero przy zapisie notatki, nie przy odczycie
    assert "utm_source" in (folder / "rady-graczy-pol-rywale.md").read_text(encoding="utf-8")


def test_labels_for_statuses_and_other_game_version(tmp_path) -> None:
    kb = make_kb(tmp_path)
    note = kb.get(save_advice(kb))
    assert note.label() == "[rada graczy · do sprawdzenia]"
    updated = kb.apply_verification(note.id, expected_body=note.body, status=STATUS_VERIFIED)
    assert updated.label() == "[rada graczy · fakty sprawdzone w plikach]"
    corrected = kb.apply_verification(note.id, expected_body=updated.body, status=STATUS_CORRECTED)
    assert corrected.label() == "[rada graczy · fakty poprawione — patrz Poprawka]"
    assert corrected.label("1.38.0").endswith("· zapisana dla wersji 1.37.5, gra ma 1.38.0]")
    assert corrected.for_model("1.37.5").startswith(corrected.label("1.37.5") + " ")
    again = parse_note((kb.user_dir / f"{note.id}.md").read_text(encoding="utf-8"), fallback_id="x")
    assert (again.shelf, again.status, again.game_version) == (SHELF_ADVICE, STATUS_CORRECTED, "1.37.5")


def test_new_body_resets_status_and_same_body_keeps_it(tmp_path) -> None:
    kb = make_kb(tmp_path)
    note = kb.get(save_advice(kb))
    kb.apply_verification(note.id, expected_body=note.body, status=STATUS_VERIFIED, verification={"counts": {}})
    same = kb.save(**to_note(grounded(), QUESTION, "POL", topics=["rzeczpospolita"])).note
    assert same.status == STATUS_VERIFIED and same.verification == {"counts": {}}
    changed = kb.save(**to_note(grounded("- Inna rada."), QUESTION, "POL", topics=["rzeczpospolita"])).note
    assert changed.status == STATUS_UNCHECKED and changed.verification == {}


def test_model_saved_notes_get_shelves(tmp_path) -> None:
    kb = make_kb(tmp_path)
    web = kb.save(title="Rywale dla Polski", kind="strategia", body="Moskwa.", sources=[{"url": REDDIT}],
                  confidence="prawdopodobne").note
    fact = kb.save(title="Koszt targu", kind="fakt_z_plikow", body="100 dukatów.", confidence="pewne").note
    recipe = kb.save(title="Jak zatrudnić", kind="jak_w_grze", body="Kliknij.", confidence="pewne").note
    assert (web.shelf, fact.shelf, recipe.shelf) == (SHELF_ADVICE, SHELF_FACTS, "")
    with pytest.raises(Exception, match="fakt_z_plikow"):
        kb.save(title="Zła półka", kind="strategia", body="x", sources=[{"url": REDDIT}], shelf=SHELF_FACTS)


def test_notes_from_a_shelf_hide_when_the_game_version_changes(tmp_path) -> None:
    kb = make_kb(tmp_path)
    kb.save(title="Rzeczpospolita wymagania", kind="fakt_z_plikow", body="adm_tech 10, stabilność 1.",
            confidence="pewne")
    kb.save(title="Rzeczpospolita rada", kind="strategia", body="Rzeczpospolita wcześnie.",
            sources=[{"url": REDDIT}], confidence="prawdopodobne", game_version="1.37.4")
    kb.save(title="Rzeczpospolita przepis", kind="jak_w_grze", body="Rzeczpospolita: okno decyzji.",
            confidence="pewne", game_version="1.37.4")
    titles = {h.note.title for h in kb.search("Rzeczpospolita")}
    assert titles == {"Rzeczpospolita wymagania", "Rzeczpospolita przepis"}  # przepis bez półki: zawsze
    assert len(kb.search("Rzeczpospolita", include_stale=True)) == 3
    index = KnowledgeTools(kb).index("POL")
    assert "Rzeczpospolita wymagania" in index and "Rzeczpospolita przepis" in index and "Rzeczpospolita rada" not in index


def test_legacy_cache_entries_keep_working_under_the_version_rule(tmp_path) -> None:
    folder = tmp_path / "cache"
    folder.mkdir()
    legacy = {"key": "rywale polski|POL|1.37", "question": "Rywale Polski", "country_tag": "POL", "patch": "1.37",
              "saved_at": "2026-12-01T10:00:00", "note_id": None,
              "result": {"summary_pl": "- Moskwa.", "sources": [{"url": REDDIT, "title": "x"}], "provider": "openai",
                         "model": "gpt-6-luna"}}
    (folder / "odpowiedzi.jsonl").write_text(json.dumps(legacy) + "\n", encoding="utf-8")
    cache = ResultCache(folder, now=lambda: datetime(2026, 12, 10))
    entry = cache.get("Rywale Polski", "POL", "1.37.5")
    assert entry is not None and entry.patch == "1.37.5" and entry.key.endswith("|POL|1.37.5")
    assert cache.get("Rywale Polski", "POL", "1.37") is not None  # stary klucz wywołania też trafia
    assert cache.get("Rywale Polski", "POL", "1.37.6") is None


# --------------------------------------------------------------------------- pliki gry

def test_snippets_follow_english_names_to_definitions(game_dir) -> None:
    snippets = GameFileSnippets(GameFiles(game_dir)).gather(
        [(1, ["Polish-Lithuanian Commonwealth"]), (2, ["marketplace"])])
    paths = {(s.path, s.start) for s in snippets}
    assert ("localisation/decisions_l_english.yml", 2) in paths  # nazwa z gry -> klucz pol_commonwealth
    assert ("decisions/TheCommonwealth.txt", 2) in paths and ("common/buildings/00_buildings.txt", 1) in paths
    rendered = "\n".join(s.render() for s in snippets)
    assert any(line.startswith("8: ") and line.endswith("adm_tech = 10") for line in rendered.splitlines())
    assert any(line.startswith("2: ") and line.endswith("cost = 100") for line in rendered.splitlines())
    assert "Polnisch" not in rendered  # tylko angielska lokalizacja
    assert sum(len(s.render()) for s in snippets) <= SNIPPET_BUDGET
    assert GameFileSnippets(GameFiles(game_dir)).gather([(1, ["zupelnie_nieznane"])]) == []


def test_snippet_budget_is_respected(game_dir) -> None:
    big = "".join(f"decision_{i} = {{\n\tallow = {{ adm_tech = {i} }}\n}}\n" for i in range(400))
    (game_dir / "decisions" / "big.txt").write_text(big, encoding="cp1252")
    words = [(i, [f"decision_{i}"]) for i in range(1, 300)]
    snippets = GameFileSnippets(GameFiles(game_dir)).gather(words, budget=1000)
    assert snippets and sum(len(s.render()) + 2 for s in snippets) <= 1000


# --------------------------------------------------------------------------- weryfikator

async def test_contradiction_marks_line_adds_correction_and_saves_facts(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    note = kb.get(save_advice(kb))
    model = FakeModel(CLAIMS, CONTRADICTING)
    service = make_service(tmp_path, kb, make_verifier(model, game_dir))
    updated = await service.verify_note(note.id)
    assert updated.status == STATUS_CORRECTED and updated.label() == "[rada graczy · fakty poprawione — patrz Poprawka]"
    lines = updated.body.splitlines()
    assert lines[0].endswith("[sprzeczne z plikami gry — patrz Poprawka 1]")  # oznaczona, nie usunięta
    assert "technologię administracyjną 12" in lines[0] and not lines[1].endswith("]")
    fix = correction_section(updated.body)
    assert fix.startswith(CORRECTION_HEADER)
    assert "technologii administracyjnej 10" in fix and "decisions/TheCommonwealth.txt:8" in fix and "1.37.5" in fix
    assert updated.verification["counts"] == {"zgodne": 1, "sprzeczne": 1, "nie znalezione": 0, "stan": 0, "porada": 1}
    # model widział tylko twierdzenia do sprawdzenia i fragmenty plików gry, a nie strategię
    judge = model.calls[1]
    assert "### decisions/TheCommonwealth.txt" in judge["user"] and "relacje z Litwą" not in judge["user"]
    assert "never your own memory" in judge["system"]
    facts = [n for n in kb.notes() if n.shelf == SHELF_FACTS]
    assert {n.title for n in facts} == {"Rzeczpospolita: technologia do decyzji",
                                        "Rzeczpospolita: stabilność do decyzji"}
    assert all(n.kind == "fakt_z_plikow" and n.confidence == "pewne" and n.sources[0].url ==
               "gra:decisions/TheCommonwealth.txt" and "POL" in n.tags for n in facts)
    snap = service.usage.snapshot()
    assert snap["verify_calls_today"] == 2 and snap["verify_usd_today"] > 0 and snap["searches_today"] == 0
    # ponowne sprawdzenie: bez podwójnej poprawki i bez duplikatów faktów (po tytule)
    again = await service.verify_note(note.id)
    assert again.body.count(CORRECTION_HEADER) == 1 and again.body.count("patrz Poprawka 1]") == 1
    assert len([n for n in kb.notes() if n.shelf == SHELF_FACTS]) == 2
    assert advice_text(again.body) == advice_text(note.body)


async def test_verdict_without_shown_line_is_not_trusted(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    note_id = save_advice(kb)
    from_memory = [verdict(1, "sprzeczne", "decisions/Inny.txt:3", "Wymaga 10.", "T", "F"),
                   verdict(2, "zgodne", "decisions/TheCommonwealth.txt:900", "", "T2", "F2")]
    service = make_service(tmp_path, kb, make_verifier(FakeModel(CLAIMS, from_memory), game_dir))
    updated = await service.verify_note(note_id)
    assert updated.status == STATUS_UNCHECKED and CORRECTION_HEADER not in updated.body
    assert updated.verification["counts"]["nie znalezione"] == 2
    assert "Bez potwierdzenia w plikach gry: Decyzja wymaga technologii administracyjnej 12. / Decyzja" in updated.for_model()
    assert not [n for n in kb.notes() if n.shelf == SHELF_FACTS]


async def test_all_checked_claims_agree_means_checked_in_files(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    note_id = save_advice(kb, "- Decyzja wymaga stabilności 1.\n- Dbaj o Litwę.")
    claims = [CLAIMS[1], CLAIMS[2]]
    service = make_service(tmp_path, kb, make_verifier(FakeModel(claims, [CONTRADICTING[1]]), game_dir))
    updated = await service.verify_note(note_id)
    assert updated.status == STATUS_VERIFIED and updated.label() == "[rada graczy · fakty sprawdzone w plikach]"


async def test_advice_without_facts_needs_one_cheap_call(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    note_id = save_advice(kb, "- Dbaj o Litwę.")
    model = FakeModel([CLAIMS[2]])
    updated = await make_service(tmp_path, kb, make_verifier(model, game_dir)).verify_note(note_id)
    assert [c["name"] for c in model.calls] == ["claims"] and updated.status == STATUS_ADVICE
    assert updated.label() == "[rada graczy · same porady]" and updated.verification["counts"]["porada"] == 1
    assert "Bez potwierdzenia" not in updated.for_model()


async def test_without_model_or_game_the_note_stays_unchecked(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    note_id = save_advice(kb)
    assert await make_service(tmp_path, kb, make_verifier(None, game_dir)).verify_note(note_id) is None
    assert await make_service(tmp_path, kb, make_verifier(FakeModel(CLAIMS), None)).verify_note(note_id) is None
    failing = make_service(tmp_path, kb, make_verifier(FakeModel(CLAIMS, fail="verdicts"), game_dir))
    assert await failing.verify_note(note_id) is None
    assert failing.usage.snapshot()["verify_calls_today"] == 2  # nieudane, ale opłacone wywołania
    note = kb.get(note_id)
    assert note.status == STATUS_UNCHECKED and note.verification == {}


async def test_result_is_dropped_when_the_note_changed_meanwhile(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    note_id = save_advice(kb)
    gate = asyncio.Event()
    service = make_service(tmp_path, kb, make_verifier(FakeModel(CLAIMS, CONTRADICTING, gate=gate), game_dir))
    task = asyncio.create_task(service.verify_note(note_id))
    await asyncio.sleep(0.05)
    kb.save(**to_note(grounded("- Zupełnie nowa rada."), QUESTION, "POL", topics=["rzeczpospolita"]))
    gate.set()
    assert await task is None
    assert kb.get(note_id).status == STATUS_UNCHECKED and CORRECTION_HEADER not in kb.get(note_id).body


# --------------------------------------------------------------------------- serwis: w tle i inline

async def test_answer_returns_before_background_verification(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    gate = asyncio.Event()
    model = FakeModel(CLAIMS, CONTRADICTING, gate=gate)
    researcher = FakeResearcher()
    service = make_service(tmp_path, kb, make_verifier(model, game_dir), researcher)
    answer = await service.ask(QUESTION, "POL")
    # odpowiedź jest gotowa, a weryfikacja czeka na model: poza gorącą ścieżką
    assert answer.origin == "fresh" and answer.note_saved
    assert answer.text.startswith("[rada graczy · do sprawdzenia] Rady graczy") and BACKGROUND_NOTE in answer.text
    assert kb.get(answer.note_id).status == STATUS_UNCHECKED
    gate.set()
    await service.drain_verifications()
    assert kb.get(answer.note_id).status == STATUS_CORRECTED

    cached = await service.ask(QUESTION, "POL")  # pamięć dokładna: surowa odpowiedź + poprawka z notatki
    assert cached.origin == "cache" and researcher.calls == 1
    assert cached.text.startswith("[rada graczy · fakty poprawione — patrz Poprawka] (z pamięci")
    assert CORRECTION_HEADER in cached.text and "decisions/TheCommonwealth.txt:8" in cached.text
    similar = await service.ask("Jak założyć Rzeczpospolitą?", "POL")  # podobne pytanie: notatka
    assert similar.origin == "note" and similar.text.startswith("[rada graczy · fakty poprawione — patrz Poprawka]")
    assert "Poprawka z plików gry:" in similar.text


async def test_background_verification_runs_once_per_note(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    gate = asyncio.Event()
    model = FakeModel(CLAIMS, CONTRADICTING, gate=gate)
    service = make_service(tmp_path, kb, make_verifier(model, game_dir))
    note_id = save_advice(kb)
    assert service.schedule_verification(note_id) is True
    assert service.schedule_verification(note_id) is False  # już trwa
    gate.set()
    await service.drain_verifications()
    assert [c["name"] for c in model.calls] == ["claims", "verdicts"]


async def test_harvest_verifies_inline(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    service = make_service(tmp_path, kb, make_verifier(FakeModel(CLAIMS, CONTRADICTING), game_dir))
    report = await run_harvest(service, "POL", ["rzeczpospolita"], max_searches=10)
    assert report.notes_saved == 1 and report.statuses == {STATUS_CORRECTED: 1}
    assert not service._verify_tasks  # nic nie zostało w tle
    assert "Sprawdzenie w plikach gry: poprawione: 1." in format_report(report)


async def test_cli_verify_lists_and_checks_unchecked_advice(tmp_path, game_dir, monkeypatch, capsys) -> None:
    kb = make_kb(tmp_path)
    note_id = save_advice(kb)
    service = make_service(tmp_path, kb, make_verifier(FakeModel(CLAIMS, CONTRADICTING), game_dir))
    assert cli.notes_to_verify(service, None) == [note_id]
    lines = await cli.run_verify(service, [note_id])
    assert "[rada graczy · fakty poprawione — patrz Poprawka]" in lines[0] and "sprzeczne 1" in lines[0]
    assert cli.notes_to_verify(service, None) == [] and cli.notes_to_verify(service, None, again=True) == [note_id]


# --------------------------------------------------------------------------- modele

def test_verifier_model_choice(monkeypatch) -> None:
    monkeypatch.setattr(verify_models, "load_anthropic_key", lambda: None)
    monkeypatch.setattr(verify_models, "load_openai_key", lambda: None)
    monkeypatch.delenv(verify_models.MODEL_ENV, raising=False)
    assert build_json_model() is None
    monkeypatch.setattr(verify_models, "load_openai_key", lambda: "sk-test-openai-0000000000000000")
    model = build_json_model()
    assert isinstance(model, OpenAIJsonModel) and model.model == "gpt-6-luna" and "sk-test" not in repr(model)
    monkeypatch.setenv(verify_models.MODEL_ENV, "gpt-5.6-luna")
    assert build_json_model().model == "gpt-5.6-luna"
    monkeypatch.setenv(verify_models.MODEL_ENV, "claude-haiku-5-5")  # bez klucza Anthropic: OpenAI domyślnie
    assert build_json_model().model == "gpt-6-luna"
    monkeypatch.delenv(verify_models.MODEL_ENV)
    monkeypatch.setattr(verify_models, "load_anthropic_key", lambda: "sk-ant-test-0000000000000000000000000000")
    model = build_json_model()
    assert isinstance(model, AnthropicJsonModel) and model.model == "claude-haiku-5-5"
    assert build_judge_model().model == "claude-sonnet-5-6"
    monkeypatch.setenv(verify_models.MODEL_ENV, "claude-opus-5-6")
    assert {build_json_model().model, build_judge_model().model} == {"claude-opus-5-6"}


async def test_openai_json_model_sends_strict_schema_without_tools() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={
            "status": "completed", "usage": {"input_tokens": 3000, "output_tokens": 1000},
            "output": [{"type": "reasoning"}, {"type": "message", "content": [
                {"type": "output_text", "text": json.dumps({"verdicts": []})}]}]})

    model = OpenAIJsonModel("sk-test-key-000000000000", transport=httpx.MockTransport(handler))
    reply = await model.complete_json(system="s", user="u", schema={"type": "object"}, name="verdicts",
                                      max_tokens=JUDGE_MAX_TOKENS)
    body = seen[0]
    assert body["text"]["format"] == {"type": "json_schema", "name": "verdicts", "schema": {"type": "object"},
                                      "strict": True}
    assert "tools" not in body and body["store"] is False and body["max_output_tokens"] == JUDGE_MAX_TOKENS
    assert reply.data == {"verdicts": []} and reply.usage.calls == 1
    assert reply.usage.usd == pytest.approx(3000 * 0.10e-6 + 1000 * 0.50e-6)


async def test_openai_incomplete_answer_is_an_error_with_cost() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "incomplete", "usage": {"input_tokens": 10, "output_tokens": 5},
                                         "output": []})

    model = OpenAIJsonModel("sk-test-key-000000000000", transport=httpx.MockTransport(handler))
    with pytest.raises(VerifyModelError) as info:
        await model.complete_json(system="s", user="u", schema={}, name="claims", max_tokens=10)
    assert info.value.usage.calls == 1 and info.value.usage.tokens == 15


async def test_anthropic_json_model_uses_output_config_format() -> None:
    sent: dict[str, Any] = {}

    class Messages:
        async def create(self, **kwargs):
            sent.update(kwargs)
            return SimpleNamespace(stop_reason="end_turn", usage=SimpleNamespace(input_tokens=2000, output_tokens=800),
                                   content=[SimpleNamespace(type="text", text='{"claims": []}')])

    model = AnthropicJsonModel("unused", client=SimpleNamespace(messages=Messages()))
    reply = await model.complete_json(system="s", user="u", schema={"type": "object"}, name="claims",
                                      max_tokens=EXTRACT_MAX_TOKENS)
    assert sent["model"] == "claude-haiku-5-5" and "tools" not in sent
    assert sent["output_config"] == {"effort": "low", "format": {"type": "json_schema", "schema": {"type": "object"}}}
    assert reply.data == {"claims": []} and reply.usage.usd == pytest.approx(2000 * 0.10e-6 + 800 * 0.50e-6)


def test_worst_case_cost_of_the_two_calls_fits_in_the_cap() -> None:
    split = {"input_tokens": 2500, "output_tokens": EXTRACT_MAX_TOKENS}
    judge = {"input_tokens": (SNIPPET_BUDGET + 6000) // CHARS_PER_TOKEN, "output_tokens": JUDGE_MAX_TOKENS}
    assert estimate_cost_usd("anthropic", "claude-haiku-5-5", split) < 0.002   # rada bez faktów kończy się tutaj
    assert estimate_cost_usd("anthropic", "claude-haiku-5-5", split) + estimate_cost_usd(
        "anthropic", JUDGE_MODEL, judge) <= MAX_VERIFY_USD
