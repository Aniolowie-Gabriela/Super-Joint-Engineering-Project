# Zapytaj Gemmę o EU4

[Uruchomienie od zera i schemat działania](../../../docs/eu4-workflow.md)

Po zbudowaniu bazy i uruchomieniu Ollamy wpisz pytanie. Odpowiedź zawiera numerowane źródła.

```powershell
python sources/eu4/mechanics/ask.py "Po co mi kupcy?"
```

Klient domyślnie korzysta z `gemma4:e4b`, włączonego rozumowania i kontekstu 4096. Na typowe krótkie pytanie pokazuje sprawdzone objaśnienie z odsyłaczem do plików gry. Ścieżki handlu wylicza z kierunków zapisanych w grze. Gdy pytanie wymaga połączenia reguł, dobiera źródła i zleca odpowiedź Gemmie. Gdy potrzebujesz rozpiski, podaj polecenie „policz” lub dodaj przełącznik `--detailed`.

W próbie na Radeonie RX 7600S użyto `llama-server` dołączonego do Ollamy, z Gemmą E4B, wszystkimi wagami na GPU i oddzielnym budżetem 256 tokenów rozumowania. Backend należy wskazać w PowerShell przez `$env:EU4_LLM_BACKEND = 'llama.cpp'`, a adres lokalnego serwera przez `--url`. Wersja klienta z tym backendem umie rozszerzyć wyszukiwanie o angielskie nazwy gry.

## Zbuduj bazę ze swojej instalacji

```powershell
python sources/eu4/mechanics/build_index.py --game-dir "D:/Gry/Steam/steamapps/common/Europa Universalis IV" --output "outputs/eu4-gameplay/mechanics"
```

Uruchom skrypt w Pythonie 3.10 lub nowszym z SQLite FTS5. Ścieżkę instalacji można zmienić. W wybranym folderze pojawią się `knowledge.sqlite3` do wyszukiwania, `chunks.jsonl` do dowolnego indeksu RAG i `coverage.json` ze stanem pokrycia. Przy odświeżaniu użyj nowego folderu, żeby zachować poprzedni wynik. Inną lokalizację podaj klientowi przez `--db` lub `EU4_RAG_DB`.

Indeks przechowuje m.in. stałe bitew i dyplomacji, misje, wydarzenia, religie, instytucje, technologie, poddanych i handel. Zawiera również dane historyczne, sieć handlu i wybrane dane mapy. Każdy fragment lokalnych danych ma wersję, ścieżkę i zakres wierszy. Duże reguły zachowują identyfikator i warunki nadrzędne. Najważniejsze z nich uzupełniają [polskie karty mechanik](rules.json) z odsyłaczami do skryptów 1.37.5.0. Indeks dołącza [notatki z filmów](../video-notes/README.md) i [strategie z wiki i Reddita](../strategies-1.37.json).

Przez `--wiki-jsonl` możesz dołączyć wcześniej zapisane lokalne artykuły wiki. Skrypt odczytuje wyłącznie wskazany plik. W artykułach pozostają identyfikatory rewizji i odsyłacze.

Polecenie `build_index.py --shared-only --output .eu4/shared` tworzy bazę z kart, strategii i notatek z tego repozytorium. Źródła kart zachowują ścieżki i symbole z gry. Numery wierszy są odczytywane przy budowie z własnej instalacji.

Wyszukiwanie tekstowe SQL FTS5 uzupełnia słownik polskich nazw i identyfikatorów ze skryptów. Przy pytaniach o wynik konkretnej kampanii potrzebny jest opis stanu gry lub zapis. Historia prowincji opisuje stan z danych gry. Sieć handlu pochodzi z definicji węzłów, a sąsiedztwo lądowe wszystkich prowincji wymaga odczytu mapy rastrowej.

### Dołącz mechaniki z EU4 Wiki

`import_wiki.py` przetwarza lokalny eksport MediaWiki (`.xml` lub `.xml.zst`) albo zapisane strony HTML. Opcja `--page` wybiera artykuły z eksportu. HTML zachowuje także wiersze wyrenderowanych tabel. Wariant XML indeksuje tekst, listy i wybrane szablony. Tabele i treści wymagające rozwinięcia innych szablonów najlepiej pozyskać z HTML.

