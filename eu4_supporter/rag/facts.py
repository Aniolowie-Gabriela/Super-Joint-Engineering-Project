"""Fakty kraju dla ewaluatora warunków (``game_conditions``) z wyniku ``game_country_overview``.

Overview to tekst po polsku (``CountrySetup.overview``); stąd bierzemy tylko wartości, które da się
odczytać pewnie, w jednostkach skryptów gry. Wszystko, czego nie ma albo czego nie rozpoznajemy, jest
pomijane: ewaluator traktuje brak faktu jako „nieznany”, nigdy jako „niespełniony”.

Liczby zaokrąglane przez interfejs (złoto, prestiż, legitymizacja, korupcja, siła robocza, procenty
stanów i ziem korony, punkty z sufiksem „k”) trafiają jako przedział ``[min, max]`` (± jedna jednostka
ostatniej pokazanej cyfry); ewaluator uznaje warunek za pewny tylko, gdy cały przedział się zgadza.
Stabilność, punkty ADM/DIP/MIL bez sufiksu, liczby dyplomatów, kupców i przywilejów są dokładne.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

# --------------------------------------------------------------------------- tabele

# etykieta w linii „Kraj: …” -> (klucz faktu, dokładna liczba całkowita?)
TOPBAR_KEYS: dict[str, tuple[str, bool]] = {
    "złoto": ("treasury", False),
    "stabilność": ("stability", True),
    "prestiż": ("prestige", False),
    "korupcja": ("corruption", False),
}
# rodzina legitymizacji: pokazana jest tylko ta, której używa ustrój (= legitimacy_equivalent)
LEGITIMACY_KEYS: dict[str, str] = {
    "legitymizacja": "legitimacy",
    "tradycja republikańska": "republican_tradition",
    "oddanie": "devotion",
    "merytokracja": "meritocracy",
    "jedność plemienna": "horde_unity",
}
POWER_KEYS = {"ADM": "adm_power", "DIP": "dip_power", "MIL": "mil_power"}
ENVOY_KEYS = {"dyplomaci": "num_of_diplomats", "kupcy": "num_of_merchants"}
ADVISOR_KEYS = {"ADM": "has_adm_advisor", "DIP": "has_dip_advisor", "MIL": "has_mil_advisor"}
# widżety paska u góry (dane strukturalne) -> etykieta tekstu overview
TOPBAR_WIDGETS = {
    "text_gold": "złoto", "text_manpower": "siła robocza", "text_stability": "stabilność",
    "text_prestige": "prestiż", "text_corruption": "korupcja", "text_leg": "legitymizacja",
    "text_rep": "tradycja republikańska", "text_dev": "oddanie", "text_meritocracy": "merytokracja",
    "text_unity": "jedność plemienna", "text_adm": "ADM", "text_dip": "DIP", "text_mil": "MIL",
    "text_diplomats": "dyplomaci", "text_merchants": "kupcy",
}

# Angielskie nazwy stanów (także custom_name) -> klucz stanu; z common/estates i localisation
# gry 1.37.5.0. „Brahmins” pominięte: to estate_brahmins albo duchowieństwo (estate_church).
ESTATE_KEYS: dict[str, str] = {name.casefold(): key for key, names in {
    "estate_church": (
        "Clergy", "Babaylanes", "Bete", "Goðar", "Gurus", "Kahuna", "Kannushi", "Klirikoi", "Medicine Men",
        "Mobeds", "Monastic Orders", "Ogboni", "Panacas", "Pastors", "Patriarchs", "Rabbis", "Shamans", "Shizu",
        "Taula 'Otua", "Taula Aitu", "Tengbiise", "Tlamacazqueh", "Tohunga", "Ulema", "Yangban Scholars"),
    "estate_nobles": (
        "Nobility", "'Eiki", "Ali-i", "Almeheno'ob", "Amirs", "Andriana", "Boyars", "Bushi", "Chieftains",
        "Eugeneis", "Imperial Nobility", "Junkers", "Kshatriyas", "Mamluks", "Mani", "Mansabdars", "Nakomse",
        "Nayaks", "Oyo Mesi", "Pakoyoq", "Planters", "Qinwang", "Rangatira", "Ratu", "Samantas", "Szlachta",
        "Tetecuhtin", "Timawa", "Warriors", "Yangban Administrators", "Ümera"),
    "estate_burghers": (
        "Burghers", "Bourgeoisie", "Emporoi", "Merchant Guilds", "Pochteca", "Ppolomo'ob", "Quartermasters",
        "Shangbang"),
    "estate_cossacks": ("Cossacks",), "estate_dhimmi": ("Dhimmi",), "estate_nomadic_tribes": ("Tribes",),
    "estate_jains": ("Jains",), "estate_janissaries": ("Janissaries",), "estate_eunuchs": ("Eunuchs",),
    "estate_qizilbash": ("Qizilbash", "Aswaran"), "estate_ghulams": ("Ghilman",), "estate_maratha": ("Marathas",),
    "estate_rajput": ("Rajputs",), "estate_vaisyas": ("Vaishyas",), "estate_special": ("Internal Structures",),
}.items() for name in names}

_NUM = r"[-+−]?\d[\d,]*(?:\.\d+)?[kKmM]?"
_NUMBER = re.compile(rf"(?P<n>[-+−]?\d[\d,]*)(?P<d>\.\d+)?(?P<s>[kKmM]?)")
_HEAD = re.compile(r"^Stan kraju (?P<tag>[A-Z][A-Z0-9]{2})(?:, (?P<date>\d{1,4})\.\d{1,2}\.\d{1,2})?:")
_TAG = re.compile(r"\b([A-Z][A-Z0-9]{2}) \(")


# --------------------------------------------------------------------------- liczby

def _reading(text: str, exact: bool = False, scale: float = 1.0) -> float | list[float] | None:
    """Liczba z tekstu gry: dokładna (``exact`` i bez sufiksu/ułamka) albo przedział ± jednostka
    ostatniej cyfry. ``scale`` przelicza jednostki (siła robocza: ludzie -> tysiące)."""
    m = _NUMBER.search(str(text).replace("−", "-"))
    if m is None:
        return None
    digits = m.group("n").replace(",", "") + (m.group("d") or "")
    try:
        value = float(digits)
    except ValueError:
        return None
    unit = 10.0 ** -(len(m.group("d")) - 1) if m.group("d") else 1.0
    factor = {"k": 1000.0, "m": 1_000_000.0}.get(m.group("s").lower(), 1.0)
    value, unit = value * factor * scale, unit * factor * scale
    if exact and factor == 1.0 and not m.group("d"):
        return int(value) if value.is_integer() else value
    return [round(value - unit, 6), round(value + unit, 6)]


def _ratio_total(text: str) -> int | None:
    m = re.search(r"(\d+)\s*/\s*(\d+)", text)
    return int(m.group(2)) if m else None


def _first_int(text: str) -> int | None:
    m = re.match(r"\s*(\d+)\b", text)
    return int(m.group(1)) if m else None


# --------------------------------------------------------------------------- wejście

def _text_of(source: Any) -> str | None:
    """Tekst overview z napisu, ToolOutcome, listy bloków treści albo słownika z ``text``/``content``."""
    if isinstance(source, str):
        return source
    content = getattr(source, "content", None)
    if content is None and isinstance(source, Mapping):
        if isinstance(source.get("text"), str):
            return source["text"]
        content = source.get("content")
    if content is None and isinstance(source, (list, tuple)):
        content = source
    if isinstance(content, str):
        return content
    if isinstance(content, Iterable):
        parts = [str(block.get("text") or "") for block in content
                 if isinstance(block, Mapping) and block.get("type", "text") == "text"]
        return "\n".join(part for part in parts if part) or None
    return None


def _topbar_text(widgets: Mapping[str, Any]) -> str:
    """Linia „Kraj: …” z widżetów paska u góry: {nazwa: tekst} albo {nazwa: (tekst, widoczny)}."""
    parts = []
    for name, raw in widgets.items():
        label = TOPBAR_WIDGETS.get(str(name).lower())
        if label is None:
            continue
        text, visible = (raw[0], bool(raw[1])) if isinstance(raw, (list, tuple)) else (raw, True)
        if visible and text not in (None, ""):
            parts.append(f"{label} {text}")
    return "Kraj: " + ", ".join(parts) + "."


# --------------------------------------------------------------------------- linie overview

def _country_line(line: str, facts: dict[str, Any]) -> None:
    def value(label: str) -> str | None:
        m = re.search(rf"(?:^|[:,;/] ?|punkty ){re.escape(label)} ({_NUM}(?:%|/\d+)?)", line)
        return m.group(1) if m else None

    for label, (key, exact) in TOPBAR_KEYS.items():
        text = value(label)
        if text is not None:
            facts[key] = _reading(text, exact=exact)
    manpower = value("siła robocza")
    if manpower is not None:
        facts["manpower"] = _reading(manpower, scale=0.001)  # pasek pokazuje ludzi, skrypty liczą tysiące
    for label, key in LEGITIMACY_KEYS.items():
        text = value(label)
        if text is not None:
            facts[key] = facts["legitimacy_equivalent"] = _reading(text)
            break
    for label, key in POWER_KEYS.items():
        text = value(label)
        if text is not None:
            facts[key] = _reading(text, exact=True)
    for label, key in ENVOY_KEYS.items():
        m = re.search(rf"{label} (\d+\s*/\s*\d+)", line)
        if m:
            facts[key] = _ratio_total(m.group(1))


def _rivals_line(line: str, facts: dict[str, Any]) -> None:
    body = line.split(":", 1)[1].split(";", 1)[0].strip()
    if body.startswith("nie odczytałem"):
        return
    facts["rivals"] = [] if body.rstrip(".") == "brak" else _TAG.findall(body)


def _advisors_line(line: str, facts: dict[str, Any]) -> None:
    m = re.match(r"Doradcy: wolne miejsca: (?P<free>[^(.]*)(?:\(zajęte — (?P<taken>.*)\))?", line)
    if not m:
        return
    free = set(re.findall(r"\b(ADM|DIP|MIL)\b", m.group("free")))
    taken = set(re.findall(r"(?:^|, )(ADM|DIP|MIL): ", m.group("taken") or ""))
    for slot, key in ADVISOR_KEYS.items():
        if slot in taken and slot not in free:
            facts[key] = True
        elif slot in free and slot not in taken:
            facts[key] = False


def _estates_line(line: str, facts: dict[str, Any]) -> None:
    body = line[len("Stany: "):].rstrip(".")
    if body == "nie znalazłem":
        return
    loyalty: dict[str, Any] = {}
    influence: dict[str, Any] = {}
    privileges: dict[str, int] = {}
    keys: list[str] = []
    complete = True
    for item in body.split("; "):
        m = re.match(r"(?P<name>.+?): lojalność (?P<loy>\S+), wpływ (?P<inf>\S+), przywileje (?P<priv>.+)$", item)
        if not m:
            complete = False
            continue
        name = re.sub(r" \([^()]*\)$", "", m.group("name")).strip()  # „Clergy (duchowieństwo)”
        key = ESTATE_KEYS.get(name.casefold())
        if key is None:
            complete = False
            continue
        keys.append(key)
        if m.group("loy") != "?":
            loyalty[key] = _reading(m.group("loy"))
        if m.group("inf") != "?":
            influence[key] = _reading(m.group("inf"))
        count = _first_int(m.group("priv"))
        if count is not None:
            privileges[key] = count
    if complete and keys:
        facts["estates"] = keys  # widok stanów pokazuje wszystkie stany kraju
    for name, values in (("estate_loyalty", loyalty), ("estate_influence", influence),
                         ("num_of_estate_privileges", privileges)):
        if values:
            facts[name] = {k: v for k, v in values.items() if v is not None}


def _crown_line(line: str, facts: dict[str, Any]) -> None:
    m = re.match(rf"Ziemie korony: ({_NUM})%", line)
    if m:
        facts["crown_land_share"] = _reading(m.group(1))


# --------------------------------------------------------------------------- API

def facts_from_overview(text_or_data: Any) -> dict[str, Any]:
    """Słownik faktów (klucze ewaluatora ``conditions.evaluate``) z wyniku ``game_country_overview``.

    Przyjmuje tekst overview, ``ToolOutcome``, listę bloków treści, słownik z ``text``/``content`` albo
    słownik widżetów paska u góry (``{"text_gold": "46", …}``). Tylko pewne wartości; reszta pominięta.
    """
    if isinstance(text_or_data, Mapping) and any(str(k).lower() in TOPBAR_WIDGETS for k in text_or_data):
        text = _topbar_text(text_or_data)
    else:
        text = _text_of(text_or_data) or ""
    facts: dict[str, Any] = {}
    for raw in text.splitlines():
        line = raw.strip()
        head = _HEAD.match(line)
        if head:
            facts["tag"] = head.group("tag")
            facts["ai"] = False  # overview opisuje kraj gracza
            if head.group("date"):
                facts["year"] = int(head.group("date"))
        elif line.startswith("Kraj: "):
            _country_line(line[len("Kraj: "):], facts)
        elif line.startswith("Rywale: "):
            _rivals_line(line, facts)
        elif line.startswith("Doradcy: "):
            _advisors_line(line, facts)
        elif line.startswith("Stany: "):
            _estates_line(line, facts)
        elif line.startswith("Ziemie korony: "):
            _crown_line(line, facts)
    return {key: value for key, value in facts.items() if value is not None}


def merge_facts(*dicts: Mapping[str, Any] | None) -> dict[str, Any]:
    """Łączy słowniki faktów: późniejsze nadpisują wcześniejsze, wartości ``None`` są pomijane;
    słowniki zagnieżdżone (np. ``estate_loyalty``) łączone są klucz po kluczu."""
    merged: dict[str, Any] = {}
    for facts in dicts:
        for key, value in (facts or {}).items():
            if value is None:
                continue
            if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
                inner = dict(merged[key])
                inner.update({k: v for k, v in value.items() if v is not None})
                merged[key] = inner
            elif isinstance(value, Mapping):
                merged[key] = {k: v for k, v in value.items() if v is not None}
            else:
                merged[key] = value
    return merged
