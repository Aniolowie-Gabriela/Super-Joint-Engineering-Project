"""Convert local EU4 Wiki exports or saved articles to the index's JSONL format."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
import html
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from urllib.parse import quote, unquote, urlencode
from xml.etree import ElementTree as ET

import mwparserfromhell as mw
import zstandard


WIKI = "https://eu4.paradoxwikis.com/"
LICENSE_URL = "https://central.paradoxwikis.com/Central:Copyrights"
MAX_TEXT = 3600
STALE_BEFORE = (1, 30)
VERSION = re.compile(r"\b1\.\d{1,2}(?:\.\d+){0,2}\b")
WAYBACK = re.compile(r'__wm\.wombat\("(https://eu4\.paradoxwikis\.com/[^"#]+)",\s*"(\d{14})"')
REDIRECT = re.compile(r"#redirect\s*:?\s*\[\[([^\]|]+)", re.I)
CATEGORY = re.compile(r"\[\[\s*category\s*:\s*([^\]|]+)", re.I)
MOD_PAGE = re.compile(r"\{\{\s*(?:template:)?mod(?:[ _]header)?\s*[|}\n]|\[\[\s*category\s*:\s*mods\s*[\]|]", re.I)
DISAMBIGUATION = re.compile(r"\{\{\s*disambiguation\s*[|}]|\[\[\s*category\s*:\s*disambiguation\s*[\]|]", re.I)
PATCH = re.compile(r"Patch (\d+)\.(\d+)")
TABLE_MARK = "T{}"
TABLE_ANCHOR = re.compile(r"\{\{\s*anchor\s*\|([^{}|]+)", re.I)
TABLE_REF = re.compile("T(\\d+)")
EXCLUDED_SECTIONS = {"references", "see also", "external links", "footnotes", "notes and references", "gallery"}
SKIP_TAGS = {"gallery", "imagemap", "ref", "references", "includeonly", "templatedata", "timeline"}
# Pages about other games and the wiki itself; titles are matched case-insensitively.
OTHER_GAMES = {"crusader kings ii", "europa universalis v"}
SITE_PAGES = {"europa universalis 4 wiki", "main page"}

INLINE_TEMPLATES = {"green", "red", "yellow", "orange", "grey", "gray", "nowrap", "nobr", "path", "small", "big",
                    "hover", "tooltip", "monospace", "plainlist", "multicolumn", "collapse", "sup", "sub",
                    "key press", "kbd", "code", "abbr", "lang", "nowrap begin", "center", "quote", "spoiler"}
DROP_TEMPLATES = {"mpos", "mpos/gen", "box wrapper", "end box wrapper", "clear", "clr", "anchor", "toccell",
                  "toc limit", "toc", "tocright", "revolutionary flag", "store", "steam", "version column",
                  "add/strategy", "add", "hatnote", "main", "see also", "further", "mod header", "mod",
                  "computer generated", "alert banner", "0", "mission tree", "expand", "stub", "battle",
                  "battle/c", "template doc", "ambox", "reflist", "forum", "version", "sversion", "expansion",
                  "disambiguation", "int:hide", "int:show", "pagename", "mainicon", "cite", "cite web",
                  "wikipedia", "wp", "noprint", "eu4box", "tag"}
NAVIGATION = re.compile(r"(?:nav|navbox|navbox/notes)$|^navbox")
# Data boxes rendered as "Label: value" lines.
BLOCK_TEMPLATES = {"event", "idea event", "religious event", "province event", "decision", "policy",
                   "national ideas", "idea group", "country", "achievement infobox", "infobox", "dlc",
                   "disaster infobox", "estate privilege", "personality", "government reform", "reform",
                   "unit", "building", "great project", "mercenary", "subject type", "holy order"}
IGNORED_PARAMS = {"version", "collapse", "image", "width", "float", "clear", "logo", "extension", "link",
                  "highlight", "nocat", "style", "small", "w", "size", "class", "align", "b", "header",
                  "footer", "id_anchor", "pic", "picture", "border", "storeb", "storep", "storeg", "storeh",
                  "mod", "icon", "flag", "justify-content", "align-items"}
PARAM_LABELS = {
    "event_name": "Event", "event_text": "Text", "event_id": "Event ID", "cond_event_text": "Conditional text",
    "trigger": "Trigger", "mtth": "Mean time to happen", "triggered only": "Triggered only by",
    "fire_only_once": "Fires only once", "immediate": "Immediate effects", "options": "Options",
    "option conditions": "Option conditions", "option_text": "Option", "decision_name": "Decision",
    "decision_text": "Description", "decision_id": "Decision ID", "potential": "Potential",
    "allow": "Allow", "effect": "Effect", "ai_will_do": "AI will do", "desc": "Description",
    "happened": "Requirements", "possible": "Starting conditions", "notes": "Notes", "dlc": "DLC",
    "ig": "Idea group", "state_religion": "State religion", "conversion_religion": "Conversion religion",
}
VALUE_AFTER = re.compile(r"\s*(?:\{\{\s*(?:green|red|yellow|orange)\s*\||'*[+\-−]?\d)", re.I)
VALUE_BEFORE = re.compile(r"(?:\{\{\s*(?:green|red|yellow|orange)\s*\|[^{}]*\}\}|[\d%])'*\s*$", re.I)
EXPAND_BLOCKERS = re.compile(r"\{\||#invoke|#lst|#tag|<div|<table|imagemap|\[\[\s*category\s*:\s*navbox", re.I)
MAGIC_WORD = re.compile(r"__[A-Z]+__")
FILE_ARG = re.compile(r"\d*x?\d+px|.+\.(?:png|jpe?g|gif|svg)", re.I)
INTERLANGUAGE = re.compile(r"[a-z]{2,3}(?:-[a-z]+)?:")
HTML_METADATA = {"metadata", "ambox"}
HTML_SKIP = {"toc", "navbox", "vertical-navbox", "thumb", "printfooter", "embedvideo", "catlinks"}


@dataclass
class Section:
    heading: str = ""
    anchor: str = ""
    version: str | None = None
    dlc_notes: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    level: int = 1
    path: str = ""
    anchors: list[str] = field(default_factory=list)


@dataclass
class Render:
    """Template data from the dump and counters filled while one page is rendered."""
    icons: dict = field(default_factory=dict)
    opinions: dict = field(default_factory=dict)
    redirects: dict = field(default_factory=dict)
    title: str = ""
    tables: list = field(default_factory=list)
    templates: Counter = field(default_factory=Counter)
    unhandled: Counter = field(default_factory=Counter)
    rendered_tables: int = 0
    transclusions: int = 0
    article_version_label: str | None = None
    bodies: dict = field(default_factory=dict)
    expanded: Counter = field(default_factory=Counter)
    depth: int = 0


def version_label(text):
    match = VERSION.search(text)
    return match[0] if match else None


def version_key(label):
    return tuple(int(part) for part in label.split(".")[:2]) if label else None


def is_stale(label):
    key = version_key(label)
    return key is not None and key < STALE_BEFORE


def template_args(node):
    return [str(parameter.value).strip() for parameter in node.params
            if str(parameter.name).strip().isdigit()]


def template_name(node, ctx=None):
    name = re.sub(r"<!--.*?-->", "", str(node.name), flags=re.S)
    name = re.sub(r"\s+", " ", name.replace("_", " ")).strip().casefold()
    name = name.removeprefix("template:").strip()
    if ctx is not None:
        name = ctx.redirects.get(name, name)
    return name


def split_params(node):
    positional, named = {}, {}
    for parameter in node.params:
        key = str(parameter.name).strip()
        if key.isdigit():
            positional[int(key)] = parameter.value
        else:
            named[key.casefold()] = parameter.value
    return positional, named


def clean_inline(text):
    return re.sub(r"\s+", " ", html.unescape(text) if "&" in text else text).strip()


def clean_block(text):
    text = html.unescape(text) if "&" in text else text
    text = MAGIC_WORD.sub("", text) if "__" in text else text
    lines = (re.sub(r"[ \t\u00a0\u202f\u2009]+", " ", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line and line not in {"*", "#", ":", ";", "**", "|"})


def following_text(nodes, index, limit=80):
    out = ""
    for position in range(index + 1, min(len(nodes), index + 6)):
        piece = str(nodes[position])
        cut = piece.find("\n")
        if cut >= 0:
            return out + piece[:cut]
        out += piece
        if len(out) >= limit:
            break
    return out


def preceding_text(nodes, index, limit=80):
    out = ""
    for position in range(index - 1, max(-1, index - 4), -1):
        piece = str(nodes[position])
        cut = piece.rfind("\n")
        if cut >= 0:
            return piece[cut + 1:] + out
        out = piece + out
        if len(out) >= limit:
            break
    return out


def icon_text(key, ctx, following, preceding=""):
    """Name an icon only where it stands for a value's unit or alone; elsewhere the text names it."""
    label = ctx.icons.get(key, key)
    window = re.sub(r"[_\s]+", " ", following.casefold())
    candidates = {label.casefold(), key}
    candidates.update(word for word in label.casefold().split() if len(word) >= 6)
    if any(word and word in window for word in candidates):
        return ""
    alone = not following.strip() and not preceding.strip(" *#:;!|")
    if alone or VALUE_AFTER.match(following) or VALUE_BEFORE.search(preceding):
        return label
    return ""


