---
id: "escape-otwiera-menu-gry"
title: "Escape dwa razy otwiera menu gry"
kind: "jak_w_grze"
tags: ["interfejs", "okna", "klawisze"]
patch: "1.37"
confidence: "pewne"
sources: []
created: "2026-12-10"
updated: "2026-12-10"
---
Pierwszy Escape zamyka otwarte okno, drugi otwiera menu gry (okno "menu"). Nie naciskaj Escape dwa razy z rzędu. Okna zamykaj ich własnym przyciskiem zamknięcia (close_button) albo procedurą game_close_windows. Jeśli menu gry jednak się otworzyło, zamknij je jednym Escape i sprawdź odczytem okien, że zniknęło.
