"""Answer questions about existing campaign saves without reading the live game."""

from __future__ import annotations

import asyncio
from decimal import Decimal
import re

from campaign_checkpoints import _POINT_NAME, _list, _load, _metrics, _read_marker
from country_briefing import _date
from luna_save_selection import (
    SaveChoiceRequired, SaveReference, choose_save, folder_labels, option_reference, read_reference,
    save_option, selection_reply, valid_name, validated_selections,
)
from saves import SaveError, _ZIP_ERRORS


_ADDRESS = re.compile(r"^(?:luna[\s,]+)?(?:prosz[eę][\s,]+)?", re.IGNORECASE)
_SAVE_LIST = re.compile(
    r"^(?:(?:jakie|kt[oó]re) (?:mam |mamy |s[aą] )?|"
    r"(?:poka[żz]|wy[sś]wietl) (?:mi )?(?:list[eę] )?|lista )"
    r"(?:dost[eę]pn(?:e|ych) )?(?:lokaln(?:e|ych) )?"
    r"(?:zapis(?:y|[oó]w)|punkt(?:y|[oó]w) (?:por[oó]wnania|kontroln(?:e|ych)))\b",
    re.IGNORECASE,
)
_COMPARE = re.compile(r"^por[oó]wnaj\b(?:\s+prosz[eę])?", re.IGNORECASE)
_CHANGES = re.compile(
    r"^(?:co (?:si[eę] )?zmieni[lł]o(?: si[eę])?|jakie (?:s[aą] )?zmiany)\b", re.IGNORECASE,
)
_SINCE = re.compile(r"^od\b(?:\s+(?:zapisu|pliku|punktu(?: kontrolnego)?)\b)?", re.IGNORECASE)
_SAVE_PREFIX = re.compile(r"^(?:zapis(?:y|u|em)?|plik(?:i|u|iem)?|punkt(?:y|u|em)?(?: kontroln(?:y|e|ym|ego))?)\s+", re.IGNORECASE)
_ANOTHER = re.compile(r"^(?:,\s*|(?:z|ze|i|oraz|do)\s+)", re.IGNORECASE)
_GENERIC_PAIR = re.compile(r"(?:dwa )?(?:zapisy|pliki)?", re.IGNORECASE)
_NAMED_FILE = re.compile(r"\.eu4", re.IGNORECASE)
_LIST_LIMIT = 6
_COMPARE_HELP = 'Podaj dwie nazwy, np. „Porównaj «przed.eu4» z «po.eu4»”. Listę zobaczysz po pytaniu „Jakie mam zapisy?”.'
_METRICS = (
    ("treasury_ducats", "Skarbiec (dukaty)"),
    ("loans", "Liczba pożyczek"),
    ("debt_ducats", "Dług (dukaty)"),
    ("active_wars", "Aktywne wojny"),
    ("manpower_thousands", "Rezerwy ludzkie (tys.)"),
    ("max_manpower_thousands", "Maks. rezerwy (tys.)"),
    ("stability", "Stabilność"),
    ("war_exhaustion", "Wyczerpanie wojną"),
)


def _result(message, *, available=False, info=None):
    info = info or {}
    return {"handled": True, "available": available, "message": message,
            "source": "save" if available else "unavailable",
            "game_date": info.get("game_date"), "save": info.get("save")}


def _display(info, folder=None):
    date = info.get("game_date")
    date = date if _date(date) is not None else "brak daty gry"
    label = info.get("label")
    label = f" — {' '.join(label.split())}" if label else ""
    folder = f" z folderu «{folder}»" if folder else ""
    return f"«{info['save']}» ({date}){folder}{label}"


def _list_answer(saves, checkpoints_only, show_labels):
    marked = _list(saves, None, 0, _LIST_LIMIT) if show_labels else None
    result = marked if checkpoints_only else saves.list_saves(limit=_LIST_LIMIT)
    items = result["items"]
    if not items:
        return _result("Brak oznaczonych punktów kontrolnych. Zapytaj „Jakie mam zapisy?”." if checkpoints_only
                       else "Brak lokalnych zapisów EU4 do porównania.")
    labels = {(item["root_index"], item["save"]): item["label"] for item in marked["items"]} if marked else {}
    folders = folder_labels(saves)
    options = [save_option(item, folders[item["root_index"]]) for item in items]
    lines = ["Punkty kontrolne" if checkpoints_only else "Zapisy do porównania"]
    for option in options:
        marker = labels.get((option["root_index"], option["save"]))
        lines.append(f"{option['label']} — {' '.join(marker.split())}" if marker else option["label"])
    if result["total"] > len(items):
        lines.append(f"Pokazuję {len(items)} z {result['total']} plików.")
    lines.append("Podaj nazwę pliku do odczytu lub dwie nazwy do porównania. "
                 f"Przy powtarzającej się nazwie dodaj folder, np. {option_reference(options[0])}.")
    return {**_result("\n".join(lines), available=True), "save_options": options}


