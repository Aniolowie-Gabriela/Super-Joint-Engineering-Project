"""Parse, explain and evaluate EU4 trigger blocks (missions, decisions, events).

The evaluator uses three-valued (Kleene) logic: True = satisfied, False = not satisfied,
None = unknown. Unknown is never reported as zero or false: a missing fact always yields
None with the reason "brak danych: <key>".

Facts schema (country scope, every key optional):

    tag, religion, religion_group, primary_culture, culture_group, government,
    technology_group, subject_type, dynasty, capital (province id)
    adm_tech, dip_tech, mil_tech, treasury, stability, prestige, legitimacy, adm_power,
        dip_power, mil_power, ...  (numbers, in the units used by the game scripts: manpower and
        max_manpower in thousands of men, army_size and navy_size in regiments and ships; every
        key of NUMERIC). A number read from a rounded display can be given as a closed range
        [low, high]: a comparison is then known only when every value of the range agrees.
    is_at_war, is_subject, is_emperor, has_regency, ai, ...  (bools; any yes/no trigger whose
        key is present as a bool is evaluated directly)
    owned_provinces, controlled_provinces, core_provinces, claimed_provinces (province ids)
    flags (country flags), modifiers (country modifiers), reforms, government_attributes,
    completed_missions, missions (active), institutions (embraced), ideas, estates,
    estate_privileges, accepted_cultures, advisors (types), disasters, personalities (ruler),
    ruler_flags, ruler_modifiers, allies, at_war_with, subjects, non_sovereign_subjects
    (subjects other than tributaries), junior_partners, previous_tags, royal_marriages,
    neighbors                                                          (lists of strings)
    overlord, senior_partner, colonial_parent: TAG
    idea_groups: {group: number of ideas taken}
    estate_influence, estate_loyalty, num_of_estate_privileges: {estate: number}
    opinions, trust: {TAG: number}      flag_days: {flag: days since it was set}
    ruler: {adm, dip, mil, age}, heir: {age}
Global facts, read from the root dict in any scope: year, month, dlc (names as in has_dlc),
global_flags, current_age, map_setup, is_random_new_world, normal_or_historical_nations,
hre_reforms, hre_religion, hre_religion_locked, enabled_religions, emperor (TAG), electors,
existing_tags, from (TAG of FROM), mission_preview_mode (default False),
provinces: {id: province facts}, countries: {TAG: country facts}, countries_complete /
provinces_complete (True when those dicts list every country / province), geography
(see geography(); can also be passed as `geo`).

Province facts: owner, controller, cores, claims, culture, culture_group, religion,
religion_group, development, base_tax, base_production, base_manpower, trade_goods, terrain,
area, region, superregion, continent, colonial_region, buildings, flags, modifiers,
discovered_by, neighbors, permanent_claims, is_capital, has_port, is_city, ...

Area, region and superregion scopes without `type = all` are evaluated as "any province";
game scripts write `type = all` whenever every province is required.

Numeric triggers: the game's own tooltips have only "at least" and "less than" forms
(localisation keys such as TOTAL_DEVELOPMENT_AT_LEAST / TOTAL_DEVELOPMENT_LESS_THAN and
STABILITY_MORE_THAN = "Stability at least"), so `key = N` means value >= N and `key < N`
means value < N. `key > N` is evaluated as strictly greater; when the value equals N exactly
the result is unknown, because the engine's handling of `>` at equality is not documented
in the game files.
"""

import bisect
import json
import re
import sqlite3
from dataclasses import dataclass, field

from build_index import TOKEN

# ---------------------------------------------------------------------------
# Generic Clausewitz parser


@dataclass
class Entry:
    key: str
    op: str | None = None          # None for a bare value inside a list block
    value: str | None = None       # scalar value; None when children is a list
    children: list | None = None   # nested entries of a block value
    line: int = 1


def parse(text):
    """Parse Clausewitz script text into a list of Entry objects (lenient about braces)."""
    offsets = [m.start() for m in re.finditer("\n", text)]
    tokens = [t for t in TOKEN.finditer(text) if t.lastgroup != "comment"]
    position = 0

    def line_of(token):
        return bisect.bisect_left(offsets, token.start()) + 1

    def word(token):
        value = token.group()
        return value[1:-1] if token.lastgroup == "quote" else value

    def read_block():
        nonlocal position
        entries = []
        while position < len(tokens):
            token = tokens[position]
            if token.group() == "}":
                position += 1
                return entries
            if token.group() == "{":
                # Anonymous block, e.g. a list of lists: keep its content as an entry.
                position += 1
                entries.append(Entry("", "=", None, read_block(), line_of(token)))
                continue
            if token.lastgroup == "op":
                position += 1
                continue
            key = word(token)
            line = line_of(token)
            position += 1
            if position < len(tokens) and tokens[position].lastgroup == "op":
                op = tokens[position].group()
                position += 1
                if position >= len(tokens):
                    entries.append(Entry(key, op, "", None, line))
                    break
                value = tokens[position]
                position += 1
                if value.group() == "{":
                    entries.append(Entry(key, op, None, read_block(), line))
                elif value.group() == "}":
                    entries.append(Entry(key, op, "", None, line))
                    return entries
                else:
                    entries.append(Entry(key, op, word(value), None, line))
            else:
                entries.append(Entry(key, None, None, None, line))
        return entries

    result = []
    while position < len(tokens):
        result.extend(read_block())
    return result


def unparse(entries, indent=0):
    """Render entries back to compact script text (used for tooltips and debugging)."""
    lines = []
    pad = "\t" * indent
    for entry in entries:
        if entry.children is not None:
            lines.append(f"{pad}{entry.key} {entry.op} {{")
            lines.extend(unparse(entry.children, indent + 1).splitlines())
            lines.append(f"{pad}}}")
        elif entry.op is None:
            lines.append(f"{pad}{entry.key}")
        else:
            lines.append(f"{pad}{entry.key} {entry.op} {quoted(entry.value)}")
    return "\n".join(lines)


def quoted(value):
    if value is None or value == "" or re.search(r'[\s{}=<>#]', value):
        return '"' + (value or "") + '"'
    return value


# ---------------------------------------------------------------------------
# Condition AST

LOGIC = {"AND": "all", "OR": "any", "NOT": "none", "NOR": "none", "NAND": "not_all"}
TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")
NUMBER = re.compile(r"^-?\d+(?:\.\d+)?$")
SCOPE_REFS = {"ROOT", "FROM", "PREV", "THIS", "FROMFROM", "PREVPREV", "PREV_PREV"}
# Single-target scope changes. Value: Polish header.
SCOPES = {
    "owner": "Dla właściciela prowincji:",
    "controller": "Dla kontrolującego prowincję:",
    "capital_scope": "Dla stolicy:",
    "ROOT": "Dla kraju głównego (ROOT):",
    "FROM": "Dla zakresu FROM:",
    "FROMFROM": "Dla zakresu FROMFROM:",
    "PREV": "Dla poprzedniego zakresu (PREV):",
    "PREVPREV": "Dla zakresu PREVPREV:",
    "THIS": "Dla bieżącego zakresu (THIS):",
    "overlord": "Dla seniora:",
    "emperor": "Dla cesarza HRE:",
    "colonial_parent": "Dla kraju macierzystego kolonii:",
    "revolution_target": "Dla celu rewolucji:",
    "crusade_target": "Dla celu krucjaty:",
    "papal_controller": "Dla kontrolującego kurię:",
    "heir": "Dla następcy:",
    "consort": "Dla małżonka władcy:",
    "ruler": "Dla władcy:",
    "sea_zone": "Dla strefy morskiej:",
}
SCOPE_KIND = {"capital_scope": "province", "sea_zone": "province"}
# Iterating scopes: any_X / all_X. Value: (grammatical gender, genitive singular, genitive plural).
ITERATED = {
    "owned_province": ("f", "posiadanej prowincji", "posiadanych prowincji"),
    "core_province": ("f", "prowincji rdzennej", "prowincji rdzennych"),
    "province": ("f", "prowincji", "prowincji"),
    "neighbor_province": ("f", "sąsiedniej prowincji", "sąsiednich prowincji"),
    "empty_neighbor_province": ("f", "pustej sąsiedniej prowincji", "pustych sąsiednich prowincji"),
    "heretic_province": ("f", "prowincji heretyckiej", "prowincji heretyckich"),
    "neighbor_country": ("m", "sąsiedniego kraju", "sąsiednich krajów"),
    "country": ("m", "kraju", "krajów"),
    "known_country": ("m", "znanego kraju", "znanych krajów"),
    "ally": ("m", "sojusznika", "sojuszników"),
    "subject_country": ("m", "poddanego", "poddanych"),
    "rival_country": ("m", "rywala", "rywali"),
    "enemy_country": ("m", "wroga", "wrogów"),
    "war_enemy_country": ("m", "wroga w wojnie", "wrogów w wojnie"),
    "elector": ("m", "elektora", "elektorów"),
    "trade_node": ("m", "węzła handlowego", "węzłów handlowych"),
    "active_trade_node": ("m", "aktywnego węzła handlowego", "aktywnych węzłów handlowych"),
    "owned_trade_node": ("m", "posiadanego węzła handlowego", "posiadanych węzłów handlowych"),
    "state": ("m", "stanu", "stanów"),
    "state_province": ("f", "prowincji stanu", "prowincji stanu"),
    "province_in_state": ("f", "prowincji w stanie", "prowincji w stanie"),
    "hired_mercenary_company": ("f", "wynajętej kompanii najemników", "wynajętych kompanii najemników"),
    "army": ("f", "armii", "armii"),
    "coalition_member": ("m", "członka koalicji", "członków koalicji"),
    "countries_including_self": ("m", "kraju (także własnego)", "krajów (także własnego)"),
    "country_active_in_node": ("m", "kraju aktywnego w węźle", "krajów aktywnych w węźle"),
    "trade_node_member_country": ("m", "kraju z węzła handlowego", "krajów z węzła handlowego"),
    "trade_node_member_province": ("f", "prowincji z węzła handlowego", "prowincji z węzła handlowego"),
    "core_country": ("m", "kraju z rdzeniem w prowincji", "krajów z rdzeniem w prowincji"),
    "privateering_country": ("m", "kraju z korsarzami w węźle", "krajów z korsarzami w węźle"),
    "great_power": ("m", "wielkiego mocarstwa", "wielkich mocarstw"),
    "other_great_power": ("m", "innego wielkiego mocarstwa", "innych wielkich mocarstw"),
    "federation_members": ("m", "członka federacji", "członków federacji"),
}
PROVINCE_LISTS = ("_area", "_region", "_superregion", "_province_group", "_continent")
# Counting triggers over provinces: key -> (Polish noun, which province ids to count)
COUNTERS = {
    "num_of_owned_provinces_with": ("posiadanych prowincji", "owned_provinces"),
    "num_of_provinces_owned_or_owned_by_non_sovereign_subjects_with":
        ("prowincji posiadanych przez kraj lub jego niesuwerennych poddanych", None),
    "num_of_states_owned_or_owned_by_non_sovereign_subjects_with":
        ("stanów posiadanych przez kraj lub jego niesuwerennych poddanych", None),
}


@dataclass
class Node:
    kind: str                     # all any none not_all scope iter area if else_if else
                                  # tooltip hidden calc count leaf
    key: str = ""
    op: str = "="
    value: str | None = None
    children: list = field(default_factory=list)
    params: dict = field(default_factory=dict)  # block leaf parameters, calc amount, tooltip key
    line: int = 1
    limit: "Node | None" = None   # condition of if / else_if


CONTINENTS = {"europe", "asia", "africa", "north_america", "south_america", "oceania"}


