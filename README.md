# EU4 Supporter

Doradca w grze: stoisz przed wyborem (trzech doradców, wydarzenie, idee, rywale), pytasz „co wybrać?”, a Supporter czyta okno gry, sprawdza skutki w plikach gry i rady graczy (Reddit, wiki, forum) i mówi, co wziąć i dlaczego, prostymi słowami, bo zakłada, że dopiero uczysz się gry. Otwiera okna tylko po to, żeby je przeczytać. Wybierasz Ty.

Gdy wyraźnie każesz („ustaw to za mnie”), przygotuje zmianę i pokaże ją na pasku. Nic się nie stanie, dopóki nie klikniesz **Zrób to** albo nie powiesz „zrób to”. Umie: suwaki budżetu, doradcę, rywali, przywileje i ziemię stanów, generała i edykty. Nie rusza dyplomacji, armii ani wydarzeń.

Pamięta to, co sam postanowisz w danej kampanii („nie chcę kolonii”), osobno dla każdej kampanii. Zobaczysz wtedy „Zapamiętałem: …” i możesz to cofnąć; cała lista jest w Ustawieniach.

## Instalacja (Windows 10 i 11)

1. **[Pobierz EU4-Supporter-Setup-x64.exe](https://github.com/Aniolowie-Gabriela/Super-Joint-Engineering-Project/releases/download/supporter-3.0.0-preview.4/EU4-Supporter-Setup-x64.exe)** i uruchom. Bez praw administratora, bez Pythona. Instalator nie ma płatnego podpisu, więc Windows może ostrzec: „Więcej informacji”, potem „Uruchom mimo to”.
2. Supporter włączy się sam i pokaże, czego mu brakuje: gra EU4 1.37.5, dodatek [Anvil](https://anvil.happydwarf.dev/docs/install/) z wtyczką Tongs, klucz Claude, klucz OpenAI (głos i rady graczy, można pominąć). Klucz wystarczy skopiować ze strony, Supporter wklei go sam.
3. Włącz EU4, wczytaj kampanię, kliknij **Zapytaj** (albo stuknij **F8**) i mów. Supporter sam pozna, że skończyłeś, i odpowie na głos. Pisanie: klik w **S**.

Odpowiedź kosztuje ok. 5 centów na koncie Claude. Klucze leżą w Menedżerze poświadczeń Windows, a ustawienia i pamięć kampanii w `%LOCALAPPDATA%\EU4 Supporter`; odinstalowanie programu ich nie usuwa.

Chcesz pomóc w ulepszaniu rad? W Ustawieniach włącz „Zapisuj rozmowy na tym komputerze”, a po grze kliknij „Spakuj rozmowy do wysłania”: na pulpicie powstanie jeden plik ZIP. Supporter sam niczego nie wysyła.

Wersja dla testera (`EU4-Supporter-Test-Setup-x64.exe` w wydaniu) instaluje się obok zwykłej. Pod każdą odpowiedzią ma ocenę 1–5 i notatkę, a w Ustawieniach „Spakuj test do wysłania”. Buduje ją `tools/build-installer.py --tester`.

Pasek złapiesz myszą i przeciągniesz, gdzie chcesz, także na drugi monitor. Mowa idzie przez OpenAI (`gpt-transcribe`, `gpt-realtime-2.1-mini`): razem ok. 0,3 centa za pytanie z odpowiedzią.

### Ze źródeł

```powershell
py -3.14 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.\Uruchom-Supporter.cmd
```

Instalator buduje `.venv\Scripts\python.exe tools\build-installer.py --iscc <ścieżka do ISCC.exe>` ([Inno Setup 6](https://jrsoftware.org/isdl.php)). Wynik: `outputs\EU4-Supporter-Setup-x64.exe`.

Kod: folder `eu4_supporter`. Rady graczy (klucz OpenAI albo Gemini): [docs/community-setup.md](docs/community-setup.md). Reszta tego pliku opisuje starsze wersje.

# Luna do Europa Universalis IV

**[Pobierz Lunę 2.0 preview 3 dla Windows x64](https://github.com/Aniolowie-Gabriela/Super-Joint-Engineering-Project/releases/download/atlas-2.0.0-preview.4/Luna-EU4-Windows-x64.zip)**. Rozpakuj cały ZIP i uruchom `Atlas-Polska.exe`. Do odczytu mapy na żywo potrzebujesz EU4 1.37.5 z Anvil i Tongs. Instrukcja drużyny prowadzi od instalacji do pierwszego pytania i pokazuje, gdzie zmienić poszczególne części aplikacji. [Luna dla drużyny](docs/luna-dla-zespolu.md)

Uruchom `Atlas-Polska.exe`. Możesz od razu zapytać o kampanię albo wybrać jedno z przykładowych pytań. W zakładce **Połączenie z OpenAI** wklej klucz i wybierz **Zapisz i włącz**. Jeden klucz obsługuje odpowiedzi online, dyktowanie i czytanie na głos. Na pasku w grze **Napisz** otwiera pole tekstowe, a **Nagraj pytanie** uruchamia mikrofon. Przy wyłączonym mikrofonie pasek pokazuje **Napisz do Luny** i **Ustaw mikrofon**.

Podczas dyktowania na pasku pojawia się tekst. **Zatrzymaj** kończy nagranie i zostawia tekst do poprawy. Kliknij słowo albo wybierz **Popraw tekst**. **Wyślij** przekazuje pytanie Lunie. W edytorze **Enter** wysyła, **Esc** zachowuje szkic, a **×** go porzuca. Po odpowiedzi możesz napisać kolejne pytanie lub wybrać **Dopytaj głosem**, gdy mikrofon jest włączony.

Na mapie **F7** zapamiętuje wskazane miejsce i otwiera pole tekstowe. Po włączeniu głosu możesz przytrzymać **F8** nad wybranym obiektem i puścić klawisz, żeby zapytać o niego. Podczas pokazu złota strzałka Luny wskazuje cel, a Ty możesz swobodnie korzystać z myszy. **Esc** lub **Teraz ja** kończy pokaz. **F9** wstrzymuje prowadzenie do wznowienia lekcji.

W bieżącym kodzie nakładkę przeniesiesz za uchwyt z kropek. Przycisk **−** zwija ją do przycisku **Luna**, który przywraca szkic lub odpowiedź. Po pytaniu głosowym tekst czyta głos OpenAI po polsku na tym samym kluczu API. Odsłuch jest płatny według taryfy API. Kliknij **Napisz** lub **Dopytaj tekstem**, aby zadać następne pytanie z klawiatury.

Zacznij własnymi słowami, na przykład „Pierwszy raz widzę tę mapę. Co mogę teraz zrobić?”. Luna może odczytać kraj, stolicę, datę, skarbiec, własne armie i otwarte wydarzenia. Przy połączeniu online wykorzystuje te dane i ostatnią wymianę zdań, by pomóc wybrać następny krok. W trybie lokalnym pokazuje sytuację państwa i podpowiada, gdzie sprawdzić miesięczny bilans. Przycisk **Pokaż w grze** prowadzi do omawianego miejsca, jeśli Luna potrafi je wskazać.

- „Ile mam dukatów?” korzysta z odczytu kampanii. Przy odpowiedzi z zapisu Luna podaje nazwę pliku i datę w grze. Konkretny plik możesz wskazać słowami „z zapisu «Polska.eu4»”.
- „Ile wydaję na utrzymanie armii?” pokazuje koszt z Gospodarki albo z ostatniego rozliczenia w zapisie. Wybierz **Dopytaj tekstem** lub **Dopytaj głosem** i poproś „Pokaż mi tę pozycję”, żeby Luna wskazała wiersz na ekranie Gospodarki.
- „Wyszukaj w internecie, jak działa agresywna ekspansja w EU4” wysyła pytanie do wyszukiwarki OpenAI. Linki znajdziesz w pełnej odpowiedzi. Wyszukiwanie wymaga włączonego połączenia z OpenAI.
- „Porównaj «przed.eu4» z «po.eu4»” pokazuje różnice między plikami tej samej kampanii, między innymi zmianę skarbca i długu.
- „Pokaż, gdzie zaciąga się pożyczkę” kieruje Lunę do przycisku w Gospodarce. „Oprowadź mnie po gospodarce” rozpoczyna lekcję. Zbyszek przechodzi do następnego kroku albo wybiera „Teraz ja”.

Pytania lokalne działają bez klucza API. Podczas dyktowania dźwięk trafia na bieżąco do OpenAI. Potrzebujesz klucza z dostępem do `gpt-live-transcribe`. Przy odpowiedzi online Luna może przekazać pytanie, widoczne dane Twojego państwa, wskazany obraz gry i ostatnie pytanie z odpowiedzią oraz źródłem. **F7** zapamiętuje obraz wskazanego miejsca. [Dyktowanie na żywo](https://developers.openai.com/api/docs/guides/realtime-transcription) · [Przygotowanie Tongs](docs/tongs-mcp.md) · [Źródła kampanii](docs/campaign-mcp.md)

### Uruchomienie ze źródeł

Na Windows z .NET SDK 8 uruchom `dotnet run --project tools/atlas2/Atlas2.csproj` w folderze repozytorium. Aplikacja domyślnie używa interpretera `%LOCALAPPDATA%\AtlasEU4\tongs-mcp\Scripts\python.exe`. Do prób na osobnej kampanii można wskazać folder przez `ATLAS_EU4_SAVE_DIR`. `ATLAS_EU4_GAME_DIR` wskazuje instalację gry, `ATLAS_EU4_MECHANICS_DB` indeks `knowledge.sqlite3`, a `ATLAS_EU4_RAKALY` program do odczytu binarnych zapisów. W kompilacji do dystrybucji zachowaj cały folder aplikacji wraz z `sources`.

Próby lokalne korzystają z danych testowych. `dotnet run --project tests/atlas2-scene/SceneChecks.csproj` sprawdza rozmowę, protokół MCP i nawigację. `dotnet run --project tests/atlas2-form/FormCheck.csproj` sprawdza zachowanie formularza po zmianie wskazania i wstrzymaniu lekcji. Testy serwera uruchom jego interpreterem przez `python -m unittest discover -s sources/eu4/advisor`.

## Wcześniejsze wydanie 2.0 preview · Pierwszy wieczór z Polską

Pierwsze opublikowane demo głosowego doradcy dla Windows x64 dotyczyło kampanii Polską. Przytrzymaj **F8**, powiedz **„Co teraz?”** i puść klawisz. Luna ogląda okno EU4. Gdy rozpozna skarbiec, Atlas otacza go ramką i czyta krótką wskazówkę po polsku.

1. [Pobierz Atlas-Polska.exe dla Windows x64](https://github.com/Aniolowie-Gabriela/Super-Joint-Engineering-Project/releases/download/atlas-2.0.0-preview.4/Atlas-Polska.exe). Uruchom aplikację, wpisz swój klucz API OpenAI i kliknij **Włącz doradcę**. Aplikacja może też pobrać klucz ze zmiennej `OPENAI_API_KEY`.
2. Uruchom EU4 w trybie okienkowym bez ramek, wybierz Polskę i wejdź na mapę kampanii. Pozostaw Atlas w tle.
3. Przytrzymaj **F8** na czas pytania. Po odpowiedzi Luny usłyszysz wskazówkę. Jeśli wskazane miejsce jest nadal widoczne, Atlas pokaże też ramkę. Ostatnie pytanie i odpowiedź odczytasz w oknie Atlasu.

**Wymagania.** Windows 10 (wersja 2004 lub nowsza) albo Windows 11, mikrofon, internet i konto API z dostępem do modeli `gpt-transcribe` i `gpt-6-luna`. Do odsłuchu służy zainstalowany polski głos Windows SAPI. Jeśli brakuje głosu, odpowiedź pozostaje w oknie aplikacji. Koszt wywołań API ponosi właściciel klucza.

**Dane.** Atlas zbiera dźwięk podczas przytrzymania klawisza (do 20 s) i pobiera pojedynczy obraz aktywnego okna EU4 przy rozpoczęciu pytania. Wysyła nagranie do transkrypcji, a rozpoznane pytanie i obraz do Luny. Do kontroli aktualności oznaczenia porównuje dalsze klatki lokalnie. Wpisany klucz, obraz i nagranie są przechowywane przez aplikację w pamięci. Demo koncentruje się na wskazaniu skarbca; odczyt zapisów kampanii, otwieranie zakładek i poprzedni panel RAG stanowią osobne funkcje.

### Odczyt daty kampanii

W starszym kliencie głosowym zbudowanym ze źródeł możesz przytrzymać **F8** i zapytać **„Jaka jest teraz data w grze?”**. Atlas odczyta datę aktywnej kampanii przez lokalne `tongs_state`. Wynik tego odczytu przekazany Lunie zawiera datę albo informację o jej braku. Odpowiedź usłyszysz i przeczytasz w oknie doradcy. Jeśli jesteś w menu głównym, Atlas poprosi o otwarcie kampanii.

Uruchom EU4 z Anvil i Tongs. Atlas sam uruchomi lokalny serwer, gdy Luna rozpozna pytanie o datę. Wskazówki o skarbcu działają również bez Tongs. [Instalacja serwera i lista poleceń Tongs](docs/tongs-mcp.md)

### Czat z dostępem do kampanii

Osobny serwer MCP dla czatu łączy odczyty na żywo, przeglądanie dowolnej gałęzi zapisu i wyszukiwanie reguł gry. Możesz zapytać np. o środki w skarbcu, posiadane prowincje albo warunki misji. [Podłączenie czatu i przykładowe pytania](docs/campaign-mcp.md)

### Zbuduj demo ze źródeł

Na Windows x64 z .NET SDK 8 w katalogu repozytorium:

```powershell
dotnet publish tools/atlas2/Atlas2.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true -p:EnableCompressionInSingleFile=true -p:DebugType=None -o outputs/atlas2
.\outputs\atlas2\Atlas-Polska.exe
```

## Atlas EU4 0.3 · Lokalny asystent

Zadawaj po polsku pytania o rozgrywkę. Asystent korzysta z naszej wiedzy o EU4 1.37.5.0 i podaje źródła. Gemma działa na twoim komputerze.

## Aplikacja dla gracza na Windows x64

**[Pobierz instalator Atlas EU4 (.exe)](https://github.com/Aniolowie-Gabriela/Super-Joint-Engineering-Project/releases/download/eu4-operator-v0.3.0/Atlas-EU4-Setup-x64.exe)**. Uruchom go, kliknij **Instaluj**, a następnie otwórz **Atlas EU4** z menu Start. Instalacja obejmuje konto bieżącego użytkownika. Aplikację można usunąć z listy zainstalowanych aplikacji Windows.

### Wersja przenośna ZIP

1. [Pobierz paczkę dla Windows](https://github.com/Aniolowie-Gabriela/Super-Joint-Engineering-Project/releases/download/eu4-operator-v0.3.0/Asystent-EU4-Windows-x64.zip) i rozpakuj ją do jednego folderu.
2. Dwukrotnie kliknij **Uruchom-EU4.cmd**. W przeglądarce otworzy się lokalna aplikacja. **Wiedza o grze** zawiera 698 materiałów, które możesz przeszukiwać od pierwszego uruchomienia.
3. W **Czacie** wpisz pytanie, np. „Ile kosztuje warsztat?”. Do pierwszej rozmowy potrzebujesz Gemmy 4 E4B i zgodnej karty z miejscem na cały model. Jeśli brakuje Ollamy, uruchom **Przygotuj-model.cmd** z paczki. Pierwsze pobranie modelu wymaga internetu.

Kliknięcie źródła odpowiedzi otwiera materiał z wersją gry. Po przygotowaniu modelu rozmowa i wyszukiwanie działają lokalnie.

**Własne materiały.** Wybierz **Wiedza o grze → Moje źródła → Dodaj źródło**. Możesz wkleić notatkę, wczytać plik TXT lub Markdown w UTF-8 albo pobrać treść pojedynczej publicznej strony WWW. Sprawdź podgląd i wybierz **Zapisz źródło**. W tym samym miejscu możesz poprawić lub usunąć materiał.

**Historia rozmów.** W widoku **Czat** wybierz tytuł wcześniejszej rozmowy, żeby przeczytać odpowiedzi lub zadać kolejne pytanie. **Nowa rozmowa** zaczyna osobny temat. Rozmowy i własne materiały są zapisywane lokalnie w folderze `%LOCALAPPDATA%\AtlasEU4`.

**Sprawdzenie słabej odpowiedzi.** Przy odpowiedzi otwórz **Jak powstała odpowiedź?**. W wersji 0.3.0 przy pytaniach wymagających wyszukiwania zobaczysz kolejne strony notatek, zachowane dowody i powód zakończenia poszukiwań. Atlas może przeczytać do pięciu stron po trzy fragmenty i zmienić zapytanie, gdy brakuje konkretnej reguły. Porównaj zachowany tekst z tym, co podaje odpowiedź. Jeśli w przekazanym fragmencie jest prawidłowa liczba, a w odpowiedzi inna, rozbieżność powstała już po wyborze materiału. W historii możesz otworzyć treść źródła zachowaną w chwili odpowiedzi.

**Próba dla operatora.** W widoku **Wiedza o grze** wyszukaj „warsztat” i otwórz „Budowa • Warsztat”. Karta powinna pokazać 100 dukatów, 12 miesięcy i technologię administracyjną 6. W **Czacie** zapytaj „Ile kosztuje warsztat?”, a potem „A ile trwa jego budowa?”. Kliknij numer źródła i porównaj odpowiedź z kartą.

Paczka korzysta ze wspólnej bazy. Aby wskazać własny pełny indeks, ustaw w środowisku `EU4_RAG_DB` na ścieżkę do pliku `knowledge.sqlite3`. Katalogi `embedding-model` i `semantic` umieść obok tego pliku. Pełny indeks można zbudować z lokalnej instalacji EU4 przez `eu4.py setup --game-dir`. [Budowanie indeksu](docs/eu4-workflow.md)

## Zbuduj paczkę Windows z repozytorium

Na stanowisku budującym wydanie użyj Windows x64 i CPythona 3.14 x64. Polecenia uruchom w katalogu repozytorium. Pierwsze polecenie przygotowuje wspólną bazę i wektory.

~~~powershell
python eu4.py setup --no-model
.\.eu4\.venv\Scripts\python.exe -m pip install -r sources/eu4/mechanics/requirements-web.txt
.\.eu4\.venv\Scripts\python.exe tools/build-portable.py --data .eu4/shared --output outputs/Asystent-EU4-Windows-x64.zip
~~~

Instalator EXE buduje Inno Setup 6.7.4 z tej samej paczki. W PowerShellu z poleceniem ISCC dostępnym w PATH wykonaj:

~~~powershell
Expand-Archive outputs/Asystent-EU4-Windows-x64.zip outputs/installer-input
$payload = (Resolve-Path outputs/installer-input/Asystent-EU4).Path
$output = (Resolve-Path outputs).Path
ISCC "/DPayloadDir=$payload" "/O$output" tools/Atlas-EU4.iss
~~~

## Uruchom wersję wiersza poleceń ze źródeł

1. Zainstaluj Python 3.12 lub nowszy oraz Ollamę. Otwórz Ollamę. [Python](https://www.python.org/downloads/) · [Ollama dla Windows](https://docs.ollama.com/windows)
2. Pobierz repozytorium przez **Code → Download ZIP** i rozpakuj je lub użyj polecenia poniżej.
3. Otwórz [Przygotuj-EU4.cmd](Przygotuj-EU4.cmd). Naciśnij Enter, aby użyć wspólnej wiedzy. Jeśli chcesz dołączyć reguły i historię z własnej instalacji gry, wpisz jej folder. Przy pierwszym uruchomieniu pobierane są zależności i modele.
4. Otwórz [Zapytaj-EU4.cmd](Zapytaj-EU4.cmd) i wpisz pytanie, np. „Po co mi kupcy?”.

~~~powershell
git clone https://github.com/Aniolowie-Gabriela/Super-Joint-Engineering-Project.git
cd Super-Joint-Engineering-Project
~~~

[Schemat działania i odtwarzanie testu](docs/eu4-workflow.md) · [Przykładowa rozmowa o kampanii Polską](docs/eu4-polska-demo.md) · [Materiały do bazy](sources/eu4/README.md)

## Agent skills

[taf4you2/agent-skills](https://github.com/taf4you2/agent-skills) is included as a Git submodule in `agent-skills/`.

To use the agent skills, clone the project with the submodule:

```bash
git clone --recurse-submodules https://github.com/Aniolowie-Gabriela/Super-Joint-Engineering-Project.git
```

For an existing checkout, fetch the pinned version:

```bash
git submodule update --init --recursive
```

To update to the latest upstream `main`, then record the new version:

```bash
git submodule update --remote agent-skills
git add agent-skills
git commit -m "chore: update agent-skills submodule"
```

See [the agent-skills README](agent-skills/README.md) for skill descriptions and setup instructions.
