"""Reverse index from a modifier key to every definition that grants it (post-build extension).

The module reads game_script records already stored in the index, rebuilds each definition from its
chunks, finds modifier assignments in modifier-bearing blocks and writes:

    modifier_source  one row per (modifier, record, part) with the value and short conditions
    modifier_label   display name, Polish names and value format of each modifier key
    modifier_sources family of derived cards, one card (split into sections) per modifier

The vocabulary of modifier keys is the union of MODIFIER_<KEY> localisation keys (when the game folder is
known), numeric keys of pure modifier definitions (event_modifiers, static_modifiers, idea entries) and
`script_term` rows with kind = 'modifier' when another extension built that table.
"""

import bisect
import json
import os
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

import build_index
from interpret import PERCENTAGES, POINTS


FAMILY = "modifier_sources"
SOURCE_TYPE = "derived_index"
MAX_CHARS = build_index.MAX_CHARS
SOURCE_FAMILIES = (
    "ideas", "policies", "government_reforms", "event_modifiers", "static_modifiers", "estate_privileges",
    "buildings", "technologies", "ages", "great_projects", "ruler_personalities", "leader_personalities",
    "advisortypes", "triggered_modifiers", "province_triggered_modifiers", "subject_types",
    "subject_type_upgrades", "holy_orders", "church_aspects", "fetishist_cults", "personal_deities", "factions",
    "decrees", "state_edicts", "naval_doctrines", "professionalism", "trade_companies",
    "tradecompany_investments", "centers_of_trade", "institutions", "religions", "governments",
    "government_mechanics", "estates", "estate_crown_land", "parliament_issues", "mercenary_companies",
    "natives", "custom_ideas", "flagship_modifications", "golden_bulls", "isolationism", "hegemons",
    "imperial_reforms", "religious_reforms", "fervor", "defender_of_faith", "timed_modifiers",
    "trading_policies", "government_ranks", "revolution", "tradegoods", "disasters",
)
# Definitions whose direct numeric keys are all modifiers: they teach the vocabulary.
PURE_FAMILIES = {"event_modifiers", "static_modifiers", "ideas"}
FAMILY_LABELS = {
    "ideas": "idee", "policies": "polityki", "government_reforms": "reformy rządu",
    "event_modifiers": "modyfikatory nadawane przez wydarzenia, misje i decyzje",
    "static_modifiers": "modyfikatory statyczne (stałe mechaniki gry)", "estate_privileges": "przywileje stanów",
    "buildings": "budynki", "technologies": "technologie", "ages": "zdolności er",
    "great_projects": "wielkie projekty (monumenty)", "ruler_personalities": "cechy władcy",
    "leader_personalities": "cechy dowódców", "advisortypes": "doradcy",
    "triggered_modifiers": "modyfikatory warunkowe kraju",
    "province_triggered_modifiers": "modyfikatory warunkowe prowincji", "subject_types": "typy poddanych",
    "subject_type_upgrades": "ulepszenia poddanych", "holy_orders": "zakony", "church_aspects": "aspekty kościoła",
    "fetishist_cults": "kulty fetyszystyczne", "personal_deities": "bóstwa osobiste", "factions": "frakcje",
    "decrees": "dekrety", "state_edicts": "edykty stanowe", "naval_doctrines": "doktryny morskie",
    "professionalism": "profesjonalizm armii", "trade_companies": "kompanie handlowe",
    "tradecompany_investments": "inwestycje kompanii handlowych", "centers_of_trade": "centra handlu",
    "institutions": "instytucje", "religions": "religie", "governments": "rządy",
    "government_mechanics": "mechaniki rządów", "estates": "stany", "estate_crown_land": "ziemia korony",
    "parliament_issues": "sprawy parlamentu", "mercenary_companies": "kompanie najemników", "natives": "tubylcy",
    "custom_ideas": "idee własne (projektant narodu)", "flagship_modifications": "modyfikacje okrętu flagowego",
    "golden_bulls": "złote bulle", "isolationism": "izolacjonizm", "hegemons": "hegemonie",
    "imperial_reforms": "reformy cesarskie", "religious_reforms": "reformy religijne", "fervor": "zapał",
    "defender_of_faith": "obrońca wiary", "timed_modifiers": "modyfikatory czasowe",
    "trading_policies": "polityki handlowe", "government_ranks": "rangi rządu", "revolution": "rewolucja",
    "tradegoods": "towary handlowe", "disasters": "katastrofy",
}
CONDITION_KEYS = build_index.PARENT_SCOPES | {
    "limit", "can_select", "is_valid", "can_revoke", "can_upgrade_trigger", "build_trigger", "keep_trigger",
    "can_use_modifiers_trigger", "nation_designer_trigger", "ruler_allow", "can_pick", "can_start",
    "can_maintain", "can_upgrade", "can_buy_idea",
}
SKIP_KEYS = CONDITION_KEYS | {
    "OR", "AND", "NOT", "NOR", "NAND", "if", "else_if", "else", "hidden_effect", "custom_trigger_tooltip",
    "custom_tooltip", "effect", "removed_effect", "immediate", "option", "chance", "ai", "weight", "color",
    "sprites", "names", "provinces", "custom_name", "custom_attributes", "government_abilities",
    "calc_true_if", "expects_institution", "embracement_speed", "privileges", "agendas", "factors",
    "picture", "icon", "time", "cost_to_upgrade", "upgrade_time", "interactions", "mechanics",
    "allowed_conversion", "heretic", "exclusive_reforms", "reform_levels", "notify_trigger", "ai_priority",
    "target_province_weights", "influence_modifier", "loyalty_modifier", "estate_action", "manufactory",
    "bonus_manufactory", "papal_actions", "concessions",
}
# Numeric keys that appear inside modifier blocks but are parameters, never modifiers.
STOP = {"factor", "add", "value", "weight", "duration", "months", "years", "days", "cost", "level",
        "max_level", "default", "category", "influence", "loyalty", "land_share", "cooldown_years", "base",
        "max", "min", "id", "type", "trade_power", "power", "year", "tier", "religion", "secondary_religion",
        "hidden", "picture", "allow_multiple_instances"}