def is_scope_key(key):
    if key in SCOPES or key.upper() in SCOPE_REFS or TAG.match(key) or key.isdigit():
        return True
    if key in CONTINENTS:
        return True
    if key.startswith(("any_", "all_", "every_", "random_")):
        return True
    return key.endswith(PROVINCE_LISTS)


def build(entries):
    """Build a condition AST (implicit AND root) from parsed entries or script text."""
    if isinstance(entries, str):
        entries = parse(entries)
    return Node("all", "", children=[node_of(entry) for entry in entries], line=entries[0].line if entries else 1)


def node_of(entry):
    key, kids = entry.key, entry.children
    if kids is None:
        return Node("leaf", key, entry.op or "", entry.value, line=entry.line)
    upper = key.upper()
    if upper in LOGIC:
        return Node(LOGIC[upper], upper, children=[node_of(child) for child in kids], line=entry.line)
    lower = key.lower()
    if lower in ("if", "else_if", "else"):
        limit = next((child for child in kids if child.key == "limit" and child.children is not None), None)
        body = [node_of(child) for child in kids if child is not limit]
        return Node(lower, lower, children=body, line=entry.line,
                    limit=build(limit.children) if limit else None)
    if lower == "custom_trigger_tooltip":
        tooltip = next((child.value for child in kids if child.key == "tooltip" and child.children is None), None)
        body = [node_of(child) for child in kids if child.key != "tooltip"]
        return Node("tooltip", key, children=body, params={"tooltip": tooltip}, line=entry.line)
    if lower == "hidden_trigger":
        return Node("hidden", key, children=[node_of(child) for child in kids], line=entry.line)
    if lower == "calc_true_if":
        scalars = {child.key: child.value for child in kids if child.children is None}
        body = [node_of(child) for child in kids if child.key not in ("amount", "desc")]
        return Node("calc", key, children=body, params={"amount": scalars.get("amount"), "desc": scalars.get("desc")},
                    line=entry.line)
    if lower in COUNTERS:
        value = next((child for child in kids if child.key == "value" and child.children is None), None)
        body = [node_of(child) for child in kids if child is not value]
        return Node("count", key, value.op if value else "=", value.value if value else None,
                    children=body, line=entry.line)
    if is_scope_key(key):
        if key.startswith(("any_", "all_", "every_", "random_")):
            return Node("iter", key, children=[node_of(child) for child in kids], line=entry.line)
        if (key.endswith(PROVINCE_LISTS) or key in CONTINENTS) and not key.isdigit():
            mode = next((child.value for child in kids if child.key == "type" and child.children is None), None)
            body = [node_of(child) for child in kids if child.key != "type"]
            return Node("area", key, children=body, params={"type": mode}, line=entry.line)
        return Node("scope", key, children=[node_of(child) for child in kids], line=entry.line)
    params = {}
    for child in kids:
        if child.children is None:
            params[child.key] = child.value if child.op is not None else True
            if child.op not in (None, "="):
                params[f"{child.key}__op"] = child.op
        else:
            params[child.key] = unparse(child.children)
    return Node("leaf", key, "=", None, params=params, line=entry.line)


def walk(node, depth=0):
    """Yield (node, depth) for every node, including if-limits."""
    yield node, depth
    if node.limit is not None:
        yield from walk(node.limit, depth + 1)
    for child in node.children:
        yield from walk(child, depth + 1)


# ---------------------------------------------------------------------------
# Database helper

CONDITION_BLOCKS = ("trigger", "potential", "allow")


def document_text(db, symbol, families=("missions", "decisions", "events")):
    """Return [(record, full_text)] for every definition with this symbol, chunks joined in order."""
    marks = ",".join("?" * len(families))
    rows = db.execute(
        f"SELECT document_id, chunk_id, json FROM record WHERE symbol = ? AND family IN ({marks})",
        (symbol, *families),
    ).fetchall()
    documents = {}
    for document_id, chunk_id, payload in rows:
        documents.setdefault(document_id, []).append((chunk_id, payload))
    result = []
    for document_id in sorted(documents):
        chunks = sorted(documents[document_id], key=lambda item: chunk_offset(item[0]))
        records = [json.loads(payload) for _, payload in chunks]
        result.append((records[0], "\n".join(record.get("text", "") for record in records)))
    return result


def chunk_offset(chunk_id):
    tail = chunk_id.rsplit(":", 1)[-1]
    return int(tail) if tail.isdigit() else 0


def definition_blocks(text, block=CONDITION_BLOCKS):
    """Condition blocks of one definition text: direct children of the (single) definition,
    plus option-level triggers of events as 'option[N]/trigger'."""
    entries = parse(text)
    top = entries[0].children if len(entries) == 1 and entries[0].children is not None else entries
    found = {}
    options = 0
    for entry in top:
        if entry.children is None:
            continue
        if entry.key in block:
            name = entry.key if entry.key not in found else f"{entry.key}[{entry.line}]"
            found[name] = unparse(entry.children)
        elif entry.key == "option":
            options += 1
            for child in entry.children:
                if child.key in block and child.children is not None:
                    found[f"option[{options}]/{child.key}"] = unparse(child.children)
    return found


def conditions_for(db, symbol, block=CONDITION_BLOCKS):
    """Condition blocks of a mission, decision or event as {block name: script text}.

    Series-level conditions of missions (from `parent_conditions`) are returned as
    'series_potential', 'series_trigger', ... The argument `db` is a sqlite3 connection or a
    path. When several definitions share the symbol, keys of the later ones get a
    '<source_path>:' prefix.
    """
    if not isinstance(db, sqlite3.Connection):
        with sqlite3.connect(db) as connection:
            return conditions_for(connection, symbol, block)
    if isinstance(block, str):
        block = (block,)
    result = {}
    for index, (record, text) in enumerate(document_text(db, symbol)):
        prefix = "" if index == 0 else f"{record.get('source_path')}:"
        for name, body in definition_blocks(text, block).items():
            result[prefix + name] = body
        parent = record.get("parent_conditions") or ""
        if parent and record.get("family") == "missions":
            for entry in parse(parent):
                if entry.children is not None and entry.key in block:
                    result[f"{prefix}series_{entry.key}"] = unparse(entry.children)
    return result


# ---------------------------------------------------------------------------
# Polish phrase table

# Numeric triggers: `key = N` means "at least N" (see module docstring).
NUMERIC = {
    "stability": "Stabilność",
    "prestige": "Prestiż",
    "legitimacy": "Legitymizacja",
    "legitimacy_equivalent": "Legitymizacja (lub jej odpowiednik w danym ustroju)",
    "treasury": "Skarbiec (dukaty)",
    "adm_power": "Punkty administracyjne (ADM)",
    "dip_power": "Punkty dyplomatyczne (DIP)",
    "mil_power": "Punkty wojskowe (MIL)",
    "adm_tech": "Technologia administracyjna",
    "dip_tech": "Technologia dyplomatyczna",
    "mil_tech": "Technologia wojskowa",
    "total_development": "Całkowity rozwój kraju",
    "total_own_and_non_tributary_subject_development": "Rozwój kraju i jego poddanych (bez trybutariuszy)",
    "num_of_cities": "Liczba miast (skolonizowanych prowincji)",
    "army_size": "Liczebność armii (pułki)",
    "navy_size": "Liczebność floty (okręty)",
    "army_size_percentage": "Armia jako ułamek limitu sił lądowych (1 = 100%)",
    "navy_size_percentage": "Flota jako ułamek limitu sił morskich (1 = 100%)",
    "manpower": "Rezerwy siły roboczej (tys. ludzi)",
    "max_manpower": "Maksymalna siła robocza (tys. ludzi)",
    "manpower_percentage": "Siła robocza jako ułamek maksimum (1 = 100%)",
    "army_tradition": "Tradycja armii",
    "navy_tradition": "Tradycja floty",
    "army_professionalism": "Profesjonalizm armii (1 = 100%)",
    "religious_unity": "Jedność religijna (1 = 100%)",
    "crown_land_share": "Udział ziem koronnych (%)",
    "absolutism": "Absolutyzm",
    "liberty_desire": "Dążenie do niezależności",
    "hre_size": "Liczba członków Świętego Cesarstwa Rzymskiego",
    "monthly_income": "Miesięczny dochód (dukaty)",
    "monthly_adm": "Miesięczny przyrost punktów administracyjnych",
    "monthly_dip": "Miesięczny przyrost punktów dyplomatycznych",
    "monthly_mil": "Miesięczny przyrost punktów wojskowych",
    "num_of_loans": "Liczba pożyczek",
    "corruption": "Korupcja",
    "war_exhaustion": "Zmęczenie wojną",
    "inflation": "Inflacja",
    "mercantilism": "Merkantylizm",
    "num_of_ports": "Liczba portów",
    "num_of_allies": "Liczba sojuszników",
    "num_of_subjects": "Liczba poddanych",
    "num_of_vassals": "Liczba wasali",
    "num_of_colonies": "Liczba kolonii",
    "num_of_rebel_armies": "Liczba armii buntowników",
    "num_of_rebel_controlled_provinces": "Liczba prowincji kontrolowanych przez buntowników",
    "num_of_light_ship": "Liczba lekkich okrętów",
    "num_of_heavy_ship": "Liczba ciężkich okrętów",
    "num_of_galley": "Liczba galer",
    "num_of_transport": "Liczba transportowców",
    "reform_level": "Poziom reform rządu",
    "government_rank": "Ranga państwa (1 = księstwo, 2 = królestwo, 3 = cesarstwo)",
    "adm": "Zdolności administracyjne władcy",
    "dip": "Zdolności dyplomatyczne władcy",
    "mil": "Zdolności wojskowe władcy",
    "karma": "Karma",
    "devotion": "Pobożność",
    "meritocracy": "Merytokracja",
    "republican_tradition": "Tradycja republikańska",
    "horde_unity": "Jedność hordy",
    "overextension_percentage": "Przeciążenie ekspansją (1 = 100%)",
    "is_year": "Rok w grze",
    "is_month": "Miesiąc w grze",
    "heir_age": "Wiek następcy",
    "ruler_age": "Wiek władcy",
    # province scope
    "development": "Rozwój prowincji",
    "base_tax": "Bazowy podatek prowincji",
    "base_production": "Bazowa produkcja prowincji",
    "base_manpower": "Bazowa siła robocza prowincji",
    "devastation": "Spustoszenie prowincji",
    "unrest": "Niepokój w prowincji",
    "local_autonomy": "Autonomia prowincji",
    "num_of_times_improved": "Liczba ulepszeń rozwoju prowincji",
    "num_of_buildings_in_province": "Liczba budynków w prowincji",
    "province_has_center_of_trade_of_level": "Poziom ośrodka handlu w prowincji",
    "nationalism": "Separatyzm prowincji (lata)",
    "fort_level": "Poziom fortu w prowincji",
    "num_of_times_expanded_infrastructure": "Liczba rozbudów infrastruktury w prowincji",
    "num_of_generals": "Liczba generałów",
    "num_of_admirals": "Liczba admirałów",
    "num_of_cavalry": "Liczba pułków kawalerii",
    "num_of_infantry": "Liczba pułków piechoty",
    "num_of_artillery": "Liczba pułków artylerii",
    "naval_forcelimit": "Limit sił morskich",
    "land_forcelimit": "Limit sił lądowych",
    "piety": "Pobożność (piety)",
    "innovativeness": "Innowacyjność",
    "years_of_income": "Skarbiec w latach dochodu",
    "imperial_mandate": "Mandat Niebios",
    "government_reform_progress": "Postęp reform rządu",
    "splendor": "Splendor",
    "num_of_merchants": "Liczba kupców",
    "num_of_colonists": "Liczba kolonistów",
    "num_of_diplomats": "Liczba dyplomatów",
}
# Numeric triggers that read nested or global facts: key -> (container, field).
NUMERIC_FACT = {"adm": ("ruler", "adm"), "dip": ("ruler", "dip"), "mil": ("ruler", "mil"),
                "ruler_age": ("ruler", "age"), "heir_age": ("heir", "age"), "is_year": ("@root", "year"),
                "is_month": ("@root", "month"), "hre_size": ("@root", "hre_size")}

