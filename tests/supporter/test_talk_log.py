"""Zapis rozmów: tylko za zgodą gracza, w całości potrzebnej do oceny rady i bez kluczy."""

from __future__ import annotations

import json

import pytest

from eu4_supporter import credentials, runtime as runtime_mod, talk_log
from eu4_supporter.config import Settings
from eu4_supporter.contracts import (
    GameStatus, ModelTurn, Spoken, ToolOutcome, ToolSpec, ToolUse, TurnFailed, TurnFinished, TurnStarted, TurnStopped,
)
from eu4_supporter.talk_log import MAX_RESULT, TalkLog
from eu4_supporter.ui import settings as ui_settings
from tests.supporter.test_runtime import Bridge, collected, wait_for  # noqa: F401

GAME = GameStatus("ok", "", date="1446.2.3", player_tag="HSK", player_name="Hosokawa")


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path))
    return tmp_path


def allow(data, value=True):
    (data / "ui.json").write_text(json.dumps({"save_talks": value}), encoding="utf-8")


def saved(data) -> str:
    return "".join(p.read_text(encoding="utf-8") for p in sorted((data / "rozmowy").glob("*.md")))


def talk(log: TalkLog, end=None, result="Wojny: 1 (wynik: -34%).") -> None:
    log.event(TurnStarted(1, "Co teraz?"), GAME)
    log.tool(1, ToolUse("t1", "game_country_overview", {}), ToolOutcome([{"type": "text", "text": result}]), 0.84)
    log.event(Spoken(1, "Zawrzyj pokój."))
    log.event(end or TurnFinished(1, "**Zawrzyj pokój.** Armia jest w odwrocie."))


@pytest.mark.parametrize("content", [None, "{}", '{"save_talks": false}', '{"save_talks": 1}', "[]", "zepsuty"])
def test_nothing_is_saved_without_the_players_yes(data, content):
    if content is not None:
        (data / "ui.json").write_text(content, encoding="utf-8")
    talk(TalkLog())
    assert not (data / "rozmowy").exists()


def test_a_talk_shows_what_led_to_the_advice(data):
    allow(data)
    log = TalkLog("polecenie A")
    talk(log)
    text = saved(data)
    for part in ("Hosokawa · 1446.2.3", f"polecenie {log.version}", "PYTANIE: Co teraz?", "POWIEDZIAŁ: Zawrzyj pokój.",
                 "**Zawrzyj pokój.** Armia jest w odwrocie.", "ODCZYTY (1):", "1. game_country_overview {} · 0.8 s",
                 "    Wojny: 1 (wynik: -34%)."):
        assert part in text, part
    assert log.version == TalkLog("polecenie A").version != TalkLog("polecenie B").version
    talk(log)
    assert saved(data).count("PYTANIE:") == 2      # dopisuje, nie nadpisuje


def test_what_was_remembered_and_proposed_is_visible(data):
    """Bez tego nie widać, czy ustalenie przekręciło radę ani czemu czegoś nie zapamiętał."""
    allow(data)
    log = TalkLog()
    log.event(TurnStarted(1, "Co teraz?"), GAME)
    log.note(1, "USTALENIA DLA MODELU: nr 1")
    log.note(1, "PAMIĘĆ: odrzucone (to pytanie, nie decyzja): nr=None „Gracz pyta.” cytat „Co teraz”")
    log.note(9, "obca tura")
    log.event(TurnStopped(1, (), "Tego nie zacząłem: edykt."))
    text = saved(data)
    assert text.index("(zatrzymane przez gracza) Tego nie zacząłem") < text.index("nr 1") < text.index("to pytanie, nie decyzja") \
        < text.index("ODCZYTY (0)") and "obca" not in text


@pytest.mark.parametrize("end, shown", [(TurnFailed(1, "Brak internetu."), "(błąd) Brak internetu."),
                                        (TurnStopped(1), "(zatrzymane przez gracza)")])
def test_unfinished_talks_are_saved_too(data, end, shown):
    allow(data)
    talk(TalkLog(), end)
    assert shown in saved(data) and "Wojny: 1" in saved(data)


