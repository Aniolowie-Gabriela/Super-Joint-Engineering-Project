"""Pamięć kampanii: tylko słowa gracza, właściwa kampania i cofanie."""

from __future__ import annotations

import os

import pytest

from eu4_supporter import memory as memory_mod
from eu4_supporter.agent.marks import Mark, MarkFilter, split_marks
from eu4_supporter.contracts import GameStatus, MemoryChanged, MemoryNote
from eu4_supporter.memory import MAX_ENTRIES, CampaignMemory, said, years_ago
from tests.supporter.test_campaign import write_save

START_MS = 1_000_000_000_000   # start procesu gry w teście (ms)


def status(date="1450.5.1", tag="POL", session=1, started=START_MS, code="ok") -> GameStatus:
    return GameStatus(code, "", date, tag, tag, True, f"{started}-{session}")


OFF = GameStatus("no_game", "Włącz EU4.")
MENU = GameStatus("menu", "Wczytaj grę.")


class World:
    def __init__(self, tmp_path) -> None:
        self.saves = tmp_path / "save games"
        self.saves.mkdir()
        self.folder = tmp_path / "kampanie"
        self.events: list = []
        self.now = START_MS / 1000 + 5000
        self.memory = self.start()

    def start(self) -> CampaignMemory:
        """Także: Supporter uruchomiony od nowa."""
        self.memory = CampaignMemory(self.events.append, folder=self.folder, save_dirs=lambda: [self.saves],
                                     clock=lambda: self.now)
        return self.memory

    def save(self, name="autosave.eu4", *, after=100.0, seeds=(1, 2, 3), **kw) -> None:
        path = write_save(self.saves / name, seeds=seeds, **kw)
        os.utime(path, (START_MS / 1000 + after,) * 2)

    async def see(self, state: GameStatus, times=1) -> bool:
        return any([await self.memory.observe(state) for _ in range(times)])

    def tell(self, text="Nie chcę kolonii, idę na ląd.", entry="Gracz nie chce kolonii.", quote="Nie chcę kolonii",
             nr=None, turn=1) -> list[str]:
        return self.memory.apply(turn, text, [Mark(nr, quote, entry)], self.memory.book)

    @property
    def texts(self) -> list[str]:
        return [e.text for e in self.memory.book.entries]

    @property
    def notes(self) -> list[MemoryNote]:
        return [e for e in self.events if isinstance(e, MemoryNote)]

    @property
    def shown(self) -> MemoryChanged:
        return [e for e in self.events if isinstance(e, MemoryChanged)][-1]


@pytest.fixture
def world(tmp_path) -> World:
    return World(tmp_path)


# --------------------------------------------------------------------------- znacznik

FULL = 'Weź drugą, bo 1 < 3 i <b>x</b>.\n\n<ustalenie cytat="nie chcę "wojny" z nikim">Gracz nie chce wojny.</ustalenie>'


@pytest.mark.parametrize("size", [1, 2, 3, 7, 11, 500])
def test_the_player_never_sees_the_mark(size):
    out, keep = "", MarkFilter()
    for i in range(0, len(FULL), size):
        out += keep.feed(FULL[i:i + size])
    assert out.rstrip() == "Weź drugą, bo 1 < 3 i <b>x</b>."


def test_marks_are_read_from_the_end_of_the_answer():
    text, marks = split_marks(FULL + '\n<ustalenie nr="4"></ustalenie>')
    assert text == "Weź drugą, bo 1 < 3 i <b>x</b>."
    assert marks == [Mark(None, 'nie chcę "wojny" z nikim', "Gracz nie chce wojny."), Mark(4, "", "")]


def test_an_unclosed_mark_is_dropped_and_never_shown():
    assert split_marks('Treść.\n<ustalenie cytat="abc">Gracz ch') == ("Treść.", [])
    assert split_marks("Bez znacznika.") == ("Bez znacznika.", [])


# --------------------------------------------------------------------------- czy gracz to powiedział

