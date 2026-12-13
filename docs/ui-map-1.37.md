# Mapa interfejsu EU4 1.37.5 dla Tongs (zmierzona na żywo 2026-12-10)

Okno 1920×1080, ui_scale 1.5, angielski interfejs, polskie nazwy armii i prowincji.
Selektory w składni `tongs_ui_click`. „Potwierdzenie” = `DefaultConfirm/AgreeButton` („Ok”),
odrzucenie = `DefaultConfirm/DeclineButton` („Cancel”); tytuł i opis w `DefaultConfirm/Title`
i `DefaultConfirm/Description`.

## Zasady ogólne

- **Wskaźnik.** Wirtualny wskaźnik Tongs działa, dopóki nie ruszy się prawdziwa mysz. Mysz poza oknem
  gry (np. na drugim monitorze) po ruchu jest widziana przy krawędzi: **kamera przewija się do
  krawędzi mapy**. Przed każdą operacją z kamerą i podpowiedzią trzeba przejąć wskaźnik
  (`tongs_move` na środek) i sprawdzać `tongs_cursor.pointer == "tongs"`. Same kliknięcia są
  atomowe.
- **Podpowiedzi.** Odczyt działa tylko nad widżetami interfejsu: ruch do (x+1, y), potem do (x, y),
  0,6 s, `ToolTip`. **Na mapie wirtualny wskaźnik nie wywołuje podpowiedzi.** Nie da się nią
  potwierdzić rozkazu marszu.
- **Escape.** Drugi Escape otwiera menu gry (`menu`). Okna zamyka się ich `close_button`.
- **Wyskakujące okienka** `DefaultPopup[n]` (np. „Herald from…”, „News from the Holy See”): zamykanie
  przez `AgreeButton` („OK”) albo `CenterOK`. `DeclineButton` to „Go to” i **przesuwa kamerę**.
  Okienka zasłaniają środek mapy.
- **Listy przewijane** (`standardlistbox_slider`): odczyt widzi tylko widoczne wpisy. Dalsze wpisy
  wymagają przewinięcia (`tongs_scroll` nad listą). W procedurach tego jeszcze nie ma.
- **Okna-sieroty.** Po niektórych potwierdzeniach drzewo pokazuje okna najwyższego poziomu w rodzaju
  `estate_item[1]` albo `crown_land_interaction…`. To nieaktualne widżety po przeładowaniu interfejsu;
  należy je ignorować.

## Blokada prawdziwej myszy na czas kliknięć

`eu4_supporter/game/input_guard.py`. Procedura obejmuje blokadą tylko sekwencję „wskaż, sprawdź,
kliknij”: `_Run.click`, `click_by_point`, `_click_row`, kliknięcie suwaka budżetu, alertu, armii
na mapie i rozkaz marszu (razem ze skokiem kamery). Odczyty, podpowiedzi i cała tura modelu działają
bez blokady.

- Hak `WH_MOUSE_LL` (bez uprawnień administratora) na osobnym wątku połyka ruch, wciśnięcia
  przycisków i kółko prawdziwej myszy. Puszczenie przycisku zawsze przechodzi, żeby przycisk nie
  „zawisł”. Zdarzenia z flagą `LLMHF_INJECTED` też przechodzą.
- **Tongs nie idzie przez system.** `tongs_move` i `tongs_click_point` ustawiają wskaźnik w procesie
  gry („the real cursor does not move”), a klawisze trafiają do kolejki SDL gry. Hak ich nie widzi,
  więc filtrowanie po `LLMHF_INJECTED` niczego Tongs nie zabiera. Sprawdzone 2026-12-10: hak
  odbiera ruch z `SendInput` z flagą 1 i połyka go, gdy ma połknąć.
- **Zmierzone na żywo 2026-12-10** (EU4 1.37.5; ruch z `SendInput` co 4 ms, ±25 px, w teście
  traktowany jak prawdziwa mysz). Połknięty ruch nie dociera do gry, także przez raw input.
  `tongs_move` + `tongs_cursor` dały `pointer: "tongs"` 15 razy na 15 z blokadą i 0 na 15 bez
  niej. Ruch o ±1 px w ogóle nie odbiera wskaźnika: gra ma próg. Suwak budżetu z blokadą udał się
  6 razy na 6 (wskazanie za pierwszym razem), a bez niej 0 na 5 (`covered`). Rozkaz marszu z
  blokadą udał się 2 razy na 2, a bez niej 0 na 2. Zamknięcie okien z blokadą: jedno kliknięcie.
  Bez blokady: `covered`, potem Escape. Typowe objęcie trwa 0,4–1,7 s, bo jedno wywołanie Tongs
  zajmuje około 0,35 s. Szukanie punktu marszu po 25 punktach trwa ponad 5 s, więc tnie je
  strażnik. Hak odpowiada w czasie poniżej 16 ms.
