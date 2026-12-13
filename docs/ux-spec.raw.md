# Luna — specyfikacja UX v1 (do implementacji w PySide6)

Podstawą jest **Wstęga Luny**, którą wybrało 2 z 3 sędziów. Przeszczepiono do niej:
- z Księżyca: geometrię „pasa Luny”, sprawdzanie klucza bez klikania, nazwę „Zmiany w grze” i zasady skrótu;
- z Paska rozkazów: „Cofnij” tam, gdzie gra na to pozwala, natychmiastowe zatrzymanie, szablony w mianowniku i osobne okna dla każdej powierzchni.

Usunięto wszystkie ukryte gesty (przeciąganie, dwuklik, prawy klik), drugi wyróżniony przycisk, zielone wypełnienie przełącznika, słowo „Kronika”, „dodatek” oraz podwójne nazwy ponawiania.

Nazwy robocze dla programistów nie pojawiają się na ekranie:
- **Wstęga**: stały pasek u dołu, okno A i okno B;
- **Linia zmian**: górny rząd wstęgi, okno A;
- **Pasek główny**: pieczęć, główny przycisk i przełącznik wydarzeń, okno B;
- **Zwój**: panel rozmowy i dziennika, okno C;
- **Karta naprawy**: jedna linijka i jeden przycisk, w miejscu zwoju.

---

## 1. Jedno zdanie

Gracz klika złoty „Zapytaj Lunę” (albo naciska Ctrl+Shift+A), pisze po polsku pytanie albo polecenie, a Luna sama działa w jego grze, na żywo pokazuje, co robi, odpowiada radą ze źródłami z Reddita i wiki, a na życzenie sama wybiera w wydarzeniach i pisze, co wybrała i dlaczego.

---

## 2. Stany interfejsu

### 2.0 Geometria wspólna (obowiązuje wszystkie stany)

Wszystkie współrzędne liczymy względem **obszaru klienta okna EU4** (L, T, R, B):
- odczyt przez `GetClientRect` i `ClientToScreen`, czyli w pikselach fizycznych;
- przeliczenie na piksele logiczne Qt przez `devicePixelRatio` ekranu, na którym jest gra;
- proces działa w trybie Per-Monitor DPI v2 (domyślnie w Qt6);
- położenie śledzimy przez `SetWinEventHook(EVENT_OBJECT_LOCATIONCHANGE)` i dodatkowo odpytujemy co 500 ms.

**Pas Luny** to jedyny obszar, w którym Luna rysuje: x ∈ [L+620, R−344], y ∈ [T+80, B−96]. Pas omija:
- górny pasek gry (70 px + 10),
- panele F1–F12 i widok prowincji po lewej (600 px + 20),
- outliner oraz minimapę z przyciskami map (330 px + 14),
- dolny pasek wiadomości (96 px).

**Szerokość S = 320 px.** Wszystko jest wyrównane do prawego dolnego rogu pasa (R−344, B−96).

| Element | Wzór | 1920×1080 | 1920×1200 |
|---|---|---|---|
| x wszystkich okien | R−344−S … R−344 | 1256–1576 | 1256–1576 |
| Pasek główny (okno B), 52 px | B−148 … B−96 | y 932–984 | y 1052–1104 |
| Linia zmian (okno A), 24 px | B−172 … B−148 | y 908–932 | y 1028–1052 |
| Zwój (okno C), dół | B−180 (stały, także gdy linia zmian jest zwinięta) | y ≤ 900 | y ≤ 1020 |
| Zwój, wysokość | treść, maks. min(560, B−180−(T+80)) | maks. y 340–900 | maks. y 460–1020 |

Uwagi do geometrii:
- Od centralnego okna wydarzenia (~540 px, kończy się na x≈1230) dzieli nas 26 px. Od minimapy (x≥1590) 14 px.
- Gdy szerokość pasa (R−L−964) jest mniejsza niż 340, S = szerokość pasa − 20, minimum 280. Okien gry węższych niż 1244 px nie obsługujemy (patrz p. 8).
- Wszystkie stałe (620/344/80/96 i wymiary paneli gry) trzymamy w jednym module `geometry.py`. **Przed kodowaniem** mierzymy je na zrzutach z Tongs przy 1920×1080 i 1920×1200 w domyślnej skali interfejsu gry.

**Okna.** Każda powierzchnia to osobne okno:
- flagi `Qt.Tool | FramelessWindowHint | WindowStaysOnTopHint | WindowDoesNotAcceptFocus`;
- atrybuty `WA_TranslucentBackground` i `WA_ShowWithoutActivating`;
- natywnie `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW`, więc Luna nie ma przycisku na pasku zadań;
- okno ma rozmiar swojej treści, bez masek i bez jednego dużego okna, więc myszka poza oknami Luny trafia do gry;
- zwój zmienia wysokość skokowo (bez animacji geometrii), z zakotwiczonym dołem; animujemy wyłącznie krycie.

**Widoczność.** Okna Luny są widoczne tylko wtedy, gdy na pierwszym planie jest EU4 albo Luna (`EVENT_SYSTEM_FOREGROUND`). Przy minimalizacji EU4 wszystko się chowa.

**Pieczęć** (40×40, okrągła, półksiężyc) pokazuje stan kolorem pierścienia. Kolor nigdy nie jest jedyną informacją: ten sam stan zawsze mówi linia zmian albo karta.

| Kolor pierścienia | Stan |
|---|---|
| złoty | gotowa |
| stalowoniebieski, puls | pracuje |
| bursztynowy | czekam na Ciebie albo mogę tylko doradzać |
| czerwony | błąd |
| szary | brak gry |

Plakietka na pieczęci pokazuje liczbę niewidzianych decyzji w wydarzeniach.

### 2.1 Tabela stanów

| # | Stan | Okna widoczne | Główny wyróżniony element | Fokus |
|---|---|---|---|---|
| 1 | Pierwsze uruchomienie (klucz) | karta klucza | „Wklej klucz” | tak (karta) |
| 2 | Brak gry / pełny ekran | wstęga w rogu monitora + karta naprawy | „Połącz ponownie” | nie |
| 3 | Schowana (spoczynek) | wstęga (B, A zwija się po 60 s) | „Zapytaj Lunę” | nie |
| 4 | Pisanie | wstęga + zwój | „Zapytaj Lunę” | tak (pole) |
| 5 | Luna działa | wstęga + zwój (jeśli otwarty) | „Zatrzymaj” | nie |
| 6 | Czeka na Twoją decyzję (krok nie do cofnięcia) | wstęga + zwój (otwiera się sam) | czerwony przycisk ze skutkiem | nie |
| 7 | Zatrzymana | wstęga + zwój | „Zapytaj Lunę” | nie |
| 8 | Odpowiedź (rada, zmiany, źródła) | wstęga + zwój | „Zapytaj Lunę” | nie |
| 9 | Wydarzenie rozstrzygnięte automatycznie | wstęga (linia zmian + plakietka) | „Zapytaj Lunę” | nie |
| 10 | Wydarzenie, gdy wybiera gracz | wstęga | „Zapytaj Lunę” / „Zatrzymaj” | nie |
| 11 | Przełączenie „Wydarzenia” | wstęga | „Zapytaj Lunę” | nie |
| 12 | Zmiany w grze (dziennik) | wstęga + zwój | „Zapytaj Lunę” | nie |
| 13 | Gra nie pozwala klikać | wstęga + karta naprawy | „Pozwól Lunie klikać” | nie |
| 14 | Błąd połączenia / konta | wstęga + karta naprawy | jeden przycisk naprawy | nie |
| 15 | Gra w tle (Alt+Tab) | nic | — | — |
| 16 | Duże okno gry na pasie | wstęga (zwój schowany) | bez zmian | nie |

