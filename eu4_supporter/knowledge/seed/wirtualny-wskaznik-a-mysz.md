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
Kliknięcia i najechania wykonuję wirtualnym wskaźnikiem gry, niezależnym od prawdziwej myszy gracza. Gdy skończę, oddaję wskaźnik graczowi (zwolnienie wskaźnika), żeby nie wisiała podpowiedź i żeby gra znów słuchała jego myszy. Niektóre rzeczy gra pokazuje tylko pod prawdziwą myszą: np. odmowy marszu nie widać wirtualnemu wskaźnikowi, więc wynik sprawdzaj odczytem stanu, a nie wyglądem ekranu.
Gdy gracz choć trochę ruszy prawdziwą myszą, gra od razu wraca do niej (tongs_cursor pokazuje pointer "mouse"), a mysz poza oknem gry przewija kamerę przy krawędzi. Dlatego: tongs_move na środek okna przed tongs_province_goto i zaraz po nim; odczytowi tongs_cursor ufaj tylko przy pointer "tongs", inaczej tongs_move jeszcze raz (do 3 razy); jeśli pod kursorem jest inna prowincja niż cel, pokaż cel jeszcze raz. Ruch, odczyt i kliknięcie rób bez przerw między nimi. Podpowiedź: tongs_move na (x+1, y), potem na (x, y), odczekaj ok. 0,6 s, sprawdź pointer "tongs" i dopiero wtedy czytaj ToolTip.
