"""Start programu: jedna kopia, zamykanie na prośbę instalatora, okno pierwszego startu."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

import pytest
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from eu4_supporter import setup_check
from eu4_supporter.setup_check import SetupState
from eu4_supporter.ui import app as app_mod
from eu4_supporter.ui import main_window, welcome


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def spin(qapp, done, seconds: float = 5.0) -> None:
    end = time.monotonic() + seconds
    while not done() and time.monotonic() < end:
        qapp.processEvents()
    assert done()


CLIENT = """
import sys
from PySide6.QtCore import QCoreApplication
from eu4_supporter.ui import app
core = QCoreApplication([])
print(app._already_running(sys.argv[1]), app.quit_running(sys.argv[1], timeout_s=float(sys.argv[2])))
"""


def other_program(qapp, name: str, timeout_s: float) -> str:
    """Druga kopia, potem instalator: jak naprawdę, w osobnym procesie."""
    root = Path(app_mod.__file__).parents[2]
    client = subprocess.Popen([sys.executable, "-c", CLIENT, name, str(timeout_s)], cwd=root, stdout=subprocess.PIPE, text=True)
    spin(qapp, lambda: client.poll() is not None, 20)
    return client.stdout.read().strip()


def test_second_copy_shows_the_first_and_installer_closes_it(qapp):
    name, calls = f"supporter-test-{uuid.uuid4()}", []
    server = app_mod.listen(name, lambda: calls.append("show"), lambda: (calls.append("quit"), server.close()))
    assert other_program(qapp, name, 10) == "True True"
    assert calls == ["show", "quit"]


def test_quit_gives_up_when_the_program_does_not_answer(qapp):
    name = f"supporter-test-{uuid.uuid4()}"
    server = app_mod.listen(name, lambda: None, lambda: None)
    assert other_program(qapp, name, 0.3) == "True False"
    server.close()


class Window(QObject):
    quit_requested = Signal()
    made: list["Window"] = []

    def check_saved_keys(self) -> None:
        pass

    def __init__(self, control, voice, speaker) -> None:
        super().__init__()
        Window.made.append(self)

    def show_overlay(self) -> None: ...
    def shutdown(self) -> None: ...
    def start(self) -> None: ...


@pytest.mark.parametrize("ready", [True, False])
def test_the_bar_appears_after_the_first_start_window(qapp, monkeypatch, ready):
    Window.made = []
    state = SetupState("ok", None, "", "ok", ready, True)
    monkeypatch.setattr(app_mod, "INSTANCE_NAME", f"supporter-test-{uuid.uuid4()}")
    monkeypatch.setattr("eu4_supporter.config.setup_logging", lambda: None)
    monkeypatch.setattr(setup_check, "use_saved_game_dir", lambda: None)
    monkeypatch.setattr(setup_check, "check", lambda: state)
    monkeypatch.setattr(welcome.Welcome.__init__, "__defaults__", (lambda: state, None))
    monkeypatch.setattr(main_window, "MainWindow", Window)
    monkeypatch.setattr(app_mod, "load_core_in_background", lambda window: QTimer.singleShot(0, qapp.quit))
    seen = []

    def finish_first_start() -> None:
        first = [w for w in qapp.topLevelWidgets() if isinstance(w, welcome.Welcome) and w.isVisible()]
        seen.append((len(first), len(Window.made)))
        for w in first:
            w.later.click()

    timer = QTimer(singleShot=True, interval=50)
    timer.timeout.connect(finish_first_start)
    timer.start()
    assert app_mod.main([]) == 0
    timer.stop()
    assert len(Window.made) == 1
    if not ready:
        assert seen == [(1, 0)]   # najpierw samo okno pierwszego startu, pasek dopiero po nim


def test_a_failed_check_does_not_block_the_start(qapp, monkeypatch):
    monkeypatch.setattr(setup_check, "use_saved_game_dir", lambda: None)
    monkeypatch.setattr(setup_check, "check", lambda: 1 / 0)
    assert app_mod.welcome_window() is None


LATE_PYDANTIC = """
import sys
{first}
from PySide6 import QtCore, QtWidgets
import pydantic._internal._validators
print("wczytany")
"""


@pytest.mark.parametrize(("first", "starts"), [
    ("import pydantic.errors", False),   # tak wyglądało to u testera: hak PySide trafia na pydantic w połowie
    ("import eu4_supporter.ui.app", True),
])
def test_the_core_loads_whatever_the_import_hook_of_pyside_meets(first, starts):
    done = subprocess.run([sys.executable, "-c", LATE_PYDANTIC.format(first=first)], capture_output=True, text=True, timeout=60)
    assert ("wczytany" in done.stdout) is starts, done.stderr[-600:]
    assert starts or "import_string" in done.stderr
