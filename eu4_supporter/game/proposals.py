"""What a change in the game will do, in the player's words (``TongsGameBridge.plan``).

The model only names the change. Names, prices and what gets replaced come from the last reads (``Seen``), so
the player agrees to what the game showed, not to what the model says. No calls to the game here: whatever was
not read yet is refused with the tool to call first. ``expect`` is what the change checks again before its
first click (``GameProcedures.perform``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from typing import Any

from eu4_supporter.contracts import PlannedCall
from eu4_supporter.game.country_setup import (
    CROWN_PL,
    PRIVILEGE_SHOWN,
    SLIDER_PL,
    Privilege,
    estates_at_risk,
)
from eu4_supporter.game.estates import clear_effects, estate_pl, meant_estates, unclear_estate
from eu4_supporter.game.procedures import (
    SLOTS,
    Seen,
    _Fail,
    counted,
    date_pl,
    ducats,
    fmt,
    fold,
    game_date,
    parse_number,
    parse_ratio,
)
from eu4_supporter.game.setup_specs import EDICTS, NO_EDICT
from eu4_supporter.game.state_edicts import BY_HAND_PL, EDICT_MONTHS, edict_effect, edict_pl, state_name
from eu4_supporter.game.ui_reader import clean_text

EFFECTS_PL = {"prestige": "prestiż", "mercantilism": "merkantylizm", "inflation": "inflacja", "stability": "stabilność",
              "army tradition": "tradycja armii", "navy tradition": "tradycja floty", "ducats": "złoto"}
LOANS = re.compile(r"take (\d+) five-year loans?(?: at ([\d.]+)% interest)?")

Draft = tuple[str, dict[str, Any], str, str, dict[str, str]]
"""(key, exact arguments, line_pl, spoken_pl, expect)"""


def plan(name: str, args: Mapping[str, Any], seen: Seen, country: Callable[[str], str], general_cost: float) -> PlannedCall:
    """Raises _Fail with a line for the model when the change makes no sense or was not read yet."""
    match name:
        case "game_advisor_hire":
            draft = _advisor(seen, args["slot"], args["name"])
        case "game_budget_set":
            draft = _budget(seen, args["slider"], int(args["percent"]))  # the schema lets 50.0 through
        case "game_rivals_set":
            draft = _rivals(seen, args["tags"], country)
        case "game_estate_privilege_grant":
            draft = _privilege(seen, args["estate"], args["privilege"])
        case "game_crown_land":
            draft = _crown(seen, args["action"])
        case "game_general_recruit":
            draft = _general(seen, general_cost)
        case "game_edict_set":
            draft = _edict(seen, args["state"], args["edict"])
        case _:
            raise _Fail(f"Tego nie umiem zaproponować: {name}.")
    key, exact, line, spoken, expect = draft
    line, spoken = (clean_text(t, limit=None) for t in (line, spoken))  # the game's names can carry colour codes
    return PlannedCall(tool=name, args_json=json.dumps(exact, ensure_ascii=False, sort_keys=True), key=key, line_pl=line,
                       spoken_pl=spoken, expect=(("run", seen.run or ""), *expect.items()))


def change_pl(name: str, args: Mapping[str, Any]) -> str:
    """What the change is about, to begin a sentence on how it went ("Doradca Jan Judycki: …")."""
    match name:
        case "game_advisor_hire":
            return f"Doradca {args['name']}"
        case "game_budget_set":
            return f"Suwak „{SLIDER_PL[args['slider']]}”"
        case "game_rivals_set":
            return "Rywale"
        case "game_estate_privilege_grant":
            return f"Przywilej „{args['privilege']}”"
        case "game_crown_land":
            return CROWN_PL[args["action"]].capitalize()
        case "game_general_recruit":
            return "Nowy generał"
    return f"Edykt w stanie {args['state']}"


def _unread(what_pl: str, tool: str) -> _Fail:
    return _Fail(f"Nie mam świeżego odczytu: {what_pl}. Wywołaj najpierw {tool}, a potem zaproponuj to jeszcze raz.")


def _around(value: float) -> str:
    """A price to be said aloud: "15 dukatów", "około 15 dukatów"."""
    if float(value).is_integer():
        return ducats(value)
    return f"około {round(value)} " + ("dukata" if round(value) == 1 else "dukatów")


def _advisor(seen: Seen, slot: str, name: str) -> Draft:
    kind = SLOTS[slot][2]
    if slot not in seen.advisors:
        raise _unread(f"kandydaci na doradcę {kind}", f"game_advisor_candidates (slot: {slot})")
    occupant, candidates = seen.advisors[slot]
    found = [c for c in candidates if fold(c.name) == fold(name)]
    if len(found) != 1:
        raise _Fail(f"Na liście kandydatów na doradcę {kind} nie ma jednej osoby o nazwisku „{name}”. Są: "
                    f"{', '.join(c.name for c in candidates) or 'nikt'}. Podaj pełne imię i nazwisko.")
    pick = found[0]
    if pick.price is None:
        raise _Fail(f"Gra nie pokazała, ile kosztuje {pick.name}, więc nie mogę tego zaproponować.")
    if seen.gold is not None and pick.price > seen.gold:
        raise _Fail(f"Na doradcę {pick.name} brakuje złota: kosztuje {ducats(pick.price)}, a w skarbcu jest {fmt(seen.gold)}.")
    if not pick.enabled:
        raise _Fail(f"Gra nie pozwala teraz zatrudnić doradcy {pick.name}.")
    monthly = f", potem {ducats(pick.monthly)} miesięcznie" if pick.monthly is not None else ""
    line = f"Zatrudnić doradcę {kind}: {pick.name} ({ducats(pick.price)}{monthly})"
    spoken = f"zatrudnić doradcę {pick.name} za {_around(pick.price)}"
    if occupant:
        line += f" i zwolnić: {occupant}"
        spoken += f" i zwolnić doradcę {occupant}"
    return f"advisor:{slot}", {"slot": slot, "name": pick.name}, line, spoken, {
        "occupant": occupant, "skill": pick.skill, "effect": pick.effect, "price": fmt(pick.price),
        "monthly": fmt(pick.monthly)}


def _budget(seen: Seen, key: str, percent: int) -> Draft:
    if seen.sliders is None:
        raise _unread("suwaki budżetu", "game_country_overview")
    slider = next((s for s in seen.sliders if s.key == key), None)
    if slider is None:
        raise _Fail(f"Gra nie pokazuje teraz suwaka: {SLIDER_PL[key]}.")
    now = round(slider.percent)
    if abs(now - percent) <= 1:
        raise _Fail(f"Suwak już tak stoi: {SLIDER_PL[key]} {now}%. Nie ma czego zmieniać.")
    return (f"budget:{key}", {"slider": key, "percent": percent}, f"Ustawić {SLIDER_PL[key]}: {now}% → {percent}%",
            f"ustawić {SLIDER_PL[key]} na {percent} procent", {"before": str(now)})


def _rivals(seen: Seen, tags: list[str], country: Callable[[str], str]) -> Draft:
    if seen.rivals is None:
        raise _unread("kandydaci na rywali", "game_rival_candidates")
    current, free, candidates = seen.rivals
    wanted = list(dict.fromkeys(t.upper() for t in tags if t.upper() not in current))
    if not wanted:
        raise _Fail("Te kraje już są Twoimi rywalami. Nie ma czego zmieniać.")
    if len(wanted) > free:
        raise _Fail(f"Za mało wolnych miejsc na rywali: wolne {free}, a proponujesz {len(wanted)}. "
                    "Rywala już ustawionego nie wymieniam.")
    by_tag = {c.tag: c for c in candidates}
    gone = [t for t in wanted if t not in by_tag or (by_tag[t].visible and not by_tag[t].enabled)]
    if gone:
        raise _Fail(f"Gra nie pozwala wybrać na rywala: {', '.join(gone)}. Można: {', '.join(by_tag) or 'nikogo'}.")
    names = [country(t) for t in wanted]
    who = "rywala" if len(names) == 1 else "rywali"
    return ("rivals", {"tags": wanted}, f"Ustawić {who}: {', '.join(names)} (zmiana dopiero po 5 latach)",
            f"ustawić {who}: {' i '.join(filter(None, (', '.join(names[:-1]), names[-1])))}, na co najmniej 5 lat",
            {"rivals": " ".join(sorted(current))})


def _privilege(seen: Seen, estate: str, title: str) -> Draft:
    names = meant_estates(seen.estates, estate)
    if len(names) > 1:
        raise _Fail(unclear_estate(estate, names))
    estate = names[0] if names else estate
    key = fold(estate)
    if not names or key not in seen.privileges:   # an estate read before may be gone by now
        raise _unread(f"przywileje stanu {estate}", f"game_estate_privileges (estate: {estate})")
    name, privileges, checked = seen.privileges[key]
    found = [p for p in privileges if fold(p.title) == fold(title)]
    if len(found) != 1:
        raise _Fail(f"Stan {name} nie ma na liście przywileju „{title}”. Są: {', '.join(p.title for p in privileges) or 'żadne'}. "
                    "Podaj pełną nazwę.")
    pick = found[0]
    if pick.index in checked and not pick.enabled:
        raise _Fail(f"Gra nie pozwala teraz nadać przywileju „{pick.title}”.")
    share = parse_number(pick.landshare)
    effects = "" if fold(pick.effects).startswith("has no effects") else pick.effects
    costs = [f"ziemie korony {pick.landshare}"] if share else []
    if effects:
        costs.append(f"od razu: {_effects_pl(effects)}")
    if pick.modifiers and not fold(pick.modifiers).startswith("has no further"):
        costs.append(f"na stałe: {re.sub(r': (?=[-+]?[0-9])', ' ', clear_effects(pick.modifiers))}")
    lasts = _lasts(pick)
    line = (f"Nadać przywilej „{pick.title}” stanowi {estate_pl(name)}" + (f" ({'; '.join(costs)})" if costs else "")
            + (f", {lasts}" if lasts else ""))
    aloud = [f"nadać przywilej {pick.title} stanowi {name}"]
    if share:
        aloud.append(f"korona {'straci' if share < 0 else 'zyska'} {fmt(abs(share)).replace('.', ',')} procent ziemi")
    if loans := LOANS.search(fold(effects)):
        aloud.append(f"od razu weźmiesz {counted(int(loans[1]), 'pożyczkę', 'pożyczki', 'pożyczek', 'pożyczki')} na 5 lat")
    if effects:
        aloud.append("reszta skutków jest na ekranie" if loans else "skutki natychmiastowe są na ekranie")
    if lasts:
        aloud.append(lasts.translate(str.maketrans("", "", "„”")))
    return (f"privilege:{key}:{fold(pick.title)}", {"estate": name, "privilege": pick.title}, line, ", ".join(aloud),
            {k: getattr(pick, k) for k in PRIVILEGE_SHOWN})


def _effects_pl(text: str) -> str:
    """The game's list of immediate effects in Polish, or whole in its own words when a part of it is not known: a
    condition or a cost must not get lost."""
    out = []
    for part in filter(None, re.split(r";\s*|(?<=\.)\s+", text)):
        said = fold(part).rstrip(".")
        if m := re.fullmatch(rf"(gain|lose) ([\d.]+) ({'|'.join(EFFECTS_PL)})", said):
            out.append(f"{EFFECTS_PL[m[3]]} {'+' if m[1] == 'gain' else '-'}{fmt(float(m[2])).replace('.', ',')}")
        elif m := LOANS.fullmatch(said):
            interest = f" po {fmt(float(m[2])).replace('.', ',')}% odsetek" if m[2] else ""
            out.append(f"{counted(int(m[1]), 'pożyczka', 'pożyczki', 'pożyczek', 'pożyczki')} na 5 lat{interest}")
        elif said == "the privilege will be removed automatically when repaid":
            out.append("przywilej zniknie po ich spłacie")
        else:
            return f"tekst gry: {text}"
    return ", ".join(out)


def _lasts(privilege: Privilege) -> str:
    """How long it cannot be taken back, from the game's line under the privilege."""
    text = fold(privilege.cooldown)
    if m := re.search(r"for (\d+) years?", text):
        return f"nie cofniesz go przez {counted(int(m[1]), 'rok', 'lata', 'lat', 'roku')}"
    if date := game_date(text):
        return f"nie cofniesz go do {date_pl(date)}"
    if re.search(r"(cannot|can.t) be revoked\W*$", text):
        return "nie da się go cofnąć"
    return f"gra pisze: „{privilege.cooldown}”" if text else ""


