"""Prawdziwa nakładka: to samo co ``python -m eu4_supporter`` (ui.app.main), plus pomiar z boku:
okno na pierwszym planie co 1 s, zrzut całego ekranu (QScreen.grabWindow) po ~18 s, geometria okien
nakładki i okna gry, a po ~22 s „Zakończ” z zasobnika (quit_requested.emit) — czyste zamknięcie."""
import ctypes
import json
import sys
import time
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, r"D:\Studia\2026-2027_Zimowy\AI-Python\Projekty\EU4\atlas-eu4")
OUT = Path(__file__).resolve().parent
SHOT_AT, QUIT_AT = 18_000, 22_000

user32 = ctypes.windll.user32
report: dict = {"foreground": [], "t0": time.time()}


def fg() -> tuple[str, int]:
    h = user32.GetForegroundWindow()
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(h, buf, 256)
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
    # tylko EU4 albo „inne okno”: tytuły innych okien bywają prywatne (przeglądarka, poczta)
    return ("EU4" if buf.value == "Europa Universalis IV" else "inne okno (nie EU4)"), pid.value


def game_rect() -> list[int] | None:
    h = user32.FindWindowW(None, "Europa Universalis IV")
    if not h:
        return None
    r = wintypes.RECT()
    user32.GetWindowRect(h, ctypes.byref(r))
    return [r.left, r.top, r.right, r.bottom]


report["foreground_before"] = fg()

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

import eu4_supporter.ui.main_window as mw  # noqa: E402

_orig_start = mw.MainWindow.start


def start(self) -> None:
    _orig_start(self)

    def sample() -> None:
        report["foreground"].append([round(time.time() - report["t0"], 1), *fg()])

    timer = QTimer(self)
    timer.timeout.connect(sample)
    timer.start(1000)
    sample()

    def shot() -> None:
        screen = QGuiApplication.primaryScreen()
        report["shot_saved"] = fg()[0] == "EU4"
        if report["shot_saved"]:  # zrzut tylko z grą na wierzchu: inaczej ekran pokazuje prywatne okna
            screen.grabWindow(0).save(str(OUT / "overlay_live.png"))
        report["screen"] = [screen.geometry().width(), screen.geometry().height(), screen.devicePixelRatio()]
        report["game_rect"] = game_rect()
        report["overlay"] = {name: {"visible": w.isVisible(), "geometry": [w.x(), w.y(), w.width(), w.height()]}
                             for name, w in self.windows().items()}
        report["status_code"] = getattr(self, "status_code", None)
        report["line_text"] = getattr(getattr(self, "line", None), "text", lambda: None)() \
            if callable(getattr(getattr(self, "line", None), "text", None)) else None

    QTimer.singleShot(SHOT_AT, shot)
    QTimer.singleShot(QUIT_AT, self.quit_requested.emit)  # jak „Zakończ” w menu zasobnika


mw.MainWindow.start = start

from eu4_supporter.ui.app import main  # noqa: E402

code = main([])
report["exit_code"] = code
report["foreground_after"] = fg()
(OUT / "overlay_live.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
sys.exit(code)
