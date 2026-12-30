"""Start aplikacji: ``python -m eu4_supporter`` (prawdziwy rdzeń) albo ``--demo`` (atrapa)."""

from __future__ import annotations

import argparse
import importlib
import logging
import sys
import threading
import time
from collections.abc import Callable

import pydantic.types  # noqa: F401  musi być przed PySide6, powód niżej
from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from eu4_supporter.ui import texts, theme

log = logging.getLogger("eu4_supporter.ui.app")

# Po wczytaniu PySide6 każdy import w programie przechodzi przez jego hak, który zagląda do źródła modułu. Dla
# ``pydantic.errors`` samo zajrzenie uruchamia dalszy import, a gdy drugi wątek też coś wczytuje, hak trafia na moduł
# w połowie i rdzeń nie wstaje: „cannot import name 'import_string'” (tester, 2026-12-29 20:11). Pydantic wczytany
# wcześniej w całości nie ma już czego dociągać. Kosztuje to 0,2 s; cały ``anthropic`` przed oknem kosztowałby 5 s.

INSTANCE_NAME = "EU4Supporter"


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m eu4_supporter", description=texts.APP_NAME)
    parser.add_argument("--demo", nargs="?", const="ready", choices=("ready", "no_key", "no_game"),
                        help="UI na atrapie rdzenia (bez gry i bez API); opcjonalnie stan startowy")
    parser.add_argument("--speed", type=float, default=1.0, help="tempo skryptu w trybie --demo")
    parser.add_argument("--quit", action="store_true", help="zamknij działającego Supportera (używa tego instalator)")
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


def _tell_running(name: str, message: bytes) -> bool:
    """Wiadomość do działającego Supportera; ``False``, gdy żaden nie działa."""
    socket = QLocalSocket()
    socket.connectToServer(name)
    if socket.waitForConnected(300):
        socket.write(message)
        socket.waitForReadyRead(2000)   # potwierdzenie: po rozłączeniu nieodebrana wiadomość by przepadła
        socket.disconnectFromServer()
        return True
    return False


def _already_running(name: str) -> bool:
    """Druga kopia: poproś pierwszą o pokazanie okien i zakończ."""
    return _tell_running(name, b"show")


def quit_running(name: str, timeout_s: float = 10.0) -> bool:
    """Prosi działającego Supportera, żeby się zamknął, i czeka, aż przestanie odpowiadać."""
    deadline = time.monotonic() + timeout_s
    while _tell_running(name, b"quit"):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.2)
    return True


def listen(name: str, on_show: Callable[[], None], on_quit: Callable[[], None]) -> QLocalServer:
    QLocalServer.removeServer(name)
    server = QLocalServer()

    def accept() -> None:
        socket = server.nextPendingConnection()
        handled = False

        def read(ended: bool = False) -> None:
            nonlocal handled
            if handled:   # przy zamykaniu programu gniazda może już nie być
                return
            message = bytes(socket.readAll().data())
            if message or ended:   # samo połączenie bez treści: ktoś włączył drugą kopię
                handled = True
                socket.write(b"ok")
                socket.flush()
                (on_quit if message.startswith(b"quit") else on_show)()

        socket.readyRead.connect(read)
        socket.disconnected.connect(lambda: read(ended=True))
        socket.disconnected.connect(socket.deleteLater)
        read()   # wiadomość mogła przyjść przed podłączeniem sygnału

    server.newConnection.connect(accept)
    server.listen(name)
    return server


def welcome_window():
    """Okno pierwszego startu, gdy bez niego nie da się zagrać; ``None``, gdy wszystko jest na miejscu."""
    from eu4_supporter import setup_check
    try:
        setup_check.use_saved_game_dir()
        if setup_check.check().ready:
            return None
        from eu4_supporter.ui.welcome import Welcome
        from eu4_supporter.ui.key_checker import KeyChecker
        return Welcome(key_checker=KeyChecker())
    except Exception:  # noqa: BLE001 - brakujące rzeczy pokażą też karty na pasku
        log.exception("Nie można sprawdzić, czego brakuje")
        return None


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
            window.attach_control(runtime)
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
    from eu4_supporter.config import setup_logging, tester_mode
    try:
        setup_logging()
    except OSError:
        logging.basicConfig(level=logging.INFO)

    names = [INSTANCE_NAME, INSTANCE_NAME + "Test"]
    name, other = reversed(names) if tester_mode() else names
    name += "-demo" if args.demo else ""
    if args.quit:
        QCoreApplication.instance() or QCoreApplication(sys.argv[:1])
        return 0 if quit_running(name) else 1
    app = create_app()
    if _already_running(name):
        return 0
    if not args.demo:
        quit_running(other, 3.0)   # zwykła wersja i wersja dla testera biorą te same skróty i tę samą grę

    def begin() -> None:
        nonlocal window, show
        from eu4_supporter.ui.main_window import MainWindow
        from eu4_supporter.ui.speech import Speaker
        from eu4_supporter.ui.voice import VoiceInput

        if args.demo:
            from eu4_supporter.ui.demo import FakeControl
            control = FakeControl(speed=args.speed, start_status=args.demo)
            window = MainWindow(control, voice=VoiceInput(), speaker=Speaker())
            control.sink = window.sink
            start_core = control.start
        else:
            from eu4_supporter.ui.key_checker import KeyChecker
            window = MainWindow(None, voice=VoiceInput(), speaker=Speaker())
            window.key_checker = KeyChecker()
            window.check_saved_keys()
            start_core = lambda: load_core_in_background(window)   # noqa: E731
        show = window.show_overlay
        window.quit_requested.connect(app.quit)
        app.aboutToQuit.connect(window.shutdown)
        window.start()
        QTimer.singleShot(0, start_core)   # okna są już widoczne, rdzeń startuje w tle
        log.info("UI Supportera uruchomione%s", " (demo)" if args.demo else "")

    window = None
    welcome = None if args.demo else welcome_window()
    show = welcome.show_again if welcome else begin
    server = listen(name, lambda: show(), app.quit)
    if welcome:
        welcome.finished.connect(begin)
        welcome.show()
    else:
        begin()
    code = app.exec()
    server.close()
    return code
