"""Zgoda gracza na zmianę w grze, rozpoznawana kodem, nie modelem.

Liczy się tylko cała wypowiedź. „Tak, ale tańszego” to zwykłe pytanie do modelu, a „ok” po wyjaśnieniu częściej
znaczy „rozumiem” niż „zrób to”, więc samo niczego nie uruchamia.
"""

from __future__ import annotations

import re
from typing import Literal

Answer = Literal["order", "yes", "no", "soft"]
"""order: „zrób to”. yes: samo „tak”. no: odmowa. soft: „ok”, „rozumiem” — trzeba dopytać."""

_FOLD = str.maketrans("ąćęłńóśźż", "acelnoszz")
_SOFT = frozenset("ok okej okey oki dobra dobrze jasne pewnie spoko super swietnie rozumiem no aha dzieki".split())
_YES = frozenset({"tak", "tak tak", "ze tak", "tak jest", "tak prosze"})
_ORDER = frozenset({
    "zrob", "zrob to", "to zrob", "to zrob to", "to dawaj", "zrob to teraz", "zrob to wszystko", "dawaj", "wykonaj", "wykonaj to",
    "ustaw", "ustaw to", "ustaw to teraz", "ustaw to wszystko", "potwierdzam", "zgadzam sie", "zgoda",
})
_NO = frozenset({
    "nie", "nie nie", "nie rob", "nie rob tego", "nie rob nic", "nie ustawiaj", "nie ustawiaj tego", "nie zgadzam sie",
    "nie chce", "nie teraz", "jednak nie", "tak nie", "nie dzieki", "nie dziekuje", "anuluj", "anuluj to", "odrzuc",
    "zostaw", "zostaw to", "rezygnuje", "stop",
})


def consent(text: str) -> Answer | None:
    """Co gracz odpowiedział na propozycję. None: to nie jest odpowiedź, tylko nowe pytanie."""
    if "?" in text:
        return None
    words = re.findall(r"\w+", text.casefold().translate(_FOLD))
    if not words:
        return None
    if words == ["no", "tak"]:
        return "soft"
    while words and words[0] in _SOFT:
        words = words[1:]
    if not words:
        return "soft"
    while len(words) > 1 and words[0] == words[1] and words[0] in ("tak", "nie"):   # „nie, nie rób tego”
        words = words[1:]
    if " ".join(words) in _YES:
        return "yes"
    if len(words) > 1 and "prosze" in (words[0], words[-1]):
        words = words[1:] if words[0] == "prosze" else words[:-1]
    phrase = " ".join(words)
    if phrase in _NO or phrase.removeprefix("nie ") in _NO:
        return "no"
    return "order" if phrase.removeprefix("tak ") in _ORDER else None
