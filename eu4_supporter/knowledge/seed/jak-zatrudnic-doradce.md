---
id: "jak-zatrudnic-doradce"
title: "Jak zatrudnić doradcę"
kind: "jak_w_grze"
tags: ["doradcy", "dwor", "interfejs"]
patch: "1.37"
confidence: "pewne"
sources: []
created: "2026-12-10"
updated: "2026-12-10"
---
Najprościej: game_advisor_candidates (slot adm/dip/mil) pokazuje kandydatów z ceną i kosztem miesięcznym, potem game_advisor_hire ze slotem i nazwiskiem albo numerem. Procedura sama sprawdza złoto i zamyka widok.
Ręcznie (zmierzone na 1.37.5): kliknij topbar/player_shield (herb kraju), w widoku kraju zakładka dworu (countryview/countryview_tabs/tab_court), otwiera się countrycourtview. Miejsca doradców to countrycourtview/abilities_listbox/countrycourtview_abilitylistitem[1..3]: 1 = administracyjny (ADM), 2 = dyplomatyczny (DIP), 3 = wojskowy (MIL); kliknij advisor_button w wybranym miejscu. Lista kandydatów: countrycourtview/court_select/court_select_slider. Po wyborze kandydata pojawia się okno DefaultConfirm: zatwierdź przyciskiem Ok. Potem sprawdź złoto na górnym pasku i nazwisko w miejscu doradcy, i zamknij widok przyciskiem close_button.
Zatrudnienie do zajętego miejsca zastępuje obecnego doradcę: rób to tylko, gdy gracz tego chce.
