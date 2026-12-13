# Reddit w EU4 Supporterze

Supporter umie czytać r/eu4, czyli najlepsze rady graczy. Robi to przez oficjalne API Reddita.
Do tego potrzebuje **twojej** aplikacji na Reddicie. Bez niej Supporter działa normalnie, tylko
korzysta z wiki EU4 i forum Paradoxu.

## Najpierw ważne

- Od 31 października 2026 Reddit nie przyjmuje nowych próśb o dostęp do API. Jeśli nie masz już
  zatwierdzonej aplikacji, najpewniej jej nie dostaniesz. Wtedy pomiń tę instrukcję.
- Od 12 stycznia 2027 Reddit odcina aplikacje, które nie zostały u niego zarejestrowane.
- Reddit zapowiada wyłączenie publicznego API w marcu 2027. Potem Reddit w Supporterze przestanie
  działać i trzeba usunąć zebrane notatki (punkt 7).

## 1. Aplikacja na Reddicie

1. Zaloguj się na Reddit i otwórz <https://www.reddit.com/prefs/apps>.
2. Kliknij **create another app** (albo **create app**).
3. Wypełnij:
   - **name**: `eu4-supporter`
   - typ: zaznacz **script**
   - **description**: `Prywatny pomocnik do EU4, tylko czytanie r/eu4`
   - **redirect uri**: `http://localhost:8080`
4. Kliknij **create app**.
5. Zostaw stronę otwartą. Potrzebne będą dwie rzeczy:
   - **identyfikator**: krótki napis pod nazwą aplikacji (pod „personal use script”),
   - **sekret**: napis przy słowie **secret**.

### Gdy Reddit każe prosić o zgodę

Jeśli zamiast formularza widzisz prośbę o rejestrację albo zgodę, to znaczy, że Reddit nie da ci
nowej aplikacji: od 31 października 2026 nie przyjmuje nowych próśb. Nie wypełniaj nic i nie czekaj.
Supporter i tak działa, tylko bez Reddita.

## 2. Wpisz dane do Supportera

Otwórz PowerShell w folderze Supportera (`atlas-eu4`) i wpisz:

```powershell
.\.venv\Scripts\python.exe -m eu4_supporter.reddit setup
```

Program zapyta o trzy rzeczy: identyfikator, sekret i twoją nazwę konta na Reddicie. Przy sekrecie
nie widać wpisywanych znaków. Tak ma być: wklej go (Ctrl+V albo prawy przycisk myszy) i naciśnij
Enter.

Nazwa konta trafia tylko do podpisu zapytań. Reddit tego wymaga.

## 3. Sprawdź, czy działa

```powershell
.\.venv\Scripts\python.exe -m eu4_supporter.reddit check
```

- `OK: Reddit działa.`: gotowe. Uruchom Supportera ponownie.
- `Błąd: …`: komunikat mówi, co zrobić. Najczęściej wystarczy powtórzyć punkt 2.

## 4. Na co dzień

Nic nie musisz robić. Gdy zapytasz o strategię, Supporter najpierw zajrzy do swoich notatek, potem
na Reddit, potem na wiki. Zobaczysz wtedy „Szukam na Reddicie…”.

## 5. Notatki z Reddita na zapas (opcjonalnie)

Supporter może raz przeczytać najlepsze wątki i zapisać z nich krótkie rady. Potem odpowiada od
razu, bez szukania w sieci. Przykład dla Polski:

```powershell
.\.venv\Scripts\python.exe -m eu4_supporter.reddit harvest --country POL --topics "rywale,idee,otwarcie"
```

Na końcu zobaczysz, ile wątków przeczytał i ile notatek zapisał. Każdy wątek kosztuje trochę
tokenów Claude (podaje szacunek). Najpierw możesz podejrzeć, co by przeczytał, bez kosztów:
dopisz `--dry-run`.

## 6. Limity

Reddit pozwala na około 100 zapytań na minutę. Jedno pytanie do Supportera to zwykle 1–3 zapytania,
więc limitu nie zauważysz. Gdy jednak się skończy, Supporter nie każe ci czekać: powie
„Reddit chwilowo ogranicza zapytania” i odpowie z wiki.

## 7. Co jest zapisane i jak to usunąć

- Dane aplikacji Reddita leżą w Menedżerze poświadczeń Windows (tak jak klucz Claude), nigdzie
  indziej. Usuwasz je tak:

  ```powershell
  .\.venv\Scripts\python.exe -m eu4_supporter.reddit forget
  ```

- Notatki z radami leżą w folderze `%LOCALAPPDATA%\EU4 Supporter\wiedza`. Z Reddita są tylko krótkie
  streszczenia, tytuły i linki do wątków, bez cytatów i bez nazw użytkowników. Żeby je streścić,
  Supporter wysyła treść wątku do Claude. Notatki z Reddita usuwasz tak (program zapyta, czy na
  pewno; znika cała notatka, która ma choć jeden link do Reddita):

  ```powershell
  .\.venv\Scripts\python.exe -m eu4_supporter.reddit clean
  ```

Zrób to, gdy kończysz z Redditem albo gdy Reddit wyłączy API (marzec 2027). Tego wymagają zasady
Reddita.
