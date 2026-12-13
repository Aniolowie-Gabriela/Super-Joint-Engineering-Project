# EU4 Supporter — specyfikacja UX v1 (ostateczna, do implementacji w PySide6)

Źródła: `docs/ux-spec.raw.md` (wersja „Luna”), decyzje właściciela z 10.12.2026 i zasady prosty-ux
(persona Pan Zbyszek). Gdy ten plik i `ux-spec.raw.md` się różnią, obowiązuje ten plik.

**Jedno zdanie.** Gracz klika złoty „Zapytaj Supportera” (albo Ctrl+Shift+A), pisze pytanie albo klika
szybką akcję, wraca do gry, a Supporter w tym czasie sam działa w jego kraju, pokazuje na żywo, co robi,
i odpowiada krótko, ze źródłami. Gracz nigdy na niego nie czeka.

**Gwiazda polarna.** Supporter ustawia cały kraj w ~60 s, a gracz w tym czasie gra (często w co-opie
z kolegą) i dalej rozmawia. Z tego wynikają twarde reguły:
1. Pole pytania nigdy nie jest zablokowane. Pytanie zadane w trakcie pracy trafia do kolejki (stan 6).
2. Supporter nie zabiera fokusu grze (p. 6) i nie pyta o zgodę: w v1 działa bez potwierdzeń.
3. Główny przycisk ma jedno znaczenie: „Zapytaj Supportera”. Zatrzymanie to osobny przycisk
   **i skrót Ctrl+Shift+X** — zatrzymać musi się dać także wtedy, gdy mysz jest zablokowana albo zajęta grą.
4. Każde miejsce do kliknięcia ma pole trafienia **co najmniej 28 px wysokości i 44 px szerokości**
   (linki 13–14 px dostają padding; tekst może być mniejszy niż pole trafienia). Gracz klika zmęczony,
   jedną ręką na mapie — mały link to chybiony klik w grę.
5. Każde okno, które Supporter pokazuje sam, da się schować jednym kliknięciem albo Esc. Nic nie wisi nad
   grą bez wyjścia.

Nazwy robocze dla programistów (nie pojawiają się na ekranie): **Wstęga** = pasek główny + linia zmian;
**Linia zmian** = górny rząd wstęgi; **Zwój** = panel rozmowy / dziennika / ustawień;
**Karta naprawy** = jedna linijka + jeden przycisk; **Karta klucza** = pierwsze uruchomienie.

## 1. Geometria (wspólna dla wszystkich stanów)

Współrzędne względem **obszaru klienta okna EU4** (L, T, R, B): `GetClientRect` + `ClientToScreen`
(piksele fizyczne), przeliczenie przez `devicePixelRatio` ekranu gry, Per-Monitor DPI v2 (domyślne
w Qt6). Okno gry szukamy po procesie `eu4.exe`; położenie śledzimy `SetWinEventHook
(EVENT_OBJECT_LOCATIONCHANGE)` + odpytywanie co 500 ms.

**Pas Supportera:** x ∈ [L+620, R−344], y ∈ [T+80, B−96]. Omija górny pasek gry, panele F1–F12 po lewej,
outliner z minimapą po prawej i dolny pasek wiadomości. **Szerokość S = 340 px**, wszystko wyrównane do
prawego dolnego rogu pasa. (Raw miał 320 px; „Zapytaj Supportera” i „wybiera Supporter” się nie mieszczą.)

| Element | Wzór | 1920×1080 | 1920×1200 |
|---|---|---|---|
| x wszystkich okien | R−344−S … R−344 | 1236–1576 | 1236–1576 |
| Pasek główny, 52 px | B−148 … B−96 | y 932–984 | y 1052–1104 |
| Linia zmian, 32 px | B−180 … B−148 | y 900–932 | y 1020–1052 |
| Zwój, dół | B−188 (stały, także gdy linia zmian zwinięta) | y ≤ 892 | y ≤ 1012 |
| Zwój, wysokość | treść, maks. min(560, B−188−(T+80)) | y 332–892 | y 452–1012 |
| Karta naprawy (zwój zamknięty) | S×72 nad linią zmian | y 820–892 | y 940–1012 |
| Karta klucza | S×224, dół na B−96 | y 760–984 | y 880–1104 |

- Od centralnego okna wydarzenia (kończy się ok. x≈1230) dzieli nas ~6 px. **Przed kodowaniem** mierzymy
  stałe (620/344/80/96, okno wydarzenia) na zrzutach przy 1920×1080 i 1920×1200; trzymamy je w jednym
  module `eu4_supporter/ui/geometry.py`.
- Gdy pas jest węższy niż S+20: S = szerokość pasa − 20, minimum 300 (tekst przełącznika może wtedy
  przejść na `…`). Okien gry węższych niż 1264 px nie obsługujemy.
- Gry nie ma: wstęga stoi w prawym dolnym rogu obszaru roboczego głównego monitora, 16 px od krawędzi,
  jako zwykłe okno (nie zawsze na wierzchu).

**Okna.** Każda powierzchnia (pasek główny, linia zmian, zwój, karta naprawy, karta klucza) to osobne okno:
`Qt.Tool | FramelessWindowHint | WindowStaysOnTopHint | WindowDoesNotAcceptFocus`, `WA_TranslucentBackground`,
`WA_ShowWithoutActivating`, natywnie `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW` (brak przycisku na pasku zadań).
Okno ma rozmiar treści, więc myszka poza oknami trafia do gry. Zwój zmienia wysokość skokowo z zakotwiczonym
dołem; animujemy tylko krycie.

**Widoczność.** Okna są widoczne tylko, gdy na pierwszym planie jest EU4 albo Supporter
(`EVENT_SYSTEM_FOREGROUND`). Minimalizacja EU4 chowa wszystko. Ikona w zasobniku jest zawsze.

**Pełny ekran = Supporter niewidoczny.** Okna nakładki nie pokażą się nad grą w trybie pełnoekranowym
(exclusive fullscreen). To najgorszy możliwy błąd dla Zbyszka: program „nie działa” i nic nie mówi. Przy starcie
UI czyta (tylko odczyt) `Dokumenty/Paradox Interactive/Europa Universalis IV/settings.txt`; gdy `fullScreen=yes`
i `borderless=no`, pokazuje raz na sesję powiadomienie z zasobnika (`QSystemTrayIcon.showMessage`, widać je
nad grą): „Nie widzisz Supportera? W EU4 ustaw: Ustawienia → Grafika → Okno bez ramki.” Brak pliku albo
inne klucze → nic. **Do sprawdzenia pierwszego dnia:** nazwy kluczy w `settings.txt` EU4 1.37.5.

## 2. Elementy stałe

**Pasek główny (340×52), od lewej:**
- **Pieczęć** 36×36 (x+8, y+8): okrąg, złote „S” (Georgia Bold 18 px), kolorowy pierścień 3 px stanu
  (p. 8). Plakietka 18×18 w prawym górnym rogu: liczba niewidzianych decyzji w wydarzeniach. Podpowiedź
  (tooltip): „Zmiany w grze”. Klik → zwój w widoku „Zmiany w grze”.
- **Główny przycisk** 164×40 (x+50, y+6), złoty: „Zapytaj Supportera” (14 px półgruby), pod spodem
  „Ctrl+Shift+A” (12 px, przygaszony). Gdy skrót się nie zarejestrował, drugiej linijki nie ma.
- **Przełącznik wydarzeń** 114×40 (x+220, y+6), tylko obrys, dwie linijki 13 px: „Wydarzenia:” i wartość
  „wybierasz Ty” albo „wybiera Supporter”. Napis opisuje stan, nie działanie, więc musi **wyglądać jak
  przełącznik**: z lewej suwak 22×12 (kółko z lewej, szare = „wybierasz Ty”; kółko z prawej, złote =
  „wybiera Supporter”), obrys złoty przy „wybiera Supporter”. Zbyszek ma zobaczyć „to się przestawia”,
  zanim kliknie.

