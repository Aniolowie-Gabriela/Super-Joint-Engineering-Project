"""Plany modelu (plans.py): warunków pilnuje program, a plan odpala się raz."""

from __future__ import annotations

import pytest

from eu4_supporter import memory as memory_mod
from eu4_supporter import rules
from eu4_supporter.config import MAX_AGENT_STEPS
from eu4_supporter.contracts import MemoryEntry, MemoryNote, ModelError, Reminder, ToolOutcome, ToolUse, TurnFailed
from eu4_supporter.plans import MAX_ACTIVE, PLAN_SPEC, PLAN_TOOL, PlanLog
from tests.supporter.test_agent_long_talk import Bridge, make, said, texts
from tests.supporter.test_agent_loop import text_turn, tool_turn
from tests.supporter.test_memory import World, status, world  # noqa: F401 - world to fixture

RIVALS = "Za mało rywali (Too few rivals)"
CROWN = "Mało ziem korony (Low Crownland)"


class Game:
    def __init__(self) -> None:
        self.log, self.now, self.date = PlanLog(), {"złoto": "120", "wojny": "brak", rules.REMINDERS: RIVALS}, "1445.1.1"

    def plan(self, **args) -> str:
        """Pusty tekst: zapisane."""
        args = {"goal": "Wojna z Granadą", "why": "Granada jest sama i słaba", **args}
        found = self.log.prepare(args, now=self.now, date=self.date, run="g", known_alerts=["gra:Truce will expire"])
        if isinstance(found, str):
            return found
        self.log.put(*found)
        return ""

    def read(self, date: str, times: int = 1, **values: str) -> list[str]:
        """Odczyt co kilka sekund. Zwraca to, co program powiedział na głos."""
        self.date = date
        self.now |= {name.replace("_", " "): value for name, value in values.items()}
        said = []
        for _ in range(times):
            self.log.check(self.now, date, "g")
            said += self.log.to_say(self.now, date)
        return said

    def asked(self) -> str:
        """Gracz pyta, a odpowiedź się udaje."""
        text, numbers = self.log.for_model()
        self.log.seen(numbers)
        return text


@pytest.fixture
def game() -> Game:
    return Game()


def test_a_dated_plan_comes_back_once_when_its_day_comes(game: Game) -> None:
    assert game.plan(when="data", date="1447.09") == ""
    game.read("1447.8.31")
    assert "plan nr 1 | czeka | Wojna z Granadą | warunek: od 1447.9.1" in game.asked()
    game.read("1447.9.3")
    assert "plan nr 1 | SPEŁNIONY 1447.9.3 |" in game.log.for_model()[0]
    assert "SPEŁNIONY" in game.asked()                # poprzednia odpowiedź się nie udała, więc wraca
    game.read("1447.10.1")
    assert game.asked() == "" and game.log.active == []


def test_a_condition_that_is_already_met_is_not_a_plan(game: Game) -> None:
    assert "już minęła" in game.plan(when="data", date="1444.12")
    assert "już spełniony" in game.plan(when="wartość", field="złoto", at_least=100)
    assert "nie może zniknąć" in game.plan(when="alert zniknie", alert="Low Crownland")
    assert "Nie widzę teraz rozejmu" in game.plan(when="koniec rozejmu", country="GRA")
    assert "jedno z dwojga" in game.plan(when="wartość", field="złoto")
    assert game.log.items == []


def test_value_alert_and_truce_conditions(game: Game) -> None:
    game.now["rozejm GRA"] = "tak"
    assert game.plan(goal="Spłata pożyczek", when="wartość", field="złoto", at_least=400) == ""
    assert game.plan(goal="Wybór nowego rywala", when="alert zniknie", alert="Too few rivals") == ""
    assert game.plan(goal="Atak na Granadę", when="koniec rozejmu", country="gra") == ""
    assert game.log.truces == ["GRA"]
    game.read("1445.2.1", złoto="399")
    assert not any(plan.fired for plan in game.log.items)
    game.read("1445.3.1", złoto="1,204")
    assert [plan.nr for plan in game.log.items if plan.fired] == [1]
    game.read("1445.4.1", **{rules.REMINDERS: "brak"})
    assert not game.log.items[1].fired               # jeden odczyt bez alertów to jeszcze nie znak
    game.read("1445.4.2", **{"rozejm GRA": "nie"})
    game.log.check({**game.now, "rozejm GRA": "nie"}, "1445.4.3", "g")
    assert all(plan.fired for plan in game.log.items) and game.log.truces == []


