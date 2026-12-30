# Rady graczy z sieci: klucz OpenAI (i zapasowo Gemini)

Supporter umie sprawdzić, co o Twoim problemie piszą doświadczeni gracze: głównie Reddit r/eu4,
do tego wiki EU4 i forum Paradoxu. Robi to tani model OpenAI z wyszukiwaniem w sieci, ograniczonym
do tych trzech stron (robot Claude nie ma dostępu do Reddita). Wynik to kilka krótkich rad po
polsku z linkami.

Potrzebny jest do tego **klucz OpenAI** (rodzaj hasła do usługi). Klucz Gemini (Google) jest
opcjonalny: Supporter użyje go tylko wtedy, gdy OpenAI nie zadziała.

Dlaczego OpenAI, a nie Gemini (pomiar 10 grudnia 2026, te same 6 pytań w obu usługach):

| | OpenAI (gpt-6-luna) | Gemini (gemini-3.5-flash-lite) |
|---|---|---|
| Czas odpowiedzi | 4–7,6 s | 2–3,5 s |
| Koszt jednego pytania | ok. 0,011 USD (ok. 13 tys. tokenów wejścia, 1 wyszukiwanie) | ok. 0 w darmowej puli 5000 wyszukiwań/mies. |
| Źródła | tylko prawdziwe wątki r/eu4 | różne strony, czasem w ogóle nie szuka |
| Gdy nic nie ma | uczciwie mówi „nic nie znalazłem” | bywa, że odpowiada z pamięci |
| Rady | konkretniejsze, z numerem patcha | ogólniejsze |

Stan opisu: 10 grudnia 2026. OpenAI i Google często zmieniają cenniki, więc sprawdź aktualne
warunki na ich stronach.

## 1. Utwórz klucz OpenAI

1. Wejdź na <https://platform.openai.com/api-keys> i zaloguj się.
2. Kliknij **Create new secret key** (Utwórz nowy klucz). Skopiuj klucz od razu: później strona
   go już nie pokaże. Nikomu go nie pokazuj i nie wklejaj na czacie.
3. OpenAI nie ma darmowego planu: w **Billing** doładuj konto (np. 5 USD wystarczy na kilkaset
   pytań). Warto tam też ustawić miesięczny limit wydatków.

## 2. Zapisz klucz w Supporterze

Otwórz PowerShell w folderze Supportera (`atlas-eu4`) i wpisz:

```powershell
.\.venv\Scripts\python.exe -m eu4_supporter.community setup openai
```

Wklej klucz (prawy przycisk myszy albo Ctrl+V) i naciśnij Enter. **Znaków nie widać**, tak ma być.
Klucz trafia do Menedżera poświadczeń Windows (pozycja „EU4 Supporter”, konto „openai”),
nie do żadnego pliku.

## 3. Sprawdź, czy działa

```powershell
.\.venv\Scripts\python.exe -m eu4_supporter.community check openai
```

To jedno małe, prawdziwe wyszukiwanie („Poland opening rivals 1444”, ok. 1 centa). Dobry wynik
wygląda tak:

```
OK: openai / gpt-6-luna, źródeł: 2
  1. Poland opening guide
  2. Poland rivals 1444
```

Możesz też zadać własne pytanie:

```powershell
.\.venv\Scripts\python.exe -m eu4_supporter.community ask "jakich rywali wybrać na start" --country POL
```

`ask` najpierw sprawdza pamięć (punkt 4a), więc to samo pytanie drugi raz nic nie kosztuje.
`--fresh` pomija pamięć i szuka od nowa (płatnie).

## 4. Ile to kosztuje

- Jedno wyszukiwanie OpenAI kosztuje około 1 centa (10 USD za 1000), do tego tekst: przy
  gpt-6-luna 0,10 USD za milion tokenów wejścia i 0,50 USD za milion tokenów wyjścia. Zmierzone
  10 grudnia 2026: średnio ok. **0,011 USD za pytanie** (1 wyszukiwanie, ok. 13 tys. tokenów).