- Jedno objęcie trwa najwyżej 5 s. Pilnuje tego zegar w samym haku oraz osobny timer. Potem mysz
  jest wolna przez co najmniej 1 s. Klawiatura nigdy nie jest blokowana. Esc w czasie blokady
  od razu oddaje mysz i wyłącza blokadę na 10 s.
- Ustawienie „Blokuj mysz, gdy Supporter klika” to `ui.json` w folderze danych z kluczem
  `mouse_lock`. Domyślnie jest włączone, a brak klucza albo zła wartość też oznacza włączenie.
  Kod czyta je przy każdym objęciu. Poza Windows, gdy hak się nie założy albo gdy nie da się
  uruchomić timera, blokada zdejmuje hak, do końca procesu nic nie robi i zapisuje jedną linię
  w logu. Hak nigdy nie zostaje bez timera.

## Alerty przy godle (lista zadań na start)

`alerts_parent/alerticon_window[i]`. Własne pole `visible` jest false, choć alert jest narysowany,
więc trzeba czytać z `all: true`. Dzieci:
- `alerticon_banner` — priorytet: `GFX_alerticon_banner_low` (niski), `_med` (średni), bez dopisku
  (wysoki);
- `alerticon` — typ: `GFX_alerticons` + numer klatki.

Klatka → tytuł podpowiedzi:

| Klatka | Tytuł |
|---|---|
| 5 | You have a free Advisor Slot |
| 11 | You can build province improvements |
| 9 | Truce will expire |
| 16 | Disputed Succession |
| 43 | Too few rivals |
| 50 | No Debate in Sejm. |
| 51 | Too few Seats in Sejm. |
| 64 | Low Crownland |
| 65 | Your Corruption is growing |
| 110 | You can Seize land |
| 111 | You can summon a Diet |
| 112 | You can Sell Titles |
| `GFX_icon_religion` | You can convert provinces to Catholic! |

**Indeksy alertów przesuwają się**, gdy alert znika. Alert trzeba wskazywać tytułem albo klatką,
nie numerem. Lewy klik otwiera okno sprawy, a według podpowiedzi prawy klik alert odrzuca.

Co otwiera lewy klik:
- „Too few rivals” → `countryview` + `countrydiplomacyview` (dyplomacja własnego kraju);
- „No Debate in Sejm.” → `parliament_window`;
- „You can summon a Diet” → `countryview` + `countryestatesview`.

## Rywale

1. Otwórz `countrydiplomacyview` własnego kraju: alert „Too few rivals”. Zakładka
   `countryview/countryview_tabs/tab_diplomacy` pokazuje **ostatni oglądany kraj** (sprawdź
   `countrydiplomacyview/countryshield`, pole `flag`).
2. Kliknij pusty slot: `countrydiplomacyview/rivals_box/countrydiplomacyview_shielditem_rival[k]/shield`
   (k = 1..3; pusty slot nie ma pola `flag`).
3. Pojawia się `countrydiplomacyview/select_rivals_window/list/possible_rival_entry[i]/`. Pola:
   `name` („Teutonic Order”), `flag` (tag, pole `flag` widżetu), `opinion` („-152”), `army`
   („-27%” względem nas), `navy`. Przycisk: `button_action`.
4. `button_action` → `DefaultConfirm` „Confirm Rival” → Ok.
5. Sprawdzenie: slot k ma `flag` = tag rywala.

Wrogowie: `enemies_box/countrydiplomacyview_shielditem[i]/shield` (flaga).

## Sejm (Rzeczpospolita)

- `parliament_window`: `title` „Polish Sejm”, `num_seats` „Seats (2)”,
  `seats_listbox/seat_entry[i]/province`.
- Nowa debata: `parliament_window/start_issue` → `select_new_issue_window/list/new_issue_entry[i]/`
  z polami `name`, `effect` i przyciskiem `select_button` („Select”). Wybór przechodzi bez
  potwierdzenia.
- W toku: `current_issue` („Debated Issue: …”), `chance_to_win`, `chance_to_end`. Przy każdym
  mandacie jest `seats_listbox/seat_entry[i]/bribe_button`, np. „Ignore Corruption” albo
  „Grant Army Commissions”: to żądanie prowincji za poparcie.
- Zamknięcie: `parliament_window/close_button` („Close”).

## Stany i ziemie korony