# yes/no triggers: key -> (text for yes, text for no)
BOOLEAN = {
    "always": ("Zawsze spełnione", "Nigdy niespełnione"),
    "is_at_war": ("Kraj prowadzi wojnę", "Kraj nie prowadzi wojny"),
    "is_subject": ("Kraj jest poddanym", "Kraj nie jest poddanym"),
    "ai": ("Krajem steruje AI", "Krajem nie steruje AI (gracz)"),
    "has_regency": ("Kraj ma regencję", "Kraj nie ma regencji"),
    "is_emperor": ("Kraj jest cesarzem Świętego Cesarstwa", "Kraj nie jest cesarzem Świętego Cesarstwa"),
    "is_elector": ("Kraj jest elektorem Świętego Cesarstwa", "Kraj nie jest elektorem Świętego Cesarstwa"),
    "is_part_of_hre": ("Należy do Świętego Cesarstwa", "Nie należy do Świętego Cesarstwa"),
    "is_emperor_of_china": ("Kraj jest cesarzem Chin", "Kraj nie jest cesarzem Chin"),
    "is_colonial_nation": ("Kraj jest kolonią (colonial nation)", "Kraj nie jest kolonią (colonial nation)"),
    "is_former_colonial_nation": ("Kraj jest byłą kolonią", "Kraj nie jest byłą kolonią"),
    "is_nomad": ("Kraj jest koczowniczy", "Kraj nie jest koczowniczy"),
    "is_playing_custom_nation": ("Kraj jest własnym krajem gracza (custom nation)",
                                 "Kraj nie jest własnym krajem gracza (custom nation)"),
    "is_random_new_world": ("Włączony losowy Nowy Świat", "Wyłączony losowy Nowy Świat"),
    "is_lesser_in_union": ("Kraj jest młodszym partnerem unii personalnej",
                           "Kraj nie jest młodszym partnerem unii personalnej"),
    "has_heir": ("Kraj ma następcę tronu", "Kraj nie ma następcy tronu"),
    "is_female": ("Władca jest kobietą", "Władca nie jest kobietą"),
    "is_in_deficit": ("Kraj ma deficyt budżetowy", "Kraj nie ma deficytu budżetowego"),
    "is_defender_of_faith": ("Kraj jest Obrońcą Wiary", "Kraj nie jest Obrońcą Wiary"),
    "is_great_power": ("Kraj jest wielkim mocarstwem", "Kraj nie jest wielkim mocarstwem"),
    "is_bankrupt": ("Kraj jest bankrutem", "Kraj nie jest bankrutem"),
    "is_revolutionary": ("Kraj jest rewolucyjny", "Kraj nie jest rewolucyjny"),
    "has_parliament": ("Kraj ma parlament", "Kraj nie ma parlamentu"),
    "is_free_or_tributary_trigger": ("Kraj prowadzi własną dyplomację (niepodległy lub trybutariusz)",
                                     "Kraj nie prowadzi własnej dyplomacji"),
    "normal_or_historical_nations": ("Gra z normalnym lub historycznym rozmieszczeniem krajów",
                                     "Gra bez normalnego lub historycznego rozmieszczenia krajów"),
    "was_never_end_game_tag_trigger": ("Kraj nigdy nie był krajem końcowym (np. powstałym z formowania)",
                                       "Kraj był kiedyś krajem końcowym"),
    "has_not_any_estate_disaster_active": ("Nie trwa żadna katastrofa stanów", "Trwa katastrofa stanów"),
    "has_tax_building_trigger": ("W prowincji jest budynek podatkowy", "W prowincji nie ma budynku podatkowego"),
    "has_production_building_trigger": ("W prowincji jest budynek produkcyjny",
                                        "W prowincji nie ma budynku produkcyjnego"),
    "has_trade_building_trigger": ("W prowincji jest budynek handlowy", "W prowincji nie ma budynku handlowego"),
    "has_manpower_building_trigger": ("W prowincji jest budynek siły roboczej",
                                      "W prowincji nie ma budynku siły roboczej"),
    "has_manufactory_trigger": ("W prowincji jest manufaktura", "W prowincji nie ma manufaktury"),
    "has_adm_advisor_3": ("Kraj ma doradcę administracyjnego 3. poziomu",
                          "Kraj nie ma doradcy administracyjnego 3. poziomu"),
    "has_dip_advisor_3": ("Kraj ma doradcę dyplomatycznego 3. poziomu",
                          "Kraj nie ma doradcy dyplomatycznego 3. poziomu"),
    "has_mil_advisor_3": ("Kraj ma doradcę wojskowego 3. poziomu", "Kraj nie ma doradcy wojskowego 3. poziomu"),
    "is_city": ("Prowincja jest miastem (skolonizowana)", "Prowincja nie jest miastem"),
    "has_port": ("Prowincja ma port", "Prowincja nie ma portu"),
    "is_capital": ("Prowincja jest stolicą", "Prowincja nie jest stolicą"),
    "is_state": ("Prowincja leży w stanie (state)", "Prowincja nie leży w stanie (state)"),
    "is_empty": ("Prowincja jest niezasiedlona", "Prowincja nie jest pusta"),
    "is_looted": ("Prowincja jest złupiona", "Prowincja nie jest złupiona"),
    "is_overseas": ("Prowincja leży za morzem", "Prowincja nie leży za morzem"),
    "has_siege": ("Prowincja jest oblegana", "Prowincja nie jest oblegana"),
    "exists": ("Kraj istnieje", "Kraj nie istnieje"),
    "was_player": ("Krajem grał kiedyś gracz", "Krajem nigdy nie grał gracz"),
    "hre_religion_locked": ("Religia Świętego Cesarstwa jest ustalona", "Religia Świętego Cesarstwa nie jest ustalona"),
    "in_golden_age": ("Kraj przeżywa złotą erę", "Kraj nie przeżywa złotej ery"),
    "has_fort_building_trigger": ("W prowincji jest fort", "W prowincji nie ma fortu"),
    "has_courthouse_building_trigger": ("W prowincji jest sąd (courthouse)", "W prowincji nie ma sądu (courthouse)"),
    "has_shipyard_building_trigger": ("W prowincji jest stocznia", "W prowincji nie ma stoczni"),
    "province_has_current_tech_fort_trigger": ("W prowincji jest fort najwyższego dostępnego poziomu",
                                               "W prowincji nie ma fortu najwyższego dostępnego poziomu"),
    "has_adm_advisor": ("Kraj ma doradcę administracyjnego", "Kraj nie ma doradcy administracyjnego"),
    "has_dip_advisor": ("Kraj ma doradcę dyplomatycznego", "Kraj nie ma doradcy dyplomatycznego"),
    "has_mil_advisor": ("Kraj ma doradcę wojskowego", "Kraj nie ma doradcy wojskowego"),
    "has_any_disaster": ("Trwa katastrofa", "Nie trwa żadna katastrofa"),
    "is_in_league_war": ("Kraj bierze udział w wojnie religijnej lig", "Kraj nie bierze udziału w wojnie lig"),
    "is_tribal": ("Kraj ma ustrój plemienny", "Kraj nie ma ustroju plemiennego"),
    "has_female_heir": ("Następcą jest kobieta", "Następcą nie jest kobieta"),
    "is_lacking_institutions": ("Kraj nie przyjął wszystkich dostępnych instytucji",
                                "Kraj przyjął wszystkie dostępne instytucje"),
}

