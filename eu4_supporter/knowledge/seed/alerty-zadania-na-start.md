---
id: "alerty-zadania-na-start"
title: "Alerty na górze ekranu: lista spraw do ustawienia"
kind: "jak_w_grze"
tags: ["alerty", "interfejs", "start_kampanii"]
patch: "1.37"
confidence: "pewne"
sources: []
created: "2026-12-10"
updated: "2026-12-10"
---
Ikony alertów (alerts_parent) pod górnym paskiem to gotowa lista spraw do ustawienia (np. wolne miejsce doradcy albo brak rywali). Na początku kampanii przejrzyj je jako pierwsze, zamiast szukać problemów po całym interfejsie.
Jeśli masz narzędzia game_alerts (lista alertów z opisami) i game_alert_open (otwiera okno, którego alert dotyczy), używaj ich; w przeciwnym razie odczytaj alerts_parent przez game_ui_read i podpowiedzi przez game_tooltip. Alert to tylko wskazówka gry: o tym, czy go posłuchać (np. kogo wziąć na rywala), decyduj po sprawdzeniu notatek.
