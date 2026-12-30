"""Część odpowiedzi czytana na głos: znacznik <glos> w strumieniu modelu."""

from __future__ import annotations

import pytest

from eu4_supporter.agent.spoken import MAX_SPOKEN, SpokenSplitter, clean, first_words, split_spoken

ANSWER = "<glos>Bierz commandanta.</glos>\n\n**commandant**\n\n- daje dyscyplinę"


@pytest.mark.parametrize("size", [1, 2, 3, 7, 11, 500])
def test_stream_in_any_pieces(size):
    splitter, shown, spoken = SpokenSplitter(), "", []
    for i in range(0, len(ANSWER), size):
        text, voice = splitter.feed(ANSWER[i:i + size])
        shown += text
        spoken += [voice] if voice else []
        assert "glos" not in shown
    assert shown == "**commandant**\n\n- daje dyscyplinę" and spoken == ["Bierz commandanta."]


@pytest.mark.parametrize("answer", ["Weź drugą.", "<b>x</b> to nie znacznik", "", "OK", "2 < 3, więc druga"])
def test_answer_without_the_mark_is_untouched(answer):
    splitter = SpokenSplitter()
    assert "".join(splitter.feed(c)[0] for c in answer) == answer
    assert split_spoken(answer) == (answer, "")


def test_words_are_said_before_the_rest_of_the_answer_exists():
    splitter = SpokenSplitter()
    assert splitter.feed("<glos>Weź drugą.</glos>") == ("", "Weź drugą.")


def test_broken_mark_never_eats_the_answer():
    assert split_spoken("<glos>Weź drugą opcję, bo") == ("Weź drugą opcję, bo", "")
    assert split_spoken("<glos>Weź drugą.</glos>") == ("Weź drugą.", "Weź drugą.")


def test_spoken_text_is_plain_and_only_a_runaway_one_is_cut():
    assert clean("**Weź** [drugą](https://x.pl) `opcję`") == "Weź drugą opcję"
    normal = "Najpierw zajmij ziemię stanów. " * 25 + "Na Granadę jeszcze nie ruszaj."   # ostrzeżenie stoi na końcu
    assert len(normal) > 800 and clean(normal) == normal
    long = clean("To jest zdanie. " * 600)
    assert len(long) <= MAX_SPOKEN and long.endswith("zdanie.")


def test_fallback_is_the_beginning_of_the_answer():
    assert first_words("**commandant**. Da ci dyscyplinę. Trzecie zdanie.\n\nReszta") == "commandant. Da ci dyscyplinę."
    assert first_words("- Weź drugą") == "Weź drugą"
    assert first_words("Weź **X**.\n\nBo daje Y. Reszta.\n\nZ") == "Weź X. Bo daje Y."   # powód jest w drugim akapicie