`countryestatesview`:
- Stany: `estates_listbox/estate_gridbox_proxy/estate_items_gridbox/estate_item[i]/`
  z polami `name` („Clergy”, „Szlachta”, „Burghers”), `loyalty`, `influence` i `privileges_count`
  („1 / 6”).
- Wolny przywilej: `…/privileges_list/estate_privilege_item[/n]/privilege_frame_button`
  (sprite `GFX_privilege_blank`) → okno `estate_privileges_window`. Każdy wpis
  `privileges_listbox/estate_privilege_entry[i]/` ma pola `title`, `modifiers`, `effects`,
  `loyalty_entry/loyalty`, `influence_entry/influence`, `landshare_entry/landshare` i
  `max_absolutism_entry/max_absolutism`. Przycisk to `privilege_button` (bywa wyłączony).
  Po kliknięciu: `DefaultConfirm` „Grant Privilege” → Ok. Sprawdzone: duchowieństwo 49% → 54%
  lojalności, „1 / 6”.
- Ziemie korony: `crown_land_interactions/crown_land_interaction_item[k]/interaction_button`. Rodzaj
  akcji rozpoznaje się po sprite: `GFX_sale_of_titles`, `GFX_summon_the_diet`, `GFX_seize_land`.
  Po kliknięciu: `DefaultConfirm` („Confirm Summon the Diet”) → Ok.
- Zwołanie sejmiku od razu otwiera wydarzenie „The Agenda of the Diet”
  (`estate_privileges_and_agendas_events.3`) z opcjami propozycji duchowieństwa, szlachty
  i mieszczan. Wybór: `tongs_event_choose {event_title, option}` (0,2 s).

## Gospodarka i suwaki

`countryeconomyview` (zakładka `tab_economy`):
- Liczby: `incomes_total`, `expenses_total`, `balance`, `inflation_info`, `take_loan_sum`.
  Przyciski: `take_loan`, `repay_loan`.
- Wydatki: `expenses_listbox/countryeconomyview_listitem[i]/name` i `value`.
- **Suwak należy do etykiety nad nim.** Na Polsce 1444 kolejność jest taka:
  `countryeconomyview_listitem_slider[1]` = Colonial Maintenance, `[2]` = Missionaries Maintenance,
  `[3]` = Root Out Corruption, `[4]` = Army Maintenance, `[5]` = Fleet Maintenance.
- Tor suwaka: `…_slider[k]/slider` (rect x 435, szerokość 330). Gałka: `…/slider/SliderButton`
  (szerokość 24). Pozycja gałki to wartość: lewo = 0%, prawo = 100%.
- **Ustawianie: kliknięcie w tor przenosi tam gałkę** (sprawdzone), ale nie każde kliknięcie działa —
  szczegóły w sekcji „Suwaki budżetu (poprawka)” niżej. Kwota w budżecie zmienia się dopiero przy
  następnym odświeżeniu.

## Armie (uzupełnienie)

- `multi_unitpanel/deselect_all` zdejmuje zaznaczenie. Panele jednostek nie mają `close_button`.
- `multi_unitpanel/unitlist/unitpanel/actual/`:
  - `conform_to_template_button` — szablony armii istnieją w 1.37;
  - `newunitbutton02` — podział na pół;
  - `detach_siege_button`;
  - `disbandbutton` — **NIGDY bez wyraźnej prośby**.
- Rozkaz marszu: UI go nie potwierdza. Gra odrzuca marsz bez prawa przejścia, nie dając żadnego
  znaku. Sprawdzone: armia z Krakowa doszła, armia z Podola na Litwę nie ruszyła.

## Generałowie

- Rekrutacja: `countryview/countryview_tabs/tab_military`, potem `countrymilitaryview/button_recruit_general`.
  Otwiera się okno `ConfirmAndNameLeaderDialog` („Confirm new leader”, „This will cost 50 mil”)
  → `ConfirmAndNameLeaderDialog/AgreeButton`. Sprawdzone: MIL 51 → 1, nowy generał
  „Oskar Mycielski”.
- Lista generałów: `countrymilitaryview/leaderlist_window/leaderlist/leader_list_entry[/n]/`
  z polami `leader_name` i `leader_assignment` („---” = wolny), przyciski `leader_dismiss`
  i `leader_detach`. Tekst „Army: 1/2” w `army_label` to limit generałów.
- Przypisanie do armii:
  1. zaznacz armię (outliner albo mapa);
  2. kliknij `multi_unitpanel/unitlist/unitpanel/actual/leader_button`;
  3. pojawia się `leader_selection_panel/leaderlist/leader_entry[/n]/leader_entry_button`
     (imię w `leader_name`), a w tym oknie są też `recruit_general` i `noleader_button`;
  4. kliknięcie generała przypisuje go bez potwierdzenia.

  Sprawdzenie: `tongs_units` → pole `leader` armii z id generała.