# Value triggers: key -> (positive template, negative template, value kind).
# Kinds: tag, province, name (localised name), mission, dlc, raw.
VALUE = {
    "tag": ("Kraj to {v}", "Kraj to nie {v}", "tag"),
    "was_tag": ("Kraj był kiedyś krajem {v}", "Kraj nigdy nie był krajem {v}", "tag"),
    "exists": ("Kraj {v} istnieje", "Kraj {v} nie istnieje", "tag"),
    "has_dlc": ("Włączone DLC {v}", "Brak DLC {v}", "dlc"),
    "has_country_flag": ("Kraj ma flagę `{v}`", "Kraj nie ma flagi `{v}`", "raw"),
    "has_global_flag": ("Ustawiona flaga globalna `{v}`", "Brak flagi globalnej `{v}`", "raw"),
    "has_ruler_flag": ("Władca ma flagę `{v}`", "Władca nie ma flagi `{v}`", "raw"),
    "has_province_flag": ("Prowincja ma flagę `{v}`", "Prowincja nie ma flagi `{v}`", "raw"),
    "religion": ("Religia państwowa: {v}", "Religia państwowa inna niż {v}", "name"),
    "religion_group": ("Grupa religijna: {v}", "Grupa religijna inna niż {v}", "name"),
    "secondary_religion": ("Religia drugorzędna: {v}", "Religia drugorzędna inna niż {v}", "name"),
    "dominant_religion": ("Dominująca religia: {v}", "Dominująca religia inna niż {v}", "name"),
    "primary_culture": ("Kultura główna: {v}", "Kultura główna inna niż {v}", "name"),
    "culture": ("Kultura: {v}", "Kultura inna niż {v}", "name"),
    "culture_group": ("Grupa kulturowa: {v}", "Grupa kulturowa inna niż {v}", "name"),
    "accepted_culture": ("Kultura {v} jest akceptowana", "Kultura {v} nie jest akceptowana", "name"),
    "government": ("Typ ustroju: {v}", "Typ ustroju inny niż {v}", "name"),
    "technology_group": ("Grupa technologiczna: {v}", "Grupa technologiczna inna niż {v}", "name"),
    "has_reform": ("Kraj ma reformę rządu {v}", "Kraj nie ma reformy rządu {v}", "name"),
    "has_government_attribute": ("Ustrój ma właściwość `{v}`", "Ustrój nie ma właściwości `{v}`", "raw"),
    "has_estate": ("Kraj ma stan {v}", "Kraj nie ma stanu {v}", "name"),
    "has_estate_privilege": ("Kraj nadał przywilej {v}", "Kraj nie nadał przywileju {v}", "name"),
    "has_country_modifier": ("Kraj ma modyfikator {v}", "Kraj nie ma modyfikatora {v}", "name"),
    "has_province_modifier": ("Prowincja ma modyfikator {v}", "Prowincja nie ma modyfikatora {v}", "name"),
    "has_ruler_modifier": ("Władca ma modyfikator {v}", "Władca nie ma modyfikatora {v}", "name"),
    "owns": ("Kraj posiada prowincję {v}", "Kraj nie posiada prowincji {v}", "province"),
    "owns_core_province": ("Kraj posiada prowincję {v} i ma do niej rdzeń",
                           "Kraj nie posiada prowincji {v} z rdzeniem", "province"),
    "controls": ("Kraj kontroluje prowincję {v}", "Kraj nie kontroluje prowincji {v}", "province"),
    "owns_or_non_sovereign_subject_of": ("Prowincja {v} należy do kraju lub jego poddanego (poza trybutariuszami)",
                                         "Prowincja {v} nie należy do kraju ani jego poddanego (poza trybutariuszami)",
                                         "province"),
    "owned_by": ("Prowincja należy do {v}", "Prowincja nie należy do {v}", "tag"),
    "controlled_by": ("Prowincję kontroluje {v}", "Prowincji nie kontroluje {v}", "tag"),
    "country_or_non_sovereign_subject_holds": ("Prowincja należy do {v} lub jego poddanego (poza trybutariuszami)",
                                               "Prowincja nie należy do {v} ani do jego poddanego (poza trybutariuszami)",
                                               "tag"),
    "area": ("Prowincja leży w obszarze {v}", "Prowincja nie leży w obszarze {v}", "name"),
    "region": ("Prowincja leży w regionie {v}", "Prowincja nie leży w regionie {v}", "name"),
    "superregion": ("Prowincja leży w superregionie {v}", "Prowincja nie leży w superregionie {v}", "name"),
    "continent": ("Prowincja leży na kontynencie {v}", "Prowincja nie leży na kontynencie {v}", "name"),
    "colonial_region": ("Prowincja leży w regionie kolonialnym {v}",
                        "Prowincja nie leży w regionie kolonialnym {v}", "name"),
    "province_id": ("To prowincja {v}", "To nie prowincja {v}", "province"),
    "has_building": ("W prowincji jest budynek {v}", "W prowincji nie ma budynku {v}", "name"),
    "trade_goods": ("Prowincja produkuje {v}", "Prowincja nie produkuje {v}", "name"),
    "is_subject_of": ("Kraj jest poddanym {v}", "Kraj nie jest poddanym {v}", "tag"),
    "is_subject_of_type": ("Kraj jest poddanym typu {v}", "Kraj nie jest poddanym typu {v}", "name"),
    "alliance_with": ("Kraj ma sojusz z {v}", "Kraj nie ma sojuszu z {v}", "tag"),
    "war_with": ("Kraj jest w wojnie z {v}", "Kraj nie jest w wojnie z {v}", "tag"),
    "is_rival": ("Kraj jest rywalem {v}", "Kraj nie jest rywalem {v}", "tag"),
    "junior_union_with": ("Krajem rządzi władca {v} (młodszy partner unii personalnej)",
                          "Krajem nie rządzi władca {v} (brak unii personalnej z {v} jako seniorem)", "tag"),
    "senior_union_with": ("Władca kraju panuje także w {v} (starszy partner unii personalnej)",
                          "Władca kraju nie panuje w {v} (brak unii personalnej z {v} jako młodszym partnerem)", "tag"),
    "has_discovered": ("{v} odkrył tę prowincję", "{v} nie odkrył tej prowincji", "tag"),
    "is_strongest_trade_power": ("{v} jest najsilniejszą potęgą handlową w węźle",
                                 "{v} nie jest najsilniejszą potęgą handlową w węźle", "tag"),
    "mission_completed": ("Ukończono misję {v}", "Nie ukończono misji {v}", "mission"),
    "has_idea_group": ("Kraj wybrał grupę idei {v}", "Kraj nie wybrał grupy idei {v}", "name"),
    "full_idea_group": ("Kraj ukończył grupę idei {v}", "Kraj nie ukończył grupy idei {v}", "name"),
    "has_idea": ("Kraj ma ideę {v}", "Kraj nie ma idei {v}", "name"),
    "has_institution": ("Kraj przyjął instytucję {v}", "Kraj nie przyjął instytucji {v}", "name"),
    "current_age": ("Trwa epoka {v}", "Nie trwa epoka {v}", "name"),
    "map_setup": ("Ustawienie mapy: {v}", "Ustawienie mapy inne niż {v}", "raw"),
    "dynasty": ("Dynastia władcy: {v}", "Dynastia władcy inna niż {v}", "raw"),
    "ruler_has_personality": ("Władca ma cechę {v}", "Władca nie ma cechy {v}", "name"),
    "has_disaster": ("Trwa katastrofa {v}", "Nie trwa katastrofa {v}", "name"),
    "has_unlocked_cult": ("Kraj odblokował kult {v}", "Kraj nie odblokował kultu {v}", "name"),
    "has_adopted_cult": ("Kraj przyjął kult {v}", "Kraj nie przyjął kultu {v}", "name"),
    "is_religion_enabled": ("Religia {v} jest dostępna w grze", "Religia {v} nie jest dostępna w grze", "name"),
    "advisor": ("Kraj zatrudnia doradcę typu {v}", "Kraj nie zatrudnia doradcy typu {v}", "name"),
    "has_personal_deity": ("Kraj czci bóstwo {v}", "Kraj nie czci bóstwa {v}", "name"),
    "has_mission": ("Kraj ma aktywną misję {v}", "Kraj nie ma aktywnej misji {v}", "mission"),
    "capital": ("Stolicą jest prowincja {v}", "Stolicą nie jest prowincja {v}", "province"),
    "is_core": ("Kraj ma rdzeń w prowincji {v}", "Kraj nie ma rdzenia w prowincji {v}", "province"),
    "is_claim": ("Kraj ma roszczenie do prowincji {v}", "Kraj nie ma roszczenia do prowincji {v}", "province"),
    "is_permanent_claim": ("{v} ma stałe roszczenie do tej prowincji",
                           "{v} nie ma stałego roszczenia do tej prowincji", "tag"),
    "has_great_project": ("W prowincji jest wielki projekt {v}", "W prowincji nie ma wielkiego projektu {v}", "name"),
    "hre_reform_passed": ("Uchwalono reformę Świętego Cesarstwa {v}", "Nie uchwalono reformy Świętego Cesarstwa {v}",
                          "name"),
    "hre_religion": ("Religia Świętego Cesarstwa: {v}", "Religia Świętego Cesarstwa inna niż {v}", "name"),
    "empire_of_china_reform_passed": ("Uchwalono reformę Cesarstwa Chin {v}", "Nie uchwalono reformy Cesarstwa Chin {v}",
                                      "name"),
    "has_terrain": ("Teren prowincji: {v}", "Teren prowincji inny niż {v}", "name"),
    "marriage_with": ("Kraj ma małżeństwo królewskie z {v}", "Kraj nie ma małżeństwa królewskiego z {v}", "tag"),
    "is_neighbor_of": ("Kraj graniczy z {v}", "Kraj nie graniczy z {v}", "tag"),
    "overlord_of": ("Kraj jest seniorem {v}", "Kraj nie jest seniorem {v}", "tag"),
}
# Province-scope wording for keys that exist in both scopes.
PROVINCE_VALUE = {
    "religion": ("Religia prowincji: {v}", "Religia prowincji inna niż {v}", "name"),
    "religion_group": ("Grupa religijna prowincji: {v}", "Grupa religijna prowincji inna niż {v}", "name"),
    "culture": ("Kultura prowincji: {v}", "Kultura prowincji inna niż {v}", "name"),
    "culture_group": ("Grupa kulturowa prowincji: {v}", "Grupa kulturowa prowincji inna niż {v}", "name"),
    "is_core": ("{v} ma rdzeń w tej prowincji", "{v} nie ma rdzenia w tej prowincji", "tag"),
    "is_claim": ("{v} ma roszczenie do tej prowincji", "{v} nie ma roszczenia do tej prowincji", "tag"),
}

# Block triggers with parameters: key -> (positive template over params, negative template).
BLOCK = {
    "trade_share": ("{country} ma co najmniej {share}% władzy handlowej w tym węźle",
                    "{country} ma mniej niż {share}% władzy handlowej w tym węźle"),
    "has_opinion": ("Opinia o {who} co najmniej {value}", "Opinia o {who} mniejsza niż {value}"),
    "reverse_has_opinion": ("Opinia {who} o tym kraju co najmniej {value}",
                            "Opinia {who} o tym kraju mniejsza niż {value}"),
    "estate_influence": ("Wpływ stanu {estate} co najmniej {influence}",
                         "Wpływ stanu {estate} mniejszy niż {influence}"),
    "estate_loyalty": ("Lojalność stanu {estate} co najmniej {loyalty}",
                       "Lojalność stanu {estate} mniejsza niż {loyalty}"),
    "num_of_estate_privileges": ("Stan {estate} ma co najmniej {value} przywilejów",
                                 "Stan {estate} ma mniej niż {value} przywilejów"),
    "had_country_flag": ("Kraj ma flagę `{flag}` od co najmniej {days} dni",
                         "Kraj nie ma flagi `{flag}` od {days} dni"),
    "had_global_flag": ("Flaga globalna `{flag}` ustawiona od co najmniej {days} dni",
                        "Flaga globalna `{flag}` nie jest ustawiona od {days} dni"),
    "has_global_modifier_value": ("Wartość modyfikatora `{which}` co najmniej {value}",
                                  "Wartość modyfikatora `{which}` mniejsza niż {value}"),
    "check_variable": ("Zmienna `{which}` co najmniej {value}", "Zmienna `{which}` mniejsza niż {value}"),
    "trust": ("Zaufanie {who} co najmniej {value}", "Zaufanie {who} mniejsze niż {value}"),
    "has_great_project": ("W prowincji jest wielki projekt {type} na poziomie co najmniej {tier}",
                          "W prowincji nie ma wielkiego projektu {type} na poziomie {tier}"),
    "has_opinion_modifier": ("Modyfikator opinii {modifier} wobec {who}",
                             "Brak modyfikatora opinii {modifier} wobec {who}"),
    "not_in_mission_preview_mode": ("Nie jest to podgląd misji (warunek techniczny)", "Trwa podgląd misji"),
    "development_in_provinces": ("Rozwój w wybranych prowincjach co najmniej {value}",
                                 "Rozwój w wybranych prowincjach mniejszy niż {value}"),
    "army_strength": ("Siła armii względem {who} co najmniej {value}",
                      "Siła armii względem {who} mniejsza niż {value}"),
    "has_won_war_against": ("Kraj wygrał wojnę z {who}", "Kraj nie wygrał wojny z {who}"),
    "is_in_war": ("Kraj bierze udział we wskazanej wojnie", "Kraj nie bierze udziału we wskazanej wojnie"),
    "faction_influence": ("Wpływ frakcji {faction} co najmniej {influence}",
                          "Wpływ frakcji {faction} mniejszy niż {influence}"),
    "employed_advisor": ("Kraj zatrudnia wskazanego doradcę", "Kraj nie zatrudnia wskazanego doradcy"),
    "privateer_power": ("{country} ma co najmniej {share}% władzy korsarskiej w węźle",
                        "{country} ma mniej niż {share}% władzy korsarskiej w węźle"),
}
BLOCK_KINDS = {"country": "tag", "who": "tag", "estate": "name", "modifier": "name", "type": "name",
               "faction": "name"}

STATE_PL = {True: "spełniony", False: "niespełniony", None: "nieznany"}
SCOPE_NAMES = {"_area": "obszaru", "_region": "regionu", "_superregion": "superregionu",
               "_province_group": "grupy prowincji", "_continent": "kontynentu"}
REF_PL = {"ROOT": "`ROOT` (nasz kraj)", "THIS": "`THIS` (bieżący zakres)", "PREV": "`PREV` (poprzedni zakres)",
          "FROM": "`FROM`", "FROMFROM": "`FROMFROM`", "PREVPREV": "`PREVPREV`"}
FORMATTING = re.compile(r"§[A-Za-z!]|£[^£\s]*£?")


class DefaultDict(dict):
    def __missing__(self, key):
        return "?"


def label_text(labels, key):
    if not labels or key is None:
        return None
    value = labels.get(key)
    if isinstance(value, (tuple, list)):
        value = value[0] if value else None
    if not value or not str(value).strip():
        return None
    return FORMATTING.sub("", str(value)).strip()