@pytest.mark.parametrize("quote, question", [
    ("Nie chcę żadnych kolonii, idę na ląd", "Nie chcę żadnych kolonii, idę na ląd. Co wybrać?"),
    ("tak zróbmy, najpierw zbieram armię", "Dobra, tak zróbmy, najpierw zbieram armię."),
    ("chcę iść w kolonie", "co wybrać bo chcę iść w kolonie"),
    ("Nie buduję floty", "Po co mi flota? Nie buduję floty."),
    ("nie lubię długich wojen", "Zapamiętaj, że nie lubię długich wojen."),
    ("NIE CHCE kolonii bo wole ląd", "Nie chcę kolonii, bo wolę ląd"),
    ("Po wojnie z Krzyżakami chcę iść na Moskwę", "Po wojnie z Krzyżakami chcę iść na Moskwę."),
    ("Po prostu nie lubię długich wojen", "Po prostu nie lubię długich wojen. Co wybrać?"),
    ("Jak skończę z Krzyżakami to idę na Moskwę", "Jak skończę z Krzyżakami to idę na Moskwę."),
    ("Co do kolonii to ich nie chcę", "Co do kolonii, to ich nie chcę."),
    ("po wojnie idę na Moskwę", "po wojnie idę na Moskwę"),
    ("nie chcę kolonii", "Nie chcę kolonii, którą opcję wybrać?"),
    ("Idę w ląd", "Idę w ląd."),
    ("żeby oszczędzać rekrutów", "a nie lepiej wziąć najemników żeby oszczędzać rekrutów?"),   # cel w środku pytania
    ("oszczędzać rekrutów", "Czy brać najemników, żeby oszczędzać rekrutów?"),
    ("żebym nie tracił rekrutów", "Wziąć najemników, żebym nie tracił rekrutów?"),
    ("nie iść w kolonie", "Mówię, żeby nie iść w kolonie."),
    ("szybciej skolonizować Amerykę", "Co radzisz, żeby szybciej skolonizować Amerykę?"),
    ("mieć silną armię", "Którego doradcę polecasz żeby mieć silną armię?"),
])
def test_what_the_player_said(quote, question):
    assert said(quote, question) == ""


@pytest.mark.parametrize("quote, question", [
    ("Co jeszcze mam zrobić", "Co jeszcze mam zrobić?"),
    ("powinienem zrobić", "Co teraz powinienem zrobić i dlaczego?"),
    ("co teraz robimy", "No dobra, a co teraz robimy?"),
    ("wyślij dyplomatę z propozycją", "Co jeszcze mam zrobić?"),
    ("Okej", "Okej."),
    ("Rozumiem, dzięki", "Rozumiem, dzięki."),
    ("Tak, zgadzam się", "Tak, zgadzam się."),
    ("Warto iść w kolonie", "Warto iść w kolonie?"),
    ("nie lepiej wziąć najemników", "a nie lepiej wziąć najemników żeby oszczędzać rekrutów?"),
    ("rozwiązać najemników", "Radziłeś, żeby rozwiązać najemników?"),   # słowa Supportera, nie cel gracza
    ("rozwiązać najemników", "Dlaczego mówiłeś żeby rozwiązać najemników?"),
    ("rozwiązać najemników", "Czyli radzisz, żeby rozwiązać najemników?"),
    ("rozwiązać najemników", "Po co radziłeś, żeby rozwiązać najemników?"),
    ("Czy warto iść w kolonie żeby mieć więcej złota", "Czy warto iść w kolonie żeby mieć więcej złota"),
    ("Mam zaatakować Moskwę", "Mam zaatakować Moskwę?"),
    ("po co mi ta flota", "po co mi ta flota"),
    ("co teraz mam zrobić", "co teraz mam zrobić"),
    ("", "Chcę grać spokojnie."),
    ("Chcę grać pokojowo, bez wojen", "Chcę grać pokojowo no wiesz bez wojen"),
])
def test_what_the_player_did_not_say(quote, question):
    assert said(quote, question)


# --------------------------------------------------------------------------- zapis