def test_returning_alerts_need_no_plan(game: Game) -> None:
    for title in ("Too few rivals", "Truce will expire"):      # trwa teraz albo już w tej kampanii był
        assert "plan niepotrzebny" in game.plan(when="alert się pojawi", alert=title)
    assert "Nie znam takiego alertu" in game.plan(when="alert się pojawi", alert="Rebels everywhere")
    assert game.plan(when="alert się pojawi", alert="Disputed Succession") == ""


def test_no_two_plans_for_one_goal_and_at_most_ten(game: Game) -> None:
    assert game.plan(when="data", date="1447.9") == ""
    assert "Plan nr 1 ma już ten cel" in game.plan(goal="Wojna z Granadą.", when="data", date="1448.9")
    assert game.plan(nr=1, when="data", date="1448.9") == "" and [plan.what for plan in game.log.items] == ["1448.9.1"]
    names = ["Handel w Genui", "Unia z Litwą", "Flota galer", "Druga grupa idei", "Nowy doradca wojskowy", "Rdzenie w Neapolu",
             "Bank centralny", "Kolonia na Karaibach", "Nawrócenie Maroka"]
    assert len(names) == MAX_ACTIVE - 1
    for name in names:
        assert game.plan(goal=name, when="data", date="1450.1") == "", name
    assert "Jest już 10" in game.plan(goal="Pokój z Francją", when="data", date="1450.1")
    assert game.plan(nr=3, remove=True) == "" and game.plan(goal="Pokój z Francją", when="data", date="1450.1") == ""


def test_steps_towards_one_war_are_separate_goals(game: Game) -> None:
    for goal in ("Zbudować galery przed wojną z Granadą", "Zebrać piechotę przed wojną z Granadą", "Przygotować wojnę z Francją"):
        assert game.plan(goal=goal, when="data", date="1447.9") == "", goal
    assert "Plan nr 3 ma już ten cel" in game.plan(goal="Wojna z Francją", when="data", date="1448.9")


def test_only_a_deadline_or_a_loss_is_said_aloud_and_once(game: Game) -> None:
    assert "Na głos idzie tylko to" in game.plan(when="wartość", field="złoto", at_least=400, aloud=True)
    assert game.plan(when="data", date="1447.9", aloud=True) == ""
    assert game.read("1447.9.1", times=3) == ["Przypominam: Wojna z Granadą. Granada jest sama i słaba."]
    assert "gracz już to usłyszał" in game.asked()
    assert game.read("1447.9.2", times=3) == []


def test_loading_an_earlier_save_starts_the_conditions_over(game: Game) -> None:
    game.plan(when="data", date="1447.9", until="1448.1", aloud=True)
    assert game.read("1447.9.1") and game.asked()
    game.read("1447.3.1")
    assert "| czeka |" in game.log.for_model()[0]
    assert game.read("1447.9.1") != []
    game.read("1448.1.1")
    assert game.log.active == []
    game.read("1447.10.1")                            # wygasł dopiero później
    assert "SPEŁNIONY" in game.log.for_model()[0]


def test_a_war_plan_lasts_from_its_date_to_the_war(game: Game) -> None:
    game.plan(when="data", date="1447.9", war=True)
    assert not game.log.war_near
    game.read("1447.9.1")
    game.asked()
    assert game.log.war_near and "w toku od 1447.9.1" in game.log.for_model()[0]
    game.read("1447.12.1", wojny="wojna 1 (wynik +0%)")
    assert game.log.war_near                          # jeden odczyt to jeszcze nie wojna
    game.read("1447.12.2")
    assert not game.log.war_near and game.log.for_model() == ("", [])


