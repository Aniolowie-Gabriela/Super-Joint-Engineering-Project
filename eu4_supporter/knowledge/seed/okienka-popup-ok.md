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
Okno DefaultPopup to komunikat gry (bywa ich kilka naraz: DefaultPopup[1], DefaultPopup[2]...). Zamykaj je przyciskiem OK: AgreeButton, a gdy go nie ma, CenterOK. Nigdy nie klikaj w nim "Go to" (DeclineButton): przenosi kamerę i otwiera inne widoki, co rozbija bieżącą czynność. Przed zamknięciem przeczytaj Header i Line1..Line4 i przekaż graczowi treść. Okna potwierdzeń (DefaultConfirm: Ok, DefaultDiplomacyDialog: Confirm) zatwierdzaj tylko wtedy, gdy są częścią tego, o co prosił gracz; w pozostałych przypadkach anuluj.
