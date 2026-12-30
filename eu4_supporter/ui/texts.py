"""Wszystkie własne napisy UI w jednym miejscu (docs/ux-spec.md, p. 7).

Supporter mówi w 1. osobie rodzaju męskiego, do gracza „Ty/Twój” wielką literą. Teksty rdzenia
(``message_pl``) UI pokazuje bez zmian; tu są tylko napisy, które tworzy samo UI.
"""

from __future__ import annotations

import re

APP_NAME = "EU4 Supporter"

# --- pasek główny
ASK = "Zapytaj"
ASK_HINT = "Ctrl+Shift+A"
ASK_HINT_VOICE = "głosem · F8"
ASK_HINT_VOICE_ONLY = "głosem"
ASK_VOICE_TIP = "Kliknij i mów. To samo robi F8 i Ctrl+Shift+A."
LISTENING_TIP = "Kliknij, gdy skończysz."
SEAL_TIP = "Rozmowa i pisanie. Złap i przeciągnij, żeby przesunąć."
STOP = "Zatrzymaj"
STOP_TIP = "Ctrl+Shift+{key}"
STOP_IN_TURN = "Zatrzymaj (Ctrl+Shift+{key})"
FOLD = "Zwiń"
FOLD_TIP = "Zostanie mały pasek. Klik w S przywraca wszystko."

# --- linia zmian
READY = "Gotowy. Zapytaj, co wybrać."
STARTING = "Uruchamiam się…"
CORE_FAILED = "Nie mogę się uruchomić. Zamknij Supportera i uruchom go ponownie."
WORKING = "Sprawdzam w Twojej grze…"
READING = "Czytam stan gry…"
THINKING = "Myślę…"
STOPPING = "Zatrzymuję się…"
STOPPED = "Zatrzymałem się."
WHOLE_ANSWER = "Cała odpowiedź"
CONNECTED = "Połączyłem się z grą."
QUEUED_LINE = "Mam Twoje pytanie. Zajmę się nim zaraz po bieżącym zadaniu."
UNDO = "Cofnij"
LINK_OPENED = "Otworzyłem link w przeglądarce. Wróć do gry: Alt+Tab."
HOTKEY_TAKEN = "Skrót Ctrl+Shift+A zajął inny program. Klikaj Zapytaj."
STOP_KEY_TAKEN = "Skrót Ctrl+Shift+{key} jest zajęty. Zmień go"
LISTENING = "Słucham… Powiedz pytanie."
LISTENING_HOLD = "Słucham… Puść F8, gdy skończysz."
CANCEL = "Anuluj"
HEARD = "„{text}”"
FIX_HEARD = "Popraw"
FIX_HEARD_TIP = "Zatrzymaj i popraw pytanie"
SPEAKING = "Mówię…"
HUSH = "Ucisz"
SPEECH_FAILED = "Nie mogę mówić na głos. Odpowiedź jest w rozmowie."
WRITING_DOWN = "Zapisuję Twoje pytanie…"
VOICE_READY = "Popraw, jeśli trzeba, i naciśnij Enter."
VOICE_HOTKEY_TAKEN = "Klawisz F8 zajął inny program. Klikaj Zapytaj."
NO_KEY_LATER = "Bez klucza nie pomogę. Kliknij Zapytaj."
KEY_SAVED_RESEND = "Klucz zapisany ✓"
RESEND = "Wyślij jeszcze raz"
SEARCHING_GAME = "Szukam gry…"
SETTINGS_SAVE_FAILED = "Nie mogę zapisać ustawień. Zmiana działa do zamknięcia Supportera."
FULLSCREEN_NOTICE = "Nie widzisz Supportera? W EU4 ustaw: Ustawienia → Grafika → Okno bez ramki."

# --- karta zgody
DO_IT = "Zrób to"          # = agent.loop.CARRYING_OUT (sprawdza test)
DONT = "Nie"
CONSENT_TITLE = "Mam to zrobić?"
CONSENT_SAY = "Powiedz: zrób to, albo: nie."
CONSENT_WAITING = "Czekam na Twoją decyzję."
CONSENT_WHY = "Dlaczego?"
DECLINED = "Dobrze, niczego nie zmieniam."
NOTHING_CHANGED = "Niczego nie zmieniłem."