def test_a_war_already_going_on_is_not_the_one_we_wait_for(game: Game) -> None:
    game.now["wojny"] = "wojna 1 (wynik +5%)"
    game.plan(when="data", date="1447.9", war=True)
    game.read("1446.1.1", times=2)
    game.read("1446.5.1", times=2, wojny="brak")
    game.read("1447.9.1", times=2)
    assert game.log.war_near
    game.read("1447.10.1", times=2, wojny="wojna 1 (wynik +0%)")
    assert not game.log.war_near


def test_someone_elses_war_before_the_date_does_not_end_a_war_plan(game: Game) -> None:
    game.plan(when="data", date="1447.9", war=True, aloud=True)
    game.read("1446.6.1", times=3, wojny="wojna 1 (wynik +0%)")
    game.read("1447.1.1", times=3, wojny="brak")
    assert game.read("1447.9.1", times=2) and game.log.war_near


def test_a_truce_plan_outlives_the_longest_truce(game: Game) -> None:
    game.now["rozejm GRA"] = "tak"
    game.plan(goal="Atak na Granadę", when="koniec rozejmu", country="GRA")
    game.read("1459.12.1")
    assert len(game.log.active) == 1
    game.read("1460.1.1", **{"rozejm GRA": "nie"})
    assert game.log.items[0].fired


def test_a_save_from_before_the_truce_does_not_end_it(game: Game) -> None:
    game.now["rozejm GRA"] = "tak"
    game.plan(goal="Atak na Granadę", when="koniec rozejmu", country="GRA", aloud=True)
    game.plan(goal="Wybór nowego rywala", when="alert zniknie", alert="Too few rivals", aloud=True, loss="Mniej punktów.")
    for date in ("1444.12.1", "1445.1.1", "1445.6.1"):   # także w dniu założenia planu: ta gra toczy się inaczej
        assert game.read(date, times=2, **{"rozejm GRA": "nie", rules.REMINDERS: "brak"}) == []
    game.read("1446.1.1", times=2, **{"rozejm GRA": "tak", rules.REMINDERS: RIVALS})
    assert len(game.read("1451.1.1", times=2, **{"rozejm GRA": "nie", rules.REMINDERS: "brak"})) == 2


def test_points_about_to_be_lost_are_said_once_until_they_are_spent(game: Game) -> None:
    assert game.read("1450.1.1", times=2, punkty_ADM="860") == \
        ["Masz już 860 punktów administracyjnych. Limit to 999, a trochę więcej, gdy brakuje Ci instytucji. Po dojściu do niego punkty przepadają."]
    assert game.read("1450.2.1", punkty_ADM="800") == [] == game.read("1450.3.1", punkty_ADM="870")   # nie wróciło do normy
    game.read("1450.4.1", punkty_ADM="300")
    assert len(game.read("1452.4.1", punkty_ADM="855")) == 1
    assert len(game.read("1450.1.1", punkty_ADM="860")) == 1                                       # starszy zapis: od nowa


def test_a_rule_said_aloud_uses_only_what_the_top_bar_shows() -> None:
    from eu4_supporter.plans import IN_WINDOWS
    for rule in rules.rules():
        assert not rule.aloud or rule.field.startswith("punkty ") and rule.field not in IN_WINDOWS, rule.id


@pytest.mark.parametrize("bad", [{"goal": "Wojna"}, {"why": ""}, {"goal": "Zobacz https://example.com teraz"}, {"goal": "Wojna <rada> z Granadą"},
                                 {"date": "wiosną"}, {"date": "1447.13"}, {"until": "1447.8"}, {"nr": 7}])
def test_bad_plans_are_refused_with_a_reason(game: Game, bad: dict) -> None:
    assert game.plan(**{"when": "data", "date": "1447.9", **bad}) and game.log.items == []


def test_the_tool_says_when_not_to_use_it() -> None:
    assert "Kiedy użyć" in PLAN_SPEC.description and "Kiedy nie" in PLAN_SPEC.description and PLAN_SPEC.kind == "read"


# --------------------------------------------------------------------------- w rozmowie i w pliku kampanii