def _reference(text, folders, names):
    text = _SAVE_PREFIX.sub("", text.strip())
    reference, rest = read_reference(text, folders, names, allow_label=True)
    return reference, rest.strip()


def _references(text, folders, names):
    first, rest = _reference(text, folders, names)
    if not rest.strip(" .!?"):
        return first, None
    separator = _ANOTHER.match(rest)
    if first and separator:
        second, trailing = _reference(rest[separator.end():], folders, names)
        if second and not trailing.strip(" .!?"):
            return first, second
    return None, None


def _find_reference(saves, reference, pick, slot, files, *, other_file=None):
    if reference is None or valid_name(reference.name):
        return choose_save(saves, reference, pick, slot=slot, files=files, other_file=other_file)
    folders = folder_labels(saves)
    matches = [file for file in files if (marker := _read_marker(file))
               and marker["label"].casefold() == reference.name.casefold()
               and (reference.folder is None or reference.folder.casefold() == folders[file.root_index].casefold())]
    if pick is not None:
        return choose_save(saves, None, pick, slot=slot, files=matches, other_file=other_file)
    if len(matches) > 1:
        raise SaveError("ambiguous_label", "Kilka punktów ma tę etykietę. Podaj nazwę pliku .eu4.")
    if not matches:
        raise SaveError("save_not_found", f"Brak zapisu lub oznaczonego punktu «{reference.name}».")
    return matches[0]


def _read(saves, file):
    marker = _read_marker(file)
    if marker is None and _POINT_NAME.fullmatch(file.path.name):
        raise SaveError("checkpoint_unverified", "Brak potwierdzenia punktu kontrolnego.")
    snapshot, info = _load(saves, file, marker)
    if marker is not None:
        info["label"] = marker["label"]
    return snapshot, info


def _later(saves, base_file, base):
    earlier_date = _date(base["game_date"])
    candidates = []
    for file in saves._files():
        if file == base_file:
            continue
        try:
            with saves._lock:
                preview = saves._preview(file)
        except (SaveError, OSError, *_ZIP_ERRORS):
            continue
        later_date = _date(preview.get("game_date"))
        if (preview.get("campaign_id") == base["campaign_id"] and later_date and later_date > earlier_date):
            marker = _read_marker(file)
            if marker is None and _POINT_NAME.fullmatch(file.path.name):
                continue
            candidates.append(file)
            if len(candidates) == _LIST_LIMIT:
                break
    if not candidates:
        return None, _result(f"Brak potwierdzonego późniejszego zapisu tej kampanii dla {_display(base)}. "
                             "Jeśli znasz drugi plik, podaj obie nazwy.", info=base)
    if len(candidates) > 1:
        reply = selection_reply(saves, f"Wybierz drugi zapis do porównania z {_display(base)}.",
                                slot="second", files=candidates)
        return None, {**reply, "game_date": base["game_date"], "save": base["save"]}
    return candidates[0], None


def _number(value):
    return format(Decimal(str(value)).normalize(), "f").replace(".", ",")


def _summary(before_values, after_values, before_wars, after_wars):
    lines, missing = [], []
    for key, label in _METRICS:
        before, after = before_values[key], after_values[key]
        if before is None and after is None:
            missing.append(label)
        elif before is None or after is None:
            first = "brak danych" if before is None else _number(before)
            last = "brak danych" if after is None else _number(after)
            lines.append(f"{label} — {first} → {last}.")
        else:
            delta = Decimal(str(after)) - Decimal(str(before))
            change = f" ({'+' if delta > 0 else ''}{_number(delta)})" if delta else " (bez zmiany)"
            lines.append(f"{label} — {_number(before)} → {_number(after)}{change}.")
    for label, wars in (("Pierwszy zapis", before_wars), ("Drugi zapis", after_wars)):
        names = [" ".join(war["name"].split()) for war in wars["examples"] if war.get("name")]
        if names:
            lines.append(f"{label}, wojny gracza — {', '.join(names)}.")
    if missing:
        lines.append(f"Brak danych w obu zapisach — {', '.join(missing)}.")
    return lines