def _crown(seen: Seen, action: str) -> Draft:
    if seen.crown is None:
        raise _unread("ziemie korony", "game_country_overview")
    estates, share, actions = seen.crown
    act = next((a for a in actions if a.key == action), None)
    if act is None or not act.enabled or share is None:
        raise _Fail(f"Gra nie pozwala teraz na: {CROWN_PL[action]}.")
    expect = {"crown": share}
    rebels = ""
    if action == "seize_land":
        risky = estates_at_risk(estates)
        expect["rebels"] = "; ".join(risky)
        rebels = f", a poniżej 30 grozi bunt; tak nisko mogą spaść: {', '.join(risky)}" if risky else ""
    line, spoken = {
        "sell_titles": (f"Sprzedać tytuły (10% ziem korony za złoto, kwoty jeszcze nie znam; teraz masz {share} ziem; "
                        "następnym razem dopiero za 5 lat; nie da się tego cofnąć)",
                        "sprzedać tytuły, czyli oddać 10 procent ziem korony za złoto, kwoty jeszcze nie znam"),
        "seize_land": (f"Zabrać stanom 5% ziemi (stracą do 20 lojalności{rebels}; następnym razem dopiero za 5 lat; nie da "
                       "się tego cofnąć)",
                       "zabrać stanom 5 procent ziemi, za co stracą lojalność" + (" i mogą się zbuntować" if rebels else "")),
        "summon_diet": ("Zwołać sejmik stanów (stany dostaną 5 lojalności, ale też 5 wpływu na 20 lat; potem sam wybierzesz "
                        "propozycję; następny dopiero za 5 lat)",
                        "zwołać sejmik stanów, który na 20 lat zwiększy ich wpływ"),
    }[action]
    return f"crown:{action}", {"action": action}, line, spoken, expect


