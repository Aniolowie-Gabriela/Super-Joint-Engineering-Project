# Narzędzia deweloperskie (stan na 2026-12-10)

Uruchamiaj z katalogu projektu: `.venv\Scripts\python.exe -B tools\dev\<skrypt>.py`
(z `PYTHONPATH=.`, jeśli import `eu4_supporter` się nie powiedzie).

- `save_anthropic_key.py` — bierze klucz Anthropic ze schowka (czyści spacje/podziały linii), sprawdza
  go w API i zapisuje w Menedżerze poświadczeń („EU4 Supporter”/„anthropic”). Nie wypisuje klucza.
- `run_e2e.py` — test końcowy przez `SupporterRuntime` jak w nakładce: „Ustaw kraj”, pytanie w trakcie,
  pytanie o rywali + parafraza (trafienie w pamięć), zamknięcie. `--dry-model` = atrapa modelu,
  `--round N` = numer przebiegu. Wymaga klucza Anthropic (poza `--dry-model`).
- `overlay_live.py` — uruchamia prawdziwą nakładkę na ~20 s, mierzy fokus, robi zrzut tylko gdy EU4
  jest na wierzchu.
- `live.py` — woła pojedyncze procedury przez most tak jak agent (np. `game_country_overview`).

Ścieżki wyjściowe w skryptach mogą wskazywać na stary scratchpad sesji — popraw je przed użyciem.
