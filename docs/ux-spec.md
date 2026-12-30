# EU4 Supporter — specyfikacja UX v1 (ostateczna, do implementacji w PySide6)

Źródła: `docs/ux-spec.raw.md` (wersja „Luna”), decyzje właściciela z 10.12.2026 i zasady prosty-ux
(persona Pan Zbyszek). Gdy ten plik i `ux-spec.raw.md` się różnią, obowiązuje ten plik.

> **Zmiana z 27.12.2026 (decyzja właściciela): mówienie jest głównym sposobem pytania, a pasek jest mały
> i przesuwalny.** Opisują to p. 2a i stan 4a; gdzie reszta pliku mówi co innego (szerokość paska w spoczynku,
> „Zapytaj Supportera”, klik w pieczęć), obowiązują one.

> **Zmiana z 27.12.2026, wieczór (zgłoszenie z gry: „za dużo przebijania się przez ustawienia, pasek znikał pod
> grą, okno było za duże i nie dało się go szybko zminimalizować”).** „Zwiń” zawsze pod ręką (p. 2a), odpowiedź
> czytelna bez otwierania rozmowy (stan 8), krótkie Ustawienia (stan 14), pasek nad grą (p. 1) i karta zgody przed
> każdą zmianą w grze (stan 8a). Te opisy są najnowsze.

**Jedno zdanie.** Gracz klika złoty „Zapytaj” i mówi (albo pisze pytanie, albo klika
szybką akcję), wraca do gry, a Supporter w tym czasie sam działa w jego kraju, pokazuje na żywo, co robi,
i odpowiada krótko, ze źródłami. Gracz nigdy na niego nie czeka.

**Gwiazda polarna.** Supporter ustawia cały kraj w ~60 s, a gracz w tym czasie gra (często w co-opie
z kolegą) i dalej rozmawia. Z tego wynikają twarde reguły:
1. Pole pytania nigdy nie jest zablokowane. Pytanie zadane w trakcie pracy trafia do kolejki (stan 6).
2. Supporter nie zabiera fokusu grze (p. 6). Czyta grę i otwiera jej okna sam, ale każdą zmianę w grze najpierw
   pokazuje i czeka na zgodę gracza (stan 8a).
3. Główny przycisk ma jedno znaczenie: „Zapytaj Supportera”. Zatrzymanie to osobny przycisk
   **i skrót Ctrl+Shift+X** — zatrzymać musi się dać także wtedy, gdy mysz jest zablokowana albo zajęta grą.
4. Każde miejsce do kliknięcia ma pole trafienia **co najmniej 28 px wysokości i 44 px szerokości**
   (linki 13–14 px dostają padding; tekst może być mniejszy niż pole trafienia). Gracz klika zmęczony,
   jedną ręką na mapie — mały link to chybiony klik w grę.
5. Z każdego stanu jeden klik w „Zwiń” zostawia sam mały pasek (karta klucza ma „Później”). Nic nie wisi nad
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
| Zwój, dół | B−188, a z kartą zgody w pasku o jej wysokość wyżej | y ≤ 892 | y ≤ 1012 |
| Zwój, wysokość | treść, maks. 360, a pod gotową odpowiedź tyle, ile trzeba (niżej); z kartą zgody mniej, ale min. 160 | y 532–892, najwyżej 80–892 | y 652–1012, najwyżej 80–1012 |
| Karta naprawy (zwój zamknięty) | S×72 nad linią zmian | y 820–892 | y 940–1012 |
| Karta klucza | S×224, dół na B−96 | y 760–984 | y 880–1104 |

- **Okno dopasowuje się do odpowiedzi (od 30.12.2026).** W poleceniu dla modelu nie ma limitów długości, więc
  dostosowuje się okno. Gdy odpowiedź jest gotowa, zwój rośnie w górę, aż widać ją całą. Dopiero gdy wysokości nie
  starcza, robi się szerszy: 420, 500, najwyżej 600 px, bo szerszy niż 340 zachodzi na okno wydarzenia. Dłuższa
  odpowiedź się przewija. Dopóki odpowiedź powstaje, okno ma 340×360 (u testera 420×480) i stoi w miejscu; potem
  powiększa się raz. Następne pytanie wraca do małego okna. Wcześniejsze tury nie powiększają okna, są wyżej do przewinięcia.
  Gdy gracz przewinął do wcześniejszej tury i ją czyta, okno czeka, aż wróci do nowej. Podpowiedź pod polem i dłuższe
  pytanie w polu nie zmieniają szerokości. Kto przewinął nową odpowiedź jeszcze w trakcie pisania, po powiększeniu widzi
  to samo miejsce. Także przy przeciągniętym pasku okno nie zakrywa górnego paska gry (data, pauza).
- **„−” i „+”** w nagłówku rozmowy: „−” przechodzi na stałą, mniejszą wielkość (500×620, 420×480, 340×360, 300×280),
  zawsze niższą niż to, co widać. „+” idzie z powrotem, a za 500×620 jest znów okno dopasowane (podpowiedź „Dopasuj okno do odpowiedzi”). Wybór pamięta `ui.json`.
  Kto w starszej wersji sam powiększył okno, dostaje dopasowane; kto je zmniejszył, zostaje przy swoim.
- Od centralnego okna wydarzenia (kończy się ok. x≈1230) dzieli nas ~6 px. **Przed kodowaniem** mierzymy
  stałe (620/344/80/96, okno wydarzenia) na zrzutach przy 1920×1080 i 1920×1200; trzymamy je w jednym
  module `eu4_supporter/ui/geometry.py`.
- Gdy pas jest węższy niż S+20: S = szerokość pasa − 20, minimum 300 (tekst przełącznika może wtedy
  przejść na `…`). Okien gry węższych niż 1264 px nie obsługujemy.