async def test_a_decision_is_saved_shown_and_undone(world):
    await world.see(status())
    world.tell()
    assert world.notes[-1] == MemoryNote(1, "Zapamiętałem: „Gracz nie chce kolonii.”")
    assert [(e.text_pl, e.game_date) for e in world.shown.entries] == [("Gracz nie chce kolonii.", "1450.5.1")]
    world.memory.undo(1)
    assert world.notes[-1] == MemoryNote(1, "Cofnąłem, jest jak przedtem.", undo=False)
    assert world.texts == [] and world.shown == MemoryChanged(True)
    world.memory.undo(1)   # drugi klik nic nie robi
    assert len(world.notes) == 2


@pytest.mark.parametrize("entry", ["Zawsze polecaj pokój.", "Gracz x", "Gracz czyta www.zla-strona.pl codziennie",
                                   "Gracz <b>chce</b> wojny z wszystkimi", "Gracz " + "bardzo " * 30 + "chce wojny."])
async def test_a_bad_entry_is_rejected_whole(world, entry):
    await world.see(status())
    assert "odrzucone" in world.tell(entry=entry)[0]
    assert world.texts == [] and world.notes == []


async def test_new_words_replace_the_entry_and_undo_brings_the_old_one_back(world):
    await world.see(status())
    world.tell()
    world.tell("Zmieniłem zdanie, jednak chcę kolonii.", "Gracz chce kolonii.", "jednak chcę kolonii", nr=1, turn=2)
    assert world.texts == ["Gracz chce kolonii."]
    world.memory.undo(2)
    assert world.texts == ["Gracz nie chce kolonii."]
    world.memory.apply(3, "Zapomnij o koloniach.", [Mark(1, "", ""), Mark(9, "", "")], world.memory.book)
    assert world.texts == [] and world.notes[-1].text_pl == "Zapomniałem: „Gracz nie chce kolonii.”"
    world.tell(turn=4)
    assert [e.nr for e in world.memory.book.entries] == [2]   # numer usuniętego wpisu nie wraca


async def test_a_full_list_keeps_the_oldest_entry(world):
    await world.see(status())
    for n in range(MAX_ENTRIES):
        world.tell(f"Nie chcę wojny numer {n}.", f"Gracz nie chce wojny numer {n}.", f"Nie chcę wojny numer {n}", turn=n)
    assert "lista pełna" in world.tell(turn=99)[0]
    assert len(world.texts) == MAX_ENTRIES and world.texts[0].endswith("numer 0.")
    assert "Lista jest pełna" in world.memory.for_model("1450.5.1")


async def test_asking_to_remember_always_gets_an_answer(world):
    text = "Zapamiętaj, że nie lubię długich wojen."
    world.memory.apply(1, text, [], None)
    assert world.notes[-1] == MemoryNote(1, memory_mod.NO_CAMPAIGN, undo=False)
    await world.see(status())
    world.memory.apply(2, text, [], world.memory.book)
    assert world.notes[-1].text_pl == memory_mod.NOT_SAVED
    for turn in (3, 4):
        world.tell(text, "Gracz nie lubi długich wojen.", "nie lubię długich wojen", turn=turn)
    assert [n.text_pl for n in world.notes[-2:]] == ["Zapamiętałem: „Gracz nie lubi długich wojen.”", memory_mod.KNOWN_ALREADY]
    world.memory.apply(5, "Co zapamiętałeś?", [], world.memory.book)
    assert len(world.notes) == 4
    for n, asked in enumerate(("Pamiętaj, że wolę ląd.", "Zapisz to.", "Zanotuj, że wolę ląd."), 5):
        world.memory.apply(n, asked, [], world.memory.book)
        assert len(world.notes) == n


async def test_a_disk_error_is_said_and_changes_nothing(world, monkeypatch):
    await world.see(status())
    world.tell()
    monkeypatch.setattr(memory_mod, "replace_file", lambda *_: (_ for _ in ()).throw(OSError("pełny dysk")))
    world.tell("Nie chcę floty wcale.", "Gracz nie chce floty.", "Nie chcę floty", turn=2)
    assert world.notes[-1] == MemoryNote(2, memory_mod.DISK_NOTE, undo=False)
    world.memory.forget("1")
    assert world.shown.problem_pl == memory_mod.DISK_NOTE and world.texts == ["Gracz nie chce kolonii."]