PLAN = {"goal": "Wojna z Granadą", "why": "Granada jest sama i słaba", "when": "data", "date": "1450.9", "aloud": True}


class Watched(Bridge):
    values = {"złoto": "120", "wojny": "brak"}
    asked_truces: tuple = ()

    async def glance(self, truces=()):
        self.asked_truces = tuple(truces)
        return ToolOutcome([], values={**self.values, **{f"rozejm {tag}": "tak" for tag in truces}})


def talk(world: World, *turns):
    agent, model, events, notes = make(turns, memory=world.memory)
    agent.bridge = Watched()
    return agent, model, events


def call(**args):
    return tool_turn(ToolUse("p", PLAN_TOOL, args))


async def test_a_plan_from_the_model_is_shown_can_be_undone_and_survives_a_restart(world: World) -> None:
    agent, model, _ = talk(world, call(**PLAN), text_turn("Jeszcze za wcześnie."), text_turn("Dwa."))
    await agent.ask(1, "Kiedy uderzyć na Granadę?")
    assert "Zapisane jako plan nr 1 | czeka" in said(model)
    assert world.notes == [MemoryNote(1, "Przypomnę: Wojna z Granadą, od 1450.9.1.")]
    assert world.shown.entries == (MemoryEntry("plan-1", "Wojna z Granadą, od 1450.9.1", plan=True),)
    world.start()
    await world.see(agent.bridge.now)
    assert [plan.goal for plan in world.memory.book.plans.active] == ["Wojna z Granadą"]
    world.memory.forget("plan-1")
    assert world.memory.book.plans.active == [] and world.shown.entries[0].removed
    world.memory.remember("plan-1")
    assert len(world.memory.book.plans.active) == 1 and not world.shown.entries[0].removed


async def test_undo_takes_the_plan_back(world: World) -> None:
    agent, _, _ = talk(world, call(**PLAN), text_turn("Dobrze."))
    await agent.ask(1, "Przypomnij mi o Granadzie.")
    world.memory.undo(1)
    assert world.memory.book.plans.items == [] and world.notes[-1] == MemoryNote(1, memory_mod.UNDONE, undo=False)


async def test_a_failed_answer_leaves_no_plan(world: World) -> None:
    agent, _, events = talk(world, call(**PLAN), ModelError("Brak sieci."))
    await agent.ask(1, "Kiedy uderzyć na Granadę?")
    assert isinstance(events[-1], TurnFailed) and world.memory.book.plans.items == [] and world.notes == []


async def test_between_questions_the_program_says_it_once_and_the_model_hears_of_it(world: World) -> None:
    agent, model, events = talk(world, call(**PLAN), text_turn("Czekaj."), text_turn("Ruszaj."), text_turn("Dalej."))
    await agent.ask(1, "Kiedy uderzyć na Granadę?")
    await agent.look(agent.bridge.now)
    assert not [e for e in events if isinstance(e, Reminder)]
    agent.bridge.now = status(date="1450.9.4")
    await agent.follow_campaign(agent.bridge.now)
    for _ in range(3):
        await agent.look(agent.bridge.now)
    assert [e for e in events if isinstance(e, Reminder)] == [Reminder("Przypominam: Wojna z Granadą. Granada jest sama i słaba.")]
    await agent.ask(2, "Co teraz?")
    sent = texts(model.seen[-1][-1])
    assert "SPEŁNIONY 1450.9.4, gracz już to usłyszał" in sent[-2] and sent[-1].endswith("Co teraz?")   # tuż przed pytaniem
    await agent.ask(3, "A flota?")
    assert "Plany tej kampanii" not in said(model) and world.shown.entries == ()


async def test_nothing_is_read_between_questions_while_an_answer_is_on_the_way(world: World) -> None:
    agent, _, _ = talk(world, text_turn("Raz."))
    await world.see(agent.bridge.now)
    agent.busy = True
    agent.bridge.glance = None
    await agent.look(agent.bridge.now)


