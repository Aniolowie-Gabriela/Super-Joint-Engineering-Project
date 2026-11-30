# Serwer MCP dla czatu o kampanii EU4

Ta instrukcja dotyczy zewnętrznego czatu podłączonego do pełnego katalogu narzędzi w tej gałęzi repozytorium. W oknie i na pasku Luny pytania o kampanię obsługuje `eu4_luna_answer`. Do oprowadzania aplikacja używa `eu4_luna_navigation_probe`, własnego wskaźnika na ekranie i skrótów zakładek EU4. Narzędzia `eu4_ui_open_tab` i `eu4_ui_point` opisane poniżej są dla zewnętrznego czatu i korzystają z fizycznego kursora. [Pierwsze pytanie w aplikacji Luna](luna-dla-zespolu.md)

Serwer działa lokalnie przez standardowe wejście i wyjście (stdio). Czat dostaje katalog odczytów wraz z opisem ich parametrów. Może wykonać kilka zapytań do jednej odpowiedzi, np. ustalić tag gracza, odszukać jego prowincje, a następnie sprawdzić warunki misji.

Gałąź `feature/eu4-harness` zawiera osobny serwer do odczytu, zrzutów, nawigacji i porównywania istniejących plików. Zapis na żądanie w tej instrukcji dotyczy pełnego serwera z bieżącej gałęzi.

| Gdy pytasz o… | Skąd czat bierze odpowiedź |
| --- | --- |
| Datę, pauzę, gracza, dyplomację, prowincję, armie, otwarte wydarzenie | Najpierw z działającego EU4 przez Tongs. Odczyty interfejsu pozwalają też zapytać o tekst widocznego elementu. |
| Skarbiec | Na żywo może odczytać tekst pola `text_gold` na górnym pasku. Interfejs może zaokrąglać liczby. Dokładną wartość z chwili zapisu zawiera `countries → TAG → treasury`. |
| Pożyczki, gospodarkę, wojny, handel, historię, flagi misji lub inne dane kampanii | Z właściwej gałęzi zapisu, kiedy odczyt na żywo nie wystarcza. Czat może przeglądać strukturę, wyszukiwać klucze i pobierać wyniki stronami. Ścieżkę ustala z treści pliku. |
| Koszt budynku, warunki misji, znaczenie modyfikatora, definicję wydarzenia | Z indeksu mechanik i tekstowych plików zainstalowanej gry. Zapis odpowiada na pytanie, co zaszło w kampanii, a definicja skryptu pomaga wyjaśnić, jak działa reguła. |

## Przykładowe pytania

- „Ile mam dukatów? Jeśli korzystasz z zapisu, podaj jego datę”.
- „Pokaż mi w gospodarce, gdzie zaciąga się pożyczkę”. Zewnętrzny czat może otworzyć zakładkę i zostawić kursor nad przyciskiem. Decyzję o kliknięciu podejmuje gracz.
- „Wymień moje pożyczki, terminy spłat i oprocentowanie, o ile te pola są w zapisie”.
- „Kto kontroluje otwartą prowincję i kto jest jej właścicielem?”.
- „Sprawdź warunki tej misji w plikach gry i wskaż, które możesz potwierdzić w mojej kampanii”.
- „Zapisz grę jako «Przed wojną z Austrią» i sprawdź zapis”.
- „Co się zmieniło od zapisu «Przed wojną z Austrią»? Podaj obie daty i zmianę stanu skarbca”.
- „Gdzie jest moja armia i które z sąsiednich prowincji kontroluje przeciwnik?”. Czat może połączyć położenie oddziału, geografię mapy i kontrolę każdej ze wskazanych prowincji.
- „Które moje prowincje są okupowane i przez kogo? Które cudze prowincje okupuję?”. Pełny wykaz w tym drugim kierunku pochodzi z zapisu.
- „Co oznaczają opcje wydarzenia, które mam teraz na ekranie?”. Czat może odczytać okno, ustalić ID wydarzenia i porównać skutki poszczególnych opcji w skrypcie gry, również jeśli opcja wywołuje kolejne wydarzenie.
- „Kto walczy po mojej stronie, jaki jest cel wojny i czy budżet pozwala wystawić kolejną armię?”. Czat może zestawić strony aktywnej wojny z ostatnim budżetem, pożyczkami i kosztem jednostek. Prognoza kosztów wymaga podania założeń.