# --- zwój
NEW_CONVERSATION = "Nowa rozmowa"
SETTINGS = "Ustawienia"
BACK = "‹ Wróć do rozmowy"
SETTINGS_TITLE = "Ustawienia"
EMPTY_CONVERSATION = "Przed czym stoisz? Zajrzę do gry i powiem, co wybrać i dlaczego."
INPUT_PLACEHOLDER = "Napisz pytanie, np. Kogo na rywala?"
INPUT_PLACEHOLDER_VOICE = "Napisz albo kliknij Zapytaj i mów"
EMPTY_CLICK_HINT = "Napisz pytanie tutaj albo kliknij przycisk nad polem."
QUEUE_FULL = "Mam już 5 pytań w kolejce. Poczekaj chwilę."
ADVISOR_NO_GAME = "Gra nie działa. Odpowiem ogólnie."
ADVISOR_NO_INPUT = "Nie mogę sam otwierać okien. Otwórz to, o co pytasz."
NEW_CONVERSATION_DONE = "Zacząłem nową rozmowę. Z poprzedniej zostaje to, co zapamiętałem."

# --- tura
QUEUED = "Czeka w kolejce"
QUEUE_REMOVE = "Usuń"
NOT_SENT = "Nie wysłane"
WORKING_IN_TURN = "Sprawdzam w Twojej grze:"
STOPPED_IN_TURN = "Zatrzymałem się na Twoją prośbę."
CHANGED = "Zmieniłem w grze: {n} {word} ›"
SOURCES = "Źródła:"
SEARCH_MORE = "Szukaj dalej w Google:"
SAVE_AS_BUTTON = "Zapisz jako przycisk"
BUTTON_NAME = "Nazwa przycisku"
SAVE_BUTTON = "Zapisz przycisk"
BUTTON_ADDED = "Dodałem przycisk: {label}"
BUTTONS_FULL = "Mam 8 przycisków. Usuń któryś w Ustawieniach ›"   # ≤ 300 px: dłuższy ucinał „›”
PASTE_NEW_KEY = "Wklej nowy klucz"

# --- karta naprawy
RECONNECT = "Połącz ponownie"
RETRY = "Spróbuj ponownie"

# --- karta klucza
KEY_TITLE = "Cześć, jestem Supporter. Potrzebuję klucza."
KEY_LINE = "Skopiuj klucz ze strony — wkleję go sam."
KEY_OPEN_PAGE = "Otwórz stronę z kluczem"
KEY_PAGE_URL = "https://console.anthropic.com/settings/keys"
KEY_PAGE_OPENED = "Na stronie utwórz klucz i kliknij Copy. Resztę zrobię sam."
KEY_PLACEHOLDER = "albo wklej tutaj (Ctrl+V)"
PASTE = "Wklej ze schowka"
LATER = "Później"
KEY_SAVED_START = "Klucz zapisany ✓. Napisz pytanie albo kliknij przycisk."
KEY_NO_CLIPBOARD = "W schowku nie ma klucza. Skopiuj go ze strony i kliknij jeszcze raz."
KEY_TRUNCATED = "To nie wygląda na cały klucz (ma {n} znaków). Skopiuj go jeszcze raz w całości."
KEY_UNKNOWN = "Nie rozpoznaję tego klucza. Skopiuj go jeszcze raz w całości."
KEY_COMMUNITY_ON_START = "To klucz do rad graczy — zapisałem go. Brakuje jeszcze głównego klucza ze strony."
KEY_STORE_FAILED = "Nie mogę zapisać klucza w Windows. Uruchom Supportera ponownie i spróbuj jeszcze raz."