- Na jedno pytanie Supporter pozwala najwyżej na 3 wyszukiwania (twardy limit `max_tool_calls`),
  czyli do około 3 centów plus tekst.
- Dopytanie w tym samym wątku (punkt 4b) wysyła jeszcze raz poprzednią rozmowę jako tokeny
  wejścia (kilkanaście tysięcy, ok. 0,2 centa), a szuka tylko wtedy, gdy model uzna, że musi.
- Supporter wypisuje przy `ask` **szacunkowy** koszt pytania; prawdziwy rachunek jest tylko na
  <https://platform.openai.com> (Usage).

Inny model OpenAI możesz wybrać bez zmiany kodu, zmienną `SUPPORTER_OPENAI_MODEL`.

## 4a. Pamięć odpowiedzi: to samo pytanie drugi raz nic nie kosztuje

Supporter ma rady graczy jako własne narzędzie. W grze najpierw widać „Sprawdzam w pamięci…”,
a „Pytam społeczność (Reddit, wiki)…” dopiero wtedy, gdy pamięć nic nie ma i idzie płatne
wyszukiwanie. Narzędzie pojawia się tylko wtedy, gdy zapisany jest klucz OpenAI albo Gemini; nowy
klucz działa po ponownym uruchomieniu Supportera. Przed każdym płatnym wyszukiwaniem Supporter
sprawdza pamięć:

1. **To samo pytanie** (bez względu na wielkość liter, polskie znaki i interpunkcję), ten sam kraj
   i ta sama wersja gry (teraz 1.37.5): odpowiedź z pliku
   `%LOCALAPPDATA%\EU4 Supporter\wiedza\cache\odpowiedzi.jsonl`. Pamięć obowiązuje, dopóki gra ma
   tę samą wersję; po aktualizacji gry pytanie idzie do sieci od nowa. Dodatkowo surowa odpowiedź
   z tej pamięci wygasa po roku (bezpiecznik: zawiera tymczasowe linki Google i tekst sprzed
   sprawdzenia w plikach gry; notatki takiego limitu nie mają).
2. **Podobne pytanie** („Kogo wybrać na rywali Polską?” i „jacy rywale dla Polski na start”):
   notatka z bazy wiedzy z tagiem `spolecznosc`, zapisana przy tej samej wersji gry. Pytanie o inny kraj albo
   inny temat („rywale Francji”) idzie do wyszukiwarki. Dopasowanie jest celowo ostre, bo błędne
   trafienie to rada dla innego kraju: krótkie pytania muszą się zgadzać we wszystkich słowach
   treści („Kiedy rozwiązać Rzeczpospolitą?” nie trafia w „Kiedy utworzyć…”), liczby i nazwy
   krajów co do jednej („rywale w 1600” nie trafia w rady na start), a pytanie bez kraju trafia
   w notatkę kraju tylko wtedy, gdy ten kraj nazywa.

Pamięć i notatki zapisane przez `harvest` w osobnym oknie Supporter widzi od razu, bez restartu.

Każda odpowiedź ze źródłem z Reddita, wiki EU4 albo forum Paradoxu sama trafia do notatek
(półka „rady graczy”, status „do sprawdzenia”, rodzaj „strategia”, pewność „do sprawdzenia”, chyba
że dwa niezależne wątki mówią to samo), a potem jest sprawdzana w plikach gry (punkt 4c).
YouTube, fandom, namu.wiki, eu4db czy Steam są w odpowiedzi oznaczone jako słabe źródła
i nie liczą się jako potwierdzenie. Gdy model odpowie bez wyszukiwania (zdarza się Gemini i wtedy
potrafi zmyślać; OpenAI przy pierwszym pytaniu musi szukać), Supporter pyta drugi raz z nakazem
szukania; jeśli dalej nie ma źródeł, odpowiedź jest oznaczona „BEZ ŹRÓDEŁ” i **nie** trafia ani
do pamięci, ani do notatek.

