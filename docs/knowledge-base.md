# Baza wiedzy Supportera: dwie półki i sprawdzanie w plikach gry

Supporter trzyma notatki jako pliki markdown w `%LOCALAPPDATA%\EU4 Supporter\wiedza\` (własne)
i w `eu4_supporter/knowledge/seed/` (wbudowane przepisy na interfejs gry). Kod: `eu4_supporter/knowledge/`
(notatki, spis tytułów, narzędzia `knowledge_*`) i `eu4_supporter/community/verify.py`
(sprawdzanie rad w plikach gry). Stan opisu: 30 grudnia 2026, gra 1.37.5.

## Jak model wybiera notatkę

Bez wyszukiwarki. Przed każdym pytaniem model dostaje spis tytułów (`KnowledgeTools.index`): notatki o kraju
gracza i te bez tagu kraju, najwyżej 80 (`MAX_INDEX`; gdy najstarsze odpadną, spis to mówi). Otwiera je po
numerze: `knowledge_open` z listą `numbers`. Druga prośba o tę samą notatkę przy jednym pytaniu dostaje tylko
wskazanie, że notatka jest wyżej; to samo dotyczy rady z pamięci `community_research`. Przy następnym pytaniu
notatka może wrócić w całości, bo wcześniejszych odczytów już nie ma w kontekście.

Wyszukiwanie BM25 (`KnowledgeBase.search`) zostało tylko w pamięci rad: rozpoznaje pytanie, które już padło.

## Co wolno zapisać

- **Bez stanu kampanii** (`knowledge/general.py`). Badacz pisze dwie rzeczy: odpowiedź na dziś (z liczbami gracza)
  i osobną notatkę dla innych kampanii (`Notatka:`, `Dotyczy:`, linijki). Do notatek i pamięci trafia tylko ta
  druga. Na wszelki wypadek program wyrzuca linijki z datą inną niż start gry, z kwotą po przecinku, z liczbą ze stanu
  gry albo ze zwrotem w rodzaju „masz już”. `knowledge_save` z taką treścią kończy się odmową z podaniem linijki.
- **Kraj tylko tam, gdzie trzeba.** O tagu kraju rady decyduje badacz (`Dotyczy:`), o tagu faktu ścieżka pliku:
  `common/` to zasady dla wszystkich, `missions/`, `decisions/`, `history/` i `events/Flavor…` zostają przy kraju.
- **Krótki, pełny tytuł** (do 80 znaków, od badacza), z krajem i rokiem gry w nawiasie. Bez niego program bierze
  pierwsze zdanie pytania. Inna rada pod tym samym tytułem dostaje numer, nie zastępuje poprzedniej.
- Pytanie, na które odpowiada rada, i rok gry stoją w nagłówku (`question`, `asked_in`). Model ich nie widzi.

## Półki

| Półka (`shelf`) | Co tam leży | Pewność |
|---|---|---|
| **fakty z plików gry** | koszty, warunki, modyfikatory odczytane z plików gry (`gra:ścieżka`) | pewne |
| **rady graczy** | rady z Reddita, wiki EU4 i forum Paradoxu (`community_research`, notatki z adresem www) | według statusu |
| (bez półki) | przepisy „jak_w_grze” i własne notatki Supportera | jak było |

Status rady graczy (`status`) ustawia tylko sprawdzenie w plikach gry:

- **do sprawdzenia**: jeszcze niesprawdzona albo nic nie dało się sprawdzić; to tylko podpowiedź,
- **sprawdzone w plikach**: co najmniej jedno twierdzenie zgodne z plikami gry, żadne sprzeczne
  (twierdzenia, których pliki nie obejmują, nie psują statusu; ich liczba jest w zapisie sprawdzenia),
- **poprawione**: coś było sprzeczne. Błędne linie dostają dopisek „[sprzeczne z plikami gry —
  patrz Poprawka N]” (nic nie jest usuwane), a na końcu notatki jest sekcja
  „Poprawka z plików gry:” z poprawną wartością i `plik:linia`.

Każdy wynik dla modelu zaczyna się etykietą: `[fakt z plików gry]`, `[rada graczy · sprawdzone
w plikach]`, `[rada graczy · poprawione — patrz Poprawka]`, `[rada graczy · do sprawdzenia]`,
`[przepis jak w grze]`, `[własna notatka · pewność]`. Polityka w poleceniu systemowym: liczby
i warunki zawsze z faktów z plików gry albo prosto z plików gry; rady „do sprawdzenia” to tylko
podpowiedź kierunku.

Nagłówek notatki (JSON w liniach `klucz: wartość`) ma nowe pola:

```
shelf: "rady graczy"
status: "poprawione"
game_version: "1.37.5"
verification: {"date": "2026-12-10", "game_version": "1.37.5", "model": "openai/gpt-6-luna",
               "counts": {"zgodne": 2, "sprzeczne": 2, "nie do sprawdzenia": 1}, "usd": 0.0009,
               "claims": [{"claim": "…", "verdict": "sprzeczne", "ref": "decisions/TheCommonwealth.txt:53",
                           "correct": "…"}]}