- Wykrycie śmierci dowódcy (pod zasady): w `tongs_units` armia miała `leader` ≠ null, a teraz ma
  null i nadal istnieje.

## Technologia

`countrytechnologyview/tables/countrytechnologyview_table_{adm|dip|mil}_tech/`:
- poziom: `current_tech_level`;
- następna technologia: `tech_research_name` („Temples (4)”);
- przycisk `tech_research` (wyłączony, gdy brak punktów).

## Misje

`countrymissionsview`, siatka
`…/countrymissionsview_missions_gridbox/countrymissionsview_missions_entry[n]/…`. Misje kończą się
same po spełnieniu warunków i odbiera się je przyciskiem przy misji. Pełne drzewko lepiej czytać
z plików gry (`missions/`). Ścieżki są długie, więc warto skracać selektor do
`//countrymissionsview_missions_entry[n]/…`.

## Wydarzenia

`tongs_event_list` zwraca `events[{number, id, title, description, options[{number, text, enabled,
option_key, path}]}]`, a `tongs_event_choose {event_title, option}` wybiera opcję. W dzienniku
zostaje dziś „Wybrałem opcję 1 w wydarzeniu”: brakuje tekstu opcji, do poprawki.

## Pułapki zmierzone przy rywalach i alertach

- **`tongs_ui_find` bez `all: true` pomija widżety z `visible: false`.** Takich widżetów jest dużo,
  np. sloty rywali po otwarciu okna. Odczyty zawsze robić z `all: true`.
- **Drzewo UI wymienia okna, których nie ma na ekranie.** Przykłady: `countrydiplomacyview` po
  zamknięciu, sieroty `estate_item` i `crown_land_interaction_item`. Na zrzucie ekranu tych okien
  nie było. Kursor nad takim „oknem” zwraca `widget: null`, a `tongs_ui_click` kończy się `covered`
  z `covered_by: null`. Do poprawki w `game_ui_windows`: filtrować po widoczności i odczycie kursora.
- **Pierwszy klik w `DefaultConfirm/AgreeButton` tuż po pojawieniu się okna potrafi nie zadziałać**
  (`ok: false`), drugi przechodzi. Potrzebne są 0,8 s odczekania albo ponowienie.
- Lista możliwych rywali zmienia kolejność po każdym wyborze. Wpis trzeba wybierać po fladze, nie
  po numerze.
- Przywilej „Clergy Land Rights” zabiera 5% ziem korony: 30% → 25%. Wynikiem jest alert „Low
  Crownland” (-10% podatku narodowego, -10 maksymalnego absolutyzmu).
- `game_alerts` trwa ~8 s, bo czyta podpowiedzi 8 alertów. `game_alert_dismiss` trwa 0,9 s.
  Założenie, że widżet pod kursorem zawiera „alert”, zgadza się na żywo.

## „Ustaw kraj” — pomiary 2026-12-10 (wieczór)

Procedury w `eu4_supporter/game/country_setup.py`, specyfikacje w `setup_specs.py`.

### Indeksy w selektorach i ścieżkach (ważne)

- **`[n]` liczy tylko te węzły, które odczyt obejmuje.** Z `all: true` — wszystkie wiersze listy;
  bez `all` (także `tongs_ui_click`) — tylko widoczne. Po przewinięciu listy przywilejów
  `estate_privilege_entry[6]` z odczytu `all: true` to dla kliknięcia `estate_privilege_entry[3]`
  (trzeci widoczny), a klik w `[6]` kończy się `not_visible` albo trafia w inny wiersz. Ścieżki
  zwracane przez `tongs_ui_find` bez `all` są też numerowane po widocznych.
- Wiersz z odczytu `all: true` klika się selektorem z jego **pozycją wśród widocznych wierszy**
  (`_visible_rank_selector`), a zapasowo — punktem z tego samego odczytu `all: true`. Nigdy nie
  łączyć selektora „po widocznych” z odczytem `all: true`.
- Dotyczy to każdego poziomu ścieżki: wolne miejsce na przywilej
  (`…/estate_item[i]/privileges_list/estate_privilege_item[k]/privilege_frame_button`) klika się
  z rangą widoczną i stanu, i miejsca; akcję ziem korony — z rangą widoczną
  `crown_land_interaction_item`. Zabezpieczenia (przegląd kodu, tylko na atrapie): okno przywilejów,
  którego `label` nazywa inny stan, kończy procedurę przed nadaniem; `DefaultConfirm`, którego tytuł
  nazywa inną akcję korony („titles” / „diet” / „seize”), zostaje anulowany.