def show(value, kind, labels):
    """Human-readable form of a trigger value, with the English game name when known."""
    if value is None:
        return "?"
    value = str(value)
    if value.upper() in REF_PL:
        return REF_PL[value.upper()]
    if kind == "dlc":
        return f"„{value}”"
    if kind == "raw":
        return value
    if kind == "province" or (kind == "tag" and value.isdigit()):
        name = label_text(labels, f"PROV{value}")
        return f"{name} ({value})" if name else f"nr {value}"
    if kind == "tag":
        name = label_text(labels, value)
        return f"{name} ({value})" if name else value
    if kind == "mission":
        name = label_text(labels, f"{value}_title") or label_text(labels, value)
        return f"„{name}” (`{value}`)" if name else f"`{value}`"
    name = label_text(labels, value)
    return f"{name} (`{value}`)" if name and name != value else f"`{value}`"


def term_description(terms, key):
    terms = terms or {}
    found = terms.get(key) or terms.get(key.lower()) or []
    entries = [item for item in found if isinstance(item, dict)]
    for item in entries:
        if item.get("description") and "trigger" in str(item.get("kind", "trigger")):
            return item["description"]
    return next((item["description"] for item in entries if item.get("description")), None)


def comparison(op, negate):
    """Polish comparison phrase for numeric triggers; `negate` is a NOT around the leaf."""
    forms = {"=": ("co najmniej", "mniej niż"), ">=": ("co najmniej", "mniej niż"),
             ">": ("więcej niż", "nie więcej niż"), "<": ("mniej niż", "co najmniej"),
             "<=": ("nie więcej niż", "więcej niż"), "==": ("dokładnie", "różna od"),
             "!=": ("różna od", "dokładnie")}
    positive, negative = forms.get(op, (op, f"nie {op}"))
    return negative if negate else positive


def leaf_text(node, scope_kind="country", labels=None, terms=None, negate=False):
    """Polish description of one leaf trigger. `negate` renders it as excluded (inside NOT)."""
    key, value, op = node.key, node.value, node.op or "="
    if node.params:
        if key in BLOCK:
            values = {name: show(item, BLOCK_KINDS.get(name, "raw"), labels)
                      for name, item in node.params.items() if not name.endswith("__op")}
            return BLOCK[key][1 if negate else 0].format_map(DefaultDict(values))
        details = ", ".join(f"{name} = {item}" for name, item in node.params.items() if not name.endswith("__op"))
        description = term_description(terms, key)
        text = f"`{key}` ({details})" + (f" – {description}" if description else "")
        return f"Nie: {text}" if negate else text
    if key in NUMERIC and value is not None and NUMBER.match(value):
        if key == "is_year":
            return f"Rok {'wcześniejszy niż' if negate else 'co najmniej'} {value}"
        return f"{NUMERIC[key]} {comparison(op, negate)} {value}"
    if value in ("yes", "no") and key in BOOLEAN:
        positive = (value == "yes") != negate
        return BOOLEAN[key][0 if positive else 1]
    spec = PROVINCE_VALUE.get(key) if scope_kind == "province" else None
    spec = spec or VALUE.get(key)
    if spec and value is not None:
        return spec[1 if negate else 0].format(v=show(value, spec[2], labels))
    description = term_description(terms, key)
    text = f"`{key}` {op} {value}"
    if description:
        text += f" – {description}"
    return f"Nie: {text}" if negate else text


def phrase_supported(key):
    """True when the curated Polish table has a phrase for this trigger key."""
    return key in NUMERIC or key in BOOLEAN or key in VALUE or key in BLOCK


# ---------------------------------------------------------------------------
# Explainer

COUNTRY_TARGETS = {"ally", "elector", "great_power", "other_great_power", "federation_members", "rival_country",
                   "subject_country", "enemy_country", "war_enemy_country", "coalition_member"}


def child_kind(node, kind):
    """Scope kind (country / province / None) after entering a scope node."""
    key = node.key
    if node.kind in ("area", "count") or key.isdigit() or key in SCOPE_KIND:
        return "province"
    if node.kind == "iter":
        target = key.split("_", 1)[1] if "_" in key else key
        if "province" in target:
            return "province"
        return "country" if "countr" in target or target in COUNTRY_TARGETS else None
    if TAG.match(key) or key in ("owner", "controller", "overlord", "emperor", "colonial_parent") or key.upper() == "ROOT":
        return "country"
    return None if key.upper() in ("FROM", "PREV", "FROMFROM", "PREVPREV") else kind


def header(node, labels):
    key = node.key
    if node.kind == "scope":
        if TAG.match(key):
            return f"Dla kraju {show(key, 'tag', labels)}:"
        if key.isdigit():
            return f"Dla prowincji {show(key, 'province', labels)}:"
        return SCOPES.get(key) or SCOPES.get(key.upper()) or f"Dla zakresu `{key}`:"
    if node.kind == "iter":
        mode, _, target = key.partition("_")
        gender, singular, plural = ITERATED.get(target, ("m", f"elementu `{target}`", f"elementów `{target}`"))
        if mode in ("all", "every"):
            return f"Dla wszystkich {plural}:"
        if mode == "random":
            return f"Dla losowego {singular}:" if gender == "m" else f"Dla losowej {singular}:"
        return f"Dla dowolnego {singular}:" if gender == "m" else f"Dla dowolnej {singular}:"
    if node.kind == "area":
        suffix = next((item for item in SCOPE_NAMES if key.endswith(item)), None)
        place = f"{SCOPE_NAMES[suffix]} " if suffix else ("kontynentu " if key in CONTINENTS else "")
        name = show(key, "name", labels)
        if (node.params.get("type") or "").lower() == "all":
            return f"Dla wszystkich prowincji {place}{name}:"
        return f"Dla co najmniej jednej prowincji {place}{name}:"
    return f"`{key}`:"


def tooltip_label(node, labels):
    key = node.params.get("tooltip")
    text = label_text(labels, key)
    if text:
        return f"Warunek „{text}” (`{key}`), sprawdzany jako:"
    return f"Warunek z opisem `{key}`, sprawdzany jako:" if key else "Warunek z własnym opisem:"


def group_title(node, labels):
    titles = {"all": "Wszystkie poniższe:", "any": "Co najmniej jeden z:", "none": "Żaden z:",
              "not_all": "Nie wszystkie z:", "hidden": "Ukryty warunek (gra go nie pokazuje):"}
    if node.kind in titles:
        return titles[node.kind]
    if node.kind == "tooltip":
        return tooltip_label(node, labels)
    if node.kind == "calc":
        note = " (zakres `all_…` liczy się osobno dla każdego elementu)" if any(
            child.kind == "iter" and child.key.startswith("all_") for child in node.children) else ""
        return f"Co najmniej {node.params.get('amount') or '?'} z poniższych{note}:"
    if node.kind == "count":
        noun = COUNTERS.get(node.key, ("prowincji", None))[0]
        return f"Co najmniej {node.value or '?'} {noun} spełniających:"
    if node.kind == "if":
        return "Jeśli:"
    if node.kind == "else_if":
        return "W przeciwnym razie, jeśli:"
    if node.kind == "else":
        return "W przeciwnym razie:"
    return header(node, labels)


def describe(node, depth, kind, labels, terms, lines, scripted, expanded):
    pad = "  " * depth + "- "
    if node.kind == "leaf":
        text = leaf_text(node, kind, labels, terms)
        body = scripted_body(node, scripted)
        if body is not None and node.key not in expanded and len(expanded) < 4:
            lines.append(f"{pad}{text} (warunek skryptowy `{node.key}`):")
            for child in body.children:
                describe(child, depth + 1, kind, labels, terms, lines, scripted, expanded | {node.key})
            return
        lines.append(pad + text)
        return
    if node.kind == "none" and len(node.children) == 1 and node.children[0].kind == "leaf":
        lines.append(pad + leaf_text(node.children[0], kind, labels, terms, negate=True))
        return
    if node.kind == "all" and len(node.children) == 1:
        describe(node.children[0], depth, kind, labels, terms, lines, scripted, expanded)
        return
    lines.append(pad + group_title(node, labels))
    if node.kind in ("if", "else_if"):
        for child in (node.limit.children if node.limit else []):
            describe(child, depth + 1, kind, labels, terms, lines, scripted, expanded)
        lines.append("  " * depth + "  to wymagane:")
    inner = child_kind(node, kind) if node.kind in ("scope", "iter", "area", "count") else kind
    for child in node.children:
        describe(child, depth + 1, inner, labels, terms, lines, scripted, expanded)


def explain(text, lang="pl", terms=None, labels=None, scripted=None, as_text=False):
    """Readable Polish explanation of a trigger block (script text or AST) as indented lines.

    `terms`: {name: [{kind, description, scopes}]} used for triggers outside the phrase table.
    `labels`: English localisation {key: text or (text, path, line)} for tags, provinces, names.
    `scripted`: {name: script text} of scripted triggers; when given, they are expanded inline.
    `as_text=True` returns one string instead of a list of lines.
    """
    if lang != "pl":
        raise ValueError("Obsługiwany jest tylko język polski (lang='pl').")
    root = text if isinstance(text, Node) else build(text)
    lines = []
    if root.kind == "all" and len(root.children) > 1:
        lines.append("Wszystkie poniższe:")
        for child in root.children:
            describe(child, 1, "country", labels, terms, lines, scripted, frozenset())
    elif root.children or root.kind != "all":
        describe(root, 0, "country", labels, terms, lines, scripted, frozenset())
    else:
        lines.append("Brak warunków (zawsze spełnione).")
    return "\n".join(lines) if as_text else lines


def scripted_body(node, scripted):
    """AST of a scripted trigger used as a leaf (`name = yes/no` or `name = { param = x }`)."""
    if not scripted or node.key not in scripted:
        return None
    source = scripted[node.key]
    if node.params:
        for name, item in node.params.items():
            source = source.replace(f"${name}$", str(item))
    elif node.value not in ("yes", "no"):
        return None
    entries = parse(source)
    if len(entries) == 1 and entries[0].key == node.key and entries[0].children is not None:
        entries = entries[0].children
    body = build(entries)
    if node.value == "no":
        return Node("all", "", children=[Node("none", "NOT", children=body.children, line=node.line)], line=node.line)
    return body


def scripted_triggers(db):
    """{name: script text} of every scripted trigger in the index (family scripted_triggers)."""
    if not isinstance(db, sqlite3.Connection):
        with sqlite3.connect(db) as connection:
            return scripted_triggers(connection)
    documents = {}
    for symbol, document_id, chunk_id, payload in db.execute(
            "SELECT symbol, document_id, chunk_id, json FROM record WHERE family = 'scripted_triggers'"):
        documents.setdefault((symbol, document_id), []).append((chunk_offset(chunk_id), json.loads(payload)["text"]))
    result = {}
    for (symbol, _), chunks in sorted(documents.items()):
        result.setdefault(symbol, "\n".join(text for _, text in sorted(chunks)))
    return result


# ---------------------------------------------------------------------------
# Evaluator (Kleene three-valued logic)

# Scripted triggers needed without a database, copied from
# common/scripted_triggers/00_scripted_triggers.txt (lines 208-217, game 1.37.5.0).
BUILTIN_SCRIPTED = {
    "is_free_or_tributary_trigger": """is_free_or_tributary_trigger = {
	custom_trigger_tooltip = {
		tooltip = is_free_or_tributary_trigger_tooltip
		OR = {
			is_subject = no
			is_subject_of_type = tributary_state
			is_subject_of_type = cultural_sphere_of_influence_subject
		}
	}
}""",
}

