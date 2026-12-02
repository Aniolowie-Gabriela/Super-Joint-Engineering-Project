# Luna w EU4

## Zadaj pierwsze pytanie

1. Uruchom **Atlas-Polska.exe**. W zakładce **Rozmowa** kliknij przykładowe pytanie **Gdzie jest gospodarka?**. Luna od razu wyjaśni, jak czytać tę zakładkę. Możesz też wpisać własne pytanie i nacisnąć **Enter**. Przykład z gospodarką działa bez gry, mikrofonu i klucza API.
2. Wróć na mapę kampanii. Na pasku u dołu gry kliknij **Napisz do Luny** (przy włączonym mikrofonie **Napisz**), wpisz „Jaka jest teraz data w grze?” i naciśnij **Enter**. Odczyt gry wymaga Tongs. Gdy gra jest zamknięta, możesz zapytać w oknie Luny „Jaka jest data z zapisu «Moja kampania.eu4»?”. Wstaw nazwę swojego pliku.
3. Spójrz na źródło odpowiedzi. **Na żywo** na pasku i **Bieżąca gra** w oknie oznaczają odczyt z otwartej kampanii. **Zapis** podaje nazwę pliku i dzień kampanii utrwalony w tym pliku. Jeśli zagrasz kolejny miesiąc, plik wciąż opisuje wcześniejszy stan. Gdy Luna wybrała plik sama, może oznaczyć jego powiązanie z otwartą grą jako niepotwierdzone.

### Zobacz miejsce w grze

- „Pokaż mi wydatki” prosi Lunę o otwarcie Gospodarki i wskazanie obsługiwanej części panelu. „Pokaż mi wydatki bez zmiany zakładki” daje opis i zostawia bieżący widok.
- „Pokaż, gdzie zaciąga się pożyczkę” otwiera Gospodarkę i wskazuje przycisk, jeśli gra go udostępnia w tym widoku. Kliknięcie pożyczki należy do Ciebie.
- „Ile wydaję na utrzymanie armii?” prosi o kwotę. Przy wyniku **Dopytaj tekstem** otwiera pole do pisania, a **Dopytaj głosem** rozpoczyna nagranie. Spróbuj „Pokaż mi tę pozycję” albo „Skąd wiesz?”. **Pełna odpowiedź** otwiera okno ze źródłem, w którym również możesz pisać. Przed wskazaniem Luna sprawdza, czy nadal oglądasz właściwą kampanię i czy element jest widoczny.
- „Oprowadź mnie po gospodarce” rozpoczyna lekcję. Złota strzałka Luny pokazuje miejsce. Możesz równocześnie poruszać własną myszą, przewijać i klikać w grze. Jeśli zamkniesz wskazaną zakładkę, strzałka znika. Wybierz **Pokaż następny krok**, aby kontynuować.
- Podczas pokazu **Esc** chowa strzałkę lub anuluje szukanie miejsca. **Teraz ja** i **F9** wstrzymują prowadzenie. Nadal możesz zadawać pytania. Aby wrócić do wstrzymanej lekcji, wybierz **Wróć do lekcji** lub **Wznów**.

Na mapie **F7** zapamiętuje miejsce pod kursorem i otwiera pole do pisania. Najedź na element, użyj F7 i zapytaj „Co to?”. **F8** działa po włączeniu usług OpenAI. Przytrzymaj go podczas mówienia i puść, żeby wysłać pytanie. Jeśli wolisz najpierw sprawdzić tekst, wybierz **Nagraj pytanie**, a potem **Zatrzymaj**. Wybierz **Popraw tekst** albo **Wyślij**.

### Podłącz mikrofon i odpowiedzi online

W bieżącej wersji ten sam klucz służy też do czytania odpowiedzi na pytania głosowe. Luna wysyła do modelu `gpt-realtime-2.1-mini` treść gotowej odpowiedzi i odtwarza polski głos. Przełączenie okna lub rozpoczęcie następnego pytania zatrzymuje odsłuch. Pytania tekstowe pozostają ciche. [Odczyt odpowiedzi](../tools/atlas2/RealtimeSpeech.cs)

Jeśli przy odpowiedzi widać klawiaturę i **Dopytaj tekstem**, Luna czeka na wpisane pytanie. Kliknij **Głos wyłączony · Włącz mikrofon** na tej samej nakładce. W ustawieniach wybierz **Włącz ponownie** przy działającym zapisanym kluczu albo **Zmień klucz** i **Zapisz i włącz**, jeśli OpenAI odrzuciło klucz. Po włączeniu głosu wróć na mapę i przytrzymaj **F8**, aż skończysz mówić.