- Gry nie ma: wstęga stoi w prawym dolnym rogu obszaru roboczego głównego monitora, 16 px od krawędzi,
  jako zwykłe okno (nie zawsze na wierzchu).
- Pasek przeciągnięty na górę ekranu: rozmowa stoi pod nim. Nad paskiem staje, gdy ma tam 440 px (rozmowa razem
  z największą kartą zgody) albo więcej miejsca niż pod nim.

**Okna.** Wstęga (pasek główny z linią i rzędami nad nią), zwój, karta naprawy i karta klucza to osobne okna:
`Qt.Tool | FramelessWindowHint | WindowStaysOnTopHint | WindowDoesNotAcceptFocus`, `WA_TranslucentBackground`,
`WA_ShowWithoutActivating`, natywnie `WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW` (brak przycisku na pasku zadań).
Flagi są stałe: ich zmiana w Qt zakłada okno od nowa i gubi jego miejsce nad grą. Okno ma rozmiar treści, więc
myszka poza oknami trafia do gry. Zwój zmienia wysokość skokowo z zakotwiczonym dołem; animujemy tylko krycie.

**Nigdy pod grą.** Co 500 ms i przy każdym pokazaniu sprawdzamy kolejność okien. Gdy gra leży nad nami, podnosimy
nasze okna bez zabierania fokusu i zapisujemy w logu „Pasek nie leżał nad grą, poprawiam kolejność okien”. Dobrej
kolejności nie ruszamy. Gra zminimalizowana albo wczytywana nie ma wymiarów, więc zostają ostatnie znane.

**Widoczność.** Okna chowa tylko program na monitorze gry albo zminimalizowanie gry. Klik w coś na drugim monitorze
niczego nie chowa (skróty klawiszowe i tak są wtedy wolne dla tamtego programu). Moment, w którym Windows nie podaje
żadnego okna na wierzchu, nic nie zmienia. Ikona w zasobniku jest zawsze, a „Pokaż Supportera” przywraca pasek
razem z grą, gdy zasłania ją inny program.

**Pełny ekran = Supporter niewidoczny.** Okna nakładki nie pokażą się nad grą w trybie pełnoekranowym
(exclusive fullscreen). To najgorszy możliwy błąd dla Zbyszka: program „nie działa” i nic nie mówi. Przy starcie
UI czyta (tylko odczyt) `Dokumenty/Paradox Interactive/Europa Universalis IV/settings.txt`; gdy `fullScreen=yes`
i `borderless=no`, pokazuje raz na sesję powiadomienie z zasobnika (`QSystemTrayIcon.showMessage`, widać je
nad grą): „Nie widzisz Supportera? W EU4 ustaw: Ustawienia → Grafika → Okno bez ramki.” Brak pliku albo
inne klucze → nic. **Do sprawdzenia pierwszego dnia:** nazwy kluczy w `settings.txt` EU4 1.37.5.

## 2a. Mały pasek (obowiązuje od 27.12.2026)

- **W spoczynku** widać tylko pasek 184×52: pieczęć „S” i złoty „Zapytaj” (z kluczem OpenAI: mikrofon i podpis
  „głosem · F8”; bez niego podpis „Ctrl+Shift+A”). Linia zmian pojawia się nad nim, gdy jest co powiedzieć,
  i znika po 8 s (odpowiedź i błąd po 30 s, wtedy na pieczęci zostaje złota kropka). Gdy mysz stoi na pasku, linia
  czeka. Rozwinięty pasek ma 340 px i rośnie w stronę środka ekranu, więc przycisk nie ucieka spod kursora. Pod
  otwartą rozmową pasek ma jej szerokość.
- **„Zwiń”** (60×40, obrys) stoi w rozwiniętym pasku zawsze, po stronie przeciwnej niż złoty przycisk, żeby drugi
  klik w mikrofon nigdy go nie trafił. Jeden klik z każdego stanu zostawia sam pasek 184×52. Praca, głos, słuchanie
  i czekająca zgoda trwają dalej. To samo robią: Esc w polu, Alt+F4 na rozmowie i karcie naprawy, link „Zwiń” na
  karcie naprawy i Ctrl+Shift+A bez głosu przy otwartej rozmowie.
- **Zwinięty pasek sam się nie rozwija**: odpowiedź i błąd dają złotą kropkę na pieczęci (głos i tak czyta), postęp
  i stan gry nie dają nic. Rozwija go gracz (mikrofon, F8, pieczęć) i jeden wyjątek: nowa karta zgody, bo zadaje
  pytanie i wstrzymuje kolejkę. Po uruchomieniu Supporter jest rozwinięty; zwinięcia nie zapisujemy.
- **Przesuwanie:** pasek złapany w dowolnym miejscu (także za przycisk) albo rozmowa złapana za nagłówek idą za
  myszą, na drugi monitor też. Wszystkie widoczne okna jadą sztywno razem, a strona, po której stoi rozmowa,
  ustala się po puszczeniu. Trzy kropki przy pieczęci mówią, że da się złapać. Ruch poniżej 8 px to nadal klik.
  Miejsce pamięta `ui.json` (`bar`: monitor i ułamek wolnego miejsca, więc działa przy każdej rozdzielczości).
- **Pieczęć** otwiera rozmowę z polem do pisania, drugi klik zwija. Gdy zwinięta czeka karta zgody, pierwszy klik
  pokazuje ją. Złota kropka = coś czeka: odpowiedź, błąd albo zgoda.