### Listy przewijane

- `…/standardlistbox_slider/downButton` / `upButton` przesuwają listę wierszy o **jeden wiersz**
  na klik (Sejm, przywileje). Indeksy wierszy zostają, zmienia się `visible`.
- Kółko (`tongs_scroll` z punktem nad listą): przywileje — jeden wiersz na krok (-3 = trzy
  wiersze); lista stanów — przewija pikselowo (tam przyciski ruszają o 3 px); lista spraw Sejmu
  — **kółko nic nie robi**, działają tylko przyciski.
- Wiersz, który nigdy nie był widoczny, ma w `all: true` szablonowe `enabled` (zwykle true).
  Prawdziwe `enabled` jest po pokazaniu wiersza (i zostaje po jego ukryciu).

### Widok kraju

- `topbar/player_shield` czasem tylko „gasi” zapamiętany widok kraju: klik `ok`, a `countryview`
  się nie pokazuje. Drugi klik otwiera. Widok otwiera się na ostatnio używanej zakładce.
- Przełączenie zakładki usuwa poprzedni widok z drzewa; dane są gotowe od razu po kliknięciu.
- `close_button` aktywnej zakładki (np. `countrymilitaryview/close_button`) zamyka cały widok kraju.
- **Zakładka Dyplomacja pokazuje ostatni oglądany kraj**, nie nasz: po ofercie sojuszu dla Litwy
  `countrydiplomacyview/label_nation` = „Lithuania”, `countryshield` flag = LIT, a w
  `rivals_box` były rywale Litwy (DAN, HUN, GOL). Zawsze sprawdzać `countrydiplomacyview/countryshield`.
  Do naszej dyplomacji prowadzi alert „Too few rivals” (klatka 43). Własna prowincja nie ma
  przycisku Dyplomacja (`foreign_province_window/button_diploaction` ukryty).
- `tongs_country {tag}` → `diplomacy.rivals` to lista tagów, np. `["TEU", "HUN", "DAN"]` (pusta, gdy
  brak rywali). Zgadza się z grą, w przeciwieństwie do zakładki Dyplomacja.

### Pasek u góry

`tongs_ui_tree {selector: topbar, depth: 1, all: true}`: `text_gold`, `text_manpower`, `text_sailors`,
`text_stability`, `text_prestige`, `text_corruption`, `text_ADM/DIP/MIL`, `text_diplomats`,
`text_merchants`, `text_settlers`, `text_missionaries`, `PlayerNationText`. Legitymizacja i jej
odpowiedniki: `text_leg`, `text_rep`, `text_dev`, `text_meritocracy`, `text_unity` — widoczny jest
tylko ten, którego używa ustrój.

### Doradcy, generałowie

- Doradcy: `countrycourtview/abilities_listbox/countrycourtview_abilitylistitem[1..3]/advisor_name`
  (1 = ADM, 2 = DIP, 3 = MIL); pusty slot = „No Advisor”.
- `countrymilitaryview` (drzewo depth 2): `button_recruit_general` (wyłączony przy MIL < 50),
  `leaderlist_window/army_label` („Army: 0/2”).
- Panel dowódcy armii: `multi_unitpanel/unitlist/unitpanel/actual/leader_button` (sprawdzone dla
  „Armia z Kraków”) → `leader_selection_panel` z `leaderlist`, `back_button` („Back”),
  `noleader_button`, `recruit_general`, `convert_ruler_to_general`, `convert_heir_to_general`.
  Rekrutacji z przydziałem nie sprawdziłem na żywo (MIL 48).

### Sejm

- Okno otwiera alert 50 („No Debate in Sejm.”) albo 51 („Too few Seats in Sejm.”; działa też
  w trakcie debaty). Innej drogi nie znalazłem: w plikach `interface/*.gui` nie ma przycisku do
  `parliament_window`. Ukryte okno ma szablon („English Parliament”, „XX Seats”), więc nie da się go
  czytać bez otwarcia.
- Lista spraw: 10 spraw, widać 5. Wybór (`select_button`) od razu zaczyna debatę, bez okna
  potwierdzenia. Potem `current_issue` = „Debated Issue: Fund Expansion of Universities”,
  `chance_to_win` / `chance_to_end` = „0%”, a `start_issue` jest ukryty.

### Stany i ziemie korony