FORMAT_LABELS = {"%": "ułamek pokazywany w grze jako procent (0.05 = +5%)",
                 "pkt": "wartość płaska (punkty, liczba lub roczny przyrost)"}
# Well-known Polish equivalents. Format: '%' shown as percent in game, 'pkt' flat value, None unsure.
GLOSSARY = {
    "discipline": (("dyscyplina",), "%"),
    "land_morale": (("morale armii", "morale wojsk lądowych", "morale"), "%"),
    "naval_morale": (("morale floty",), "%"),
    "ae_impact": (("agresywna ekspansja", "wpływ agresywnej ekspansji", "AE"), "%"),
    "core_creation": (("koszt rdzeniowania", "koszt tworzenia rdzeni", "rdzeniowanie"), "%"),
    "global_tax_modifier": (("podatki", "krajowy modyfikator podatków"), "%"),
    "production_efficiency": (("efektywność produkcji", "produkcja"), "%"),
    "trade_efficiency": (("efektywność handlu",), "%"),
    "global_trade_power": (("globalna siła handlowa", "siła handlowa"), "%"),
    "trade_steering": (("kierowanie handlem",), "%"),
    "global_prov_trade_power_modifier": (("modyfikator siły handlowej prowincji",), "%"),
    "global_trade_goods_size_modifier": (("ilość produkowanych towarów",), "%"),
    "infantry_power": (("siła piechoty", "siła bojowa piechoty"), "%"),
    "cavalry_power": (("siła kawalerii", "siła bojowa kawalerii"), "%"),
    "artillery_power": (("siła artylerii", "siła bojowa artylerii"), "%"),
    "global_manpower_modifier": (("zasoby ludzkie", "siła robocza", "manpower"), "%"),
    "manpower_recovery_speed": (("odnawianie zasobów ludzkich", "regeneracja manpower"), "%"),
    "land_forcelimit_modifier": (("limit wojsk lądowych", "limit armii"), "%"),
    "naval_forcelimit_modifier": (("limit floty",), "%"),
    "land_maintenance_modifier": (("utrzymanie armii", "koszt utrzymania wojsk lądowych"), "%"),
    "naval_maintenance_modifier": (("utrzymanie floty", "koszt utrzymania floty"), "%"),
    "development_cost": (("koszt rozwoju", "koszt rozwijania prowincji"), "%"),
    "technology_cost": (("koszt technologii",), "%"),
    "adm_tech_cost_modifier": (("koszt technologii administracyjnej",), "%"),
    "dip_tech_cost_modifier": (("koszt technologii dyplomatycznej",), "%"),
    "mil_tech_cost_modifier": (("koszt technologii wojskowej",), "%"),
    "idea_cost": (("koszt idei",), "%"),
    "stability_cost_modifier": (("koszt stabilności",), "%"),
    "global_unrest": (("niepokoje", "niepokój narodowy", "bunty"), "pkt"),
    "prestige": (("prestiż",), "pkt"),
    "yearly_corruption": (("korupcja roczna", "korupcja"), "pkt"),
    "diplomatic_reputation": (("reputacja dyplomatyczna",), "pkt"),
    "diplomats": (("dyplomaci",), "pkt"),
    "diplomatic_upkeep": (("relacje dyplomatyczne", "limit relacji dyplomatycznych"), "pkt"),
    "merchants": (("kupcy",), "pkt"),
    "colonists": (("koloniści",), "pkt"),
    "missionaries": (("misjonarze",), "pkt"),
    "improve_relation_modifier": (("poprawa stosunków",), "%"),
    "diplomatic_annexation_cost": (("koszt aneksji dyplomatycznej", "koszt aneksji"), "%"),
    "legitimacy": (("legitymacja",), "pkt"),
    "republican_tradition": (("tradycja republikańska",), "pkt"),
    "army_tradition": (("tradycja armii", "tradycja wojskowa"), "pkt"),
    "navy_tradition": (("tradycja floty", "tradycja morska"), "pkt"),
    "leader_land_shock": (("szok generałów",), "pkt"),
    "leader_land_fire": (("ogień generałów",), "pkt"),
    "leader_land_manuever": (("manewr generałów",), "pkt"),
    "leader_siege": (("oblężenie generałów",), "pkt"),
    "siege_ability": (("skuteczność oblężeń", "oblężenia"), "%"),
    "movement_speed": (("szybkość ruchu", "szybkość poruszania się"), "%"),
    "reinforce_speed": (("szybkość uzupełniania",), "%"),
    "global_regiment_cost": (("koszt pułków", "koszt rekrutacji"), "%"),
    "mercenary_cost": (("koszt najemników",), "%"),
    "merc_maintenance_modifier": (("utrzymanie najemników",), "%"),
    "build_cost": (("koszt budowy", "koszt budynków"), "%"),
    "global_missionary_strength": (("siła misjonarzy", "konwersja religii"), "%"),
    "tolerance_own": (("tolerancja prawdziwej wiary",), "pkt"),
    "tolerance_heretic": (("tolerancja heretyków",), "pkt"),
    "tolerance_heathen": (("tolerancja pogan",), "pkt"),
    "religious_unity": (("jedność religijna",), "%"),
    "num_accepted_cultures": (("akceptowane kultury", "liczba akceptowanych kultur"), "pkt"),
    "governing_capacity": (("zdolność zarządzania", "governing capacity"), "pkt"),
    "global_institution_spread": (("rozprzestrzenianie instytucji",), "%"),
    "embracement_cost": (("koszt przyjęcia instytucji",), "%"),
    "inflation_reduction": (("redukcja inflacji",), "pkt"),
    "interest": (("odsetki", "oprocentowanie pożyczek"), "pkt"),
    "war_exhaustion": (("zmęczenie wojną",), "pkt"),
    "war_exhaustion_cost": (("koszt redukcji zmęczenia wojną",), "%"),
    "liberty_desire": (("chęć wolności", "liberty desire"), "%"),
    "reduced_liberty_desire": (("zmniejszona chęć wolności",), "pkt"),
    "vassal_income": (("dochód od wasali",), "%"),
    "max_absolutism": (("maksymalny absolutyzm",), "pkt"),
    "yearly_absolutism": (("absolutyzm roczny", "absolutyzm"), "pkt"),
    "reform_progress_growth": (("tempo postępu reform", "postęp reform"), "%"),
    "advisor_cost": (("koszt doradców",), "%"),
    "fabricate_claims_cost": (("koszt fabrykowania roszczeń",), "%"),
    "culture_conversion_cost": (("koszt konwersji kultury",), "%"),
    "ship_durability": (("wytrzymałość okrętów",), "%"),
    "heavy_ship_power": (("siła ciężkich okrętów",), "%"),
    "light_ship_power": (("siła lekkich okrętów",), "%"),
    "galley_power": (("siła galer",), "%"),
    "global_ship_cost": (("koszt okrętów",), "%"),
    "fire_damage": (("obrażenia od ognia",), "%"),
    "shock_damage": (("obrażenia od szoku",), "%"),
    "fire_damage_received": (("otrzymywane obrażenia od ognia",), "%"),
    "shock_damage_received": (("otrzymywane obrażenia od szoku",), "%"),
    "recover_army_morale_speed": (("odnawianie morale armii",), "%"),
    "administrative_efficiency": (("efektywność administracyjna",), "%"),
    "global_autonomy": (("autonomia", "autonomia prowincji"), None),
    "devotion": (("pobożność", "oddanie"), "pkt"),
    "horde_unity": (("jedność hordy",), "pkt"),
    "meritocracy": (("merytokracja",), "pkt"),
    "papal_influence": (("wpływ papieski",), "pkt"),
    "monthly_splendor": (("splendor",), "pkt"),
    "prestige_decay": (("spadek prestiżu",), None),
    "global_spy_defence": (("obrona przed szpiegami", "kontrwywiad"), "%"),
    "spy_offence": (("sieć szpiegowska",), "%"),
    "state_maintenance_modifier": (("utrzymanie stanów",), "%"),
    "fort_maintenance_modifier": (("utrzymanie fortów",), "%"),
    "defensiveness": (("obronność fortów",), "%"),
    "hostile_attrition": (("wyniszczenie wroga",), "pkt"),
    "land_attrition": (("wyniszczenie armii",), "%"),
    "local_development_cost": (("lokalny koszt rozwoju",), "%"),
    "local_tax_modifier": (("lokalne podatki",), "%"),
    "local_production_efficiency": (("lokalna efektywność produkcji",), "%"),
    "local_unrest": (("lokalne niepokoje",), "pkt"),
}
# Families that keep modifiers in a block which elsewhere holds effects.
CONTAINER_OVERRIDES = {"fervor": {"effect"}}
MAX_PER_FAMILY = 40  # card lines per family; the table keeps every source
PART_LABELS = {"start": "tradycje", "bonus": "ambicja", "modifier": "", "modifiers": ""}
NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
ASSIGN_OPS = {"="}


