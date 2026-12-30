"""Stany alertów (alerts.py) i progi z pliku (rules.py). Zapis w kampanii: test_memory.py."""

from __future__ import annotations

import tomllib

import pytest

from eu4_supporter import rules
from eu4_supporter.agent.marks import AlertMark
from eu4_supporter.alerts import AlertLog
from eu4_supporter.state import FIELDS, StateLog

LOW = "Mało ziem korony (Low Crownland)"
RIVALS = "Za mało rywali (Too few rivals)"
SELL = "Możesz sprzedawać tytuły (You can Sell Titles)"


class Campaign:
    def __init__(self) -> None:
        self.states, self.alerts = StateLog(), AlertLog()

    def read(self, date: str = "1445.1.1", run: str = "g", **values: str) -> AlertLog:
        values = {name.replace("_", " "): value for name, value in values.items()}
        _, changes = self.states.add(values, date=date, run=run, at="2026-12-30T10:00:00", source="game_state")
        self.alerts.update(rules.check(self.states.now(run), values, date), date=date, run=run, changes=changes)
        return self.alerts

    def shown(self, full: bool = False) -> str:
        text, numbers = self.alerts.for_model(full=full)
        self.alerts.seen(numbers)
        return text


def reminders(*names: str) -> dict[str, str]:
    return {"przypomnienia_gry": "; ".join(names) or "brak"}


def test_an_alert_goes_from_new_to_told_and_back_only_for_the_whole_picture() -> None:
    game = Campaign()
    game.read(**reminders(RIVALS))
    assert "alert nr 1 | przypomnienie gry | nowy | od 1445.1.1 | Za mało rywali (Too few rivals)" in game.shown()
    game.read("1445.2.1", **reminders(RIVALS))
    assert "trwa, nieomówiony | od 1445.1.1" in game.shown()
    game.alerts.apply([AlertMark(1, "omówiony")], "Co dalej?")
    assert "Za mało rywali" not in game.shown() and "Poza listą: 1" in game.shown()
    assert "omówiony | od 1445.1.1" in game.shown(full=True)


def test_what_the_model_has_not_seen_stays_new() -> None:
    game = Campaign()
    game.read(**reminders(RIVALS))
    game.alerts.for_model(full=False)      # odpowiedź się nie udała
    game.read("1445.2.1", **reminders(RIVALS))
    assert "| nowy |" in game.shown()


def test_the_players_own_choice_needs_his_words_and_ends_when_it_gets_worse() -> None:
    game = Campaign()
    game.read(ziemie_korony="19%")
    game.shown()
    assert "odrzucone" in game.alerts.apply([AlertMark(1, "gracz tak chce", "Tak ma być")], "Co dalej?")[0]
    assert "odrzucone" in game.alerts.apply([AlertMark(1, "gracz tak chce")], "Tak ma być.")[0]
    assert "zapisane" in game.alerts.apply([AlertMark(1, "gracz tak chce", "Tak ma być, wiem o tym")], "Tak ma być, wiem o tym.")[0]
    game.read("1445.2.1", ziemie_korony="18%")
    assert "Ziemia korony" not in game.shown()
    game.read("1445.3.1", ziemie_korony="15%")
    assert "| gorszy |" in game.shown() and "| trwa, nieomówiony |" in game.shown()


def test_getting_a_bit_better_moves_the_bar_for_worse() -> None:
    game = Campaign()
    game.read(ziemie_korony="10%")
    game.shown()
    game.alerts.apply([AlertMark(1, "omówiony")], "Co dalej?")
    game.read("1445.2.1", ziemie_korony="18%")
    game.read("1445.3.1", ziemie_korony="14%")
    assert "| gorszy |" in game.shown()


