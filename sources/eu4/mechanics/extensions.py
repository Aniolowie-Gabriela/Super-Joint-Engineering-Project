"""Optional index extensions run by build_index.py and testable on an existing index.

An extension module exposes one or both functions:

    contribute(db, game, version, emit, log)  # adds records while the index is built
    post_build(db, version, log)              # derives tables from records already in the index

`emit(record)` stores one record in `record`, `lookup`, `alias`, `guide_pattern` and in chunks.jsonl.
`log` is a dict saved under coverage.json -> "extensions" -> <module name>.
A missing module or a module without these functions is skipped, so the base index always builds.
"""

import argparse
import importlib
import inspect
import json
import shutil
import sqlite3
import sys
import time
import traceback
from contextlib import closing
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

# Order matters: extractors first add records, post-builders then read every record.
EXTRACTORS = ("script_terms", "extract_progress", "extract_map")
POST_BUILDERS = ("modifiers_index", "ref_graph")
REQUIRED = ("chunk_id", "document_id", "title", "symbol", "scope", "section", "family", "text",
            "source_path", "lines", "source_type", "game_version")


def load(name):
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as error:
        if error.name == name:
            return None
        raise


def checked(record, module):
    missing = [key for key in REQUIRED if key not in record]
    if missing:
        raise ValueError(f"{module}: rekord {record.get('chunk_id')} nie ma pól {missing}.")
    return record


def run(db, game, version, emit, summary, only=None, stage="all"):
    """Run the selected extensions. Errors of one module are recorded and do not stop the build."""
    results = summary.setdefault("extensions", {})
    plan = []
    if stage in ("all", "contribute"):
        plan += [(name, "contribute") for name in EXTRACTORS]
    if stage in ("all", "post_build"):
        plan += [(name, "post_build") for name in POST_BUILDERS]
    for name, hook in plan:
        if only and name not in only:
            continue
        module = load(name)
        function = getattr(module, hook, None) if module else None
        if function is None:
            continue
        log = results.setdefault(name, {})
        started = time.perf_counter()
        try:
            if hook == "contribute":
                counter = {"records": 0}

                def store(record, _name=name, _counter=counter):
                    emit(checked(record, _name))
                    _counter["records"] += 1

                function(db, game, version, store, log)
                log["records"] = log.get("records", 0) + counter["records"]
            elif "game" in inspect.signature(function).parameters:
                function(db, version, log, game=game)
            else:
                function(db, version, log)
            db.commit()
        except Exception as error:  # noqa: BLE001 - one broken extension must not break the base index
            db.rollback()
            log["error"] = f"{type(error).__name__}: {error}"
            log["traceback"] = traceback.format_exc(limit=6)
        log["seconds"] = round(time.perf_counter() - started, 2)
    return results


def apply_to_copy(base, output, game, only=None, stage="all"):
    """Copy an existing index and apply extensions to the copy. For development and tests."""
    from build_index import insert

    base, output = Path(base), Path(output)
    if output.exists():
        raise ValueError(f"Folder {output} już istnieje.")
    output.mkdir(parents=True)
    shutil.copy2(base / "knowledge.sqlite3", output / "knowledge.sqlite3")
    summary = {}
    with closing(sqlite3.connect(output / "knowledge.sqlite3")) as db, \
            (output / "extension-chunks.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        version = db.execute("SELECT json_extract(json, '$.game_version') FROM record "
                             "WHERE json_extract(json, '$.source_type') = 'game_script' LIMIT 1").fetchone()
        version = version[0] if version else "1.37.5.0"
        run(db, game, version, lambda record: insert(db, handle, record), summary, only, stage)
        db.commit()
    (output / "extensions.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description="Dołóż rozszerzenia do kopii istniejącej bazy EU4.")
    parser.add_argument("--base", required=True, type=Path, help="Folder z knowledge.sqlite3 do skopiowania")
    parser.add_argument("--output", required=True, type=Path, help="Nowy folder na kopię z rozszerzeniami")
    parser.add_argument("--game-dir", type=Path, help="Katalog instalacji EU4 1.37.5.0")
    parser.add_argument("--only", nargs="*", help="Nazwy modułów do uruchomienia")
    parser.add_argument("--stage", choices=("all", "contribute", "post_build"), default="all")
    args = parser.parse_args()
    summary = apply_to_copy(args.base, args.output, args.game_dir, args.only, args.stage)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