```

Nowa treść pod tym samym tytułem (np. ponowne pytanie z `force_fresh`) cofa status do
„do sprawdzenia” i kasuje zapis sprawdzenia: nowa treść nie jest sprawdzona.

## Ważność po wersji gry, nie po dniach

Decyzja właściciela (10 grudnia 2026): notatki z półek i pamięć odpowiedzi obowiązują, dopóki
zainstalowana gra ma tę samą wersję co przy zapisie (`game_version`). Wersję Supporter czyta
z `launcher-settings.json` w folderze gry (`"rawVersion": "v1.37.5.0"`), a gdy gry nie znajdzie,
przyjmuje stałą projektu 1.37.5 (`eu4_supporter/knowledge/version.py`).

- Notatki z półki zapisane przy innej wersji gry nie pokazują się w spisie i nie są
  używane jako „podobne pytanie”. Przepisy na interfejs i notatki bez półki pokazują się zawsze.
- Pamięć dokładna (`wiedza\cache\odpowiedzi.jsonl`) ma klucz z wersją gry. Do tego bezpiecznik
  365 dni: trzyma surową odpowiedź dostawcy (tymczasowe linki Google, widżet sugestii Google,
  tekst sprzed sprawdzenia w plikach), a 1.37.5 może już nie dostać łatki, więc bez limitu taki wpis
  żyłby wiecznie. Po roku jedno płatne pytanie (ok. 0,01 USD) zamiast tego. Notatki tego limitu nie mają.
- Dawny limit 60 dni zniknął.

## Sprawdzanie rad w plikach gry

Szczegóły dla gracza (koszt, model, polecenie `verify`): [community-setup.md, punkt 4c](community-setup.md).
Dla zespołu:

1. **Twierdzenia** (`EXTRACT_SCHEMA`): tani model dzieli radę na najwyżej 8 twierdzeń z rodzajem
   (liczba, warunek, koszt, wymaganie, modyfikator, nazwa, strategia) i do 4 słów do szukania
   (identyfikatory skryptów albo angielskie nazwy z gry).
2. **Fragmenty plików gry** (`GameFileSnippets`, lokalnie, tylko odczyt przez `eu4_supporter.game.files`):
   angielskie nazwy -> klucze z `localisation/*_l_english.yml` (bez `_title`/`_desc`) -> definicje
   `klucz = {` w `decisions/`, `missions/`, `common/`, `events/`, `history/countries|diplomacy`.
   Słowo obecne w ponad 40 plikach jest za ogólne: z niego bierzemy tylko definicje. Najwyżej
   3 fragmenty na twierdzenie, razem do 8000 znaków (puste linie i same komentarze pominięte,
   każda linia z numerem). Jedno przejście po ok. 30 MB plików: ok. 2 s.
3. **Werdykty** (`JUDGE_SCHEMA`): model ocenia tylko na podstawie fragmentów. „zgodne” i „sprzeczne”
   muszą wskazać `plik:linia` z pokazanych fragmentów, inaczej werdykt zmienia się na
   „nie do sprawdzenia” (bez oceniania z pamięci); „sprzeczne” bez poprawnej wartości też.
4. **Zapis** (`apply_report`): status, ewentualna poprawka, zapis sprawdzenia; fakty (zgodne
   i sprzeczne z poprawną wartością) jako notatki „fakty z plików gry” z tagami tematu rady
   oraz `z_weryfikacji` (kraj tylko przy plikach jednego kraju), źródło `gra:ścieżka`, bez duplikatów po tytule (najwyżej 5 na radę). Gdy
   treść rady zmieniła się w trakcie sprawdzania, wynik jest odrzucany.

Kiedy biegnie: po każdej nowej notatce z `community_research` **w tle** (odpowiedź wraca do modelu
od razu, jedno sprawdzenie naraz, to samo id nie dwa razy); w `harvest` i `ask` w konsoli od razu.
Bez klucza (Anthropic ani OpenAI) albo bez plików gry notatka zostaje „do sprawdzenia”.

Model: `claude-haiku-5-5` z kluczem Anthropic, inaczej OpenAI `gpt-6-luna`; `SUPPORTER_VERIFY_MODEL`
zmienia model. Oba po 0,10 / 0,50 USD za 1M tokenów; limity: 2000 + 3000 tokenów wyjścia, więc
najgorszy przypadek to ok. 0,003 USD, typowo 0,001 USD. Koszt w polach `verify_*` licznika
`uzycie_wyszukiwarki.json`.

## Migracja starych notatek i pamięci

- Notatki bez `shelf`/`status` dostają przy odczycie: tag `spolecznosc` -> „rady graczy”, rodzaj
  `fakt_z_plikow` -> „fakty z plików gry”, reszta bez półki; status „do sprawdzenia”; wersja 1.37.5.
  Plik zmienia się dopiero przy następnym zapisie albo sprawdzeniu notatki.
- Wtrącone odnośniki z odpowiedzi modelu („([reddit.com](https://…?utm_source=openai))”) i parametry
  `utm_*` są usuwane przy odczycie i zapisie notatki (źródła są osobną listą w nagłówku).
- Rady sprzed 30 grudnia 2026 (bez pola `question`): przy odczycie pytanie i rok przechodzą ze stopki do nagłówka,
  linijki ze stanem tamtej kampanii znikają, a tytuł „Rady graczy…”, zwykle ucięty, zastępuje pierwsze zdanie pytania. Rada, z której
  nic by nie zostało, jest pomijana. Fakty z `common/` tracą tag kraju odziedziczony po radzie.
- Wpisy pamięci z `"patch": "1.37"` są czytane jako 1.37.5 i działają dalej.
- Stare rady sprawdzisz poleceniem `python -m eu4_supporter.community verify` (`--dry-run` pokazuje listę).