# Value triggers: key -> (fact name, mode). Modes: eq, in (list), tag_eq, tag_in, prov_in, prov_eq,
# root_eq, root_in (global facts read from the root dict whatever the scope).
EVAL_VALUE = {
    "tag": ("tag", "tag_eq"), "religion": ("religion", "eq"), "religion_group": ("religion_group", "eq"),
    "secondary_religion": ("secondary_religion", "eq"), "dominant_religion": ("dominant_religion", "eq"),
    "primary_culture": ("primary_culture", "eq"), "culture": ("culture", "eq"),
    "culture_group": ("culture_group", "eq"), "government": ("government", "eq"),
    "technology_group": ("technology_group", "eq"), "is_subject_of_type": ("subject_type", "eq"),
    "dynasty": ("dynasty", "eq"), "trade_goods": ("trade_goods", "eq"), "area": ("area", "eq"),
    "region": ("region", "eq"), "superregion": ("superregion", "eq"), "continent": ("continent", "eq"),
    "colonial_region": ("colonial_region", "eq"), "has_personal_deity": ("personal_deity", "eq"),
    "current_age": ("current_age", "root_eq"), "map_setup": ("map_setup", "root_eq"),
    "has_dlc": ("dlc", "root_in"), "has_global_flag": ("global_flags", "root_in"),
    "is_religion_enabled": ("enabled_religions", "root_in"),
    "has_country_flag": ("flags", "in"), "has_province_flag": ("flags", "in"), "has_ruler_flag": ("ruler_flags", "in"),
    "has_country_modifier": ("modifiers", "in"), "has_province_modifier": ("modifiers", "in"),
    "has_ruler_modifier": ("ruler_modifiers", "in"), "has_reform": ("reforms", "in"),
    "has_government_attribute": ("government_attributes", "in"), "has_estate": ("estates", "in"),
    "has_estate_privilege": ("estate_privileges", "in"), "accepted_culture": ("accepted_cultures", "in"),
    "has_idea": ("ideas", "in"), "has_institution": ("institutions", "in"),
    "mission_completed": ("completed_missions", "in"), "has_mission": ("missions", "in"),
    "has_disaster": ("disasters", "in"), "ruler_has_personality": ("personalities", "in"),
    "has_unlocked_cult": ("unlocked_cults", "in"), "has_adopted_cult": ("adopted_cults", "in"),
    "advisor": ("advisors", "in"), "has_building": ("buildings", "in"),
    "hre_reform_passed": ("hre_reforms", "root_in"), "hre_religion": ("hre_religion", "root_eq"),
    "empire_of_china_reform_passed": ("china_reforms", "root_in"), "has_terrain": ("terrain", "eq"),
    "marriage_with": ("royal_marriages", "tag_in"), "is_neighbor_of": ("neighbors", "tag_in"),
    "overlord_of": ("subjects", "tag_in"),
    "was_tag": ("previous_tags", "tag_in"), "alliance_with": ("allies", "tag_in"), "war_with": ("at_war_with", "tag_in"),
    "junior_union_with": ("senior_partner", "tag_eq"), "senior_union_with": ("junior_partners", "tag_in"),
    "has_discovered": ("discovered_by", "tag_in"), "is_permanent_claim": ("permanent_claims", "tag_in"),
    "owned_by": ("owner", "tag_eq"), "controlled_by": ("controller", "tag_eq"), "is_subject_of": ("overlord", "tag_eq"),
    "owns": ("owned_provinces", "prov_in"), "controls": ("controlled_provinces", "prov_in"),
    "capital": ("capital", "prov_eq"), "province_id": ("id", "prov_eq"),
}
# Keys whose meaning depends on the scope kind.
EVAL_PROVINCE = {"is_core": ("cores", "tag_in"), "is_claim": ("claims", "tag_in")}
EVAL_COUNTRY = {"is_core": ("core_provinces", "prov_in"), "is_claim": ("claimed_provinces", "prov_in")}
# Booleans read from the root (game setup) or the ruler rather than the current scope.
BOOLEAN_FACT = {"is_random_new_world": "@root", "normal_or_historical_nations": "@root", "is_female": "ruler",
                "hre_religion_locked": "@root"}
FULL_IDEA_GROUP = 7  # an idea group has seven ideas


@dataclass
class Ctx:
    root: dict
    scope: dict | None
    kind: str | None
    name: str
    prev: "Ctx | None" = None
    geo: dict | None = None
    scripted: dict | None = None
    labels: dict | None = None
    terms: dict | None = None
    expanded: frozenset = frozenset()

    def child(self, scope, kind, name):
        return Ctx(self.root, scope, kind, name, self, self.geo, self.scripted, self.labels, self.terms, self.expanded)


@dataclass
class Outcome:
    kind: str
    key: str
    text: str
    state: bool | None
    path: str
    children: list = field(default_factory=list)
    reason: str = ""
    negating: bool = False   # children count inverted (NOT, NOR, NAND)
    role: str = "require"    # require | context (if-limit) | inactive (branch not taken)
    negated_text: str = ""


@dataclass
class Leaf:
    path: str
    key: str
    text: str            # wording as the player must see it satisfied (negated inside NOT)
    state: bool | None   # truth value of the leaf trigger itself
    effective: bool | None  # contribution after negations: True = helps, False = blocks
    reason: str
    negated: bool
    role: str
    bucket: str | None   # niespełnione | nieznane | spełnione | None (irrelevant)


@dataclass
class Result:
    state: bool | None
    root: Outcome
    leaves: list

    @property
    def label(self):
        return STATE_PL[self.state]

    def to_dict(self):
        return {"state": self.label, "leaves": [
            {"path": leaf.path, "key": leaf.key, "text": leaf.text, "state": STATE_PL[leaf.state],
             "effective": STATE_PL[leaf.effective], "reason": leaf.reason, "bucket": leaf.bucket}
            for leaf in self.leaves]}


def k_and(states):
    states = list(states)
    if False in states:
        return False
    return None if None in states else True


def k_or(states):
    states = list(states)
    if True in states:
        return True
    return None if None in states else False


def k_not(state):
    return None if state is None else not state


def as_number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def as_range(value):
    """(low, high) of a fact given as a closed range [low, high], else None."""
    if isinstance(value, (list, tuple)) and len(value) == 2:
        low, high = as_number(value[0]), as_number(value[1])
        if low is not None and high is not None and low <= high:
            return low, high
    return None


def compare_range(low, high, op, limit):
    """Three-valued comparison of a value known to lie in [low, high]."""
    shown = f"obecnie {low:g}" if low == high else f"obecnie od {low:g} do {high:g} (wartość zaokrąglona)"
    if op in ("=", ">="):
        state = True if low >= limit else False if high < limit else None
    elif op == "<":
        state = True if high < limit else False if low >= limit else None
    elif op == "<=":
        state = True if high <= limit else False if low > limit else None
    elif op == "==":
        state = True if low == high == limit else False if not low <= limit <= high else None
    elif op == ">":
        state = True if low > limit else False if high < limit else None
    else:
        return None, f"nieobsługiwany operator {op}"
    return state, shown


def compare(actual, op, threshold):
    """Numeric trigger comparison; `=` means at least (game tooltips: AT_LEAST / LESS_THAN)."""
    span, limit = as_range(actual), as_number(threshold)
    if span is not None and limit is not None:
        return compare_range(span[0], span[1], op, limit)
    actual = as_number(actual)
    if actual is None or limit is None:
        return None, f"nieliczbowa wartość: {actual!r}"
    shown = f"obecnie {actual:g}"
    if op in ("=", ">="):
        return actual >= limit, shown
    if op == "<":
        return actual < limit, shown
    if op == "<=":
        return actual <= limit, shown
    if op == "==":
        return actual == limit, shown
    if op == ">":
        if actual == limit:
            return None, f"{shown}; nie wiadomo, czy `>` przy równości jest spełnione"
        return actual > limit, shown
    return None, f"nieobsługiwany operator {op}"


def province_facts(root, province):
    provinces = root.get("provinces") or {}
    key = int(province) if str(province).isdigit() else province
    data = provinces.get(key, provinces.get(str(key)))
    if data is None:
        return None
    return {"id": key, **data}


def country_facts(root, tag):
    if tag is None:
        return None
    if tag == root.get("tag"):
        return root
    data = (root.get("countries") or {}).get(tag)
    return None if data is None else {"tag": tag, **data}


def resolve_tag(value, ctx):
    upper = str(value).upper()
    if upper == "ROOT":
        return ctx.root.get("tag")
    if upper == "THIS":
        return (ctx.scope or {}).get("tag") if ctx.kind == "country" else (ctx.scope or {}).get("owner")
    if upper == "PREV":
        prev = ctx.prev
        if prev is None or prev.scope is None:
            return None
        return prev.scope.get("tag") if prev.kind == "country" else prev.scope.get("id")
    if upper == "FROM":
        return ctx.root.get("from")
    return value


def country_ctx(ctx, tag, name=None):
    data = country_facts(ctx.root, tag)
    return ctx.child(data, "country", name or f"countries[{tag}]")


def province_ctx(ctx, province):
    return ctx.child(province_facts(ctx.root, province), "province", f"provinces[{province}]")


def enter(key, ctx):
    """Context after a single-target scope change."""
    scope = ctx.scope
    upper = key.upper()
    if TAG.match(key):
        return country_ctx(ctx, key)
    if key.isdigit():
        return province_ctx(ctx, key)
    if upper == "ROOT":
        return ctx.child(ctx.root, "country", "ROOT")
    if upper == "THIS":
        return ctx.child(scope, ctx.kind, ctx.name)
    if upper == "PREV":
        prev = ctx.prev
        return ctx.child(prev.scope if prev else None, prev.kind if prev else None, "PREV")
    if upper == "FROM":
        return country_ctx(ctx, ctx.root.get("from"), "FROM")
    if scope is None:
        return ctx.child(None, None, ctx.name)
    if key in ("owner", "controller"):
        return country_ctx(ctx, scope.get(key), f"{key} ({ctx.name})")
    if key == "capital_scope":
        capital = scope.get("capital")
        return province_ctx(ctx, capital) if capital is not None else ctx.child(None, "province", "capital")
    if key in ("overlord", "colonial_parent"):
        return country_ctx(ctx, scope.get(key), key)
    if key == "emperor":
        return country_ctx(ctx, ctx.root.get("emperor"), "emperor")
    return ctx.child(None, None, f"zakres {key}")


def members(node, ctx):
    """(member contexts, complete) for iterating scopes, or (None, reason) when unsupported."""
    scope = ctx.scope
    if scope is None:
        return None, f"brak danych: {ctx.name}"
    if node.kind == "area":
        ids = province_set(node.key, ctx.geo)
        if ids is None:
            return None, f"brak danych: geografia {node.key}"
        return [province_ctx(ctx, item) for item in ids], True
    if node.kind == "count":
        field_name = COUNTERS[node.key][1]
        if field_name is None or field_name not in scope:
            return None, f"brak danych: {field_name or node.key}"
        return [province_ctx(ctx, item) for item in scope[field_name]], True
    target = node.key.partition("_")[2]
    lists = {"owned_province": ("owned_provinces", "province"), "core_province": ("core_provinces", "province"),
             "ally": ("allies", "country"), "subject_country": ("subjects", "country"),
             "rival_country": ("rivals", "country"), "neighbor_country": ("neighbors", "country"),
             "neighbor_province": ("neighbors", "province"), "enemy_country": ("at_war_with", "country"),
             "war_enemy_country": ("at_war_with", "country")}
    if target in lists:
        field_name, kind = lists[target]
        if field_name not in scope:
            return None, f"brak danych: {field_name}"
        make = province_ctx if kind == "province" else country_ctx
        return [make(ctx, item) for item in scope[field_name]], True
    if target == "elector":
        if "electors" not in ctx.root:
            return None, "brak danych: electors"
        return [country_ctx(ctx, item) for item in ctx.root["electors"]], True
    if target in ("country", "known_country"):
        countries = ctx.root.get("countries") or {}
        return [country_ctx(ctx, tag) for tag in countries], bool(ctx.root.get("countries_complete"))
    if target == "province":
        provinces = ctx.root.get("provinces") or {}
        return [province_ctx(ctx, item) for item in provinces], bool(ctx.root.get("provinces_complete"))
    return None, f"brak danych: {node.key} (zakres nieobsługiwany przez ewaluator)"