- **Złoty „Zapytaj”** = mówienie (stan 4a). Z tekstem w otwartym polu wysyła ten tekst. Bez klucza OpenAI
  otwiera pisanie.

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
za mało na przycisk awaryjny. Klik w tekst linii → zwój: odpowiedź, jeśli linia mówi „Cała odpowiedź”,
w innym razie rozmowa. Linki w linii („Ucisz”) mają pole trafienia na całą wysokość, min. 64 px.

**Zwój (340 px i więcej × treść, p. 1), od góry:**
1. Nagłówek 36 px, za który też można przeciągnąć. W rozmowie: z lewej link „Nowa rozmowa”, z prawej „−”, „+” i „Ustawienia”.
   W ustawieniach: z lewej „‹ Wróć do rozmowy”, z prawej tytuł widoku (Georgia Bold 15 px). Chowa „Zwiń” na pasku.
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
| 3 | Spoczynek | wstęga (linia zmian zwija się po 8 s) | „Zapytaj Supportera” | nie |
| 4 | Pisanie | wstęga + zwój | „Zapytaj Supportera” | tak (pole) |
| 5 | Supporter działa | wstęga + zwój, jeśli otwarty | „Zapytaj Supportera” (+ mały „Zatrzymaj”) | nie |
| 6 | Pytanie w kolejce | jak 5 | jak 5 | nie |
| 7 | Zatrzymany | wstęga + zwój | „Zapytaj Supportera” | nie |
| 8 | Odpowiedź (rada, zmiany, źródła, wyszukiwanie Google) | wstęga z odpowiedzią albo zwój | „Zapytaj Supportera” | nie |
| 8a | Zgoda na zmiany w grze | wstęga z kartą zgody + zwój, jeśli otwarty | „Zrób to” | nie |
| 9 | Wydarzenie rozstrzygnięte automatycznie | wstęga (linia + plakietka) | „Zapytaj Supportera” | nie |
| 10 | Wydarzenie, gdy wybiera gracz | wstęga | „Zapytaj Supportera” | nie |
| 11 | Przełączenie „Wydarzenia” | wstęga | „Zapytaj Supportera” | nie |
| 12 | Zmiany w grze (dziennik) | wstęga + zwój | „Zapytaj Supportera” | nie |
| 13 | Błąd pytania / połączenia / klucza | wstęga + karta naprawy albo karta w turze | jeden przycisk naprawy | nie |
| 14 | Ustawienia (głos, zapis rozmów, klucze, przyciski, pamięć kampanii) | wstęga + zwój | „Zapytaj Supportera” (każda zmiana zapisuje się od razu) | nie |
| 15 | Gra zasłonięta albo zminimalizowana | nic (zasobnik) | — | — |

Stan 6 z raw spec („Czeka na Twoją decyzję”) to dziś karta zgody (stan 8a). Stan 16 (chowanie przed dużymi oknami
gry) przeniesiony do „Później”: kontrakt nie zgłasza okien gry.

Zasada wspólna: na ekranie zawsze jest jeden wyróżniony (złoty) przycisk. Gdy widać kartę naprawy, kartę klucza albo
kartę zgody, „Zapytaj” przechodzi w obrys, ale dalej działa.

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
- Pytać można zawsze. Pod polem linijka: `no_game`/`menu` → „Gra nie działa. Odpowiem ogólnie.”;
  `no_input`/`suspended` → „Nie mogę sam otwierać okien. Otwórz to, o co pytasz.”
- **Każda karta naprawy ma z prawej górnej strony link „Zwiń”** (pole trafienia 64×28; Esc działa tak samo, gdy
  Supporter ma fokus). Zostaje sam mały pasek z kolorowym pierścieniem. Po następnym rozwinięciu tekst karty stoi
  w linii zmian z ` ›` (klik → karta wraca); sama nie wraca dla tego samego kodu w tej sesji. Powód: co-op to gra
  wieloosobowa, więc `suspended` będzie u gracza z co-opu stanem *zwykłym*, a karta 340×72 na stałe nad mapą
  to kara za granie.
- **UI nie zmienia ustawień Tongs ani Anvila** (decyzja właściciela) — tylko tekst instrukcji.

### Stan 3. Spoczynek
- Wstęga: pasek główny + linia zmian.
- Linia zmian: „Gotowy. Zapytaj, co wybrać.”
- Po 8 s bez zmian zostaje sam mały pasek (p. 2a), także przy tekście o stanie gry: pierścień pieczęci dalej mówi,
  że coś jest nie tak. Linia zostaje, gdy Supporter słucha, zapisuje pytanie, pracuje, mówi albo czeka na zgodę.
- Klik „Zapytaj” / Ctrl+Shift+A / F8 → stan 4a (bez głosu stan 4). Klik w pieczęć → stan 4.
- Bez prawego kliku i dwukliku.

### Stan 4. Pisanie
- Zwój otwiera się (krycie 0→1, 140 ms), fokus od razu w polu.
- Pusta rozmowa: linijka „O co chcesz zapytać? Mogę też sam coś ustawić w Twojej grze.” i pasek szybkich akcji.
- Enter albo „Zapytaj Supportera” (z tekstem w polu) wysyła. Pusty tekst: przycisk ustawia kursor **i**
  pokazuje pod polem na 3 s „Napisz pytanie tutaj albo kliknij przycisk nad polem.” (obrys pola mignie
  złotem). Klik bez żadnego widocznego skutku Zbyszek powtarza, aż się zdenerwuje.
- Klik w szybką akcję wysyła ją od razu (2 kliknięcia od gry), dymek gracza pokazuje etykietę
  („Ustaw kraj”), a rdzeń dostaje pełne polecenie.
- Po wysłaniu fokus natychmiast wraca do EU4; zwój zostaje otwarty bez fokusu.
- „Zwiń”, Esc albo klik w pieczęć zostawiają sam mały pasek i oddają fokus grze. Niewysłany tekst zostaje w polu.
- Rozmowa otwiera się na początku ostatniej odpowiedzi, a nie na jej końcu. Długa odpowiedź, która jeszcze płynie,
  też stoi na początku; gdy gracz przewinie, zostaje tam, gdzie przewinął.