- Jeden odczyt `tongs_ui_tree {selector: countryestatesview, depth: 5, all: true}` daje stany,
  `estates_dev_share_gridbox/estate_dev_share_item[i]` (ikona `GFX_estates_icons_colour-stroke`
  klatka = stan, `GFX_crownland` = ziemie korony, tekst `dev_share_text` „30%”) i akcje ziem korony.
- Zajęcie ziemi i sprzedaż tytułów to **jedno okno `DefaultConfirm`, bez kwot i suwaków**:
  - „Confirm Seize Land”: „Will seize 5% Estate Land for the Crown… All Estates will lose 20 loyalty…”;
  - „Confirm Sale of Titles”: „Gain 291.10 Ducats. Sell of 10% Crown Land to the Estates… All
    Estates will gain 10 loyalty.” (oba tylko odczytane i anulowane).
- Zwołanie sejmiku (wykonane): „All Estates will gain 5 influence until 01 January 1465. All
  Estates will gain 5 loyalty.” Lojalność 49/50/49 → 54/55/54%. Wydarzenie „The Agenda of the
  Diet” (`estate_privileges_and_agendas_events.3`) z opcjami „The Proposal of the Clergy / Szlachta /
  Burghers”. Potem przycisk zwołania jest wyłączony. Okno wydarzenia zasłania `close_button` widoku
  stanów, więc widok zostaje otwarty, dopóki ktoś nie wybierze opcji.
- Okno przywilejów otwiera wolne `…/privileges_list/estate_privilege_item[/n]/privilege_frame_button`
  (włączony). Trzeci stan leży przy krawędzi listy: klik → `covered` przez `countryestatesview/background`;
  pomaga kółko nad listą stanów (-5).
- `landshare` ujemny = korona traci ziemię („Burghers Land Rights” -5%, „Land of Commerce” -10%).
- Nadanie (wykonane): „Commercial Advisory Board” (landshare 0%) mieszczanom: „0 / 6” → „1 / 6”,
  wpływ 14% → 19%; lojalność na ekranie bez zmiany do czasu przeliczenia.

### Suwaki budżetu (poprawka)

- Gałka staje środkiem w miejscu kliknięcia (±2 px). Końce: klik w `x + 8` daje 0%, w
  `x + w - 8` daje 100% (tor = `TrackButton` rect, np. x 462, w 276; gałka 24 px).
- **Część kliknięć w tor nie działa** (mniej więcej co trzecie, bez widocznej reguły): trzeba
  odczytać gałkę i kliknąć ponownie.
- Strzałki `slider/upButton` / `downButton` przesuwają gałkę o ok. 1 px (0,4%).
- Kwota wydatku (`value`) zmienia się dopiero przy kolejnym odświeżeniu widoku.

### Ponowna weryfikacja przez most (2026-12-10, późny wieczór)

Wszystkie procedury wołane przez `TongsGameBridge.call` (tak jak agent), gra zatrzymana, otwarte
wydarzenie „The Agenda of the Diet”. Po każdej zostały tylko okna HUD (+ `EventWindow`).

- `game_rival_candidates` / `game_rivals_set` przy pełnych miejscach (3 z 3) albo gdy wszyscy
  podani już są rywalami: odpowiedź z `tongs_country` w 0,04–0,07 s, bez okien. Wcześniej 7–7,5 s
  klikania, a gdy zakładka Dyplomacja pamiętała obcy kraj i nie było alertu 43 — błąd, choć gra
  znała rywali.
- `game_sejm_issues` w trakcie debaty podaje też `current_issue_effect` („Gain 50 Administrative
  Power. And for the next 10 years: Technology Cost: -5.0%”). Szanse 0%/0% potwierdzone `game_ui_read`.
- `game_crown_land sell_titles` (wykonane): złoto 46 → 337 (`topbar/text_gold`), ziemie korony
  30% → 20%, lojalność +10. `seize_land` (wykonane): 20% → 25%, Clergy i Burghers -20 lojalności,
  Szlachta bez zmian (gra: „Estates which are Exempted… will NOT lose loyalty”). 11 s każda.
- `game_estate_privilege_grant` Clergy „Clerical Advisory Council”: 0/6 → 1/6, wpływ 23% → 28%, 13,9 s.
- `game_budget_set`: RoC 100 → 50 → 100, misjonarze 100 → 0 → 100; gałki sprawdzone osobnym
  odczytem `sliderbutton` (x 588 przy torze 462/276 = 50%). 6,1–7,6 s.
- Sekwencja „Ustaw kraj” (overview → rival_candidates → sejm_issues → estates → budget_set bez
  zmiany → close_windows): 24 s narzędzi. Overview sam podaje rywali, stany i suwaki, więc
  kolejne odczyty to głównie powtórki.

