"""Tool specs of the country set-up procedures ("Ustaw kraj"), see ``country_setup``.

Kept apart from the implementation so ``procedures`` can list them in ``PROCEDURE_SPECS``
without an import cycle. Schemas: plain objects, additionalProperties false, no anyOf/oneOf.
"""

from __future__ import annotations

from typing import Any

from eu4_supporter.contracts import ToolSpec

BUDGET_SLIDERS = ("army_maintenance", "fleet_maintenance", "root_out_corruption", "missionaries", "colonial")
CROWN_LAND_ACTIONS = ("seize_land", "sell_titles", "summon_diet")
MAX_RIVALS = 3
NO_EDICT = "none"

# id -> (the name in the game, its effect in Polish); common/state_edicts/*.txt and localisation, 1.37.5
EDICTS: dict[str, tuple[str, str]] = {
    "edict_encourage_development": ("Encourage Development", "-10% kosztu rozwoju prowincji"),
    "edict_centralization_effort": ("Centralization Effort", "autonomia spada o 0,03 miesięcznie"),
    "edict_advancement_effort": ("Advancement Effort", "+33% szybkości rozchodzenia się instytucji"),
    "edict_promote_military_recruitment": ("Increased Enlistment", "+25% siły ludzkiej z prowincji"),
    "edict_protect_trade": ("Protect Trade", "+50% siły handlowej prowincji"),
    "edict_religious_unity": ("Enforce Religious Unity", "+1% siły misjonarzy"),
    "edict_defensive_edict": ("Defensive Edict", "+33% obronności fortów"),
    "edict_feudal_de_jure_law": ("Feudal De Jure Law", "-5 niepokojów"),
    "edict_religion_enforced": ("Religion Enforced", "+100% odporności na reformację"),
    "edict_of_absolutism": ("Edict of Absolutism", "-0,25 zniszczeń miesięcznie"),
    "edict_of_governance": ("Edict of Governance", "-5% kosztu zarządzania"),
    "french_infrastructure_network": ("French Infrastructure Network", "+20% szybkości ruchu wojsk"),
    "protect_trade_empowered": ("Promote Trade", "+75% siły handlowej prowincji"),
    "chinese_industrialization": ("Rapid Industrialization", "tańszy rozwój, +20% produkcji towarów"),
    "feudal_taxes_state_edict": ("Feudal Taxes Edict", "+50% podatku"),
    "religious_tolerance_state_edict": ("Religious Tolerance Edict", "mniejszy wpływ na jedność religijną"),
    "state_integration_state_edict": ("State Integration Edict", "-10 lat nacjonalizmu"),
    "urbanization_state_edict": ("Urbanization Edict", "+33% produkcji towarów"),
}