def wiki_text(code, ctx=None):
    ctx = ctx or Render()
    parts = []
    nodes = code.nodes
    for index, node in enumerate(nodes):
        if isinstance(node, mw.nodes.Template):
            parts.append(render_template(node, ctx, nodes, index))
        elif isinstance(node, mw.nodes.Wikilink):
            target = str(node.title).strip()
            lowered = target.casefold()
            if lowered.startswith(("file:", "image:", "category:", "media:")) or INTERLANGUAGE.match(lowered):
                continue
            text = node.text if node.text is not None else node.title
            parts.append(wiki_text(text, ctx).lstrip("#:"))
        elif isinstance(node, mw.nodes.Tag):
            tag = str(node.tag).strip().casefold()
            if tag == "br":
                parts.append("\n")
            elif tag == "table":
                parts.append("\n" + table_text(node, ctx) + "\n")
            elif tag in {"tr", "td", "th"} and node.contents is not None:
                parts.append(" " + wiki_text(node.contents, ctx) + " ")
            elif tag not in SKIP_TAGS and node.contents is not None:
                if tag in {"li", "dd", "dt"}:
                    parts.append(str(node.wiki_markup or ""))
                elif tag in {"div", "p", "blockquote", "pre", "ul", "ol", "dl", "center"}:
                    parts.append("\n")
                parts.append(wiki_text(node.contents, ctx))
                if tag in {"div", "p", "blockquote", "pre", "center"}:
                    parts.append("\n")
        elif isinstance(node, mw.nodes.Heading):
            parts.append("\n" + wiki_text(node.title, ctx).strip() + "\n")
        elif isinstance(node, mw.nodes.Argument):
            if node.default is not None:
                parts.append(wiki_text(node.default, ctx))
        elif not isinstance(node, mw.nodes.Comment):
            parts.append(node.__strip__() or "")
    return "".join(parts)


def inline(value, ctx):
    return clean_inline(wiki_text(value, ctx)) if value is not None else ""


def block(value, ctx):
    return clean_block(wiki_text(value, ctx)) if value is not None else ""


def named_block(node, ctx, first=(), positional_too=True):
    positional, named = split_params(node)
    lines = []
    keys = [key for key in first if key in named] + [key for key in named if key not in first]
    for number in sorted(positional) if positional_too else ():
        value = block(positional[number], ctx)
        if value and not FILE_ARG.fullmatch(value):
            lines.append(value)
    for key in keys:
        if key in IGNORED_PARAMS or key.endswith(("icon", "image", "width", "style", "color", "logo")):
            continue
        value = block(named[key], ctx)
        if not value or value.casefold() in {"no", "none"} and key not in {"fire_only_once"}:
            continue
        label = PARAM_LABELS.get(key) or key.replace("_", " ").strip().capitalize()
        lines.append(f"{label}:\n{value}" if "\n" in value or value[:1] in "*#" else f"{label}: {value}")
    return "\n" + "\n".join(lines) + "\n" if lines else ""


def generic_template(node, ctx):
    positional, named = split_params(node)
    values = [inline(positional[number], ctx) for number in sorted(positional)]
    text = " ".join(value for value in values if value and not FILE_ARG.fullmatch(value))
    if any(key not in IGNORED_PARAMS for key in named):
        text += named_block(node, ctx, positional_too=False)
    return text


def rtr_row(positional, ctx):
    labels = ("ID", "Name", "Owner (1444)", "Base tax", "Base production", "Base manpower", "Religion",
              "Culture", "Trade goods", "Trade node", "Modifiers")
    cells = [(label, inline(positional.get(number + 1), ctx)) for number, label in enumerate(labels)]
    return "\n" + "; ".join(f"{label}: {value}" for label, value in cells if value) + "\n"