Rady o wymaganiach decyzji trzeba sprawdzać w plikach gry. W teście odpowiedź o Rzeczpospolitej
pomieszała prowincje z dwóch decyzji (polskiej i litewskiej) i pominęła stabilność oraz warunki
dla Litwy, mimo pewności „prawdopodobne” (dwie strony wiki). Dlatego Supporter robi to teraz sam
(punkt 4c).

## 4b. Dopytania: rozmowa z badaczem jak z trybem AI w Google

Supporter może dopytać badacza w tym samym wątku, gdy pierwsza odpowiedź jest ogólna, sprzeczna
albo nie pasuje do Twojej sytuacji (np. „A co, jeśli Moskwa jest już w sojuszu z Litwą?”).

- Każde badanie ma krótkie id (np. `r-3f9a`), które widzi tylko Supporter. Na jedno pytanie
  wyjściowe przypadają najwyżej **3 dopytania** w rozmowie; potem trzeba zadać inne pytanie.
  Zadanie tego samego (albo podobnego) pytania jeszcze raz nie daje nowych dopytań.
- Przy OpenAI dopytanie idzie w tym samym wątku po stronie OpenAI: model ma w kontekście wyniki
  poprzedniego wyszukiwania i **zawsze** szuka ponownie pod nowe pytanie (`tool_choice: required`,
  ok. 0,012 USD za dopytanie). Przy `auto` szukał w 1 z 4 dopytań, a te bez szukania były
  niepełne albo błędne, więc tańsza wersja nic nie dawała. Jeśli mimo to nie szukał,
  licznik wyszukiwań się nie zmienia. Gdy przy tym nie
  cytuje żadnej strony, to są jego własne wnioski: Supporter pokazuje je z dopiskiem, że źródła są
  z poprzedniego badania i ich nie potwierdzają, i **nie zapisuje** ich w notatkach ani w pamięci.
  Pomiar 10 grudnia 2026: takie dopytanie („Czy da się przed technologią administracyjną 10?”)
  dało błędne „nie”, choć gra pozwala na 8 po wydarzeniu „Negotiations of Lublin”.
- Gemini nie ma wątków po swojej stronie: Supporter wysyła mu poprzednie pytania i odpowiedzi
  jako tekst (najwyżej ok. 3000 znaków) razem z dopytaniem. Tak samo, gdy OpenAI nie zna już
  poprzedniej odpowiedzi.
- Dopytania mają własną pamięć (pytanie wyjściowe + wszystkie dopytania w wątku + kraj + patch)
  i trafiają do notatek jak zwykłe rady; tytuł notatki zaczyna się od ostatniego dopytania
  („… (dopytanie do: pytanie)”), a linia „Pytanie:” ma postać „pytanie → dopytanie”.
- Wątki (id badań i limit dopytań) żyją do „Nowej rozmowy” albo zamknięcia Supportera
  (najdłużej 12 godzin). Pamięć odpowiedzi i notatki zostają.
- Supporter nie dopytuje, gdy coś robi w grze, a Ty czekasz.

### Liczniki i limity

Plik `%LOCALAPPDATA%\EU4 Supporter\wiedza\uzycie_wyszukiwarki.json` liczy wyszukiwania
dziennie i miesięcznie (OpenAI i Gemini razem, także dopytania), tokeny i szacunkowy koszt w USD
(to szacunek; rachunek jest w konsoli dostawcy).

- Od **1400** wyszukiwań dziennie Supporter odmawia nowych pytań do jutra (zapas przed twardym
  limitem Google 1500 dziennie na projekt; przy OpenAI to po prostu bezpiecznik kosztów). Pamięć
  i notatki działają dalej.
- Przy OpenAI liczy się wywołanie wyszukiwania (za nie OpenAI pobiera opłatę), nawet gdy model
  wpisał w nim kilka zapytań naraz. Przy Gemini liczy się każde zapytanie do Google.
