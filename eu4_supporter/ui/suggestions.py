"""Widżet „Sugestie wyszukiwania” Google (searchEntryPoint.renderedContent) — wymóg warunków Google.

Treści i stylu nie przerabiamy. Render: ``QWebEngineView`` bez JavaScriptu, każda nawigacja
otwierana w domyślnej przeglądarce. Bez QtWebEngine (albo w testach/zrzutach) — ``QTextBrowser``.
"""

from __future__ import annotations

import logging
import os
import re

from PySide6.QtCore import QCoreApplication, Qt, Signal
from PySide6.QtWidgets import QTextBrowser, QVBoxLayout, QWidget

from eu4_supporter.ui.widgets import discard, open_external

log = logging.getLogger("eu4_supporter.ui.suggestions")

MAX_HEIGHT = 140
_CHIP_GAP = re.compile(r"</a>\s*<a\b", re.IGNORECASE)


def webengine_allowed() -> bool:
    """QtWebEngine tylko w prawdziwej aplikacji: atrybut AA_ShareOpenGLContexts ustawiony przed
    QApplication (robi to ``eu4_supporter.__main__``), nie offscreen, nie wyłączony zmienną."""
    if os.environ.get("SUPPORTER_NO_WEBENGINE"):
        return False
    if os.environ.get("QT_QPA_PLATFORM", "").startswith(("offscreen", "minimal")):
        return False
    if not QCoreApplication.testAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts):
        return False
    try:
        import PySide6.QtWebEngineWidgets  # noqa: F401
    except ImportError:
        return False
    return True


def _web_view(parent: QWidget):
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView

    class ExternalLinksPage(QWebEnginePage):
        def acceptNavigationRequest(self, url, nav_type, is_main_frame):  # noqa: N802
            if url.scheme() in ("http", "https"):
                if nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
                    open_external(url.toString())
                return False   # nic nie ładujemy w widżecie: link idzie do przeglądarki
            return url.scheme() in ("data", "about")

        def createWindow(self, _type):  # noqa: N802 - target=_blank
            return ExternalLinksPage(self)

    view = QWebEngineView(parent)
    page = ExternalLinksPage(view)
    page.setBackgroundColor(Qt.GlobalColor.transparent)
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, False)
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
    view.setPage(page)
    view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
    view.setFixedHeight(48)
    page.contentsSizeChanged.connect(lambda size: view.setFixedHeight(max(24, min(MAX_HEIGHT, int(size.height())))))
    return view


class SuggestionsView(QWidget):
    """Kontener widżetów Google dla jednej tury. Pusty → ukryty."""

    link_opened = Signal(str)

    def __init__(self, parent: QWidget | None = None, use_webengine: bool | None = None) -> None:
        super().__init__(parent)
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(4)
        self._html: list[str] = []
        self._use_web = webengine_allowed() if use_webengine is None else use_webengine
        self.hide()

    @property
    def html(self) -> list[str]:
        return list(self._html)

    def set_html(self, html: list[str]) -> None:
        unique: list[str] = []
        for item in html:
            if item and item.strip() and item not in unique:
                unique.append(item)
        if unique == self._html:
            return
        self._html = unique
        while self._lay.count():
            w = self._lay.takeAt(0).widget()
            if w is not None:
                discard(w)
        for item in unique:
            self._lay.addWidget(self._make(item))
        self.setVisible(bool(unique))

    def _make(self, html: str) -> QWidget:
        if self._use_web:
            try:
                view = _web_view(self)
                view.setHtml(html)
                return view
            except Exception:  # noqa: BLE001
                log.exception("QtWebEngine niedostępny, używam QTextBrowser")
                self._use_web = False
        browser = QTextBrowser(self)
        browser.setOpenLinks(False)
        browser.anchorClicked.connect(lambda url: open_external(url.toString()) and self.link_opened.emit(url.toString()))
        browser.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        browser.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        browser.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        browser.setStyleSheet("QTextBrowser { background: #F8F9FA; border-radius: 3px; }")
        # QTextBrowser nie zna inline-block/obramowań, więc „pastylki” Google zlewały się w jeden napis
        # („…guide 1.37eu4 commonwealth…”). Tylko w tym zapasowym widoku rozdzielamy sąsiednie linki.
        browser.setHtml(_CHIP_GAP.sub("</a> &nbsp;·&nbsp; <a", html))
        browser.document().setTextWidth(300)
        browser.setFixedHeight(max(28, min(MAX_HEIGHT, int(browser.document().size().height()) + 6)))
        return browser