def _comparison(saves, first, second, since, picks, files):
    base_file = _find_reference(saves, first, picks.get("first"), "first", files)
    snapshot, before = _read(saves, base_file)
    if second is not None or "second" in picks:
        target_file = _find_reference(saves, second, picks.get("second"), "second", files, other_file=base_file)
        if target_file.path == base_file.path or (base_file.stamp[-1] and target_file.stamp[-2:] == base_file.stamp[-2:]):
            raise SaveError("same_save", "Wskaż dwa różne pliki zapisu.")
    elif since:
        target_file, failure = _later(saves, base_file, before)
        if failure is not None:
            return failure
    else:
        return selection_reply(saves, f"Wybierz drugi zapis do porównania z {_display(before)}.",
                               slot="second", files=[file for file in files if file.path != base_file.path][:_LIST_LIMIT])
    target_snapshot, after = _read(saves, target_file)
    folders = folder_labels(saves)
    distinguish = before["save"].casefold() == after["save"].casefold()

    def display(info):
        return _display(info, folders[info["root_index"]] if distinguish else None)

    if before["campaign_id"] != after["campaign_id"]:
        return _result(f"{display(before)} i {display(after)} pochodzą z różnych kampanii. Wskaż dwa zapisy jednej kampanii.")
    dates = _date(before["game_date"]), _date(after["game_date"])
    if dates[0] > dates[1] or (since and dates[0] == dates[1]):
        if since:
            return _result(f"Dla {display(before)} wskaż zapis z późniejszą datą gry. {display(after)} jest zbyt wczesny.")
        snapshot, target_snapshot = target_snapshot, snapshot
        before, after = after, before
    pair = f"{display(before)} → {display(after)}"
    if before["player"] != after["player"]:
        return _result(f"{pair}\nKraj gracza w zapisach to {before['player']} i {after['player']}. "
                       "Wybierz dwa zapisy z tym samym krajem gracza, aby porównać jego stan.")
    before_values, before_wars = _metrics(snapshot, before["player"])
    after_values, after_wars = _metrics(target_snapshot, after["player"])
    lines = [f"{pair} — {before['player']}", *_summary(before_values, after_values, before_wars, after_wars),
             "Pliki tej samej kampanii mogą pochodzić z różnych rozgałęzień rozgrywki."]
    return _result("\n".join(lines), available=True, info=after)


def _answer_comparison(saves, arguments, save, selections, *, since):
    picks = validated_selections(selections, {"first", "second"})
    files = saves._files()
    names = {file.path.name.casefold() for file in files}
    first, second = _references(arguments, folder_labels(saves), names)
    if save is not None:
        if not valid_name(save):
            raise SaveError("invalid_request", "Podaj samą nazwę pliku .eu4 do porównania.")
        if second is not None and second.name.casefold() != save.casefold():
            raise SaveError("invalid_request", "Wybrany plik nie pasuje do drugiego zapisu w pytaniu.")
        second = second or SaveReference(save)
    if first is not None and (second is not None or since or picks):
        return _comparison(saves, first, second, since, picks, files)
    if not since and picks and _GENERIC_PAIR.fullmatch(arguments.strip(" .!?")):
        if "first" in picks:
            return _comparison(saves, None, second, False, picks, files)
        return selection_reply(saves, "Wybierz pierwszy zapis do porównania.", slot="first", files=files[:_LIST_LIMIT])
    if since:
        return _result("Podaj wcześniejszy plik, np. „Co się zmieniło od zapisu «przed.eu4»?”.")
    if first or save is not None or picks or not arguments.strip(" .!?") or re.search(
            r"\b(?:zapis\w*|plik\w*|punkt\w*)\b|\.eu4", arguments, re.IGNORECASE):
        return _result(_COMPARE_HELP)
    return None


async def answer_history(question: str, saves, save: str | None = None, selections=None) -> dict | None:
    question = _ADDRESS.sub("", question.strip())
    listing = _SAVE_LIST.match(question)
    compare = _COMPARE.match(question)
    changes = _CHANGES.match(question)
    try:
        if listing and save is None and not selections and not _NAMED_FILE.search(question):
            matched = listing[0].casefold()
            return await asyncio.to_thread(_list_answer, saves, "kontroln" in matched, "punkt" in matched)
        if compare:
            arguments = question[compare.end():].strip()
            return await asyncio.to_thread(_answer_comparison, saves, arguments, save, selections, since=False)
        if changes:
            arguments = question[changes.end():].strip()
            since = _SINCE.match(arguments)
            if since:
                return await asyncio.to_thread(_answer_comparison, saves, arguments[since.end():], save, selections,
                                               since=True)
            if not arguments.strip(" .!?"):
                return _result("Podaj wcześniejszy plik, np. „Co się zmieniło od zapisu «przed.eu4»?”.")
    except SaveChoiceRequired as error:
        return error.reply
    except SaveError as error:
        if error.code == "save_identity_unavailable":
            return _result("Brak potwierdzonej daty, kampanii lub kraju gracza w jednym z plików. Wybierz inny zapis.")
        return _result(f"{error} {_COMPARE_HELP}" if error.code == "save_not_found" else str(error))
    except (OSError, *_ZIP_ERRORS):
        return _result("Jeden z plików jest niedostępny lub nieczytelny. Wybierz inny zapis.")
    return None
