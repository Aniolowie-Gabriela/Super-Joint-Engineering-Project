"""Okno pierwszego startu (offscreen, bez gry, sieci i prawdziwych kluczy)."""

from __future__ import annotations

import os
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

import pytest
from PySide6.QtWidgets import QApplication

from eu4_supporter import credentials, setup_check
from eu4_supporter.community import credentials as community_credentials
from eu4_supporter.setup_check import SetupState
from eu4_supporter.ui import texts, theme, welcome

CLAUDE = "sk-ant-" + "a" * 60
OPENAI = "sk-proj-" + "b" * 60
GAME = Path("C:/gra")


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.STYLESHEET)
    return app


class World:
    def __init__(self) -> None:
        self.game, self.version, self.addon = "ok", "1.37.5.0", "ok"

    def check(self) -> SetupState:
        game_dir = None if self.game == "missing" else GAME
        return SetupState(self.game, game_dir, self.version, self.addon, bool(credentials.load_api_key()),
                          bool(community_credentials.load_key("openai")))


@pytest.fixture
def world(qapp, monkeypatch, fake_keyring) -> World:
    monkeypatch.setattr(credentials, "keyring", fake_keyring)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    QApplication.clipboard().clear()
    world = World()
    world.opened, world.started = [], []
    monkeypatch.setattr(welcome, "open_external", world.opened.append)
    monkeypatch.setattr(welcome.os, "startfile", world.started.append, raising=False)
    return world


@pytest.fixture
def window(world):
    windows = []

    def make() -> welcome.Welcome:
        w = welcome.Welcome(world.check)
        w.show()
        windows.append(w)
        return w

    yield make
    for w in windows:
        w.close()


def test_only_the_first_missing_thing_is_open(world, window):
    world.game, world.addon = "missing", "no_anvil"
    w = window()
    assert [row.body.isHidden() for row in w.rows] == [False, True, True, True]
    assert w.active.line.text() == welcome.GAME_MISSING and w.start.isHidden() and not w.later.isHidden()
    world.game = "ok"
    w.refresh()
    assert [row.mark.text() for row in w.rows] == ["✓", "2", "3", "4"] and w.active is w.rows[1]
    w.active.button.click()
    assert world.opened == [welcome.ANVIL_PAGE]
    world.addon = "no_tongs"
    w.refresh()
    w.active.button.click()
    assert world.started == [GAME / setup_check.MANAGER]


def test_tongs_is_turned_on_only_after_a_click(world, window, monkeypatch):
    world.addon, turned = "off", []

    def turn_on(game_dir):
        turned.append(game_dir)
        world.addon = "ok"
        return True

    monkeypatch.setattr(setup_check, "turn_on_tongs", turn_on)
    w = window()
    w.refresh()
    assert turned == []
    w.active.button.click()
    assert turned == [GAME] and w.active is w.rows[2] and w.note.text() == welcome.TURNED_ON


def test_when_tongs_cannot_be_turned_on_the_player_reads_what_to_do(world, window, monkeypatch):
    world.addon = "off"
    monkeypatch.setattr(setup_check, "turn_on_tongs", lambda _: False)
    w = window()
    w.active.button.click()
    assert w.active.hint.text() == welcome.TURN_ON_FAILED and not w.active.hint.isHidden() and world.started


def test_copied_keys_are_taken_from_the_clipboard(world, window):
    w = window()
    assert w.active is w.rows[2]
    w.active.button.click()
    assert world.opened == [texts.KEY_PAGE_URL]
    QApplication.clipboard().setText(CLAUDE[:30] + "\n" + CLAUDE[30:])
    assert credentials.load_api_key() == CLAUDE and w.active is w.rows[3]
    QApplication.clipboard().setText(OPENAI)
    assert community_credentials.load_key("openai") == OPENAI and w.active is None
    assert w.title.text() == welcome.READY_TITLE and not w.start.isHidden() and w.later.isHidden()


def test_a_saved_key_is_never_replaced_from_the_clipboard(world, window):
    credentials.save_api_key(CLAUDE)
    window()
    QApplication.clipboard().setText("sk-ant-" + "c" * 60)
    assert credentials.load_api_key() == CLAUDE


def test_ordinary_clipboard_text_is_ignored(world, window):
    w = window()
    QApplication.clipboard().setText("Zwykłe zdanie skopiowane skądś, bez klucza i dość długie")
    assert w.active.hint.isHidden() and w.active is w.rows[2]


def test_pasted_key_problems_are_said_next_to_the_field(world, window):
    w = window()
    w._take_key("sk-ant-abc", "main_key")
    assert w.active.hint.text() == texts.KEY_TRUNCATED.format(n=10)
    w._take_key("nic", "main_key")
    assert w.active.hint.text() == texts.KEY_UNKNOWN
    w._take_key(OPENAI, "main_key")   # pomylona kolejność: klucz i tak się przyda
    assert community_credentials.load_key("openai") == OPENAI and w.active is w.rows[2]


def test_the_voice_key_can_be_skipped(world, window):
    credentials.save_api_key(CLAUDE)
    w = window()
    assert not w.active.skip.isHidden() and w.later.isHidden()
    w.active.skip.click()
    assert w.active is None and not w.start.isHidden()


def test_every_way_out_starts_the_program_once(world, window):
    w = window()
    ends = []
    w.finished.connect(lambda: ends.append(1))
    w.later.click()
    w.close()
    assert ends == [1] and not w._timer.isActive()
    QApplication.clipboard().setText(CLAUDE)   # okno zamknięte: schowka już nie słucha
    assert credentials.load_api_key() is None


def test_wrong_folder_is_explained(world, window, monkeypatch, tmp_path):
    world.game = "missing"
    monkeypatch.setattr(welcome.QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path))
    w = window()
    w.active.button.click()
    assert w.active.hint.text() == welcome.GAME_WRONG_FOLDER


@pytest.mark.parametrize("game, addon", [("missing", "no_anvil"), ("old", "ok"), ("ok", "no_anvil"), ("ok", "no_tongs"),
                                         ("ok", "off"), ("ok", "ok")])
def test_every_text_fits_in_the_window(world, window, game, addon):
    world.game, world.addon, world.version = game, addon, "1.36.2.0"
    w = window()
    for part in (w.active.line, w.active.button):
        if not part.isHidden():
            assert part.width() >= part.minimumSizeHint().width()
    assert w.active.line.height() >= w.active.line.heightForWidth(w.active.line.width())
    assert w.height() < 520


def test_a_rejected_key_is_not_saved_on_the_first_start(world, window):
    class Checker:
        def run(self, kind, key, then):
            self.then = then

    w = window()
    w.key_checker = checker = Checker()
    QApplication.clipboard().setText(CLAUDE)
    assert w.note.text() == texts.KEY_CHECKING and credentials.load_api_key() is None
    checker.then("rejected")
    assert credentials.load_api_key() is None and w.active.hint.text() == texts.KEY_REJECTED.format(name="Claude")
    w._take_key(CLAUDE, "main_key")
    checker.then("ok")
    assert credentials.load_api_key() == CLAUDE and w.active is w.rows[3]