- Liczą się też wyszukiwania odpowiedzi „nic nie znalazłem” (są opłacone) i `check`.
  Nie liczą się zapytania przerwane po 30 s, bo nie wiadomo, ile wyszukiwań zdążyły zrobić.
- Po **5000** wyszukiwaniach w miesiącu (darmowa pula Gemini) pytania dalej idą, ale Supporter
  dopisuje jedną linijkę o dodatkowym koszcie.
- Sprawdzanie rad w plikach gry (punkt 4c) ma osobne pola: `verify_calls` (wywołania modelu),
  `verify_tokens`, `verify_usd`. Nie liczy się do wyszukiwań ani do limitu 1400 dziennie.

### Rady na zapas, zanim zaczniesz kampanię

```powershell
.\.venv\Scripts\python.exe -m eu4_supporter.community harvest --country POL --topics "rywale,idee,otwarcie,unie,rzeczpospolita,sejm,stany" --dry-run
.\.venv\Scripts\python.exe -m eu4_supporter.community harvest --country POL --topics "rywale,idee,otwarcie,unie,rzeczpospolita,sejm,stany" --max-searches 40
```

Pierwsze polecenie (`--dry-run`) nic nie kosztuje: pokazuje pytania i to, które są już w pamięci.
Drugie zadaje 1–2 pytania na temat tą samą drogą co w grze i nie zaczyna pytania, które mogłoby
przekroczyć budżet wyszukiwań (domyślnie 40). Na jedno zapytanie rezerwuje 4 wyszukiwania (Gemini
bywa o 1 ponad prośbę o 3), a ponowną próbę po odpowiedzi bez wyszukiwania robi tylko wtedy, gdy
też mieści się w budżecie. Każdą nową notatkę od razu sprawdza w plikach gry (punkt 4c). Na końcu
wypisuje: zadane pytania, trafienia w pamięć, nowe notatki, zużyte wyszukiwania, szacunkowy koszt
i wynik sprawdzenia w plikach gry (ile notatek „sprawdzone w plikach”, „poprawione”, „do sprawdzenia”).

## 4c. Sprawdzanie rad w plikach gry

Po każdej nowej radzie zapisanej w notatkach Supporter sprawdza ją w plikach zainstalowanej gry
(`D:\Gry\Steam\steamapps\common\Europa Universalis IV` albo tam, gdzie Steam ją zainstalował).
Szczegóły półek i statusów: [docs/knowledge-base.md](knowledge-base.md).

1. Tani model dzieli radę na trzy rodzaje zdań: **fakty** (liczby, warunki, koszty, modyfikatory, nazwy),
   **stan** Twojej kampanii (rozejmy, kwoty, daty) i **porady** („dbaj o relacje z Litwą”). Dalej idą tylko fakty.
   Zdania o stanie kampanii znikają z notatki, a porad w plikach gry nie ma: ich wagę widać po liczbie źródeł.
2. Supporter **na Twoim komputerze** szuka tych nazw w plikach gry (`common/`, `decisions/`,
   `missions/`, `events/`, `history/`), od angielskich nazw z gry do definicji w skryptach, i wybiera
   najwyżej ok. 20 000 znaków fragmentów, całymi blokami. Bez wyszukiwania w sieci.
3. Mocniejszy model ocenia każdy fakt **tylko na podstawie tych fragmentów**: „zgodne”,
   „sprzeczne” (z poprawną wartością i miejscem `plik:linia`) albo „nie znalezione”. Werdykt
   bez linii, która naprawdę była w pokazanych fragmentach, Supporter odrzuca: model nie może
   oceniać z pamięci.
4. Status notatki: **sprawdzone w plikach** (wszystkie fakty zgodne),
   **poprawione** (coś było sprzeczne: błędne linie dostają dopisek „[sprzeczne z plikami gry — patrz
   Poprawka N]”, nic nie jest usuwane, a na końcu rady pojawia się sekcja „Poprawka z plików gry:”
   z poprawną wartością i `plik:linia`), **porada** (nie ma w niej faktów), inaczej **do sprawdzenia**. Poprawne fakty trafiają też do
   osobnych notatek z półki „fakty z plików gry” (bez duplikatów po tytule).