def test_keys_images_and_huge_reads_stay_out(data):
    allow(data)
    log = TalkLog()
    talk(log, TurnFinished(1, "Klucz sk-proj-" + "a1B2" * 10 + " widzę."), result="x" * (MAX_RESULT + 500))
    text = saved(data)
    assert "sk-proj" not in text and "[klucz]" in text
    assert f"razem {MAX_RESULT + 500} znaków" in text and len(text) < MAX_RESULT + 1000
    log.event(TurnStarted(2, "Co widzisz?"))
    log.tool(2, ToolUse("t2", "game_screenshot", {}), ToolOutcome([{"type": "image", "source": {"data": "QUJD"}}]), 1)
    log.event(TurnFinished(2, "Mapę."))
    assert "(obraz)" in saved(data) and "QUJD" not in saved(data)


def test_a_failed_save_never_reaches_the_player(data, monkeypatch):
    allow(data)
    (data / "rozmowy").write_text("plik zamiast folderu", encoding="utf-8")
    talk(TalkLog())                                # bez wyjątku


def test_the_runtime_saves_questions_reads_and_answers(collected, monkeypatch, tmp_path):  # noqa: F811
    events, sink = collected
    allow(tmp_path)
    monkeypatch.setattr(credentials, "load_api_key", lambda: "sk-ant-test")

    class Reading(Bridge):
        async def tool_specs(self):
            return [ToolSpec("game_country_overview", "", {"type": "object", "properties": {}}, "read")]

        async def call(self, name, args):
            return ToolOutcome([{"type": "text", "text": "Bilans -6.70"}])

    class Asking:
        turns = 0

        async def stream_turn(self, *, system, messages, tools, on_progress, on_text):
            self.turns += 1
            if self.turns == 1:
                use = {"type": "tool_use", "id": "t1", "name": "game_country_overview", "input": {}}
                return ModelTurn([use], "tool_use", [ToolUse("t1", "game_country_overview", {})], "")
            answer = "<glos>Oszczędzaj.</glos>Tnij wydatki."
            return ModelTurn([{"type": "text", "text": answer}], "end_turn", [], answer)

    model = Asking()
    rt = runtime_mod.SupporterRuntime(sink, bridge_factory=Reading, model_factory=lambda key: model,
                                      settings=Settings(), knowledge_factory=lambda: None,
                                      reddit_factory=lambda: None, community_factory=lambda kb: None)
    rt.start()
    try:
        rt.ask("Co teraz?")
        wait_for(events, TurnFinished)
    finally:
        rt.shutdown()
    text = saved(tmp_path)
    assert "PYTANIE: Co teraz?" in text and "Bilans -6.70" in text and "Tnij wydatki." in text


def test_the_window_and_the_core_use_the_same_setting(data):
    assert ui_settings.SAVE_TALKS_KEY == talk_log.SETTING_KEY
    settings = ui_settings.UiSettings.load()
    assert settings.save_talks is False and not talk_log.enabled()
    settings.save_talks = True
    settings.save()
    assert talk_log.enabled() and ui_settings.UiSettings.load().save_talks is True


def test_export_packs_every_talk_and_hides_keys(tmp_path, monkeypatch):
    from zipfile import ZipFile

    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path / "dane"))
    desktop = tmp_path / "pulpit"
    desktop.mkdir()
    assert talk_log.export(desktop) is None and not list(desktop.iterdir())
    talk_log.folder().mkdir(parents=True)
    key = "sk-ant-" + "a" * 40
    (talk_log.folder() / "2026-12-26.md").write_text("Pytanie: żółw", encoding="utf-8")
    (talk_log.folder() / "2026-12-27.md").write_text(f"klucz {key}", encoding="utf-8")
    path = talk_log.export(desktop)
    with ZipFile(path) as archive:
        assert archive.namelist() == ["2026-12-26.md", "2026-12-27.md", "wersja.txt"]
        assert archive.read("2026-12-26.md").decode() == "Pytanie: żółw"
        assert key not in archive.read("2026-12-27.md").decode()
    assert [f.name for f in desktop.iterdir()] == [path.name]


def test_export_from_settings_says_what_happened(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from eu4_supporter.ui import main_window, texts

    said = []
    window = SimpleNamespace(line=SimpleNamespace(set=lambda slot, message, timeout_ms: said.append(message.text)))

    def refuse(_target):
        raise PermissionError

    for result, text in ((lambda _t: tmp_path, texts.TALKS_EXPORTED), (lambda _t: None, texts.NO_TALKS),
                         (refuse, texts.TALKS_EXPORT_FAILED)):
        monkeypatch.setattr(talk_log, "export", result)
        main_window.MainWindow._export_talks(window)
        assert said[-1] == text