async def test_a_truce_is_checked_before_and_watched_after(world: World) -> None:
    agent, model, _ = talk(world, call(goal="Atak na Granadę", why="Mają mało wojska", when="koniec rozejmu", country="gra"), text_turn("Dobrze."))
    await agent.ask(1, "Kiedy znów na Granadę?")
    assert "Zapisane jako plan nr 1" in said(model)
    await agent.look(agent.bridge.now)
    assert agent.bridge.asked_truces == ("GRA",)


async def test_a_near_war_turns_the_peace_rules_off(world: World) -> None:
    agent, model, _ = talk(world, call(**{**PLAN, "war": True}), text_turn("Czekaj."), text_turn("Ruszaj."))

    async def state(whole: bool):
        return ToolOutcome([{"type": "text", "text": "Kraj."}], values={"wojny": "brak", "suwaki budżetu": "Army Maintenance 0%"})

    agent.bridge.state = state
    await agent.ask(1, "Kiedy uderzyć na Granadę?")
    assert "wojna jest w planie" not in said(model)
    agent.bridge.now = status(date="1450.9.4")
    await agent.ask(2, "Co teraz?")
    assert "Żołd armii 0%, a wojna jest w planie" in said(model)


async def test_a_plan_moved_to_a_later_date_waits_again(world: World) -> None:
    agent, _, events = talk(world, call(**PLAN), text_turn("Czekaj."), call(**{**PLAN, "nr": 1, "date": "1451.9"}), text_turn("Dobrze."))
    await agent.ask(1, "Kiedy uderzyć na Granadę?")
    agent.bridge.now = status(date="1450.9.4")
    await agent.ask(2, "Przesuń to o rok.")
    assert [entry.text_pl for entry in world.shown.entries] == ["Wojna z Granadą, od 1451.9.1"]
    agent.bridge.now = status(date="1451.9.4")
    await agent.follow_campaign(agent.bridge.now)
    await agent.look(agent.bridge.now)
    assert len([e for e in events if isinstance(e, Reminder)]) == 1


async def test_everything_from_one_look_is_one_reminder(world: World) -> None:
    agent, _, events = talk(world, call(**PLAN), text_turn("Czekaj."))
    await agent.ask(1, "Kiedy uderzyć na Granadę?")
    agent.bridge.now, agent.bridge.values = status(date="1450.9.4"), {**Watched.values, "punkty ADM": "900", "punkty MIL": "880"}
    await agent.follow_campaign(agent.bridge.now)
    await agent.look(agent.bridge.now)
    said, = [e.text_pl for e in events if isinstance(e, Reminder)]
    assert "Wojna z Granadą" in said and "900 punktów administracyjnych" in said and "880 punktów wojskowych" in said


async def test_an_answer_that_ran_out_of_steps_uses_no_plan_up(world: World) -> None:
    agent, _, events = talk(world, call(**PLAN), text_turn("Czekaj."), *(tool_turn(ToolUse(f"t{n}", "tongs_player", {})) for n in range(MAX_AGENT_STEPS + 3)))
    await agent.ask(1, "Kiedy uderzyć na Granadę?")
    agent.bridge.now = status(date="1450.9.4")
    await agent.ask(2, "Co teraz?")
    assert "zbyt wielu kroków" in events[-1].answer_markdown
    plan, = world.memory.book.plans.active
    assert plan.fired and not plan.seen


async def test_an_old_war_in_an_earlier_save_does_not_end_the_plan(world: World) -> None:
    world.save(date="1450.5.1")
    agent, _, _ = talk(world, call(**{**PLAN, "war": True}), text_turn("Czekaj."), text_turn("Ruszaj."))
    await agent.ask(1, "Kiedy uderzyć na Granadę?")
    agent.bridge.now = status(date="1452.1.1")
    await agent.follow_campaign(agent.bridge.now)
    for _ in range(2):
        await agent.look(agent.bridge.now)
    agent.bridge.now, agent.bridge.values = status(date="1450.12.1", session=2), {**Watched.values, "wojny": "wojna 1 (wynik +5%)"}
    world.save(date="1450.12.1", name="stary.eu4")
    for _ in range(3):
        await agent.follow_campaign(agent.bridge.now)
        await agent.look(agent.bridge.now)
    assert len(world.memory.book.plans.active) == 1