## Jak interpretować wynik

Podczas nawigacji możesz przesunąć mysz. Naciśnij **F9**, aby przekazać sterowanie graczowi. Blokada dotyczy też kolejnych wskazań w tej sesji. Powiedz „wznów sterowanie”, aby ponownie zezwolić na nawigację. Odczyty działają również po przejęciu.

### Zapis na żądanie i późniejsze porównanie

W zwykłej, lokalnej kampanii zewnętrzny czat może na polecenie „zapisz grę” wywołać `eu4_checkpoint_create`. Narzędzie korzysta z menu zapisu EU4. Gra potrzebuje aktywnego okna na czas obsługi menu. Podana przez gracza etykieta opisuje punkt, a unikatowa nazwa pliku pozwala go odnaleźć także w kolejnej rozmowie. Potwierdzenie powinno zawierać nazwę, kraj oraz datę odczytane z utworzonego zapisu. Jeżeli po wysłaniu żądania plik pozostaje niepotwierdzony, sprawdź komunikat przed ponowieniem.

W zewnętrznym czacie polecenie „porównaj z zapisem sprzed wojny” może skorzystać z `eu4_checkpoint_list` i `eu4_checkpoint_compare`. Czat odszukuje oznaczony punkt i porównuje go z późniejszym plikiem o tym samym identyfikatorze kampanii. Możesz wskazać konkretny drugi zapis, np. jeśli po wczytaniu wcześniejszego stanu rozegrałeś wojnę na dwa sposoby. Przy braku nowszych danych możesz poczekać na autosave albo polecić wykonanie drugiego punktu.

**Na żywo** oznacza wartość odczytaną z bieżącego procesu EU4. **Z zapisu** oznacza stan kampanii w dniu widocznym w tym zapisie. Data modyfikacji pliku służy do wyboru najnowszej kopii. Jeśli masz kilka kampanii, podaj nazwę pliku lub identyfikator kampanii. **Reguła gry** pochodzi z definicji lub opisanego źródła w indeksie. W odpowiedzi o regule warto poprosić o plik i numer wiersza.

Gdy pytasz o otwartą grę, czat zaczyna od danych na żywo. Gdy podasz konkretny zapis, odczyty mapy politycznej, armii, wojen i kolejki dotyczą tego pliku. Zapis może zawierać wojska poza zasięgiem wzroku gracza. W zwykłej rozmowie Luny odczyt takich wojsk z zapisu wymaga wyraźnej prośby dla jednego kraju i dotyczy jednego pytania. Sąsiedztwo geograficzne pochodzi z mapy instalacji. Aby określić, czy oddział może teraz przejść, trzeba osobno uwzględnić m.in. dostęp wojskowy, cieśniny i forty.

Odczyt działa bez tworzenia nowego zapisu. Gdy ostatni autosave poprzedza zakup wojska, dokładna kwota w pliku nadal pochodzi sprzed zakupu. Gdy wartość istnieje tylko wewnątrz silnika, żadna udostępniona funkcja jej nie zwraca, a interfejs i zapis jej nie ujawniają, odpowiedzią jest brak odczytu. Tę samą zasadę stosuje się do chwil pośrednich między zapisami i do przyszłych decyzji AI.

## Jak czat znajduje dane

