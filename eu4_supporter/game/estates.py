"""Which estate a name means.

The game names the same estate differently by culture and religion: the burghers are "Bourgeoisie" in France and
"Merchant Guilds" in the Muslim world, the nobility are "Boyars" or "Szlachta". The player says "mieszczanie" and
the model often "Burghers", so both are matched by kind. Names as in common/estates/*.txt (game 1.37.5).

A country may have two estates of one kind (Delhi: "Ulema" and "Brahmins"). Then the kind names neither of them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from eu4_supporter.game.procedures import fold

SHOWN = {   # kind in Polish: every name the game may show for it, and the estates that replace it in India
    "duchowieństwo": (
        "Clergy", "Klirikoi", "Ogboni", "Tengbiise", "Monastic Orders", "Babaylanes", "Brahmins", "Pastors",
        "Patriarchs", "Shamans", "Gurus", "Medicine Men", "Goðar", "Rabbis", "Mobeds", "Kannushi", "Panacas", "Shizu",
        "Ulema", "Tlamacazqueh", "Yangban Scholars", "Kahuna", "Tohunga", "Taula 'Otua", "Taula Aitu", "Bete"),
    "szlachta": (
        "Nobility", "Mamluks", "Imperial Nobility", "Oyo Mesi", "Eugeneis", "Nakomse", "Chieftains", "Ümera", "Boyars",
        "Szlachta", "Timawa", "Nayaks", "Samantas", "Kshatriyas", "Qinwang", "Mansabdars", "Pakoyoq", "Almeheno'ob",
        "Tetecuhtin", "Andriana", "Amirs", "Planters", "Bushi", "Yangban Administrators", "Junkers", "Ali-i",
        "Rangatira", "'Eiki", "Ratu", "Warriors", "Mani", "Rajputs", "Marathas"),
    "mieszczanie": (
        "Burghers", "Emporoi", "Quartermasters", "Bourgeoisie", "Shangbang", "Ppolomo'ob", "Pochteca",
        "Merchant Guilds", "Vaishyas"),
    "kozacy": ("Cossacks",),
}
ASKED = {   # general words only: a local name such as "Warriors" or "Mani" means its estate just where the game shows it
    "duchowieństwo": ("clergy", "duchowieństwo", "duchowni", "kler"),
    "szlachta": ("nobility", "nobles", "szlachta", "szlachcice"),
    "mieszczanie": ("burghers", "bourgeoisie", "mieszczanie", "mieszczaństwo", "burżuazja"),
    "kozacy": ("cossacks", "kozacy"),
}
_KIND_SHOWN = {fold(name): kind for kind, names in SHOWN.items() for name in names}
_KIND_ASKED = {fold(word): kind for kind, words in ASKED.items() for word in words}

LAND_KEPT = re.compile(r"Does not lose Crown Land Share from developing provinces\.?", re.I)
LAND_KEPT_PL = ("ten stan nie traci swojej ziemi, gdy rozbudowujesz prowincje "
                "(korona zwykle wtedy zyskuje ziemię, a nie traci)")


def estate_kind(name: str) -> str | None:
    """The estate the game shows as ``name``, in Polish ("Bourgeoisie" -> "mieszczanie"); None for one we do not know."""
    return _KIND_SHOWN.get(fold(name))


def estate_pl(name: str) -> str:
    """The game's name with the Polish one: "Bourgeoisie (mieszczanie)"."""
    kind = estate_kind(name)
    return f"{name} ({kind})" if kind and fold(kind) != fold(name) else name


def estate_short(name: str, shown: Iterable[str]) -> str:
    """The Polish name alone, unless another estate of the country goes by it too."""
    kind = estate_kind(name)
    return kind if kind and [estate_kind(other) for other in shown].count(kind) == 1 else name


def meant_estates(shown: Iterable[str], asked: str) -> list[str]:
    """Which of the country's estates (``shown``, all of them) ``asked`` means: this very name, else every estate of
    that kind, else every name with these words in it. More than one is for the caller to refuse, never to pick from."""
    shown, key = list(shown), fold(asked)
    kind = _KIND_ASKED.get(key)
    return ([name for name in shown if fold(name) == key]
            or [name for name in shown if kind and estate_kind(name) == kind]
            or [name for name in shown if key and key in fold(name)])


def unclear_estate(asked: str, names: Iterable[str]) -> str:
    return f"Kilka stanów pasuje do „{asked}”: {', '.join(names)}. Podaj pełną nazwę."


def clear_effects(text: str) -> str:
    """One line of the game reads the other way round: "Does not lose Crown Land Share from developing provinces" is
    about the estate's land (script: no_estate_crownland_loss_from_developing). Developing gives land to the crown
    (common/defines.lua: ESTATE_CROWNLAND_FROM_DEV = 0.2)."""
    return LAND_KEPT.sub(LAND_KEPT_PL, text)