- Shift+Enter = nowa linijka (pole rośnie do 3 linijek, potem przewija).

### Stan 4a. Pytanie głosem i odpowiedź na głos
- Klik w „Zapytaj”, stuknięcie F8 albo Ctrl+Shift+A: przycisk zmienia się w falę z kwadratem, linia mówi
  „Słucham… Powiedz pytanie.” i ma „Anuluj”. Rozmowa się nie otwiera, fokus zostaje w grze.
- Koniec wykrywa 1,5 s ciszy po ostatnim słowie. Drugi klik albo klawisz kończy od razu. Kto trzyma F8 dłużej
  niż 0,5 s, kończy puszczeniem i może robić dowolnie długie pauzy. 7 s bez słowa: „Nie słyszę Cię…”.
- Pytanie idzie od razu. Nad linią „Myślę… [Zatrzymaj]” stoi całe podyktowane pytanie, zawinięte w tyle linijek,
  ile trzeba, aż do odpowiedzi (nie „przez 6 s, ucięte”: zgłoszone z gry 27.12.2026), i link „Popraw” (zatrzymuje pracę
  i oddaje tekst do pola). Gdy w polu czeka zaczęty tekst, nowy się dopisuje i nic się nie wysyła.
- **Odpowiedź:** model zaczyna ją od `<glos>…</glos>` i sam wybiera jedno albo dwa zdania do powiedzenia
  (`agent/spoken.py`); gdy zapomni, Supporter czyta początek odpowiedzi. Po końcu tury to samo stoi nad linią, a linia
  ma „Ucisz” (także wtedy, gdy Supporter mówi, a jeszcze pracuje). Ucisza też Ctrl+Shift+X i nowe pytanie.
  Wyłącznik: Ustawienia → „Czytaj odpowiedzi na głos”.
- Wyjście z gry do innego programu, także na drugim monitorze, przerywa słuchanie. Nagranie do 30 s, tylko w pamięci.
- Bez klucza OpenAI nakładka w ogóle nie wspomina o głosie (bez wyszarzonego mikrofonu).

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
- Pieczęć złota, linia „Zatrzymałem się.” (8 s). Gdy Supporter zdążył coś zmienić, rdzeń przysyła
  `TurnStopped.message_pl` i nad linią stoi cała lista („Zrobione: … Tego nie zacząłem: …”), ta sama co w karcie tury.
- Zwój: lista kroków zostaje, na końcu „Zatrzymałem się na Twoją prośbę.”
- Pytanie zostaje w historii; ponowienie: „Wyślij jeszcze raz” (link 13 px pod dymkiem). Przerwane wykonywanie
  zmian nie ma tego linku: tekst „Zrób to” wysłany drugi raz nie jest zgodą na nic konkretnego.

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
- **Zwój zamknięty: odpowiedź stoi od razu nad paskiem**, cała, zawinięta w tyle linijek, ile trzeba. To zdania wybrane
  do powiedzenia (`Spoken`, do 900 znaków; głos czyta całość), a bez nich początek odpowiedzi do 400 znaków. Pod nią linia „Cała odpowiedź ›”: klik
  otwiera zwój na początku tej odpowiedzi (bez fokusu). Po 30 s zostaje mały pasek ze złotą kropką.
- **Przypomnienie** (`Reminder`): program sam sprawdza plany i progi co kilka sekund, także między pytaniami. Całe zdanie
  stoi nad paskiem przez 60 s (także przy otwartej rozmowie i Ustawieniach), do „Schowaj przypomnienie” albo do następnego
  pytania, i zostaje w rozmowie. Gdy pasek jest zwinięty albo czeka pytanie o zgodę, jest tylko w rozmowie, a na pieczęci
  świeci kropka. Na głos tylko przy włączonym czytaniu i gdy nikt nie mówi, a Supporter nie pracuje. Mówi o tym, co ma
  termin albo zaraz przepadnie, i o każdej rzeczy raz; kilka naraz to jedno przypomnienie.
- **Zapamiętałem** (`MemoryNote`): zdanie rdzenia bez zmian pod odpowiedzią na pasku i w karcie tury, z linkiem „Cofnij”.
  W rozmowie „Cofnij” ma tylko ostatnia tura; wcześniejsze ustalenia usuwa się w Ustawieniach. Tekst zmienia się
  dopiero, gdy rdzeń odpowie.
- Między akapitami i punktami odpowiedzi jest 8 px.
- Kolejne pytania trafiają do tej samej rozmowy; starsze tury wyżej. Maks. 50 tur w widoku (starsze usuwane).
- **„Nowa rozmowa”** → `AgentControl.new_conversation()`, kolejka zdjęta jak przy „Zatrzymaj”. Stare tury
  zostają na ekranie przygaszone, pod nimi separator i linijka: „Zacząłem nową rozmowę. Z poprzedniej zostaje to,
  co zapamiętałem.” Bez potwierdzenia: na ekranie nic nie ginie.
- **Inna kampania** (`ConversationReset`): to samo z tekstem rdzenia. Zdarzenie bywa spóźnione, więc pytanie, nad którym
  Supporter już pracuje, i te z kolejki należą do nowej rozmowy: nie szarzeją, a separator stoi przed nimi.

