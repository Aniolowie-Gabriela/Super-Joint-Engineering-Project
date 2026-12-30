# Co Luna może odczytać z EU4 przez MCP

W oknie i na pasku Luny pytania o stan kampanii trafiają do `eu4_luna_answer`. Lokalny serwer dobiera odczyt na żywo, wskazany zapis lub źródło reguł. Przy odpowiedzi z zapisu dostajesz nazwę pliku i datę w grze. Do wskazywania miejsc służy odrębny odczyt `eu4_luna_navigation_probe`. [Pierwsze pytanie i skróty Luny](luna-dla-zespolu.md)

Starszy klient głosowy Atlasu czytał datę przez funkcję modelu `read_eu4_campaign_date`, która wywołuje `tongs_state`. Ten odczyt występuje także w obsłudze pytań online. Zwykłe pytanie o datę w oknie lub na pasku obsługuje lokalny serwer i działa bez klucza API.

## Katalog odczytów Tongs

Zainstalowany Tongs MCP 0.37.0 zgłosił 39 narzędzi przez `tools/list`. Poniżej są wszystkie 14 oznaczone przez serwer jako tylko do odczytu (`readOnlyHint: true`). Wiersze pokazują możliwości serwera dla klienta, który dopuści dane narzędzie.

| Pytanie lub zastosowanie | Narzędzie MCP i wymagany argument | Co zwraca |
| --- | --- | --- |
| Jaka jest data? Czy gra jest na pauzie? | `tongs_state` | Czy kampania jest otwarta (`in_game`), a w kampanii m.in. data, pauza, prędkość i tryb mapy. |
| Jakim krajem gram? | `tongs_player` | Tag państwa gracza, tag obserwowanego kraju i informacja o trybie obserwatora. |
| Z kim Polska ma sojusz? Ile ma prowincji? | `tongs_country` · `tag`, np. `POL` | Stolica, liczba i identyfikatory prowincji, dyplomacja (m.in. sojusze, rywale, poddani), oczekujące wydarzenia, flagi i zmienne skryptowe. |
| Kto jest właścicielem tej prowincji, a kto ją kontroluje? | `tongs_province` · `province_id` | Nazwa, właściciel (`owner`), kontrolujący (`controller`), państwa mające rdzeń, składniki rozwoju, flagi i zmienne. |
| Gdzie stoją moje armie i floty? | `tongs_units` · opcjonalny `tag` | Bez tagu pobiera jednostki gracza. Podaje m.in. typ, nazwę, prowincję, misję, liczbę pułków lub okrętów i siłę jednostki. |
| Którą prowincję mam otwartą? | `tongs_selection` | Stan panelu prowincji. Sprawdź `view.visible` i `view.province`. Pole `last_selected` zachowuje ostatni wybór także po zamknięciu panelu. |
| Co znajduje się pod kursorem? | `tongs_cursor` | Element interfejsu, prowincja lub jednostka pod wskaźnikiem w chwili odczytu. |
| Jakie opcje pokazuje otwarte wydarzenie? | `tongs_event_list` | Otwarte okna wydarzeń, tytuły, opisy, teksty opcji i informację, które opcje są aktywne. |
| Jaki tekst wyświetla określony element interfejsu? | `tongs_ui_find` · `selector` | Pasujące elementy, ich widoczność, tekst i stan, jeśli dany element udostępnia te pola. |
| Jakie panele lub elementy są na ekranie? | `tongs_ui_tree` | Drzewo interfejsu. Opcjonalne `selector`, `depth` i `limit` zawężają odczyt. |
| Czy okno gry jest aktywne lub zminimalizowane? | `tongs_window` | Stan, wymiary i położenie okna, DPI. |
| Ile klatek na sekundę wyświetla gra? | `tongs_frames` | Statystyki klatek i stan gry przy pomiarze. |
| Z ilu wątków roboczych korzysta EU4? | `tongs_threads` | Pule wątków, maski CPU i priorytet głównego wątku. |
| Czy Tongs rejestruje zapytania? | `tongs_journal` | Stan dziennika, ścieżka i liczba wpisów. |

`tongs_state` podaje też `process_start_ms` (start procesu gry) i `session` (1 dla pierwszej gry w procesie, +1 przy każdym wczytaniu). EU4 Supporter składa z nich `GameStatus.run`, np. `1796923561841-3`: po każdym wczytaniu i starcie gry jest inny, więc odczyty i propozycje z poprzedniej rozgrywki przestają obowiązywać. Sama data nie wystarcza, bo dwie nowe kampanie stoją na tym samym dniu.

## Wskazówki dla klienta z bezpośrednim dostępem do Tongs

1. Wybierz narzędzie spośród tych, które aplikacja udostępniła w tej rozmowie. Opis i schemat parametrów mówią, kiedy go użyć. Jeśli potrzebnego odczytu brakuje, powiedz graczowi, jakich danych nie masz.
2. O bieżącą wartość zapytaj w chwili zadania pytania. Do odczytu daty użyj `tongs_state` z argumentami `{}`. Pole `date` oznacza dzień kampanii, gdy `in_game` ma wartość `true`.
3. Gdy brakuje identyfikatora, użyj kontekstu dostępnego w grze. Na pytanie „Kto okupuje tę prowincję?” klient z odpowiednimi odczytami może najpierw pobrać otwartą prowincję przez `tongs_selection`, a potem porównać `owner` i `controller` z `tongs_province`. Nazwa prowincji może zależeć od kultury właściciela.
4. Odpowiadaj po polsku, podając wartość, o którą zapytał gracz. Brak połączenia oznacza niedostępny odczyt, `in_game: false` oznacza brak otwartej kampanii, a `null` może oznaczać brak danej. Przy odpowiedzi częściowej sprawdź pole `missing`, jeśli narzędzie je zwraca.