Zasada wspólna: gdy widać kartę naprawy albo kartę decyzji, przycisk na pasku głównym przechodzi w obrys (drugorzędny). Na ekranie zawsze jest jeden wyróżniony przycisk. **Główny przycisk ma tylko dwa znaczenia: „Zapytaj Lunę” albo „Zatrzymaj”.** Naprawy nigdy nie zajmują jego miejsca.

---

### Stan 1. Pierwsze uruchomienie (brak klucza)

- **Pozycja:** jedno okno 320×148. Gdy EU4 działa, dół jest na B−96 (y 836–984 przy 1080). Gdy EU4 nie działa, karta stoi w prawym dolnym rogu obszaru roboczego głównego monitora, 16 px od krawędzi, nad paskiem zadań. Okno aktywujące, więc ma fokus.
- **Elementy:** tytuł (Georgia 15 px), jedna linijka, złoty przycisk na całą szerokość (40 px), link, linia stanu (pojawia się tylko wtedy, gdy jest co powiedzieć).
- **Napisy:**
  - „Cześć, jestem Luna.”
  - „Skopiuj klucz ze strony Anthropic i kliknij Wklej klucz.”
  - przycisk „Wklej klucz”
  - link „Jak zdobyć klucz? (otworzy stronę)”
  - stan: „Sprawdzam klucz…” / „Klucz działa. Kliknij Zapytaj Lunę albo naciśnij Ctrl+Shift+A.”
  - błędy: patrz p. 6.
- **Interakcje:**
  - „Wklej klucz” czyta schowek (to samo robi Ctrl+V na karcie).
  - Dopóki karta jest widoczna, Luna nasłuchuje `QClipboard.dataChanged`. Gdy gracz skopiuje tekst zaczynający się od `sk-ant-`, sprawdzenie rusza samo, bez kliknięć.
  - Sprawdzenie to jedno zapytanie do Haiku. Na czas sprawdzania przycisk pokazuje „Sprawdzam klucz…” i jest nieaktywny.
  - Sukces: zapis w Menedżerze poświadczeń Windows (`keyring`), linia sukcesu przez 4 s, potem karta zamienia się we wstęgę, a „Zapytaj Lunę” mignie raz złotem.
  - Klucz nigdy nie jest pokazywany na ekranie, nawet częściowo.
  - Link otwiera `console.anthropic.com/settings/keys` w domyślnej przeglądarce.
  - Karta nie ma przycisku zamknięcia, bo bez klucza Luna nie działa. Wyjście: ikona w zasobniku → „Zamknij Lunę”.
- **Zmiana klucza później:** ikona w zasobniku → „Zmień klucz” albo karta naprawy przy błędzie klucza (stan 14). Obie otwierają tę samą kartę.

### Stan 2. Brak gry / gra niewidoczna

- **Pozycja:** EU4 nie działa, więc wstęga stoi w prawym dolnym rogu obszaru roboczego głównego monitora (16 px marginesu). Zwykłe okno, nie zawsze na wierzchu. Karta naprawy 320×72 leży tuż nad wstęgą (8 px odstępu). Pieczęć szara.
- **Napisy:**
  - karta: „Uruchom EU4, a potem kliknij Połącz ponownie.” i przycisk „Połącz ponownie”;
  - w trakcie: „Szukam gry…”;
  - wynik: „Połączyłam się z grą.” (3 s), po czym wstęga przeskakuje na swoje miejsce w grze.
  - Pełny ekran (okno EU4 bez stylu okna bez ramek, pokrywa cały monitor): karta „Włącz w EU4 tryb Borderless, inaczej mnie nie widać.” z tym samym przyciskiem „Połącz ponownie” oraz jedno powiadomienie Windows na sesję z tym samym zdaniem.
  - Gra w menu (bez wczytanej kampanii): linia zmian „Wczytaj grę, a ja zaczekam.”, bez karty.
- **Interakcje:**
  - Luna sama sprawdza grę co 3 s, więc przycisk jest zapasowy.
  - Po kliknięciu „Szukam gry…” trwa co najmniej 600 ms, żeby było widać wynik.
  - „Zapytaj Lunę” działa także bez gry (rady i Reddit). Pod polem jest wtedy linia stanu „Gra nie działa — mogę tylko doradzać.”

### Stan 3. Schowana (spoczynek)

- **Pozycja:** pasek główny 320×52 (x 1256–1576, y 932–984 przy 1080). Nad nim linia zmian 320×24 (y 908–932).
- **Pasek główny, od lewej:**
  - pieczęć 40×40 (x+6);
  - złoty przycisk 150×40 (x+54): „Zapytaj Lunę” (14 px półgruby), a pod spodem drobny skrót „Ctrl+Shift+A” (12 px, przygaszony). Przycisk zawsze pokazuje skrót, który faktycznie działa; gdy żaden się nie zarejestrował, napisu skrótu nie ma;
  - przełącznik wydarzeń 104×40 (x+210), dwie linijki 13 px: „Wydarzenia:” i wartość „wybierasz Ty” albo „wybiera Luna”. Przełącznik ma tylko obrys i nie ma wypełnienia. Przy „wybiera Luna” obrys jest złoty, a obok wartości stoi ikona zwoju 12 px.
- **Linia zmian (13 px):**
  - świeża sesja: „Jeszcze nic nie zmieniłam w Twojej grze.”;
  - później: „Ostatnio: Otworzyłam prowincję: Kraków · 2 min temu ›”.
- **Zwijanie linii zmian:**
  - Zwija się (zanikanie 120 ms) po 60 s bez nowej zmiany.
  - **Nie zwija się**, gdy pokazuje coś, co wymaga uwagi: błąd, „mogę tylko doradzać”, niewidziane decyzje, „Czekam na Twoją decyzję”.
  - Pojawia się znowu przy każdej nowej zmianie i po najechaniu na pasek główny (na czas najechania + 3 s).
- **Interakcje:**
  - Klik „Zapytaj Lunę” albo Ctrl+Shift+A prowadzi do stanu 4.
  - Klik w linię zmian albo w pieczęć prowadzi do stanu 12. Podpowiedź pieczęci: „Zmiany w grze”.
  - Klik w przełącznik prowadzi do stanu 11.
  - Brak prawego kliku, dwukliku i przeciągania.
  - Ikona w zasobniku: „Zmień klucz”, „Zamknij Lunę”.