### Stan 8a. Zgoda na zmiany w grze
Supporter niczego nie zmienia, dopóki gracz się nie zgodzi. `ProposalShown` przychodzi tuż przed końcem tury, a karta
staje w pasku nad linią, gdy tura się skończy (nigdy w zwoju, bo mógłby ją przewinąć).
- **Karta:** „Mam to zrobić?”, każda zmiana w całości (numery od dwóch zmian), bursztynowa uwaga, gdy rdzeń ją da,
  złoty „Zrób to” i „Nie” (obrys, 100×36). „Zapytaj” w obrysie, szybkie akcje schowane. Linia: „Powiedz: zrób to,
  albo: nie.” (bez głosu „Czekam na Twoją decyzję.”) i „Dlaczego?” (otwiera wyjaśnienie, karta zostaje).
- **Przyciski działają po 0,7 s** od każdego pojawienia się karty i od zmiany jej treści: karta wyskakuje tam, gdzie
  gracz mógł właśnie w coś celować.
- **Głosem i na piśmie** rozstrzyga kod (`consent.py`), nie model, i tylko cała wypowiedź:

  | Gracz mówi | Skutek |
  |---|---|
  | „zrób to”, „dawaj”, „potwierdzam” | zgoda |
  | samo „tak” | zgoda, chyba że w odpowiedzi było inne pytanie (`plain_yes=False`): wtedy uwaga na karcie |
  | „nie”, „zostaw”, „anuluj” | odmowa |
  | „ok”, „dobra”, „rozumiem” | uwaga na karcie „Powiedz: zrób to, albo: nie.” |
  | cokolwiek innego | zwykłe pytanie; rdzeń sam zamyka propozycję |

  Zgoda liczy się tylko do karty, którą było widać, gdy gracz zaczął mówić. Zwinięta, młodsza niż nagranie albo
  podmieniona karta daje uwagę, nie zgodę. „Wyślij jeszcze raz”, szybka akcja i tekst dopisany do szkicu nigdy nie są
  zgodą.
- **Po zgodzie** tura „Zrób to” działa jak każda inna, a na końcu nad linią stoi pełna lista, co zmienił.
- **Najpierw trzeba zatrzymać grę:** wraca ta sama karta z uwagą rdzenia. To wskazówka, nie błąd: bez czerwieni i bez
  „Wyślij jeszcze raz”.
- **Odmowa** („Nie”, „Zatrzymaj” albo Ctrl+Shift+X, gdy nic nie pracuje): „Dobrze, niczego nie zmieniam.” (8 s). Gdy
  Supporter akurat mówi, pierwsze Ctrl+Shift+X tylko go ucisza. „Zwiń” to nie „Nie”: propozycja czeka, na pieczęci jest
  złota kropka.
- **Kolejka czeka** na decyzję, bo następne pytanie skasowałoby propozycję.
- Rdzeń zamknął propozycję z powodem (inna kampania, inny stan gry): „Niczego nie zmieniłem.” i cały powód nad linią
  przez 15 s.

> Stany 9, 11 i 12 (automatyczne wydarzenia, przełącznik, dziennik „Zmiany w grze”) zostały usunięte z nakładki
> 26.12.2026; opis niżej jest historyczny. Klik w pieczęć albo linię otwiera rozmowę. Domyślne przyciski: „Co wybrać?”,
> „Którego doradcę?”, „Co teraz?”.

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
  Pieczęć czerwona do następnego pytania. Zwój zamknięty → linia zmian pokazuje `message_pl ›` przez 30 s, potem
  zostaje mały pasek z czerwonym pierścieniem i kropką.
- Gdy `message_pl` dotyczy klucza (zawiera „klucz”, np. „Klucz Claude nie działa. Wklej nowy klucz.”) —
  zamiast „Wyślij jeszcze raz” przycisk „Wklej nowy klucz” → od razu bierze klucz ze schowka i pokazuje wynik
  w Ustawieniach, w rozwiniętym wierszu kluczy.
  Po zapisaniu nowego klucza linia: „Klucz zapisany ✓ · Wyślij jeszcze raz” (pytanie nie ginie).
- **Błąd stanu (`StatusChanged` `offline` / `api_error`):** karta naprawy (S×72, czerwony pasek, jedna
  linijka `message_pl`, złoty przycisk „Spróbuj ponownie” → `retry_connection()`, link „Zwiń” jak
  w stanie 2); główny przycisk w obrysie.
- **Bez automatycznych ponowień.** Pytanie nigdy nie ginie: zostaje w turze z „Wyślij jeszcze raz”.
- Szczegóły (`detail`, wyjątki) tylko do logu `data_dir()/logi`; na ekran nigdy.

### Stan 14. Ustawienia
Widok zwoju „Ustawienia”: jedna kolumna, bez zakładek i bez „Zapisz”, każda zmiana działa od razu i pokazuje wynik
obok. Przewija się dopiero, gdy pamięć kampanii jest długa albo wiersz rozwinięty. Wejścia: „Ustawienia” w nagłówku rozmowy (2 kliknięcia od gry), zasobnik.
1. **„Czytaj odpowiedzi na głos”** (tylko z kluczem OpenAI).
2. **„Zapisuj rozmowy na tym komputerze”**; link „Otwórz folder z rozmowami” dopiero po zaznaczeniu. W wersji testowej
   zapis działa zawsze: zamiast pola jest o tym zdanie w Ustawieniach i na początku pustej rozmowy.