def province_set(key, geo):
    """Province ids of an area, region, superregion or continent from `geography()` data."""
    if not geo:
        return None
    if key in (geo.get("areas") or {}):
        return list(geo["areas"][key])
    if key in (geo.get("continents") or {}):
        return list(geo["continents"][key])
    if key in (geo.get("regions") or {}):
        ids = []
        for area in geo["regions"][key]:
            ids.extend(geo.get("areas", {}).get(area, []))
        return ids
    if key in (geo.get("superregions") or {}):
        ids = []
        for region in geo["superregions"][key]:
            ids.extend(province_set(region, geo) or [])
        return ids
    return None


def member_states(node, ctx):
    """States of the node body for every member; returns (states, missing names, complete, error)."""
    found, complete = members(node, ctx)
    if found is None:
        return [], [], False, complete
    states, missing = [], []
    for member in found:
        if member.scope is None:
            missing.append(member.name)
            states.append(None)
        else:
            states.append(k_and(item.state for item in eval_list(node.children, member, "")))
    return states, missing, complete, ""


def short_list(items, limit=5):
    items = [str(item) for item in items]
    return ", ".join(items[:limit]) + (f" i {len(items) - limit} innych" if len(items) > limit else "")


def body_text(node, ctx):
    lines = []
    for child in node.children:
        describe(child, 0, child_kind(node, ctx.kind), ctx.labels, ctx.terms, lines, None, frozenset())
    return "; ".join(line.strip().lstrip("- ") for line in lines)


def eval_quantified(node, ctx, path):
    """any_/all_ scopes, area scopes and counting triggers as one synthetic leaf."""
    text = f"{group_title(node, ctx.labels)} {body_text(node, ctx)}"
    states, missing, complete, error = member_states(node, ctx)
    if error:
        return Outcome(node.kind, node.key, text, None, path, reason=error, negated_text=f"Nie: {text}")
    true_count, unknown = states.count(True), states.count(None)
    detail = f"spełnia {true_count} z {len(states)}" + (f"; brak danych: {short_list(missing)}" if missing else "")
    if node.kind == "count":
        state, reason = count_state(true_count, true_count + unknown + (0 if complete else 1), node.op, node.value)
        return Outcome(node.kind, node.key, text, state, path, reason=detail, negated_text=f"Nie: {text}")
    every = node.key.startswith(("all_", "every_")) or (
        node.kind == "area" and (node.params.get("type") or "").lower() == "all")
    if every:
        state = False if False in states else (True if complete and None not in states else None)
    else:
        state = True if True in states else (False if complete and None not in states else None)
    if not complete and state is None:
        detail += "; lista elementów niepełna"
    return Outcome(node.kind, node.key, text, state, path, reason=detail, negated_text=f"Nie: {text}")


def count_state(low, high, op, value):
    """Three-valued `at least N` over a count known to lie in [low, high]."""
    needed = as_number(value)
    if needed is None:
        return None, "brak progu"
    if op in ("<",):
        return (True if high < needed else False if low >= needed else None), ""
    return (True if low >= needed else False if high < needed else None), ""


def eval_calc(node, ctx, path):
    outcomes, low, high = [], 0, 0
    for index, child in enumerate(node.children):
        child_path = f"{path}/{child.key or child.kind}[{index + 1}]"
        if child.kind == "iter" and child.key.startswith("all_"):
            states, missing, complete, error = member_states(child, ctx)
            outcome = eval_quantified(child, ctx, child_path)
            if error:
                outcome.reason, part_low, part_high = error, 0, 10 ** 6
            else:
                part_low = states.count(True)
                part_high = part_low + states.count(None) + (0 if complete else 10 ** 6)
                outcome.state = True if part_low and part_low == part_high else (
                    False if part_high == 0 else None)
                outcome.reason = f"liczone elementy: {part_low}" + (
                    "" if part_low == part_high else f" do {part_high if part_high < 10 ** 6 else '?'}")
            low, high = low + part_low, high + part_high
            outcomes.append(outcome)
            continue
        outcome = eval_list([child], ctx, path)[0]
        outcome.path = child_path
        low += outcome.state is True
        high += outcome.state is not False
        outcomes.append(outcome)
    amount = node.params.get("amount")
    state, _ = count_state(low, high, "=", amount)
    shown_high = high if high < 10 ** 6 else "?"
    reason = f"spełnionych {low}" + ("" if low == high else f" do {shown_high}") + f", wymagane {amount}"
    return Outcome("calc", node.key, group_title(node, ctx.labels), state, path, outcomes, reason)


def eval_chain(chain, ctx, path):
    """if / else_if / else: the first branch whose limit holds; no branch -> satisfied."""
    branches, children = [], []
    for index, node in enumerate(chain):
        limit = None
        if node.kind != "else" and node.limit is not None:
            limit = Outcome("all", "limit", "Warunek wariantu", None, f"{path}/{node.kind}[{index + 1}]/limit",
                            eval_list(node.limit.children, ctx, f"{path}/{node.kind}[{index + 1}]/limit"),
                            role="context")
            limit.state = k_and(item.state for item in limit.children)
        body_path = f"{path}/{node.kind}[{index + 1}]"
        body = Outcome("all", node.kind, group_title(node, ctx.labels), None, body_path,
                       eval_list(node.children, ctx, body_path))
        body.state = k_and(item.state for item in body.children)
        branches.append((limit.state if limit else True, body))
        if limit:
            children.append(limit)
        children.append(body)
    state = True
    for limit_state, body in reversed(branches):
        if limit_state is True:
            state = body.state
        elif limit_state is None:
            state = body.state if body.state == state else None
    open_branch = True
    for limit_state, body in branches:
        if not open_branch or limit_state is False:
            body.role = "inactive"
        elif limit_state is True:
            open_branch = False
    return Outcome("if", "if", "Warunek zależny od wariantu", state, path, children)


def eval_leaf(node, ctx, path):
    text = leaf_text(node, ctx.kind or "country", ctx.labels, ctx.terms)
    negated = leaf_text(node, ctx.kind or "country", ctx.labels, ctx.terms, negate=True)
    if ctx.scope is None:
        return Outcome("leaf", node.key, text, None, path, reason=f"brak danych: {ctx.name}", negated_text=negated)
    outcome = leaf_value(node, ctx, path)
    if isinstance(outcome, Outcome):
        outcome.path, outcome.text, outcome.negated_text = path, text, negated
        return outcome
    state, reason = outcome
    return Outcome("leaf", node.key, text, state, path, reason=reason, negated_text=negated)


def leaf_value(node, ctx, path=""):
    """(state, reason) of a leaf, or an Outcome with children for an expanded scripted trigger."""
    key, value, scope, root = node.key, node.value, ctx.scope, ctx.root
    special = SPECIAL.get(key)
    if special is not None:
        result = special(node, ctx)
        if result is not NotImplemented:
            return result
    if key in NUMERIC and not node.params and value is not None and NUMBER.match(value):
        container, name = NUMERIC_FACT.get(key, (None, key))
        source = root if container == "@root" else (scope.get(container) or {}) if container else scope
        if name not in source:
            return None, f"brak danych: {container + '.' if container and container != '@root' else ''}{name}"
        return compare(source[name], node.op or "=", value)
    if value in ("yes", "no") and not node.params:
        container = BOOLEAN_FACT.get(key)
        source = root if container == "@root" else (scope.get(container) or {}) if container else scope
        if isinstance(source.get(key), bool):
            return source[key] == (value == "yes"), f"obecnie `{key}` = {'yes' if source[key] else 'no'}"
    spec = (EVAL_PROVINCE if ctx.kind == "province" else EVAL_COUNTRY).get(key) or EVAL_VALUE.get(key)
    if spec and value is not None and not node.params:
        return value_state(spec, value, ctx)
    if not node.params and key in scope and value is not None:
        return direct_state(scope[key], value)
    scripted = dict(BUILTIN_SCRIPTED, **(ctx.scripted or {}))
    body = scripted_body(node, scripted) if key not in ctx.expanded and len(ctx.expanded) < 4 else None
    if body is not None:
        inner = Ctx(ctx.root, ctx.scope, ctx.kind, ctx.name, ctx.prev, ctx.geo, ctx.scripted, ctx.labels, ctx.terms,
                    ctx.expanded | {key})
        children = eval_list(body.children, inner, path)
        return Outcome("scripted", key, "", k_and(item.state for item in children), "", children,
                       reason=f"warunek skryptowy `{key}`")
    if key in BOOLEAN or key in VALUE or key in NUMERIC or key in BLOCK:
        return None, f"brak danych: {key}"
    return None, f"brak danych: {key} (warunek nieobsługiwany przez ewaluator)"


def value_state(spec, value, ctx):
    name, mode = spec
    source = ctx.root if mode.startswith("root_") else ctx.scope
    if name not in source:
        return None, f"brak danych: {name}"
    actual = source[name]
    if mode in ("tag_eq", "tag_in"):
        target = resolve_tag(value, ctx)
        if target is None:
            return None, f"brak danych: {value}"
        if mode == "tag_eq":
            return actual == target, f"obecnie {actual if actual is not None else 'brak'}"
        return target in (actual or []), ""
    if mode in ("prov_in", "prov_eq"):
        if not str(value).isdigit():
            return None, f"brak danych: {value}"
        number = int(value)
        if mode == "prov_eq":
            return str(actual) == str(number), f"obecnie {actual}"
        return number in {int(item) for item in actual or [] if str(item).isdigit()}, ""
    if mode in ("in", "root_in"):
        return value in (actual or []), ""
    if str(value).upper() in SCOPE_REFS:
        # `religion = ROOT`: same value as in the referenced scope.
        other = enter(str(value).upper(), ctx)
        if other.scope is None:
            return None, f"brak danych: {value}"
        other_name = "primary_culture" if name == "culture" and other.kind == "country" else name
        if other_name not in other.scope:
            return None, f"brak danych: {value}.{other_name}"
        return str(actual) == str(other.scope[other_name]), f"obecnie {actual}, {value}: {other.scope[other_name]}"
    return str(actual) == str(value), f"obecnie {actual}"


def direct_state(actual, value):
    """A fact named like the trigger: bool against yes/no, list membership or equality."""
    if isinstance(actual, bool) and value in ("yes", "no"):
        return actual == (value == "yes"), f"obecnie {'yes' if actual else 'no'}"
    if isinstance(actual, (list, tuple, set)):
        return value in actual, ""
    if isinstance(actual, (int, float)) or actual is None:
        return None, "brak danych: znaczenie porównania"
    return str(actual) == str(value), f"obecnie {actual}"


def special_exists(node, ctx):
    value = node.value
    if value in ("yes", "no"):
        exists = ctx.scope.get("exists", True if ctx.scope is ctx.root else None)
        if exists is None:
            return None, f"brak danych: exists ({ctx.name})"
        return exists == (value == "yes"), ""
    tag = resolve_tag(value, ctx)
    if tag == ctx.root.get("tag"):
        return True, ""
    if "existing_tags" in ctx.root:
        return tag in ctx.root["existing_tags"], ""
    data = country_facts(ctx.root, tag)
    if data is not None and "exists" in data:
        return bool(data["exists"]), ""
    return None, f"brak danych: existing_tags ({tag})"


def special_always(node, ctx):
    if node.value in ("yes", "no"):
        return node.value == "yes", ""
    return NotImplemented


def special_idea_group(node, ctx):
    groups = ctx.scope.get("idea_groups")
    if groups is None:
        return None, "brak danych: idea_groups"
    if node.key == "has_idea_group":
        return node.value in groups, ""
    taken = groups.get(node.value, 0)
    return taken >= FULL_IDEA_GROUP, f"obecnie {taken} z {FULL_IDEA_GROUP} idei"