def render_template(node, ctx, nodes=(), index=0):
    name = template_name(node, ctx)
    if "{" in name:
        # A template name built by another template, e.g. {{ {{#if:x|red|green}} | 5 }}.
        name = clean_inline(wiki_text(node.name, ctx)).replace("_", " ").casefold()
        name = ctx.redirects.get(name, name)
    ctx.templates[name] += 1
    if name.startswith(("#lst", "#lsth", "#section")):
        ctx.transclusions += 1
        return ""
    if name.startswith("#"):
        branch = parser_function(node)
        return wiki_text(branch, ctx) if branch is not None else ""
    head, colon, rest = str(node.name).partition(":")
    if colon and head.strip().casefold() in {"lc", "uc", "ucfirst", "lcfirst"}:
        text = clean_inline(wiki_text(mw.parse(rest), ctx))
        return {"lc": text.lower(), "uc": text.upper(), "ucfirst": text[:1].upper() + text[1:],
                "lcfirst": text[:1].lower() + text[1:]}[head.strip().casefold()]
    if name in DROP_TEMPLATES or NAVIGATION.search(name) or name.startswith(("int:", "#ev")):
        return ""
    positional, named = split_params(node)

    def arg(number, key=None):
        value = positional.get(number)
        if value is None and key:
            value = named.get(key)
        return inline(value, ctx) if value is not None else ""

    if name == "icon":
        key = re.sub(r"[_\s]+", " ", arg(1).casefold()).strip()
        return icon_text(key, ctx, following_text(nodes, index), preceding_text(nodes, index)) if key else ""
    if name == "!":
        return "|"
    if name == "!!":
        return "||"
    if name == "=":
        return "="
    if name in {"pagename", "pagenamee", "fullpagename"}:
        return ctx.title
    if name == "color":
        return inline(positional[max(positional)], ctx) if positional else ""
    if name in INLINE_TEMPLATES:
        return wiki_text(positional[min(positional)], ctx).strip() if positional else ""
    if name in {"flag", "flagcountry"}:
        return "" if arg(2) == "0" else (arg(2) or arg(1))
    if name == "mflag":
        return "" if arg(3) == "0" else arg(2)
    if name in {"hover box", "hoverbox"}:
        tip, text = arg(1), arg(2)
        return f"{text} ({tip})" if tip and text else text or tip
    if name in {"nitooltip", "navicon", "inf", "cav", "art", "startup"}:
        return arg(2) or arg(1)
    if name == "desc":
        return "\n" + (arg(2, "desc") or arg(1)) + "\n"
    if name in {"iconbox", "disaster"}:
        title, text = arg(1), arg(2)
        return f"\n{title}: {text}\n" if text else title
    if name == "pips":
        kind = {"off": " offensive", "def": " defensive"}.get(arg(2), "")
        return f"{arg(1) or '1'}{kind} pips"
    if name == "effect":
        return f"{arg(2)} {arg(4) or arg(3)}".strip()
    if name == "dlc-only":
        return f"{arg(2)} {arg(1)} (DLC only)".strip()
    if name == "di":
        return arg(1).upper()
    if name == "opinion modifier":
        key = arg(1)
        label, details = ctx.opinions.get(key.casefold(), (f"“{key}”", ""))
        return label if arg(2) == "0" or not details else f"{label} {details}"
    if name == "influence modifier":
        estate = arg(1, "estate")
        loyalty = arg(4, "loyalty")
        lines = [f"The {estate} estate of {named.get('country') and inline(named['country'], ctx) or 'the country'}:"]
        if loyalty:
            verb = "loses" if loyalty.startswith(("-", "−")) else "gains"
            lines.append(f"* {verb} {loyalty.lstrip('+-−')} loyalty.")
        lines.append(f"* gets the influence modifier “{arg(2, 'name')}” for "
                     f"{inline(named.get('years'), ctx) or '15'} years, which grants {arg(3, 'influence')} influence.")
        return "\n" + "\n".join(lines) + "\n"
    if name == "is free or tributary trigger":
        verb = "are" if arg(0, "pl") == "yes" else "is"
        return f"{verb} not a subject nation other than a tributary state or a cultural influenced state."
    if name == "add stability or adm power":
        who = arg(1) or "the country"
        plural = arg(0, "pl") == "yes"
        return (f"If {who} {'have' if plural else 'has'} a stability of less than +3,\n"
                f"* then {'they gain' if plural else 'it gains'} 1 stability,\n"
                f"* else {'they gain' if plural else 'it gains'} 50 administrative power.\n")
    if name == "rtr":
        return rtr_row(positional, ctx)
    if name == "regions table":
        return "\n" + block(named.get("rows"), ctx) + "\n"
    if name == "culture":
        return f"\n* {arg(1)} {arg(2)}".rstrip() + "\n"
    if name == "option":
        lines = [f"Option: {arg(0, 'option_text')}"]
        trigger = block(named.get("trigger"), ctx)
        if trigger:
            lines.append("Always enabled" if trigger == "always" else f"Enabled if: {trigger}")
        effect = block(named.get("effect"), ctx)
        if effect:
            lines.append(effect)
        return "\n" + "\n".join(lines) + "\n"
    if name == "collapse list":
        return "\n" + block(named.get("type"), ctx) + "\n" + block(named.get("body"), ctx) + "\n"
    if name == "bonus table":
        return f"(bonus table: {arg(1)})"
    if name in BLOCK_TEMPLATES:
        return named_block(node, ctx, ("event_name", "decision_name", "name", "title", "id", "event_id",
                                       "decision_id", "event_text", "decision_text", "desc"))
    body = ctx.bodies.get(name)
    if body is not None and ctx.depth < 4:
        values = {str(parameter.name).strip(): str(parameter.value).strip() for parameter in node.params}
        ctx.depth += 1
        try:
            text = wiki_text(mw.parse(substitute(mw.parse(body), values)), ctx)
        finally:
            ctx.depth -= 1
        ctx.expanded[name] += 1
        return text
    ctx.unhandled[name] += 1
    return generic_template(node, ctx)