W grze sprawdzanie idzie **w tle**: rada wraca do Supportera od razu (z dopiskiem, że liczby są
jeszcze sprawdzane), a następne wyszukanie tej rady pokazuje już status i poprawkę. `harvest`
i `ask` w konsoli sprawdzają od razu, przed wypisaniem wyniku.

Pomiar na żywo 10 grudnia 2026, jeszcze bez podziału na trzy rodzaje (gpt-6-luna, pliki gry 1.37.5): rada „Rzeczpospolita przy technologii
administracyjnej 12, rdzenne Kraków, Warszawa, Gdańsk, targ za 50 dukatów” dostała status
„poprawione”: technologia 10 (8 po fladze z wydarzenia), brakujący Marienburg i targ za 100 dukatów,
każde z `plik:linia`; ok. 12 s w tle, ok. 0,001 USD. Model bywa niedeterministyczny w doborze słów do
szukania: w jednej z dwóch prób warunki decyzji wyszły „nie do sprawdzenia” (status nadal uczciwy).

Model do sprawdzania:

- z kluczem Claude (konto `anthropic` w Menedżerze poświadczeń) **Claude Haiku** (`claude-haiku-5-5`) dzieli radę na
  fakty, stan kampanii i porady, a **Claude Sonnet** (`claude-sonnet-5-6`) ocenia fakty; bez niego oba kroki robi
  **OpenAI** z modelem `gpt-6-luna` (ten sam klucz co do rad graczy). Bez żadnego z nich rada zostaje „do sprawdzenia”.
- Inny model: zmienna `SUPPORTER_VERIFY_MODEL` (nazwa `claude-…` wybiera Claude, gdy jest klucz,
  każda inna to model OpenAI).
- Koszt: rada z faktami zwykle 0,02–0,04 USD, najwyżej 0,08 USD; same porady ok. 0,001 USD. Liczy się osobno (pola `verify_*` w liczniku, niżej), nie do wyszukiwań ani limitu dziennego.

Stare notatki (sprzed tej zmiany) mają status „do sprawdzenia”. Sprawdzisz je jednym poleceniem:

```powershell
.\.venv\Scripts\python.exe -m eu4_supporter.community verify --dry-run
.\.venv\Scripts\python.exe -m eu4_supporter.community verify
```

`--note ID` sprawdza jedną notatkę, `--again` także te sprawdzone wcześniej.

## 5. Opcjonalnie: klucz Gemini jako zapas

Gdy OpenAI nie ma klucza, wyczerpie środki, ogranicza zapytania, nie odpowiada albo nic nie
znajdzie, Supporter spróbuje Gemini (model gemini-3.5-flash-lite z wyszukiwarką Google). Jeśli
OpenAI odpowie za wolno (ponad 20 s) a Gemini ma klucz, to jedno pytanie może kosztować w obu
usługach. Bez klucza Gemini OpenAI dostaje pełne 30 s.

1. Wejdź na <https://aistudio.google.com/apikey>, kliknij **Create API key** i skopiuj klucz.
2. Zapisz go i sprawdź:

```powershell
.\.venv\Scripts\python.exe -m eu4_supporter.community setup gemini
.\.venv\Scripts\python.exe -m eu4_supporter.community check gemini
```

Darmowy plan a płatności:

- Według cennika Google (grudzień 2026) **wyszukiwanie Google w odpowiedziach Gemini nie jest
  dostępne w darmowym planie** dla nowych modeli (Gemini 3 i nowszych). Najpewniej zobaczysz
  błąd „Wyczerpany limit Gemini albo wyszukiwanie Google wymaga płatnego planu”; wtedy w Google
  AI Studio trzeba włączyć rozliczenia (Billing) dla projektu z kluczem.
- Po włączeniu rozliczeń: pierwsze **5000 wyszukiwań miesięcznie jest bez opłaty**, potem 14 USD
  za 1000. Jedno pytanie to zwykle 1–3 wyszukiwania (Google nie wymusza limitu 3).