### Czas (gra zatrzymana)

Każdy odczyt UI (`tongs_ui_tree`, `tongs_ui_find`, `tongs_cursor`, `tongs_event_list`) czeka na
klatkę gry: ok. 0,22 s. `tongs_ui_click` trwa ok. 0,57 s, `tongs_move` 0,12 s, `tongs_click_point`
0,27 s, `tongs_country` i `tongs_player` ok. 0,01 s. Równoległe odczyty (`asyncio.gather`) skracają
cztery odczyty z 0,65 s do 0,52 s.

### Błąd rejestru widżetów Tongs

Tongs potrafi zacząć odpowiadać na każde `ui tree` / `ui find` błędem „the widget registry is
unreadable” (raz, po głębokich odczytach `provinceview` z otwartym panelem budynków). Błąd trwa do
restartu gry. Procedury przerywają się od razu, bez ponawiania, a most zamienia każdą taką
odpowiedź na komunikat: „Gra przestała udostępniać Supporterowi odczyt okien (błąd Tongs). Zapisz
grę i uruchom ją ponownie — do tego czasu nie widzę interfejsu.” Głębokich drzew `all: true` całego
`provinceview` unikać.

### E2E przez `SupporterRuntime` (2026-12-10, noc)

- `game_alerts`: podpowiedź alertu potrafi przyjść jako **podpowiedź prowincji z mapy** („Tarnów (Poland) -
  (@POL) | Terrain: Grasslands”), gdy na ekranie wisiała jeszcze podpowiedź mapy. Procedura odrzuca tekst z
  `(@TAG)` / `Terrain:`, próbuje jeszcze raz, potem bierze tytuł z tabeli klatek. Klatki 11 i 64 dopisane.
- `game_advisor_candidates`: jeden klik w `topbar/player_shield` czasem tylko gasi zapamiętany widok kraju
  (jak w `game_country_overview`): błąd „Nie otworzył się widok dworu”. Teraz najwyżej dwa kliknięcia herbu.
- Odczyty UI trwały tej nocy ok. **0,42 s** (wcześniej 0,22 s), `tongs_ui_click` 0,97–1,5 s; gra na
  pierwszym planie, zatrzymana. Czasy procedur: overview 9–12 s, kandydaci na doradcę 11–14 s
  (33 wywołania), Sejm 7 s, stany 9,6 s, alerty 12–13 s, rywale przy pełnych miejscach 0,04 s.


### Weryfikacja E2E (2026-12-10, noc, druga osoba)

- **Pomiary z `live.py`/`prof.py` (most bez `SupporterRuntime`) nie włączają `InputGuard`.** Gdy właściciel
  w tym czasie używał myszy w innym oknie (gra w tle), procedury padały losowo: `tongs_ui_click` na
  `topbar/player_shield` dawał `covered` z `covered_by: "minimap_panel/custom_mapmode_2"` albo `null`
  (`pointer_released: true`), zakładki widoku kraju `not_visible`. Overview: 3 z 6 przebiegów z brakami
  („Nie odczytałem: zakładka Stany/Wojsko/Dwór” albo „widok kraju”), kandydaci na doradcę: 1 z 1 błąd
  „Nie otworzył się widok dworu”. Wniosek: gra czyta prawdziwą mysz także w tle; wyniki pomiarów na żywo
  bez blokady myszy i przy aktywnym użytkowniku nie świadczą ani o błędzie, ani o poprawce procedury.
- Pierwszy klik herbu bez błędu i bez widoku kraju (drugi otwiera) widać także w czystym przebiegu, bez
  `covered`: przełączanie zapamiętanego widoku jest prawdziwe. Kosztuje ok. 2–3 s przy każdej procedurze,
  która otwiera widok kraju.
- Overview przy debacie w Sejmie: alert 51 („Too few Seats”) bez 50 („No Debate”) oznacza, że debata trwa;
  overview mówi to teraz wprost („debata zapewne trwa”).

## Szybkość procedur „Ustaw kraj” (2026-12-10, noc; pomiary z `InputGuard` włączonym)

Wszystkie pomiary z blokadą myszy (`input_guard.shared().enable()`), gra zatrzymana, Polska 1445.
Na pierwszym przebiegu na pierwszym planie było okno Claude, potem EU4 (klik w alert przenosi grę na
wierzch); wyniki z oboma oknami na wierzchu się nie różniły.

### Koszty wywołań (zmierzone)