def parser_function(node):
    """Pick the branch of #if, #ifeq or #switch; other parser functions render as nothing."""
    function, _, first = str(node.name).partition(":")
    function = function.strip().casefold()
    params = [parameter.value if not parameter.showkey else mw.parse(f"{parameter.name}={parameter.value}")
              for parameter in node.params]
    first = first.strip()
    if function == "#if":
        index = 0 if first else 1
        return params[index] if index < len(params) else None
    if function == "#ifeq":
        if not params:
            return None
        index = 1 if first == str(params[0]).strip() else 2
        return params[index] if index < len(params) else None
    if function == "#switch":
        key, matched, default = first.casefold(), False, None
        for parameter in node.params:
            if not parameter.showkey:
                if str(parameter.value).strip().casefold() == key:
                    matched = True
                default = parameter.value
                continue
            case = str(parameter.name).strip().casefold()
            if matched or case == key:
                return parameter.value
            if case == "#default":
                default = parameter.value
        return default
    return None


def substitute(code, values):
    """Wikitext of a template body with {{{parameters}}} replaced by the call's values."""
    out = []
    for node in code.nodes:
        if isinstance(node, mw.nodes.Argument):
            key = substitute(node.name, values).strip()
            if key in values:
                out.append(values[key])
            elif node.default is not None:
                out.append(substitute(node.default, values))
        elif isinstance(node, mw.nodes.Template):
            out.append("{{" + substitute(node.name, values) + "".join(
                "|" + (substitute(parameter.name, values) + "=" if parameter.showkey else "")
                + substitute(parameter.value, values) for parameter in node.params) + "}}")
        elif isinstance(node, mw.nodes.Wikilink):
            out.append("[[" + substitute(node.title, values)
                       + ("|" + substitute(node.text, values) if node.text is not None else "") + "]]")
        elif isinstance(node, mw.nodes.Tag) and node.contents is not None and not node.self_closing:
            if node.wiki_markup:
                out.append(str(node.wiki_markup) + substitute(node.contents, values)
                           + str(node.closing_wiki_markup or ""))
            else:
                attributes = "".join(str(attribute) for attribute in node.attributes)
                out.append(f"<{node.tag}{attributes}>" + substitute(node.contents, values) + f"</{node.closing_tag}>")
        else:
            out.append(str(node))
    return "".join(out)


def template_body(text):
    """Transcluded part of a template page."""
    only = re.findall(r"<onlyinclude>(.*?)</onlyinclude>", text, re.S)
    if only:
        return "".join(only)
    text = re.sub(r"<noinclude>.*?(?:</noinclude>|$)", "", text, flags=re.S)
    return re.sub(r"</?includeonly>", "", text).strip()


def table_text(tag, ctx):
    """Render a wiki or HTML table as 'Header: value; ...' lines, one per row."""
    ctx.rendered_tables += 1
    rows, caption = [], ""
    loose = []
    for node in tag.contents.nodes if tag.contents is not None else ():
        if not isinstance(node, mw.nodes.Tag):
            continue
        kind = str(node.tag).strip().casefold()
        if kind == "tr":
            if loose:
                rows.append(loose)
                loose = []
            rows.append([cell for cell in node.contents.nodes if isinstance(cell, mw.nodes.Tag)
                         and str(cell.tag).strip().casefold() in {"td", "th"}])
        elif kind in {"td", "th"}:
            if str(node.wiki_markup or "").startswith("|+"):
                caption = inline(node.contents, ctx)
            else:
                loose.append(node)
        elif kind == "caption":
            caption = inline(node.contents, ctx)
    if loose:
        rows.append(loose)

    def span(cell, key):
        try:
            return max(1, min(50, int(str(cell.get(key).value).strip().strip('"'))))
        except (ValueError, AttributeError):
            return 1

    headers, lines, carry = [], [], {}
    body_started = False
    for row in rows:
        if not row:
            continue
        cells = [(str(cell.tag).strip().casefold(), clean_block(wiki_text(cell.contents, ctx))
                  .replace("\n", "; ") if cell.contents is not None else "",
                  span(cell, "colspan") if cell.has("colspan") else 1,
                  span(cell, "rowspan") if cell.has("rowspan") else 1) for cell in row]
        if not body_started and all(kind == "th" for kind, *_ in cells):
            expanded = []
            for _, text, cols, _ in cells:
                expanded.extend([text] * cols)
            if headers:
                headers = [" ".join(dict.fromkeys(part for part in (old, new) if part))
                           for old, new in zip(headers + [""] * (len(expanded) - len(headers)),
                                               expanded + [""] * (len(headers) - len(expanded)))]
            else:
                headers = expanded
            continue
        body_started = True
        values, column = [], 0
        queue = list(cells)
        while queue or column in carry:
            if column in carry:
                text, left = carry[column]
                values.append(text)
                if left <= 1:
                    del carry[column]
                else:
                    carry[column] = (text, left - 1)
                column += 1
                continue
            _, text, cols, rows_left = queue.pop(0)
            for offset in range(cols):
                values.append(text if offset == 0 else "")
                if rows_left > 1:
                    carry[column] = (text if offset == 0 else "", rows_left - 1)
                column += 1
        if headers:
            pairs = [(headers[i] if i < len(headers) else "", value) for i, value in enumerate(values)]
            line = "; ".join(f"{head}: {value}" if head and head != value else value
                             for head, value in pairs if value)
        else:
            line = " | ".join(value for value in values if value)
        if line:
            lines.append(line)
    if not lines and headers:
        lines.append(" | ".join(head for head in headers if head))
    return "\n".join(([caption] if caption else []) + lines)


def extract_wiki_tables(text, tables):
    """Move top-level wiki tables out of the page; markup inside them can swallow later headings."""
    out, current, depth = [], [], 0
    for line in text.splitlines(keepends=True):
        stripped = line.lstrip(" \t:")
        marker = stripped[:2]
        if marker == "{|":
            depth += 1
            current.append(stripped)
            continue
        if depth:
            if marker == "|}":
                depth -= 1
                rest = stripped[2:]
                current.append("|}\n")
                if not depth:
                    tables.append("".join(current))
                    current = []
                    out.append(TABLE_MARK.format(len(tables) - 1) + rest)
                continue
            current.append(line)
        else:
            out.append(line)
    if current:
        tables.append("".join(current) + "\n|}\n")
        out.append(TABLE_MARK.format(len(tables) - 1) + "\n")
    return "".join(out)


def outside_wiki_tables(text):
    # Kept for callers of the pilot importer: yields the page without its tables.
    yield from TABLE_REF.sub("", extract_wiki_tables(text, [])).splitlines(keepends=True)