def test_an_alert_that_is_gone_is_said_once_and_comes_back_with_what_helped() -> None:
    game = Campaign()
    game.read(rywale="brak", **reminders(RIVALS))
    game.shown()
    game.read("1445.5.1", rywale="BUR (Burgundia)", **reminders())
    assert "zniknął | od 1445.1.1 do 1445.5.1" in game.shown()
    assert game.shown() == ""
    game.read("1460.1.1", rywale="brak", **reminders(RIVALS))
    said = game.shown()
    assert "| wrócił | od 1460.1.1" in said and "poprzednio 1445.1.1–1445.5.1" in said and "doszło BUR (Burgundia)" in said


def test_a_read_that_says_nothing_about_an_alert_does_not_end_it() -> None:
    game = Campaign()
    game.read(ziemie_korony="19%", **reminders(RIVALS))
    game.shown()
    game.read("1445.2.1", złoto="100")
    said = game.shown()
    assert "zniknął" not in said and "Za mało rywali" in said and "wartość z odczytu nr 1, 1445.1.1: sprawdź ją" in said


def test_a_threshold_waits_until_the_value_is_back_to_normal() -> None:
    game = Campaign()
    game.read(ziemie_korony="19%")
    game.shown()
    game.read("1445.2.1", ziemie_korony="21%")
    assert game.shown() == ""
    game.read("1445.3.1", ziemie_korony="19%")
    assert "| nowy |" not in (said := game.shown()) and "wrócił" not in said
    game.read("1445.4.1", ziemie_korony="25%")
    assert "zniknął" in game.shown()


def test_an_older_save_forgets_what_happened_later() -> None:
    game = Campaign()
    game.read("1450.1.1", **reminders(RIVALS))
    game.shown()
    game.read("1455.1.1", ziemie_korony="19%", **reminders())
    game.read("1452.1.1", run="h", **reminders())
    assert [item.key for item in game.alerts.items] == ["gra:Too few rivals"]


def test_the_games_low_crownland_is_not_repeated_next_to_the_threshold() -> None:
    game = Campaign()
    game.read(ziemie_korony="19%", **reminders(LOW, SELL))
    said = game.shown()
    assert "PRÓG" in said and "Low Crownland" not in said and "Sell Titles" not in said
    assert rules.possible(game.states.now("g")) == [SELL]
    other = Campaign()
    other.read(ziemie_korony="27%", **reminders(LOW))
    assert "przypomnienie gry" in (said := other.shown()) and "PRÓG" not in said


@pytest.mark.parametrize("values, date, expected", [
    ({"suwaki_budżetu": "Army Maintenance 100%", "wojny": "brak"}, "1445.1.1", ["Żołd armii 100% w pokoju"]),
    ({"suwaki_budżetu": "Army Maintenance 100%", "wojny": "wojna 1 (wynik 5%)"}, "1445.1.1", []),
    ({"suwaki_budżetu": "Army Maintenance 40%", "wojny": "wojna 1 (wynik 5%)"}, "1445.1.1", ["Żołd armii 40% w czasie wojny"]),
    ({"suwaki_budżetu": "Army Maintenance 100%"}, "1445.1.1", []),   # nie wiadomo, czy jest wojna
    ({"utrzymanie_fortów": "4.00", "wojny": "brak"}, "1445.1.1", ["Forty kosztują 4 dukata"]),
    ({"utrzymanie_fortów": "4.00", "wojny": "brak", **reminders("There are mothballed forts in your country!")}, "1445.1.1",
     ["There are mothballed forts"]),
    ({"stany": "Clergy (duchowieństwo): lojalność 95%, wpływ 22%, przywileje 0 / 6; Nobility (szlachta): lojalność 50%, wpływ 91.5%, "
               "przywileje 1 / 6"}, "1445.1.1", ["Nobility (szlachta): wpływ 91,5%"]),
    ({"technologia": "ADM 8, DIP 8, MIL 9", "punkty_ADM": "912", "punkty_DIP": "300", "punkty_MIL": "600"}, "1500.9.19",
     ["Następna technologia ADM jest 5 lat przed czasem", "Następna technologia MIL jest 18 lat przed czasem", "Punkty administracyjne 912"]),
    ({"technologia": "ADM 8", "punkty_ADM": "600"}, "1505.1.1", []),
    ({"punkty_MIL": "849"}, "1445.1.1", []),
])
def test_thresholds(values: dict[str, str], date: str, expected: list[str]) -> None:
    game = Campaign()
    game.read(date, **values)
    texts = [item.text for item in game.alerts.items]
    assert len(texts) == len(expected) and all(t.startswith(e) for t, e in zip(sorted(texts), sorted(expected)))