def _obj(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


KEEP_OPEN_SCHEMA = {
    "type": "boolean", "default": False,
    "description": "true: leave the country view open for the next game_* step of this answer (saves reopening "
                   "it); end the answer's steps with game_close_windows, unless the player is to click there.",
}
ESTATE_SCHEMA = {
    "type": "string", "minLength": 2,
    "description": "The estate's name as the game shows it (\"Bourgeoisie\", \"Boyars\"), or its kind when the country has one "
                   "of it: \"Clergy\", \"Nobility\", \"Burghers\", or Polish \"duchowieństwo\", \"szlachta\", \"mieszczanie\".",
}

SETUP_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="game_country_overview",
        kind="read",
        description=(
            "The full report on the player's country, read fresh: gold, points, stability, balance with fort costs, "
            "interest and loans; wars and sieges; armies; open events; advisors, rivals, treaties; estates with the "
            "names of their privileges and the crown land; budget sliders (positions in %), generals, technology, "
            "the parliament if there is one. Use it when the player asks about the whole (where to start, what else, "
            "what went wrong, how am I doing) and the report is not with his question yet, or after he has changed "
            "several things. Do not use it for one number that stands in the game state, nor twice in one answer. It "
            "opens the country view for a second or two and closes it again (keep_open: leaves it open)."
        ),
        input_schema=_obj({"keep_open": KEEP_OPEN_SCHEMA}, []),
    ),
    ToolSpec(
        name="game_rival_candidates",
        kind="read",
        description=(
            "The countries we may choose as rivals: tag, name, opinion of us, army and navy compared to ours, plus "
            "our rivals now. Use it when the player asks whom to pick as a rival. Do not use it when no rival slot "
            "is free: the game shows the list only then."
        ),
        input_schema=_obj({}, []),
    ),
    ToolSpec(
        name="game_rivals_set",
        kind="act",
        description=(
            "Puts countries into the free rival slots, by tag from game_rival_candidates. A rival can be changed only "
            "after 5 years."
        ),
        input_schema=_obj({
            "tags": {"type": "array", "minItems": 1, "maxItems": MAX_RIVALS, "uniqueItems": True,
                     "items": {"type": "string", "pattern": "^[A-Za-z0-9]{3}$"},
                     "description": "Country tags, e.g. [\"TEU\", \"HUN\", \"DAN\"]."},
        }, ["tags"]),
    ),
    ToolSpec(
        name="game_parliament_issues",
        kind="read",
        description=(
            "The parliament (Parliament; Sejm in Poland): which provinces hold a seat and what each wants for its vote, "
            "the issue now debated and the issues that can be debated, with their effects. Use it when the player asks "
            "which debate to start, how the debate goes, whom to win over or where to grant a seat. "
            "Do not use it for the estates' diet (Summon the Diet, game_crown_land): that is another thing. It opens "
            "the parliament through its reminder and says plainly when the country has none or the game gives no way "
            "in."
        ),
        input_schema=_obj({}, []),
    ),
    ToolSpec(
        name="game_parliament_debate",
        kind="act",
        description=(
            "Starts a parliament debate on one issue (English name as in game_parliament_issues, or a unique part of it) and "
            "checks that it is now the debated issue. Refuses when a debate already runs."
        ),
        input_schema=_obj({
            "issue": {"type": "string", "minLength": 2,
                      "description": "Issue name or a unique part, e.g. \"Fund Expansion of Universities\"."},
        }, ["issue"]),
    ),
    ToolSpec(
        name="game_estates",
        kind="read",
        description=(
            "Reads the estates: each estate's loyalty, influence and number of privileges, the crown land share "
            "and the crown land actions (sell titles, summon the diet, seize land) with whether they can be used now."
        ),
        input_schema=_obj({"keep_open": KEEP_OPEN_SCHEMA}, []),
    ),
    ToolSpec(
        name="game_estate_privileges",
        kind="read",
        description=(
            "All privileges one estate can get: title, modifiers, effects, the change of loyalty, influence, crown "
            "land (negative: the crown loses land) and maximum absolutism, and whether it can be granted now. Use it "
            "when the player asks which privilege to give or you want to recommend one: then add up the crown land "
            "of everything you recommend. Do not use it to see which privileges an estate already has: the country "
            "report names them."
        ),
        input_schema=_obj({"estate": ESTATE_SCHEMA, "keep_open": KEEP_OPEN_SCHEMA}, ["estate"]),
    ),
    ToolSpec(
        name="game_estate_privilege_grant",
        kind="act",
        description=(
            "Grants an estate one privilege, by its full title from game_estate_privileges. A negative landshare "
            "costs crown land; many privileges cannot be revoked for years."
        ),
        input_schema=_obj({
            "estate": ESTATE_SCHEMA,
            "privilege": {"type": "string", "minLength": 2, "description": "Privilege title, e.g. \"Patronage of the Arts\"."},
            "keep_open": KEEP_OPEN_SCHEMA,
        }, ["estate", "privilege"]),
    ),
    ToolSpec(
        name="game_crown_land",
        kind="act",
        description=(
            "One crown land action, each once in 5 years: seize_land (5% land from the estates, they lose up to 20 "
            "loyalty), sell_titles (gold for 10% crown land, estates gain loyalty) or summon_diet (opens an event "
            "in which the player chooses the agenda)."
        ),
        input_schema=_obj({
            "action": {"type": "string", "enum": list(CROWN_LAND_ACTIONS),
                       "description": "seize_land, sell_titles or summon_diet."},
            "keep_open": KEEP_OPEN_SCHEMA,
        }, ["action"]),
    ),
    ToolSpec(
        name="game_budget_set",
        kind="act",
        description=(
            "Moves one budget slider to a percent (0 = left end, 100 = right end)."
        ),
        input_schema=_obj({
            "slider": {"type": "string", "enum": list(BUDGET_SLIDERS),
                       "description": "army_maintenance, fleet_maintenance, root_out_corruption, missionaries or colonial."},
            "percent": {"type": "integer", "minimum": 0, "maximum": 100, "description": "Target position in %."},
            "keep_open": KEEP_OPEN_SCHEMA,
        }, ["slider", "percent"]),
    ),
    ToolSpec(
        name="game_general_recruit",
        kind="act",
        description=(
            "Recruits a general for about 50 military points; refused when the limit of generals is full."
        ),
        input_schema=_obj({
            "assign_to": {"type": "string", "minLength": 1,
                          "description": "Army name (or part of it) or id from tongs_units, e.g. \"Armia z Kraków\"."},
        }, []),
    ),
    ToolSpec(
        name="game_edicts",
        kind="read",
        description=(
            "The player's states: the edict set in each, since when, whether it can be changed yet, and the "
            "edicts on offer. With `state` also the exact cost there. Use it when the player asks about edicts, "
            "develops provinces (Encourage Development makes it cheaper), spreads an institution or converts. Do not "
            "use it otherwise: it opens a window for a dozen seconds. If it fails, do not repeat it: ask the player "
            "to open the edicts himself."
        ),
        input_schema=_obj({
            "state": {"type": "string", "minLength": 2, "description": "State name as in the game, e.g. \"Wielkopolska\"."},
        }, []),
    ),
    ToolSpec(
        name="game_edict_set",
        kind="act",
        description=(
            "Sets, replaces or (edict: none) removes the edict of ONE state from game_edicts. An edict adds 200% to that "
            "state's maintenance and cannot be changed for 12 months."
        ),
        input_schema=_obj({
            "state": {"type": "string", "minLength": 2, "description": "State name from game_edicts."},
            "edict": {"type": "string", "enum": [*EDICTS, NO_EDICT]},
            "replace": {"type": "boolean", "default": False, "description": "Needed to replace another edict."},
        }, ["state", "edict"]),
    ),
)
SETUP_NAMES = frozenset(spec.name for spec in SETUP_SPECS)