### Stan 4. Pisanie

- **Pozycja:** zwój nad wstęgą, dół na B−180 (y 900 przy 1080), wysokość według treści.
- **Nagłówek 32 px:** z lewej „Luna” (Georgia 15 px), z prawej link „Zwiń ▾”.
- **Pusta rozmowa:**
  - linijka „O co chcesz zapytać? Mogę też coś zrobić w Twojej grze.”;
  - 3 podpowiedzi-guziki z obrysem (32 px każda). Pierwsza zawsze „Co mam teraz zrobić?”. Dwie pozostałe budujemy ze stanu gry, np. „Masz wojnę z Moskwą: co robić?”, „Na co wydać 412 dukatów?”.
- **Stopka 48 px:**
  - pole 15 px na całą szerokość z podpowiedzią „Napisz pytanie albo polecenie, np. Zbuduj targ w Krakowie”;
  - po prawej zarezerwowane miejsce 36×36 na „Mów” (v1.1), w v1 o szerokości 0 px;
  - linia stanu pod polem tylko w trybie ograniczonym: „Gra nie działa — mogę tylko doradzać.” / „Mogę tylko doradzać — gra nie pozwala mi klikać.”
- **Wysyłanie:** robi to złoty „Zapytaj Lunę” na pasku głównym. W zwoju nie ma drugiego złotego przycisku.
- **Interakcje:**
  - Fokus trafia od razu do pola.
  - Enter albo „Zapytaj Lunę” wysyła. Przy pustym polu przycisk tylko ustawia kursor w polu.
  - Klik w podpowiedź wysyła ją od razu (2 kliknięcia od gry). ↑/↓ wybierają podpowiedź, Enter ją wysyła.
  - Po wysłaniu fokus natychmiast wraca do EU4, a zwój zostaje otwarty bez fokusu i pokazuje postęp.
  - Esc, „Zwiń ▾” albo Ctrl+Shift+A zwijają zwój i oddają fokus grze. Niewysłany tekst zostaje w polu.

### Stan 5. Luna działa

- **Pasek główny:**
  - pieczęć pulsuje stalowoniebiesko (1,2 s);
  - w miejscu „Zapytaj Lunę” stoi czerwony „Zatrzymaj” ze skrótem „Ctrl+Shift+A” pod spodem;
  - przełącznik wydarzeń zostaje aktywny.
- **Linia zmian (na żywo):**
  - pierwszy krok w ciągu 500 ms od wysłania: „Czytam stan gry…”;
  - po 2 s bez nowego kroku: „Luna myśli…”;
  - dalej bieżący krok, np. „Otwieram prowincję: Kraków…”, „Szukam na Reddicie: best buildings 1.37…”, „Szukam na wiki EU4: Targ…”.
