"""Rzecz z gry, której dotyczy pytanie (``about``), np. ``event:flavor_pol.5`` albo ``advisor:dip``.

Dosłowna pamięć pytań nie wystarcza: model za każdym razem pyta trochę inaczej, a wydarzenie jest to
samo. Dlatego odpowiedź zapisujemy także pod rzeczą, o którą chodzi, i to ją sprawdzamy najpierw.

Pytanie zawsze układa model, bo tylko on wie, o co chodzi graczowi. Przy doradcach dokładamy prośbę
o uszeregowanie wszystkich typów: gracz widzi za każdym razem innych trzech kandydatów, więc sama rada
„statesman czy trader” byłaby jednorazowa.

Idee, rywale i sojusze to tematy, a nie jedna rzecz: „trzecia grupa idei?” i „czy oddać sojusznikowi
prowincję?” to różne decyzje. Dlatego pamiętamy je po treści pytania, jak każde inne. Ogólne pytania o nie
(``canonical_question``) służą tylko zbieraniu rad na zapas. Wysyłane zamiast pytania modelu psuły rady:
kto pytał, jak zdobyć Szczecin, dostawał kolejność idei.
"""

from __future__ import annotations

import re

ADVISORS: dict[str, tuple[str, tuple[str, ...]]] = {
    "adm": ("administracyjnych", ("philosopher", "natural_scientist", "artist", "treasurer", "theologian",
                                  "master_of_mint", "inquisitor")),
    "dip": ("dyplomatycznych", ("statesman", "naval_reformer", "trader", "spymaster", "colonial_governor",
                                "diplomat", "navigator")),
    "mil": ("wojskowych", ("army_reformer", "army_organiser", "commandant", "quartermaster", "recruitmaster",
                           "fortification_expert", "grand_captain")),
}
"""Miejsce doradcy -> (przymiotnik, typy z common/advisortypes/00_advisortypes.txt, 1.37.5)."""

_ADVISOR_SLOT = {name: slot for slot, (_pl, names) in ADVISORS.items() for name in (slot, *names)}

NEEDS_ID = frozenset({"advisor", "event", "privilege", "policy", "reform", "mission", "building", "edict",
                      "decision"})
ABOUT_PATTERN = r"^[a-z_]+(:[A-Za-z0-9_.\-]+)?$"

_QUESTIONS = {
    "ideas": "Jakie grupy idei wybrać grając jako {country} i w jakiej kolejności?",
    "rival": "Kogo wybrać na rywali grając jako {country} na start?",
    "ally": "Z kim zawrzeć sojusz grając jako {country} i kogo unikać?",
}
_OPENING = [re.compile("^" + re.escape(q).replace(re.escape("{country}"), ".+") + "$") for q in _QUESTIONS.values()]
_OPENING.append(re.compile(r"\b(1444|early game|opening|na start|na starcie|na początku|na początek)\b", re.IGNORECASE))
_ADVISOR_QUESTION = ("Których doradców {group} warto zatrudniać grając jako {country}? Uszereguj wszystkie typy od "
                     "najlepszego i powiedz dlaczego: {types}.")
_NO_COUNTRY = "przeciętny kraj"
START_YEAR = 1444
YEARS_VALID = 10
"""Rada zebrana przy innej sytuacji: tyle lat gry w obie strony jeszcze ją podajemy z pamięci."""
MAX_SENT = 500
"""Tyle znaków pytania przyjmuje badacz (``researcher.MAX_QUESTION``)."""


def still_valid(asked_in: int | None, year: int | None) -> bool:
    """Czy rada z roku gry ``asked_in`` pasuje do pytania z roku ``year``. ``None``: rada ogólna albo nie
    wiadomo, który jest rok."""
    return asked_in is None or year is None or abs(year - asked_in) <= YEARS_VALID


def opening_year(question: str) -> int | None:
    """Rok pytania o start gry, zadanego bez roku (rady na zapas, zapisy starszych wersji). Bez tego kolejność
    idei od początku wracałaby jako rada na trzecią grupę w 1533."""
    return START_YEAR if any(p.search(question.strip()) for p in _OPENING) else None


def canonical_about(raw: object) -> str | None:
    """Jeden zapis tej samej rzeczy (``Advisor: Statesman`` -> ``advisor:dip``) albo ``None``, gdy to nie
    jest znana rzecz z gry; wtedy zostaje zwykła pamięć po treści pytania."""
    kind, _sep, name = str(raw or "").strip().lower().partition(":")
    kind = kind.strip()
    name = re.sub(r"\s+", "_", name.strip())
    if kind not in NEEDS_ID or not name:
        return None
    if kind == "advisor":
        slot = _ADVISOR_SLOT.get(name)
        return f"advisor:{slot}" if slot else None
    return f"{kind}:{name}"


def is_event(about: str | None) -> bool:
    """O wydarzenie pyta się często samym „co wybrać?”, więc słowa pytania niczego o nim nie mówią."""
    return about is not None and about.startswith("event:")


def is_advisor(about: str | None) -> bool:
    return about is not None and about.startswith("advisor:")


def named(question: str, about: str | None) -> str:
    """Pytanie z dopisaną rzeczą z gry: do notatki i wątku dopytań, gdzie same słowa („czy warto nadać ten
    przywilej?”) nie wystarczą. Pytanie o doradców samo nazywa miejsce."""
    return question if about is None or is_advisor(about) else f"{question} [{about}]"


def sent_question(question: str, about: str | None, country: str | None) -> str:
    """To, co naprawdę idzie do badacza: pytanie modelu, a przy doradcach najpierw prośba o cały ranking.
    Najpierw, bo od początku pytania bierze się tytuł notatki: rady o trzech miejscach to trzy notatki."""
    if not is_advisor(about):
        return question
    ranking = str(canonical_question(about, country))
    if question == ranking:
        return ranking
    head = f"{ranking} Gracz pyta teraz: "
    return head + question[:max(0, MAX_SENT - len(head))].rstrip()


def canonical_question(about: str | None, country: str | None) -> str | None:
    """Ogólne pytanie o tę rzecz (rady na zapas, szukanie w pamięci) albo ``None``, gdy takiego nie ma."""
    if about is None:
        return None
    country = country or _NO_COUNTRY
    kind, _sep, name = about.partition(":")
    if kind == "advisor":
        group, types = ADVISORS[name]
        return _ADVISOR_QUESTION.format(group=group, country=country,
                                        types=", ".join(t.replace("_", " ") for t in types))
    template = _QUESTIONS.get(kind)
    return template.format(country=country) if template else None