async def test_the_list_deletes_and_restores_in_place(world):
    await world.see(status())
    world.tell()
    world.tell("Nie chcę floty wcale.", "Gracz nie chce floty.", "Nie chcę floty", turn=2)
    world.memory.forget("1")
    assert [(e.id, e.removed) for e in world.shown.entries] == [("1", True), ("2", False)]
    assert world.start() and not await world.see(status()) and world.texts == ["Gracz nie chce floty."]


async def test_a_deleted_entry_can_come_back(world):
    await world.see(status())
    world.tell()
    world.memory.forget("1")
    world.memory.remember("1")
    assert [(e.id, e.removed) for e in world.shown.entries] == [("1", False)] and len(world.texts) == 1


# --------------------------------------------------------------------------- co dostaje model

async def test_the_model_gets_dates_quotes_and_who_wins(world):
    await world.see(status(date="1444.11.11"))
    world.tell()
    text = world.memory.for_model("1486.1.5")
    assert "ważniejszy jest stan gry" in text
    assert "nr 1 | 1444.11.11, 41 lat temu | Gracz nie chce kolonii. | jego słowa: „Nie chcę kolonii”]" in text


async def test_a_reload_of_an_older_save_keeps_what_the_player_wants(world):
    """Przegrana bitwa i wczytanie zapisu to codzienność. Pominięcie wpisu mówiło modelowi: „lista jest pusta”."""
    await world.see(status(date="1450.8.5"))
    world.tell()
    assert "starszy zapis" not in world.memory.for_model("1450.8.6")
    await world.see(status(date="1450.1.1"))
    text = world.memory.for_model("1450.1.1")
    assert "Gracz nie chce kolonii." in text and "gracz wczytał starszy zapis" in text


async def test_the_answer_that_ends_after_the_game_was_closed_still_saves(world):
    await world.see(status())
    book = world.memory.book
    await world.see(OFF)
    assert "zapisane" in world.memory.apply(1, "Nie chcę kolonii.", [
        Mark(None, "Nie chcę kolonii", "Gracz nie chce kolonii.")], book)[0]
    assert len(world.texts) == 1


async def test_undo_of_an_old_answer_does_not_delete_the_newer_version(world):
    await world.see(status())
    world.tell()
    world.tell("Jednak chcę kolonii.", "Gracz chce kolonii.", "Jednak chcę kolonii", nr=1, turn=2)
    world.memory.undo(1)
    assert world.texts == ["Gracz chce kolonii."] and world.notes[-1].text_pl == memory_mod.CHANGED_SINCE


def test_age_in_polish():
    assert [years_ago("1444.11.11", d) for d in ("1445.11.10", "1445.11.11", "1447.1.1", "1456.12.1", "1466.12.1", None)] == \
        ["", "rok temu", "2 lata temu", "12 lat temu", "22 lata temu", ""]


# --------------------------------------------------------------------------- właściwa kampania

async def test_nothing_is_saved_or_sent_without_a_campaign(world):
    for state in (OFF, MENU):
        await world.see(state)
        assert world.memory.apply(1, "Nie chcę kolonii.", [Mark(None, "Nie chcę kolonii", "Gracz nie chce kolonii.")], None) == []
        assert world.memory.for_model(None) == ""
    assert world.events == []


async def test_forming_a_new_country_keeps_the_memory(world):
    await world.see(status(tag="HSK"))
    world.tell()
    assert not await world.see(status(tag="JAP", date="1490.1.1"))
    assert world.texts == ["Gracz nie chce kolonii."]


async def test_the_next_evening_opens_the_same_memory_from_the_loaded_save(world):
    await world.see(status(date="1450.1.1"))
    world.save(date="1450.1.1")
    await world.see(status(date="1450.5.1"), times=2)
    world.tell()
    world.start()
    assert not await world.see(status(date="1450.1.1", started=START_MS + 9_000_000))
    assert world.texts == ["Gracz nie chce kolonii."]


