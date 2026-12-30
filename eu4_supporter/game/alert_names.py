"""Names of alert icons that are not in the measured table (``procedures.ALERT_FRAMES``).

The game files do not say which icon number is which alert, so the name comes from the game's own tooltip. It is read
once per icon: a hover takes ~1 s of the player's mouse, the icons alone take none. The pair is kept for good only when
the tooltip came whole, with the game's "right-click to disable" line: another tooltip can be up at the same moment,
and a wrong name would come back in every campaign.
"""

from __future__ import annotations

import json
import logging
import re

from eu4_supporter.config import data_dir, replace_file

FILE = "alerty.json"
SIGNED = re.compile(r"right-click to (?:dismiss|disable)", re.IGNORECASE)
MAX_TRIES = 2
VARIABLE = ((re.compile(r"^.+ is ending in … months"), "The current age is ending in … months"),
            (re.compile(r"^.+ Can Be Selected"), "Church aspect Can Be Selected"))
"""Titles the game fills in (localisation ``$AGENAME$``, ``$ASPECT_LONG$``): kept without the filling, or the name learned
in the first age would come back in every later one."""

log = logging.getLogger("eu4_supporter.game.alerts")


class AlertNames:
    """Icon (its number, or the sprite name when it has none) -> the English title."""

    def __init__(self) -> None:
        self._kept: dict[str, str] | None = None
        self._session: dict[str, str] = {}
        self._tries: dict[str, int] = {}

    def get(self, icon: str) -> str:
        return self._load().get(icon) or self._session.get(icon, "")

    def wanted(self, icon: str) -> bool:
        return not self.get(icon) and self._tries.get(icon, 0) < MAX_TRIES

    def failed(self, icon: str) -> None:
        self._tries[icon] = self._tries.get(icon, 0) + 1
        log.warning("alert icon %s: no tooltip (try %d)", icon, self._tries[icon])

    def learn(self, icon: str, title: str, tooltip: str) -> None:
        title = _general(title)
        if not title or self._load().get(icon) == title:
            return
        self._session[icon] = title
        signed = bool(SIGNED.search(tooltip))
        log.info("new alert icon %s: %s%s", icon, title, "" if signed else " (title only, not kept)")
        if not signed:
            return
        self._load()[icon] = title
        path = data_dir() / FILE
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._load(), ensure_ascii=False, indent=1), encoding="utf-8")
            replace_file(tmp, path)
        except OSError:
            log.exception("alert names were not saved")

    def _load(self) -> dict[str, str]:
        if self._kept is None:
            try:
                saved = json.loads((data_dir() / FILE).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                saved = {}
            self._kept = {str(k): _general(v) for k, v in saved.items() if isinstance(v, str) and v} if isinstance(saved, dict) else {}
        return self._kept


def _general(title: str) -> str:
    title = re.sub(r"\d+", "…", title).strip()   # „ending in 5 months” is not the name
    for filled, name in VARIABLE:
        title = filled.sub(name, title)
    return title
