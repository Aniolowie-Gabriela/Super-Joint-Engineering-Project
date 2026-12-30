"""Co z rady zostaje na następne kampanie: treść bez stanu jednej gry, krótki pełny tytuł i kraj tylko wtedy,
gdy rada naprawdę go dotyczy.

Notatka o doradcach z nadwyżką 9,79 dukata wracała, gdy gracz miał w skarbcu ponad 800. Linijka ze stanem jednej
kampanii wypada więc w całości: bez swojej liczby i tak nic by nie znaczyła.
"""

from __future__ import annotations

import re

MAX_SHORT_TITLE = 80
MAX_CUT_TITLE = 100
"""Tytuł wycięty z pytania: trochę dłuższy, bo pierwszy człon („Castile 1444 in 1.37”) mówi za mało."""

_MONTH = (r"(?:stycz|lut|mar[zc]|kwie[ct]|maj|czerw|lip[ci]|sierp|wrze[śs]|pa[źz]dziern|listopad|grud)\w*")
_START = re.compile(r"\b11 listopada 1444\b|\b1444\.11\.11\b|\b11\.11\.1444\b", re.IGNORECASE)
_DATE = re.compile(rf"\b{_MONTH}\s+1[4-8]\d\d\b|\b1[4-8]\d\d\.\d{{1,2}}\.\d{{1,2}}\b|\b\d{{1,2}}\.\d{{1,2}}\.1[4-8]\d\d\b",
                   re.IGNORECASE)
_MONEY = r"(?:¤|dukat\w*|ducat\w*|zł\w*\s+monet)"
_ODD_MONEY = re.compile(rf"\d+[.,]\d+\s?{_MONEY}", re.IGNORECASE)
_NUMBER = re.compile(rf"(?<![\w.,])\d+(?:[   ]\d{{3}})*(?:[.,]\d+)?(?P<money>\s?{_MONEY})?", re.IGNORECASE)
_NOW = re.compile(r"\b(?:mas?z|macie|ma) już\b|\bw tym stanie\b|\bz podanych\b|\bna teraz\b|\btwoim rywalem\b"
                  r"|\b(?:tym|twoim|obecnym) skarbc|\bprzy (?:twojej|obecnej) nadwyżce\b", re.IGNORECASE)


def _numbers(text: str) -> set[str]:
    return {_plain(found[0]) for found in _NUMBER.finditer(text)}


def _plain(number: str) -> str:
    digits = re.sub(r"[^\d.,]", "", number).replace(",", ".")
    return digits.rstrip("0").rstrip(".") if "." in digits else digits


_IF = re.compile(r"\b(?:gdy|gdyby|jeśli|jeżeli|kiedy|dopóki)\b[^.:;,]*$", re.IGNORECASE)
_REGION = re.compile(r"edykt|prowincj", re.IGNORECASE)


def _about_now(line: str) -> bool:
    """Czy linijka mówi, co ten gracz ma teraz. „Gdy masz już trzech sojuszników” to warunek, więc zasada, a „w tym
    stanie” przy edykcie to miejsce na mapie."""
    return any(not _IF.search(line[:found.start()]) and not (found[0].casefold() == "w tym stanie" and _REGION.search(line))
               for found in _NOW.finditer(line))


def _telling(found: re.Match[str]) -> bool:
    """Czy ta liczba może wskazywać jedną kampanię. „30%”, „100%” i „0,1” stoją i w stanie gry, i w każdej zasadzie,
    więc liczą się dopiero trzy cyfry znaczące (przy kwocie dwie)."""
    value = _plain(found[0])
    if re.fullmatch(r"1[4-8]\d\d|999", value):
        return False
    return len(value.replace(".", "").strip("0")) >= (2 if found["money"] else 3)


def from_one_campaign(line: str, state: str = "") -> bool:
    """Czy linijka mówi o jednej kampanii: o dacie, dokładnej kwocie, liczbie ze stanu gry (``state``)
    albo o tym, co ten gracz już ma."""
    if _DATE.search(_START.sub("", line)) or _ODD_MONEY.search(line) or _about_now(line):
        return True
    seen = _numbers(state) if state else set()
    return any(_plain(found[0]) in seen and _telling(found) for found in _NUMBER.finditer(line))


def without_campaign(text: str, state: str = "") -> tuple[str, list[str]]:
    """``(treść bez linijek z jednej kampanii, wyrzucone linijki)``."""
    kept, dropped = [], []
    for line in text.strip().splitlines():
        (dropped if from_one_campaign(line, state) else kept).append(line)
    return "\n".join(kept).strip(), dropped


# --------------------------------------------------------------------------- tytuł i kraj

FOLLOW_UP_ARROW = " → "
"""Separator w pytaniu dopytania: „pytanie wyjściowe → dopytanie” (notatka, pamięć, dziennik)."""
_SENTENCE = re.compile(r"[.?!](?=\s|$)")
_CLAUSE = re.compile(r"[:;,](?=\s)|\s+[(–—-](?=\s|\w|\")|[.?!](?=\s|$)"
                     r"|\s+(?:when|because|given|gdy|jeśli|ponieważ|skoro)(?=\s)")
_THING = re.compile(r" \[[a-z_]+:[^\]\s]+\]$")
_LOOSE_END = re.compile(r"(?:\s+(?:a|i|w|z|na|do|od|o|u|by|or|and|the|of|to|for|in|as|with|is|if|który\w*|że))+$",
                        re.IGNORECASE)


def good_title(title: str) -> str:
    """Tytuł od badacza albo „”, gdy jest za długi, ucięty albo niesie stan kampanii."""
    title = " ".join(title.split()).strip(" .\"„”")
    whole = 3 <= len(title) <= MAX_SHORT_TITLE and "…" not in title and not title.endswith("...")
    return title if whole and not from_one_campaign(title) else ""


def short_title(question: str, limit: int = MAX_CUT_TITLE) -> str:
    """Krótki tytuł z pytania, gdy nikt go nie podał: pierwsze zdanie albo pierwsze pełne człony, bez wielokropka."""
    question = " ".join(question.split())
    root, arrow, follow = question.rpartition(FOLLOW_UP_ARROW)
    if arrow:
        half = (limit - 2) // 2
        first = short_title(root, half)
        return f"{first}{'' if first.endswith(('?', '!')) else ':'} {short_title(follow, half)}"
    if thing := _THING.search(question):   # „Co wybrać?” nic nie mówi bez wydarzenia, o które chodzi
        return short_title(question[:thing.start()], limit - len(thing[0])) + thing[0]
    sentence = _SENTENCE.search(question)
    if sentence and sentence.end() <= limit:
        return question[:sentence.end()].rstrip(".")
    if len(question) <= limit:
        return question
    ends = [found.start() for found in _CLAUSE.finditer(question[:limit + 2]) if 15 <= found.start() <= limit]
    cut = question[:ends[-1]] if ends else question[:question.rfind(" ", 0, limit + 1)]
    if cut.count("(") > cut.count(")"):
        cut = cut[:cut.rfind("(")]
    return _LOOSE_END.sub("", cut).rstrip(" ,;:-")


def country_bound(path: str, tag: str) -> bool:
    """Czy fakt z tego pliku gry dotyczy tylko kraju ``tag``. Pliki w ``common/`` to zwykle zasady dla
    wszystkich: fakt o Seize Land miał tag Kastylii i Anglia go nie widziała."""
    path = path.lower()
    return (path.startswith(("missions/", "decisions/", "history/", "events/flavor")) or "country_ideas" in path
            or tag.lower() in path.rpartition("/")[2])