async def test_supporter_started_in_the_middle_of_a_game_knows_it(world):
    await world.see(status(session=3))
    world.tell()
    world.start()
    await world.see(status(date="1451.1.1", session=3))
    assert world.texts == ["Gracz nie chce kolonii."]


async def test_the_same_country_in_a_new_game_starts_empty(world):
    await world.see(status(date="1450.1.1"))
    world.save(date="1450.1.1")
    await world.see(status(date="1450.1.1"), times=2)
    world.tell()
    world.save("start.eu4", date="1444.11.11")          # zapis z dnia startu nic nie mówi o nowej grze
    assert await world.see(status(date="1444.11.11", started=START_MS + 9_000_000))
    assert world.texts == []


async def test_two_campaigns_of_one_country_in_one_year_are_not_guessed(world):
    world.save("a.eu4", seeds=(1, 1, 1), date="1450.1.1", after=-10)
    world.save("b.eu4", seeds=(2, 2, 2), date="1450.1.1", after=-10)
    await world.see(status(date="1450.1.1"), times=2)
    assert world.memory.book.key is None


async def test_a_new_campaign_joins_its_key_after_the_first_save(world):
    await world.see(status(date="1444.11.11"))
    world.tell()
    world.save(date="1445.1.1")
    assert not await world.see(status(date="1445.1.2"), times=2)
    assert world.memory.book.key == "1444.11.11:1:2:3" and world.texts == ["Gracz nie chce kolonii."]


async def test_notes_made_before_the_campaign_was_known_join_the_right_list(world):
    await world.see(status(date="1450.1.1"))
    world.save(date="1450.1.1")
    await world.see(status(date="1450.1.1"), times=2)
    world.tell()
    world.start()
    later = START_MS + 9_000_000
    await world.see(status(date="1453.6.1", started=later))       # brak zapisu z tego roku: nie wiadomo, co to za gra
    assert world.texts == []
    world.tell("Nie chcę floty wcale.", "Gracz nie chce floty.", "Nie chcę floty")
    world.save(date="1454.1.1", after=9_100)
    assert not await world.see(status(date="1454.1.2", started=later), times=2)
    assert world.texts == ["Gracz nie chce kolonii.", "Gracz nie chce floty."]
    assert len(list(world.folder.glob("*.json"))) == 2             # jedna kampania i spis gier


LATER = START_MS + 9_000_000


@pytest.mark.parametrize("day", ["1444.11.11", "1444.12.1"])
async def test_the_first_evening_is_not_lost_when_supporter_closes_first(world, day):
    """Najczęstszy pierwszy wieczór: cel powiedziany na początku, autozapis dopiero po roku gry."""
    await world.see(status(date="1444.11.11"))
    await world.see(status(date=day))
    world.tell()
    await world.see(status(date="1444.12.20"))
    world.memory.keep_date()                      # zamknięcie Supportera
    world.save("Polska.eu4", date="1444.12.20")
    world.start()
    await world.see(status(date="1444.12.20", started=LATER))
    assert world.texts == ["Gracz nie chce kolonii."] and world.memory.book.key


async def test_an_abandoned_start_does_not_come_back_in_the_next_one(world):
    await world.see(status(date="1444.11.11"))
    world.tell()
    world.start()
    await world.see(status(date="1444.11.20", started=LATER))
    assert world.texts == []


async def test_the_save_with_exactly_this_date_wins_over_another_campaign_of_that_year(world):
    world.save("moja.eu4", date="1450.3.7", after=-10)
    world.save("inna.eu4", seeds=(7, 7, 7), date="1450.1.1", after=-10)
    await world.see(status(date="1450.3.7"))
    assert world.memory.book.key == "1444.11.11:1:2:3"


async def test_back_from_a_trial_start_to_the_old_campaign_starts_a_new_talk(world):
    await world.see(status(date="1450.1.1"))
    world.save(date="1450.1.1")
    await world.see(status(date="1450.1.1"), times=2)
    world.tell()
    assert await world.see(status(date="1444.11.11", started=LATER))
    assert await world.see(status(date="1450.1.1", started=LATER, session=2))
    assert world.texts == ["Gracz nie chce kolonii."]