def _general(seen: Seen, cost: float) -> Draft:
    limit = parse_ratio(seen.generals[0]) if seen.generals is not None else None
    if seen.generals is None or limit is None or seen.mil is None:
        raise _unread("generałowie i punkty wojskowe", "game_country_overview")
    if limit[0] >= limit[1]:
        raise _Fail(f"Limit generałów jest pełny ({limit[0]} z {limit[1]}).")
    if seen.mil < cost:
        raise _Fail(f"Za mało punktów wojskowych na generała: masz {fmt(seen.mil)}, a kosztuje około {fmt(cost)}.")
    if not seen.generals[1]:
        raise _Fail("Gra nie pozwala teraz zwerbować generała.")
    return ("general", {}, f"Zwerbować generała (około {fmt(cost)} punktów wojskowych, masz {fmt(seen.mil)})",
            f"zwerbować generała za około {fmt(cost)} punktów wojskowych",
            {"price": fmt(cost), "generals": str(limit[0])})


def _edict(seen: Seen, state: str, edict: str) -> Draft:
    if seen.edicts_failed:  # another read would end the same way
        raise _Fail(f"Nie umiem teraz ustawić edyktu, bo nie odczytałem listy edyktów. {BY_HAND_PL}")
    if seen.states is None:
        raise _unread("edykty w stanach", "game_edicts")
    found = [r for r in seen.states if fold(r.state) == fold(state_name(state))]
    if len(found) != 1:
        raise _Fail(f"Nie masz stanu „{state}”. Twoje stany: {', '.join(r.state for r in seen.states)}.")
    row = found[0]
    wanted = "" if edict == NO_EDICT else EDICTS[edict][0]
    if fold(row.edict) == fold(wanted):
        raise _Fail(f"Stan {row.state} " + (f"ma już edykt {wanted}." if wanted else "nie ma edyktu, więc nie ma czego zdjąć."))
    if row.locked:
        raise _Fail(f"Edyktu {row.edict} w stanie {row.state} nie da się jeszcze zmienić: jest od {row.since}, a musi być "
                    f"{EDICT_MONTHS} miesięcy.")
    key, exact = f"edict:{fold(row.state)}", {"state": row.state, "edict": edict}
    if not wanted:
        return (key, exact, f"Zdjąć edykt {edict_pl(row.edict)} ze stanu {row.state} (utrzymanie stanu spadnie)",
                f"zdjąć edykt {row.edict} ze stanu {row.state}", {"before": row.edict})
    if seen.edicts is None:
        raise _unread("edykty do wyboru", f"game_edicts (state: {row.state})")
    choice = next((c for c in seen.edicts if fold(c.name) == fold(wanted)), None)
    if choice is None or not choice.enabled:
        can = ", ".join(c.name for c in seen.edicts if c.enabled) or "żadne"
        raise _Fail(f"Gra nie pozwala teraz wydać edyktu {wanted}. Do wyboru: {can}.")
    line = (f"Wydać edykt {wanted} w stanie {row.state}: {edict_effect(wanted)} (utrzymanie stanu +200%, bez zmiany przez "
            f"{EDICT_MONTHS} miesięcy)")
    spoken = f"wydać edykt {wanted} w stanie {row.state}"
    if row.edict:
        line += f", zastąpi: {row.edict}"
        spoken += f" w miejsce edyktu {row.edict}"
    spoken += ", na co najmniej rok i z dużo droższym utrzymaniem stanu"
    return key, exact, line, spoken, {"before": row.edict}
