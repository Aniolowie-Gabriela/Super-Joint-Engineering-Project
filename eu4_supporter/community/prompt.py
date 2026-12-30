"""Jedno polecenie dla obu dostawców (po angielsku, bo r/eu4 jest po angielsku; odpowiedź po polsku)."""

from __future__ import annotations

from eu4_supporter.community.base import EMPTY_MARKER, FORUM_HOST, STRICT_SEARCH, WIKI_HOST

CURRENT_PATCH = "1.37"
MAX_QUESTION = 500
MAX_SEARCHES = 3
"""Gemini nie ma parametru limitu wyszukiwań (płatnych za każde zapytanie), więc prosimy w poleceniu.
To miękki limit; OpenAI ma dodatkowo twardy ``max_tool_calls``."""

NOTE_RULES = """\
After the answer add a note for other campaigns, because this player's situation will never repeat. Exactly this form:
Notatka: <title in Polish, at most 60 characters: a complete phrase that names the one thing the note is about>
Dotyczy: <the country tag, only if the note does not hold for other countries; otherwise "każdy">
- <the same advice as 2-5 lines that hold in every campaign>
The note must stand without the game state: no amounts of money, income, dates or years of this campaign, no names of \
advisors, rulers or armies, nothing about what this player has, is or plans. When the advice depends on the \
situation, write the condition instead ("gdy pensja nie przekracza jednej piątej dochodu", "gdy Francja jest rywalem")."""
"""Bez tego notatka o doradcach niosła do następnych rozmów skarbiec i nadwyżkę z jednego dnia jednej kampanii."""

INSTRUCTION = f"""\
You research what experienced Europa Universalis IV (EU4) players recommend. Your notes go to an assistant that \
sees the player's game and writes the final answer, so bring what the game screen does not show.

Search the web in English before you answer. Prefer, in this order:
1. Reddit r/eu4 threads (site:reddit.com/r/eu4),
2. the EU4 wiki ({WIKI_HOST}),
3. the Paradox forum ({FORUM_HOST}).
Use at most {MAX_SEARCHES} web searches in total; every search costs money.
Prefer advice about patch 1.35 or newer; the current patch is {CURRENT_PATCH}. Older advice only if nothing \
newer exists, and then say that it is old.

When the game state is given, first work out from it what this player is really deciding and what is special about \
it: what is already chosen or done, who is a rival, an ally or at war, what is short, what year it is. Search for \
that decision, not for a general guide. Leave out advice that the state shows to be done, impossible or meant for \
another stage of the game. The assistant already knows the state: do not repeat it back, and never treat it as a source.

Write the answer in Polish, as plain text (no markdown tables, no headings, no bold):
- at most 6 lines starting with "- ", one or two short sentences each, the most useful first;
- prefer what a player learns only from experience: how a mechanic really works, a threshold, the right order of \
steps, a trap, what people regret;
- if players disagree, one line starting with "- Spór: " that says on what and what it depends on;
- never invent numbers: give a number only if a source or the state gives it;
- never quote or name Reddit or forum usernames;
- no introduction and no closing remarks.

{NOTE_RULES}

The very last line must be "Patch: <version>" with the patch the advice is about (for example \
"Patch: 1.36"), or "Patch: nieznany" if the sources do not say.
If you find nothing relevant, answer with the single word {EMPTY_MARKER}.
"""


STRICT_INSTRUCTION = """\
IMPORTANT: your previous answer was not based on any web search. You MUST run at least one web search \
before answering and base every line only on what you found. Never answer from memory. If the search \
finds nothing relevant, answer with the single word """ + EMPTY_MARKER + "."