Pytania o dane kampanii i istniejące zapisy działają lokalnie. Jeden klucz OpenAI włącza dyktowanie i odpowiedzi modelu online. W zakładce **Połączenie z OpenAI** wklej klucz. Kropki ukrywają jego treść, a licznik pod polem pokazuje, ile znaków zostało wpisanych. Naciśnij **Zapisz i włącz** lub **Enter**.

![Formularz przed zapisaniem przykładowego klucza. Pod zamaskowanym polem Luna pokazuje liczbę wpisanych znaków.](images/luna-klucz-openai.png)

Luna pamięta klucz na Twoim koncie Windows. **Wyłącz funkcje online** zatrzymuje obie funkcje do czasu wybrania **Włącz ponownie**. Gdy są wyłączone, **Usuń zapisany klucz** usuwa go z Windows. Klucz zapisany w poprzednim wydaniu nadal działa.

### Wybierz właściwy zapis

Wpisz „Ile mam dukatów z zapisu «autosave.eu4»?”. Jeżeli Luna znajdzie pliki o tej nazwie w **Dokumentach** i **Steam**, pokaże obie kopie. Nazwa folderu, data gry i tag państwa, np. `POL`, pomagają je rozróżnić.

- W oknie kliknij wiersz właściwego pliku. Na pasku wybierz najpierw **Wybierz zapis**, a potem plik. **Anuluj wybór** pozwala przerwać.
- Aby od razu wskazać kopię, dopisz „z folderu «Steam»” albo użyj nazwy folderu z listy.
- Wpisz „Porównaj «autosave.eu4» z «autosave.eu4»” i wybierz po kolei pierwszy i drugi plik. Wybierz dwie różne kopie tej samej kampanii i tego samego państwa gracza. Luna poda obie daty i dostępne różnice, np. skarbiec, dług i liczbę pożyczek.

![Przykładowy wybór pierwszego zapisu. Dwie kopie autosave.eu4 z różnymi datami kampanii, jedna ze Steam, druga z Dokumentów. Pod listą widać Anuluj wybór.](images/luna-wybor-zapisu.png)

### Gdy Luna potrzebuje czegoś od Ciebie

| Co widzisz | Co zrobić |
| --- | --- |
| „Brakuje lokalnego Pythona” lub „Brakuje modułu Pythona potrzebnego serwerowi kampanii” | Przygotuj środowisko z instrukcji poniżej. Sprawdź, czy Atlas używa tego samego `python.exe`. |
| „Otwórz kampanię w EU4 lub wskaż zapis” | Wejdź na mapę z wczytaną kampanią. Jeśli gra ma pozostać zamknięta, podaj nazwę istniejącego pliku. |
| „Wybierz zapis” lub dwie podobne nazwy | Sprawdź folder i dzień gry. Gdy plik zniknął, wybierz istniejącą kopię i ponów pytanie. |
| „Mogę sprawdzić te dane dla kraju gracza” | Zapytaj „Ile mam dukatów?” albo użyj tagu kraju, którym grasz. Przy zwykłym pytaniu o cudze wojska sprawdź to, co widać w grze lub w Księdze. |

Jeśli chcesz poznać dane spoza mgły wojny, poproś wprost o odczyt obcych wojsk z zapisu dla jednego kraju. Możesz wpisać „Odczytaj z zapisu «Moja kampania.eu4» siłę ukrytej armii FRA, także spoza mgły wojny”. Zgoda dotyczy tego pytania, a Luna oznacza źródło i odczyt spoza mgły. Dane pochodzą z dnia zapisanego w pliku.

## Uruchom na drugim komputerze