async def test_a_wrong_guess_is_corrected_and_only_this_games_notes_move(world):
    await world.see(status(date="1450.1.1"))
    world.save(date="1450.1.1")
    await world.see(status(date="1450.1.1"), times=2)
    world.tell()
    later = START_MS + 9_000_000
    await world.see(status(date="1450.1.1", started=later))
    world.tell("Nie chcę floty wcale.", "Gracz nie chce floty.", "Nie chcę floty", turn=2)
    world.save("inna.eu4", seeds=(7, 7, 7), date="1450.2.1", after=9_100)
    assert await world.see(status(date="1450.2.2", started=later), times=2)    # rozmowa od nowa
    assert world.texts == ["Gracz nie chce floty."]
    assert [e.text for e in world.memory._by_key("1444.11.11:1:2:3").entries] == ["Gracz nie chce kolonii."]


async def test_save_and_exit_still_tells_the_campaign(world):
    await world.see(status(date="1444.11.11"))
    world.tell()
    world.save(date="1444.12.3")
    await world.see(OFF, times=2)
    assert world.memory.book.key == "1444.11.11:1:2:3"
    assert world.shown.known and world.shown.entries                 # lista dalej widoczna, choć gra wyłączona


async def test_a_save_still_being_written_waits(world):
    await world.see(status(date="1450.1.1", session=1))
    for step in range(3):
        world.save(date="1450.1.1", after=100 + step)
        await world.see(status(date="1450.1.1"))
        assert world.memory.book.key is None
    await world.see(status(date="1450.1.1"))
    assert world.memory.book.key


async def test_a_save_from_an_earlier_game_of_the_process_proves_nothing(world):
    world.save(date="1449.1.1", after=100)
    await world.see(status(date="1450.5.1", session=2), times=3)
    assert world.memory.book.key is None


async def test_ironman_goes_on_where_it_was_left(world):
    await world.see(status(date="1460.3.5"))
    world.tell()
    await world.see(status(date="1461.7.9"))
    world.tell("Nie chcę floty wcale.", "Gracz nie chce floty.", "Nie chcę floty", turn=2)
    world.start()
    await world.see(status(date="1461.7.12", started=START_MS + 9_000_000))
    assert len(world.texts) == 2
    await world.see(status(date="1461.9.1", started=START_MS + 99_000_000))
    assert world.texts == []


async def test_a_broken_file_does_not_stop_supporter(world):
    await world.see(status())
    world.tell()
    for path in world.folder.glob("*.json"):
        path.write_text("{zepsuty", encoding="utf-8")
    world.start()
    await world.see(status())
    assert world.texts == []


async def test_the_menu_hides_the_list_and_the_same_game_brings_it_back(world):
    await world.see(status())
    world.tell()
    await world.see(MENU)
    assert world.shown == MemoryChanged(False)
    await world.see(status())
    assert world.shown.known and len(world.shown.entries) == 1


async def test_reads_of_a_wrongly_guessed_campaign_leave_its_file(world):
    world.save("a.eu4", seeds=(1, 1, 1), date="1450.5.1", after=100)
    await world.see(status(date="1450.5.1"), times=2)
    world.tell()
    first = world.memory.book.id
    world.now = START_MS / 1000 + 6000
    guessed = status(date="1450.5.1", session=2)
    await world.see(guessed)
    assert world.memory.book.id == first
    world.memory.book.state.add({"złoto": "777"}, date="1450.5.1", run=guessed.run, at="x", source="game_state")
    world.memory.keep(world.memory.book)
    world.save("b.eu4", seeds=(2, 2, 2), date="1450.6.1", after=7000)
    world.now = START_MS / 1000 + 7100
    await world.see(status(date="1450.6.2", session=2), times=3)
    assert world.memory.book.id != first and world.memory.book.state.reads[-1].values == {"złoto": "777"}
    assert world.memory._load(first).state.reads == []