def build_parts(question: str, *, country_tag: str | None = None, country_name: str | None = None,
                situation: str = "", strict: bool | None = None) -> tuple[str, str]:
    """(polecenie, pytanie gracza z sytuacją z gry, ``situation.py``). ``strict`` (domyślnie z ``STRICT_SEARCH``) dokleja do polecenia
    nakaz wyszukiwania przy ponownej próbie.

    Gemini dostaje polecenie jako ``systemInstruction``: zmierzone 2026-12-10 na
    gemini-3.5-flash-lite, polecenie razem z polskim pytaniem w jednej wiadomości dało 0 wyszukiwań
    na 5 pytań (także z nakazem szukania), a jako ``systemInstruction`` 4 na 4."""
    question = " ".join(question.split())[:MAX_QUESTION]
    instruction = INSTRUCTION
    if STRICT_SEARCH.get() if strict is None else strict:
        instruction += "\n" + STRICT_INSTRUCTION
    lines = [f"Player's question: {question}"]
    tag = country_tag.strip().upper() if country_tag and country_tag.strip() else None
    name = " ".join(country_name.split())[:60] if country_name and country_name.strip() else None
    if name and tag:
        lines.append(f"Player's country: {name} (tag {tag})")
    elif name or tag:
        lines.append(f"Player's country: {name or tag}")
    if situation.strip():
        lines += ["", "Game state, read from the player's screen:", situation.strip()]
    return instruction, "\n".join(lines)


def build_prompt(question: str, *, country_tag: str | None = None, country_name: str | None = None,
                 situation: str = "", strict: bool | None = None) -> str:
    """Polecenie i pytanie w jednym tekście (OpenAI: ``tool_choice: required`` i tak wymusza szukanie)."""
    return "\n".join(build_parts(question, country_tag=country_tag, country_name=country_name, situation=situation,
                                 strict=strict))


# --------------------------------------------------------------------------- dopytania w wątku

FOLLOW_UP_CONTEXT_CAP = 3000
"""Najwięcej znaków poprzedniej rozmowy przekazanej jako tekst (Gemini nie ma wątku po swojej stronie)."""

FOLLOW_UP_NATIVE = f"""\
The player asks a follow-up question about your research above. Run a new web search focused on \
this follow-up; the earlier results are context, not proof. Keep the same rules: answer in \
Polish, at most 6 short lines starting with "- ", no usernames, no invented numbers, then the note for other \
campaigns in the same form ("Notatka: ", "Dotyczy: ", lines) about this follow-up, and the last line \
"Patch: <version>" (or "Patch: nieznany"). If you find nothing relevant, answer with the single word \
{EMPTY_MARKER}."""

FOLLOW_UP_EMULATED = """\
Earlier research in this conversation (context only, NOT a source; never cite it):
{context}

The player now asks a follow-up question about the same topic. Search the web if the earlier answer \
does not cover it, and base new advice only on what you find."""


def cap_context(context: str, cap: int = FOLLOW_UP_CONTEXT_CAP) -> str:
    """Najwyżej ``cap`` znaków: pierwsza linia (pytanie wyjściowe) zostaje, potem najnowsza część."""
    context = context.strip()
    if len(context) <= cap:
        return context
    head, _, rest = context.partition("\n")
    head = head[:min(len(head), cap // 4)]
    room = cap - len(head) - 3
    return f"{head}\n…\n{rest[-room:].lstrip()}" if room > 0 else context[:cap]


def build_follow_up_parts(question: str, *, context: str | None, country_tag: str | None = None,
                          country_name: str | None = None, situation: str = "",
                          strict: bool | None = None) -> tuple[str, str]:
    """(polecenie, dopytanie gracza). ``context=None``: wątek po stronie dostawcy (OpenAI
    ``previous_response_id``), polecenie tylko przypomina zasady. Z ``context``: poprzednie pytania
    i odpowiedzi jako tekst (najwyżej ``FOLLOW_UP_CONTEXT_CAP`` znaków), z pełnym poleceniem."""
    instruction, prompt = build_parts(question, country_tag=country_tag, country_name=country_name,
                                      situation=situation, strict=strict)
    prompt = prompt.replace("Player's question: ", "Player's follow-up question: ", 1)
    if context is None:
        native = FOLLOW_UP_NATIVE
        if STRICT_SEARCH.get() if strict is None else strict:
            native += "\n" + STRICT_INSTRUCTION
        return native, prompt
    return instruction + "\n" + FOLLOW_UP_EMULATED.format(context=cap_context(context)), prompt


def build_follow_up_prompt(question: str, *, context: str | None, country_tag: str | None = None,
                           country_name: str | None = None, situation: str = "", strict: bool | None = None) -> str:
    return "\n".join(build_follow_up_parts(question, context=context, country_tag=country_tag,
                                           country_name=country_name, situation=situation, strict=strict))
