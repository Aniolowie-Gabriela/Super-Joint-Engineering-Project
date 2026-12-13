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


def _obj(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


KEEP_OPEN_SCHEMA = {
    "type": "boolean", "default": False,
    "description": "true: leave the country view open for the next game_* step of this answer (saves reopening "
                   "it); end the answer's steps with game_close_windows.",
}
ESTATE_SCHEMA = {
    "type": "string", "minLength": 2,
    "description": "Estate name as in the game (English UI): \"Clergy\", \"Burghers\", \"Szlachta\"/\"Nobility\"; "
                   "Polish \"duchowieństwo\", \"mieszczanie\", \"szlachta\" work too.",
}

SETUP_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="game_country_overview",
        kind="read",
        description=(
            "One compact report of the player's country for planning its set-up, in a few seconds: gold, manpower, "
            "stability, prestige, legitimacy (or its equivalent), corruption, ADM/DIP/MIL points, diplomats and "
            "merchants; alerts (titles from the known table); rivals and free rival slots; empty advisor slots; "
            "Sejm state; estates (loyalty, influence, privileges, crown land); budget sliders (positions in %); "
            "generals vs the limit; open events. It opens the country view briefly and closes it again (keep_open: "
            "leaves it open for the next step). Use it first, then plan all set-up actions in one go; it already "
            "gives the estates and the budget sliders, so read them again only after changing them."
        ),
        input_schema=_obj({"keep_open": KEEP_OPEN_SCHEMA}, []),
    ),
    ToolSpec(
        name="game_rival_candidates",
        kind="read",
        description=(
            "Lists the countries we may choose as rivals: tag, name, opinion of us, their army and navy compared "
            "to ours, plus our current rivals. Needs a free rival slot (the game shows the list only from one)."
        ),
        input_schema=_obj({}, []),
    ),
    ToolSpec(
        name="game_rivals_set",
        kind="act",
        description=(
            "Sets rivals: fills the free rival slots in the given order, picking each country by its tag on the "
            "candidate list, confirms and checks the slots afterwards. Tags already rivals are skipped; tags not "
            "on the candidate list are reported. Use tags from game_rival_candidates."
        ),
        input_schema=_obj({
            "tags": {"type": "array", "minItems": 1, "maxItems": MAX_RIVALS, "uniqueItems": True,
                     "items": {"type": "string", "pattern": "^[A-Za-z0-9]{3}$"},
                     "description": "Country tags, e.g. [\"TEU\", \"HUN\", \"DAN\"]."},
        }, ["tags"]),
    ),
    ToolSpec(
        name="game_sejm_issues",
        kind="read",
        description=(
            "Reads the Sejm (parliament): seats, the issue now debated (if any) and the issues that can be put "
            "to debate with their effects. Opens it through its alert; answers plainly when the country has no "
            "Sejm or the game gives no way in."
        ),
        input_schema=_obj({}, []),
    ),
    ToolSpec(
        name="game_sejm_debate",
        kind="act",
        description=(
            "Starts a Sejm debate on one issue (English name as in game_sejm_issues, or a unique part of it) and "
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
            "Lists one estate's privileges: title, modifiers, effects, the change of loyalty, influence, crown land "
            "share (landshare: negative = the crown loses land) and max absolutism, and whether it can be granted."
        ),
        input_schema=_obj({"estate": ESTATE_SCHEMA, "keep_open": KEEP_OPEN_SCHEMA}, ["estate"]),
    ),
    ToolSpec(
        name="game_estate_privilege_grant",
        kind="act",
        description=(
            "Grants one privilege to an estate (title as in game_estate_privileges, or a unique part), confirms "
            "and checks the estate's privileges count and loyalty afterwards. Mind its crown land share: a "
            "negative landshare lowers crown land."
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
            "Uses one crown land action and confirms it: seize_land (takes 5% land from the estates, all lose "
            "loyalty), sell_titles (gives gold for 10% crown land, estates gain loyalty) or summon_diet (opens "
            "the event \"The Agenda of the Diet\"). Answers with the game's own description, the crown land and "
            "loyalties after it and the events it opened with their options; it never chooses an event option."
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
            "Sets one budget slider of the economy view to a percent (0 = left end, 100 = right end) and checks "
            "the slider afterwards. The money amount changes from the next game day."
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
            "Recruits a general for 50 military points (confirms the game's dialog) and, when assign_to is given, "
            "puts the new general in command of that army and checks it. Refuses when the game does not allow "
            "recruiting (too few MIL points)."
        ),
        input_schema=_obj({
            "assign_to": {"type": "string", "minLength": 1,
                          "description": "Army name (or part of it) or id from tongs_units, e.g. \"Armia z Kraków\"."},
        }, []),
    ),
)
SETUP_NAMES = frozenset(spec.name for spec in SETUP_SPECS)
