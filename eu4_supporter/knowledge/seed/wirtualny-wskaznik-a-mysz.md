---
id: "wirtualny-wskaznik-a-mysz"
title: "Wirtualny wskaźnik a prawdziwa mysz gracza"
kind: "jak_w_grze"
tags: ["interfejs", "wskaznik", "mysz"]
patch: "1.37"
confidence: "pewne"
sources: []
created: "2026-12-10"
updated: "2026-12-10"
---
Najechania i otwieranie okien wykonuję wirtualnym wskaźnikiem gry, niezależnym od prawdziwej myszy gracza. Gdy gracz ruszy myszą, gra na chwilę wraca do niej: odczyt podpowiedzi (game_tooltip) może wtedy trafić w pustkę. Powtórz go raz, zanim uznasz, że podpowiedzi nie ma.
Niektóre rzeczy gra pokazuje tylko pod prawdziwą myszą, np. odmowę marszu.
