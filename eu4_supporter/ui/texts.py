"""Wszystkie własne napisy UI w jednym miejscu (docs/ux-spec.md, p. 7).

Supporter mówi w 1. osobie rodzaju męskiego, do gracza „Ty/Twój” wielką literą. Teksty rdzenia
(``message_pl``) UI pokazuje bez zmian; tu są tylko napisy, które tworzy samo UI.
"""

from __future__ import annotations

APP_NAME = "EU4 Supporter"

# --- pasek główny
ASK = "Zapytaj Supportera"
ASK_HINT = "Ctrl+Shift+A"
EVENTS_LABEL = "Wydarzenia:"
EVENTS_YOU = "wybierasz Ty"
EVENTS_SUPPORTER = "wybiera Supporter"
SEAL_TIP = "Zmiany w grze"
STOP = "Zatrzymaj"
STOP_TIP = "Ctrl+Shift+X"
STOP_IN_TURN = "Zatrzymaj (Ctrl+Shift+X)"

# --- linia zmian
READY = "Gotowy. Napisz, co mam zrobić."
STARTING = "Uruchamiam się…"
CORE_FAILED = "Nie mogę się uruchomić. Zamknij Supportera i uruchom go ponownie."
WORKING = "Pracuję w Twojej grze…"
READING = "Czytam stan gry…"
THINKING = "Myślę…"
STOPPING = "Zatrzymuję się…"
STOPPED_CHANGES = "Zatrzymałem się. Zmiany w grze: {n} ›"
STOPPED_NOTHING = "Zatrzymałem się. Niczego nie zmieniłem."
ANSWER_READY = "Mam odpowiedź: {verdict} ›"
CONNECTED = "Połączyłem się z grą."
QUEUED_LINE = "Mam Twoje pytanie. Zajmę się nim zaraz po bieżącym zadaniu."
EVENT_ONE = "{title}: wybrałem „{option}” ›"
EVENT_MANY = "Wybrałem w {n} wydarzeniach ›"
EVENT_AWAY = "Gdy Cię nie było: wybrałem w {n} wydarzeniach ›"
EVENTS_ON = "Od następnego wydarzenia wybieram ja."
EVENTS_OFF = "Od teraz w wydarzeniach wybierasz Ty."
UNDO = "Cofnij"
LINK_OPENED = "Otworzyłem link w przeglądarce. Wróć do gry: Alt+Tab."
HOTKEY_TAKEN = "Skrót Ctrl+Shift+A zajął inny program. Klikaj Zapytaj Supportera."
STOP_HOTKEY_TAKEN = "Skrót Ctrl+Shift+X zajął inny program — zatrzymasz mnie tylko przyciskiem."
NO_KEY_LATER = "Bez klucza nie pomogę. Kliknij Zapytaj Supportera."
KEY_SAVED_RESEND = "Klucz zapisany ✓"
RESEND = "Wyślij jeszcze raz"
SEARCHING_GAME = "Szukam gry…"
SETTINGS_SAVE_FAILED = "Nie mogę zapisać ustawień. Zmiana działa do zamknięcia Supportera."
FULLSCREEN_NOTICE = "Nie widzisz Supportera? W EU4 ustaw: Ustawienia → Grafika → Okno bez ramki."

# --- zwój
NEW_CONVERSATION = "Nowa rozmowa"
SETTINGS = "Ustawienia"
HIDE = "Schowaj ▾"
HIDE_CARD = "Schowaj"
BACK = "‹ Wróć do rozmowy"
JOURNAL_TITLE = "Zmiany w grze"
SETTINGS_TITLE = "Ustawienia"
EMPTY_CONVERSATION = "O co chcesz zapytać? Mogę też sam coś ustawić w Twojej grze."
INPUT_PLACEHOLDER = "Napisz pytanie, np. Ustaw rywali"
EMPTY_CLICK_HINT = "Napisz pytanie tutaj albo kliknij przycisk nad polem."
QUEUE_FULL = "Mam już 5 pytań w kolejce. Poczekaj chwilę."
ADVISOR_NO_GAME = "Gra nie działa — mogę tylko doradzać."
ADVISOR_NO_INPUT = "Mogę tylko doradzać — gra nie pozwala mi klikać."
NEW_CONVERSATION_DONE = "Zacząłem nową rozmowę. Nie pamiętam już wcześniejszych pytań."

# --- tura
QUEUED = "Czeka w kolejce"
QUEUE_REMOVE = "Usuń"
NOT_SENT = "Nie wysłane"
WORKING_IN_TURN = "Pracuję w Twojej grze:"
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
SET_EVENTS = "Wydarzenia"
SET_MOUSE = "Mysz"
LOCK_MOUSE = "Blokuj mysz, gdy Supporter klika"
LOCK_MOUSE_STOP = "Zatrzymasz mnie wtedy klawiszami Ctrl+Shift+X."
SET_KEYS = "Klucze"
MAIN_KEY_SAVED = "Główny klucz: zapisany ✓"
MAIN_KEY_MISSING = "Główny klucz: brak — bez niego nie działam"
COMMUNITY_KEYS = "Rady graczy (nieobowiązkowe):"
COMMUNITY_KEY_ROW = "{name}: {state}"
KEY_STATE_SAVED = "zapisany ✓"
KEY_STATE_NONE = "brak"
REMOVE = "Usuń"
REMOVE_KEY_FOREVER = "Usuń klucz na zawsze"
KEY_FIELD_PLACEHOLDER = "Wklej klucz (Ctrl+V)"
KEY_WHERE = "Skąd wziąć główny klucz? (otworzy stronę)"
MAIN_KEY_SAVED_MSG = "Główny klucz zapisany ✓."
COMMUNITY_KEY_SAVED = "Klucz {name} zapisany ✓. Rady graczy zadziałają po ponownym uruchomieniu Supportera."
KEY_REMOVED = "Usunąłem klucz {name}."
KEY_IN_QUESTION = "W pytaniu jest klucz — nie wysłałem go. Klucz wklej sam, bez innych słów."
SET_QUICK = "Szybkie akcje"
QUICK_REMOVED = "Usunąłem: {label}"
QUICK_RESTORE = "Przywróć domyślne przyciski"
QUICK_RESTORED = "Przywróciłem {n} {word}."
QUICK_ALL_THERE = "Wszystkie domyślne już są."
QUICK_NO_ROOM = "Mam już 8 przycisków. Usuń któryś, żeby przywrócić domyślne."
QUICK_HOW = "Nowy przycisk: zadaj pytanie i kliknij pod nim Zapisz jako przycisk."

# --- dziennik
JOURNAL_NOTE = "Tych zmian nie cofnę. Widzisz tu wszystko, co zrobiłem w grze."
JOURNAL_EMPTY = "Jeszcze nic nie zmieniłem w Twojej grze."
JOURNAL_CHOSE = "Wybrałem: {option}"
JOURNAL_WHY = "Dlaczego: {reason}"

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
