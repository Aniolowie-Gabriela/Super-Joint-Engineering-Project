"""Zgoda na zmianę w grze: tylko cała, jednoznaczna wypowiedź."""

from __future__ import annotations

import pytest

from eu4_supporter.consent import consent


@pytest.mark.parametrize("text", ["Zrób to.", "zrób to", "Tak, zrób to!", "Dobra, zrób to", "No dobra, dawaj.", "Ustaw to",
                                  "Tak, ustaw to, proszę", "Zgadzam się.", "Potwierdzam", "OK, wykonaj to",
                                  "Tak, tak, zrób to", "No to dawaj", "Proszę, zrób to"])
def test_a_clear_order(text):
    assert consent(text) == "order"


@pytest.mark.parametrize("text", ["Tak.", "tak", "Tak, tak.", "Tak, proszę.", "No tak jest", "Dobra, tak"])
def test_plain_yes(text):
    assert consent(text) == "yes"


@pytest.mark.parametrize("text", ["Nie.", "Nie rób tego", "Dobra, nie", "Jednak nie.", "Anuluj", "Nie teraz.", "stop",
                                  "Nie, dziękuję", "Nie ustawiaj tego", "Nie, nie rób tego", "Nie, stop"])
def test_no(text):
    assert consent(text) == "no"


@pytest.mark.parametrize("text", ["OK", "Dobra.", "Rozumiem", "No tak.", "aha, dzięki", "Jasne"])
def test_i_understand_is_not_a_yes(text):
    assert consent(text) == "soft"


@pytest.mark.parametrize("text", ["Tak?", "Zrób to?", "Tak, ale tylko doradcę", "Tak, ale tańszego", "Nie zrób tego", "", "…",
                                  "A dlaczego ten?", "Zrób to inaczej", "Nie, weź drugiego", "Zrób to i wypowiedz wojnę",
                                  "Co jeszcze mam zrobić?", "tak naprawdę to nie wiem"])
def test_anything_more_is_a_question(text):
    assert consent(text) is None
