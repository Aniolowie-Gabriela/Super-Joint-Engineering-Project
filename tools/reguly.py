"""Propozycje reguł z ocen testera 1-3 z notatką, z paczki ``Supporter-test-….zip``.

    .venv\\Scripts\\python.exe tools\\reguly.py paczka.zip [druga.zip …]

Wypisuje wpisy do przejrzenia. Nic nie zmienia i nie pyta modelu: regułę dopisuje człowiek do eu4_supporter/progi.toml.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def entries(pack: Path) -> list[dict]:
    from eu4_supporter.tester import FILE
    found = []
    with ZipFile(pack) as archive:
        for line in archive.read(FILE).decode("utf-8", errors="replace").split("\n"):
            try:
                entry = json.loads(line)
            except ValueError:   # ostatnia linijka bywa ucięta
                continue
            if isinstance(entry, dict):
                found.append(entry)
    return found


def main(packs: list[str]) -> int:
    from eu4_supporter.rules import proposals
    from eu4_supporter.tester import summary
    if not packs:
        print(__doc__)
        return 2
    rows = {(r.get("session"), r["turn"]): r for pack in packs for r in summary(entries(Path(pack))) if r["turn"]}
    print(proposals(rows.values()))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
