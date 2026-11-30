"""Resolve Luna's save references within the configured save folders."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import re

from country_briefing import _date
from saves import SaveError, _SAVE_NAME, _ZIP_ERRORS


_EXTENSION = re.compile(r"\.eu4", re.IGNORECASE)
_NAME_END = r"(?=$|[\s,!?;)\]]|:(?=$|\s)|\.(?![\w.]))"
_BARE_NAME = re.compile(rf".+?\.eu4{_NAME_END}", re.IGNORECASE)
_CUE = re.compile(r"\b(?:(?:w|we|z|ze|od|do)\s+)?(?:zapis(?:ie|u|em)?|plik(?:u|iem)?)\b"
                  r"(?:\s*[:,–—-]\s*|\s+)", re.IGNORECASE)
_READ_REQUEST = re.compile(r"(?:luna[, ]+)?(?:odczytaj|sprawd[źz]|podaj|poka[żz])(?: mi)?", re.IGNORECASE)
_FOLDER_CUE = re.compile(r"^(?:z|ze)\s+(?:folderu|katalogu)(?:\s+|$)", re.IGNORECASE)
_QUOTES = {"«": "»", '"': '"', "„": "”", "“": "”", "'": "'", "‘": "’", "‚": "’"}
_QUOTE_MARKS = set(_QUOTES) | set(_QUOTES.values())
_IS_TAG = re.compile(r"[A-Z0-9]{3}")
_BAD_NAME = "Podaj samą nazwę pliku .eu4. Nazwę ze spacjami możesz ująć w cudzysłów, np. «Moja kampania.eu4»."
_BAD_PICK = "Wybrany plik nie pasuje do tego pytania. Wybierz zapis ponownie."
_LABELS = {"save": "Wybierz zapis do odczytu", "first": "Wybierz pierwszy zapis do porównania",
           "second": "Wybierz drugi zapis do porównania"}
_LIST_LIMIT = 4


@dataclass(frozen=True)
class SaveReference:
    name: str
    folder: str | None = None


@dataclass(frozen=True)
class ObservationSave:
    question_without_save: str
    save: str | None = None
    root_index: int | None = None
    reply: dict | None = None
    named: bool = False


class SaveChoiceRequired(SaveError):
    def __init__(self, reply):
        super().__init__("save_selection_required", reply["message"])
        self.reply = reply


def _preferred_folder(root):
    parts = tuple(part.casefold() for part in root.parts)
    if ((len(parts) >= 5 and parts[-5] == "userdata" and parts[-3:] == ("236850", "remote", "save games"))
            or root.name.casefold() == "steam"):
        return "Steam"
    if (parts[-3:] == ("paradox interactive", "europa universalis iv", "save games")
            or root.name.casefold() in {"documents", "dokumenty"}):
        return "Dokumenty"
    return root.name or str(root)


def folder_labels(saves):
    roots = saves.roots
    preferred = [_preferred_folder(root) for root in roots]
    counts = Counter(label.casefold() for label in preferred)
    labels = []
    for index, (root, label) in enumerate(zip(roots, preferred)):
        if counts[label.casefold()] == 1:
            labels.append(label)
            continue
        siblings = [other.parts for position, other in enumerate(roots)
                    if position != index and preferred[position].casefold() == label.casefold()]
        for depth in range(2, len(root.parts) + 1):
            tail = root.parts[-depth:]
            if all(tuple(part.casefold() for part in tail) != tuple(part.casefold() for part in other[-depth:])
                   for other in siblings):
                break
        else:
            tail = root.parts
        suffix = " / ".join(part.rstrip("\\/") or part for part in tail)
        labels.append(f"{label} ({suffix})" if label in {"Steam", "Dokumenty"} else suffix)
    return tuple(labels)


def save_option(info, folder):
    date = info.get("game_date")
    date = date if _date(date) is not None else None
    player = info.get("player")
    player = player if isinstance(player, str) and _IS_TAG.fullmatch(player) else None
    details = ", ".join(part for part in (player, folder) if part)
    return {"save": info["save"], "root_index": info["root_index"], "folder": folder,
            "game_date": date, "player": player,
            "label": f"«{info['save']}» ({date or 'brak daty gry'}) — {details}"}


def _preview(saves, file):
    info = file.info()
    try:
        with saves._lock:
            info.update(saves._preview(file))
    except (SaveError, OSError, *_ZIP_ERRORS):
        pass
    return info


def _quote(text):
    for start, end in _QUOTES.items():
        if start not in text and end not in text:
            return f"{start}{text}{end}"
    return f"\"{text}\""


def option_reference(option):
    return f"{_quote(option['save'])} z folderu {_quote(option['folder'])}"


def _selection_error(message):
    return {"handled": True, "available": False, "message": message, "source": "unavailable",
            "game_date": None, "save": None, "error_code": "save_selection_required"}


def selection_reply(saves, message, *, slot="save", files=None):
    infos = ([_preview(saves, file) for file in files] if files is not None
             else saves.list_saves(limit=_LIST_LIMIT)["items"])
    folders = folder_labels(saves)
    options = [save_option(info, folders[info["root_index"]]) for info in infos]
    reply = _selection_error(message)
    reply["saves"] = [option["save"] for option in options]
    if options:
        reply["save_choice"] = {"slot": slot, "options": options}
        example = option_reference(options[0])
        hint = (f"Dodaj do pytania „z zapisu {example}”." if slot == "save" else
                f"Możesz podać nazwę z folderem, np. {example}.")
        reply["message"] = "\n".join([message, *(option["label"] for option in options), hint])
    return reply


def validated_selections(selections, slots):
    if selections is None:
        return {}
    if not isinstance(selections, dict) or set(selections) - set(slots):
        raise SaveError("invalid_request", _BAD_PICK)
    for item in selections.values():
        if (not isinstance(item, dict) or set(item) != {"save", "root_index"} or not valid_name(item["save"])
                or type(item["root_index"]) is not int or item["root_index"] < 0):
            raise SaveError("invalid_request", _BAD_PICK)
    return selections


def valid_name(name):
    return isinstance(name, str) and _SAVE_NAME.fullmatch(name) is not None


def choose_save(saves, reference, pick=None, *, slot, files=None, other_file=None):
    if reference is not None and not valid_name(reference.name):
        raise SaveError("invalid_request", _BAD_NAME)
    if pick is not None and reference is not None and pick["save"].casefold() != reference.name.casefold():
        raise SaveError("invalid_request", _BAD_PICK)
    name = reference.name if reference is not None else pick["save"]
    folder = reference.folder if reference is not None else None
    folders = folder_labels(saves)
    files = saves._files() if files is None else files
    matches = [file for file in files if file.path.name.casefold() == name.casefold()
               and (folder is None or folder.casefold() == folders[file.root_index].casefold())]
    if pick is not None:
        root_index = pick["root_index"]
        if root_index >= len(folders) or (folder is not None and folder.casefold() != folders[root_index].casefold()):
            raise SaveError("invalid_request", _BAD_PICK)
        picked = [file for file in matches if file.root_index == root_index]
        alternatives = [file for file in matches if other_file is None or file.path != other_file.path]
        if not picked and alternatives:
            raise SaveChoiceRequired(selection_reply(
                saves, "Wybranego pliku nie ma już w tym folderze. Wybierz zapis ponownie.", slot=slot, files=alternatives))
        matches = picked
    if not matches:
        where = f" w folderze {_quote(folder)}" if folder else ""
        message = _BAD_PICK if pick is not None else f"Nie znalazłem pliku {_quote(name)}{where}."
        raise SaveError("save_not_found", message)
    if len(matches) > 1:
        raise SaveChoiceRequired(selection_reply(saves, f"{_LABELS[slot]} {_quote(name)}.", slot=slot, files=matches))
    return matches[0]


def _quoted(text):
    end = _QUOTES.get(text[0]) if text else None
    if end:
        finish = text.find(end, 1)
        if finish > 1:
            return text[1:finish], text[finish + 1:]
    return None


def _bare(text, names):
    # Prefer an exact known name so a valid filename can itself contain punctuation or .eu4.
    for end in reversed(list(_EXTENSION.finditer(text))):
        if text[:end.end()].casefold() in names and re.match(_NAME_END, text[end.end():]):
            return text[:end.end()], text[end.end():]
    if match := _BARE_NAME.match(text):
        return match[0], text[match.end():]
    return None


def read_reference(text, folders, names=(), *, allow_label=False):
    """Read one filename or checkpoint label and an optional human-readable folder."""
    text = text.lstrip()
    quoted = _quoted(text)
    bare = _bare(text, names)
    if (quoted is not None and re.match(_NAME_END, quoted[1])
            and (valid_name(quoted[0]) or allow_label and not _EXTENSION.search(quoted[0]))):
        name, rest = quoted
    elif bare is not None and (valid_name(bare[0]) and (
            bare[0].casefold() in names or not _QUOTE_MARKS.intersection(bare[0][:1]))):
        name, rest = bare
    elif _EXTENSION.search(text):
        raise SaveError("invalid_request", _BAD_NAME)
    else:
        return None, text
    rest = rest.lstrip()
    folder = None
    if qualifier := _FOLDER_CUE.match(rest):
        suffix = rest[qualifier.end():]
        quoted_folder = _quoted(suffix)
        if quoted_folder and re.match(_NAME_END, quoted_folder[1]):
            folder, rest = quoted_folder
        else:
            folder = next((label for label in sorted(folders, key=len, reverse=True)
                           if suffix[:len(label)].casefold() == label.casefold()
                           and re.match(_NAME_END, suffix[len(label):])), None)
            if folder is None:
                raise SaveError("invalid_request", "Podaj nazwę folderu z listy zapisów.")
            rest = suffix[len(folder):]
    return SaveReference(name, folder), rest


def _mention_start(text, start, end, names):
    prefix = text[start:end]
    cues = list(_CUE.finditer(prefix))
    ends = (end, *(part.end() for part in _EXTENSION.finditer(text, end)))
    candidates = (part.end() for part in re.finditer(r"\s+|[:,(\[]", prefix))
    for position in (0, *candidates):
        absolute = start + position
        if (any(text[absolute:finish].casefold() in names and re.match(_NAME_END, text[finish:]) for finish in ends)
                or prefix[position:position + 1] in _QUOTE_MARKS):
            adjacent = next((cue for cue in reversed(cues) if cue.end() == position), None)
            if adjacent:
                return start + adjacent.start(), absolute, adjacent[0].strip()
            return absolute, absolute, ""
    if cues:
        cue = cues[-1]
        return start + cue.start(), start + cue.end(), cue[0].strip()
    position = start + next(re.finditer(r"\S+$", prefix)).start()
    return position, position, ""


def _observation_mentions(question, folders, names):
    start = 0
    mentions = []
    parts = []
    for extension in _EXTENSION.finditer(question):
        if extension.start() < start:
            continue
        begin, value_start, cue = _mention_start(question, start, extension.end(), names)
        if ((begin > start and question[begin - 1] in "/\\:")
                or (not cue and re.search(r"(?:\S[/\\]|[/\\]\S)", question[start:value_start]))):
            raise SaveError("invalid_request", _BAD_NAME)
        reference, rest = read_reference(question[value_start:], folders, names)
        if reference is None:
            raise SaveError("invalid_request", _BAD_NAME)
        between = question[start:begin]
        parts.append(between)
        if _READ_REQUEST.fullmatch(question[:begin].strip()):
            source = " ".join(cue.casefold().rstrip(" :,–—-").split())
            if source in {"z zapisu", "ze zapisu", "w zapisie"}:
                parts.append(source)
        start = len(question) - len(rest)
        mentions.append(reference)
    parts.append(question[start:])
    return mentions, " ".join(parts)


def select_observation_save(saves, question, save=None, selections=None):
    named = _EXTENSION.search(question) is not None or save is not None or selections not in (None, {})
    if not named:
        return ObservationSave(question)
    try:
        pick = validated_selections(selections, {"save"}).get("save")
        if save is not None and not valid_name(save):
            raise SaveError("invalid_request", _BAD_NAME)
        if _EXTENSION.search(question):
            files = saves._files()
            names = {file.path.name.casefold() for file in files}
            mentions, cleaned = _observation_mentions(question, folder_labels(saves), names)
            references = {(item.name.casefold(), (item.folder or "").casefold()) for item in mentions}
            if len(references) != 1 or (save is not None and save.casefold() != mentions[0].name.casefold()):
                raise SaveError("invalid_request", "Wskaż jedną nazwę pliku zapisu, którego ma dotyczyć odpowiedź.")
            reference = mentions[0]
        else:
            files = None
            cleaned = question
            reference = SaveReference(save) if save is not None else None
        file = choose_save(saves, reference, pick, slot="save", files=files)
        return ObservationSave(cleaned, file.path.name, file.root_index, named=True)
    except SaveChoiceRequired as error:
        return ObservationSave(question, reply=error.reply, named=True)
    except SaveError as error:
        return ObservationSave(question, reply=_selection_error(str(error)), named=True)
