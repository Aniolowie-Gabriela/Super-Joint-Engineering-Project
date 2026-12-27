"""E2E: prawdziwy SupporterRuntime (jak UI: SupporterRuntime(sink), prawdziwy most, model, rady graczy z kluczy).

Uruchomienie (z katalogu projektu, venv):
    .venv/Scripts/python.exe -B <ten plik> --round 1

Zapisuje obok siebie: round<N>.jsonl (każde SupporterEvent + narzędzia + tury modelu, ze znacznikami czasu),
round<N>_summary.json (oś czasu kroków, narzędzia, tokeny, koszt). Klucze nigdy nie są drukowane.
Budżet: przerywa turę (rt.stop()), gdy szacowany koszt Anthropic tej rundy przekroczy --budget.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import sys
import threading
import time
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

PROJECT = Path(r"D:\Studia\2026-2027_Zimowy\AI-Python\Projekty\EU4\atlas-eu4")
sys.path.insert(0, str(PROJECT))
OUT = Path(__file__).resolve().parent

from eu4_supporter import credentials  # noqa: E402
from eu4_supporter.config import data_dir, setup_logging  # noqa: E402
from eu4_supporter.contracts import (  # noqa: E402
    ActionDone, AnswerDelta, Progress, StatusChanged, TurnFailed, TurnFinished, TurnStarted, TurnStopped,
)

# USD za 1M tokenów (cennik Anthropic, claude-api skill, cache 2026-12-10)
PRICES = {
    "claude-sonnet-5-6": {"in": 2.00, "out": 10.00, "cache_read": 0.10, "cache_write": 4.00},  # zapis na 1 h
    "claude-opus-5-6": {"in": 4.00, "out": 20.00, "cache_read": 0.20, "cache_write": 8.00},
    "claude-sonnet-5-5": {"in": 2.00, "out": 10.00, "cache_read": 0.10, "cache_write": 4.00},  # po fallbacku
    "claude-haiku-5-5": {"in": 0.10, "out": 0.50, "cache_read": 0.01, "cache_write": 0.125},
}
WEB_SEARCH_USD = 10.0 / 1000

CHOICE_Q = "Sprawdź kandydatów na doradców w wolnych miejscach i napisz krótko, których zatrudnić i dlaczego."
SIDE_Q = "Ile mam złota?"
RIVALS_Q1 = "Kogo najlepiej wziąć na rywali jako Polska i dlaczego? Krótko."
RIVALS_Q2 = "Jako Polska: których sąsiadów opłaca się mieć za rywali i z jakiego powodu? W skrócie."
END_EVENTS = (TurnFinished, TurnFailed, TurnStopped)


def jsonable(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {k: jsonable(v) for k, v in asdict(value).items()}
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


class Recorder:
    def __init__(self, path: Path, budget: float) -> None:
        self.t0 = time.monotonic()
        self.fh = path.open("w", encoding="utf-8")
        self.lock = threading.Lock()
        self.events: list[tuple[float, Any]] = []
        self.tools: list[dict[str, Any]] = []
        self.model_turns: list[dict[str, Any]] = []
        self.budget = budget
        self.on_over_budget = None
        self._answer_chars = 0

    def now(self) -> float:
        return round(time.monotonic() - self.t0, 2)

    def write(self, kind: str, data: Any) -> None:
        with self.lock:
            self.fh.write(json.dumps({"t": self.now(), "kind": kind, "data": jsonable(data)}, ensure_ascii=False) + "\n")
            self.fh.flush()

    def sink(self, event: Any) -> None:
        t = self.now()
        with self.lock:
            self.events.append((t, event))
        self.write(type(event).__name__, event)
        if isinstance(event, AnswerDelta):
            self._answer_chars += len(event.text)
            return
        if isinstance(event, StatusChanged):
            line = f"status {event.code}: {event.message_pl}"
        elif isinstance(event, TurnStarted):
            line = f"T{event.turn_id} start: {event.question[:60]}"
        elif isinstance(event, Progress):
            line = f"T{event.turn_id} … {event.text_pl}"
        elif isinstance(event, ActionDone):
            line = f"T{event.turn_id} ✓ {event.entry.text_pl} [{event.entry.tool}]"
        elif isinstance(event, TurnFinished):
            line = f"T{event.turn_id} KONIEC ({len(event.actions)} zmian, {len(event.answer_markdown)} znaków)"
        elif isinstance(event, TurnFailed):
            line = f"T{event.turn_id} BŁĄD: {event.message_pl} | {event.detail[:200]}"
        elif isinstance(event, TurnStopped):
            line = f"T{event.turn_id} ZATRZYMANY ({len(event.actions)} zmian)"
        else:
            line = f"{type(event).__name__}: {jsonable(event)}"
        print(f"[{t:7.2f}] {line}", flush=True)

    def of(self, kind, turn_id=None, since=0.0):
        with self.lock:
            return [(t, e) for t, e in self.events if isinstance(e, kind) and t >= since
                    and (turn_id is None or getattr(e, "turn_id", None) == turn_id)]

    def wait(self, kind, *, turn_id=None, since=0.0, timeout=30.0, pred=None):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            found = [(t, e) for t, e in self.of(kind, turn_id, since) if pred is None or pred(e)]
            if found:
                return found[0]
            time.sleep(0.05)
        return None

    def cost(self) -> float:
        return sum(m["usd"] for m in self.model_turns)


class UsageHandler(logging.Handler):
    """Łapie log ``supporter.claude`` „tura: stop=%s model=%s usage=%s” (claude.py) → tokeny i koszt."""

    def __init__(self, rec: Recorder) -> None:
        super().__init__(logging.INFO)
        self.rec = rec

    def emit(self, record: logging.LogRecord) -> None:
        if not str(record.msg).startswith("tura:") or not record.args or len(record.args) < 3:
            return
        stop, model, usage = record.args[:3]
        get = lambda name: int(getattr(usage, name, 0) or 0)  # noqa: E731
        server = getattr(usage, "server_tool_use", None)
        searches = int(getattr(server, "web_search_requests", 0) or 0) if server else 0
        tokens = {"in": get("input_tokens"), "out": get("output_tokens"),
                  "cache_read": get("cache_read_input_tokens"), "cache_write": get("cache_creation_input_tokens")}
        price = next((p for k, p in PRICES.items() if str(model).startswith(k)), PRICES["claude-sonnet-5-6"])
        usd = sum(tokens[k] * price[k] for k in tokens) / 1e6 + searches * WEB_SEARCH_USD
        entry = {"t": self.rec.now(), "stop": stop, "model": str(model), **tokens, "web_searches": searches,
                 "usd": round(usd, 4)}
        self.rec.model_turns.append(entry)
        self.rec.write("model_turn", entry)
        print(f"[{entry['t']:7.2f}]   model {stop}: in {tokens['in']} out {tokens['out']} "
              f"cr {tokens['cache_read']} cw {tokens['cache_write']} -> ${usd:.4f} (razem ${self.rec.cost():.3f})",
              flush=True)
        if self.rec.cost() > self.rec.budget and self.rec.on_over_budget:
            print("!!! budżet przekroczony — zatrzymuję turę", flush=True)
            self.rec.on_over_budget()


def instrument_tools(rt, rec: Recorder) -> None:
    """Owija Agent._run_tool: nazwa, wejście, czas, błąd, początek wyniku (bez zmiany zachowania)."""
    agent = rt.agent
    if agent is None:
        return
    original = agent._run_tool

    async def run_tool(turn_id, use, spec):
        start = rec.now()
        outcome = await original(turn_id, use, spec)
        text = " ".join(b.get("text", "<obraz>") for b in outcome.content if isinstance(b, dict))
        entry = {"turn": turn_id, "name": use.name, "input": use.input, "start": start,
                 "dur": round(rec.now() - start, 2), "is_error": outcome.is_error, "summary": outcome.summary,
                 "result": text[:1500]}
        rec.tools.append(entry)
        rec.write("tool", entry)
        print(f"[{rec.now():7.2f}]   tool {use.name} {json.dumps(use.input, ensure_ascii=False)[:120]} "
              f"{entry['dur']:.2f}s{' ERR' if outcome.is_error else ''}", flush=True)
        return outcome

    agent._run_tool = run_tool


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def journal_lines() -> int:
    path = data_dir() / "dziennik.jsonl"
    try:
        return len(path.read_text(encoding="utf-8").splitlines())
    except OSError:
        return 0


def list_data_files() -> dict[str, int]:
    root = data_dir()
    return {str(p.relative_to(root)): p.stat().st_size for p in root.rglob("*") if p.is_file()
            and "qtpipelinecache" not in str(p)}


def foreground_title() -> str:
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    # tylko EU4 albo „inne okno”: tytuły innych okien bywają prywatne (przeglądarka, poczta)
    return "EU4" if buf.value == "Europa Universalis IV" else "inne okno (nie EU4)"


def run_turn(rt, rec: Recorder, question: str, timeout: float, *, side: str | None = None,
             side_after: float = 10.0) -> dict[str, Any]:
    t_ask = rec.now()
    n_tools = len(rec.tools)
    cost0 = rec.cost()
    rt.ask(question)
    started = rec.wait(TurnStarted, since=t_ask, timeout=15, pred=lambda e: e.question == question)
    if started is None:
        failed = rec.wait(TurnFailed, since=t_ask, timeout=2)
        return {"question": question, "result": "no TurnStarted",
                "failed": failed[1].message_pl if failed else None}
    turn_id = started[1].turn_id
    side_info = None
    if side:
        while rec.now() < t_ask + side_after and not rec.of(END_EVENTS, turn_id):
            time.sleep(0.1)
        if not rec.of(END_EVENTS, turn_id):
            t_side = rec.now()
            rt.ask(side)
            time.sleep(3)
            side_info = {"asked_at": t_side,
                         "events_after": [f"{type(e).__name__}:{getattr(e, 'code', '')}:{getattr(e, 'message_pl', '')}"
                                          f"{getattr(e, 'question', '')}" for t, e in rec.events
                                          if t >= t_side and not isinstance(e, (AnswerDelta, Progress))][:10]}
            print(f"    side question -> {side_info['events_after']}", flush=True)
    end = rec.wait(END_EVENTS, turn_id=turn_id, since=t_ask, timeout=timeout)
    if end is None:
        print("!!! timeout — zatrzymuję turę", flush=True)
        rt.stop()
        end = rec.wait(END_EVENTS, turn_id=turn_id, since=t_ask, timeout=20)
    first_progress = rec.of(Progress, turn_id)
    tools = rec.tools[n_tools:]
    event = end[1] if end else None
    return {
        "turn_id": turn_id, "question": question, "asked_at": t_ask,
        "first_progress_s": round(first_progress[0][0] - t_ask, 2) if first_progress else None,
        "end_s": round(end[0] - t_ask, 2) if end else None,
        "result": type(event).__name__ if event else "timeout",
        "answer": getattr(event, "answer_markdown", None) or getattr(event, "message_pl", None),
        "actions": [a.text_pl for a in getattr(event, "actions", ())],
        "tools": [f"{t['name']}{' ERR' if t['is_error'] else ''} ({t['dur']}s)" for t in tools],
        "tool_seconds": round(sum(t["dur"] for t in tools), 2),
        "model_turns": len([m for m in rec.model_turns if m["t"] >= t_ask]),
        "usd": round(rec.cost() - cost0, 4),
        "side": side_info,
    }


class DryModel:
    """Atrapa: overview, potem krótka odpowiedź; 2 s na turę, żeby pytanie z boku trafiło w zajętość."""

    async def stream_turn(self, *, system, messages, tools, on_progress, on_text):
        import asyncio
        from eu4_supporter.contracts import ModelTurn, ToolUse
        await asyncio.sleep(2)
        on_progress("(atrapa) planuję…")
        last = messages[-1]["content"]
        if isinstance(last, list) and last and last[0].get("type") == "text" and "doradców" in last[0]["text"]:
            use = {"type": "tool_use", "id": "dry1", "name": "game_country_overview", "input": {}}
            return ModelTurn([use], "tool_use", [ToolUse("dry1", "game_country_overview", {})], "")
        on_text("(atrapa) gotowe.")
        return ModelTurn([{"type": "text", "text": "(atrapa) gotowe."}], "end_turn", [], "(atrapa) gotowe.")

    async def decide_json(self, *, system, content, schema):
        return {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--round", type=int, default=1)
    ap.add_argument("--budget", type=float, default=1.3, help="USD Anthropic na rundę")
    ap.add_argument("--skip-research", action="store_true")
    ap.add_argument("--dry-model", action="store_true",
                    help="atrapa modelu (sprawdza sam skrypt i most bez klucza Anthropic; NIE dowodzi niczego o agencie)")
    args = ap.parse_args()

    setup_logging()  # jak UI: log techniczny w data_dir()/supporter.log
    rec = Recorder(OUT / f"round{args.round}.jsonl", args.budget)
    logging.getLogger("supporter.claude").addHandler(UsageHandler(rec))
    summary: dict[str, Any] = {"round": args.round, "steps": []}
    files_before = list_data_files()
    journal_before = journal_lines()
    has_key = credentials.load_api_key() is not None or credentials.has_cli_login()
    summary["anthropic_key_present"] = has_key
    print(f"klucz Anthropic dostępny: {has_key}; dane: {data_dir()}", flush=True)

    from eu4_supporter.runtime import SupporterRuntime
    if args.dry_model:
        credentials.load_api_key = lambda: "dry"  # tylko w tym procesie; klucz niczego nie dotyka
        rt = SupporterRuntime(rec.sink, model_factory=lambda key: DryModel())
    else:
        rt = SupporterRuntime(rec.sink)  # dokładnie jak ui/app.py
    rec.on_over_budget = rt.stop
    t = rec.now()
    rt.start()
    instrument_tools(rt, rec)
    status = rec.wait(StatusChanged, timeout=30, pred=lambda e: e.code in ("ready", "no_key", "no_game", "menu",
                                                                            "no_input", "unsupported", "suspended"))
    summary["steps"].append({"step": "a start", "s": round((status[0] if status else rec.now()) - t, 2),
                             "result": f"{status[1].code}: {status[1].message_pl}" if status else "no status",
                             "community": rt.community is not None, "reddit": rt.reddit is not None,
                             "knowledge": rt.knowledge is not None})
    try:
        if status and status[1].code == "ready":
            r = run_turn(rt, rec, CHOICE_Q, 240, side=SIDE_Q, side_after=10)
            summary["steps"].append({"step": "b+c którego doradcę", **r})
            if not args.skip_research and rec.cost() < args.budget:
                usage_path = data_dir() / "wiedza" / "uzycie_wyszukiwarki.json"
                u0 = read_json(usage_path)
                r1 = run_turn(rt, rec, RIVALS_Q1, 180)
                u1 = read_json(usage_path)
                r2 = run_turn(rt, rec, RIVALS_Q2, 180)
                u2 = read_json(usage_path)
                summary["steps"].append({"step": "d rywale #1", **r1, "usage_changed": u0 != u1})
                summary["steps"].append({"step": "d rywale #2 (inne słowa)", **r2, "usage_changed": u1 != u2})
                summary["search_usage"] = {"before": u0, "after1": u1, "after2": u2}
        else:
            r = run_turn(rt, rec, CHOICE_Q, 20)
            summary["steps"].append({"step": "b którego doradcę (bez gotowości)", **r})
    finally:
        t = rec.now()
        rt.shutdown()
        guard = rt.input_guard
        summary["steps"].append({"step": "e shutdown", "s": round(rec.now() - t, 2),
                                 "core_thread_alive": rt._thread.is_alive(),
                                 "guard_active": getattr(guard, "_active", None),
                                 "guard_hooked": getattr(guard, "_hooked", None),
                                 "guard_blocking": getattr(guard, "_blocking", None)})
    # okna gry po zamknięciu: osobny most (Supporter już zamknięty)
    import asyncio
    from eu4_supporter.game.bridge import TongsGameBridge

    async def windows() -> str:
        out = await TongsGameBridge().call("game_ui_windows", {})
        return " ".join(b.get("text", "") for b in out.content)

    summary["windows_after"] = asyncio.run(windows())[:600]
    summary["foreground_after"] = foreground_title()
    summary["anthropic_usd"] = round(rec.cost(), 4)
    summary["model_turns"] = rec.model_turns
    summary["journal_new_lines"] = journal_lines() - journal_before
    files_after = list_data_files()
    summary["data_files_new_or_changed"] = {k: v for k, v in files_after.items() if files_before.get(k) != v}
    (OUT / f"round{args.round}_summary.json").write_text(json.dumps(jsonable(summary), ensure_ascii=False, indent=2),
                                                        encoding="utf-8")
    print("\n=== PODSUMOWANIE ===")
    for step in summary["steps"]:
        print(json.dumps({k: v for k, v in step.items() if k not in ("answer",)}, ensure_ascii=False)[:900])
        if step.get("answer"):
            print("  ODPOWIEDŹ:", step["answer"][:1500])
    print("koszt Anthropic:", summary["anthropic_usd"], "| okna po:", summary["windows_after"][:200])
    print("nowe pliki danych:", summary["data_files_new_or_changed"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