**Linia zmian (340×32):** jedna linijka 14 px, lewy margines 10 px, tekst ucinany „…” (znak „›” zostaje).
Cała linia jest polem trafienia (32 px). W trakcie pracy z prawej przycisk **„Zatrzymaj”** 96×28
(czerwony obrys, tekst #F6EBD9 14 px półgruby; podpowiedź „Ctrl+Shift+X”). 22 px z poprzedniej wersji to
za mało na przycisk awaryjny. Klik w tekst linii → zwój: odpowiedź, jeśli linia mówi „Mam odpowiedź…”,
w innym razie „Zmiany w grze”. Linki w linii („Cofnij”) mają pole trafienia na całą wysokość, min. 64 px.

**Zwój (340 × treść), od góry:**
1. Nagłówek 36 px. W rozmowie: z lewej link „Nowa rozmowa”, z prawej „Ustawienia · Schowaj ▾”.
   W dzienniku i ustawieniach: z lewej „‹ Wróć do rozmowy”, pośrodku tytuł widoku (Georgia Bold 15 px),
   z prawej „Schowaj ▾”.
2. Przewijana treść (tury rozmowy, p. 3, stan 8).
3. **Pasek „Szybkie akcje”** (tylko w widoku rozmowy): przyciski z obrysem 32 px, 14 px, odstęp 6 px,
   zawijanie w tyle rzędów, ile trzeba (8 przycisków po 28 znaków nie mieści się w 2 rzędach, a ucinanie
   etykiet psuje ich sens); szerokość przycisku maks. S−16, wyjątkowo długa etykieta ucinana „…”
   z podpowiedzią. Klik wysyła polecenie od razu i daje wynik jak każde pytanie (dymek z etykietą).
4. Stopka 56 px: pole tekstowe 324×40, 15 px, podpowiedź „Napisz pytanie, np. Ustaw rywali”. Pod polem, tylko w trybie ograniczonym, linijka 13 px (p. 8). W zwoju nie ma drugiego złotego
   przycisku: wysyła Enter albo „Zapytaj Supportera” na pasku.

**Ikona w zasobniku:** menu „Ustawienia”, „Zamknij Supportera” (woła `AgentControl.shutdown()`).
Zasobnik to wyjście awaryjne dla zaawansowanych; **żadna czynność Zbyszka nie może wymagać zasobnika**
(Zbyszek nie wie, że on istnieje).

## 3. Stany

| # | Stan | Okna widoczne | Wyróżniony element | Fokus |
|---|---|---|---|---|
| 1 | Pierwsze uruchomienie (brak klucza) | karta klucza (albo wstęga po „Później”) | „Otwórz stronę z kluczem” | tak |
| 2 | Gra niegotowa (brak gry, menu, sterowanie wyłączone, Anvil blokuje, zła wersja) | wstęga + karta naprawy / linia | „Połącz ponownie” | nie |
| 3 | Spoczynek | wstęga (linia zmian zwija się po 60 s) | „Zapytaj Supportera” | nie |
| 4 | Pisanie | wstęga + zwój | „Zapytaj Supportera” | tak (pole) |
| 5 | Supporter działa | wstęga + zwój, jeśli otwarty | „Zapytaj Supportera” (+ mały „Zatrzymaj”) | nie |
| 6 | Pytanie w kolejce | jak 5 | jak 5 | nie |
| 7 | Zatrzymany | wstęga + zwój | „Zapytaj Supportera” | nie |
| 8 | Odpowiedź (rada, zmiany, źródła, wyszukiwanie Google) | wstęga + zwój | „Zapytaj Supportera” | nie |
| 9 | Wydarzenie rozstrzygnięte automatycznie | wstęga (linia + plakietka) | „Zapytaj Supportera” | nie |
| 10 | Wydarzenie, gdy wybiera gracz | wstęga | „Zapytaj Supportera” | nie |
| 11 | Przełączenie „Wydarzenia” | wstęga | „Zapytaj Supportera” | nie |
| 12 | Zmiany w grze (dziennik) | wstęga + zwój | „Zapytaj Supportera” | nie |
| 13 | Błąd pytania / połączenia / klucza | wstęga + karta naprawy albo karta w turze | jeden przycisk naprawy | nie |
| 14 | Ustawienia (wydarzenia, mysz, klucze, szybkie akcje) | wstęga + zwój | brak (każda zmiana zapisuje się od razu) | tak (tylko pole klucza) |
| 15 | Gra w tle (Alt+Tab) | nic (zasobnik) | — | — |

Stan 6 z raw spec („Czeka na Twoją decyzję”) **nie istnieje**: w v1 Supporter działa bez pytania. Stan 16
(chowanie przed dużymi oknami gry) przeniesiony do „Później”: kontrakt nie zgłasza okien gry.

Zasada wspólna: na ekranie zawsze jest jeden wyróżniony (złoty) przycisk. Gdy widać kartę naprawy albo kartę
klucza, „Zapytaj Supportera” przechodzi w obrys, ale dalej działa.

### Stan 1. Pierwsze uruchomienie (brak klucza)
- **Kiedy:** `StatusChanged(code="no_key")`. UI nie zgaduje sam (rdzeń uznaje też logowanie `ant auth login`).
- **Okno:** karta klucza 340×224 (p. 1), okno aktywujące, fokus w polu. Bez gry: prawy dolny róg monitora.
- **Dlaczego tak:** Zbyszek nie ma klucza w schowku, gdy pierwszy raz widzi kartę. Złoty „Wklej ze schowka”
  jako pierwszy krok jest kłamstwem (klik → błąd). Pierwszy krok to zdobycie klucza, wklejenie robi program.
- **Elementy i napisy** (bez słów „Claude”, „Anthropic”, „API” na karcie — nazwa strony widać w przeglądarce):
  - tytuł „Cześć, jestem Supporter. Potrzebuję klucza.” (Georgia Bold 16 px);
  - linijka „Skopiuj klucz ze strony — wkleję go sam.” (14 px);
  - złoty przycisk na całą szerokość 40 px: **„Otwórz stronę z kluczem”** →
    `https://console.anthropic.com/settings/keys` w domyślnej przeglądarce; potem linia stanu:
    „Na stronie utwórz klucz i kliknij Copy. Resztę zrobię sam.”;
  - pole klucza 324×36, maskowane (kropki), podpowiedź „albo wklej tutaj (Ctrl+V)”;
  - rząd 32 px: przycisk z obrysem „Wklej ze schowka” (160×32, zapasowy) i z prawej link **„Później”**;
  - linia stanu 13 px (tylko gdy jest co powiedzieć).
- **„Później”** (wyjście bez zasobnika, reguła 5): karta znika, zostaje wstęga z czerwoną pieczęcią i linią
  „Bez klucza nie pomogę. Kliknij Zapytaj Supportera.” Klik w „Zapytaj Supportera” albo
  Ctrl+Shift+A otwiera z powrotem kartę klucza (nie zwój). Gracz w co-opie nie jest zakładnikiem karty.
- **Wklejanie (lekcja z terminala: klucz dwa razy rozpadł się na linijki):** każde wejście (przycisk, Ctrl+V,
  zmiana schowka) przechodzi przez `clean_key()`: usuwa **wszystkie** białe znaki i znaki niewidoczne
  (`\s`, `​-‍`, `﻿`, ` `) oraz cudzysłowy/backticki na brzegach. Potem walidacja
  (`credentials.looks_like_api_key`), zapis przez `AgentControl.save_api_key(key)`, wyczyszczenie pola
  i zmiennych z kluczem.
- **Bez klikania:** przy pokazaniu karty UI raz sprawdza schowek, a dopóki karta jest widoczna, słucha
  `QClipboard.dataChanged` — gdy w schowku jest tekst, który po `clean_key()` zaczyna się od `sk-ant-`, zapis
  rusza sam. Zwykła droga Zbyszka: „Otwórz stronę z kluczem” → Copy na stronie → wraca → gotowe (1 klik
  u nas). Schowek czytamy tylko przy widocznej karcie klucza (albo polu klucza w ustawieniach) i nigdy
  nie logujemy jego treści.
- **Komunikaty:**
  - sukces: „Klucz zapisany ✓. Napisz pytanie albo kliknij przycisk.” — karta od razu zamienia się
    w otwarty zwój (pusta rozmowa, szybkie akcje, fokus w polu). Zbyszek ląduje tam, gdzie jest następny
    krok, zamiast szukać „Zapytaj Supportera”. Długości klucza przy sukcesie nie pokazujemy (szum).
  - pusty schowek / inny tekst: „W schowku nie ma klucza. Skopiuj go ze strony i kliknij jeszcze raz.”;
  - za krótki / zły początek: „To nie wygląda na cały klucz (ma 37 znaków). Skopiuj go jeszcze raz w całości.”
    (długość tylko tu: mówi, że klucz się uciął — lekcja z terminala);
  - klucz rad graczy (OpenAI/Gemini) wklejony tutaj: zapisz go jak w stanie 14 i powiedz „To klucz do rad
    graczy — zapisałem go. Brakuje jeszcze głównego klucza ze strony.” (program decyduje, nie strofuje).
- **Klucz nigdy nie pojawia się na ekranie** (pole maskowane, bez menu kontekstowego, kopiowanie
  zablokowane), w logu ani w schowku (UI nie zapisuje do schowka). Do logu idzie tylko „klucz zapisany,
  długość N”.
- Karta nie ma krzyżyka; wyjściem jest „Później” (wyżej), Esc działa tak samo.
- Czy klucz działa, wyjdzie przy pierwszym pytaniu (kontrakt nie ma sprawdzania); zły klucz → stan 13.

### Stan 2. Gra niegotowa
`StatusChanged` z kodem gry. Tekst bierzemy z `message_pl` rdzenia (z gry, `game/bridge.py`); UI go nie
przerabia. Pieczęć i miejsce zależą od kodu:

| Kod | Gdzie | Pieczęć | Tekst (z rdzenia) | Przycisk |
|---|---|---|---|---|
| `no_game` | karta naprawy | szara | „Uruchom EU4 przez Anvil, a potem kliknij Połącz ponownie.” / „Gra nie odpowiada. Poczekaj chwilę i kliknij Połącz ponownie.” | „Połącz ponownie” |
| `menu` | linia zmian, bez karty | szara | „Wczytaj kampanię w EU4.” | — |
| `no_input` | karta naprawy (pierwszy raz w sesji), potem linia zmian | bursztyn | „Włącz w panelu Anvil (Ctrl+Shift+F12) opcję … i uruchom grę ponownie.” | „Połącz ponownie” |
| `suspended` | karta naprawy | bursztyn | „W ironmanie i grze wieloosobowej Anvil blokuje Supportera; …” | „Połącz ponownie” |
| `unsupported` | karta naprawy | bursztyn | `message_pl` rdzenia | — |

- „Połącz ponownie” → `AgentControl.retry_connection()`; tekst karty na ≥ 600 ms „Szukam gry…”. Rdzeń i tak
  sprawdza grę co 3 s, przycisk jest zapasowy.
- Po powrocie do `ready`: linia zmian „Połączyłem się z grą.” (3 s), wstęga przeskakuje na miejsce w grze.
- Karta `no_input` znika po pierwszym pytaniu albo po 15 s; linia zmian zostaje z tym samym tekstem.
- Pytać można zawsze. Pod polem linijka: `no_game`/`menu` → „Gra nie działa — mogę tylko doradzać.”;
  `no_input`/`suspended` → „Mogę tylko doradzać — gra nie pozwala mi klikać.”
- **Każda karta naprawy ma z prawej górnej strony link „Schowaj”** (pole trafienia 64×28; Esc działa tak
  samo, gdy Supporter ma fokus). Schowana karta zamienia się w linię zmian z tym samym tekstem i ` ›`
  (klik → karta wraca); nie pojawia się sama ponownie dla tego samego kodu w tej sesji. Powód: co-op to gra
  wieloosobowa, więc `suspended` będzie u gracza z co-opu stanem *zwykłym*, a karta 340×72 na stałe nad mapą
  to kara za granie.
- **UI nie zmienia ustawień Tongs ani Anvila** (decyzja właściciela) — tylko tekst instrukcji.

### Stan 3. Spoczynek
- Wstęga: pasek główny + linia zmian.
- Linia zmian: przy świeżej sesji „Gotowy. Napisz, co mam zrobić.”; później „Otworzyłem prowincję
  Kraków · 2 min temu ›” (ostatni `JournalEntry.text_pl`, czas względny odświeżany co 30 s).
- Zwija się (zanik 120 ms) po 60 s bez zmian. **Nie zwija się**, gdy pokazuje błąd, tryb doradcy,
  niewidziane decyzje albo „Mam odpowiedź…”. Wraca przy każdej nowej zmianie i po najechaniu na pasek (+3 s).
- Klik „Zapytaj Supportera” / Ctrl+Shift+A → stan 4. Klik w pieczęć / linię → stan 12. Przełącznik → stan 11.
- Bez prawego kliku, dwukliku i przeciągania.

### Stan 4. Pisanie
- Zwój otwiera się (krycie 0→1, 140 ms), fokus od razu w polu.
- Pusta rozmowa: linijka „O co chcesz zapytać? Mogę też sam coś ustawić w Twojej grze.” i pasek szybkich akcji.
- Enter albo „Zapytaj Supportera” (z tekstem w polu) wysyła. Pusty tekst: przycisk ustawia kursor **i**
  pokazuje pod polem na 3 s „Napisz pytanie tutaj albo kliknij przycisk nad polem.” (obrys pola mignie
  złotem). Klik bez żadnego widocznego skutku Zbyszek powtarza, aż się zdenerwuje.
- Klik w szybką akcję wysyła ją od razu (2 kliknięcia od gry), dymek gracza pokazuje etykietę
  („Ustaw kraj”), a rdzeń dostaje pełne polecenie.
- Po wysłaniu fokus natychmiast wraca do EU4; zwój zostaje otwarty bez fokusu.
- Esc, „Schowaj ▾” albo Ctrl+Shift+A zwijają zwój i oddają fokus grze. Niewysłany tekst zostaje w polu.
- Shift+Enter = nowa linijka (pole rośnie do 3 linijek, potem przewija).

### Stan 5. Supporter działa
- Pieczęć pulsuje niebiesko (1,2 s). Główny przycisk zostaje złotym „Zapytaj Supportera”.
- Linia zmian (nie zwija się): w ciągu 500 ms od `TurnStarted` „Czytam stan gry…”; potem ostatni
  `Progress.text_pl` (np. „Sprawdzam skarbiec…”, „Szukam na wiki i forum…”); po 2 s bez nowego zdarzenia
  „Myślę…”. Po `ActionDone` błysk (600 ms) i tekst wpisu. Z prawej „Zatrzymaj”.
- Zwój (jeśli otwarty), w turze pod dymkiem pytania (tło #2B241C):
  - „Pracuję w Twojej grze:” i lista wierszy: `✓ <ActionDone.entry.text_pl>` (przygaszone),
    `… <ostatni Progress>` (jasny, zastępowany kolejnym);
  - odpowiedź płynie w miejscu (`AnswerDelta`, odświeżanie co 100 ms).
- **Zatrzymaj** (przycisk w linii zmian, przycisk „Zatrzymaj (Ctrl+Shift+X)” 32 px w karcie tury albo skrót
  **Ctrl+Shift+X**) → `AgentControl.stop()`; linia „Zatrzymuję się…” do `TurnStopped`, potem stan 7.
  Ctrl+Shift+A **nie** zatrzymuje (otwiera pole, bo gracz chce dopisać). Skrót Ctrl+Shift+X to jedyna droga
  do zatrzymania, gdy Supporter trzyma mysz (blokada myszy, p. 14) — bez niego gracz patrzy bezradnie, jak
  bot klika nie to, co trzeba.
- Gracz gra dalej; zwinięty zwój nie otwiera się sam.

### Stan 6. Pytanie w kolejce
Rdzeń przyjmuje jedno zadanie naraz (`BUSY_TEXT` przy drugim). Kolejkę trzyma więc UI:
- Wysłanie, gdy trwa tura: dymek gracza z dopiskiem 13 px „Czeka w kolejce · Usuń”. Bez numeru miejsca
  (kolejność widać po dymkach, a numer, który się zmienia, to szum). Pole od razu puste i gotowe. Linia zmian 4 s: „Mam Twoje pytanie. Zajmę się nim zaraz po bieżącym zadaniu.”
- Maks. 5 w kolejce. Szóste: pole zostaje z tekstem, linijka pod polem „Mam już 5 pytań w kolejce. Poczekaj
  chwilę.”
- Po końcu tury (`TurnFinished/Failed/Stopped`) UI wysyła następne pytanie po pierwszym `StatusChanged` z
  kodem ≠ `working` albo po 800 ms (co pierwsze).
- Gdy mimo to przyjdzie `StatusChanged("working", BUSY_TEXT)` dla pytania bez `TurnStarted`, UI wkłada je
  z powrotem na początek kolejki i ponawia przy następnym końcu tury (maks. co 1 s). `BUSY_TEXT` nigdy nie
  pojawia się na ekranie — gracz widzi „Czeka w kolejce”.
- „Zatrzymaj” zatrzymuje bieżące zadanie **i** opróżnia kolejkę; zdjęte pytania dostają dopisek
  „Nie wysłane · Wyślij jeszcze raz” (klik = wysłanie, ewentualnie znów do kolejki).
- Ponowne wysłanie pytania nazywa się **wszędzie** „Wyślij jeszcze raz” (zatrzymane, zdjęte z kolejki,
  nieudane). „Spróbuj ponownie” = tylko połączenie z usługą (karta naprawy), „Połącz ponownie” = tylko gra.
- Decyzje w wydarzeniach (stan 9) nie blokują pytań.

### Stan 7. Zatrzymany
- Pieczęć złota. Linia zmian: „Zatrzymałem się. Zmiany w grze: 2 ›” (gdy 0: „Zatrzymałem się. Niczego nie
  zmieniłem.”). Nie zwija się, dopóki gracz w nią nie kliknie albo nie zada pytania.
- Zwój: lista kroków zostaje, na końcu „Zatrzymałem się na Twoją prośbę.”
- Pytanie zostaje w historii; ponowienie: „Wyślij jeszcze raz” (link 13 px pod dymkiem).

### Stan 8. Odpowiedź
Karta odpowiedzi w turze, od góry:
1. „Zmieniłem w grze: 3 rzeczy ›” (zwinięte; z `TurnFinished.actions`; odmiana: 1 rzecz, 2–4 rzeczy,
   5+ rzeczy). Klik rozwija wiersze `✓ text_pl`. Gdy 0 — linii nie ma.
2. Odpowiedź z `answer_markdown` (`QTextBrowser.setMarkdown`). Pierwszy akapit = werdykt: 16 px półgruby,
   złoty. Reszta 15 px / interlinia 22.
3. **Źródła** (z `TurnFinished.sources`): „Źródła:” i maks. 5 wierszy po 28 px: „Poland guide 1.37 ·
   reddit.com ↗” (tytuł ucięty do 40 znaków + domena bez `www.`). Klik otwiera stronę w domyślnej
   przeglądarce (`QDesktopServices.openUrl`, tylko `http`/`https`); linia zmian: „Otworzyłem link
   w przeglądarce. Wróć do gry: Alt+Tab.” Brak źródeł → brak sekcji.
4. **Wyszukiwanie Google** (wymóg warunków Google, p. 9 raw spec): gdy odpowiedź korzystała z rad graczy
   z wyszukiwarką Google, pod źródłami rząd z naszym podpisem 13 px „Szukaj dalej w Google:” i widżetem
   `searchEntryPoint.renderedContent` **bez zmian** (patrz p. 5). Podpis mówi, co da klik („Sugestie
   Google” nic Zbyszkowi nie mówi); widżetu nie ruszamy. Brak widżetu → rząd ukryty.
5. Pod dymkiem gracza **tylko w ostatniej zakończonej turze** (nie pod każdym z 50 pytań — to byłby las
   linków) link 13 px **„Zapisz jako przycisk”** → w miejscu linku pole „Nazwa przycisku” (wstępnie pytanie
   skrócone do 28 znaków na granicy słowa, zaznaczone, fokus w polu) + przycisk z obrysem „Zapisz przycisk”;
   Enter też zapisuje, Esc anuluje. Wynik: „Dodałem przycisk: Przygotuj wojnę · Cofnij” (8 s). Cofnij =
   usunięcie. **Pełna lista (8):** `QuickActions.add` po cichu wyrzuca najstarszy przycisk (np. „Ustaw kraj”)
   — UI do tego nie dopuszcza: przy 8 przyciskach klik w link pokazuje „Mam 8 przycisków. Usuń któryś
   w Ustawieniach ›” (klik → ustawienia, sekcja szybkich akcji) i niczego nie zapisuje.
- Zwój zamknięty: linia zmian „Mam odpowiedź: <werdykt ≤ 60 znaków> ›”; klik otwiera zwój na tej odpowiedzi
  (bez fokusu). Zwój sam się nie otwiera i sam się nie chowa.
- Kolejne pytania trafiają do tej samej rozmowy; starsze tury wyżej. Maks. 50 tur w widoku (starsze usuwane).
- **„Nowa rozmowa”** → `AgentControl.new_conversation()`, kolejka zdjęta jak przy „Zatrzymaj”. Stare tury
  zostają na ekranie przygaszone, pod nimi separator i linijka: „Zacząłem nową rozmowę. Nie pamiętam już
  wcześniejszych pytań.” Bez potwierdzenia: na ekranie nic nie ginie, a zmiany w grze zostają w dzienniku.

### Stan 9. Wydarzenie rozstrzygnięte automatycznie („Wydarzenia: wybiera Supporter”)
- Decyduje rdzeń (Haiku); UI dostaje `EventDecided`. Nic nie wyskakuje, nic nie zabiera fokusu.
- Linia zmian: błysk 600 ms i „<event_title>: wybrałem „<option_text>” ›” (ucinane „…”); plakietka +1.
  Powód (`reason_pl`) widać w dzienniku i w podpowiedzi linii.
- 2+ decyzje w 10 s: „Wybrałem w 3 wydarzeniach ›”.
- Bez błysku, gdy Windows ma wyłączone animacje (`SPI_GETCLIENTAREAANIMATION`).
- Po powrocie z Alt+Tab, jeśli w tle były decyzje: „Gdy Cię nie było: wybrałem w 2 wydarzeniach ›”.
- `EventDecisionFailed`: pieczęć bursztynowa (do następnej decyzji albo pytania), linia „<event_title>:
  <message_pl>” (np. „Nie udało się wybrać opcji. Zdecyduj sam w grze.”). **Bez automatycznych ponowień**
  i bez przycisku — wydarzenie zostaje nietknięte dla gracza.

### Stan 10. Wydarzenie, gdy wybiera gracz („Wydarzenia: wybierasz Ty”)
- Supporter nie dotyka okna wydarzenia. UI nic nie pokazuje (kontrakt nie zgłasza otwartych wydarzeń).
- Gracz, który chce rady, klika szybką akcję „Co byś wybrał?” — Supporter czyta wydarzenie i odpowiada,
  nie wybierając (stan 8).

### Stan 11. Przełączenie „Wydarzenia”
- Klik w przełącznik (wstęga, ustawienia albo wpis wydarzenia w dzienniku — ten sam wygląd i napis) zmienia
  wartość od razu: `AgentControl.set_auto_events(bool)`. Rdzeń pamięta ją między uruchomieniami
  (`Settings.auto_events`, domyślnie wyłączone).
- Linia zmian 8 s: „Od następnego wydarzenia wybieram ja. · Cofnij” albo „Od teraz
  w wydarzeniach wybierasz Ty. · Cofnij”. Cofnij przywraca poprzednią wartość i pokazuje odwrotny tekst.

### Stan 12. Zmiany w grze (dziennik)
- Zwój w widoku „Zmiany w grze”. Wejścia: pieczęć, linia zmian, „Zmieniłem w grze: N rzeczy ›”.
- Pod nagłówkiem przygaszona linijka: „Tych zmian nie cofnę. Widzisz tu wszystko, co zrobiłem w grze.”
- Wpis = jedna linijka: data w grze 13 px przygaszona · `text_pl` 14 px, np. „11 listopada 1444 ·
  Otworzyłem prowincję Kraków”. Data z `game_date` („1444.11.11” → „11 listopada 1444”); brak → godzina
  „14:32”.
- Wpis wydarzenia (`EventDecided`) rozwija się kliknięciem: „Wybrałem: <option_text>”, „Dlaczego:
  <reason_pl>” (maks. 2 linijki), na dole przełącznik „Wydarzenia:”.
- Najnowsze na górze, maks. 200 wpisów w pamięci (trwały zapis robi rdzeń w `dziennik.jsonl`).
  Pusty: „Jeszcze nic nie zmieniłem w Twojej grze.” Otwarcie widoku zeruje plakietkę.
- **Bez „Cofnij”** (decyzja właściciela).

### Stan 13. Błąd pytania / połączenia / klucza
- **Błąd tury (`TurnFailed`):** w karcie tury czerwony pasek 3 px z lewej, `message_pl` (jedna linijka, kolor
  tekstu głównego) i przycisk z obrysem „Wyślij jeszcze raz” (wysyła to samo pytanie; zajęty → kolejka).
  Pieczęć czerwona do następnego pytania. Zwój zamknięty → linia zmian pokazuje `message_pl ›`.
- Gdy `message_pl` dotyczy klucza (zawiera „klucz”, np. „Klucz Claude nie działa. Wklej nowy klucz.”) —
  zamiast „Wyślij jeszcze raz” przycisk „Wklej nowy klucz” → ustawienia, sekcja kluczy, fokus w polu.
  Po zapisaniu nowego klucza linia: „Klucz zapisany ✓ · Wyślij jeszcze raz” (pytanie nie ginie).
- **Błąd stanu (`StatusChanged` `offline` / `api_error`):** karta naprawy (S×72, czerwony pasek, jedna
  linijka `message_pl`, złoty przycisk „Spróbuj ponownie” → `retry_connection()`, link „Schowaj” jak
  w stanie 2); główny przycisk w obrysie.
- **Bez automatycznych ponowień.** Pytanie nigdy nie ginie: zostaje w turze z „Wyślij jeszcze raz”.
- Szczegóły (`detail`, wyjątki) tylko do logu `data_dir()/logi`; na ekran nigdy.

### Stan 14. Ustawienia
Widok zwoju „Ustawienia” (jedna przewijana kolumna, bez zakładek, bez „Zapisz” — każda zmiana działa od razu
i pokazuje wynik obok). Wejścia: „Ustawienia” w nagłówku zwoju, zasobnik → „Ustawienia”.
1. **Wydarzenia** — przełącznik jak na wstędze („Wydarzenia: wybierasz Ty / wybiera Supporter”).
2. **Mysz** — pole wyboru „Blokuj mysz, gdy Supporter klika” (domyślnie włączone, zapis w
   `data_dir()/ui.json`, klucz `"mouse_lock"` — ten sam, który czyta `game/input_guard.py` przy każdym
   przejęciu myszy). Pod spodem przygaszone, jedna linijka: „Zatrzymasz mnie wtedy klawiszami Ctrl+Shift+X.”
   (Rdzeń spełnia wymóg z p. 10: blokada nie łapie klawiatury, Esc oddaje mysz.)
3. **Klucze** — **jedno** pole i **jeden** przycisk dla wszystkich kluczy, program sam rozpoznaje, czyj to
   klucz. Trzy wiersze „pole + Wklej ze schowka” (Claude, OpenAI, Gemini) to trzy decyzje, których Zbyszek
   nie umie podjąć („który to mój?”).
   - Stan, po jednej linijce 14 px:
     „Główny klucz: zapisany ✓” / „Główny klucz: brak — bez niego nie działam” (czerwony pasek z lewej);
     „Rady graczy (nieobowiązkowe):”, pod nim po wierszu na klucz: „OpenAI: zapisany ✓” / „Gemini: brak”,
     z linkiem „Usuń” 13 px przy każdym zapisanym (pole trafienia 44×28).
   - Pole maskowane 200×32 z podpowiedzią „Wklej klucz (Ctrl+V)” + przycisk z obrysem
     „Wklej ze schowka” 116×32. Pod spodem link „Skąd wziąć główny klucz? (otworzy stronę)” →
     `https://console.anthropic.com/settings/keys`.
   - Rozpoznawanie po `clean_key()`: `sk-ant-…` → główny (`credentials.looks_like_api_key`,
     `AgentControl.save_api_key`); inne `sk-…` → OpenAI; pozostałe, które przechodzą
     `community.credentials.looks_like_key("gemini", …)` i mają ≥ 30 znaków → Gemini (zapis
     `community.credentials.save_key`, obecność przez `load_key(...) is not None` — wartość od razu
     zapominana; usunięcie `delete_key`). Nazwy „OpenAI” i „Gemini” są na ekranie tylko w linijce stanu.
   - Wyniki: „Główny klucz zapisany ✓.” / „Klucz OpenAI zapisany ✓. Rady graczy zadziałają po ponownym
     uruchomieniu Supportera.”
   - „Usuń” klucza jest nieodwracalne (cofnięcie wymagałoby trzymania klucza w pamięci UI — nie wolno), więc
     to jedyne potwierdzenie w UI, w miejscu i nazwane skutkiem: po kliknięciu link zamienia się na
     „Usuń klucz na zawsze” (czerwony, 5 s, potem wraca), drugi klik usuwa. Wynik: „Usunąłem klucz OpenAI.”
   - Błędy przy polu: „Nie rozpoznaję tego klucza. Skopiuj go jeszcze raz w całości.”; ucięty główny: jak
     w stanie 1 (z liczbą znaków). Przy błędzie pole się czyści (to sekret; wyjątek od zasady „nie kasuj
     wpisanego”).
   - Ta sama ścieżka wklejania co w stanie 1 (`clean_key`, bez wyświetlania, bez kopiowania, bez menu
     kontekstowego); schowek nasłuchiwany tylko, gdy pole ma fokus.
4. **Szybkie akcje** — lista: etykieta 14 px + link „Usuń” z prawej. Po usunięciu w miejscu wiersza:
   „Usunąłem: Ustaw kraj · Cofnij” (8 s, `QuickActions.restore(action, index)`). Pod listą link „Przywróć
   domyślne przyciski” (dodaje brakujące domyślne; wynik „Przywróciłem 2 przyciski.” albo „Wszystkie
   domyślne już są.”) i linijka „Nowy przycisk: zadaj pytanie i kliknij pod nim Zapisz jako przycisk.”

**Domyślne szybkie akcje** (UI dosiewa je raz, gdy pliku `szybkie-akcje.json` jeszcze nie ma; kolejność):
- „Ustaw kraj” — „Ustaw mój kraj na start gry: alerty, rywale, doradcy, Sejm, stany, budżet i generałowie.
  Działaj sam, bez pytania. Na koniec napisz krótko, co ustawiłeś i dlaczego, najwyżej 6 punktów.”
- „Co teraz?” — polecenie z `quick_actions.DEFAULT_ACTIONS`.
- „Co byś wybrał?” — „W grze jest otwarte wydarzenie. Przeczytaj je i napisz krótko, którą opcję byś wybrał
  i dlaczego. Nie wybieraj jej sam.”

### Stan 15. Gra w tle
Gdy na pierwszym planie nie jest EU4 ani Supporter: wszystkie okna ukryte, skróty wyrejestrowane. Praca,
kolejka i wydarzenia trwają. Po powrocie wszystko wraca w tym samym stanie (+ „Gdy Cię nie było…”).

## 4. Teksty linii zmian według `StatusChanged`

| `code` | Co pokazuje UI | Pieczęć |
|---|---|---|
| `ready` | „Gotowy. Napisz, co mam zrobić.” (`texts.READY`, ten sam tekst co `READY_TEXT` rdzenia) | złota |
| `working` | ostatni `Progress`; bez niego „Pracuję w Twojej grze…” (= `WORKING_TEXT`); `BUSY_TEXT` → stan 6 | niebieska, puls |
| `no_key` | stan 1 | czerwona |
| `no_game`, `menu`, `no_input`, `suspended`, `unsupported` | `message_pl` rdzenia, stan 2 | szara / bursztyn |
| `offline`, `api_error` | `message_pl` rdzenia, stan 13 | czerwona |
| nieznany | `message_pl` rdzenia | bez zmiany |

Priorytet linii zmian (wyższy wygrywa): błąd → „Zatrzymuję się…” → postęp pracy → „Mam odpowiedź” →
decyzje w wydarzeniach → potwierdzenia (Cofnij, 8 s) → stan gry → ostatnia zmiana („Otworzyłem … · 2 min temu ›”).

## 5. Integracja z rdzeniem (kontrakt)

- UI tworzy `SupporterRuntime(sink)` i woła wyłącznie metody `AgentControl`: `ask`, `stop`,
  `new_conversation`, `set_auto_events`, `save_api_key`, `retry_connection`, `shutdown`.
- `sink` jest wołany z wątku rdzenia. Implementacja: `QObject` z sygnałem `event_received = Signal(object)`
  połączonym `Qt.QueuedConnection`; `sink(e)` robi tylko `emit`. Żaden widżet nie jest dotykany poza wątkiem GUI.
- Wiązanie tury: `TurnStarted(turn_id, question)` łączy `turn_id` z najstarszym wysłanym dymkiem o tym samym
  tekście; zdarzenia z nieznanym `turn_id` tworzą nową turę (np. pytanie z poprzedniej sesji UI).
- **Sugestie Google:** `MainWindow.show_search_suggestions(turn_id: int, html: list[str])` — bezpieczne
  z dowolnego wątku (przez sygnał), deduplikuje, puste → ukrywa rząd. Po `TurnFinished` UI sam woła
  `getattr(control, "search_suggestions", None)` (dziś `SupporterRuntime.search_suggestions(turn_id)`), jeśli
  istnieje. Render: `QWebEngineView` z wyłączonym JavaScriptem, wysokość = treść (maks. 140 px), każda
  nawigacja przechwycona (`acceptNavigationRequest`) i otwierana w domyślnej przeglądarce; gdy QtWebEngine
  niedostępny — `QTextBrowser`, linki przez `anchorClicked` → przeglądarka (tylko http/https). Treści i stylu
  nie przerabiamy.
- Ustawienia UI: `data_dir()/ui.json` (`{"mouse_lock": true}`; ten plik czyta też `game/input_guard.py`),
  zapis atomowy (tmp + replace) z zachowaniem innych kluczy, zepsuty plik → wartości domyślne. Stary klucz
  `"lock_mouse"` (pierwsza wersja UI) jest czytany i przy zapisie zamieniany.
- Wejście: `python -m eu4_supporter` (`eu4_supporter/__main__.py`): `setup_logging()`, `QApplication`,
  runtime, okna, `app.aboutToQuit` → `runtime.shutdown()`. Druga kopia programu: tylko pokazuje istniejącą
  (`QLocalServer` z nazwą „EU4Supporter”).

## 6. Skróty klawiszowe i fokus

**Skrót globalny Ctrl+Shift+A** — `RegisterHotKey` przez `ctypes`, rejestrowany tylko gdy na pierwszym planie
jest EU4 albo Supporter, wyrejestrowany w pozostałych przypadkach. Nieudana rejestracja (zajęty): brak
podpisu na przycisku i jednorazowa linia zmian „Skrót Ctrl+Shift+A zajął inny program. Klikaj Zapytaj
Supportera.” Program działa dalej. Inne systemy niż Windows: brak skrótu, bez błędu.

Działanie: zwój zamknięty (także gdy Supporter pracuje) → otwiera zwój z kursorem w polu; zwój otwarty →
zwija go i oddaje fokus grze. Skrót nigdy nie zatrzymuje pracy.

**Skrót globalny Ctrl+Shift+X = Zatrzymaj** — ta sama mechanika `RegisterHotKey`, ale zarejestrowany tylko
w stanach 5–6 (Supporter pracuje) i tylko przy EU4/Supporterze na pierwszym planie; poza pracą wyrejestrowany,
więc niczego w grze nie zabiera. Działa bez myszy i bez fokusu — to wyjście awaryjne, gdy bot klika źle albo
trzyma mysz. Zajęty: przycisk w karcie tury traci dopisek „(Ctrl+Shift+X)”, linijka pod przełącznikiem myszy
w ustawieniach: „Skrót Ctrl+Shift+X zajął inny program — zatrzymasz mnie tylko przyciskiem.”

**Lokalne (gdy Supporter ma fokus):** Enter = wyślij; Shift+Enter = nowa linijka; Esc = zwiń i oddaj fokus
(Esc nigdy nie przechodzi do EU4); Ctrl+V w polu klucza = wklej z czyszczeniem.
**Nie używamy:** F1–F12, pojedynczych liter, Spacji, `, Ctrl+cyfr, Ctrl+Alt+litera (AltGr — polskie znaki),
Ctrl+Spacja. **Do sprawdzenia pierwszego dnia:** czy Ctrl+Shift+A i Ctrl+Shift+X są wolne w EU4 1.37.5
i czy nie przełączają układu PL/EN.

**Fokus.** Domyślnie Supporter nigdy nie trzyma fokusu. Okna przyjmują kliknięcia bez zabierania klawiatury
(`WS_EX_NOACTIVATE`; zwój obsługuje `WM_MOUSEACTIVATE` → `MA_NOACTIVATE` wszędzie poza polami tekstowymi).
Fokus bierzemy tylko: klik w „Zapytaj Supportera”, klik w pole (pytania albo klucza), Ctrl+Shift+A, karta
klucza. Wtedy `SetForegroundWindow` z `AttachThreadInput`. Oddajemy EU4 (zapamiętany HWND) natychmiast po
wysłaniu, po Esc, po zwinięciu i po kliknięciu w grę. Nigdy nie bierzemy fokusu sami (wydarzenie, odpowiedź,
błąd). **Test dnia pierwszego:** po Enter Spacja musi trafić do EU4 i przełączyć pauzę.

## 7. Komunikaty (jedna linijka, co zrobić)

Teksty rdzenia (`message_pl`) pokazujemy bez zmian. Własne teksty UI:

| Sytuacja | Komunikat | Przycisk |
|---|---|---|
| Brak klucza w schowku | W schowku nie ma klucza. Skopiuj go ze strony i kliknij jeszcze raz. | „Wklej ze schowka” |
| Ucięty klucz | To nie wygląda na cały klucz (ma 37 znaków). Skopiuj go jeszcze raz w całości. | „Wklej ze schowka” |
| Nierozpoznany klucz | Nie rozpoznaję tego klucza. Skopiuj go jeszcze raz w całości. | „Wklej ze schowka” |
| Klucz rad graczy na karcie startowej | To klucz do rad graczy — zapisałem go. Brakuje jeszcze głównego klucza ze strony. | „Otwórz stronę z kluczem” |
| Brak głównego klucza po „Później” | Bez klucza nie pomogę. Kliknij Zapytaj Supportera. | „Zapytaj Supportera” |
| Pusty klik „Zapytaj Supportera” | Napisz pytanie tutaj albo kliknij przycisk nad polem. | — |
| Pełna lista przycisków | Mam 8 przycisków. Usuń któryś w Ustawieniach › | link do ustawień |
| Pełny ekran EU4 (powiadomienie) | Nie widzisz Supportera? W EU4 ustaw: Ustawienia → Grafika → Okno bez ramki. | — |
| Nie da się zapisać klucza (keyring) | Nie mogę zapisać klucza w Windows. Uruchom Supportera ponownie i spróbuj jeszcze raz. | — |
| Kolejka pełna | Mam już 5 pytań w kolejce. Poczekaj chwilę. | — |
| Skrót zajęty | Skrót Ctrl+Shift+A zajął inny program. Klikaj Zapytaj Supportera. | — |
| Link otwarty | Otworzyłem link w przeglądarce. Wróć do gry: Alt+Tab. | — |
| Nie da się zapisać ustawień UI | Nie mogę zapisać ustawień. Zmiana działa do zamknięcia Supportera. | — |

Nazwy ponawiania są tylko trzy, każda dla innej rzeczy: „Wyślij jeszcze raz” (pytanie), „Spróbuj ponownie”
(połączenie z usługą) i „Połącz ponownie” (gra).

**Słowa zakazane na ekranie** (poza tekstami rdzenia i nazwami dostawców w linijce stanu kluczy): API, token,
model, Haiku, Sonnet, grounding, prompt, Tongs, hook, kolejka zadań, sesja, kontekst, cache, JSON, błąd
połączenia/timeout. Tekst rdzenia z takim słowem → uwaga w p. 10, nie przeróbka w UI.

## 8. Styl wizualny

Ciemny orzech i złoto jak panele EU4, płasko, wysoki kontrast. Bez gradientów, tekstur i dołączanych fontów.

| Rola | Hex |
|---|---|
| Tło okien (krycie 95%) | #1E1914 |
| Dymek gracza, tło pól | #2B241C |
| Ramka okien 1 px | #8A6D3B |
| Linie podziału | #3A2F22 |
| Złoto: przycisk / najechanie / wciśnięcie | #C9A24A / #D9B460 / #A9852F |
| Tekst na złocie | #1E150C |
| Tekst główny (kontrast ~13:1) | #EDE3CC |
| Tekst drugorzędny, daty (~6:1) | #A89A7E |
| Linki (podkreślenie po najechaniu) | #D9B76A |
| Zatrzymaj: obrys / najechanie (wypełnienie), tekst | #A8352B / #BC4335, #F6EBD9 |
| ✓ zrobione | #7E9B5A |
| Bursztyn (tryb doradcy, wydarzenie nieudane) | #D08C2E |
| Błąd: pierścień i pasek (nigdy kolor tekstu) | #C0473A |
| Pracuje (pierścień) | #6FA3C8 |
| Brak gry (pierścień) | #7C7568 |
| Błysk nowej zmiany (35% krycia) i plakietka | #F2D27A |

Kolor nigdy nie jest jedyną informacją: każdy stan pieczęci mówi też linia zmian albo karta.

Fonty (Segoe UI, wbudowany w Windows): odpowiedź, dymki, pole pytania 15 px / interlinia 22; werdykt
Semibold 16 px złoty; przyciski (półgrube), szybkie akcje, wpisy dziennika, linia zmian 14 px; daty,
przełącznik, linijki pomocnicze 13 px; podpis skrótu 12 px (jedyny wyjątek). Georgia Bold: „S” w pieczęci
18 px, tytuły widoków 15 px. Nic poza podpisem skrótu nie ma mniej niż 13 px.

Promienie: okna 4 px, przyciski 3 px, pieczęć i plakietka koło. Cień 0 4 16 rgba(0,0,0,.55). Ruch: zwój
krycie 140 ms / 120 ms, linia zmian 120 ms, błysk 600 ms raz, puls 1,2 s tylko w pracy; bez przesunięć
geometrii. Wyłączone animacje w Windows → wszystko natychmiast, puls = stały pierścień, bez błysku.

**Głos:** Supporter mówi w 1. osobie rodzaju męskiego („sprawdziłem”, „wybrałem”, „zatrzymałem się”), do
gracza „Ty/Twój” wielką literą, bez odmiany rodzaju gracza.

## 9. Test Zbyszka

| Stan | Czynność | 1. kliknięcie — skąd wie | Kroki | Niejasne napisy | Gdy źle widzi → robi | Wynik |
|---|---|---|---|---|---|---|
| 1 Klucz | wpisać klucz | złoty „Otwórz stronę z kluczem” — jedyny złoty, zdanie nad nim mówi „skopiuj, wkleję sam” | 1 u nas (strona → Copy → wraca, wklejenie samo); 0, gdy klucz już jest w schowku | „klucz” → zostaje, tytuł karty mówi, po co; „Claude”/„Anthropic” usunięte z karty | „To nie wygląda na cały klucz (ma 37 znaków)…” → kopiuje ponownie | NIEZALICZONY* |
| 1 Później | grać dalej bez klucza (co-op) | link „Później” pod przyciskami | 1 | brak | linia „Bez klucza nie pomogę. Kliknij Zapytaj Supportera…” | ZALICZONY |
| 2 Gra niegotowa | połączyć grę | „Połącz ponownie” — tekst karty go wymienia | 1 (zwykle 0, rdzeń sprawdza co 3 s) | „Anvil”, „Tongs” w tekstach rdzenia → zostawić tylko „panel Anvil (Ctrl+Shift+F12)” | ta sama karta → woła kolegę | ZALICZONY z uwagą** |
| 2 / 13 Co-op | schować kartę, która wisi nad mapą | „Schowaj” w rogu karty (to samo słowo co w zwoju) | 1 | brak | tekst zostaje w linii zmian | ZALICZONY |
| 3–4 Pytanie | zapytać / zlecić | złoty „Zapytaj Supportera” — jedyny złoty, mówi, co zrobi | 2 + pisanie; bez pisania 2 (przycisk → szybka akcja) | brak | karta błędu z „Wyślij jeszcze raz”, pytanie zostaje | ZALICZONY |
| 5 Praca | zatrzymać | „Zatrzymaj” w linii zmian (96×28) — jedyny czerwony, przy opisie pracy; bez myszy Ctrl+Shift+X | 1 | brak | „Zatrzymuję się…” → czeka 1 s | ZALICZONY |
| 6 Kolejka | dopytać w trakcie | pole / „Zapytaj Supportera” — pole nigdy nie jest szare | 2 + pisanie | brak („Czeka w kolejce” mówi wprost) | „Mam już 5 pytań w kolejce.” → czeka | ZALICZONY |
| 7 Zatrzymany | zobaczyć, co zmienił | linia „Zatrzymałem się. Zmiany w grze: 2 ›” | 1 | brak | — | ZALICZONY |
| 8 Odpowiedź | przeczytać / otworzyć źródło | linia „Mam odpowiedź: … ›” | 1; źródło +1 | „Sugestie Google” → „Szukaj dalej w Google:” (nasz podpis nad widżetem) | „Otworzyłem link… Alt+Tab.” | ZALICZONY |
| 8 Przycisk | zapisać pytanie jako przycisk | „Zapisz jako przycisk” pod ostatnim pytaniem | 2 (link → Enter) | brak | „Mam 8 przycisków. Usuń któryś w Ustawieniach ›” → klika link | ZALICZONY |
| 9 Wydarzenia auto | sprawdzić wybór | 0 — linia „Sejm walny: wybrałem „…” ›” | 0; powód 1 | brak | „Nie udało się wybrać opcji. Zdecyduj sam w grze.” → wybiera sam | ZALICZONY*** |
| 10 Wydarzenia ręczne | poprosić o radę | „Co byś wybrał?” po otwarciu zwoju | 2 | brak | — | ZALICZONY |
| 11 Przełącznik | oddać wybory | „Wydarzenia: wybierasz Ty” z suwakiem — wygląda jak przełącznik, napis mówi, kto wybiera | 1 (+ Cofnij) | brak | — | ZALICZONY |
| 12 Dziennik | co zmienił w grze | pieczęć albo linia zmian | 1 | brak | — | ZALICZONY |
| 13 Błąd | naprawić | jedyny przycisk w karcie | 1 | teksty rdzenia: patrz p. 10 | ta sama karta → woła kolegę | ZALICZONY |
| 14 Ustawienia | dodać klucz rad graczy | „Ustawienia” w nagłówku → jedyny „Wklej ze schowka” (nie musi wiedzieć, czyj to klucz) | 3 (Zapytaj → Ustawienia → Wklej) | „OpenAI”, „Gemini” tylko w linijce stanu, do niczego niepotrzebne do działania | „Nie rozpoznaję tego klucza…” → kopiuje ponownie | ZALICZONY |
| 14 Mysz | wyłączyć blokadę myszy | „Ustawienia” → pole wyboru | 3 | brak | — | ZALICZONY**** |
| 0 Pełny ekran | zobaczyć Supportera | — (nic nie widać) | powiadomienie z zasobnika mówi, co przestawić w EU4 | „Okno bez ramki” → nazwa z menu EU4 | — | ZALICZONY z uwagą (wymaga sprawdzenia `settings.txt`) |

\* Konto Anthropic, doładowanie i utworzenie klucza dzieją się poza programem; tam Zbyszek zawoła pomoc.
Po stronie Supportera minimum: jedna linijka, jeden przycisk, który prowadzi tam, gdzie klucz jest, wklejanie
bez klikania i odporne na złamane linijki, wyjście „Później”. Naprawić resztę może tylko decyzja produktowa
(klucz od właściciela).
\*\* `MSG_NO_INPUT` ma dwie linijki i angielską nazwę opcji; do skrócenia po stronie `game/bridge.py`.
\*\*\* Zły wybór jest nieodwracalny; dziennik tylko go wyjaśnia.
\*\*\*\* Rdzeń (`game/input_guard.py`) czyta `mouse_lock` z `ui.json` przy każdym przejęciu myszy, blokuje
tylko na czas kliknięć procedury (najdłużej 5 s naraz), nie łapie klawiatury, Esc oddaje mysz. Linijka
„Zacznie działać w następnej wersji.” usunięta (przegląd techniczny 10.12.2026: UI zapisywało wcześniej
`lock_mouse`, którego rdzeń nie czytał — pole wyboru nic nie zmieniało).

Pełny zapis dla głównej czynności:
```
Test Zbyszka — wstęga nad minimapą, czynność: zlecić Supporterowi ustawienie kraju i grać dalej
1. Pierwsze kliknięcie: złoty „Zapytaj Supportera” — skąd wie: jedyny złoty przycisk, zawsze w tym samym miejscu
2. Kroki: brak → 2 (Zapytaj Supportera → „Ustaw kraj”), fokus od razu wraca do gry
3. Napisy, których mógłby nie zrozumieć: brak; „Ctrl+Shift+A” to dodatek
4. Gdy coś pójdzie źle widzi: „Brak połączenia z internetem. Spróbuj za chwilę.” — i wtedy: „Spróbuj ponownie”
5. Wynik: ZALICZONY (jeden przycisk, 2 kliknięcia, postęp w linii zmian w 500 ms, dopytać można w trakcie)
```

## 10. Uwagi dla właścicieli rdzenia (nie blokują UI)

- (Naprawione 2026-12-10) `runtime.READY_TEXT` / `WORKING_TEXT` = teksty UI (`texts.READY` / `texts.WORKING`).
- `BUSY_TEXT` („Poczekaj albo go zatrzymaj”) przeczy zasadzie „nie czekasz”; UI kolejkuje sam. Lepiej:
  kolejka w rdzeniu albo osobne zdarzenie „odrzucone, zajęty”.
- `TurnFailed` nie ma kodu; UI rozpoznaje błąd klucza po słowie „klucz”. Do dodania: pole `code`.
- Sugestie Google: dziś UI pobiera je przez `search_suggestions(turn_id)` po `TurnFinished`; docelowo
  zdarzenie albo pole w `TurnFinished`, które UI przekaże do `show_search_suggestions`.
- Domyślne szybkie akcje „Ustaw kraj” i „Co byś wybrał?” warto przenieść do `quick_actions.DEFAULT_ACTIONS`.
- `QuickActions.add` przy 9. przycisku po cichu wyrzuca najstarszy (`items[-MAX_ACTIONS:]`). UI tego nie
  woła przy pełnej liście, ale lepiej, żeby `add` odmawiało (wyjątek albo `None`).
- **Blokada myszy (gdy powstanie):** nie może blokować klawiatury (np. `BlockInput` blokuje też klawiaturę —
  odpada); Ctrl+Shift+X musi działać w trakcie blokady, a `stop()` musi ją zdjąć natychmiast. Domyślne
  „włączone” przy ~60 s „Ustaw kraj” oznacza minutę bez myszy w co-opie — do decyzji właściciela, czy
  domyślnie nie „wyłączone”, albo czy blokować tylko na czas pojedynczego kliknięcia.
- `NO_KEY_TEXT` / `MSG_NO_INPUT` / `MSG_SUSPENDED` używają słów „Claude”, „Anvil”, „Tongs” i angielskich nazw
  opcji — dla Zbyszka to szum; skrócić do „co kliknąć”.
- `EventDecisionFailed` z `claude.py` mówi o Supporterze w 3. osobie („Supporter nie podjął tej decyzji”);
  reszta UI mówi w 1. osobie („Nie wybrałem…”). Do ujednolicenia w rdzeniu.

## 11. Czego NIE ma w v1 (później)

- Głos (push-to-talk) — bez miejsca i bez wyszarzonego mikrofonu; widok reguł/hooków agenta.
- Potwierdzeń przed krokami nieodwracalnymi, „Cofnij” zmian w grze, edycji ustawień Tongs/Anvila z UI.
- Automatycznych ponowień (pytań i wydarzeń); pokazywania kosztów i liczników (`community_usage()`).
- Chowania zwoju przed dużymi oknami gry, przełączania trybu okna EU4 za gracza (v1 tylko mówi, co
  przestawić), podpowiedzi przy pierwszym wydarzeniu.
- Historii rozmów między uruchomieniami, czyszczenia dziennika, zmiany skrótu, motywu jasnego, innych języków;
  przeciągania, dwukliku, prawego kliku, ręcznego położenia okien.
- Wykonywania czegokolwiek, co „poleca” tekst z sieci — źródła to tylko materiał do rady.

## 12. Stan implementacji v1 (eu4_supporter/ui, 10.12.2026)

Kod: `eu4_supporter/ui/` (koordynator `main_window.py`), wejście `python -m eu4_supporter` (`--demo` = atrapa
rdzenia), zrzuty `python -m eu4_supporter.ui.shots <folder>`. Odstępstwa od tekstu wyżej, wymuszone zrzutami:
- Pasek główny: przycisk ~157×40 i przełącznik 122×40 (zamiast 164/114) — „wybiera Supporter” z suwakiem
  nie mieści się w 114 px. Suwak stoi przy „Wydarzenia:”, wartość w drugiej linijce.
- Teksty skrócone, bo w 340 px ucinały sens: „Bez klucza nie pomogę. Kliknij Zapytaj Supportera.”, podpowiedź
  pola „Napisz pytanie, np. Ustaw rywali”, „Od następnego wydarzenia wybieram ja.”, pole klucza „Wklej klucz
  (Ctrl+V)”. Ostatnia zmiana w linii bez „Ostatnio:” (zjadało treść); ucinana jest treść wpisu, a czas
  („· 2 min temu ›”) zostaje zawsze widoczny.
- Karta naprawy rośnie z tekstem rdzenia (min. 72 px): `MSG_NO_INPUT` ma 5 linijek przy 340 px.
- Gdy widać kartę naprawy, a linia zmian ma tylko „Gotowy…”/ostatnią zmianę, linia się chowa („Gotowy” pod „Uruchom
  EU4” byłby sprzeczny). Zwój zakrywa kartę → jej tekst idzie do linii z „›” (klik = karta wraca).
- Nowe teksty: „Uruchamiam się…” (rdzeń wczytuje się w tle ~5 s; pytanie zadane w tym czasie czeka w UI)
  i „Nie mogę się uruchomić. Zamknij Supportera i uruchom go ponownie.” (import rdzenia się nie udał).
- Stan klucza głównego w ustawieniach UI bierze z ostatniego `StatusChanged` (≠ `no_key` → „zapisany ✓”);
  UI nie czyta klucza Anthropic.
- Położenie okna gry: odpytywanie co 500 ms (bez `SetWinEventHook`); pierwszy plan tak samo.
- Bez cienia okien (przezroczyste okno z cieniem wymaga marginesu, który łapałby kliknięcia w grę).
- Bez QtWebEngine (testy, zrzuty, `SUPPORTER_NO_WEBENGINE=1`) widżet Google renderuje `QTextBrowser` — bez
  CSS „chipów”, ale z działającymi linkami; sąsiednie linki rozdziela „·” (inaczej zlewały się w jeden napis).
- Przegląd zrzutów testem Zbyszka (10.12.2026): karta naprawy stoi 8 px nad wstęgą (gdy linia zmian pod nią
  schowana, nie wisi 40 px nad paskiem); link w linii („Cofnij”, „Wyślij jeszcze raz”) stoi tuż za tekstem;
  „Zatrzymaj” w linii równo z prawą krawędzią przełącznika; zwój pokazuje pasek przewijania tylko, gdy treść
  przekracza maks. wysokość (wcześniej raz pokazany pasek zwężał treść i zostawał); `EventDecisionFailed`
  z długim tekstem pokazuje sam `message_pl` (tytuł w podpowiedzi), żeby „Zdecyduj sam w grze” nie było ucięte;
  „Mam 8 przycisków…” skrócone, bo ucinało „›”. Zrzuty: `python -m eu4_supporter.ui.shots <folder> [prefiks…]`.


### Przegląd techniczny UI (10.12.2026)

- Start rdzenia: `attach_control` dopiero po `runtime.start()`. Wcześniej pytanie zadane przy „Uruchamiam się…”
  trafiało do pętli rdzenia przed `_setup` i kończyło się fałszywym „Wklej klucz Claude…”. Klucz i przełącznik
  wydarzeń zmienione w czasie wczytywania UI przekazuje rdzeniowi przy podłączeniu; zamknięcie w trakcie startu
  zamyka też startujący rdzeń.
- Klucz wklejony w pole pytania (sam albo w zdaniu) nie idzie do modelu ani do karty rozmowy: sam klucz jest
  zapisywany jak w Ustawieniach, klucz w zdaniu → „W pytaniu jest klucz — nie wysłałem go. Klucz wklej sam,
  bez innych słów.”
- Okno gry: tylko proces `eu4.exe`; sam tytuł „Europa Universalis IV…” liczy się wyłącznie, gdy nazwy procesu
  nie da się odczytać (karta przeglądarki z wiki nie jest już „grą”).
- Skalowanie Windows 125–150 %: marginesy paneli gry (zmierzone w pikselach ekranu) dzielone przez
  devicePixelRatio monitora z grą; rozmiary okien Supportera bez zmian.
- Alt+F4 na zwoju / karcie klucza / karcie naprawy = „Schowaj” / „Później” / „Schowaj” (wcześniej okno znikało,
  a koordynator myślał, że zwój jest otwarty).