class _NoChunks:
    """Stands in for the chunks.jsonl handle: post-build cards live only in the database."""

    def write(self, _payload):
        return 0


def insert_record(db, record):
    """Store one record exactly like build_index.insert, without a JSONL handle."""
    build_index.insert(db, _NoChunks(), record)


def compact(text, limit=240):
    text = re.sub(r"#[^\n]*", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def assignments(text, block):
    """Direct `key = value` pairs of a block (child blocks excluded), numeric or yes."""
    direct = build_index.between(text, block.opening, block.end - 1, block.children)
    tokens = [token for token in build_index.TOKEN.finditer(direct) if token.lastgroup != "comment"]
    index = 0
    while index + 2 < len(tokens):
        key, op, value = tokens[index:index + 3]
        if key.lastgroup == "word" and op.group() in ASSIGN_OPS and value.lastgroup in {"word", "quote"}:
            raw = value.group().strip('"')
            if NUMBER.fullmatch(raw) or raw == "yes":
                yield key.group(), raw
            index += 3
        else:
            index += 1


def is_weight(text, block):
    return any(key == "factor" for key, _ in assignments(text, block))


def skipped(text, block, family=""):
    key = block.key
    if key in CONTAINER_OVERRIDES.get(family, ()):
        return False
    if not key or key in SKIP_KEYS or key.startswith(("on_", "ai_")):
        return True
    if key.endswith(("_effect", "trigger", "weight", "weights", "_names")):
        return True
    return key == "modifier" and is_weight(text, block)


def conditions(text, block):
    parts = []
    for child in block.children:
        if child.key in CONDITION_KEYS:
            body = text[child.opening:child.end - 1]
            if body.strip():
                parts.append(f"{child.key}: {compact(body, 200)}")
    return parts


def containers(text, root, family):
    """Yield (block, part path, conditions) for every block that may carry modifiers."""
    def walk(block, path, conds):
        yield block, path, conds
        seen = Counter()
        for child in block.children:
            if skipped(text, child, family):
                continue
            seen[child.key] += 1
            name = child.key if seen[child.key] == 1 else f"{child.key}#{seen[child.key]}"
            yield from walk(child, path + [name], conds + conditions(text, child))

    base = conditions(text, root)
    if family == "technologies":
        year = build_index.scalar(text, root, "year")
        if year:
            base = [f"year = {year}", *base]
    yield from walk(root, [], base)


def documents(db, families):
    """Rebuild each definition from its chunks: (family, symbol, title, text, chunk table)."""
    marks = ",".join("?" for _ in families)
    grouped = defaultdict(list)
    query = f"SELECT id, json FROM record WHERE family IN ({marks}) ORDER BY id"
    for record_id, payload in db.execute(query, families):
        record = json.loads(payload)
        if record.get("source_type") != "game_script" or not record.get("lines"):
            continue
        if record["family"] == "ages" and "/" not in record.get("scope", ""):
            continue  # the age record repeats its abilities, which have their own records
        offset = int(record["chunk_id"].rsplit(":", 1)[1])
        grouped[record["document_id"]].append((offset, record_id, record))
    for parts in grouped.values():
        parts.sort(key=lambda item: item[0])
        pieces, starts, ids, lines, cursor = [], [], [], [], 0
        for _, record_id, record in parts:
            starts.append(cursor)
            ids.append(record_id)
            lines.append(record["lines"][0])
            pieces.append(record["text"])
            cursor += len(record["text"]) + 1
        first = parts[0][2]
        yield first, "\n".join(pieces), (starts, ids, lines, [item[2] for item in parts])


def locate(chunks, text, position):
    starts, ids, lines, records = chunks
    index = max(bisect.bisect_right(starts, position) - 1, 0)
    return ids[index], lines[index] + text.count("\n", starts[index], position), records[index]


def candidates(db, log):
    """Parse every source definition. Returns raw rows and the keys seen in pure definitions."""
    rows, pure, errors = [], set(), 0
    for first, text, chunks in documents(db, SOURCE_FAMILIES):
        family = first["family"]
        try:
            roots = build_index.blocks(text)
        except ValueError:
            errors += 1
            continue
        for root in roots:
            prefix = [] if len(roots) == 1 else [root.key]
            for block, path, conds in containers(text, root, family):
                part = "/".join(prefix + path)
                record_id, line, record = locate(chunks, text, block.start)
                pairs = list(assignments(text, block))
                if family == "timed_modifiers" and path:
                    # liberty_desire = { value = 25 yearly_decay = 1 }: the block key is the modifier.
                    values = dict(pairs)
                    pairs = [(block.key, values["value"])] if "value" in values else []
                    if "yearly_decay" in values:
                        conds = [*conds, f"yearly_decay = {values['yearly_decay']}"]
                    part = "/".join(prefix + path[:-1])
                for key, raw in pairs:
                    if family in PURE_FAMILIES and raw != "yes" and (family != "ideas" or path):
                        pure.add(key)
                    rows.append({"modifier": key, "raw": raw, "record_id": record_id, "family": family,
                                 "source_symbol": first["symbol"], "source_title": record["title"],
                                 "part": part, "conditions": " | ".join(conds)[:600], "line": line,
                                 "source_path": record["source_path"], "chunk_id": record["chunk_id"]})
    log["parse_errors"] = errors
    return rows, pure


def script_terms(db):
    """Modifier names from an optional `script_term` table (kind = 'modifier'), any name column."""
    columns = [row[1] for row in db.execute("PRAGMA table_info(script_term)")]
    name = next((column for column in ("name", "term", "key", "symbol") if column in columns), None)
    if not name or "kind" not in columns:
        return set()
    return {row[0].lower() for row in db.execute(f"SELECT {name} FROM script_term WHERE kind = 'modifier'")
            if row[0]}


def game_folder(game=None):
    configured = game or os.environ.get("EU4_GAME_DIR")
    if configured and (Path(configured) / "localisation").is_dir():
        return Path(configured)
    return None


def labels_from_game(game):
    if game is None:
        return {}
    return build_index.localization(game)[0]


def label_for(key, labels):
    """English display name from localisation, else a readable form of the key."""
    variants = [key]
    for suffix in ("_modifier", "_speed", "_value"):
        if key.endswith(suffix):
            variants.append(key[: -len(suffix)])
    for variant in variants:
        for candidate in (f"MODIFIER_{variant.upper()}", variant.upper(), variant):
            label = labels.get(candidate)
            text = re.sub(r"\[Country\.Get(\w+?)Name\]", r"\1", label[0]) if label else ""
            if text.strip() and "$" not in text and "[" not in text and len(text) <= 60:
                return re.sub(r"§.", "", text).strip(), label[1], label[2]
    return key.replace("_", " ").capitalize(), None, None


def value_format(key):
    if key in GLOSSARY and GLOSSARY[key][1]:
        return GLOSSARY[key][1]
    if key in PERCENTAGES:
        return "%"
    if key in POINTS:
        return "pkt"
    return None


def shown(row, fmt):
    raw = row["raw"]
    if raw == "yes":
        return "tak"
    value = float(raw)
    text = ("+" if value > 0 else "") + raw
    # Technology files store absolute values (e.g. land_morale = 0.5 morale), not percentages.
    if fmt == "%" and row["family"] != "technologies" and abs(value) <= 5:
        percent = f"{value * 100:+.2f}".rstrip("0").rstrip(".")
        text += f" ({percent}%)"
    return text


def source_label(row):
    if row["family"] == "technologies" and ":" in row["source_symbol"]:
        group, level = row["source_symbol"].split(":", 1)
        return f"technologia {group.upper()} {level}"
    return row["source_title"]


def entry_line(row, fmt, part_labels):
    source = source_label(row)
    if row["source_title"] != row["source_symbol"]:
        source += f" [{row['source_symbol']}]"
    pieces = [shown(row, fmt), source]
    if row["part"]:
        names = []
        for piece in row["part"].split("/"):
            base = piece.split("#")[0]
            label = PART_LABELS.get(base, part_labels.get(base, base))
            if label:
                names.append(label)
        if names:
            pieces.append("/".join(names))
    if row["conditions"]:
        pieces.append("warunki: " + compact(row["conditions"], 170))
    return "- " + " · ".join(pieces)


def card_records(key, rows, meta, version, part_labels):
    name, polish, fmt, label_path, label_line = meta
    groups = defaultdict(list)
    for row in rows:
        groups[row["family"]].append(row)
    for family_rows in groups.values():
        family_rows.sort(key=lambda row: (-abs(row["value"]), row["source_symbol"], row["part"]))
    families = sorted(groups, key=lambda family: (-len(groups[family]), family))
    header = [f"Źródła modyfikatora {name} ({key})" + (f" – po polsku: {', '.join(polish)}." if polish else ".")]
    if fmt:
        header.append(f"Wartość w plikach: {FORMAT_LABELS[fmt]}.")
    header.append(f"Łącznie źródeł: {len(rows)} w {len(groups)} rodzinach. "
                  "W grupie kolejność od największej wartości bezwzględnej; ujemna wartość obniża parametr.")
    budget = MAX_CHARS - sum(len(line) + 1 for line in header) - 40
    sections, current, size = [], [], 0
    for family in families:
        title = f"{family} – {FAMILY_LABELS.get(family, family)} ({len(groups[family])}"
        pending = title + "):"
        shown_rows = groups[family][:MAX_PER_FAMILY]
        entries = [(entry_line(row, fmt, part_labels), row) for row in shown_rows]
        if len(groups[family]) > MAX_PER_FAMILY:
            rest = len(groups[family]) - MAX_PER_FAMILY
            entries.append((f"- … i jeszcze {rest} źródeł tej rodziny o mniejszej wartości bezwzględnej "
                            "(pełna lista w tabeli modifier_source).", None))
        for line, row in entries:
            need = len(line) + 1 + (len(pending) + 2 if pending else 0)
            if current and size + need > budget:
                sections.append(current)
                current, size = [], 0
                pending = pending or title + ", cd.):"
            if pending:
                current.append((pending if not current else "\n" + pending, None))
                size += len(pending) + 2
                pending = None
            current.append((line, row))
            size += len(line) + 1
    if current:
        sections.append(current)
    aliases = list(dict.fromkeys([key, name, *polish]))
    tags = list(dict.fromkeys([*polish, name, key.replace("_", " "), "modyfikator", "skąd", "źródła"]))
    for number, lines in enumerate(sections, start=1):
        part = f"{number}/{len(sections)}" if len(sections) > 1 else ""
        text = "\n".join([*header, *([f"Część {part}."] if part else []), "", *(line for line, _ in lines)])
        refs = [[row["chunk_id"], row["source_path"], row["line"]] for _, row in lines if row]
        yield {
            "chunk_id": f"modifier_sources:{key}:{number}",
            "document_id": f"modifier_sources:{key}",
            "title": f"Źródła modyfikatora: {name}",
            "symbol": key,
            "scope": "modifier",
            "section": part,
            "family": FAMILY,
            "text": text[:MAX_CHARS],
            "source_path": label_path or rows[0]["source_path"],
            "lines": [label_line, label_line] if label_path else [rows[0]["line"], rows[0]["line"]],
            "source_type": SOURCE_TYPE,
            "game_version": version,
            "aliases": aliases,
            "tags": tags,
            "modifier": key,
            "value_format": fmt,
            "refs": refs,
        }


def clear(db):
    ids = [row[0] for row in db.execute("SELECT id FROM record WHERE family = ?", (FAMILY,))]
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        marks = ",".join("?" for _ in batch)
        for statement in ("DELETE FROM lookup WHERE rowid IN ({})", "DELETE FROM alias WHERE record_id IN ({})",
                          "DELETE FROM guide_pattern WHERE record_id IN ({})", "DELETE FROM record WHERE id IN ({})"):
            db.execute(statement.format(marks), batch)
    db.executescript("""
        DROP TABLE IF EXISTS modifier_source;
        DROP TABLE IF EXISTS modifier_label;
        CREATE TABLE modifier_source (
            modifier TEXT NOT NULL COLLATE NOCASE, value REAL, raw TEXT, record_id INTEGER NOT NULL,
            family TEXT NOT NULL, source_symbol TEXT, part TEXT NOT NULL, conditions TEXT, line INTEGER,
            PRIMARY KEY(modifier, record_id, part)
        );
        CREATE INDEX modifier_source_modifier ON modifier_source(modifier);
        CREATE TABLE modifier_label (
            modifier TEXT PRIMARY KEY COLLATE NOCASE, name TEXT NOT NULL, polish TEXT, value_format TEXT,
            sources INTEGER NOT NULL, label_path TEXT, label_line INTEGER
        );
    """)


def post_build(db, version, log, game=None):
    """Build modifier_source, modifier_label and modifier_sources cards from records in the index."""
    clear(db)
    labels = labels_from_game(game_folder(game))
    rows, pure = candidates(db, log)
    localised = {key[len("MODIFIER_"):].lower() for key in labels if key.startswith("MODIFIER_")}
    terms = script_terms(db)
    vocabulary = (localised | pure | terms) - STOP
    accepted, rejected, duplicates = [], Counter(), 0
    seen = set()
    for row in rows:
        key = row["modifier"]
        if key not in vocabulary:
            rejected[key] += 1
            continue
        identity = (key.lower(), row["record_id"], row["part"])
        if identity in seen:
            duplicates += 1
            continue
        seen.add(identity)
        row["value"] = 1.0 if row["raw"] == "yes" else float(row["raw"])
        accepted.append(row)
    db.executemany(
        "INSERT INTO modifier_source VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ((row["modifier"], row["value"], row["raw"], row["record_id"], row["family"], row["source_symbol"],
          row["part"], row["conditions"], row["line"]) for row in accepted))
    by_key = defaultdict(list)
    for row in accepted:
        by_key[row["modifier"]].append(row)
    part_labels = {key: value[0] for key, value in labels.items()
                   if key.islower() and "$" not in value[0] and len(value[0]) <= 60}
    cards = 0
    names = Counter()
    for key in sorted(by_key):
        name, label_path, label_line = label_for(key, labels)
        names["localisation" if label_path else "key"] += 1
        polish = GLOSSARY.get(key, ((), None))[0]
        fmt = value_format(key)
        db.execute("INSERT INTO modifier_label VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (key, name, ", ".join(polish) or None, fmt, len(by_key[key]), label_path, label_line))
        for record in card_records(key, by_key[key], (name, polish, fmt, label_path, label_line), version,
                                   part_labels):
            insert_record(db, record)
            cards += 1
    log.update({
        "modifier_keys": len(by_key),
        "vocabulary": {"total": len(vocabulary), "localisation": len(localised), "pure_definitions": len(pure),
                       "script_term": len(terms)},
        "localisation": bool(labels),
        "names": dict(names),
        "sources": len(accepted),
        "sources_per_family": dict(Counter(row["family"] for row in accepted).most_common()),
        "duplicates_skipped": duplicates,
        "rejected_keys": len(rejected),
        "rejected_top": dict(rejected.most_common(25)),
        "cards": cards,
        "records": cards,
    })


def _normal(text):
    text = unicodedata.normalize("NFKD", text.lower().replace("ł", "l"))
    return re.sub(r"[^a-z0-9 ]+", " ", "".join(char for char in text if not unicodedata.combining(char))).split()


def _same_word(left, right):
    if left == right:
        return True
    if min(len(left), len(right)) < 4:
        return False
    return len(os.path.commonprefix([left, right])) >= max(4, min(len(left), len(right)) - 3)


def _window(query, alias):
    """Score of the alias found as consecutive words of the query (Polish endings tolerated)."""
    size = len(alias)
    best = 0
    for start in range(len(query) - size + 1):
        window = query[start:start + size]
        if all(_same_word(left, right) for left, right in zip(window, alias)):
            best = max(best, size * 2 + (window == alias) + (size == len(query)) * 4)
    return best


def resolve(db, key_or_name):
    """Modifier key for a key, English name or Polish name, also inside a question ('więcej dyscypliny')."""
    value = key_or_name.strip()
    found = db.execute("SELECT modifier FROM modifier_label WHERE modifier = ?", (value,)).fetchone()
    if found:
        return found[0]
    found = db.execute("SELECT record.symbol FROM alias JOIN record ON record.id = alias.record_id "
                       "WHERE alias.symbol = ? AND record.family = ? LIMIT 1", (value, FAMILY)).fetchone()
    if found:
        return found[0]
    query = _normal(value)
    if not query:
        return None
    best = (0, 0, None)
    for modifier, name, polish, sources in db.execute("SELECT modifier, name, polish, sources FROM modifier_label"):
        for alias in [modifier.replace("_", " "), name, *(polish.split(", ") if polish else [])]:
            words = _normal(alias)
            if words:
                score = _window(query, words)
                if score and (score, sources) > best[:2]:
                    best = (score, sources, modifier)
    return best[2]


def modifier_sources(db, key_or_name, limit=30, families=None, exclude=()):
    """Sources granting a modifier, strongest first. `db` is a connection or a path to the index.

    `families` keeps only the given source families, `exclude` drops some (e.g. ("static_modifiers",)).
    """
    if not isinstance(db, sqlite3.Connection):
        with closing(sqlite3.connect(db)) as connection:
            return modifier_sources(connection, key_or_name, limit, families, exclude)
    try:
        key = resolve(db, key_or_name)
    except sqlite3.OperationalError:
        return []
    if key is None:
        return []
    rows = db.execute("""
        SELECT source.modifier, source.value, source.raw, source.family, source.source_symbol, source.part,
               source.conditions, source.line, record.chunk_id, record.json, label.name, label.value_format
        FROM modifier_source AS source
        JOIN record ON record.id = source.record_id
        JOIN modifier_label AS label ON label.modifier = source.modifier
        WHERE source.modifier = ?
          AND (? IS NULL OR source.family IN (SELECT value FROM json_each(?)))
          AND source.family NOT IN (SELECT value FROM json_each(?))
        ORDER BY abs(source.value) DESC, source.family, source.source_symbol LIMIT ?
    """, (key, families and json.dumps(list(families)), json.dumps(list(families or [])),
          json.dumps(list(exclude)), limit)).fetchall()
    result = []
    for modifier, value, raw, family, symbol, part, conds, line, chunk_id, payload, name, fmt in rows:
        record = json.loads(payload)
        result.append({"modifier": modifier, "name": name, "value": value, "raw": raw, "value_format": fmt,
                       "family": family, "source_symbol": symbol, "source_title": record["title"],
                       "part": part, "conditions": conds, "source_path": record["source_path"], "line": line,
                       "chunk_id": chunk_id})
    return result