# --- ustawienia
READ_ALOUD = "Czytaj odpowiedzi na głos"
STOP_KEY = "Zatrzymywanie: Ctrl+Shift+{key}"
STOP_KEY_DEAD = "Zatrzymywanie: Ctrl+Shift+{key} nie działa, zajął go inny program"
STOP_KEY_CHANGE = "Zmień"
STOP_KEY_PRESS = "Naciśnij literę dla nowego skrótu Ctrl+Shift+…"
STOP_KEY_BUSY = "Ctrl+Shift+{key} jest zajęty. Naciśnij inną literę."
STOP_KEY_SAVED = "Zatrzymywanie: Ctrl+Shift+{key} ✓"
SAVE_TALKS = "Zapisuj rozmowy na tym komputerze"
OPEN_TALKS = "Otwórz folder z rozmowami"
OWN_VIEW = "Zanim przeczytasz odpowiedź: co Ty byś zrobił?"
OWN_VIEW_FIELD = "Supporter tego nie zobaczy"
REVIEW_TITLE = "Czy któraś z tych rad okazała się zła?"
REVIEW_ROW = "„{question}” – {answer}{score}"
REVIEW_SCORE = " (dałeś {score})"
REVIEW_BAD = "Okazała się zła"
REVIEW_UNDO = "Zaznaczona jako zła ✓ Cofnij"
REVIEW_NOTE = "Co się stało?"
REVIEW_DONE = "Gotowe, spakuj"
KEY_DEAD = "Klucz {name} nie działa. Kliknij i wklej nowy."
KEY_DEAD_SHORT = "Klucz {name} nie działa"
KEY_STATE_DEAD = "nie działa, wklej nowy"
RATE_TITLE = "Oceń odpowiedź: 1 = szkodliwa, 5 = sam bym tak zrobił"
RATE_ONE = "Ocena {score} z 5"
RATED = "Twoja ocena: {score} z 5 ✓"
RATE_ANSWER = "Oceń odpowiedź"
NOTE_PLACEHOLDER = "Notatka: co było źle i co Ty byś zrobił?"
NOTE_RECORD = "Nagraj notatkę"
NOTE_SAVED = "Zapisane ✓"
NOTE_NOT_SAVED = "Nie mogę tego zapisać. Zwolnij miejsce na dysku i spróbuj jeszcze raz."
NOTE_LISTENING = "Mów notatkę. Nie wyślę jej Supporterowi."
TEST_TITLE = "Test: rozmowy i oceny zapisują się same."
TEST_INTRO = "Wersja testowa: zapisuję na tym komputerze rozmowy, oceny i odczyty z gry."
TEST_NOTE = "Uwaga do całego testu, np. okno znikło pod grą"
TEST_EXPORT = "Spakuj test do wysłania"
TEST_EXPORTED = "Plik z testem leży na pulpicie. Wyślij go sam."
TEST_UNRATED = " Odpowiedzi bez oceny: {n}."
BIGGER = "Większe okno"
FIT_WINDOW = "Dopasuj okno do odpowiedzi"
SMALLER = "Mniejsze okno"
EXPORT_TALKS = "Spakuj rozmowy do wysłania"
TALKS_EXPORTED = "Plik z rozmowami leży na pulpicie. Wyślij go sam."
NO_TALKS = "Nie ma jeszcze zapisanych rozmów. Najpierw o coś zapytaj."
TALKS_EXPORT_FAILED = "Nie mogę zapisać pliku na pulpicie. Otwórz folder z rozmowami."
KEYS_SAVED = "Klucze: zapisane ✓"
KEYS_NO_OPENAI = "Klucze: brakuje OpenAI"
PASTE_KEY = "Wklej"
KEY_CHECKING = "Sprawdzam klucz…"
KEY_REJECTED = "{name} odrzuca ten klucz, więc go nie zapisałem. Skopiuj go jeszcze raz w całości."
KEY_WORKS = " Działa ✓"
KEY_UNCHECKED = " Nie udało mi się go sprawdzić, okaże się przy pytaniu."
PASTE_KEY_TIP = "Wklei klucz {name} ze schowka"
WRONG_KEY = "W schowku jest klucz {found}, a nie {wanted}. Skopiuj właściwy i kliknij jeszcze raz."
OPENAI_KEY_WHERE = "Skąd wziąć klucz OpenAI? (otworzy stronę)"
OPENAI_KEY_SAVED = "Klucz OpenAI zapisany ✓. Głos działa od razu, rady graczy po ponownym uruchomieniu Supportera."
KEYS_MISSING = "Brak głównego klucza"
MAIN_KEY_SAVED = "Główny klucz: zapisany ✓"
MAIN_KEY_MISSING = "Główny klucz: brak — bez niego nie działam"
COMMUNITY_KEYS = "Rady graczy i głos (nieobowiązkowe):"
COMMUNITY_KEY_ROW = "{name}: {state}"
KEY_STATE_SAVED = "zapisany ✓"
KEY_STATE_NONE = "brak"
REMOVE = "Usuń"
REPLACE_KEY_ASK = "Masz już zapisany klucz {name}. Podmienić go na skopiowany? Starego nie da się przywrócić."
REPLACE_KEY = "Podmień klucz"
KEEP_KEY = "Zostaw stary"
KEY_KEPT = "Zostawiłem stary klucz."
REMOVE_KEY_FOREVER = "Usuń klucz na zawsze"
KEY_WHERE = "Skąd wziąć główny klucz? (otworzy stronę)"
MAIN_KEY_SAVED_MSG = "Główny klucz zapisany ✓."
COMMUNITY_KEY_SAVED = "Klucz {name} zapisany ✓. Rady graczy zadziałają po ponownym uruchomieniu Supportera."
KEY_REMOVED = "Usunąłem klucz {name}."
KEY_IN_QUESTION = "W pytaniu jest klucz — nie wysłałem go. Klucz wklej sam, bez innych słów."
SET_QUICK = "Przyciski w rozmowie: {n}"
QUICK_REMOVED = "Usunąłem: {label}"
QUICK_RESTORE = "Przywróć domyślne przyciski"
QUICK_RESTORED = "Przywróciłem {n} {word}."
QUICK_ALL_THERE = "Wszystkie domyślne już są."
QUICK_NO_ROOM = "Mam już 8 przycisków. Usuń któryś, żeby przywrócić domyślne."
SET_MEMORY = "Co pamiętam o tej kampanii"
MEMORY_EMPTY = "Jeszcze nic. Powiedz mi na przykład: zapamiętaj, że chcę unii z Litwą."
MEMORY_UNKNOWN = "Pokażę to, gdy zobaczę Twoją kampanię w EU4."
MEMORY_REMOVED = "Usunąłem: „{text}”"
SET_PLANS = "O czym Ci przypomnę"
HIDE_REMINDER = "Schowaj przypomnienie"

