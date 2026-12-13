"""Start aplikacji: ``python -m eu4_supporter`` (prawdziwy rdzeń) albo ``--demo`` (atrapa)."""

from __future__ import annotations

import argparse
import importlib
import logging
import sys
import threading

from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from eu4_supporter.ui import texts, theme

log = logging.getLogger("eu4_supporter.ui.app")

INSTANCE_NAME = "EU4Supporter"


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m eu4_supporter", description=texts.APP_NAME)
    parser.add_argument("--demo", nargs="?", const="ready", choices=("ready", "no_key", "no_game"),
                        help="UI na atrapie rdzenia (bez gry i bez API); opcjonalnie stan startowy")
    parser.add_argument("--speed", type=float, default=1.0, help="tempo skryptu w trybie --demo")
    return parser.parse_args(argv)


def create_app() -> QApplication:
    """QApplication z atrybutem dla QtWebEngine (sugestie Google) i stylem Supportera."""
    app = QApplication.instance()
    if app is None:
        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        app = QApplication(sys.argv[:1])
    app.setApplicationName(texts.APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(theme.STYLESHEET)
    return app


def _already_running(name: str) -> bool:
    """Druga kopia: poproś pierwszą o pokazanie okien i zakończ."""
    socket = QLocalSocket()
    socket.connectToServer(name)
    if socket.waitForConnected(300):
        socket.write(b"show")
        socket.waitForBytesWritten(300)
        socket.disconnectFromServer()
        return True
    return False


def load_core_in_background(window) -> None:
    """Import rdzenia (anthropic, mcp) trwa kilka sekund, a ``SupporterRuntime.start`` czeka do 10 s na
    przygotowanie gry — oba poza wątkiem GUI, żeby okna od razu reagowały. Pytanie zadane w tym czasie
    czeka w UI i idzie po ``attach_control``.

    ``attach_control`` dopiero PO ``runtime.start``: wywołanie wrzucone do pętli rdzenia przed ``start``
    wykonuje się przed ``_setup`` (agent jeszcze None) i pytanie kończyło się fałszywym „Wklej klucz…”."""
    state: dict[str, object] = {}

    def load() -> None:
        try:
            state["module"] = importlib.import_module("eu4_supporter.runtime")
        except Exception as exc:  # noqa: BLE001
            log.exception("Nie można wczytać rdzenia Supportera")
            state["error"] = exc

    def start(runtime) -> None:
        try:
            runtime.start()
        except Exception as exc:  # noqa: BLE001
            log.exception("Nie można uruchomić rdzenia Supportera")
            state["error"] = exc

    worker = threading.Thread(target=load, name="supporter-import", daemon=True)
    worker.start()
    timer = QTimer(window)
    timer.setInterval(50)

    def poll() -> None:
        nonlocal worker
        if worker.is_alive():
            return
        runtime = state.get("runtime")
        if runtime is not None:   # etap 2: start skończony
            timer.stop()
            if window.loading_control is not runtime:
                return   # okno zamknięte w trakcie startu: shutdown już zamknął rdzeń
            if "error" in state:
                window.core_failed()
                return
            window.attach_control(runtime, auto_events=bool(getattr(runtime.settings, "auto_events", False)))
            return
        module = state.get("module")
        if module is None:
            timer.stop()
            window.core_failed()
            return
        try:
            runtime = module.SupporterRuntime(window.sink)
        except Exception:  # noqa: BLE001
            log.exception("Nie można utworzyć rdzenia Supportera")
            timer.stop()
            window.core_failed()
            return
        state["runtime"] = runtime
        window.loading_control = runtime   # zamknięcie w czasie startu też zamknie rdzeń
        worker = threading.Thread(target=start, args=(runtime,), name="supporter-start", daemon=True)
        worker.start()

    timer.timeout.connect(poll)
    timer.start()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    from eu4_supporter.config import setup_logging
    try:
        setup_logging()
    except OSError:
        logging.basicConfig(level=logging.INFO)

    app = create_app()
    name = INSTANCE_NAME + ("-demo" if args.demo else "")
    if _already_running(name):
        return 0
    QLocalServer.removeServer(name)
    server = QLocalServer()
    server.listen(name)

    from eu4_supporter.ui.main_window import MainWindow

    if args.demo:
        from eu4_supporter.ui.demo import FakeControl
        control = FakeControl(speed=args.speed, start_status=args.demo)
        window = MainWindow(control, auto_events=False)
        control.sink = window.sink
        start_core = control.start
    else:
        window = MainWindow(None)
        start_core = lambda: load_core_in_background(window)   # noqa: E731

    server.newConnection.connect(lambda: (server.nextPendingConnection(), window.show_overlay()))
    window.quit_requested.connect(app.quit)
    app.aboutToQuit.connect(window.shutdown)
    window.start()
    QTimer.singleShot(0, start_core)   # okna są już widoczne, rdzeń startuje w tle
    log.info("UI Supportera uruchomione%s", " (demo)" if args.demo else "")
    return app.exec()