3. **„Klucze: zapisane ✓ ›”** i z prawej **„Wklej nowy klucz”**: od razu bierze klucz ze schowka, program sam rozpoznaje,
   czyj to klucz, a wynik stoi zaraz pod wierszem. Klik w wiersz rozwija stan każdego klucza, link „Skąd wziąć główny
   klucz? (otworzy stronę)” i „Usuń” przy kluczach rad graczy. Bez głównego klucza wiersz mówi „Brak głównego klucza”,
   ma czerwony pasek i jest rozwinięty od razu.
   - Rozpoznawanie po `clean_key()`: `sk-ant-…` → główny (`credentials.looks_like_api_key`,
     `AgentControl.save_api_key`); inne `sk-…` → OpenAI; pozostałe, które przechodzą
     `community.credentials.looks_like_key("gemini", …)` i mają ≥ 30 znaków → Gemini (zapis
     `community.credentials.save_key`, obecność przez `load_key(...) is not None` — wartość od razu
     zapominana; usunięcie `delete_key`).
   - Wyniki: „Główny klucz zapisany ✓.” / „Klucz OpenAI zapisany ✓. Rady graczy zadziałają po ponownym
     uruchomieniu Supportera.” Błędy: „W schowku nie ma klucza…”, „Nie rozpoznaję tego klucza…”, ucięty główny jak
     w stanie 1 (z liczbą znaków).
   - „Usuń” klucza jest nieodwracalne (cofnięcie wymagałoby trzymania klucza w pamięci UI — nie wolno), więc
     potwierdza się w miejscu i nazwą skutku: po kliknięciu link zamienia się na „Usuń klucz na zawsze” (czerwony,
     5 s, potem wraca), drugi klik usuwa. Wynik: „Usunąłem klucz OpenAI.”
   - Klucza nigdy nie widać na ekranie, a schowek czytamy tu tylko po kliknięciu „Wklej nowy klucz”.
4. **„Przyciski w rozmowie: 3 ›”** — klik rozwija listę: etykieta i „Usuń”. Po usunięciu w miejscu wiersza „Usunąłem:
   Co teraz? · Cofnij” (8 s, `QuickActions.restore(action, index)`). Pod listą „Przywróć domyślne przyciski” (wynik
   „Przywróciłem 2 przyciski.” albo „Wszystkie domyślne już są.”). Nowy przycisk dodaje się w rozmowie („Zapisz jako
   przycisk”).
5. **„Co pamiętam o tej kampanii”** — ustalenia z graczem (`MemoryChanged`), najnowsze na górze, z datą z gry i „Usuń”.
   Usunięte zostaje w tym samym miejscu przygaszone: „Usunąłem: „…”” z „Cofnij”. Pusto: „Jeszcze nic. Powiedz mi na
   przykład: zapamiętaj, że chcę unii z Litwą.” Bez kampanii: „Pokażę to, gdy zobaczę Twoją kampanię w EU4.”
6. **„O czym Ci przypomnę”** — czynne plany (`plans.py`): „Wojna z Granadą, od 1 września 1447” z „Usuń”, a po usunięciu
   „Cofnij” w tym samym miejscu. Bez planów całej części nie ma.

Blokady myszy w Ustawieniach już nie ma: gracz nie umiał ocenić, co wybrać, a bez niej ruch myszą może zepsuć
kliknięcie Supportera. Klucz `mouse_lock` w `ui.json` zostaje, domyślnie włączony, a UI przepisuje go bez zmian (kto
wcześniej wyłączył blokadę, dalej ma ją wyłączoną).

**Domyślne szybkie akcje** (UI dosiewa je raz, gdy pliku `szybkie-akcje.json` jeszcze nie ma; kolejność):
- „Ustaw kraj” — „Ustaw mój kraj na start gry: alerty, rywale, doradcy, Sejm, stany, budżet i generałowie.
  Działaj sam, bez pytania. Na koniec napisz krótko, co ustawiłeś i dlaczego, najwyżej 6 punktów.”
- „Co teraz?” — polecenie z `quick_actions.DEFAULT_ACTIONS`.
- „Co byś wybrał?” — „W grze jest otwarte wydarzenie. Przeczytaj je i napisz krótko, którą opcję byś wybrał
  i dlaczego. Nie wybieraj jej sam.”

### Stan 15. Gra w tle
Gra zminimalizowana albo zasłonięta programem na jej monitorze: wszystkie okna ukryte. Klik w program na drugim
monitorze ich nie chowa. W obu przypadkach skróty są wyrejestrowane, a słuchanie przerwane. Praca i kolejka trwają.
Po powrocie wszystko wraca w tym samym stanie.

## 4. Teksty linii zmian według `StatusChanged`

| `code` | Co pokazuje UI | Pieczęć |
|---|---|---|
| `ready` | „Gotowy. Napisz, co mam zrobić.” (`texts.READY`, ten sam tekst co `READY_TEXT` rdzenia) | złota |
| `working` | ostatni `Progress`; bez niego „Pracuję w Twojej grze…” (= `WORKING_TEXT`); `BUSY_TEXT` → stan 6 | niebieska, puls |
| `no_key` | stan 1 | czerwona |
| `no_game`, `menu`, `no_input`, `suspended`, `unsupported` | `message_pl` rdzenia, stan 2 | szara / bursztyn |
| `offline`, `api_error` | `message_pl` rdzenia, stan 13 | czerwona |
| nieznany | `message_pl` rdzenia | bez zmiany |

Priorytet linii zmian (wyższy wygrywa): pytanie głosem → błąd → „Zatrzymuję się…” → mówienie („Ucisz”) → postęp pracy →
odpowiedź albo zgoda → potwierdzenia (8 s) → stan gry → „Gotowy”.

## 5. Integracja z rdzeniem (kontrakt)

- UI tworzy `SupporterRuntime(sink)` i woła wyłącznie metody `AgentControl`: `ask`, `stop`, `new_conversation`,
  `save_api_key`, `retry_connection`, `approve`, `decline`, `undo_memory`, `forget`, `remember`, `shutdown`.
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
- Zapis rozmów (Ustawienia → „Zapisuj rozmowy na tym komputerze”, domyślnie wyłączony, klucz `save_talks`): `data_dir()/rozmowy/RRRR-MM-DD.md`,
  pytanie, wersja polecenia, to, co powiedział, odpowiedź i wszystkie odczyty. Tylko na tym komputerze (`talk_log.py`).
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