- W darmowym planie Google może używać Twoich pytań do ulepszania swoich usług, w płatnym nie.

Pomiar na żywo (2026-12-10, gemini-3.5-flash-lite, płatny klucz): polecenie musi iść jako
`systemInstruction` (inaczej model nie szukał w ogóle, 0 na 5 pytań); po zmianie szukał w 9 z 12
wywołań. Nadal zdarza się, że nie szuka dwa razy z rzędu; takie pytanie kończy się „BEZ ŹRÓDEŁ”.
Inny model wybierzesz zmienną `SUPPORTER_GEMINI_MODEL` (np. `gemini-4-hydrogen`, około 5 razy
droższy); gemini-3.5-flash w teście odpowiadał 26 s i nie szukał w sieci.

Kolejność dostawców zmienisz zmienną `SUPPORTER_COMMUNITY_PROVIDERS` (np. `gemini,openai`).

Jeśli OpenAI albo Google **odrzuci klucz** (zły albo usunięty), Supporter nie przełączy się po
cichu na drugą usługę, tylko powie, że trzeba poprawić klucz.

## 6. Co wysyłamy do OpenAI, Google i Anthropic

- Twoje pytanie (i dopytania) i, jeśli go podasz, tag i angielską nazwę kraju (np. „Poland
  (tag POL)”), razem z naszym stałym poleceniem dla modelu (gdzie szukać, jak odpowiedzieć).
  Przy dopytaniu do Gemini także poprzednie pytania i rady z tego wątku.
- Przy sprawdzaniu rad (punkt 4c) do OpenAI albo Anthropic idzie treść rady i wybrane fragmenty
  plików gry (najwyżej ok. 8000 znaków z `common/`, `decisions/` itd.). Bez zapisu odpowiedzi
  po stronie OpenAI (`store: false`).
- **Nie** wysyłamy zapisów kampanii, zrzutów ekranu, Twojej nazwy ani żadnych danych osobowych.
  Klucz idzie tylko w nagłówku zapytania do właściwej usługi.
- OpenAI **przechowuje** odpowiedzi wyszukiwania rad (`store: true`), bo bez tego nie da się dopytać
  w tym samym wątku. Według dokumentacji OpenAI takie odpowiedzi są trzymane domyślnie przez 30 dni.

## 7. Jak usunąć klucze

```powershell
.\.venv\Scripts\python.exe -m eu4_supporter.community forget openai
.\.venv\Scripts\python.exe -m eu4_supporter.community forget gemini
```

Albo ręcznie: Panel sterowania → Menedżer poświadczeń → Poświadczenia systemu Windows →
„EU4 Supporter” (konto `openai` / `gemini`). Klucz Claude (konto `anthropic`) zostaw, jeśli
chcesz dalej używać Supportera. Sam klucz najlepiej też unieważnić na stronie, gdzie go utworzyłeś.

## Gdy coś nie działa

| Komunikat | Co zrobić |
|---|---|
| Brak klucza do wyszukiwania rad graczy / Brak klucza OpenAI | Wróć do kroku 2. |
| OpenAI odrzuciło klucz | Skopiuj klucz jeszcze raz w całości i powtórz krok 2. |
| Brak środków albo wyczerpany limit na koncie OpenAI | Doładuj konto w Billing albo dodaj klucz Gemini (punkt 5). |
| OpenAI / Gemini chwilowo ogranicza zapytania | Odczekaj minutę. |
| Brak połączenia / nie odpowiedział na czas | Sprawdź internet i spróbuj za chwilę. |
| Google odrzucił klucz Gemini | Skopiuj klucz Gemini jeszcze raz i powtórz `setup gemini`. |
| Wyczerpany limit Gemini albo wyszukiwanie Google wymaga płatnego planu | Zobacz punkt 5. |
| Limit dopytań w tym wątku (3) | Supporter sam zada nowe pytanie; nic nie musisz robić. |