def expand_tables(text, ctx, depth=0):
    def replace(match):
        number = int(match[1])
        if number >= len(ctx.tables) or depth > 3:
            return ""
        rendered = wiki_text(mw.parse(ctx.tables[number]), ctx)
        return "\n" + expand_tables(rendered, ctx, depth + 1) + "\n"
    return TABLE_REF.sub(replace, text)


def dlc_note(args, ctx):
    names = []
    for value in args:
        code = clean_inline(value).casefold()
        if not code or "=" in code:
            continue
        names.append(ctx.icons.get(code, value))
    return "DLC: " + ", ".join(names) if names else None


def xml_sections(text, ctx=None):
    ctx = ctx or Render()
    article_version = None
    sections = [Section()]
    anchors = Counter()
    stack = []
    for code in mw.parse(extract_wiki_tables(text, ctx.tables)).get_sections(flat=True, include_headings=True):
        if not code.nodes or not isinstance(code.nodes[0], mw.nodes.Heading):
            section = sections[0]
        else:
            heading = code.nodes[0]
            title = clean_inline(wiki_text(heading.title, ctx))
            anchor = title.replace(" ", "_")
            anchors[anchor] += 1
            if anchors[anchor] > 1:
                anchor += f"_{anchors[anchor]}"
            while stack and stack[-1][0] >= heading.level:
                stack.pop()
            stack.append((heading.level, title))
            section = Section(title, anchor, level=heading.level, path=" > ".join(item[1] for item in stack))
            section.anchors = [template_args(node)[0] for node in heading.title.filter_templates()
                               if template_name(node) == "anchor" and template_args(node)]
            sections.append(section)
            code.remove(heading)
        for template in code.filter_templates(recursive=True):
            name = template_name(template, ctx)
            if name not in {"version", "sversion", "expansion", "anchor"}:
                continue
            args = template_args(template)
            if not args:
                continue
            if name == "version" and section is sections[0]:
                article_version = version_label(args[0]) or article_version
                ctx.article_version_label = clean_inline(re.sub(r"<!--.*?-->", "", args[0], flags=re.S))
            elif name in {"sversion", "version"}:
                section.version = version_label(args[0]) or section.version
            elif name == "expansion":
                note = dlc_note(args, ctx)
                if note:
                    section.dlc_notes.append(note)
            elif name == "anchor":
                section.anchors.extend(args)
        for number in TABLE_REF.findall(str(code)):
            section.anchors.extend(clean_inline(name) for name in TABLE_ANCHOR.findall(ctx.tables[int(number)]))
        section.lines = expand_tables(wiki_text(code, ctx), ctx).splitlines()
    return article_version, sections


def split_text(body, limit=MAX_TEXT):
    """Split at line (paragraph, list item, table row) boundaries; cut overlong lines at sentences."""
    if len(body) <= limit:
        return [body]
    pieces = []
    for line in body.split("\n"):
        while len(line) > limit:
            cut = max(line.rfind(". ", 0, limit), line.rfind("; ", 0, limit))
            cut = cut + 1 if cut > limit // 2 else limit
            pieces.append(line[:cut].strip())
            line = line[cut:].strip()
        if line:
            pieces.append(line)
    parts, current, size = [], [], 0
    for piece in pieces:
        if current and size + len(piece) + 1 > limit:
            carry = [current.pop()] if len(current) > 1 and current[-1].endswith(":") else []
            parts.append("\n".join(current))
            current, size = carry, sum(len(item) + 1 for item in carry)
        current.append(piece)
        size += len(piece) + 1
    if current:
        parts.append("\n".join(current))
    return parts


def article_records(title, pageid, revid, source_kind, sections, article_version,
                    archive_url=None, revision_timestamp=None, license_name=None, extra=None):
    slug = title.replace(" ", "_")
    source_url = WIKI + quote(slug, safe="/:")
    revision_url = WIKI + "index.php?" + urlencode({"title": slug, "oldid": revid})
    extra = extra or {}
    for index, section in enumerate(sections):
        if section.heading.casefold() in EXCLUDED_SECTIONS:
            continue
        body = clean_block("\n".join(section.lines))
        if not body:
            continue
        fragment = "#" + quote(section.anchor) if section.anchor else ""
        version = section.version or article_version
        prefix = section.path + "\n" if " > " in section.path else ""
        for part, text in enumerate(split_text(body, MAX_TEXT - len(prefix))):
            yield {
                "chunk_id": f"{pageid}:{revid}:{index}" + (f".{part}" if part else ""),
                "pageid": pageid, "revid": revid,
                "title": title, "heading": section.heading, "text": prefix + text,
                "source_url": source_url + fragment, "revision_url": revision_url + fragment,
                "citation_url": (archive_url + fragment) if source_kind == "html" and archive_url else revision_url + fragment,
                "archive_url": archive_url, "revision_timestamp": revision_timestamp,
                "article_version": article_version, "reported_game_version": section.version,
                "dlc_notes": list(dict.fromkeys(section.dlc_notes)), "wiki_import_format": source_kind,
                "license": license_name, "license_url": LICENSE_URL if license_name else None,
                "heading_path": section.path, "part": part, "stale": is_stale(version),
                "section_anchors": [section.anchor, *section.anchors] if section.anchor else [],
                **extra,
            }


@contextmanager
def xml_stream(path):
    with path.open("rb") as handle:
        if path.suffix.lower() == ".zst":
            with zstandard.ZstdDecompressor().stream_reader(handle) as stream:
                yield stream
        else:
            yield handle


def normal_title(title):
    title = re.sub(r"[_\s]+", " ", unquote(title)).strip().lstrip(":")
    return title[:1].upper() + title[1:]


def redirect_target(text, fallback):
    match = REDIRECT.search(text or "")
    target = match[1] if match else (fallback or "")
    title, _, fragment = target.partition("#")
    return normal_title(title), fragment.strip()


@dataclass
class Dump:
    articles: list = field(default_factory=list)
    redirects: dict = field(default_factory=dict)
    templates: dict = field(default_factory=dict)
    template_redirects: dict = field(default_factory=dict)
    bodies: dict = field(default_factory=dict)
    pages: int = 0