| Narzędzia | Jak ich użyć |
| --- | --- |
| `eu4_sources`, `eu4_campaign_state` | Sprawdzić dostępne źródła i czy gra ma otwartą kampanię. |
| `eu4_ui_open_tab`, `eu4_ui_point` | Otworzyć wybraną zakładkę państwa, a następnie wskazać widoczny przycisk, tekst lub ikonę. Luna wybiera zakładkę z listy dostępnej w opisie narzędzia. Element do pokazania wyszukuje w interfejsie gry i potwierdza jego położenie pod kursorem. |
| 14 odczytów `tongs_*` | Wybrać narzędzie na podstawie jego opisu i schematu. Dla dukatów można wyszukać selektor `//text_gold` i sprawdzić widoczny tekst paska. [Lista odczytów Tongs](tongs-mcp.md) |
| `eu4_map_provinces` | Wskazać ID, obszar lub państwo, aby ustalić właściciela i faktycznego kontrolera. Bez tych parametrów można odczytać otwarty panel prowincji. `scope="world"` pozwala przeglądać cały zapis stronami. |
| `eu4_map_neighbors` | Sprawdzić, z czym graniczy prowincja na bazowej mapie 1.37.5 i przez jaki akwen prowadzi cieśnina. Kontrola prowincji, blokada cieśniny oraz czynny kanał wymagają danych kampanii. |
| `eu4_map_units`, `eu4_map_occupations` | Znaleźć armie i floty danego państwa oraz okupacje w obu kierunkach. Pozycja w danych kampanii nie potwierdza, że gracz widzi jednostkę przez mgłę wojny. |
| `eu4_campaign_events` | Odczytać widoczne okna gracza i zdarzenia oczekujące na decyzję wskazanego kraju. W zapisie można sprawdzić zachowaną kolejkę. Ten sam event może wystąpić w kolejce i otwartym oknie. |
| `eu4_event_definition` | Po ID, np. `flavor_pol.18`, ustalić warunki, sposób losowania i skutki opcji. Definicja wskazuje możliwy przebieg. Potwierdzenia dawnego wyboru trzeba szukać w historii lub flagach kampanii. |
| `eu4_country_briefing` | Zebrać sytuację gracza lub kraju wskazanego przez `tag`. W zapisie sprawdzić strony aktywnych wojen, cel wojny, budżet i pożyczki. Odpowiedź odróżnia nieodczytane pola od zera. |
| `eu4_save_list`, `eu4_save_find`, `eu4_save_read` | Wybrać kampanię, znaleźć klucz i odczytać wskazaną ścieżkę. Przykład dla angielskiego skarbca to `["countries", "ENG", "treasury"]`. Pusta ścieżka pokazuje główne sekcje. Powtarzający się klucz można wskazać przez `{"key": "loan", "occurrence": 0}`. |
| `eu4_game_list`, `eu4_game_search`, `eu4_game_read` | Znaleźć ścieżki, wyszukać tekst lub identyfikator i przeczytać oznaczone wiersze. Odczyt obejmuje obsługiwane pliki tekstowe instalacji oraz wpisy z paczek DLC. Obecność definicji w instalacji sama nie potwierdza, że DLC lub dana reguła jest aktywna w kampanii. |
| `eu4_mechanics_search`, `eu4_mechanics_read` | Wyszukać po polsku regułę w lokalnym indeksie, np. „warsztat”, a potem otworzyć źródło po zwróconym `chunk_id`. |

Serwer korzysta z tekstu zapisu również po rozpakowaniu ZIP lub lokalnym zdekodowaniu Ironmana. Budżet odczytu jednego zapisu wynosi 256 MiB. Pliki danych instalacji są odczytywane do 12 MiB na plik. Paginacja pozwala przeglądać duże gałęzie i kontynuować wyszukiwanie. Źródła instalacji opisują bazową grę i zainstalowane pliki DLC. Serwer nie odtwarza kolejności nadpisywania plików przez mody z Workshop.

## Uruchomienie