- **Zwój (jeśli otwarty):**
  - dymek z pytaniem gracza (tło #2B241C);
  - pod nim karta „Pracuję w Twojej grze (krok 3):” z krokami po jednym wierszu: ✓ zrobione (przygaszone), … bieżący (jasny), ✗ nieudany. Przykłady:
    - „✓ Wstrzymałam grę”
    - „✓ Sprawdziłam skarbiec: 412 dukatów”
    - „… Otwieram prowincję: Kraków”
    - „✗ Nie znalazłam przycisku: Buduj — próbuję inaczej”
- **Pauza:**
  - Tylko w grze jednoosobowej. Przed pierwszą akcją w grze Luna wstrzymuje grę i zapamiętuje prędkość.
  - W grze wieloosobowej Luna nigdy nie pauzuje.
  - Jeśli gracz sam wznowi grę spacją, Luna nie pauzuje ponownie.
  - Przed każdą akcją Luna czyta świeży stan gry.
- **Zatrzymanie:**
  - „Zatrzymaj” albo Ctrl+Shift+A natychmiast przerywa strumień zapytania do modelu i nie wysyła żadnej kolejnej akcji.
  - Kliknięcie Tongs, które już trwa, kończy się (≤1 s), a w tym czasie linia zmian pokazuje „Zatrzymuję się…”.
  - Dalej stan 7.
- Gracz może grać, a Luna nie zabiera fokusu. Zwinięty zwój nie otwiera się sam.

### Stan 6. Czeka na Twoją decyzję (krok nie do cofnięcia)

- **Kiedy:** tylko gdy Luna **sama** wybrała jeden z trzech kroków: rozwiązanie armii lub floty, wypowiedzenie wojny, zawarcie pokoju. Gdy gracz nazwał ten krok wprost („rozwiąż armię w Krakowie”), polecenie jest potwierdzeniem i Luna nie pyta. O nic innego Luna nie pyta.
- **Widok:**
  - Luna staje przed krokiem. W grze jednoosobowej gra jest na pauzie.
  - Zwój otwiera się sam, bez fokusu, i pokazuje kartę decyzji: jedna linijka skutku i dwa przyciski obok siebie.
  - Główny przycisk jest czerwony i nazywa skutek, drugi ma tylko obrys.
  - „Zatrzymaj” na pasku głównym przechodzi w czerwony obrys.
  - Pieczęć bursztynowa, linia zmian: „Czekam na Twoją decyzję ›”.
- **Napisy (przykłady):**
  - „Chcę rozwiązać armię: 1. Armia Koronna (8 tys.). Tego nie da się cofnąć.” → „Rozwiąż armię na zawsze” / „Nie rozwiązuj”
  - „Chcę wypowiedzieć wojnę: Moskwa. Tego nie da się cofnąć.” → „Wypowiedz wojnę Moskwie” / „Nie wypowiadaj”
  - „Chcę zawrzeć pokój z: Moskwa. Tego nie da się cofnąć.” → „Zawrzyj pokój” / „Walcz dalej”
- **Interakcje:**
  - Czerwony przycisk wykonuje krok, a Luna pracuje dalej.
  - Przycisk drugorzędny pomija krok. Luna kończy resztę i zapisuje „Pominęłam: Rozwiązanie armii: 1. Armia Koronna”.
  - **Enter nie potwierdza.**
  - 60 s bez odpowiedzi działa jak przycisk drugorzędny.
  - Ctrl+Shift+A albo „Zatrzymaj” zatrzymuje całe zadanie.

### Stan 7. Zatrzymana

- **Pasek główny:** wraca „Zapytaj Lunę”, pieczęć złota.
- **Linia zmian:** „Zatrzymałam się po 2 krokach. Zobacz zmiany w grze ›” (nie zwija się, dopóki gracz w nią nie kliknie albo nie zada pytania).
- **Zwój:** kroki niezrobione są wyszarzone z dopiskiem „nie zrobione”. Na końcu linijka „Zatrzymałam się. Zrobiłam 2 z 5 kroków. Gra stoi na pauzie — wznów ją spacją, kiedy chcesz.”
- **Interakcje:** gra zostaje na pauzie, bo Luna nie wznawia jej po zatrzymaniu. Klik w linię zmian prowadzi do stanu 12, gdzie przy zrobionych zmianach jest „Cofnij”, jeśli to możliwe. Pytanie zostaje w historii; żeby je powtórzyć, gracz pisze je jeszcze raz.

### Stan 8. Odpowiedź (rada, zmiany, źródła)

- **Zwój, od góry karty Luny:**
  1. Linia „Zmieniłam w grze: 3 rzeczy ›” (zwinięta). Klik rozwija listę z szablonów, z „Cofnij” przy wpisach odwracalnych. Gdy nic się nie zmieniło, linii nie ma.
  2. Werdykt jednym zdaniem: 15 px półgruby, złoty, maks. 90 znaków, przychodzi strumieniowo. Przykład: „Zbuduj targ w Krakowie — zwróci się po około 9 latach.”
  3. Do 4 punktów rady, 14 px, każdy maks. 2 linijki.
  4. „Źródła:”, czyli maks. 3 wiersze po 24 px: ikona · „Reddit r/eu4 · Poland guide 1.37 · 2025 ↗” / „Wiki EU4 · Targ ↗”. Źródło sprzed wydania 1.37 dostaje szary znacznik „stara wersja gry”.
  5. Gdy wyszukiwanie zawiodło, nad werdyktem stoi szara linijka „Nie udało się przeszukać Reddita. Odpowiadam z własnej wiedzy.”
- **Koniec pracy:**
  - Jeśli Luna pauzowała, przywraca poprzednią prędkość.
  - Linia zmian: „Gotowe. Wznowiłam grę (prędkość 3).” przez 4 s, potem „Ostatnio: …”.
  - Zwinięty zwój nie otwiera się sam. Linia zmian pokazuje wtedy „Mam odpowiedź: Zbuduj targ w Krakowie ›”, a klik otwiera zwój na tej odpowiedzi.
- **Interakcje:**
  - Klik w źródło otwiera je w domyślnej przeglądarce. Linia zmian pokazuje wtedy „Otworzyłam link w przeglądarce. Wróć do gry: Alt+Tab.”
  - Kolejne pytanie trafia do tej samej rozmowy, a starsze tury są wyżej w przewijaniu.
  - Rozmowa trwa do zamknięcia Luny. Gdy Tongs zgłosi inny kraj albo inny zapis, rozmowa się czyści, a w zwoju zostaje linijka „Nowa gra — zaczynam rozmowę od nowa.”
  - Zwój sam się nie chowa (wyjątek: stan 16).

### Stan 9. Wydarzenie rozstrzygnięte automatycznie („Wydarzenia: wybiera Luna”)

- **Nic nie wyskakuje i nic nie zabiera fokusu.**
- **W trakcie decyzji (1–4 s):** okno wydarzenia EU4 jest widoczne, a linia zmian pokazuje „Czytam wydarzenie: Sejm walny…”.
- **Model:** zwykłe wydarzenia rozstrzyga Haiku. Wydarzenia, których opcje zmieniają religię, władcę, następcę, unię, ustrój albo zaczynają lub kończą katastrofę albo wojnę, rozstrzyga Sonnet, też bez pytania gracza.
- **Po wyborze:**
  - linia zmian błyska złotem (600 ms) i pokazuje „Sejm walny: wybrałam „Ustąp szlachcie”, bo +1 stabilności ›”;
  - powód ma maks. 40 znaków (limit w poleceniu dla modelu, ucinanie z „…” w UI);
  - plakietka na pieczęci +1.
- **Seria:** 2 lub więcej decyzji w ciągu 10 s daje „Wybrałam w 3 wydarzeniach ›”.
- **Bez błysku:**
  - przy prędkości gry 4–5 zostaje tylko plakietka i tekst;
  - wydarzenia z jedną opcją Luna klika bez błysku i bez zmiany linii zmian, tylko z wpisem w dzienniku;
  - gdy w Windows wyłączone są animacje.
- **Gracz był szybszy:** linia zmian „Sejm walny: wybór był Twój, nie mój.”
- **Klik w linię zmian albo pieczęć:** stan 12 z rozwiniętym wpisem tego wydarzenia, plakietka się zeruje.
- **W trakcie pracy Luny:** kończy bieżący krok, rozstrzyga wydarzenie i wraca do pracy.
- **Po powrocie z Alt+Tab:** jeśli coś zaszło w tle, linia zmian pokazuje „Gdy Cię nie było: wybrałam w 2 wydarzeniach ›”.

### Stan 10. Wydarzenie, gdy wybiera gracz („Wydarzenia: wybierasz Ty”)

- **Luna nie pracuje:** nic się nie dzieje, bo Luna nie dotyka okna wydarzenia.
- **Pierwsze takie wydarzenie w historii instalacji:** linia zmian pokazuje raz „Mogę wybierać za Ciebie w wydarzeniach. Niech wybiera Luna ›”. Klik przełącza ustawienie (stan 11) bez rozstrzygania bieżącego wydarzenia. Zignorowana podpowiedź znika po 15 s i nie wraca.
- **Luna pracuje:** pieczęć bursztynowa, linia zmian „Wyskoczyło wydarzenie. Wybierz opcję, a ja dokończę.” Luna czeka, wykrywa wybór przez Tongs i sama wraca do pracy. „Zatrzymaj” działa przez cały czas.

### Stan 11. Przełączenie „Wydarzenia”

- Jeden klik w przełącznik albo w link „Niech wybiera Luna ›” zmienia ustawienie od razu.
- Linia zmian przez 8 s pokazuje jedno z dwóch:
  - „Od teraz w wydarzeniach wybiera Luna. Zacznę od następnego. Cofnij”
  - „Od teraz w wydarzeniach wybierasz Ty. Cofnij”
- „Cofnij” przywraca poprzednią wartość i pokazuje odwrotny komunikat.
- Domyślnie wybiera gracz. Ustawienie pamiętamy między uruchomieniami.
- Ten sam przełącznik (ta sama nazwa i ten sam wygląd) jest w rozwiniętym wpisie wydarzenia w dzienniku.

### Stan 12. Zmiany w grze (dziennik)

- **Zwój** z nagłówkiem: z lewej „Zmiany w grze”, z prawej „Wróć do rozmowy · Zwiń ▾”. Szczegóły w p. 4.
- **Wejścia:** klik w linię zmian, klik w pieczęć, „Zmieniłam w grze: N rzeczy ›” w odpowiedzi.

### Stan 13. Gra nie pozwala Lunie klikać (sterowanie Tongs wyłączone)

- **Pierwszy raz w sesji:** pieczęć bursztynowa i karta naprawy „Gra nie pozwala mi klikać. Kliknij Pozwól Lunie klikać i uruchom EU4 ponownie.” z przyciskiem „Pozwól Lunie klikać”. Pasek główny ma obrys.
- **Później:** karta znika po pierwszym pytaniu albo po zignorowaniu przez 15 s. Linia zmian zostaje: „Mogę tylko doradzać — gra nie pozwala mi klikać. Pozwól Lunie klikać ›”.
- **Kliknięcie przycisku:**
  - kopia pliku ustawień Tongs (`.bak` obok);
  - włączenie sterowania;
  - komunikat „Gotowe. Zamknij EU4 i uruchom grę ponownie.”
  - Po ponownym połączeniu z działającym sterowaniem pieczęć robi się złota bez komunikatu.
- **Tryb doradcy:** prośby o działanie dostają odpowiedź „Mogę tylko doradzać — zrób to tak: …”.

### Stan 14. Błąd połączenia / konta / działania

- **Karta naprawy** 320×72 nad wstęgą (albo jako ostatni element w otwartym zwoju):
  - 3 px czerwonego paska z lewej;
  - jedna linijka w kolorze tekstu głównego;
  - jeden złoty przycisk.
- **Wokół karty:** pieczęć czerwona. Pasek główny ma obrys, a „Zapytaj Lunę” nadal działa.
- **Pytanie nigdy nie ginie:** po błędzie wraca do pola.
- **Błąd w trakcie pracy:** linia zmian pokazuje komunikat zamiast kroku. „Spróbuj ponownie” wznawia od przerwanego kroku na świeżym stanie gry i nie powtarza zrobionych zmian.
- **Ponawianie automatyczne:**
  - brak internetu: co 5 s; zaległe pytanie wysyła się samo, jeśli ma mniej niż 2 minuty, starsze zostaje w polu;
  - przeciążenie (429/529/5xx): po 10, 30 i 60 s z odliczaniem w tekście, potem tylko przycisk.
- Pełna lista komunikatów w p. 6. Szczegóły techniczne idą tylko do `%LOCALAPPDATA%\Luna\logi\luna.log`.

### Stan 15. Gra w tle

- Gdy na pierwszym planie nie jest EU4 ani Luna, wszystkie okna Luny są ukryte, a skrót jest wyrejestrowany.
- Praca i rozstrzyganie wydarzeń trwają dalej.
- Po powrocie wszystko wraca w tym samym stanie. Ewentualne „Gdy Cię nie było: …” opisuje stan 9.

### Stan 16. Duże okno gry na pasie Luny

- Gdy Tongs zgłosi otwarte okno gry nachodzące na pas Luny (rokowania pokojowe, księga, budowniczy, handel), zwój się chowa. Tekst w polu zostaje.
- Wstęga zostaje, bo jest mała i „Zatrzymaj” musi być dostępne.
- Po zamknięciu okna gry zwój wraca, jeśli był otwarty.
- Bez śledzenia kursora i bez przezroczystości dla kliknięć.
- Jeśli Tongs nie zgłasza okien gry, tego stanu w v1 nie ma, a gracz zwija zwój ręcznie.

---

## 3. Skróty klawiszowe i polityka fokusu

**Skrót globalny: Ctrl+Shift+A** (lewa ręka, prawa zostaje na myszce).
- Rejestrujemy go przez `RegisterHotKey` **tylko wtedy, gdy na pierwszym planie jest EU4 albo Luna**, i wyrejestrowujemy w pozostałych przypadkach.
- Gdy rejestracja się nie uda, używamy Ctrl+Shift+Q. Napis na przycisku i podpowiedzi zawsze pokazują skrót, który faktycznie działa.
- **Do sprawdzenia pierwszego dnia** na EU4 1.37.5 (lista skrótów gry, popularne mody): czy Ctrl+Shift+A i Ctrl+Shift+Q są wolne oraz czy wciśnięcie skrótu nie przełącza układu klawiatury PL/EN. Przełączenie Ctrl+Shift działa na samo puszczenie modyfikatorów, a litera powinna je anulować; tego też trzeba dowieść testem.

| Kontekst | Ctrl+Shift+A robi |
|---|---|
| Spoczynek | otwiera zwój, kursor w polu |
| Zwój otwarty, Luna nie pracuje | zwija zwój, fokus wraca do gry |
| Luna pracuje | Zatrzymaj |
| Czeka na Twoją decyzję | Zatrzymaj (całe zadanie) |

**Skróty lokalne** (działają tylko wtedy, gdy Luna ma fokus):
- Enter = Zapytaj Lunę. W karcie decyzji (stan 6) Enter nic nie robi.
- Esc = zwiń zwój i oddaj fokus grze. Esc nigdy nie przechodzi do EU4.
- ↑/↓ = wybór podpowiedzi w pustej rozmowie.

**Świadomie nie używamy:**
- F1–F12, pojedynczych liter, Spacji, ` (konsola), Ctrl+cyfr, strzałek poza polem;
- **Ctrl+Alt+litera**, bo na polskiej klawiaturze to AltGr (Ctrl+Alt+L = ł) i zablokowałoby polskie znaki;
- **Ctrl+Spacja** (przeciek Spacji do pauzy przez Raw Input, przełącznik IME).

**v1.1 (tylko miejsce):** przytrzymanie Ctrl+Shift+A ≥ 0,4 s = mów, puszczenie = wyślij. Wymaga niskopoziomowego hooka klawiatury (`WH_KEYBOARD_LL`), bo `RegisterHotKey` nie zgłasza puszczenia klawisza. W v1 nic tego nie zapowiada.

**Polityka fokusu.** Domyślnie Luna nigdy nie trzyma fokusu.
- **Bez fokusu:** wstęga, linia zmian, karty naprawy i decyzji oraz zwój (`WS_EX_NOACTIVATE`) przyjmują kliknięcia bez zabierania klawiatury grze.
- **Zwój:** obsługuje `WM_MOUSEACTIVATE` w `nativeEvent` i zwraca `MA_NOACTIVATE` wszędzie poza polem tekstowym.
- **Kiedy Luna bierze fokus** (tylko trzy przypadki): klik w „Zapytaj Lunę”, klik w pole, Ctrl+Shift+A. Wtedy zdejmujemy `WS_EX_NOACTIVATE`, wołamy `SetForegroundWindow` z `AttachThreadInput` do wątku bieżącego okna pierwszego planu (`WM_HOTKEY` daje do tego prawo) i ustawiamy kursor w polu.
- **Kiedy Luna oddaje fokus EU4** (zapamiętany HWND, flaga wraca): natychmiast po wysłaniu, po Esc, po zwinięciu skrótem i po kliknięciu w grę.
- **Luna nigdy nie bierze fokusu sama:** ani przy wydarzeniu, ani przy odpowiedzi, błędzie czy karcie decyzji.
- Wyjątek to karta pierwszego uruchomienia, która trzyma fokus do skutku.
- **Test dnia pierwszego:** po Enter Spacja musi trafić do EU4 i przełączyć pauzę. Bez tego cały model „nie przeszkadzam” upada.

---

## 4. Dziennik działań Luny („Zmiany w grze”)

**Uczciwie: większości zmian w grze nie da się cofnąć.** Nie da się cofnąć wyborów w wydarzeniach, wydanych dukatów, budów, rekrutacji, ruchów armii, wojny ani pokoju. Dlatego projekt opiera się na trzech rzeczach: widoczności (linia zmian), wyjaśnieniu (wpis z „dlaczego”) i zapobieganiu (pauza w grze jednoosobowej, karta decyzji przy trzech krokach z p. 2.6). „Cofnij” dajemy tylko tam, gdzie Tongs ma prawdziwą akcję odwrotną.

**Co pokazujemy:**
- Każdą zmianę w grze zrobioną przez Lunę, łącznie z pauzą i wznowieniem, rozstrzygnięciami wydarzeń (także jednoopcyjnych) i pominięciami.
- Wpis ma jedną linijkę: data w grze (13 px, przygaszona) · opis.
- Opis zawsze idzie z szablonu: 1. osoba, rodzaj żeński, nazwa z gry w mianowniku po dwukropku. Swobodna odmiana nazw zostaje wyłącznie w odpowiedzi modelu.
- Przykłady:
  - „12 maja 1452 · Wstrzymałam grę”
  - „12 maja 1452 · Otworzyłam prowincję: Kraków”
  - „12 maja 1452 · Zleciłam budowę: Targ, prowincja: Kraków (100 dukatów)”
  - „12 maja 1452 · Podzieliłam armię: 1. Armia Koronna · Cofnij”
  - „12 maja 1452 · Zmieniłam mapę na: Handel · Cofnij”
  - „3 czerwca 1452 · Sejm walny: wybrałam „Ustąp szlachcie” ›”
  - „3 czerwca 1452 · Pominęłam: Rozwiązanie armii: 1. Armia Koronna”
- Pod nagłówkiem stoi jedna przygaszona linijka: „Większości zmian w grze nie da się cofnąć. Cofnij jest tam, gdzie się da.”
- Pusty dziennik: „Jeszcze nic nie zmieniłam w Twojej grze.”

**Wpis o wydarzeniu** rozwija się kliknięciem do 3–4 linijek i pokazuje na dole przełącznik „Wydarzenia: wybiera Luna / wybierasz Ty”:
- „Wybrałam: Ustąp szlachcie (+1 stabilności, −10 władzy szlachty)”
- „Dlaczego: stabilność 0, a szlachta ma 72% wpływu.” (maks. 2 linijki)
- „Inne opcje: Odrzuć żądania (−1 stabilności)”
- „Tego wyboru nie da się cofnąć w grze.”

**Jak długo:**
- Najnowsze na górze. Do zamknięcia Luny, maks. 200 wpisów, w pamięci.
- Kopia tekstowa trafia do `luna.log`.
- Dziennika nie da się wyczyścić. Przy zmianie gry dziennik zostaje i dostaje wpis-separator „Nowa gra”.
- Linia zmian zawsze pokazuje ostatni wpis (zwijanie: stan 3).
- Plakietka na pieczęci liczy tylko niewidziane decyzje w wydarzeniach i zeruje się po otwarciu dziennika.

**Cofnij (v1, tylko to):**
- **Podział armii ↔ połączenie:** działa, dopóki obie armie stoją w tej samej prowincji i nie walczą.
- **Zmiana mapy:** przywraca poprzedni widok mapy.
- Cofnięcie wykonuje się od razu, bez pytania. Wpis zmienia się na „Cofnięte: armie znów są połączone.”
- Przed cofnięciem Luna sprawdza, czy warunek nadal jest spełniony. Jeśli nie, pokazuje „Nie da się już cofnąć: armia się ruszyła.”, a przycisk znika.
- Cofanie wymaga działającego sterowania. Przy wyłączonym sterowaniu przycisk „Cofnij” jest ukryty.
- Otwarcie prowincji czy panelu to tylko widok i nie dostaje „Cofnij”.

---

## 5. Styl wizualny

**Kierunek:** ciemny orzech i złoto jak panele EU4, ale płasko i czytelnie. Ornament ogranicza się do pieczęci z półksiężycem i cienkiej złotej ramki. Bez gradientów, pergaminu i dołączanych fontów.

**Paleta:**

| Rola | Hex |
|---|---|
| Tło okien (krycie 95%) | #1E1914 |
| Dymek gracza, tło pola | #2B241C |
| Ramka okien 1 px | #8A6D3B |
| Linie podziału | #3A2F22 |
| Złoto: główny przycisk / najechanie / wciśnięcie | #C9A24A / #D9B460 / #A9852F |
| Tekst na złocie | #1E150C |
| Tekst główny | #EDE3CC |
| Tekst drugorzędny, daty | #A89A7E (kontrast ~6:1 na tle) |
| Linki | #D9B76A, podkreślenie po najechaniu |
| Zatrzymaj i przyciski nieodwracalne / najechanie | #A8352B / #BC4335, tekst #F6EBD9 |
| ✓ zrobione | #7E9B5A |
| Bursztyn (czekam, tylko doradzam) | #D08C2E |
| Błąd: pierścień i pasek karty (nigdy kolor tekstu, za mały kontrast) | #C0473A |
| Pracuje (pierścień) | #6FA3C8 |
| Brak gry (pierścień) | #7C7568 |
| Błysk nowej zmiany (35% krycia) | #F2D27A |
| Plakietka (tekst #1E150C) | #F2D27A |

**Fonty (dostępne w Windows):**
- Segoe UI / Segoe UI Semibold dla wszystkiego;
- Georgia Bold 15 px tylko dla nazwy „Luna” w nagłówkach.

**Rozmiary:**

| Element | Rozmiar |
|---|---|
| Pole tekstowe | 15 px |
| Werdykt | 15 px półgruby, złoty |
| Treść zwoju | 14 px / interlinia 20 |
| Przyciski | 14 px półgruby |
| Linia zmian, daty, przełącznik | 13 px |
| Podpis skrótu na przycisku (jedyny wyjątek) | 12 px |

Nic innego nie ma mniej niż 13 px.

**Kształty:**
- okna i karty: promień 4 px (kanciasto jak EU4);
- przyciski i podpowiedzi: 3 px;
- pieczęć i plakietka: koło;
- cień okien: 0 4 16 rgba(0,0,0,.55).

**Ruch:**
- zwój: krycie 0→1 w 140 ms ease-out, chowanie 120 ms ease-in;
- linia zmian: pojawianie i zanikanie 120 ms;
- błysk nowej zmiany: 600 ms, raz;
- puls pieczęci: 1,2 s na cykl, tylko podczas pracy;
- żadnych przesunięć geometrii, sprężynowania ani animacji w spoczynku.

**Ograniczenie ruchu:**
- gdy w Windows wyłączone jest „Pokaż animacje” (`SPI_GETCLIENTAREAANIMATION`), wszystkie przejścia są natychmiastowe, puls zmienia się w stały niebieski pierścień, a błysku nie ma;
- przy prędkości gry 4–5 błysku nie ma niezależnie od ustawień.

**Głos:**
- Luna zawsze mówi w 1. osobie rodzaju żeńskiego („Wybrałam”, „Zatrzymałam się”);
- do gracza zwraca się „Ty/Twój” wielką literą;
- komunikaty nie odmieniają rodzaju gracza („wybór był Twój”).

---

## 6. Komunikaty błędów (jedna linijka, co zrobić)

Każdy komunikat to jedna linijka. Przycisk stoi w karcie naprawy, chyba że w tabeli zaznaczono inaczej. Szczegóły techniczne (kod HTTP, identyfikator żądania, odpowiedź Tongs, stos wywołań) trafiają wyłącznie do `%LOCALAPPDATA%\Luna\logi\luna.log`.

| Sytuacja | Komunikat | Przycisk → skutek |
|---|---|---|
| EU4 nie działa | Uruchom EU4, a potem kliknij Połącz ponownie. | „Połącz ponownie” → „Szukam gry…” |
| EU4 w pełnym ekranie | Włącz w EU4 tryb Borderless, inaczej mnie nie widać. | „Połącz ponownie” |
| Gra zamknęła się w trakcie pracy | Gra się zamknęła. Zrobiłam 2 z 4 kroków. Uruchom EU4, a potem kliknij Połącz ponownie. | „Połącz ponownie” (pytanie wraca do pola) |
| Sterowanie wyłączone | Gra nie pozwala mi klikać. Kliknij Pozwól Lunie klikać i uruchom EU4 ponownie. | „Pozwól Lunie klikać” |
| Po włączeniu sterowania | Gotowe. Zamknij EU4 i uruchom grę ponownie. | — |
| Nie udało się zmienić ustawienia | Nie mogę zmienić ustawienia gry. Zamknij EU4 i kliknij jeszcze raz Pozwól Lunie klikać. | „Pozwól Lunie klikać” |
| Brak części Luny w grze (Tongs) | Brakuje części Luny w grze. Zainstaluj Lunę ponownie. | — |
| W schowku nie ma klucza | W schowku nie ma klucza. Skopiuj klucz ze strony Anthropic i kliknij Wklej klucz. | „Wklej klucz” |
| Klucz odrzucony przy pierwszym uruchomieniu | Ten klucz nie działa. Skopiuj go jeszcze raz w całości i kliknij Wklej klucz. | „Wklej klucz” |
| Klucz przestał działać (401) | Klucz przestał działać. Skopiuj nowy klucz i kliknij Wklej klucz. | „Wklej klucz” → karta klucza |
| Brak środków (400 billing) | Skończyły się pieniądze na koncie Anthropic. Doładuj je i kliknij Spróbuj ponownie. | „Doładuj konto” (strona rozliczeń w przeglądarce), potem w tym miejscu „Spróbuj ponownie” |
| Brak internetu | Brak internetu. Ponowię sama, gdy wróci. | „Spróbuj ponownie” |
| Internet wrócił | Internet wrócił. Wysyłam Twoje pytanie jeszcze raz. | — (linia zmian, 4 s) |
| Przeciążenie (429/529/5xx) | Luna jest teraz przeciążona. Ponowię sama za 10 s. | „Spróbuj ponownie” |
| Inny błąd usługi | Coś poszło nie tak po mojej stronie. Kliknij Spróbuj ponownie. | „Spróbuj ponownie” |
| Krok w grze nieudany (po jednej próbie innym sposobem) | Nie udało mi się kliknąć: Buduj. Zrób to w grze: Kraków → Budynki → Targ. | — (w odpowiedzi) |
| Nieudany wybór w wydarzeniu | Nie wybrałam w wydarzeniu: Sejm walny. Wybierz opcję w grze. | — (linia zmian, pieczęć bursztynowa, wydarzenie nietknięte) |
| Brak sieci przy włączonym wybieraniu | Nie mogę teraz wybierać w wydarzeniach. Wybieraj w grze, a ja wrócę, gdy wróci internet. | — (linia zmian) |
| Wyszukiwanie Reddita/wiki zawiodło | Nie udało się przeszukać Reddita. Odpowiadam z własnej wiedzy. | — (w odpowiedzi) |
| Cofnięcie niemożliwe | Nie da się już cofnąć: armia się ruszyła. | — (w dzienniku) |
| Gra w menu | Wczytaj grę, a ja zaczekam. | — (linia zmian) |

Nazwy ponawiania są w całej aplikacji tylko dwie: „Spróbuj ponownie” (usługa i internet) i „Połącz ponownie” (gra).

---

## 7. Test Zbyszka

```
Test Zbyszka — wstęga Luny nad mapą, czynność: zapytać Lunę albo zlecić jej coś w grze
1. Pierwsze kliknięcie: złoty „Zapytaj Lunę” na wstędze nad minimapą — skąd wie, że tam: to jedyny złoty przycisk Luny, napis mówi, co zrobi, stoi zawsze w tym samym miejscu, a pierwsze uruchomienie kończy się zdaniem „Kliknij Zapytaj Lunę albo naciśnij Ctrl+Shift+A.”
2. Kroki: brak (nowy program) → 2 kliknięcia + pisanie (Zapytaj Lunę → wpisz → Enter lub Zapytaj Lunę); bez pisania 2 kliknięcia (Zapytaj Lunę → „Co mam teraz zrobić?”)
3. Napisy, których mógłby nie zrozumieć: brak; „Ctrl+Shift+A” jest dodatkiem, przycisk działa bez niego
4. Gdy coś pójdzie źle widzi: „Brak internetu. Ponowię sama, gdy wróci.” — i wtedy: czeka albo klika jedyny złoty „Spróbuj ponownie”; pytanie zostaje w polu
5. Wynik: ZALICZONY (jeden wyróżniony przycisk, 2 kliknięcia, postęp widać w linii zmian w 500 ms)
```

```
Test Zbyszka — wstęga Luny, czynność: oddać Lunie wybory w wydarzeniach i sprawdzić, co wybrała
1. Pierwsze kliknięcie: przełącznik „Wydarzenia: wybierasz Ty” na wstędze — skąd wie, że tam: napis mówi, kto wybiera, a przy pierwszym wydarzeniu linia nad nim podpowiada „Niech wybiera Luna ›”
2. Kroki: brak → włączenie 1 kliknięcie (wynik: „Od teraz w wydarzeniach wybiera Luna. Zacznę od następnego. Cofnij”); sprawdzenie decyzji 0 kliknięć (linia „Sejm walny: wybrałam …, bo …”), pełne „dlaczego” 1 kliknięcie; wyłączenie 1 kliknięcie
3. Napisy, których mógłby nie zrozumieć: brak
4. Gdy coś pójdzie źle widzi: „Nie wybrałam w wydarzeniu: Sejm walny. Wybierz opcję w grze.” — i wtedy: wybiera sam w oknie wydarzenia, które zostało nietknięte
5. Wynik: ZALICZONY; zastrzeżenie: zły wybór Luny jest nieodwracalny, a dziennik tylko go wyjaśnia
```

```
Test Zbyszka — wstęga podczas pracy Luny, czynność: zatrzymać Lunę i zobaczyć, co zmieniła
1. Pierwsze kliknięcie: czerwone „Zatrzymaj” — skąd wie, że tam: stoi dokładnie tam, gdzie był „Zapytaj Lunę”, i jest jedynym czerwonym przyciskiem
2. Kroki: brak → 1 kliknięcie stop (wynik: „Zatrzymuję się…”, potem „Zatrzymałam się po 2 krokach. Zobacz zmiany w grze ›”); podgląd zmian 1 kliknięcie; cofnięcie podziału armii 1 kliknięcie
3. Napisy, których mógłby nie zrozumieć: brak („Tego nie da się cofnąć w grze” mówi wprost)
4. Gdy coś pójdzie źle widzi: „Nie da się już cofnąć: armia się ruszyła.” — i wtedy: poprawia ręcznie w grze, która stoi na pauzie
5. Wynik: ZALICZONY
```

Pierwsze uruchomienie oceniamy uczciwie jako **NIEZALICZONE** dla Zbyszka. Założenie konta Anthropic, doładowanie i skopiowanie klucza dzieją się poza Luną, a tam Zbyszek zawoła pomoc. Po stronie Luny mamy minimum: jedną linijkę, jeden przycisk, sprawdzanie bez kliknięć i link. Naprawić to może tylko decyzja produktowa, np. klucz dostarczany przez właściciela.

---

## 8. Czego świadomie NIE robimy w v1

- **Głosu** (tylko zarezerwowane 0 px w stopce zwoju i opis skrótu w p. 3). Nie pokazujemy wyszarzonego mikrofonu.
- Przeciągania, dwukliku, prawego kliku i ręcznego ustawiania położenia. Położenie wynika z geometrii.
- Okna ustawień, zakładki „Zaawansowane”, wyboru modelu, zmiany skrótu, motywu jasnego i języków innych niż polski.
- „Nowej rozmowy” i czyszczenia dziennika. Rozmowa resetuje się sama przy zmianie gry. Starsze tury przycina silnik po cichu.
- Historii rozmów i dziennika między uruchomieniami.
- Pokazywania kosztów i liczby tokenów. Pierwszym sygnałem jest komunikat o braku środków.
- „Cofnij” dla czegokolwiek poza podziałem lub połączeniem armii i zmianą mapy. Nie cofamy też ruchu armii, nawet w przybliżeniu.
- Potwierdzeń poza trzema krokami ze stanu 6. Nie potwierdzamy też poleceń, które gracz nazwał wprost.
- Pauzowania w grze wieloosobowej.
- Wyskakujących dymków przy wydarzeniach i powiadomień Windows (poza jednym o pełnym ekranie).
- Ustępowania oknom gry przez półprzezroczystość i śledzenie kursora. Zostaje tylko chowanie zwoju, jeśli Tongs zgłasza okna.
- Okien gry węższych niż 1244 px, skal interfejsu gry innych niż domyślna i rozdzielczości 4K/ultrawide bez pomiaru.
- Wykonywania czegokolwiek, co „poleca” tekst z Reddita lub wiki. Treść z sieci jest tylko materiałem do rady. Działamy wyłącznie na polecenie gracza.
- Logowania do Reddita i komentowania.

**Do zatwierdzenia przez właściciela** (odstępstwa od jego słów, każde z ceną w jednym zdaniu):
1. **Karta decyzji przy rozwiązaniu armii, wojnie i pokoju**, gdy Luna wybrała je sama. Cena: jedno kliknięcie przy rzadkim kroku.
2. **Pauza na czas pracy w grze jednoosobowej.** Cena: gra stoi kilka do kilkudziesięciu sekund.
3. **Sonnet zamiast Haiku przy wydarzeniach ustrojowych.** Cena: wyższy koszt tych decyzji. Alternatywa (zostawiać je graczowi) łamie „każde wydarzenie automatycznie”, więc jej nie wybieramy.
4. **Skrót Ctrl+Shift+A**, ważny dopiero po teście na EU4 1.37.5.

---

## 9. Rady graczy z wyszukiwarki Google: „Sugestie wyszukiwania” (WYMÓG, nie opcja)

**Dlaczego:** rady graczy (`community_research`) pochodzą z Gemini z wyszukiwarką Google. Warunki Google dla odpowiedzi z wyszukiwaniem każą pokazać użytkownikowi widżet „Sugestie wyszukiwania” (Search Suggestions, pole `searchEntryPoint.renderedContent`) zawsze, gdy pokazujemy taką odpowiedź. Bez tego łamiemy warunki usługi.

**Skąd interfejs bierze widżet (bez nowego zdarzenia w kontrakcie):**
- Po `TurnFinished(turn_id, …)` overlay woła `SupporterRuntime.search_suggestions(turn_id)`. Dostaje listę gotowych fragmentów HTML od Google (pusta lista: tura nie korzystała z rad graczy albo odpowiedź nie miała widżetu). Metodę można wołać z wątku UI.
- Ten sam HTML jest w trwałym dzienniku `%LOCALAPPDATA%\EU4 Supporter\dziennik.jsonl`, we wpisach `"kind": "community_research"` (pole `search_entry_html`, do tego pytanie, źródła i id notatki). Wpisy tego rodzaju to nie są zmiany w grze: „Zmiany w grze” (p. 4) ich nie pokazują.
- Odpowiedź z pamięci (to samo albo podobne pytanie zadane wcześniej) też niesie zapisany widżet, jeśli był.

**Jak pokazać (stan 8, karta odpowiedzi):**
- Pod listą „Źródła:” jeden rząd „Sugestie Google” z widżetem wyrenderowanym **bez zmian** (HTML i CSS od Google, w ograniczonym widoku HTML bez skryptów naszego UI; nie przerabiamy treści ani wyglądu, nie wycinamy fragmentów).
- Klik w sugestię otwiera wyszukiwarkę Google w domyślnej przeglądarce, jak klik w źródło (ta sama linijka o Alt+Tab).
- Kilka widżetów w jednej turze: pokazujemy wszystkie, jeden pod drugim, bez duplikatów.
- Gdy lista jest pusta, rzędu nie ma.
- Widżet stoi przy odpowiedzi tak długo jak sama odpowiedź (przewijanie zwoju), nie znika po kilku sekundach.

**Liczniki wyszukiwań:** `SupporterRuntime.community_usage()` zwraca wyszukiwania dziś i w miesiącu, tokeny, szacunek USD i limity (1400/1500 dziennie, 5000 darmowych miesięcznie). Zgodnie z p. 8 v1 nie pokazuje kosztów; metoda jest dla przyszłego widoku ustawień i dla zespołu. Komunikaty o limicie (odmowa po 1400 dziennie, linijka po 5000 w miesiącu) przychodzą w odpowiedzi modelu, bez osobnego elementu UI.
