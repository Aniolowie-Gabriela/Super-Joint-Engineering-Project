"""Deterministic stdio peer. It uses no game, cloud service or user data."""
import json
import os
import sys
import time


def send(message):
    print(json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False), flush=True)


initialized = False
session = {"ok": True, "available": True, "pid": 42, "process_start_ms": 100, "session": 7}
cursor = {**session, "pointer": "mouse", "inside": True, "point": {"x": 15, "y": 63},
          "widget": None, "over_map": True, "province": {"id": 8, "name": "Żmudź", "owner": "HIDDEN"}, "unit": None}
calls = 0

for line in sys.stdin:
    request = json.loads(line)
    method = request["method"]
    if method == "initialize":
        send({"id": request["id"], "result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}}})
        continue
    if method == "notifications/initialized":
        initialized = True
        continue

    assert initialized and method == "tools/call"
    name = request["params"]["name"]
    arguments = request["params"]["arguments"]
    calls += 1
    if name == "eu4_luna_answer":
        assert "OPENAI_API_KEY" not in os.environ
        if arguments.get("question") == "Przerwany odczyt":
            print('{"jsonrpc":', flush=True)
            sys.exit(1)
        if arguments.get("question") == "Brak odpowiedzi":
            time.sleep(60)
        if arguments.get("question") == "Ile wydaję na utrzymanie armii?":
            assert arguments == {"question": "Ile wydaję na utrzymanie armii?", "expected_pid": 42}
            result = {"handled": True, "available": True, "message": "Utrzymanie armii wynosi 3,75 dukatów na miesiąc.",
                      "source": "live", "game_date": "1719.3.17", "headline": "3,75 duk. / mies.",
                      "summary": "Utrzymanie armii w bieżącym miesiącu.", "ui_topic": "army_maintenance", "identity": session}
        elif arguments.get("question") == "Porównaj autosave.eu4 i autosave.eu4":
            assert arguments.get("archive_only") is True
            selected = arguments.get("selections", {})
            steam = {"save": "autosave.eu4", "root_index": 0}
            documents = {"save": "autosave.eu4", "root_index": 2}
            options = [{**steam, "game_date": "1719.3.17", "label": "«autosave.eu4» (1719.3.17) — Steam"},
                       {**documents, "game_date": "1725.8.10", "label": "«autosave.eu4» (1725.8.10) — Dokumenty"}]
            if selected == {} or selected == {"first": steam}:
                slot = "second" if selected else "first"
                result = {"handled": True, "available": False, "message": "Wybierz zapis.",
                          "source": "unavailable", "save_choice": {"slot": slot, "options": options}}
            else:
                assert selected == {"first": steam, "second": documents}
                result = {"handled": True, "available": True, "message": "Porównanie 1719.3.17 i 1725.8.10.", "source": "save"}
        elif arguments.get("question") == "Nieczytelny wybór":
            result = {"handled": True, "available": False, "message": "Wybierz zapis.", "source": "unavailable",
                      "save_choice": {"slot": "first", "options": [{"save": "autosave.eu4", "root_index": -1, "label": "Steam"}]}}
        else:
            assert arguments == {"question": "Jaka jest data?", "expected_pid": 42, "save": "Ładny zapis.eu4"}
            result = {"handled": True, "available": True, "message": "Jest 17 marca 1719 roku.",
                      "source": "save", "game_date": "1719.3.17", "save": "Ładny zapis.eu4"}
    elif name == "eu4_luna_situation":
        send({"id": request["id"], "error": {"code": -32601, "message": "Unsupported tool in this version"}})
        continue
    elif name == "eu4_luna_navigation_probe":
        if arguments.get("hang"):
            time.sleep(60)
        if arguments.get("cursor"):
            cursor.update(arguments["cursor"])
        if arguments.get("session"):
            session["session"] = arguments["session"]
        result = {"calls": calls}
    elif name == "tongs_state":
        result = {**session, "in_game": True}
    elif name == "tongs_cursor":
        result = cursor
    else:
        raise AssertionError(name)

    send({"method": "notifications/message", "params": {"level": "info", "data": "Fixture"}})
    send({"id": request["id"], "result": {"structuredContent": result, "isError": False}})