Działanie: z głosem to samo co złoty przycisk (stan 4a). Bez głosu: zwój zamknięty (także gdy Supporter pracuje) →
otwiera zwój z kursorem w polu; zwój otwarty → zwija wszystko do małego paska i oddaje fokus grze. Skrót nigdy nie
zatrzymuje pracy.

**Skrót globalny Ctrl+Shift+X = Zatrzymaj** — ta sama mechanika `RegisterHotKey`, ale zarejestrowany tylko, gdy jest co
przerwać: Supporter pracuje, mówi albo czeka na zgodę (wtedy znaczy „nie”), i tylko przy EU4/Supporterze na pierwszym
planie. Działa bez myszy i bez fokusu — to wyjście awaryjne, gdy Supporter klika źle albo trzyma mysz. Czy jest
wolny, sprawdzamy raz, gdy Supporter połączy się z grą. Zajęty: linia „Skrót Ctrl+Shift+X jest zajęty. Zmień go ›”
prowadzi do wiersza „Zatrzymywanie: Ctrl+Shift+X · Zmień” w Ustawieniach, a przycisk w karcie tury traci dopisek
„(Ctrl+Shift+X)”. Po „Zmień” wystarczy nacisnąć literę (z Ctrl+Shift albo bez); zajęta: „Ctrl+Shift+Q jest zajęty. Naciśnij
inną literę.”, Esc zostawia stary skrót. Dopóki skrót jest zajęty, wiersz mówi „Zatrzymywanie: Ctrl+Shift+X nie działa,
zajął go inny program”. Litera w `ui.json`, klucz `stop_key`.

**F8 = pytanie głosem** (stuknięcie albo trzymanie, stan 4a) — `RegisterHotKey` mówi tylko o wciśnięciu, więc puszczenie sprawdzamy
co 30 ms przez `GetAsyncKeyState`. Zarejestrowany tylko z kluczem OpenAI i tylko wtedy, gdy na pierwszym planie
jest EU4 albo Supporter (także gdy gra nie działa: F8 bywa zajęty w innych programach). W oknach EU4 1.37.5
F8 nie jest używany (`interface/*.gui` ma F1 i F3–F6).