## EU4 Supporter: zmiany w grze tylko za zgodą gracza

Supporter nie daje modelowi żadnego narzędzia, które klika w grze bez pytania. Narzędzia z listy `CONSENT_TOOLS` (`eu4_supporter/game/bridge.py`) mają rodzaj `propose`: wywołane przez model niczego nie wysyłają do Tongs, tylko zapisują propozycję. Zmianę wykonuje osobna droga, `perform`, po zgodzie gracza. Zasady i listę okien opisuje [mapa interfejsu](ui-map-1.37.md).

Model nie dostaje też odczytów, które program robi sam przy każdym pytaniu (`tongs_state`, `tongs_player`, `game_estates`): data, kraj gracza, jego stany i ziemia korony stoją przy pytaniu. Każde narzędzie mówi w opisie, kiedy go użyć i kiedy nie; dla `tongs_*` dopisuje to `TONGS_USE` w `eu4_supporter/game/bridge.py`.

## Jak klient podłącza odczyt

Klient podłączony bezpośrednio do Tongs może uruchomić przez standardowe wejście i wyjście (stdio) interpreter `%LOCALAPPDATA%\AtlasEU4\tongs-mcp\Scripts\python.exe` z argumentami `-I -m tongs_mcp`. Po inicjalizacji MCP klient może pobrać katalog przez `tools/list`, również przy zamkniętej grze. Odczyt na żywo wymaga działającego EU4 z włączoną wtyczką Tongs.

Atlas przy pytaniu lokalnym uruchamia własny serwer kampanii w tym środowisku Pythona. Serwer korzysta z odczytów Tongs na potrzeby odpowiedzi i sprawdzania widoku. Osobny klient może podłączyć [pełny serwer kampanii](campaign-mcp.md) lub wybrać narzędzia wprost z Tongs. Pole `readOnlyHint` opisuje narzędzie. Konfiguracja gry do odczytów używa `enabled = true`, `input = false` i wyłączonego modułu `tongs.game_calls`.

### Instalacja na drugim komputerze

1. Przygotuj środowisko Pythona dla serwera kampanii Atlasu. W nowym oknie PowerShell, w folderze na pobierane źródła, wykonaj poniższe polecenia. Potrzebujesz Git i uv. Polecenie używa Pythona 3.14, który obsługuje także zapisy ZIP z kompresją Zstandard, i instaluje Tongs MCP 0.37.0 z `uv.lock`. Zmienna `UV_PROJECT_ENVIRONMENT` obowiązuje w tym oknie.

   ```powershell
   git clone --depth 1 --branch v0.37.0 https://github.com/happy-dwarf-team/tongs.git tongs-src
   $env:UV_PROJECT_ENVIRONMENT = Join-Path $env:LOCALAPPDATA 'AtlasEU4\tongs-mcp'
   uv sync --python 3.14 --frozen --no-dev --no-editable --project .\tongs-src\mcp
   ```

2. Do odczytu na żywo w EU4 1.37.5 na Windows zainstaluj Anvil przez Anvil Manager, a z jego katalogu wtyczkę Tongs. Na sprawdzonym stanowisku użyto Anvil 1.26.0 i Tongs 0.37.0. We wtyczce włącz **Open the pipe**. Pozostaw wyłączone **Keyboard, mouse and navigation commands** oraz **Game calls**. Uruchom grę ponownie. Przy czytaniu samych zapisów możesz pominąć ten krok. [Instalacja Anvil](https://anvil.happydwarf.dev/docs/install/) · [Ustawienia Tongs](https://anvil.happydwarf.dev/plugins/tongs/#settings)
3. Otwórz mapę kampanii i wpisz „Jaka jest teraz data w grze?” w oknie lub na pasku Luny. Atlas sam uruchamia serwer przy odczycie. Jeżeli czytasz tylko zapis, wpisz w oknie „Jaka jest data z zapisu «Moja kampania.eu4»?” z nazwą posiadanego pliku.

Żeby wyłączyć dostęp, wyłącz **Open the pipe** w ustawieniach Tongs i uruchom grę ponownie. Do pełnego odinstalowania służy Anvil Manager. Osobne środowisko Pythona Atlasu znajduje się w `%LOCALAPPDATA%\AtlasEU4\tongs-mcp`. [Odinstalowanie Anvil](https://anvil.happydwarf.dev/docs/install/#uninstall)

W próbie z EU4 1.37.5.0 na Steam serwer zwrócił w menu `in_game: false`, a na mapie `in_game: true`, `date: "1444.11.11"` i `paused: true`. Model `gpt-6-luna` wywołał `tongs_state` przez MCP w Codex i odpowiedział „11 listopada 1444 roku”. Katalog pozostałych narzędzi sprawdzono przez `tools/list`.

Szczegółowe schematy i przykłady dla tej wersji zawierają [instrukcja serwera MCP](https://github.com/happy-dwarf-team/tongs/blob/v0.37.0/mcp/README.md#tools) i [opis pól poleceń Tongs](https://github.com/happy-dwarf-team/tongs/blob/v0.37.0/docs/commands.md).