- Odczyt UI (`tongs_ui_tree`, `tongs_ui_find`, `tongs_cursor` nad widżetem): ok. 0,42 s; odczyty idą po
  kolei przez jeden potok, więc `asyncio.gather` skraca tylko czekanie na klatkę.
- `tongs_ui_click` ok. 1,0 s (z poszukiwaniem i czekaniem na klatkę), `tongs_click_point` 0,27 s,
  `tongs_key` 0,115 s, `tongs_move` 0,115 s, `tongs_cursor` nad mapą 0,007 s, nad widżetem 0,42 s,
  `tongs_state` / `tongs_country` / `tongs_player` 0,003–0,01 s, `tongs_event_list` ok. 0,5–1,2 s.

### Klawisze zamiast kliknięć

- `F1` przełącza widok kraju (otwiera na ostatniej zakładce, drugi raz zamyka), jak herb, ale za 0,12 s
  zamiast ok. 1 s. Czasem, jak herb, tylko gasi zapamiętany widok: procedura sprawdza drzewo i naciska
  jeszcze raz, potem dopiero klika herb.
- Zakładki: Dwór `1`, Dyplomacja `3`, Gospodarka `4`, Stany `k`. **Wojsko nie ma klawisza w Tongs** —
  zostaje klik `countryview/countryview_tabs/tab_military`.
- `Return` zatwierdza `DefaultConfirm` (Ok). Używany tylko w trybie „szybkim” (niżej).
- Otwarcie Sejmu (klik alertu) zamyka widok kraju (zmierzone). Okno Sejmu zamyka jego `close_button`
  (zmierzone). Lista spraw (`select_new_issue_window`) jest dzieckiem `parliament_window`, więc procedura
  nie klika już „Back”; tej ścieżki nie zmierzyłem na żywo, bo w tej kampanii trwa debata.

### Kiedy wolno klikać punktem i zatwierdzać Return („tryb szybki”)

Gra zatrzymana (`tongs_state.paused`) i w drzewie poziomu 0 tylko HUD, widoki kraju, ToolTip, sieroty,
ikony mapy i okno, którego procedura się spodziewa (`DefaultConfirm`, `parliament_window`). Wtedy nic
nie zasłoni widżetu i nie wyskoczy wydarzenie, więc `tongs_click_point` w punkt z ostatniego odczytu
(w krótkiej blokadzie myszy) zastępuje `tongs_ui_click`, a `Return` — klik Ok. Inaczej stara droga.

### Drzewu można ufać po własnej akcji

Drzewo poziomu 0 usuwa zamknięty lub przełączony widok kraju od razu po naszym klawiszu/kliku (zmierzone).
Sondowanie kursorem (`tongs_move` + `tongs_cursor`, ok. 0,55 s na okno) jest potrzebne tylko dla okien,
których ten krok nie otworzył. Widok zostawiony przez poprzedni krok (`keep_open`, ważny 180 s) też nie
jest sondowany.

### Najedzenie (tooltip) pod blokadą

Każda próba najechania (`tongs_move` ×2, 0,6 s, `tongs_cursor`, `ToolTip`) idzie w jednym `hold()`.
Gdy blokada działa, sprawdzanie kursora jest pomijane (wskaźnik jest nasz). Dawniej bez blokady alerty
dostawały po 3 próby na każdą ikonę.

### Czasy przed / po (sekundy)

| Krok | Przed | Po |
|---|---|---|
| `game_country_overview` | 9,6 | 5,1–5,4 (z `keep_open`) |
| `game_alerts` (6 alertów) | 15,6 | 7,4 |
| doradca: `game_advisor_candidates` + `game_advisor_hire` | 11,2 + ok. 11 | — |
| `game_advisors_fill`, jeden doradca, widok zamknięty na starcie | — | 4,6 |
| `game_advisors_fill` po overview z `keep_open`, jeden doradca | — | 4,8 |
| `game_advisors_fill`, wszystkie miejsca zajęte | — | 1,7 |
| `game_sejm_issues` (debata trwa) | 6,9 | 3,2–3,4 |
| `game_estates` | 9,6 | 1,5–2,1 |
| `game_budget_set` (suwak już na miejscu) | 9,2 | 1,0–1,5 |
| `game_close_windows` | 0,4 (nic otwartego) | 1,4 (zamyka widok z `keep_open`) |

Cały ciąg overview → advisors_fill → sejm_issues → estates → budget_set → close_windows:
21,9 s (pierwsza wersja, z jednym zatrudnieniem) i 13,8 s (wersja końcowa, bez wolnych miejsc);
z jednym zatrudnieniem ok. 17 s. Przed zmianami ten sam ciąg kosztował ok. 60 s.
