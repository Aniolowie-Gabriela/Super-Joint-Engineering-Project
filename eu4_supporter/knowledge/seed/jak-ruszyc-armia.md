---
id: "jak-ruszyc-armia"
title: "Jak ruszyć armią do prowincji"
kind: "jak_w_grze"
tags: ["armia", "wojna", "interfejs", "dostep_wojskowy"]
patch: "1.37"
confidence: "pewne"
sources: []
created: "2026-12-10"
updated: "2026-12-10"
---
Najprościej: game_army_move (armia: id z tongs_units albo nazwa, province_id celu) albo game_armies_move dla kilku rozkazów naraz.
Ręcznie (zmierzone na 1.37.5): zaznacz armię w outlinerze (outliner//outliner_unit_entry*/entry_text); gdy jej tam nie ma, kliknij jej ikonę na mapie (//unit_mapicon*). Potem ustaw kamerę na prowincji docelowej (tongs_province_goto), upewnij się, że wskaźnik jest nad tą prowincją, i kliknij prawym przyciskiem.
Gra nie pokazuje celu marszu ani nie potwierdza przyjęcia rozkazu: mów graczowi, że rozkaz wydany, a położenie armii sprawdź później. Marsz na ziemię kraju, z którym nie masz prawa przejścia (dostęp wojskowy), sojuszu ani zwierzchnictwa, gra po cichu odrzuca; prowincja morska jest nieosiągalna dla armii lądowej.