1. Na Windows x64 rozpakuj cały folder publikacji i uruchom **Atlas-Polska.exe**. Trzymaj `sources` obok pliku EXE. Samowystarczalna paczka zawiera środowisko .NET, więc gracz nie potrzebuje SDK. Do budowy ze źródeł i uruchomienia testów C# użyj .NET 8 SDK.
2. Do pytań o kampanię przygotuj lokalne środowisko MCP. Polecenia instalują Tongs MCP **v0.37.0** z jego `uv.lock` i używają Pythona 3.14, który obsługuje też zapisy ZIP z kompresją Zstandard. Atlas domyślnie szuka interpretera w `%LOCALAPPDATA%\AtlasEU4\tongs-mcp\Scripts\python.exe`. Inną ścieżkę ustaw w `ATLAS_EU4_PYTHON` przed uruchomieniem aplikacji. [Polecenia instalacji Tongs](tongs-mcp.md#instalacja-na-drugim-komputerze)
3. Do odczytu na żywo i wskazywania miejsc w grze użyj EU4 1.37.5, Anvil i wtyczki Tongs z włączonym **Open the pipe**. Po instalacji uruchom grę ponownie. Istniejący zapis możesz czytać przy zamkniętej grze. Atlas szuka zapisów m.in. w Dokumentach i folderze Steam. `ATLAS_EU4_SAVE_DIR` zastępuje domyślne foldery jednym wskazanym folderem, a `ATLAS_EU4_GAME_DIR` pozwala wskazać instalację EU4.
4. Jeśli chcesz pytać o więcej reguł, zbuduj lokalny indeks mechanik i ustaw `ATLAS_EU4_MECHANICS_DB` na `knowledge.sqlite3`. Do binarnych zapisów, np. Ironmana, wskaż lokalny `rakaly.exe` w `ATLAS_EU4_RAKALY`. [Budowa indeksu](../sources/eu4/mechanics/README.md#zbuduj-bazę-ze-swojej-instalacji) · [Wydania Rakaly](https://github.com/rakaly/cli/releases)

Ustawienia `ATLAS_EU4_*` możesz podać w PowerShellu przed uruchomieniem pliku EXE z tego samego okna, np. `$env:ATLAS_EU4_SAVE_DIR = 'C:\EU4\zapisy-testowe'`. Jeśli na komputerze dostarczasz klucz przez `OPENAI_API_KEY`, wybierz **Użyj klucza z Windows** w zakładce **Połączenie z OpenAI**. Nagranie trafia w trakcie dyktowania do OpenAI. Obsługa pytań online może wysłać pytanie, potrzebny obraz okna i kontekst dopytania. Lokalny serwer czyta pliki `.eu4` na komputerze.

## Gdzie szukać w kodzie

Pytanie z okna albo z paska trafia do formularza `CoachForm`. Przy pytaniu o konkretną wartość `CampaignBridge` korzysta z lokalnego narzędzia `eu4_luna_answer`. Serwer dobiera grę, zapis lub regułę i podaje źródło. Gdy gracz prosi o radę, `eu4_luna_situation` zbiera dostępne dane jego państwa z jednego dnia kampanii. Jeśli gracz włączył odpowiedzi online, Luna może wysłać te dane razem z pytaniem i ostatnią wymianą zdań. Model ma pomóc graczowi wybrać następny krok i wyjaśnić jego skutek. Bez połączenia gracz może uzyskać lokalne wprowadzenie do otwartej kampanii i poprosić „Pokaż mi to”. [Instrukcja rozmowy w LunaClient.cs](../tools/atlas2/LunaClient.cs)

Do wskazywania formularz prosi `eu4_luna_navigation_probe` o sprawdzenie bieżącego widoku. Atlas używa skrótów zakładek i własnej nakładki. Zakres wskazań zależy od obsługi danego elementu i jego widoczności. [CoachForm.cs](../tools/atlas2/CoachForm.cs)

| Gdy zmieniasz… | Gdzie zajrzeć | Gdzie sprawdzić |
| --- | --- | --- |
| Pole pytania, pasek, listę zapisów lub dopytania | [CoachView.cs](../tools/atlas2/CoachView.cs), [CoachDock.cs](../tools/atlas2/CoachDock.cs), [CoachSaveChoices.cs](../tools/atlas2/CoachSaveChoices.cs), [CoachCompose.cs](../tools/atlas2/CoachCompose.cs) | [FormCheck](../tests/atlas2-form/Program.cs) i [wybór zapisu](../tests/atlas2-form/SaveChoiceChecks.cs) |
| Uruchomienie Pythona lub dane przekazywane w pytaniu | [CampaignBridge.cs](../tools/atlas2/CampaignBridge.cs), [McpStdioSession.cs](../tools/atlas2/McpStdioSession.cs), [server.py](../sources/eu4/advisor/server.py) | [BackendChecks.cs](../tests/atlas2-scene/BackendChecks.cs) i [BridgeChecks.cs](../tests/atlas2-scene/BridgeChecks.cs) |
| Wybór między grą, zapisem i regułą oraz pytania o własny lub obcy kraj | [luna_observation.py](../sources/eu4/advisor/luna_observation.py), [luna_subject.py](../sources/eu4/advisor/luna_subject.py), [world.py](../sources/eu4/advisor/world.py) | [test_luna_observation.py](../sources/eu4/advisor/test_luna_observation.py) |
| Odczyt pożyczek lub rozpoznawanie wydatków | [country_briefing.py](../sources/eu4/advisor/country_briefing.py), [luna_economy.py](../sources/eu4/advisor/luna_economy.py) | [test_country_briefing.py](../sources/eu4/advisor/test_country_briefing.py), [test_luna_observation.py](../sources/eu4/advisor/test_luna_observation.py) |
| Nazwę pliku, wybór kopii lub porównanie | [saves.py](../sources/eu4/advisor/saves.py), [luna_save_selection.py](../sources/eu4/advisor/luna_save_selection.py), [luna_history.py](../sources/eu4/advisor/luna_history.py) | [test_advisor_saves.py](../tests/test_advisor_saves.py), [test_luna_save_selection.py](../sources/eu4/advisor/test_luna_save_selection.py), [test_luna_history.py](../sources/eu4/advisor/test_luna_history.py) |
| Lekcję, strzałkę lub anulowanie pokazu | [LunaLesson.cs](../tools/atlas2/LunaLesson.cs), [LunaNavigator.cs](../tools/atlas2/LunaNavigator.cs), [Overlay.cs](../tools/atlas2/Overlay.cs), [luna_navigation.py](../sources/eu4/advisor/luna_navigation.py) | [LessonChecks.cs](../tests/atlas2-scene/LessonChecks.cs), [NavigationChecks.cs](../tests/atlas2-scene/NavigationChecks.cs), [test_luna_navigation.py](../sources/eu4/advisor/test_luna_navigation.py) |
| Formularz połączenia i zapamiętywanie klucza OpenAI | [CoachConnection.cs](../tools/atlas2/CoachConnection.cs), [LunaCredentials.cs](../tools/atlas2/LunaCredentials.cs), [CoachForm.cs](../tools/atlas2/CoachForm.cs) | [CredentialChecks.cs](../tests/atlas2-form/CredentialChecks.cs) |
| Dyktowanie, pytanie online lub obraz okna EU4 | [CoachDock.cs](../tools/atlas2/CoachDock.cs), [LiveDictation.cs](../tools/atlas2/LiveDictation.cs), [LunaClient.cs](../tools/atlas2/LunaClient.cs), [campaign_screenshot.py](../sources/eu4/advisor/campaign_screenshot.py) | [DictationChecks.cs](../tests/atlas2-scene/DictationChecks.cs) i [próba obrazu z paczki](../tests/atlas2-screenshot-smoke.py) |

W oknie i na pasku Luny działa zestaw obsługiwanych pytań i lekcji. Zewnętrzny czat podłączony do pełnego serwera MCP dostaje osobny katalog narzędzi, w tym przeglądanie gałęzi zapisów, zrzut okna i nawigację kursorem. `feature/eu4-harness` to oddzielna gałąź z serwerem do odczytu, nawigacji i porównywania istniejących zapisów. Wcześniejsze wydania mają oddzielne instrukcje. [Pełny serwer MCP](campaign-mcp.md) · [Wcześniejsze wydania w README](../README.md)

## Zbuduj i sprawdź paczkę

Aplikację z tego przewodnika zbudujesz z gałęzi `feature/atlas-2.0-pierwszy-wieczor`. Jeżeli masz ją już w kopii repozytorium, przejdź na nią poleceniem `git switch feature/atlas-2.0-pierwszy-wieczor`. Poniższe polecenia wykonaj w PowerShellu z głównego folderu repozytorium. Do publikacji użyj nowego lub pustego folderu wyjściowego.

```powershell
$env:ATLAS_EU4_PYTHON = Join-Path $env:LOCALAPPDATA 'AtlasEU4\tongs-mcp\Scripts\python.exe'
$lunaPackage = 'outputs/atlas2-win-x64'

& $env:ATLAS_EU4_PYTHON -B -m unittest discover -s sources/eu4/advisor -p 'test_*.py'
& $env:ATLAS_EU4_PYTHON -B -m unittest discover -s tests -p 'test_*.py'
dotnet run --project tests/atlas2-scene/SceneChecks.csproj
dotnet run --project tests/atlas2-form/FormCheck.csproj

dotnet publish tools/atlas2/Atlas2.csproj -c Release -r win-x64 --self-contained true `
  -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true `
  -p:EnableCompressionInSingleFile=true -p:DebugType=None -o $lunaPackage
& $env:ATLAS_EU4_PYTHON -B tests/atlas2-screenshot-smoke.py $lunaPackage
```

Testy używają danych zastępczych i działają bez uruchamiania EU4, mikrofonu oraz OpenAI. Ostatnia próba uruchamia `eu4_ui_screenshot` z folderu publikacji i sprawdza, czy aplikacja rozpoznaje brak `eu4.exe` w testowej instalacji. Obsługa obrazu w paczce jest w `Atlas-Polska.exe --capture-eu4`. Przy przekazywaniu paczki zachowaj cały folder publikacji, w tym `sources/eu4/advisor` i `sources/eu4/mechanics`.

Integrację z Menedżerem poświadczeń Windows możesz osobno sprawdzić przez `dotnet run --project tests/atlas2-form/FormCheck.csproj -- --credential-manager`. Próba tworzy wpis o unikatowej nazwie z fikcyjnym kluczem i usuwa go po sprawdzeniu.