def test_a_threshold_that_stopped_mattering_is_dropped_without_a_word() -> None:
    game = Campaign()
    game.read(suwaki_budżetu="Army Maintenance 100%", wojny="brak")
    game.shown()
    game.read("1445.2.1", wojny="wojna 1 (wynik 0%)")
    assert game.alerts.items == [] and game.shown() == ""


def test_the_limit_for_advice_stands_as_soon_as_the_value_is_known() -> None:
    game = Campaign()
    assert rules.limits(game.states.now("g")) == ""
    game.read(ziemie_korony="30%")
    assert "ma teraz 30%, a nie może spaść poniżej 20%" in rules.limits(game.states.now("g"))


def test_the_file_uses_known_fields_and_only_approved_rules_reach_the_model() -> None:
    from eu4_supporter.agent.prompts import SYSTEM_PROMPT
    raw = tomllib.loads(rules.FILE.read_text(encoding="utf-8"))
    assert all(rule.field in FIELDS for rule in rules.rules())
    assert all(rule.normal(rule.back) for rule in rules.rules() if rule.below is not None)
    waiting = [z["tresc"] for z in raw["zasada"] if not z["zatwierdzona"]]
    assert waiting and not any(text in SYSTEM_PROMPT for text in waiting)


def test_a_low_score_with_a_note_becomes_a_proposal() -> None:
    rows = [{"turn": 1, "score": 2, "note": 'Nie "trzy" naraz\nbo spada', "game": "France", "at": "2026", "question": "Co?", "answer": "A"},
            {"turn": 2, "score": 5, "note": "super"}, {"turn": 3, "score": 1, "note": ""}, {"turn": 0, "score": None, "note": "ogólne"}]
    found = tomllib.loads(rules.proposals(rows))["zasada"]
    assert [(z["tresc"], z["zatwierdzona"]) for z in found] == [('Nie "trzy" naraz bo spada', False)]


SLIDERS = "Army Maintenance {}%, Fort Maintenance 100%"


def test_after_loading_a_threshold_from_a_window_is_dropped_or_marked_as_old() -> None:
    game = Campaign()
    game.read(wojny="brak", suwaki_budżetu=SLIDERS.format(100), ziemie_korony="19%")
    game.shown()
    game.read("1455.1.1", run="g2", wojny="wojna 1 (wynik +0%)")
    shown = game.shown(full=True)
    assert "Żołd" not in shown and shown.count("sprzed wczytania gry: sprawdź") == 1 and "Ziemia korony 19%" in shown
    game.read("1455.2.1", run="g2", wojny="wojna 1 (wynik +0%)", ziemie_korony="18%")
    assert "sprzed wczytania" not in game.shown(full=True)


def test_the_games_own_alert_does_not_come_and_go_with_the_threshold() -> None:
    game = Campaign()
    game.read(ziemie_korony="25%", **reminders(LOW))
    assert LOW in game.shown()
    game.read("1445.2.1", ziemie_korony="19%", **reminders(LOW))
    assert "Low Crownland" not in (shown := game.shown(full=True)) and "Ziemia korony 19%" in shown
    game.read("1446.1.1", run="g2", **reminders(LOW))                 # po wczytaniu gry nikt jeszcze nie otworzył okna
    assert "Low Crownland" not in game.shown(full=True)


