"""Regression tests from the correctness/integration review (2026-12-10): Reddit harvester titles
and the dialog confirm retry. Network only through httpx MockTransport, the game only through FakeTongs."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from eu4_supporter.knowledge import KnowledgeBase
from eu4_supporter.knowledge.store import MAX_TITLE
from eu4_supporter.reddit.harvest import harvest
from tests.supporter.test_procedures import FakeTongs, _Run, no_sleep, topbar, w
from tests.supporter.test_reddit import SEARCH, Api, FakeDecider, answer, comment, make_client, ok_search, post, thread_payload


# --------------------------------------------------------------------------- harvester: separate-note title

@pytest.mark.parametrize("source", ["https://eu4.paradoxwikis.com/Poland", "https://www.reddit.com/r/eu4/comments/zz9/t/"])
async def test_separate_note_title_with_a_real_length_reddit_id_fits(tmp_path: Path, source: str) -> None:
    """A long title already taken (by a wiki note, or by a Reddit note too long to extend) gets the
    " (r/eu4 <id>)" suffix; with today's 7-char ids the old fixed cut (MAX_TITLE - 12) made the title
    124 chars, so KnowledgeBase.save refused it and the advice was lost."""
    kb = KnowledgeBase(tmp_path / "wiedza", seed_dir=None, today=lambda: date(2026, 12, 10))
    long_title = ("Rywale dla Polski na początku gry: Moskwa, Zakon Krzyżacki i Austria, "
                  "a potem Osmanowie, gdy granica się zetknie")
    assert len(long_title) > MAX_TITLE - 16
    body = "Stara rada. " * (120 if "reddit" in source else 1)  # a Reddit note too long to extend
    kb.save(title=long_title, kind="strategia", body=body.strip(), tags=["POL"],
            sources=[{"url": source}], confidence="prawdopodobne")
    pid = "1h2k3l4"
    api = Api({
        SEARCH: ok_search(post(pid, "Poland rivals long", comments=30)),
        f"/comments/{pid}": thread_payload(post(pid, "Poland rivals long"),
                                           comment("c1", "Muscovy is the usual rival."),
                                           comment("c2", "Teutons too.")),
    })
    client, _ = make_client(api)
    model = FakeDecider({"Poland rivals long": answer(long_title, "Weź Moskwę na rywala, bo blokuje wschód.")})
    report = await harvest("POL", "rywale", reddit=client, model=model, kb=kb, max_threads=1)
    await client.aclose()
    assert report.rejected == 0 and report.saved == 1, report.summary_pl()
    titles = [n.title for n in kb.notes() if n.title.endswith(f"(r/eu4 {pid})")]
    assert len(titles) == 1 and len(titles[0]) <= MAX_TITLE


# --------------------------------------------------------------------------- confirm: never a second, different dialog

def _confirm(fake: FakeTongs, name: str, description: str, on_agree) -> None:
    fake.open(w("DefaultConfirm",
                w("Title", text="Confirm", kind="text"),
                w("Description", text=description, kind="text"),
                w("AgreeButton", text="Ok", on_click=on_agree),
                w("DeclineButton", text="Cancel", on_click=lambda: fake.close("DefaultConfirm")),
                kind="window"))


async def test_confirm_retry_never_agrees_to_a_different_dialog() -> None:
    """C: the first Ok takes, and the game at once shows another DefaultConfirm (same name, other
    question). The retry used to click its AgreeButton too; now it sees the question changed and stops."""
    fake = FakeTongs()
    topbar(fake)
    agreed: list[str] = []

    def first() -> None:
        agreed.append("first")
        _confirm(fake, "DefaultConfirm", "Do you also want to declare war on Muscovy?",
                 lambda: agreed.append("second"))

    _confirm(fake, "DefaultConfirm", "Do you wish to recruit Jan Judycki?", first)
    run = _Run(fake, no_sleep, 60)
    await run.confirm("DefaultConfirm", "Ok", "stuck", expect="Do you wish to recruit Jan Judycki?")
    assert agreed == ["first"]
    assert fake.window("DefaultConfirm") is not None  # the other question is left for the caller to cancel


async def test_confirm_retry_still_clicks_the_same_dialog_again() -> None:
    """C: an Ok the game ignored (same question still up) is clicked again, as before."""
    fake = FakeTongs()
    topbar(fake)
    clicks: list[int] = []

    def agree() -> None:
        clicks.append(1)
        if len(clicks) == 2:
            fake.close("DefaultConfirm")

    _confirm(fake, "DefaultConfirm", "Do you wish to recruit Jan Judycki?", agree)
    run = _Run(fake, no_sleep, 60)
    await run.confirm("DefaultConfirm", "Ok", "stuck", expect="Do you wish to recruit Jan Judycki?")
    assert clicks == [1, 1] and fake.window("DefaultConfirm") is None