def read_dump(path):
    """Read namespace-0 articles and redirects plus the template pages needed for rendering."""
    dump = Dump()
    with xml_stream(path) as stream:
        events = ET.iterparse(stream, events=("start", "end"))
        _, root = next(events)
        if root.tag.rsplit("}", 1)[-1] != "mediawiki":
            raise ValueError(f"{path}: oczekiwano eksportu MediaWiki.")
        for event, page in events:
            if event != "end" or page.tag.rsplit("}", 1)[-1] != "page":
                continue
            dump.pages += 1
            namespace = page.findtext("{*}ns")
            if namespace in {"0", "10"}:
                title = page.findtext("{*}title", "")
                redirect = page.find("{*}redirect")
                revisions = [rev for rev in page.findall("{*}revision") if rev.findtext("{*}text") is not None]
                latest = max(revisions, key=lambda rev: (rev.findtext("{*}timestamp", ""),
                                                        int(rev.findtext("{*}id")))) if revisions else None
                text = latest.findtext("{*}text") if latest is not None else ""
                if namespace == "0" and redirect is not None:
                    dump.redirects[title] = redirect_target(text, redirect.get("title"))
                elif namespace == "0" and latest is not None and text:
                    dump.articles.append({"title": title, "pageid": int(page.findtext("{*}id")),
                                          "revid": int(latest.findtext("{*}id")),
                                          "timestamp": latest.findtext("{*}timestamp"), "text": text})
                elif namespace == "10":
                    name = title.split(":", 1)[-1].replace("_", " ").casefold()
                    if redirect is not None:
                        target = redirect_target(text, redirect.get("title"))[0].split(":", 1)[-1]
                        dump.template_redirects[name] = target.casefold()
                    elif name.startswith("icon/") or name in {"opinion modifier"}:
                        dump.templates[name] = text
                    else:
                        body = template_body(text)
                        if len(body) <= 1500 and not EXPAND_BLOCKERS.search(body):
                            dump.bodies[name] = body
            root.remove(page)
    return dump


def switch_cases(text):
    """Map the case keys of the first #switch in a template body to their Wikicode values."""
    for node in mw.parse(text).ifilter_templates(recursive=True):
        if str(node.name).strip().casefold().startswith("#switch"):
            cases, pending = {}, []
            for parameter in node.params:
                if parameter.showkey:
                    for key in pending + [str(parameter.name)]:
                        cases.setdefault(re.sub(r"\s+", " ", key).strip().casefold(), parameter.value)
                    pending = []
                else:
                    pending.append(str(parameter.value))
            return cases
    return {}


def icon_label(value):
    for link in value.ifilter_wikilinks(recursive=True):
        if not str(link.title).strip().casefold().startswith(("file:", "image:")):
            continue
        options = [part.strip() for part in re.sub(r"\{\{\{[^{}]*\}\}\}", "", str(link.text or "")).split("|")]
        alt = [part for part in options if part and "=" not in part and "{{{" not in part
               and not re.fullmatch(r"\d*x?\d+px", part)]
        if alt:
            return clean_inline(alt[0])
        target = next((part[5:] for part in options if part.startswith("link=")), "")
        title, _, fragment = target.partition("#")
        return clean_inline((fragment or title).replace("_", " "))
    return ""


def template_data(dump):
    """Icon labels, opinion modifier texts and template redirects shared with the worker processes."""
    redirects = dict(dump.template_redirects)
    icons = {}
    for name, text in dump.templates.items():
        if name.startswith("icon/"):
            for key, value in switch_cases(text).items():
                if key != "#default":
                    label = icon_label(value)
                    if label:
                        icons[key] = label
    ctx = Render(icons=icons, redirects=redirects)
    opinions = {}
    for key, value in switch_cases(dump.templates.get("opinion modifier", "")).items():
        text = clean_inline(wiki_text(value, ctx))
        label, _, details = text.partition(" (")
        opinions[key] = (label.strip(), ("(" + details).strip() if details else "")
    return {"icons": icons, "opinions": opinions, "redirects": redirects, "bodies": dump.bodies}


def page_kind(title, categories, text):
    lowered = title.casefold()
    names = {category.casefold() for category in categories}
    if lowered.startswith("patch "):
        return "patch_notes"
    if lowered.endswith(" events") or "events" in names:
        return "events"
    if lowered.endswith(" missions") or "missions" in names:
        return "missions"
    if "decisions" in names or lowered.endswith(" decisions"):
        return "decisions"
    if "modding" in names:
        return "modding"
    if "achievements" in names or re.search(r"\{\{\s*achievement infobox", text, re.I):
        return "achievement"
    if re.search(r"\{\{\s*country\s*\|", text, re.I):
        return "country"
    if lowered.startswith("list of"):
        return "list"
    if "guides" in names or lowered.endswith(" guide"):
        return "guide"
    return "article"


_DATA = {}


def init_worker(data):
    _DATA.clear()
    _DATA.update(data)


def convert_article(job):
    """Render one article; returns its records and counters (runs in a worker process)."""
    page, archive_url, license_name = job
    ctx = Render(icons=_DATA.get("icons", {}), opinions=_DATA.get("opinions", {}),
                 redirects=_DATA.get("redirects", {}), bodies=_DATA.get("bodies", {}), title=page["title"])
    categories = list(dict.fromkeys(clean_inline(re.sub(r"[‎‏]", "", name)).replace("_", " ")
                                    for name in CATEGORY.findall(page["text"])))
    kind = page_kind(page["title"], categories, page["text"])
    article_version, sections = xml_sections(page["text"], ctx)
    tags = list(dict.fromkeys(categories + ([kind] if kind != "article" else [])))
    extra = {"categories": categories, "tags": tags, "page_kind": kind,
             "article_version_label": ctx.article_version_label, "article_stale": is_stale(article_version)}
    records = list(article_records(page["title"], page["pageid"], page["revid"], "xml", sections, article_version,
                                   archive_url, page["timestamp"], license_name, extra))
    lines = [line for record in records for line in record["text"].splitlines()]
    size = sum(len(line) for line in lines)
    status = "ok"
    if size < 250:
        status = "too_short"
    elif size < 1500 and not any(len(line) > 80 and not line.startswith(("*", "#", ":", ";")) for line in lines):
        status = "list_stub"
    return {"title": page["title"], "status": status, "records": records,
            "templates": ctx.templates, "unhandled": ctx.unhandled, "expanded": ctx.expanded,
            "tables": ctx.rendered_tables,
            "transclusions": ctx.transclusions, "article_version": article_version,
            "version_label": ctx.article_version_label}


