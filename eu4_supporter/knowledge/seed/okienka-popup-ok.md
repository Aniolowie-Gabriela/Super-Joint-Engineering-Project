---
id: "okienka-popup-ok"
title: "Okienka z komunikatem gry (DefaultPopup)"
kind: "jak_w_grze"
tags: ["interfejs", "okna"]
patch: "1.37"
confidence: "pewne"
sources: []
created: "2026-12-10"
updated: "2026-12-10"
---
Okno DefaultPopup to komunikat gry (bywa ich kilka naraz: DefaultPopup[1], DefaultPopup[2]...). Treść jest w Header i Line1..Line4: przeczytaj ją i przekaż graczowi. game_close_windows zamyka takie komunikaty przyciskiem OK i podaje ich treść.
Okna potwierdzeń (DefaultConfirm, DefaultDiplomacyDialog) należą do gracza: przeczytaj, o co pytają, i doradź. Pamiętaj, że game_close_windows je anuluje, więc nie używaj go, gdy gracz ma takie okno otwarte.
