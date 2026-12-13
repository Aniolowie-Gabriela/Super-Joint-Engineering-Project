---
id: "jak-wykonac-akcje-dyplomatyczna"
title: "Jak wykonać akcję dyplomatyczną"
kind: "jak_w_grze"
tags: ["dyplomacja", "interfejs", "sojusze", "rywale"]
patch: "1.37"
confidence: "pewne"
sources: []
created: "2026-12-10"
updated: "2026-12-10"
---
Najprościej: game_diplomatic_action z tagiem kraju i tekstem akcji jak w grze (angielski interfejs, np. "Improve Relation", "Form Alliance", "Royal Marriage", "Warn"); confirm=false tylko czyta okno i anuluje. Procedura podaje powód gry, gdy akcja jest niedostępna.
Ręcznie (zmierzone na 1.37.5): otwórz stolicę kraju docelowego (tongs_province_open z id jego stolicy; nie używaj przypadkowo otwartej prowincji, bo akcja trafi do złego kraju), kliknij provinceview//button_diploaction, otworzy się countrydiplomacyview z listą countrydiplomacyview/diploaction_list. Część akcji siedzi w zwiniętych kategoriach: kliknij kategorię i przeczytaj listę od nowa (indeksy się przesuwają). Raz zmierzono, że kliknięcie kategorii zamknęło cały widok: wtedy otwórz go ponownie i spróbuj raz jeszcze. Wyłączony przycisk akcji: przeczytaj powód z podpowiedzi (game_tooltip). Akcję zatwierdzasz w oknie DefaultDiplomacyDialog przyciskiem Confirm. Sprawdź liczbę dyplomatów na górnym pasku przed i po, potem zamknij widok.