```powershell
python -m pip install -r sources/eu4/mechanics/requirements-wiki.txt
New-Item -ItemType Directory -Force outputs/eu4-wiki-pilot/input
curl.exe --fail --location --output outputs/eu4-wiki-pilot/input/wiki-20260410.xml.zst https://archive.org/download/wiki-eu4.paradoxwikis.com-20260410/eu4.paradoxwikis.com-20260410-history.xml.zst
python sources/eu4/mechanics/import_wiki.py --xml outputs/eu4-wiki-pilot/input/wiki-20260410.xml.zst --page Trade "Trade goods" Economy "Trade company" Relations Alliance "Land warfare" Army Province Institutions Absolutism "Subject nation" --archive-url https://archive.org/details/wiki-eu4.paradoxwikis.com-20260410 --license "Attribution-ShareAlike 3.0" --output outputs/eu4-wiki-pilot/wiki-xml.jsonl
python sources/eu4/mechanics/build_index.py --shared-only --wiki-jsonl outputs/eu4-wiki-pilot/wiki-xml.jsonl --output outputs/eu4-wiki-pilot/xml
```

Przykład z migawką HTML. Do `--html` można podać kilka plików.

```powershell
curl.exe --fail --location --output outputs/eu4-wiki-pilot/input/Trade.html https://web.archive.org/web/20250808154827/https://eu4.paradoxwikis.com/Trade
python sources/eu4/mechanics/import_wiki.py --html outputs/eu4-wiki-pilot/input/Trade.html --output outputs/eu4-wiki-pilot/wiki-trade-html.jsonl
python sources/eu4/mechanics/build_index.py --shared-only --wiki-jsonl outputs/eu4-wiki-pilot/wiki-trade-html.jsonl --output outputs/eu4-wiki-pilot/html-trade
```

