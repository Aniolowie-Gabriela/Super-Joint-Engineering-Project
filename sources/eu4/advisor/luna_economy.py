"""Monthly expense rows from the EU4 Economy tab and the saved ledger."""

from dataclasses import dataclass
import re

from country_briefing import _array, _decimal, _group, _single


@dataclass(frozen=True)
class Expense:
    label: str
    labels: tuple[str, ...]
    words: str
    save_index: int


# The 1.37.5 countryeconomyview_listitem template has name and value fields.
# Labels are from core_l_*.yml / EU4_l_*.yml and common Polish translations.
# The zero-based indices in the 38-entry save table match Rakaly's expense
# ledger map: https://github.com/rakaly/eu4save/blob/master/src/query.rs#L874-L923
EXPENSES = {
    "army_maintenance": Expense("Utrzymanie armii",
        ("EXPENSEAM", "Army Maintenance", "Maintenance des armées", "Armee", "Manten. ejército",
         "Utrzymanie armii", "Utrzymanie wojska"),
        r"utrzymani\w* (?:armii|wojska|wojsk ladowych)|army maintenance", 6),
    "navy_maintenance": Expense("Utrzymanie floty",
        ("EXPENSEFM", "Fleet Maintenance", "Maintenance de la marine", "Flotte", "Manten. armada",
         "Utrzymanie floty", "Utrzymanie marynarki"),
        r"utrzymani\w* (?:floty|marynarki)|fleet maintenance", 7),
    "fort_maintenance": Expense("Utrzymanie fortów",
        ("EXPENSEFORTM", "Fort Maintenance", "Maintenance des forteresses", "Festungen", "Mant. fortalezas",
         "Utrzymanie fortów", "Utrzymanie umocnień"),
        r"utrzymani\w* (?:fortow|fortu|umocnien)|fort maintenance", 8),
}
_ROWS = "countryeconomyview/expenses_listbox"
EXPENSE_LIST = {"selector": _ROWS, "limit": 2}
EXPENSE_WIDGETS = {"selector": f"{_ROWS}//*", "limit": 256}
EXPENSE_TARGETS = {f"//{_ROWS}/{expense.labels[0]}": expense for expense in EXPENSES.values()}
_VALUE_PATH = re.compile(rf"{_ROWS}/[\w -]+(?:\[\d+\])?/(?:name|value)")
_FORMAT = re.compile(r"§[A-Za-z!]")
_AMOUNT = re.compile(
    r"[+−-]?\s*(?P<amount>(?:\d+|\d{1,3}(?:[ \u00a0\u202f]\d{3})+)(?:[.,]\d+)?)"
    r"\s*¤?\s*(?:\(\s*[+−-]?\d+(?:[.,]\d+)?\s*%\s*\))?"
)
_MONEY = re.compile(r"\b(?:ile|koszt\w*|wydaj\w*|wydatek|wydatk\w*|plac\w*|dukat\w*)\b")
_LEVEL = re.compile(r"\b(?:suwak\w*|procent\w*|poziom\w*|ustawieni\w*)\b")


def maintenance_topic(text):
    if not _MONEY.search(text) or _LEVEL.search(text):
        return None
    matches = [topic for topic, expense in EXPENSES.items() if re.search(rf"\b(?:{expense.words})\b", text)]
    return matches[0] if len(matches) == 1 else None


def _text(widget):
    value = widget.get("text")
    return " ".join(_FORMAT.sub("", value).split()) if isinstance(value, str) else ""


def _matches(payload, limit):
    matches = payload.get("matches")
    if (payload.get("available") is not True or payload.get("truncated") is not False
            or not isinstance(matches, list) or type(payload.get("count")) is not int
            or len(matches) != payload["count"] or len(matches) > limit):
        return []
    return [item for item in matches if isinstance(item, dict) and item.get("visible") is True
            and item.get("stale") is not True]


def _edges(widget):
    rect = widget.get("rect")
    if not isinstance(rect, dict) or any(type(rect.get(key)) is not int for key in ("x", "y", "w", "h")):
        return None
    x, y, w, h = (rect[key] for key in ("x", "y", "w", "h"))
    return (x, y, x + w, y + h) if w > 0 and h > 0 else None


def _intersects(first, second):
    return max(first[0], second[0]) < min(first[2], second[2]) and max(first[1], second[1]) < min(first[3], second[3])


def _contains(outer, inner):
    return (outer[0] <= inner[0] and outer[1] <= inner[1]
            and inner[2] <= outer[2] and inner[3] <= outer[3])


async def read_expense_widget(read, expense):
    """Return the one expense amount fully inside the current list rectangle."""
    # The wildcard selector only returns descendants. Tongs visibility flags
    # can still be true for widgets outside the scrollable list rectangle.
    listing = await read("tongs_ui_find", **EXPENSE_LIST)
    parents = _matches(listing, EXPENSE_LIST["limit"])
    scale = listing.get("ui_scale")
    if (listing.get("count") != 1 or len(parents) != 1 or parents[0].get("path") != _ROWS
            or type(scale) not in (int, float) or not 0 < scale < 10):
        return None
    viewport = _edges(parents[0])
    if viewport is None:
        return None
    payload = await read("tongs_ui_find", **EXPENSE_WIDGETS)
    if payload.get("ui_scale") != scale:
        return None

    fields = {}
    for item in _matches(payload, EXPENSE_WIDGETS["limit"]):
        if (item.get("type") != "text" or not isinstance(path := item.get("path"), str)
                or not _VALUE_PATH.fullmatch(path)):
            continue
        if path in fields:
            return None
        fields[path] = item
    labels = {item.casefold() for item in expense.labels}
    rows = [path.rsplit("/", 1)[0] for path, item in fields.items()
            if path.endswith("/name") and _text(item).casefold() in labels
            and (edges := _edges(item)) is not None and _intersects(viewport, edges)]
    if len(rows) != 1:
        return None
    value = fields.get(rows[0] + "/value")
    if value is None or (edges := _edges(value)) is None or not _contains(viewport, edges):
        return None
    amount = _AMOUNT.fullmatch(_text(value))
    return (value, amount["amount"].replace(".", ",")) if amount else None


def saved_expense(country, expense):
    ledger = _single(_group(country, {"ledger"}), "ledger")
    if ledger is None or not ledger.container:
        return None
    table = _array(_single(_group(ledger, {"lastmonthexpensetable"}), "lastmonthexpensetable"))
    if table is None or len(table) != 38:
        return None
    amount = _decimal(table[expense.save_index])
    return amount if amount is not None and amount >= 0 else None