def skip_reason(page, mod_roots):
    title = page["title"]
    lowered = title.casefold()
    root = lowered.split("/", 1)[0]
    if lowered in SITE_PAGES or root in SITE_PAGES:
        return "site_page"
    if lowered in OTHER_GAMES:
        return "other_game"
    if root in mod_roots:
        return "mod"
    if lowered.endswith("(disambiguation)") or DISAMBIGUATION.search(page["text"]):
        return "disambiguation"
    patch = PATCH.match(title)
    if patch and (int(patch[1]), int(patch[2])) < STALE_BEFORE:
        return "old_patch_notes"
    return None


def fragment_key(text):
    text = unquote(re.sub(r"\.([0-9A-F]{2})", r"%\1", text)) if re.search(r"\.[0-9A-F]{2}", text) else text
    return re.sub(r"[_\s]+", " ", text).strip().casefold()


def text_position(texts, key):
    """Index of the first chunk where `key` starts a line (else appears anywhere)."""
    anywhere = None
    for number, text in enumerate(texts):
        start = text.find(key)
        while start >= 0:
            if text[max(0, start - 3):start].strip(" *#:;") in {"", "\n"} or text[start - 1:start] == "\n":
                return number
            if anywhere is None:
                anywhere = number
            start = text.find(key, start + 1)
    return anywhere


def resolve(redirects, title, hops=5):
    fragment = ""
    while title in redirects and hops:
        title, step_fragment = redirects[title]
        fragment = step_fragment or fragment
        hops -= 1
    return title, fragment


def attach_aliases(results, redirects, stats, skipped_titles=()):
    """Copy redirect titles into `aliases` (and lead or section `tags`) of the target records."""
    by_title = {result["title"]: result for result in results}
    by_key = {title.casefold(): result for title, result in by_title.items()}
    skipped_keys = {title.casefold() for title in skipped_titles}
    folded = {}
    counts = Counter()
    for alias, _ in redirects.items():
        target, fragment = resolve(redirects, alias)
        result = by_title.get(target) or by_key.get(target.casefold())
        if result is None:
            counts["to_skipped_article" if target.casefold() in skipped_keys else "unresolved"] += 1
            continue
        if result["status"] != "ok" or not result["records"]:
            counts["to_skipped_article"] += 1
            continue
        records = result["records"]
        if alias.casefold() == result["title"].casefold():
            counts["same_as_title"] += 1
            continue
        chosen = records
        if fragment:
            key = fragment_key(fragment)
            chosen = [record for record in records
                      if key in {fragment_key(anchor) for anchor in record["section_anchors"]}
                      or key == fragment_key(record["heading"])]
            if chosen:
                counts["to_section"] += 1
            else:
                # Anchors of boxes and table rows are not headings: find the chunk naming the fragment.
                texts = folded.setdefault(result["title"], [record["text"].casefold() for record in records])
                chosen = [records[number]] if (number := text_position(texts, key)) is not None else []
                counts["to_chunk_by_text" if chosen else "section_not_found"] += 1
            if not chosen:
                chosen = records[:1]
        else:
            counts["to_article"] += 1
        tagged = chosen if fragment else records[:1]
        for record in chosen:
            record.setdefault("aliases", [])
            if alias not in record["aliases"]:
                record["aliases"].append(alias)
        for record in tagged:
            if alias not in record["tags"]:
                record["tags"] = [*record["tags"], alias]
        counts["mapped"] += 1
    stats["redirects"] = {"total": len(redirects), **counts}


def import_dump(path, pages=None, archive_url=None, license_name=None, workers=1, stats=None):
    """Import the selected (or all) namespace-0 articles; returns records and fills `stats`."""
    stats = {} if stats is None else stats
    started = time.perf_counter()
    dump = read_dump(path)
    data = template_data(dump)
    stats["timing_read_s"] = round(time.perf_counter() - started, 2)
    mod_roots = {page["title"].casefold().split("/", 1)[0] for page in dump.articles if MOD_PAGE.search(page["text"])}
    skipped = Counter()
    jobs = []
    if pages is not None:
        wanted = {title.replace("_", " ").casefold() for title in pages}
        selected = [page for page in dump.articles if page["title"].casefold() in wanted]
        missing = wanted - {page["title"].casefold() for page in selected}
        if missing:
            raise ValueError("W eksporcie brakuje treści artykułów: " + ", ".join(sorted(missing)))
    else:
        selected = []
        for page in dump.articles:
            reason = skip_reason(page, mod_roots)
            if reason:
                skipped[reason] += 1
            else:
                selected.append(page)
    jobs = [(page, archive_url, license_name) for page in selected]
    convert_started = time.perf_counter()
    if workers > 1 and len(jobs) > 1:
        # Largest pages first keeps the worker processes evenly loaded.
        order = sorted(range(len(jobs)), key=lambda number: -len(jobs[number][0]["text"]))
        with ProcessPoolExecutor(max_workers=workers, initializer=init_worker, initargs=(data,)) as pool:
            done = dict(zip(order, pool.map(convert_article, [jobs[number] for number in order], chunksize=2)))
        results = [done[number] for number in range(len(jobs))]
    else:
        init_worker(data)
        results = [convert_article(job) for job in jobs]
    stats["timing_convert_s"] = round(time.perf_counter() - convert_started, 2)
    for result in results:
        if pages is not None:
            result["status"] = "ok" if result["records"] else "empty"
        elif result["status"] != "ok":
            result["records"] = []
    alias_started = time.perf_counter()
    selected_titles = {page["title"] for page in selected}
    attach_aliases(results, dump.redirects, stats,
                   [page["title"] for page in dump.articles if page["title"] not in selected_titles])
    stats["timing_aliases_s"] = round(time.perf_counter() - alias_started, 2)
    templates, unhandled, expanded = Counter(), Counter(), Counter()
    versions = Counter()
    for result in results:
        templates.update(result["templates"])
        unhandled.update(result["unhandled"])
        expanded.update(result["expanded"])
        versions[result["version_label"] or "none"] += 1
        if result["status"] != "ok":
            skipped[result["status"]] += 1
    records = [record for result in results for record in result["records"]]
    for record in records:
        del record["section_anchors"]
    imported = [result for result in results if result["status"] == "ok"]
    lengths = [len(record["text"]) for record in records]
    stats.update({
        "dump_pages": dump.pages, "namespace0_articles": len(dump.articles),
        "articles_imported": len(imported), "chunks": len(records),
        "skipped_by_reason": dict(skipped.most_common()),
        "split_chunks": sum(record["part"] > 0 for record in records),
        "chunk_chars": {"max": max(lengths, default=0), "mean": round(sum(lengths) / len(lengths), 1) if lengths else 0},
        "stale_articles": sum(bool(result["records"]) and result["records"][0]["article_stale"] for result in imported),
        "stale_chunks": sum(record["stale"] for record in records),
        "chunks_with_aliases": sum(bool(record.get("aliases")) for record in records),
        "tables_rendered": sum(result["tables"] for result in results),
        "transclusions_skipped": sum(result["transclusions"] for result in results),
        "article_version_labels": dict(versions.most_common(30)),
        "page_kinds": dict(Counter(result["records"][0]["page_kind"] for result in imported
                                   if result["records"]).most_common()),
        "top_templates": dict(templates.most_common(40)),
        "top_unhandled_templates": dict(unhandled.most_common(40)),
        "top_expanded_templates": dict(expanded.most_common(25)),
        "template_bodies_available": len(data["bodies"]),
        "icon_labels": len(data["icons"]), "opinion_modifiers": len(data["opinions"]),
        "workers": workers,
    })
    return records