W czasie pilotażu oficjalne API, `Special:Export` i zwykła strona EU4 Wiki zwracały stronę weryfikacji. Wykorzystane archiwum XML zawierało rewizje zebrane 10 kwietnia 2026 r. Osiem migawek HTML pochodziło z Wayback Machine. Daty rewizji i migawek określają pochodzenie treści. Wersja gry jest zapisywana z etykiety danej sekcji, jeśli występuje. Ogólna etykieta artykułu i uwagi o DLC pozostają osobnymi polami. [Archiwum XML i metadane licencji](https://archive.org/details/wiki-eu4.paradoxwikis.com-20260410) · [Przykładowa migawka](https://web.archive.org/web/20250808154827/https://eu4.paradoxwikis.com/Trade)

Pobrane materiały i wygenerowane bazy trzymaj w `outputs/`. Rekord wiki zachowuje odsyłacz do sekcji, rewizję i metadane licencji ze źródła. W próbie XML dodał 328 fragmentów z 12 artykułów. HTML dodał 295 fragmentów z ośmiu artykułów.

Wyszukiwanie ma polskie odpowiedniki nagłówków dla tematów z pilotażu. Na 12 polskich pytaniach z tego zakresu w pierwszej szóstce wyników była oczekiwana sekcja wiki w 12 przypadkach dla XML i w 9 dla HTML. Trzech artykułów z tych pytań nie było w zbiorze HTML. Próba mierzyła dobór sekcji dla wybranych terminów. Do sprawdzenia innych tematów i odpowiedzi modelu potrzeba osobnej ewaluacji.

### Włącz wyszukiwanie po znaczeniu

Zainstaluj biblioteki z [pliku wymagań](requirements.txt) w Pythonie 3.12 lub nowszym. Umieść pliki `tokenizer.json` oraz `onnx/model_int8.onnx` z eksportu modelu E5 w katalogu `embedding-model` obok bazy z nazwami `tokenizer.json` i `model_int8.onnx`. Zbuduj wektory raz po każdej przebudowie bazy.

```powershell
python -m pip install -r sources/eu4/mechanics/requirements.txt
python sources/eu4/mechanics/semantic.py --db outputs/eu4-gameplay/mechanics/knowledge.sqlite3 --model-dir outputs/eu4-gameplay/mechanics/embedding-model --output outputs/eu4-gameplay/mechanics/semantic
```

Klient szuka po polsku i angielsku. Wektory reguł są liczone lokalnie na CPU, a dane historyczne wyszukiwane tekstowo. Gemma porządkuje kandydatów przed przygotowaniem cytowanej odpowiedzi. [Model multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small), [eksport INT8](https://huggingface.co/Xenova/multilingual-e5-small/tree/main/onnx)

## Podłącz źródła w aplikacji obsługującej MCP

W środowisku Pythona używanym przez hosta zainstaluj oficjalne SDK przez `python -m pip install mcp==1.30.0`. W konfiguracji hosta wskaż Python jako `command` oraz bezwzględne ścieżki do skryptu i bazy jako `args`.

```json
{
  "mcpServers": {
    "eu4": {
      "command": "C:/sciezka/do/python.exe",
      "args": ["D:/projekt/sources/eu4/mechanics/mcp_server.py", "--db", "D:/dane/knowledge.sqlite3"]
    }
  }
}
```

- `search_eu4(query, limit)` zwraca krótkie trafienia z tekstem i danymi źródła.
- `read_eu4_record(chunk_id)` otwiera wskazany fragment. `related` pokazuje odsyłacze po symbolach, a `other_sections` pozostałe fragmenty tej samej reguły.
- `find_eu4_symbol(symbol, family)` odczytuje definicję po identyfikatorze i rodzinie danych.
- `trace_eu4_flag(flag)` odróżnia zapis flagi, sprawdzenie i usunięcie, podając zakres, plik i wiersz.
- `trace_eu4_trade(origin, destination)` wyznacza skierowaną ścieżkę z identyfikatorów węzłów i zwraca jej definicje.

Narzędzie korzysta z lokalnego pliku w trybie odczytu. Klient Gemmy przesyła kontekst do lokalnego modelu wyłącznie przez localhost. Wersja gry, warunki DLC i zakres dowodu pozostają widoczne w zwracanych danych. [Dokumentacja MCP](https://modelcontextprotocol.io/docs/learn/architecture), [Gemma 4 E4B](https://ollama.com/library/gemma4%3Ae4b)

## Porównaj odpowiedzi

```powershell
python sources/eu4/mechanics/evaluate.py --db outputs/eu4-gameplay/mechanics/knowledge.sqlite3 --url http://127.0.0.1:11434 --output wyniki-eu4.json
```

Test wykorzystuje sześć pytań z odpowiedzią sprawdzalną w plikach gry i jedno pytanie wymagające danych z kampanii. Każde pytanie jest wysyłane do tej samej Gemmy z kontekstem i bez niego. Dopasowanie wzorców wspiera ręczną ocenę odpowiedzi, kolejności warunków i zgodności cytowań.

Aby zadać własny zestaw pytań w ich oryginalnym brzmieniu, dodaj `--questions zestaw.json`. Plik ma zawierać tablicę obiektów z polami `id`, `question`, `expected`, `required` i `sources`. Raport zachowuje kryteria, cytowane fragmenty, wybraną metodę odpowiedzi i czas. Wyniki sprawdź według klucza i źródeł.

W publicznym repozytorium jest kod i nasze opracowania. Baza z treścią plików instalacji powstaje lokalnie.

## Rozszerzenia bazy i wyszukiwanie hybrydowe

Przy budowie z instalacji gry `build_index.py` uruchamia rozszerzenia z [`extensions.py`](extensions.py). Każde dokłada własne tabele i karty. Błąd jednego rozszerzenia trafia do `coverage.json` (`extensions`) i nie zatrzymuje budowy bazy. `--no-extensions` buduje samą bazę podstawową.

```powershell
python sources/eu4/mechanics/import_wiki.py --xml outputs/eu4-wiki-pilot/input/wiki-20260410.xml.zst --all --archive-url https://archive.org/details/wiki-eu4.paradoxwikis.com-20260410 --license "Attribution-ShareAlike 3.0" --output outputs/eu4-wiki-full/wiki-full.jsonl
git clone --depth 1 https://github.com/cwtools/cwtools-eu4-config outputs/sources/cwtools-eu4-config
python sources/eu4/mechanics/build_index.py --game-dir "D:/Gry/Steam/steamapps/common/Europa Universalis IV" --wiki-jsonl outputs/eu4-wiki-full/wiki-full.jsonl --output outputs/eu4-gameplay/rag2
```

| Moduł | Co dodaje | Rodziny i tabele | Liczba w 1.37.5.0 |
| --- | --- | --- | --- |
| [`script_terms.py`](script_terms.py) | Słownik warunków, efektów, modyfikatorów i zakresów skryptu z cwtools-eu4-config (MIT, commit `a85622d`). Katalog wskazuje `EU4_CWTOOLS_DIR`. | `script_terms`, `script_term` | 891 warunków, 588 efektów, 673 modyfikatory, 178 łączników zakresu |
| [`extract_progress.py`](extract_progress.py) | Drzewa misji z kolejnością i wymaganiami, osiągnięcia, metadane wersji gry. | `mission_series`, `achievements`, `game_version`, `mission`, `achievement` | 1422 serie, 4813 misji, 373 osiągnięcia |
| [`extract_map.py`](extract_map.py) | Sąsiedztwo z `provinces.bmp` i `adjacencies.csv`, przynależność do obszarów, regionów i węzłów handlu oraz stan prowincji 11.11.1444. | `provinces`, `map_areas`, `province`, `adjacency` | 3925 prowincji, 23 142 krawędzie, 882 obszary |
| [`modifiers_index.py`](modifiers_index.py) | Odwrotny indeks: modyfikator → każde źródło z wartością i warunkami. Rozpoznaje polskie nazwy („dyscyplina”, „koszt rdzeniowania”). | `modifier_sources`, `modifier_source`, `modifier_label` | 677 kluczy, 27 582 źródła |
| [`ref_graph.py`](ref_graph.py) | Typowany graf odwołań: wywołanie wydarzenia, flaga ustawiona i sprawdzana, nadanie modyfikatora, wymagana misja, użycie skryptu i inne. | `edge` | 148 895 krawędzi |

[`import_wiki.py --all`](import_wiki.py) importuje całą wiki z lokalnego zrzutu XML: 1467 artykułów, 14 610 fragmentów, 5887 przekierowań jako aliasy (np. AE, WE, Coring). Artykuły z etykietą wersji starszą niż 1.30 mają pole `stale` i niższą pozycję w wynikach. Szablony `#lst` (2242 wystąpienia) są pomijane, a ich treść jest na stronach źródłowych.

Biblioteki bez etapu budowy:

- [`conditions.py`](conditions.py) parsuje bloki `trigger`, `potential` i `allow`, objaśnia je po polsku i sprawdza je w trzech stanach: spełniony, niespełniony, nieznany. Brak danych w stanie gry zawsze daje „nieznany”. Polskie frazy pokrywają 92% wystąpień warunków w misjach i decyzjach, a ewaluator 88%. Liczba w warunku `adm_tech = 10` oznacza „co najmniej”, co potwierdzają podpowiedzi gry.
- [`lexicon_pl.py`](lexicon_pl.py) to 554 polsko-angielskie hasła EU4 z odmianą (np. „zmęczeniem wojną” → war exhaustion, „Rzeczpospolitą” → PLC). Każdy termin, symbol i tag sprawdzono w bazie 1.37.5.0.
- [`retrieve.py`](retrieve.py) wyszukuje hybrydowo. Opis niżej.
- [`tools.py`](tools.py) udostępnia narzędzia MCP z rozszerzeń.

### Jak działa wyszukiwanie hybrydowe

`retrieve.hybrid_context(db, pytanie, limit)` zwraca rekordy w tym samym formacie co `search.context`. Dodatkowe pole `retrieval` mówi, które generatory wskazały źródło. Z tej funkcji korzystają `search_eu4` w MCP i `ask.py`. `python sources/eu4/mechanics/retrieve.py "pytanie" --db ...` pokazuje diagnostykę: intencje, terminy, czas każdego generatora.

1. **Intencja.** Reguły nad znormalizowanym pytaniem rozpoznają m.in. warunki, odblokowanie, źródło modyfikatora, geografię, osiągnięcie i strategię. Każda intencja podnosi pozycję właściwych rodzin. Rodziny pochodne (karty modyfikatorów, prowincji, terminów) mają karę, gdy pytanie nie dotyczy ich intencji, bo ich polskie aliasy pasują do wielu pytań.
2. **Generatory kandydatów.** Dotychczasowa kaskada `search.context`, dokładne symbole i aliasy, fragmenty pytania jako frazy w tytułach („One Faith”), treści państwa z tagu (`POL_ideas`, drzewa misji), BM25 po polskich rdzeniach słów, BM25 po angielskich terminach ze słownika, BM25 w rodzinach intencji, wektory E5 (gdy są) i indeksy specjalne: karta modyfikatora, karta prowincji. Dla pytań o warunki i odblokowanie najlepsze źródła rozwijane są grafem odwołań (personalizowany PageRank do dwóch kroków).
3. **Fuzja.** Ważone Reciprocal Rank Fusion (k = 60) na poziomie dokumentu. Zgodność kilku niezależnych generatorów dodatkowo podnosi wynik.
4. **Dywersyfikacja.** Maximal Marginal Relevance (λ = 0,78, podobieństwo Jaccarda słów) usuwa prawie identyczne źródła.
5. **Pierwsze miejsce.** Pierwszy wynik kaskady zostaje pierwszy, chyba że co najmniej trzy inne generatory, w tym dokładne dopasowanie, wskazują inny dokument. Kaskada była strojona pod pierwszą pozycję, a fuzja poprawia pozycje 2–10.

Terminów ze słownika nie przekazujemy do kaskady jako `extra_terms`. W próbie obniżyło to trafienie na pierwszej pozycji z 55% do 38%, bo ogólne słowa stają się odgadywanymi symbolami.

### Oceń wyszukiwanie

[`eval_retrieval.py`](eval_retrieval.py) mierzy dobór źródeł bez modelu na [148 polskich pytaniach](eval/retrieval-golden.json) w 11 kategoriach. Cele sprawdzono w bazie i w plikach gry. `--check` pokazuje cele nieobecne w danej bazie.

```powershell
python sources/eu4/mechanics/eval_retrieval.py --db outputs/eu4-gameplay/rag2/knowledge.sqlite3 --retriever search:context --retriever retrieve:hybrid_context --markdown raport.md
```

Pomiar z 2026-12-13 na pełnej bazie 1.37.5.0 (76 599 rekordów, bez wektorów E5), w procentach:

| Wyszukiwanie | hit@1 | hit@3 | hit@10 | MRR | nDCG@10 | p50 / p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `search.context` na bazie bez rozszerzeń i bez pełnej wiki | 55,3 | 68,1 | 78,7 | 62,7 | 45,0 | 72 / 449 ms |
| `search.context` na pełnej bazie | 57,4 | 73,0 | 80,4 | 65,8 | 46,7 | 68 / 247 ms |
| `retrieve.hybrid_context` na pełnej bazie | 56,8 | 77,7 | 86,5 | 68,3 | 51,6 | 362 / 744 ms |

Największa poprawa jest w źródłach modyfikatorów (hit@3 z 66,7 do 91,7), osiągnięciach (60 → 80), wiki (68,8 → 81,2) i treściach państw (46,7 → 60). Słabiej niż kaskada wypadają pytania o mechanikę i odblokowanie (hit@3 o 7–8 punktów niżej).

Wyniki porównuj tylko na tej samej bazie, bo nowe rodziny zmieniają dostępne cele. Zbiór jest mały, więc różnice rzędu jednego punktu nie są rozstrzygające.

### Narzędzia MCP z rozszerzeń

- `explain_eu4_conditions(symbol, facts)` objaśnia warunki misji, decyzji lub wydarzenia. Z `facts`, czyli stanem kraju gracza, ocenia każdy warunek.
- `eu4_modifier_sources(name, limit, choices_only)` pokazuje, skąd wziąć modyfikator. `choices_only` pomija modyfikatory zdarzeń i statyczne, np. poziomy trudności.
- `eu4_province(name_or_id)` i `eu4_province_route(origin, destination, allow_sea)` opisują prowincję i wyznaczają drogę.
- `eu4_mission_path(symbol)` podaje misje poprzedzające w kolejności wykonania.
- `eu4_script_term(name, kind)` objaśnia termin skryptu.
- `eu4_why_connected(source, target)` pokazuje łańcuch odwołań, np. misja → flaga → decyzja, z plikami i wierszami.

Narzędzie bez tabeli rozszerzenia zwraca komunikat o brakujących danych.

### Ograniczenia

- Wektory E5 dla pełnej bazy (76 599 rekordów) nie były liczone w tej próbie. Bez nich generator semantyczny jest pominięty.
- Teren prowincji pochodzi tylko z jawnych `terrain_override` (2336 prowincji). Kanały są krawędziami także przed ich zbudowaniem.
- Ewaluator warunków nie obsługuje jeszcze triggerów handlu (`trade_share`), zmiennych ani wielkich projektów.
- Opisy cwtools są po angielsku i dotyczą walidacji, a nie liczbowych skutków.

## Sprawdzone rozwiązania pokrewne

- `eu4-kb` rozwiązuje dwa oddzielne problemy. Tłumaczy skrypty i lokalizację gry na czytelne reguły, potem łączy wyszukiwanie wektorowe z BM25. Nasz indeks zachowuje surowy fragment i dołącza sprawdzone karty oraz odczyty jednostek i modyfikatorów. [Architektura eu4-kb](https://github.com/torisu233/eu4-kb#architecture)
- `eu4-indexer` udostępnia dokładny odczyt typu i klucza oraz graf odwołań. Nasze narzędzie śladu flagi rozróżnia ustawienie, sprawdzanie i usunięcie. Można tak prześledzić misję Je Maintiendrai, flagę `ned_ignore_tech_requirement_netherlands` i decyzję formowania. [eu4-indexer v0.4.0](https://github.com/Golden-Pigeon/eu4-indexer/releases/tag/v0.4.0)
- PlanRAG używa m.in. problemu lokowania kupców w EU4, aby odróżnić reguły mechaniki od danych koniecznych do decyzji w konkretnej sytuacji. W naszej bazie statyczna sieć handlu nie zna dochodu w zapisie kampanii. [PlanRAG, przykład EU4](https://openreview.net/pdf?id=4sajV6NEnWE)