@pytest.mark.parametrize("values", [["16%", "21%", "26%"], ["16%", "26%"]])
def test_a_threshold_that_is_over_is_said_also_after_a_slow_way_back(values: list[str]) -> None:
    game = Campaign()
    for month, value in enumerate(values, 1):
        game.read(f"1445.{month}.1", ziemie_korony=value)
        shown = game.shown()
    assert "| zniknął |" in shown


def test_the_players_choice_outlives_a_war_and_an_earlier_save() -> None:
    game = Campaign()
    game.read(wojny="brak", suwaki_budżetu=SLIDERS.format(100))
    game.shown()
    game.alerts.apply([AlertMark(1, "gracz tak chce", "Tak ma być, wiem o tym")], "Tak ma być, wiem o tym.")
    game.read("1446.1.1", wojny="wojna 1 (wynik +0%)", suwaki_budżetu=SLIDERS.format(100))
    assert "Żołd" not in game.shown(full=True)
    game.read("1447.1.1", wojny="brak", suwaki_budżetu=SLIDERS.format(100))
    assert "Żołd" not in game.shown() and "gracz tak chce" in game.shown(full=True)
    game.read("1444.12.1", run="g2", wojny="brak", suwaki_budżetu=SLIDERS.format(100))
    assert "Żołd" not in game.shown() and "gracz tak chce" in game.shown(full=True)


def test_spending_points_does_not_make_the_technology_alert_come_back() -> None:
    game = Campaign()
    for month, points in enumerate(("510", "410", "505"), 1):
        game.read(f"1445.{month}.1", technologia="ADM 4, DIP 3, MIL 3", punkty_ADM=points)
        shown = game.shown()
        assert "zniknął" not in shown and "wrócił" not in shown


def _choose(game: Campaign, words: str = "Tak ma być, wiem o tym") -> None:
    game.shown()
    game.alerts.apply([AlertMark(1, "gracz tak chce", words)], f"{words}.")


def test_words_about_one_war_do_not_silence_the_next_one() -> None:
    game = Campaign()
    game.read(wojny="wojna 1 (wynik +60%)", suwaki_budżetu=SLIDERS.format(50))
    _choose(game)
    assert "Żołd" not in game.shown()
    game.read("1446.1.1", wojny="brak", suwaki_budżetu=SLIDERS.format(0))
    game.read("1460.1.1", wojny="wojna 1 (wynik +0%)", suwaki_budżetu=SLIDERS.format(50))
    assert "| nowy |" in game.shown()


@pytest.mark.parametrize("war_first", [True, False])
def test_the_players_choice_ends_when_the_value_is_back_to_normal(war_first: bool) -> None:
    game = Campaign()
    game.read(wojny="brak", suwaki_budżetu=SLIDERS.format(100))
    _choose(game)
    if war_first:
        game.read("1446.1.1", wojny="wojna 1 (wynik +0%)", suwaki_budżetu=SLIDERS.format(100))
    game.read("1447.1.1", wojny="brak", suwaki_budżetu=SLIDERS.format(0))
    game.read("1455.1.1", wojny="brak", suwaki_budżetu=SLIDERS.format(100))
    assert "Żołd armii 100% w pokoju" in game.shown()


def test_the_games_alert_is_shown_while_the_threshold_is_not() -> None:
    game = Campaign()
    game.read(ziemie_korony="19%", **reminders(LOW))
    game.shown()
    game.read("1445.6.1", ziemie_korony="21%", **reminders(LOW))
    assert LOW in game.shown()


def test_points_near_the_limit_do_not_send_the_player_to_overpriced_technology() -> None:
    from eu4_supporter.rules import rules
    actions = [rule.action for rule in rules() if rule.id.startswith("punkty-")]
    assert len(actions) == 3 and all("przed czasem" in action for action in actions)
    assert sum("tylko gdy nie jest przed czasem" in action for action in actions) == 2
    assert "na wojnie" in next(rule.action for rule in rules() if rule.id == "punkty-mil")   # tam przewaga bywa warta dopłaty