def from_xml(path, pages, archive_url, license_name, workers=1, stats=None):
    yield from import_dump(path, pages, archive_url, license_name, workers, stats)


def html_sections(content):
    article_version = None
    sections = [Section()]
    for element in content.find_all(recursive=False):
        classes = set(element.get("class", []))
        if classes & HTML_SKIP:
            continue
        heading = element
        if "mw-heading" in classes:
            heading = element.find(re.compile(r"^h[1-6]$")) or element
        if re.fullmatch(r"h[1-6]", heading.name):
            label = heading.select_one(".mw-headline") or heading
            sections.append(Section(label.get_text(" ", strip=True), label.get("id") or heading.get("id", "")))
            continue
        section = sections[-1]
        if classes & HTML_METADATA:
            note = element.get_text(" ", strip=True)
            if "last verified for version" in note.casefold():
                if section is sections[0] and "older sections" in note.casefold():
                    article_version = version_label(note)
                else:
                    section.version = version_label(note)
            elif "dlc" in note.casefold():
                section.dlc_notes.append(note)
        elif element.name == "table":
            for row in element.select("tr"):
                cells = row.find_all(["th", "td"], recursive=False)
                if cells and row.find_parent("table") is element:
                    section.lines.append(" | ".join(cell.get_text(" ", strip=True) for cell in cells))
        elif element.name in {"ul", "ol", "dl"}:
            section.lines.extend(item.get_text(" ", strip=True) for item in element.find_all(recursive=False))
        elif element.name in {"p", "div", "blockquote", "pre"}:
            section.lines.append(element.get_text(" ", strip=True))
    return article_version, sections



def from_html(path):
    from bs4 import BeautifulSoup

    raw = path.read_text(encoding="utf-8-sig")
    page = BeautifulSoup(raw, "html.parser")
    content = page.select_one("#mw-content-text > .mw-parser-output")
    title = page.select_one("#firstHeading")
    pageid = re.search(r'"wgArticleId"\s*:\s*([1-9]\d*)', raw)
    revid = re.search(r'"wgRevisionId"\s*:\s*([1-9]\d*)', raw)
    origin = page.select_one(f'.printfooter a[href^="{WIKI}"], link[rel="canonical"][href^="{WIKI}"]')
    snapshot = WAYBACK.search(raw)
    if not all((content, title, pageid, revid, origin or snapshot)):
        raise ValueError(f"{path}: brak treści lub metadanych artykułu EU4 Wiki.")
    for node in content.select(".mw-editsection, sup.reference, script, style, figure, .navbox"):
        node.decompose()
    license_link = page.select_one("#footer-info-copyright a")
    archive_url = f"https://web.archive.org/web/{snapshot[2]}/{snapshot[1]}" if snapshot else None
    article_version, sections = html_sections(content)
    for record in article_records(title.get_text(" ", strip=True), int(pageid[1]), int(revid[1]), "html", sections,
                                  article_version, archive_url,
                                  license_name=license_link.get_text(" ", strip=True) if license_link else None):
        del record["section_anchors"]
        yield record


def stats_path(output):
    return output.with_name(output.name.removesuffix(".jsonl") + ".stats.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--xml", type=Path, help="Eksport MediaWiki .xml lub .xml.zst")
    sources.add_argument("--html", nargs="+", type=Path, help="Zapisane artykuły EU4 Wiki")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--page", nargs="+", help="Tytuły artykułów do wybrania z XML")
    selection.add_argument("--all", action="store_true", help="Wszystkie artykuły z przestrzeni głównej XML")
    parser.add_argument("--archive-url", help="Adres archiwum źródłowego dla XML")
    parser.add_argument("--license", help="Nazwa licencji podana w metadanych eksportu XML")
    parser.add_argument("--workers", type=int, default=max(1, min(8, (os.cpu_count() or 2) - 1)),
                        help="Liczba procesów przetwarzających artykuły XML")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.xml and not (args.page or args.all):
        parser.error("Import XML wymaga listy tytułów w --page albo opcji --all.")
    if args.html and (args.page or args.all or args.archive_url or args.license):
        parser.error("Opcje --page, --all, --archive-url i --license dotyczą XML.")
    started = time.perf_counter()
    stats = {}
    rows = (from_xml(args.xml, None if args.all else args.page, args.archive_url, args.license,
                     max(1, args.workers), stats) if args.xml
            else (row for path in args.html for row in from_html(path)))
    counts = Counter()
    seen = set()
    temporary = None
    try:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", delete=False,
                                         dir=args.output.parent) as handle:
            temporary = Path(handle.name)
            for row in rows:
                if row["chunk_id"] not in seen:
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                    seen.add(row["chunk_id"])
                    counts[row["title"]] += 1
        if not counts:
            raise ValueError("Brak sekcji do zapisania.")
        temporary.replace(args.output)
        if args.xml and args.all:
            stats["timing_total_s"] = round(time.perf_counter() - started, 2)
            stats["source"] = {"path": args.xml.as_posix(), "archive_url": args.archive_url, "license": args.license}
            stats_path(args.output).write_text(json.dumps(stats, ensure_ascii=False, indent=2) + "\n",
                                               encoding="utf-8")
    except (OSError, ValueError, ET.ParseError, zstandard.ZstdError) as error:
        parser.exit(1, f"Import wiki nie powiódł się. {error}\n")
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print(f"Zapisano {sum(counts.values())} sekcji z {len(counts)} artykułów.", file=sys.stderr)


if __name__ == "__main__":
    main()
