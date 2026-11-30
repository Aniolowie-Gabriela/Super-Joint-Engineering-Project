"""Local answers for Luna from the player's campaign and the mechanics index."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import lru_cache
import json
from pathlib import Path
import re
import sqlite3
import sys
from typing import Annotated, Any, Literal

from pydantic import Field, StrictInt
from typing_extensions import TypedDict

from campaign_map import (
    IDENTITY_FIELDS, _country_tag, _positive_id, _saved_province_fields, _saved_province_nodes,
)
from country_briefing import (
    _date, _decimal, _group, _hud_arguments, _hud_text, _live_diplomacy, _live_military, _save_budget,
    _save_diplomacy, _save_wars, _single, _value,
)
from luna_economy import EXPENSES, maintenance_topic, read_expense_widget, saved_expense
from luna_history import answer_history
from luna_save_selection import folder_labels, select_observation_save, selection_reply
from luna_subject import country_subject, normalize as _normal, player_country_name
from saves import SaveError, _Text


_QUESTIONS = (
    ("country", r"\b(?:jakim krajem|kim gram|jaki(?:m)? (?:jest moj )?(?:kraj|panstwo)|moj kraj|znacznik kraju)\b"),
    ("province", r"\b(?:czyj[ae] to|kto (?:ja |je |teraz |ta prowincje )?kontroluje|do kogo nalezy|wlasciciel\w*|otwart\w* prowincj\w*|prowincj\w* (?:id|nr))\b"),
    ("events", r"\b(?:wydarzen\w*|event\w*)\b"),
    ("debt", r"\b(?:dlug\w*|pozycz\w*|zadluz\w*|kredyt\w*|oprocentowan\w*|odset(?:ek|k\w*)|termin\w* splat\w*)\b"),
    ("budget", r"\b(?:budzet\w*|saldo|bilans|gospodark\w*|dochod\w*|wydatk\w*|przychod\w*)\b"),
    ("treasury", r"\b(?:skarbc\w*|skarbiec|dukat\w*|pieni(?:edzy|adze|adzom)|gotow(?:ka|ki|ke|ce)|zlota|zloto)\b"),
    ("technology", r"\b(?:technologi\w*|tech|poziom techniczny)\b"),
    ("wars", r"\b(?:wojn\w*|z kim walcz\w*|kto walczy|czy walcz[ey])\b"),
    ("diplomacy", r"\b(?:dyplomacj\w*|sojusz\w*|rywal\w*|poddan\w*|wasal\w*|gwarancj\w*|malzenstw\w* dynastyczn\w*)\b"),
    ("navy", r"\b(?:flot\w*|okret\w*|statk\w*|marynark\w*)\b"),
    ("army", r"\b(?:armi\w*|wojsk\w*|zolnierz\w*|pulk\w*|jednostk\w*|sily zbrojne)\b"),
    ("date", r"\b(?:dat[ae]|ktory (?:jest |mamy )?rok|jaki (?:jest |mamy )?rok|ktorego dzis|pauz\w*)\b"),
)
_RULE_INTENT = re.compile(
    r"\b(?:co to(?: jest)?|czym jest|co oznacza|co daje|do czego sluzy|jak dziala\w*|jak unikn\w*|jak powstaj\w*|"
    r"czym rozni\w*|jakie sa zasady|jakie sa warunki|na czym polega|kiedy pojawia sie|czy warto|ile (?:dukat\w* )?kosztuj\w*)\b"
)
_COMMAND = re.compile(
    r"(?:luna[, ]+)?(?:zapisz|porownaj|otworz|pokaz(?: mi)?,?\s+gdzie|wskaz|wznow|zrob|spojrz|naucz|zapamietaj)\b"
)
_SHOW_UNIT_POSITION = re.compile(
    r"(?:luna[, ]+)?pokaz(?: mi)?,?\s+gdzie\s+(?:sa|stoja|znajduj\w* sie|jest|stoi)\b"
)
_EXTRA_INTENT = re.compile(
    r"(?:luna[, ]+)?sprawdz w zapisie takze to,?\s+czego nie widze\s*[,.:;!?–—-]*\s*"
)
_READ_REQUEST = r"(?:luna[, ]+)?(?:odczytaj|sprawdz|podaj|pokaz)(?: mi)?"
_SAVE_CUE = r"(?:ze? zapisu|w zapisie)"
_READ_SAVE = re.compile(rf"{_READ_REQUEST}\s+{_SAVE_CUE}\s*[:,–—-]*\s*")
_FOG_SCOPE = re.compile(r"\b(?:(?:takze|rowniez|tez) )?(?:za mgla|poza mgla|spoza mgly) wojny\b")
_FOG_OF_WAR = re.compile(r"\bmgl(?:a|e|y|ach) wojny\b")
_QUOTE_MARKS = frozenset("\"„“”«»'‘’‚")
_TAGS = re.compile(r"\b[A-Z][A-Z0-9]{2}\b")
_TAG_WORDS = {"DLA", "DNI", "EU4", "GDY", "ICH", "ILE", "JAK", "KTO", "MAM", "NAD", "NIE", "POD", "TAK", "TEZ", "TEN"}
_COUNTRY_REFS = re.compile(
    r"\b(?:rywal\w*|przeciwnik\w*|wrog\w*|obc[eay]\w*|osman\w*|polsk\w*|austri\w*|"
    r"francj\w*|angli\w*|moskw\w*|hiszpan\w*|brandenbur\w*|prus\w*|krzyzak\w*|"
    r"panstw\w* zakonn\w*|innego kraju|innych krajow)\b"
)
_PERSONAL = re.compile(
    r"\b(?:mam|mamy|gram|gramy|moj\w*|moi|nasz\w*|u mnie|prowadz\w*|swoj\w*)\b"
)
_THIRD_PERSON = re.compile(r"\b(?:ma|maja|posiada\w*|ich|jego|jej)\b")
_UNIT_REGION = re.compile(
    r"\b(?:miedzy|obok|w poblizu|przy|pod|w|we|na)\s+"
    r"(?!(?:grze|kampanii|mapie|zapisie|tym momencie|tej chwili)\b)\w+"
)
_SAVE_MENTION = re.compile(
    r"\b(?:(?:w|we|z|ze|od|do)\s+(?:(?:wskazanym|podanego)\s+)?"
    r"(?:plik(?:u|iem)?|zapis(?:ie|u|em)?|punktu kontrolnego)|dat[aeęy] (?:ma )?(?:plik|zapis)u?)\b|"
    r"\b(?:plik|zapis)\s*:",
    re.IGNORECASE,
)
_NUMBER_ON_SCREEN = re.compile(r"[+−-]?\s*\d[\d., \u00a0\u202f]*(?:[kKmM])?")
_TROOP_REQUEST = re.compile(
    r"(?:(?:ile|ilu) (?:zolnierzy|pulkow|okretow|wojska) (?:ma )?|"
    r"(?:gdzie (?:sa |stoja )?)?(?:ukryt\w* )?(?:armie|floty|wojska) |"
    r"(?:sile|liczebnosc|polozenie) (?:ukryt\w* )?(?:armii|floty|wojska) |"
    r"liczbe (?:zolnierzy|pulkow|okretow) )"
    r"(?:(?:kraju|panstwa) )?[a-z][a-z0-9]{2}"
)
_DETAIL_LIMIT = 4
_TECHNOLOGY = {"adm": "administracyjna", "dip": "dyplomatyczna", "mil": "wojskowa"}
_BUDGET_WIDGETS = {"balance": "saldo", "incomes_total": "przychody", "expenses_total": "wydatki"}
_BUDGET_TOPICS = {
    "balance": r"\b(?:sald\w*|bilans\w*)\b",
    "incomes": r"\b(?:przychod\w*|dochod\w*)\b",
    "expenses": r"\b(?:wydatek|wydatk\w*)\b",
}
_BUDGET_SUMMARIES = {"balance": "Bilans", "incomes": "Suma dochodów", "expenses": "Suma wydatków"}
_MECHANICS_DIR = Path(__file__).resolve().parents[1] / "mechanics"
_RULE_ALIASES = {
    "renaissance-spawn-spread-embrace": r"\brenesans\w*\b",
    "collecting-and-steering-trade": r"\b(?:handel|handlu|kupc\w*|kupie\w*)\b",
    "indebted-to-the-burghers": r"\bpozycz\w* (?:u |od )?mieszczan\w*\b",
}
_BUILDINGS = {
    "workshop": ("Warsztat", r"\b(?:warsztat\w*|workshop)\b"),
    "temple": ("Świątynia", r"\b(?:swiatyni\w*|kosciol\w*|temple)\b"),
    "marketplace": ("Targowisko", r"\b(?:targowisk\w*|marketplace)\b"),
    "barracks": ("Koszary", r"\b(?:koszar\w*|barracks)\b"),
    "shipyard": ("Stocznia", r"\b(?:stoczni\w*|shipyard)\b"),
    "courthouse": ("Sąd", r"\b(?:sad\w*|courthouse)\b"),
    "university": ("Uniwersytet", r"\b(?:uniwersytet\w*|university)\b"),
}
_COST_QUESTION = re.compile(r"\b(?:ile (?:dukat\w* )?kosztuj\w*|cen[aeuy]|koszt(?: budowy)?)\b")
_RULE_STOP = {"jest", "dziala", "oznacza", "powstaje", "sluzy", "polega", "dzialaja",
              "wyjasnij", "dokladnie", "kosztuje", "kosztuja", "eu4", "grze", "kampanii", "czym"}
_LOAN_DETAILS = {
    "amount": r"\b(?:kwot\w*|kapital\w*|nominal\w*)\b",
    "expiry_date": r"\b(?:termin\w*|dat\w*|kiedy|wygas\w*|uplyw\w*|koncz\w*)\b",
    "interest": r"\b(?:oprocentowan\w*|stop\w* procentow\w*|na jaki procent)\b",
    "lender": r"\b(?:wierzyciel\w*|pozyczkodawc\w*|od kogo)\b",
}
_LOAN_LIST = re.compile(r"\b(?:list(?:a|e|y)|warunk\w*|szczegol\w*|wymien|rozpisz|wypisz)\b")
_LOAN_QUANTIFIER = re.compile(r"\b(?:wszystk\w*|kazd\w*|peln\w*|poszczegoln\w*)\b")
_LOAN_PRINCIPAL = re.compile(r"\b(?:kwot\w*|kapital\w*|liczb\w*)\b")
_LOAN_TOTAL = re.compile(r"\b(?:ile|laczn\w*|sum(?:a|e|y|ie))\b")
_LIST_REQUEST = re.compile(r"\b(?:jakie|podaj|odczytaj|pokaz|wyswietl|przedstaw)\b")
_INTEREST_COST = re.compile(r"\b(?:odset(?:ek|k\w*)|obslug\w* dlugu)\b")
_PRIVATE_TERMS = {
    topic: re.compile(pattern) for topic, pattern in _QUESTIONS
    if topic in ("treasury", "debt", "budget", "technology", "army", "navy")
}
_PRIVATE_TERMS.update({
    "treasury": re.compile(rf"{_PRIVATE_TERMS['treasury'].pattern}|\b(?:peln\w*|zasob\w*|zawartosc\w*|woln\w*|dostepn\w*)\b"),
    "budget": re.compile(rf"{_PRIVATE_TERMS['budget'].pattern}|\b(?:dukat\w*|miesieczn\w*|(?:na|w) miesiac\w*)\b"),
    "debt": re.compile("|".join((
        _PRIVATE_TERMS["debt"].pattern, _PRIVATE_TERMS["treasury"].pattern, *_LOAN_DETAILS.values(),
        _LOAN_LIST.pattern, _LOAN_QUANTIFIER.pattern, _LOAN_TOTAL.pattern,
        r"\b(?:splac\w*|splat\w*|wisz\w*|win(?:ien|na|ni)|liczb\w*|musz\w*|sie|"
        r"miesieczn\w*|roczn\w*|zaciagn\w*|wziet\w*|koszt\w*|obslug\w*|plac\w*|aktywn\w*|pozostal\w*)\b",
    ))),
    "army": re.compile(rf"{_PRIVATE_TERMS['army'].pattern}|\b(?:gdzie|stoj\w*|sto[ij]|lokalizacj\w*|polozen\w*|"
                       r"znajduj\w*|sie|liczebnosc\w*|liczb\w*|sil\w*|ladow\w*)\b"),
    "navy": re.compile(rf"{_PRIVATE_TERMS['navy'].pattern}|\b(?:gdzie|stoj\w*|sto[ij]|lokalizacj\w*|polozen\w*|"
                       r"znajduj\w*|sie|liczebnosc\w*|liczb\w*|sil\w*)\b"),
    **{topic: re.compile(rf"\b(?:{expense.words}|koszt\w*|wydaj\w*|wydatk\w*|wydatek|plac\w*|dukat\w*)\b")
       for topic, expense in EXPENSES.items()},
})


@dataclass(frozen=True)
class Question:
    topic: str
    text: str
    target: str | None
    foreign: bool
    beyond_fog: bool
    unresolved_country: bool = False


@dataclass(frozen=True)
class Readout:
    message: str
    headline: str | None = None
    summary: str | None = None


class SavePick(TypedDict):
    save: str
    root_index: Annotated[StrictInt, Field(ge=0)]


SaveSelections = dict[Literal["save", "first", "second"], SavePick]


def _question(question: str, game_dir=None) -> Question | None:
    plain = " ".join(_normal(question).split())
    explicit = _EXTRA_INTENT.match(plain)
    if not explicit and _FOG_SCOPE.search(plain):
        explicit = _READ_SAVE.match(plain)
    if explicit:
        plain = plain[explicit.end():]
    plain = _FOG_SCOPE.sub("", plain).strip(" ,?.!")
    plain = _FOG_OF_WAR.sub("mgla", plain)
    tags = sorted(set(_TAGS.findall(question)) - _TAG_WORDS)
    maintenance = maintenance_topic(plain)
    if not explicit and _RULE_INTENT.search(plain) and not (
            maintenance and re.match(r"(?:luna[, ]+)?(?:ile|jaki\w* (?:mam |jest )?koszt)\b", plain)):
        return None
    topics = [maintenance] if maintenance else [topic for topic, pattern in _QUESTIONS if re.search(pattern, plain)]
    # An unqualified mention of maintenance may concern its slider or rules.
    if not maintenance and any(re.search(rf"\b(?:{expense.words})\b", plain) for expense in EXPENSES.values()):
        return None
    # A rival's army is a question about units, whereas "who are my rivals" is diplomacy.
    if ("army" in topics or "navy" in topics) and "diplomacy" in topics and not re.search(
        r"\b(?:dyplomacj\w*|sojusz\w*|poddan\w*|wasal\w*)\b", plain
    ):
        topics.remove("diplomacy")
    if not topics:
        return None
    if not explicit and _COMMAND.match(plain) and not (
        topics[0] in ("army", "navy") and _SHOW_UNIT_POSITION.match(plain)
    ):
        return None
    if topics[0] == "date" and not explicit:
        return Question("date", plain, None, False, False)
    foreign = bool(tags) or bool(not _PERSONAL.search(plain) and (
        _COUNTRY_REFS.search(plain) or _THIRD_PERSON.search(plain)
    ))
    beyond_fog = bool(explicit and len(tags) == 1 and not _QUOTE_MARKS.intersection(question)
                      and _TROOP_REQUEST.fullmatch(plain))
    target = tags[0] if len(tags) == 1 else None
    if not explicit and (words := _PRIVATE_TERMS.get(topics[0])):
        # Use the original spelling to distinguish tags from short Polish words.
        subject = country_subject(question, words, game_dir, require_subject=topics[0] in ("army", "navy"))
        return Question(topics[0], plain, subject.tag, bool(subject.tag), False, subject.unresolved)
    return Question(topics[0], plain, target, foreign or bool(explicit), beyond_fog)


def _result(message: str, source: str = "unavailable", *, handled: bool = True,
            game_date: str | None = None, save: str | None = None, **details) -> dict[str, Any]:
    return {"handled": handled, "available": source != "unavailable", "message": message,
            "source": source, "game_date": game_date, "save": save, **details}


def _budget_topic(question):
    topics = [topic for topic, pattern in _BUDGET_TOPICS.items() if re.search(pattern, question.text)]
    return topics[0] if len(topics) == 1 else "budget"


def _ui_topic(question):
    if question.beyond_fog:
        return None
    if question.topic == "budget":
        return _budget_topic(question)
    if question.topic == "diplomacy":
        if re.search(r"\brywal\w*\b", question.text) and not re.search(r"\b(?:sojusz\w*|poddan\w*|wasal\w*)\b", question.text):
            return "rivals"
        if re.search(r"\b(?:poddan\w*|wasal\w*)\b", question.text) and not re.search(r"\bsojusz\w*\b", question.text):
            return "subjects"
    return question.topic if question.topic in ("debt", "diplomacy", "technology", "treasury", *EXPENSES) else None


def _readout_metadata(question, value):
    details = {}
    if isinstance(value, Readout) and value.headline is not None:
        details["headline"] = value.headline
        if value.summary is not None:
            details["summary"] = value.summary
    if topic := _ui_topic(question):
        details["ui_topic"] = topic
    return details


def _message(value):
    return value.message if isinstance(value, Readout) else value


def _maintenance_answer(expense, amount, *, live):
    if amount is None:
        return None
    period = "według bieżących wydatków w Gospodarce" if live else "w ostatnim rozliczonym miesiącu"
    if "," in amount:
        unit = "dukata"
    elif amount == "1":
        unit = "dukat"
    else:
        last_two = int(amount.replace(" ", "")[-2:])
        unit = "dukaty" if 2 <= last_two % 10 <= 4 and not 12 <= last_two <= 14 else "dukatów"
    return Readout(f"{expense.label} — {amount} {unit} {period}.", f"{amount} duk. / mies.",
                   f"{expense.label} {period}.")


def _budget_readout(question, fields, label, period):
    if any(value is None and re.search(pattern, question.text)
           for pattern, value in zip(_BUDGET_TOPICS.values(), fields)):
        return None
    details = [f"{name} {value}" for name, value in zip(_BUDGET_WIDGETS.values(), fields) if value is not None]
    if not details:
        return None
    message = f"{label} — {', '.join(details)} dukatów."
    topic = _budget_topic(question)
    amount = dict(zip(_BUDGET_TOPICS, fields)).get(topic)
    return (Readout(message, f"{amount} duk. / mies.", f"{_BUDGET_SUMMARIES[topic]} {period}.")
            if amount is not None else message)


def _date_text(value: str) -> str:
    year, month, day = _date(value)
    months = ("stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca", "sierpnia",
              "września", "października", "listopada", "grudnia")
    return f"{day} {months[month - 1]} {year} r." if 1 <= month <= 12 and 1 <= day <= 31 else value


def _number(value) -> str | None:
    number = _decimal(str(value)) if value is not None else None
    if number is None:
        return None
    whole, separator, fraction = format(number, "f").partition(".")
    return whole + ("," + fraction.rstrip("0") if separator and fraction.rstrip("0") else "")


def _province_id(question: Question) -> int | None:
    match = re.search(r"\b(?:id|nr|numer(?:ze)?|prowincj[aei])\s*#?\s*(\d{1,9})\b", question.text)
    return _positive_id(match[1]) if match else None


def _province(data: dict) -> str | None:
    name = data.get("name")
    owner, controller = (_country_tag(data.get(key)) for key in ("owner", "controller"))
    if owner is None and controller is None:
        return None
    return (f"{name or 'Prowincja'}. Właściciel — {owner or 'brak odczytu'}. "
            f"Kontroluje — {controller or 'brak odczytu'}.")


def _asks_location(question: Question) -> bool:
    return bool(re.search(r"\b(?:gdzie|stoj\w*|polozen\w*|lokalizacj\w*)\b", question.text))


def _places(entries: list) -> list[int]:
    return list(dict.fromkeys(location for unit in entries[:_DETAIL_LIMIT]
                              if (location := _positive_id(unit.get("location")))))


def _units(question: Question, entries: list) -> str:
    kind = question.topic
    group = "Armie" if kind == "army" else "Floty"
    if not entries:
        return f"{group} — brak formacji w odczycie."
    noun = "Pułki" if kind == "army" else "Okręty"
    result = [f"{group} — {len(entries)}."]
    sizes = [unit.get("subunits") for unit in entries]
    if all(type(size) is int and size >= 0 for size in sizes):
        result.append(f"{noun} — {sum(sizes)}.")
    if kind == "army" and re.search(r"\b(?:zolnierz\w*|ile (?:mam[y]? )?wojsk\w*|liczebn\w*|sile|sila)\b", question.text):
        strength = [unit.get("strength") for unit in entries]
        if all(type(value) is int and value >= 0 for value in strength):
            result.append(f"Żołnierze — {sum(strength)}.")
        else:
            result.append("Brak potwierdzonej liczby żołnierzy.")
    if _asks_location(question):
        places = []
        for unit in entries[:_DETAIL_LIMIT]:
            if location := _positive_id(unit.get("location")):
                name = unit.get("province_name")
                province = f"{name}, prowincja {location}" if name else f"prowincja {location}"
                places.append(f"{unit.get('name') or 'formacja'} ({province})")
        result.append(f"Położenie wybranych formacji — {', '.join(places)}." if places else
                      "Brak odczytu położenia formacji.")
    return " ".join(result)


def _diplomacy(question: Question, data: dict | None, tag: str) -> str | None:
    if not data:
        return None
    details = []
    topics = {"alliance": ("Sojusze", r"\bsojusz\w*\b"), "rivals": ("Rywale", r"\brywal\w*\b"),
              "subjects": ("Poddani", r"\b(?:poddan\w*|wasal\w*)\b"),
              "royal_marriage": ("Małżeństwa dynastyczne", r"\bmalzenstw\w*\b"),
              "guarantee": ("Gwarancje", r"\bgwarancj\w*\b")}
    selected = {key for key, (_, pattern) in topics.items() if re.search(pattern, question.text)}
    for key, (label, _) in topics.items():
        item = data.get(key)
        if (selected and key not in selected) or not item or item.get("complete") is False:
            continue
        peers = []
        for relation in item["examples"]:
            if isinstance(relation, dict):
                first, second = relation.get("first"), relation.get("second")
                peer = second if first == tag else first if second == tag else None
            else:
                peer = relation
            if country := _country_tag(peer):
                peers.append(country)
        if peers or item["count"] == 0:
            suffix = " (część listy)" if len(peers) < item["count"] else ""
            details.append(f"{label} — {', '.join(peers) if peers else 'brak'}{suffix}.")
    return " ".join(details) or None


def _events(data: dict) -> str | None:
    events = data.get("events")
    if not isinstance(events, list) or data.get("truncated"):
        return None
    if not events:
        return "Nie ma otwartego okna wydarzenia."
    cards = []
    for event in events[:_DETAIL_LIMIT]:
        if not isinstance(event, dict) or event.get("visible") is False or event.get("hidden") is True:
            continue
        title = event.get("title") or event.get("id")
        options = [option["text"] + (" (niedostępna)" if option.get("enabled") is False else "")
                   for option in event.get("options") or [] if isinstance(option, dict)
                   and option.get("visible") is not False and option.get("hidden") is not True and option.get("text")]
        if title:
            cards.append(f"Otwarte wydarzenie — {title}." + (f" Opcje — {' / '.join(options)}." if options else ""))
    return " ".join(cards) or None


def _with_tag(tag: str, message: str | None) -> str | None:
    return f"{tag}. {message}" if message else None


def _tagged_readout(tag, value):
    if isinstance(value, Readout):
        return Readout(_with_tag(tag, value.message), value.headline, value.summary)
    return _with_tag(tag, value)


class LiveRead:
    def __init__(self, server, identity):
        self.server = server
        self.identity = identity
        self.consistent = True

    async def read(self, tool, **arguments):
        data = await self.server.read_live(tool, arguments)
        if any(data.get(key) not in (None, value) for key, value in zip(IDENTITY_FIELDS, self.identity)):
            self.consistent = False
        return data if data.get("available") and self.consistent else {}

    async def widget(self, arguments):
        value = _hud_text({"available": False, **await self.read("tongs_ui_find", **arguments)})
        return value if value and _NUMBER_ON_SCREEN.fullmatch(value) else None

    async def observe(self, question, tag, state):
        topic = question.topic
        if topic == "date":
            return _campaign_date(question, state["date"], state.get("paused"))
        if topic == "events":
            return _events(await self.read("tongs_event_list"))
        if topic == "province":
            return await self.province(question)
        if not tag:
            return None
        if topic == "country":
            return f"Grasz krajem {tag}."
        if topic == "treasury":
            amount = await self.widget(_hud_arguments("text_gold"))
            return (Readout(f"Skarbiec {tag} — {amount} dukatów według górnego paska.", f"{amount} duk.",
                            f"Stan skarbca kraju {tag}.")
                    if amount is not None else None)
        if expense := EXPENSES.get(topic):
            found = await read_expense_widget(self.read, expense)
            return _maintenance_answer(expense, found[1], live=True) if found else None
        if topic == "budget":
            fields = await asyncio.gather(*(
                self.widget({"selector": f"countryeconomyview/{key}", "limit": 2}) for key in _BUDGET_WIDGETS
            ))
            return _budget_readout(question, fields, f"Budżet {tag} według otwartego panelu",
                                   "miesięcznie według Gospodarki")
        if topic == "technology":
            fields = await asyncio.gather(*(
                self.widget({"selector": f"//countrytechnologyview_table_{key}_tech/current_tech_level", "limit": 2})
                for key in _TECHNOLOGY
            ))
            return _technology(tag, fields)
        if topic == "diplomacy":
            country = await self.read("tongs_country", tag=tag, timeout=3)
            if country.get("tag") == tag:
                return _with_tag(tag, _diplomacy(question, _live_diplomacy(country.get("diplomacy"), state["date"]), tag))
        if topic in ("army", "navy"):
            result = await self.read("tongs_units", tag=tag, timeout=3)
            entries = result.get("units")
            if result.get("tag") == tag and isinstance(entries, list) and all(
                isinstance(unit, dict) and unit.get("kind") in ("army", "navy") for unit in entries
            ):
                matching = [unit for unit in entries if unit["kind"] == topic]
                if _asks_location(question):
                    places = _places(matching)
                    provinces = await asyncio.gather(*(
                        self.read("tongs_province", province_id=location, timeout=3) for location in places
                    ))
                    names = {location: data.get("name") for location, data in zip(places, provinces)
                             if data.get("id") in (None, location)}
                    matching = [{**unit, "province_name": names.get(_positive_id(unit.get("location")))}
                                for unit in matching]
                return _with_tag(tag, _units(question, matching))
        return None

    async def province(self, question):
        selection = await self.read("tongs_selection", timeout=3)
        view = selection.get("view") or {}
        province_id = _positive_id(view.get("province")) if view.get("visible") is True else None
        if not province_id or _province_id(question) not in (None, province_id):
            return None
        data = await self.read("tongs_province", province_id=province_id, timeout=3)
        target = re.search(r"\b(?:do kogo nalezy|kto kontroluje|kto jest wlascicielem) ([\w -]+)[?.!]*$", question.text)
        if target and not re.search(r"\b(?:ja|je|te|ta|tej|otwart\w*|id|nr)\b", target[1]):
            if target[1].strip() not in ("prowincja", "prowincje", "prowincji", _normal(data.get("name") or "")):
                return None
        return _province(data) if data.get("id") in (None, province_id) else None


def _technology(tag, fields):
    details = [f"{name} {value}" for name, value in zip(_TECHNOLOGY.values(), fields) if value is not None]
    return f"Technologia {tag} — {', '.join(details)}." if details else None


def _campaign_date(question, date, paused=None):
    if "pauz" in question.text:
        if type(paused) is not bool:
            return None
        status = "Gra jest na pauzie." if paused else "Czas w grze płynie."
        return (f"{status} Gdy czas płynie, zmieniają się dni, armie wykonują rozkazy, a inne kraje podejmują decyzje. "
                "Samo wznowienie nie wypowiada wojny. Datę widzisz w prawym górnym rogu.")
    return f"Data w grze — {_date_text(date)}"


def _live_identity(state):
    identity = tuple(state.get(key) for key in IDENTITY_FIELDS)
    if (state.get("available") and state.get("in_game") is True and _date(state.get("date")) is not None
            and all(type(value) is int and value > 0 for value in identity)):
        return identity
    return None


async def _live_answer(server, question, expected_pid):
    start = await server.read_live("tongs_state", {})
    identity = _live_identity(start)
    if expected_pid is not None and start.get("available") and type(start.get("pid")) is int and start["pid"] != expected_pid:
        return _result("Odczyt trafił do innego procesu gry. Wybierz właściwe okno EU4 i ponów pytanie.",
                       error_code="live_pid_mismatch"), None, None
    if not identity:
        return None, None, None
    live = LiveRead(server, identity)
    player = await live.read("tongs_player", timeout=3) if question.topic != "date" else {}
    tag = _country_tag(player.get("tag"))
    if player.get("observer") is not False or player.get("player_tag") not in (None, tag):
        tag = None
    if question.foreign and (question.target is None or question.target != tag):
        return _protected_answer(question), tag, None
    requires_player = question.topic not in ("date",)
    value = await live.observe(question, tag, start) if tag or not requires_player else None
    end = await server.read_live("tongs_state", {})
    if not live.consistent or _live_identity(end) != identity:
        return _result("Sesja gry zmieniła się w trakcie odczytu. Ponów pytanie po załadowaniu kampanii.",
                       error_code="live_session_changed"), None, None
    identity = dict(zip(IDENTITY_FIELDS, identity))
    if value:
        return _result(_message(value), "live", game_date=start["date"], pid=identity["pid"],
                       identity=identity, **_readout_metadata(question, value)), tag, identity
    return None, tag, identity


def _protected_answer(question):
    if question.topic in ("army", "navy"):
        message = ("Od zasięgu widzenia w grze zależy odczyt obcych jednostek. "
                   "Sprawdź zestawienie w Księdze lub podaj tag kraju i wyraźnie poproś o dane spoza mgły wojny z zapisu. "
                   "Jeśli chodzi o twoje jednostki, zapytaj „Ile mam wojska?”.")
    else:
        message = "Mogę sprawdzić te dane dla kraju gracza."
        if question.target:
            message += f" Nie potwierdziłam, że wskazany tag ({question.target}) to kraj gracza w tym źródle."
    return _result(message, error_code="outside_player_knowledge")


def _loan_request(text):
    details = {key for key, pattern in _LOAN_DETAILS.items() if re.search(pattern, text)}
    is_loan_question = bool(re.search(r"\b(?:pozycz\w*|kredyt\w*)\b", text))
    if is_loan_question and _LOAN_LIST.search(text):
        return set(_LOAN_DETAILS)
    if not (is_loan_question and re.search(r"\b(?:kwoty|kazd\w*|poszczegoln\w*)\b", text)) and len(details) <= 1:
        details.discard("amount")
    if not details and is_loan_question and not (_LOAN_TOTAL.search(text) or _INTEREST_COST.search(text)
                                                 or _LOAN_PRINCIPAL.search(text)):
        if _LOAN_QUANTIFIER.search(text) or _LIST_REQUEST.search(text):
            return set(_LOAN_DETAILS)
    return details


def _loan_due(value):
    if parts := _date(value):
        try:
            date(*parts)
        except ValueError:
            return None
        return _date_text(value)
    return None


def _loan_details(records, details):
    labels = {"amount": "kapitał", "expiry_date": "termin spłaty", "interest": "oprocentowanie", "lender": "wierzyciel"}
    lines = []
    missing = False
    for index, loan in enumerate(records, 1):
        amount, interest = _number(loan["amount"]), _number(loan["interest"])
        values = {
            "amount": f"{amount} duk." if amount is not None else None,
            "expiry_date": _loan_due(loan["expiry_date"]),
            # BASE_INTERESTS=4.0 in common/defines.lua means 4% per annum in the game's loan UI.
            "interest": f"{interest}% rocznie" if interest is not None else None,
            "lender": loan["lender"],
        }
        missing |= any(not values[field] for field in details)
        fields = [f"{label} — {values[field] or 'brak odczytu'}" for field, label in labels.items() if field in details]
        lines.append(f"Pożyczka {index}. {', '.join(fields)}.")
    if missing:
        lines.append("Częściowy odczyt. W zapisie nie udało się potwierdzić wszystkich pól.")
    return "\n".join(lines)


def _saved_budget_answer(question, fields, path):
    details = _loan_request(question.text) if question.topic == "debt" else set()
    budget = _save_budget(fields, path, all_loans=bool(details))
    if question.topic == "budget":
        values = list(map(_number, (budget["last_month_balance"], budget["last_month_income"], budget["last_month_expense"])))
        return _budget_readout(question, values, "W ostatnim rozliczonym miesiącu", "w ostatnim rozliczonym miesiącu")
    asks_for_cost = bool(_INTEREST_COST.search(question.text)) and "interest" not in details
    missing_cost = "W odczycie pożyczek nie potwierdzę kwoty odsetek."
    if asks_for_cost and not details:
        return missing_cost
    loans = budget["loans"]
    if loans is None:
        return None
    if loans["count"] == 0:
        return "Brak pożyczek."
    principal = _number(loans.get("principal"))
    message = f"Liczba pożyczek — {loans['count']}."
    if asks_for_cost:
        message += " " + missing_cost
    if details:
        return f"{message}\n{_loan_details(loans['examples'], details)}"
    if principal is None:
        return message + " Kwota pozostaje nieustalona."
    return Readout(f"{message} Kapitał do spłaty — {principal} dukatów.", f"{principal} duk.",
                   "Kapitał do spłaty z zaciągniętych pożyczek.")


def _saved_wars_answer(roots, tag):
    wars = _save_wars(roots["active_war"], tag)
    if not wars["count"]:
        return None if wars["unclassified"] else "Brak aktywnych wojen tego kraju."
    details = []
    for war in wars["examples"][:_DETAIL_LIMIT]:
        attackers = ", ".join(filter(None, map(_country_tag, war["attackers"] or [])))
        defenders = ", ".join(filter(None, map(_country_tag, war["defenders"] or [])))
        details.append(f"{war['name'] or 'Wojna'} (atakujący — {attackers or 'brak odczytu'}, "
                       f"obrońcy — {defenders or 'brak odczytu'})")
    count = f"Rozpoznane aktywne wojny — {wars['count']}." if wars["unclassified"] else f"Aktywne wojny — {wars['count']}."
    return f"{count} {'. '.join(details)}."


def _saved_units_answer(question, snapshot, country):
    units = []
    for formation in country.children(question.topic):
        if not formation.container:
            return None
        subunit = "regiment" if question.topic == "army" else "ship"
        fields = _group(formation, {"name", "location", subunit})
        if any(not node.container for node in fields[subunit]):
            return None
        strengths = [_strength(node) for node in fields[subunit]] if question.topic == "army" else []
        soldiers = None
        if all(value is not None and 0 <= value <= 1 for value in strengths):
            amount = sum(strengths, Decimal(0)) * 1000
            if amount == amount.to_integral_value():
                soldiers = int(amount)
        units.append({"name": _value(fields, "name"), "location": _value(fields, "location"),
                      "subunits": len(fields[subunit]), "strength": soldiers})
    if _asks_location(question) and (places := _places(units)):
        try:
            names = {location: _saved_province_fields(node).get("name")
                     for location, node in _saved_province_nodes(snapshot, set(places))}
        except SaveError:
            names = {}
        for unit in units:
            unit["province_name"] = names.get(_positive_id(unit["location"]))
    return _units(question, units)


def _strength(regiment):
    fields = _group(regiment, {"strength"})
    # Text saves can omit strength for a full regiment.
    return _decimal(_value(fields, "strength")) if fields["strength"] else Decimal(1)


def _saved_observation(question, snapshot, info, tag):
    topic = question.topic
    if topic == "date":
        return _campaign_date(question, info["game_date"])
    if topic == "country" and tag:
        return f"Kraj gracza w tym pliku — {tag}."
    if topic == "province" and tag and (province_id := _province_id(question)):
        nodes = _saved_province_nodes(snapshot, {province_id})
        row = next(nodes, None)
        fields = _saved_province_fields(row[1]) if row else {}
        if tag in (_country_tag(fields.get("owner")), _country_tag(fields.get("controller"))):
            return _province(fields)
    if topic in ("province", "events") or not tag:
        return None
    if topic in ("wars", "diplomacy"):
        roots = _group(snapshot.section(), {"diplomacy", "active_war"})
        if topic == "wars":
            return _with_tag(tag, _saved_wars_answer(roots, tag))
        diplomacy = _save_diplomacy(_single(roots, "diplomacy"), tag, info["game_date"])
        return _with_tag(tag, _diplomacy(question, diplomacy, tag))
    path = ["countries", tag]
    country = snapshot.section(path)
    if not country.container:
        return None
    if topic in ("army", "navy"):
        return _with_tag(tag, _saved_units_answer(question, snapshot, country))
    if expense := EXPENSES.get(topic):
        return _tagged_readout(tag, _maintenance_answer(expense, _number(saved_expense(country, expense)), live=False))
    if topic in ("debt", "budget"):
        return _tagged_readout(tag, _saved_budget_answer(question, _group(country, {"ledger", "loan"}), path))
    if topic == "treasury":
        amount = _number(_value(_group(country, {"treasury"}), "treasury"))
        return (Readout(f"Skarbiec {tag} — {amount} dukatów.", f"{amount} duk.", f"Stan skarbca kraju {tag}.")
                if amount is not None else None)
    if topic == "technology":
        technology = _single(_group(country, {"technology"}), "technology")
        tech = _group(technology, {f"{key}_tech" for key in _TECHNOLOGY}) if technology else {}
        return _technology(tag, [_number(_value(tech, f"{key}_tech")) for key in _TECHNOLOGY])
    return None


def _saved_answer(saves, question, save, root_index, live_tag, identity):
    try:
        snapshot, info = saves.snapshot(save=save, root_index=root_index, require_campaign=True)
        player = _country_tag(info.get("player"))
        if not save and live_tag and player != live_tag:
            return _save_choices(saves, "W dostępnych plikach nie potwierdziłem zapisu państwa z otwartej gry.")
        if question.foreign and not question.beyond_fog and (not player or question.target != player):
            return _protected_answer(question)
        if _date(info.get("game_date")) is None:
            return _result("Plik zapisu nie zawiera potwierdzonej daty gry. Wybierz inny zapis.", save=info["save"])
        tag = question.target if question.beyond_fog else player
        value = _saved_observation(question, snapshot, info, tag)
    except SaveError as error:
        if error.code == "ambiguous_save":
            return _save_choices(saves, str(error))
        if error.code in ("selection_required", "save_not_found", "invalid_request"):
            return _save_choices(saves, str(error))
        if error.code == "missing_path":
            value = None
        else:
            return _result(str(error), error_code=error.code)
    if not value:
        return _missing_answer(question, info)
    folder = folder_labels(saves)[info["root_index"]]
    place = f" z folderu «{folder}»" if len(saves.roots) > 1 else ""
    prefix = f"Zapis «{info['save']}»{place}, {_date_text(info['game_date'])}"
    note = " To stan tego pliku. Powiązanie z otwartą grą jest niepotwierdzone." if save is None else ""
    consent = " Odczyt spoza mgły wojny na twoją prośbę." if question.beyond_fog else ""
    campaign = {"identity": identity} if identity is not None else {}
    if save is None:
        campaign["save_match_unverified"] = True
    return _result(f"{prefix} {_message(value)}{consent}{note}", "save",
                   save=info["save"], root_index=info["root_index"], folder=folder, game_date=info["game_date"],
                   live_campaign_match="unverified",
                   beyond_fog=question.beyond_fog, **campaign, **_readout_metadata(question, value))


def _save_choices(saves, message):
    try:
        return selection_reply(saves, message)
    except (OSError, SaveError):
        return _result(message, error_code="save_selection_required", saves=[])


def _missing_answer(question, info=None):
    hints = {
        "province": "Otwórz panel wskazanej prowincji w EU4. Dla własnej prowincji możesz podać jej ID i nazwę zapisu.",
        "events": "Otwórz okno wydarzenia w EU4. Z pliku zapisu nie da się ustalić, co widać na ekranie.",
        "budget": "Otwórz zakładkę Gospodarka lub wskaż inny zapis z rozliczeniem miesiąca.",
        "debt": "Wskaż zapis z danymi o pożyczkach.",
        "technology": "Otwórz zakładkę Technologia lub wskaż inny zapis.",
        "date": "Otwórz kampanię w EU4 lub wskaż zapis.",
    }
    if expense := EXPENSES.get(question.topic):
        hints[question.topic] = f"Otwórz Gospodarkę i odszukaj „{expense.label}” w wydatkach lub wskaż inny zapis."
    message = "Brak odczytu potrzebnego do odpowiedzi. " + hints.get(
        question.topic, "Otwórz kampanię w EU4 lub wskaż inny plik zapisu."
    )
    if info:
        return _result(message, save=info["save"], game_date=info["game_date"])
    return _result(message)


def _indexed_rule(db_path, question):
    if db_path is None or not db_path.is_file():
        return None
    if str(_MECHANICS_DIR) not in sys.path:
        sys.path.append(str(_MECHANICS_DIR))
    from mcp_server import find_passages
    from search import STOP_WORDS, find_symbol, guide_context

    plain = _normal(question)
    try:
        guides = guide_context(db_path, question)
        direct = next((guide for guide in guides if guide.get("source_type") == "checked_game_rule"), None)
        if _COST_QUESTION.search(plain):
            known = [(symbol, label) for symbol, (label, pattern) in _BUILDINGS.items() if re.search(pattern, plain)]
            if len(known) == 1:
                symbol, label = known[0]
                for record in find_symbol(db_path, symbol, family="buildings"):
                    if cost := _building_cost(record, symbol, label):
                        return cost
                return None
        if direct is not None:
            return direct
        if not _RULE_INTENT.search(plain) and not _COST_QUESTION.search(plain):
            return None
        terms = [word for word in re.findall(r"[a-z]{4,}", plain)
                 if word not in STOP_WORDS and word not in _RULE_STOP]
        if not terms:
            return None
        return next((record for record in find_passages(db_path, question, 6)
                     if _relevant_rule(record, terms, needs_cost=bool(_COST_QUESTION.search(plain)))), None)
    except (OSError, ValueError, sqlite3.Error, SaveError):
        return None


def _building_cost(record, symbol, name):
    if record.get("symbol") != symbol or record.get("source_type") != "game_script":
        return None
    header = re.search(rf"(?m)^\s*{re.escape(symbol)}\s*=\s*\{{", record["text"])
    if header is None:
        return None
    script = _Text(record["text"][header.end() - 1:].encode("utf-8"), partial=True)
    for entry in script.entries(1, script.braces.get(0, len(script.data))):
        if entry.key == "cost" and not entry.container:
            amount = _number(script.scalar(entry.start, entry.end))
            if amount is not None:
                return {**record, "text": (f"Koszt bazowy. {name} — {amount} dukatów. "
                                           "Aktualną cenę z modyfikatorami sprawdzisz w panelu budowy.")}
    return None


def _relevant_rule(record, terms, *, needs_cost):
    if record.get("source_type") not in {"checked_game_rule", "game_fact", "curated_strategy"}:
        return False
    if not record.get("source_path") or not record.get("game_version"):
        return False
    title = _normal(f"{record.get('title', '')} {record.get('symbol', '')}")
    text = _normal(record.get("text", ""))
    # Compare prefix stems to accommodate Polish grammatical endings without accepting unrelated snippets.
    topics = {term[:5] for term in terms}
    title_words = {word[:5] for word in re.findall(r"[a-z]+", title)}
    all_words = title_words | {word[:5] for word in re.findall(r"[a-z]+", text)}
    return (terms[0][:5] in title_words and len(topics & all_words) * 2 >= len(topics)
            and (not needs_cost or bool(re.search(r"\b\d[\d.,]*\s+dukat\w*\b", text))))


@lru_cache(maxsize=1)
def _rule_cards():
    try:
        return json.loads((_MECHANICS_DIR / "rules.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"rules": []}


def _bundled_rule(question):
    plain = _normal(question)
    cards = _rule_cards()
    intent = _RULE_INTENT.search(plain)
    for rule in cards["rules"]:
        alias = _RULE_ALIASES.get(rule["id"])
        if (intent and alias and re.search(alias, plain)) or any(
            re.search(pattern, plain) for pattern in rule.get("patterns", ())
        ):
            return {"text": rule["text"], "game_version": cards["game_version"],
                    "source_path": rule["refs"][0]["path"], "chunk_id": f"rule:{rule['id']}"}
    return None


def _rule_answer(db_path, question):
    match = _indexed_rule(db_path, question) or _bundled_rule(question)
    if match is None:
        return None
    path = match.get("source_path")
    if path and (lines := match.get("lines")):
        path = f"{path}, wiersze {lines[0]}–{lines[-1]}" if lines[0] != lines[-1] else f"{path}, wiersz {lines[0]}"
    provenance = [part for part in (match.get("game_version"), path, match.get("chunk_id")) if part]
    explanation = match["text"].split("\n[…]")[0].rstrip()
    return _result(f"{explanation} Źródło — {', '.join(provenance)}.", "rules")


async def answer_luna(server, saves, db_path, question, save=None, expected_pid=None, selections=None, archive_only=False):
    history = await answer_history(question, saves, save, selections=selections)
    if history is not None:
        return history
    save_requested = archive_only or bool(_SAVE_MENTION.search(question))
    selection = await asyncio.to_thread(select_observation_save, saves, question, save, selections)
    if selection.reply is not None:
        return selection.reply
    question, save = selection.question_without_save, selection.save
    game_dir = getattr(getattr(server, "world", None), "game_dir", None)
    parsed = _question(question, game_dir)
    if save_requested and save is None and (parsed is None or not parsed.beyond_fog):
        return _result("Podaj nazwę pliku, np. „Jaka była data w zapisie «Moja kampania.eu4»?”.",
                       error_code="save_selection_required")
    if parsed is None:
        if selection.named:
            return _result("O co chcesz zapytać w tym pliku? Mogę odczytać m.in. datę, skarbiec, budżet i pożyczki.",
                           save=save)
        rule = await asyncio.to_thread(_rule_answer, db_path, question) if not _COMMAND.match(_normal(question).strip()) else None
        return rule or _result(
            "Mogę odczytać m.in. datę, skarbiec, budżet, pożyczki, jednostki, sojusze, wojny, technologię "
            "i otwarte okno prowincji lub wydarzenia. Możesz też zapytać, jak działa konkretna reguła EU4.",
            handled=False,
        )
    if parsed.topic in ("army", "navy") and _UNIT_REGION.search(parsed.text):
        return _result(
            "Brak odczytu jednostek w tym miejscu. Możesz zapytać, gdzie stoją twoje armie lub floty.",
            error_code="unit_region_unavailable",
        )
    if parsed.unresolved_country:
        return _result("O jaki kraj chodzi? Podaj jego tag albo napisz, że pytasz o swój kraj.",
                       error_code="country_selection_required")
    if parsed.topic == "events" and save is not None:
        return _missing_answer(parsed)
    live_tag = identity = None
    if save is None and not parsed.beyond_fog:
        result, live_tag, identity = await _live_answer(server, parsed, expected_pid)
        if result is not None:
            return result
        if parsed.topic == "events" or (parsed.topic == "province" and _province_id(parsed) is None):
            return _missing_answer(parsed)
    return await asyncio.to_thread(_saved_answer, saves, parsed, save, selection.root_index, live_tag, identity)


async def _player_situation(server, expected_pid, *, previous_identity=None):
    start = await server.read_live("tongs_state", {})
    identity = _live_identity(start)
    if not identity or identity[0] != expected_pid or (previous_identity is not None and identity != previous_identity):
        return {"available": False}
    live = LiveRead(server, identity)
    player = await live.read("tongs_player", timeout=3)
    tag = _country_tag(player.get("tag"))
    if not tag or player.get("observer") is not False or player.get("player_tag") not in (None, tag):
        return {"available": False}
    country, units, events, selection, name, cash, balance = await asyncio.gather(
        live.read("tongs_country", tag=tag, timeout=3), live.read("tongs_units", tag=tag, timeout=3),
        live.read("tongs_event_list"), live.read("tongs_selection", timeout=3),
        live.read("tongs_ui_find", **_hud_arguments("PlayerNationText")), live.widget(_hud_arguments("text_gold")),
        live.widget({"selector": "countryeconomyview/balance", "limit": 2}))
    country = country if country.get("tag") == tag else {}
    capital_id = _positive_id(country.get("capital"))
    capital = await live.read("tongs_province", province_id=capital_id, timeout=3) if capital_id else {}
    view = selection.get("view") or {}
    selected_id = _positive_id(view.get("province")) if view.get("visible") is True else None
    province = await live.read("tongs_province", province_id=selected_id, timeout=3) if selected_id else {}
    end = await server.read_live("tongs_state", {})
    if not live.consistent or _live_identity(end) != identity:
        return {"available": False}
    if start["date"] != end["date"]:
        if previous_identity is None:
            return await _player_situation(server, expected_pid, previous_identity=identity)
        return {"available": False}
    country_name = player_country_name(tag, _hud_text({"available": False, **name}))
    military = _live_military(units.get("units")) if units.get("tag") == tag and not units.get("truncated") else None
    relations = _live_diplomacy(country.get("diplomacy"), end["date"]) or {}
    alliances = relations.get("alliance") or {}
    event_text = _events(events)
    facts = {
        "kraj": country_name, "tag": tag, "data": end["date"], "pauza": end.get("paused"),
        "tryb_wieloosobowy": end.get("multiplayer"), "skarbiec_na_pasku": cash,
        "bilans_miesieczny_w_otwartym_panelu": balance, "liczba_prowincji": country.get("province_count"),
        "stolica": capital.get("name") if capital_id and capital.get("id") == capital_id else None,
        "liczba_sojuszy": alliances.get("count") if alliances.get("complete") is True else None,
        "liczba_armii": military["army"]["formations"] if military else None,
        "liczba_pulkow": military["army"]["regiments"] if military else None,
        "otwarte_wydarzenia": event_text[:500] if event_text else None,
        "otwarta_prowincja": _province(province) if selected_id and province.get("id") == selected_id else None,
    }
    return {"available": True, "source": "live", "identity": dict(zip(IDENTITY_FIELDS, identity)), "facts": facts}


def register_luna_observation(server, saves, db_path, annotations):
    @server.tool(annotations=annotations)
    async def eu4_luna_situation(expected_pid: Annotated[StrictInt, Field(gt=0)]) -> dict[str, Any]:
        """Pobierz widoczny stan własnego państwa do rozmowy, z jednej kampanii i dnia."""
        return await _player_situation(server, expected_pid)

    @server.tool(annotations=annotations)
    async def eu4_luna_answer(
        question: Annotated[str, Field(min_length=1, max_length=1200)],
        save: str | None = None,
        expected_pid: Annotated[StrictInt, Field(gt=0)] | None = None,
        selections: SaveSelections | None = None,
        archive_only: bool = False,
    ) -> dict[str, Any]:
        """Odpowiedz po polsku na dosłowne pytanie gracza na podstawie gry, wybranego zapisu lub reguł.

        Podaj oryginalną wypowiedź gracza. save wskazuje jeden plik .eu4, expected_pid wiąże
        odczyt na żywo z oknem gry, a selections przekazuje wybór gracza z save_choice.
        archive_only wyłącza odczyt na żywo.
        Zwykły odczyt chroni wiedzę spoza mgły wojny. Wyraźne polecenie
        gracza o odczycie spoza tej wiedzy obowiązuje tylko w danym pytaniu.
        """
        return await answer_luna(server, saves, db_path, question, save, expected_pid, selections, archive_only)