Przygotuj środowisko Pythona z instrukcji Tongs. Z głównego folderu repozytorium uruchom poniższe polecenia w PowerShellu. Wygenerują przykład ustawień w JSON z pełnymi ścieżkami z tego komputera. W kliencie obsługującym MCP stdio dodaj serwer `eu4_campaign`. Wpisz interpreter jako `command`, a każdy argument jako osobną pozycję `args`. [Przygotowanie środowiska Tongs](tongs-mcp.md#instalacja-na-drugim-komputerze)

```powershell
$lunaPython = Join-Path $env:LOCALAPPDATA 'AtlasEU4\tongs-mcp\Scripts\python.exe'
$lunaServer = (Resolve-Path .\sources\eu4\advisor\server.py).Path
@{
    mcpServers = @{
        eu4_campaign = @{
            command = $lunaPython
            args = @('-B', $lunaServer)
        }
    }
} | ConvertTo-Json -Depth 5
```

Jeśli automatyczne wyszukiwanie nie znajdzie gry lub zapisów, dodaj odpowiednio `--game-dir` lub `--save-dir` i ścieżkę do folderu. Opcjonalny `--db` wskazuje plik indeksu `knowledge.sqlite3`, a `--rakaly` lokalny program do odczytu binarnych zapisów. W każdym przypadku ścieżkę dodaj jako osobny argument. Serwer odczytuje pliki lokalnie. Klient korzystający z modelu w chmurze może przekazać zwrócone fragmenty lub obraz do dostawcy modelu. [Wydania Rakaly](https://github.com/rakaly/cli/releases) · [Budowa indeksu mechanik](../sources/eu4/mechanics/README.md)

Do odczytu obrazu w opublikowanej paczce podłącz `server.py` z folderu `sources` tej paczki. Narzędzie zrzutu korzysta wtedy z `Atlas-Polska.exe --capture-eu4`. Jeśli uruchamiasz serwer wprost z repozytorium, możesz zbudować osobny program do obrazu poleceniem `dotnet build sources/eu4/advisor/capture -c Release`. Ten wariant wymaga .NET Desktop Runtime 8 przy uruchomieniu.

## Wcześniejsze próby z zewnętrznym czatem

W kampanii Polski, 18 listopada 1444 r., Luna przeszła z mapy do gospodarki i wskazała przycisk pożyczki. Gra potwierdziła ścieżkę `countryeconomyview/take_loan` pod kursorem i wyświetliła dymek „Take Loan” z ofertą 93 dukatów na 5 lat przy oprocentowaniu 4% rocznie. Skarbiec przed próbą i po niej pokazywał 58 dukatów, a spłata pożyczki była niedostępna. Kwota i warunki dotyczą tej kampanii.

W drugim rozdziale samouczka, na 8 grudnia 1444 r., Gotlandia należała do Danii i kontrolowali ją rebelianci. W kolejce Joannitów (`KNI`) było wydarzenie `theocracy.1`. W rozdziale dziewiątym, na 6 lutego 1492 r., Polska była po stronie obrońców w dwóch wojnach, przeciw Moskwie i Osmanom. Pytanie o sukcesję Kazimierza wymaga osobnego źródła. W polskim wydarzeniu `flavor_pol.18` warunek `NOT = { is_year = 1450 }` wyklucza losowanie od 1450 r. Wcześniejszy wybór gracza wymaga osobnego potwierdzenia w danych kampanii.

Sprawdzono również publiczną kampanię Florencji w Ironmanie z EU4 1.37.5.0. Na 20 lipca 1537 r. zapis zwrócił stolicę o ID 116 i 8145,785 dukata. Plik pozostał w oryginalnym formacie. [Zapis testowy Florencji](https://pdx.tools/eu4/saves/rhb0dewp3231)

Przy wyłączonej grze czat z Luną odczytał z publicznego zapisu Ironman `kandy2.bin.eu4` kraj Bharat (`BHA`), datę 9 grudnia 1804 r. i skarbiec 26 624,514 dukata. Wartości sprawdzono niezależnie po zdekodowaniu pliku. Dla tekstowego zapisu z drugiego rozdziału samouczka serwer zwrócił 88,273 dukata dla Anglii na 8 grudnia 1444 r. Te pliki służyły do testu. Domyślne katalogi czatu wskazują zapisy gracza. [Publiczne dane testowe eu4save](https://github.com/rakaly/eu4save/blob/master/tests/it/ironman.rs)