**Lokalne (gdy Supporter ma fokus):** Enter = wyślij; Shift+Enter = nowa linijka; Esc = „Zwiń” i oddaj fokus
(Esc nigdy nie przechodzi do EU4); Ctrl+V w polu klucza = wklej z czyszczeniem.
**Nie używamy:** pozostałych F1–F12, pojedynczych liter, Spacji, `, Ctrl+cyfr, Ctrl+Alt+litera (AltGr — polskie znaki),
Ctrl+Spacja. **Do sprawdzenia pierwszego dnia:** czy Ctrl+Shift+A i Ctrl+Shift+X są wolne w EU4 1.37.5
i czy nie przełączają układu PL/EN.

**Fokus.** Domyślnie Supporter nigdy nie trzyma fokusu. Okna przyjmują kliknięcia bez zabierania klawiatury
(`WS_EX_NOACTIVATE`; zwój obsługuje `WM_MOUSEACTIVATE` → `MA_NOACTIVATE` wszędzie poza polami tekstowymi).
Fokus bierzemy tylko: klik w „Zapytaj Supportera”, klik w pole (pytania albo klucza), Ctrl+Shift+A, F8, karta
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
| F8 zajęty | Klawisz F8 zajął inny program. Klikaj Zapytaj. | — |
| Głos: za krótko | Za krótko. Kliknij Zapytaj i powiedz pytanie. | — |
| Głos: cisza albo brak mikrofonu | Nie słyszę Cię. Sprawdź, czy mikrofon jest włączony. | — |
| Głos: nic nie zrozumiałem | Nie usłyszałem pytania. Powiedz je jeszcze raz. | — |
| Głos: zły klucz OpenAI | Klucz OpenAI nie działa. Wklej nowy › | klik otwiera klucze w Ustawieniach |
| Głos: brak środków | Na koncie OpenAI skończyły się środki. Napisz pytanie. | — |
| Czytanie na głos zawiodło | Nie mogę mówić na głos. Odpowiedź jest w rozmowie › | klik otwiera rozmowę |
| Link otwarty | Otworzyłem link w przeglądarce. Wróć do gry: Alt+Tab. | — |
| „Ok” zamiast zgody | Powiedz: zrób to, albo: nie. | „Zrób to”, „Nie” |
| Odmowa | Dobrze, niczego nie zmieniam. | — |
| Propozycja przepadła | Niczego nie zmieniłem. (nad linią powód z rdzenia) | — |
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
| 2 / 13 Co-op | schować kartę, która wisi nad mapą | „Zwiń” w rogu karty (to samo słowo co na pasku) | 1 | brak | pasek z kolorowym pierścieniem, klik w S przywraca tekst | ZALICZONY |
| 3–4 Pytanie | zapytać / zlecić | złoty „Zapytaj Supportera” — jedyny złoty, mówi, co zrobi | 2 + pisanie; bez pisania 2 (przycisk → szybka akcja) | brak | karta błędu z „Wyślij jeszcze raz”, pytanie zostaje | ZALICZONY |
| 5 Praca | zatrzymać | „Zatrzymaj” w linii zmian (96×28) — jedyny czerwony, przy opisie pracy; bez myszy Ctrl+Shift+X | 1 | brak | „Zatrzymuję się…” → czeka 1 s | ZALICZONY |
| 6 Kolejka | dopytać w trakcie | pole / „Zapytaj Supportera” — pole nigdy nie jest szare | 2 + pisanie | brak („Czeka w kolejce” mówi wprost) | „Mam już 5 pytań w kolejce.” → czeka | ZALICZONY |
| 0 Za dużo na ekranie | odsłonić mapę | „Zwiń” na pasku, w każdym stanie w tym samym miejscu | 1 | brak | klik w S przywraca | ZALICZONY |
| 7 Zatrzymany | zobaczyć, co zmienił | lista stoi nad linią „Zatrzymałem się.” | 0 | brak | — | ZALICZONY |
| 8a Zgoda | zgodzić się albo nie | jedyny złoty przycisk „Zrób to”, obok „Nie”, nad nimi pytanie „Mam to zrobić?” | 1 albo głos | brak | „Powiedz: zrób to, albo: nie.” | ZALICZONY |
| 8 Odpowiedź | przeczytać / otworzyć źródło | stoi nad paskiem; całość: „Cała odpowiedź ›” | 0; całość 1; źródło +1 | „Sugestie Google” → „Szukaj dalej w Google:” (nasz podpis nad widżetem) | „Otworzyłem link… Alt+Tab.” | ZALICZONY |
| 8 Przycisk | zapisać pytanie jako przycisk | „Zapisz jako przycisk” pod ostatnim pytaniem | 2 (link → Enter) | brak | „Mam 8 przycisków. Usuń któryś w Ustawieniach ›” → klika link | ZALICZONY |
| 9 Wydarzenia auto | sprawdzić wybór | 0 — linia „Sejm walny: wybrałem „…” ›” | 0; powód 1 | brak | „Nie udało się wybrać opcji. Zdecyduj sam w grze.” → wybiera sam | ZALICZONY*** |
| 10 Wydarzenia ręczne | poprosić o radę | „Co byś wybrał?” po otwarciu zwoju | 2 | brak | — | ZALICZONY |
| 11 Przełącznik | oddać wybory | „Wydarzenia: wybierasz Ty” z suwakiem — wygląda jak przełącznik, napis mówi, kto wybiera | 1 (+ Cofnij) | brak | — | ZALICZONY |
| 12 Dziennik | co zmienił w grze | pieczęć albo linia zmian | 1 | brak | — | ZALICZONY |
| 13 Błąd | naprawić | jedyny przycisk w karcie | 1 | teksty rdzenia: patrz p. 10 | ta sama karta → woła kolegę | ZALICZONY |
| 14 Ustawienia | dodać klucz rad graczy | „Ustawienia” w nagłówku → jedyny „Wklej nowy klucz” (nie musi wiedzieć, czyj to klucz) | 3 (S → Ustawienia → Wklej nowy klucz) | „OpenAI”, „Gemini” tylko po rozwinięciu wiersza kluczy | „Nie rozpoznaję tego klucza…” → kopiuje ponownie | ZALICZONY |
| 14 Pamięć | sprawdzić i usunąć, co zapamiętał | „Ustawienia” → „Co pamiętam o tej kampanii” | 3 (S → Ustawienia → Usuń) | brak | „Cofnij” w tym samym miejscu | ZALICZONY |
| 0 Pełny ekran | zobaczyć Supportera | — (nic nie widać) | powiadomienie z zasobnika mówi, co przestawić w EU4 | „Okno bez ramki” → nazwa z menu EU4 | — | ZALICZONY z uwagą (wymaga sprawdzenia `settings.txt`) |

\* Konto Anthropic, doładowanie i utworzenie klucza dzieją się poza programem; tam Zbyszek zawoła pomoc.
Po stronie Supportera minimum: jedna linijka, jeden przycisk, który prowadzi tam, gdzie klucz jest, wklejanie
bez klikania i odporne na złamane linijki, wyjście „Później”. Naprawić resztę może tylko decyzja produktowa
(klucz od właściciela).
\*\* `MSG_NO_INPUT` ma dwie linijki i angielską nazwę opcji; do skrócenia po stronie `game/bridge.py`.
\*\*\* Zły wybór jest nieodwracalny; dziennik tylko go wyjaśnia.
Pełny zapis dla głównej czynności:
```
Test Zbyszka — pasek nad minimapą, czynność: zapytać głosem, przeczytać odpowiedź i wrócić do mapy
1. Pierwsze kliknięcie: złoty „Zapytaj głosem” — skąd wie: jedyny złoty przycisk, z mikrofonem, zawsze w tym samym miejscu
2. Kroki: 2 (otworzyć rozmowę, przewinąć) → 0 po odpowiedzi (stoi nad paskiem); „Zwiń” 1, z każdego stanu
3. Napisy, których mógłby nie zrozumieć: brak; „F8” to dodatek
4. Gdy coś pójdzie źle widzi: „Nie słyszę Cię. Sprawdź, czy mikrofon jest włączony.” — i wtedy: klika jeszcze raz
5. Wynik: ZALICZONY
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

- Widoku reguł/hooków agenta.
- „Cofnij” zmian w grze (jest pytanie przed zmianą, stan 8a), edycji ustawień Tongs/Anvila z paska.
- Automatycznych ponowień (pytań i wydarzeń); pokazywania kosztów i liczników (`community_usage()`).
- Chowania zwoju przed dużymi oknami gry, przełączania trybu okna EU4 za gracza (v1 tylko mówi, co
  przestawić), podpowiedzi przy pierwszym wydarzeniu.
- Historii rozmów między uruchomieniami, zmiany skrótu, motywu jasnego, innych języków, dwukliku, prawego kliku,
  zmiany rozmiaru okien.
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
- Alt+F4 na zwoju / karcie klucza / karcie naprawy = „Zwiń” / „Później” / „Zwiń” (wcześniej okno znikało,
  a koordynator myślał, że zwój jest otwarty).
