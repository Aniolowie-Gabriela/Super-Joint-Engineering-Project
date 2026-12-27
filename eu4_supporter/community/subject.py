"""Rzecz z gry, której dotyczy pytanie (``about``), np. ``event:flavor_pol.5`` albo ``advisor:dip``.

Dosłowna pamięć pytań nie wystarcza: model za każdym razem pyta trochę inaczej, a wydarzenie jest to
samo. Dlatego odpowiedź zapisujemy także pod rzeczą, o którą chodzi, i to ją sprawdzamy najpierw.

Trzy rodzaje rzeczy mają pytanie ułożone tutaj, a nie przez model: doradcy (cała grupa władzy naraz),
kolejność idei oraz rywale i sojusznicy. Gracz widzi za każdym razem innych trzech kandydatów, więc
rada „statesman czy trader” byłaby jednorazowa. Uszeregowanie wszystkich typów pasuje do każdej trójki.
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
WITHOUT_ID = frozenset({"ideas", "rival", "ally"})
"""Jedna rzecz na kraj: „kogo na rywala”, „kogo na sojusznika”, „jakie idee i w jakiej kolejności”."""
KINDS = NEEDS_ID | WITHOUT_ID
ABOUT_PATTERN = r"^[a-z_]+(:[A-Za-z0-9_.\-]+)?$"

_QUESTIONS = {
    "ideas": "Jakie grupy idei wybrać grając jako {country} i w jakiej kolejności?",
    "rival": "Kogo wybrać na rywali grając jako {country} na start?",
    "ally": "Z kim zawrzeć sojusz grając jako {country} i kogo unikać?",
}
_ADVISOR_QUESTION = ("Których doradców {group} warto zatrudniać grając jako {country}? Uszereguj wszystkie typy od "
                     "najlepszego i powiedz dlaczego: {types}.")
_NO_COUNTRY = "przeciętny kraj"


def canonical_about(raw: object) -> str | None:
    """Jeden zapis tej samej rzeczy (``Advisor: Statesman`` -> ``advisor:dip``) albo ``None``, gdy to nie
    jest znana rzecz z gry; wtedy zostaje zwykła pamięć po treści pytania."""
    kind, _sep, name = str(raw or "").strip().lower().partition(":")
    kind = kind.strip()
    name = re.sub(r"\s+", "_", name.strip())
    if kind in WITHOUT_ID:
        return kind
    if kind not in NEEDS_ID or not name:
        return None
    if kind == "advisor":
        slot = _ADVISOR_SLOT.get(name)
        return f"advisor:{slot}" if slot else None
    return f"{kind}:{name}"


def is_event(about: str | None) -> bool:
    """O wydarzenie pyta się często samym „co wybrać?”, więc słowa pytania niczego o nim nie mówią."""
    return about is not None and about.startswith("event:")


def named(question: str, about: str | None) -> str:
    """Pytanie z dopisanym id wydarzenia: do notatki i wątku dopytań, gdzie same słowa nie wystarczą."""
    return f"{question} [{about}]" if is_event(about) else question


def canonical_question(about: str | None, country: str | None) -> str | None:
    """Pytanie do badacza ułożone przez nas albo ``None``: wtedy idzie pytanie modelu."""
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