def special_owns_core(node, ctx):
    if not str(node.value).isdigit():
        return NotImplemented
    owned = value_state(("owned_provinces", "prov_in"), node.value, ctx)
    cored = value_state(("core_provinces", "prov_in"), node.value, ctx)
    reasons = "; ".join(reason for _, reason in (owned, cored) if reason)
    return k_and([owned[0], cored[0]]), reasons


def holds(owner, target, ctx):
    """Is `owner` the country `target` or its non-sovereign subject?"""
    if owner is None or target is None:
        return None, "brak danych: właściciel"
    if owner == target:
        return True, f"właściciel {owner}"
    data = country_facts(ctx.root, target) or {}
    subjects = data.get("non_sovereign_subjects")
    if subjects is None and data.get("subjects") == []:
        subjects = []
    if subjects is None:
        return None, f"brak danych: non_sovereign_subjects ({target}); właściciel {owner}"
    return owner in subjects, f"właściciel {owner}"


def special_holds(node, ctx):
    if "owner" not in ctx.scope:
        return None, "brak danych: owner"
    return holds(ctx.scope["owner"], resolve_tag(node.value, ctx), ctx)


def special_owns_or_subject(node, ctx):
    if not str(node.value).isdigit():
        return NotImplemented
    owned, _ = value_state(("owned_provinces", "prov_in"), node.value, ctx)
    if owned:
        return True, ""
    province = province_facts(ctx.root, node.value)
    if province is None or "owner" not in province:
        return None, f"brak danych: provinces[{node.value}].owner"
    return holds(province["owner"], ctx.scope.get("tag"), ctx)


def special_preview(node, ctx):
    # The scripted trigger fails only while the mission preview variable is set
    # (common/scripted_triggers/02_scripted_triggers_preview_missions.txt); a running campaign
    # is not in preview mode unless the facts say so.
    preview = ctx.root.get("mission_preview_mode", False)
    return not preview, "poza podglądem misji" if not preview else "trwa podgląd misji"


def special_mapping(container, value_key, param):
    def evaluate(node, ctx):
        if not node.params:
            return NotImplemented
        values = ctx.scope.get(container)
        name = node.params.get(param)
        if param in ("who", "country"):
            name = resolve_tag(name, ctx)
        if values is None or name not in values:
            return None, f"brak danych: {container}[{name}]"
        threshold = node.params.get(value_key)
        return compare(values[name], node.params.get(f"{value_key}__op", "="), threshold)
    return evaluate


def special_had_flag(node, ctx):
    if not node.params:
        return NotImplemented
    flag = node.params.get("flag")
    flags = ctx.scope.get("flags")
    if flags is not None and flag not in flags:
        return False, "flaga nieustawiona"
    days = (ctx.scope.get("flag_days") or {}).get(flag)
    if days is None:
        return None, f"brak danych: flag_days[{flag}]"
    return compare(days, "=", node.params.get("days"))


SPECIAL = {
    "exists": special_exists,
    "always": special_always,
    "has_idea_group": special_idea_group,
    "full_idea_group": special_idea_group,
    "owns_core_province": special_owns_core,
    "country_or_non_sovereign_subject_holds": special_holds,
    "owns_or_non_sovereign_subject_of": special_owns_or_subject,
    "not_in_mission_preview_mode": special_preview,
    "estate_influence": special_mapping("estate_influence", "influence", "estate"),
    "estate_loyalty": special_mapping("estate_loyalty", "loyalty", "estate"),
    "has_opinion": special_mapping("opinions", "value", "who"),
    "trust": special_mapping("trust", "value", "who"),
    "num_of_estate_privileges": special_mapping("num_of_estate_privileges", "value", "estate"),
    "had_country_flag": special_had_flag,
}


def eval_list(nodes, ctx, path):
    outcomes, index, seen = [], 0, {}
    while index < len(nodes):
        node = nodes[index]
        name = node.key or node.kind
        seen[name] = seen.get(name, 0) + 1
        segment = f"{path}/{name}" + (f"[{seen[name]}]" if seen[name] > 1 else "")
        if node.kind in ("if", "else_if", "else"):
            chain = [node]
            index += 1
            while index < len(nodes) and nodes[index].kind in ("else_if", "else"):
                chain.append(nodes[index])
                index += 1
            outcomes.append(eval_chain(chain, ctx, segment))
            continue
        outcomes.append(eval_node(node, ctx, segment))
        index += 1
    return outcomes


def eval_node(node, ctx, path):
    if node.kind == "leaf":
        return eval_leaf(node, ctx, path)
    if node.kind in ("iter", "area", "count"):
        return eval_quantified(node, ctx, path)
    if node.kind == "calc":
        return eval_calc(node, ctx, path)
    if node.kind == "scope":
        inner = enter(node.key, ctx)
        children = eval_list(node.children, inner, path)
        reason = f"brak danych: {inner.name}" if inner.scope is None else ""
        return Outcome("scope", node.key, header(node, ctx.labels), k_and(item.state for item in children), path,
                       children, reason)
    children = eval_list(node.children, ctx, path)
    states = [item.state for item in children]
    if node.kind == "any":
        state = k_or(states)
    elif node.kind == "none":
        state = k_not(k_or(states))
    elif node.kind == "not_all":
        state = k_not(k_and(states))
    else:
        state = k_and(states)
    text = tooltip_label(node, ctx.labels) if node.kind == "tooltip" else group_title(node, ctx.labels)
    return Outcome(node.kind, node.key, text, state, path, children,
                   negating=node.kind in ("none", "not_all"))


def flatten(outcome, parity=False, settled=False, role="require", flip=False, leaves=None, prefix=""):
    """Flat leaf list. A leaf blocks when its contribution is False and no ancestor already holds.
    Leaves inside a scope change get the scope header as a prefix ("Dla stolicy: ...")."""
    leaves = [] if leaves is None else leaves
    contribution = k_not(outcome.state) if flip else outcome.state
    parity = parity != flip
    role = outcome.role if outcome.role != "require" else role
    reason = outcome.reason
    if outcome.kind == "scripted":
        # One line per scripted trigger; its expansion only explains the reason.
        inner = flatten(Outcome("all", "", "", outcome.state, outcome.path, outcome.children))
        wanted = "niespełnione" if outcome.state is False else "nieznane" if outcome.state is None else None
        details = [leaf.reason if wanted == "nieznane" else leaf.text for leaf in inner
                   if wanted and leaf.bucket == wanted]
        details = list(dict.fromkeys(item for item in details if item))
        reason = f"warunek skryptowy `{outcome.key}`" + (f"; {short_list(details, 3)}" if details else "")
    if not outcome.children or outcome.kind == "scripted":
        effective = k_not(outcome.state) if parity else outcome.state
        if role == "inactive":
            bucket = None
        elif effective is True:
            bucket = "spełnione"
        elif settled:
            bucket = None
        elif effective is False:
            bucket = None if role == "context" else "niespełnione"
        else:
            bucket = "nieznane"
        text = (outcome.negated_text or f"Nie: {outcome.text}") if parity else outcome.text
        text = f"{prefix} {text}" if prefix else text
        leaves.append(Leaf(outcome.path, outcome.key, text, outcome.state, effective, reason, parity, role, bucket))
        return leaves
    below = settled or contribution is True
    if outcome.kind == "scope":
        prefix = f"{prefix} {outcome.text}" if prefix else outcome.text
    for child in outcome.children:
        flatten(child, parity, below, role, outcome.negating, leaves, prefix)
    return leaves


def evaluate(ast_or_text, facts, geo=None, scripted=None, labels=None, terms=None):
    """Evaluate a trigger block against country facts (schema in the module docstring)."""
    root = ast_or_text if isinstance(ast_or_text, Node) else build(ast_or_text)
    facts = facts or {}
    ctx = Ctx(facts, facts, "country", "kraj", None, geo or facts.get("geography"), scripted, labels, terms)
    outcome = eval_node(root, ctx, "")
    outcome.path = "/"
    return Result(outcome.state, outcome, flatten(outcome))


def summary_pl(result, show_satisfied=True):
    """Polish summary: what blocks first, then what is unknown, then what is satisfied."""
    lines = [f"Wynik: {STATE_PL[result.state]}."]
    titles = (("niespełnione", "Niespełnione"), ("nieznane", "Nieznane (brak danych, nie oznacza niespełnienia)"),
              ("spełnione", "Spełnione"))
    for bucket, title in titles:
        if bucket == "spełnione" and not show_satisfied:
            continue
        items = [leaf for leaf in result.leaves if leaf.bucket == bucket]
        if not items:
            continue
        lines.append(f"{title} ({len(items)}):")
        for leaf in items:
            note = " (warunek wyboru wariantu)" if leaf.role == "context" else ""
            lines.append(f"- {leaf.text}{note}" + (f" – {leaf.reason}" if leaf.reason else ""))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Geography and convenience


def geography(db):
    """Province sets from map records: {"areas": {area: [ids]}, "regions": {region: [areas]},
    "superregions": {name: [regions]}, "continents": {name: [ids]}}."""
    if not isinstance(db, sqlite3.Connection):
        with sqlite3.connect(db) as connection:
            return geography(connection)
    files = {"map/area.txt": "areas", "map/region.txt": "regions", "map/superregion.txt": "superregions",
             "map/continent.txt": "continents"}
    chunks = {}
    for chunk_id, document_id, payload in db.execute(
            "SELECT chunk_id, document_id, json FROM record WHERE family = 'map'"):
        record = json.loads(payload)
        if record.get("source_path") in files:
            chunks.setdefault((record["source_path"], document_id), []).append((chunk_offset(chunk_id), record["text"]))
    result = {name: {} for name in files.values()}
    for (path, _), parts in chunks.items():
        text = "\n".join(text for _, text in sorted(parts))
        for entry in parse(text):
            if entry.children is None:
                continue
            if path == "map/region.txt":
                areas = next((child.children for child in entry.children if child.key == "areas" and child.children), [])
                result["regions"][entry.key] = [child.key for child in areas if child.op is None]
                continue
            values = [child.key for child in entry.children if child.op is None]
            if path == "map/superregion.txt":
                result["superregions"][entry.key] = values
            else:
                target = result[files[path]]
                target[entry.key] = target.get(entry.key, []) + [int(item) for item in values if item.isdigit()]
    return result


BLOCK_TITLES = {"trigger": "Warunki ukończenia (trigger)", "potential": "Kiedy jest widoczne (potential)",
                "allow": "Warunki wykonania (allow)", "series_potential": "Kiedy seria misji jest dostępna",
                "series_trigger": "Warunek serii misji", "provinces_to_highlight": "Podświetlane prowincje"}


def why_not(db, symbol, facts, labels=None, geo=None, scripted=None, terms=None):
    """Polish report for every condition block of a mission, decision or event."""
    blocks = conditions_for(db, symbol)
    if not blocks:
        return f"Nie znaleziono warunków dla `{symbol}`."
    parts = []
    for name, body in blocks.items():
        result = evaluate(body, facts, geo=geo, scripted=scripted, labels=labels, terms=terms)
        title = BLOCK_TITLES.get(name.split("/")[-1].split(":")[-1], name)
        parts.append(f"## {title}\n{summary_pl(result)}")
    return "\n\n".join(parts)


def evaluator_supported(key):
    """True when the evaluator has defined semantics for this trigger key (given the facts)."""
    return (key in SPECIAL or key in NUMERIC or key in BOOLEAN or key in EVAL_VALUE or key in EVAL_PROVINCE
            or key in BUILTIN_SCRIPTED)