# --- zasobnik
TRAY_SHOW = "Pokaż Supportera"
TRAY_HIDE = "Ukryj Supportera"
TRAY_SETTINGS = "Ustawienia"
TRAY_QUIT = "Zamknij Supportera"

MONTHS = ("stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca", "sierpnia",
          "września", "października", "listopada", "grudnia")


def plural(n: int, one: str, few: str, many: str) -> str:
    """Polska odmiana: 1 rzecz, 2–4 rzeczy, 5+ rzeczy (12–14 → many)."""
    if n == 1:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def things(n: int) -> str:
    return plural(n, "rzecz", "rzeczy", "rzeczy")


def buttons_word(n: int) -> str:
    return plural(n, "przycisk", "przyciski", "przycisków")


def game_date_pl(game_date: str | None) -> str | None:
    """„1444.11.11” → „11 listopada 1444”; zły format → None."""
    if not game_date:
        return None
    parts = game_date.split(".")
    if len(parts) != 3:
        return None
    try:
        year, month, day = (int(p) for p in parts)
    except ValueError:
        return None
    if not 1 <= month <= 12:
        return None
    return f"{day} {MONTHS[month - 1]} {year}"


def with_dates(text: str) -> str:
    """„od 1447.9.1” → „od 1 września 1447”."""
    return re.sub(r"\b\d{4}\.\d{1,2}\.\d{1,2}\b", lambda found: game_date_pl(found[0]) or found[0], text)


def ago(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "przed chwilą"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} min temu"
    hours = minutes // 60
    return f"{hours} godz. temu"


def shorten(text: str, limit: int) -> str:
    """Skraca na granicy słowa, z „…” gdy ucięto."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    if " " in cut[limit // 2:]:
        cut = cut[: cut.rfind(" ")]
    return cut.rstrip(" ,.;:") + "…"


def button_label(text: str, limit: int = 28) -> str:
    """Wstępna nazwa przycisku z pytania: do 28 znaków na granicy słowa, bez „…”."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if " " in cut:
        cut = cut[: cut.rfind(" ")]
    return cut.rstrip(" ,.;:?!")
