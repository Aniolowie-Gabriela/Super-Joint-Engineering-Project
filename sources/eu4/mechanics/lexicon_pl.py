"""Deterministic Polish -> English EU4 terminology bridge for retrieval.

Players ask in Polish, while the index holds English game files, English
localisation and the English wiki.  This module maps Polish wording (with its
inflection) to the English game terms, well-known script identifiers, preferred
index families and country tags, without calling a language model.

Patterns are regular expressions over text normalised like ``search.normalize``
(casefold, ``ł`` -> ``l``, diacritics removed).  Every pattern is anchored at a
word start; stems with ``\\w*`` cover inflection.  A lookahead such as
``wplyw\\w*(?= \\w* ?(?:szlach|stan))`` keeps the matched span on the head word,
so neighbouring concepts (``szlachta``) still match on their own.

Entry layout: ``(polish_pattern, "english|alternative", "symbols", "families",
"polska glosa"[, weight])``.  English terms, symbols and families were validated
against the baseline index with ``validate()`` (see ``main``).
"""

import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import unicodedata

# --- Economy -------------------------------------------------------------------------------------
ECONOMY = (
    (r"podat\w* wojenn\w*|wojenn\w* podat\w*", "war taxes", "war_taxes", "", "podatki wojenne"),
    (r"podstaw\w* podat\w*|podatk\w* podstaw\w*", "base tax", "base_tax", "", "podstawa podatkowa"),
    (r"podat\w*|opodatk\w*", "tax|tax income", "global_tax_modifier", "", "podatki", 0.7),
    (r"efektywnosc\w* produkcj\w*|wydajnosc\w* produkcj\w*", "production efficiency",
     "production_efficiency", "", "efektywność produkcji"),
    (r"produkcj\w*|produkuj\w*|wytwarz\w*", "production|goods produced", "base_production", "tradegoods",
     "produkcja", 0.7),
    (r"koszt\w* rozwoj\w*|koszt\w* rozwin\w*", "development cost", "development_cost", "",
     "koszt rozwoju prowincji"),
    (r"rozwoj\w*|rozwin(?:a|i|e)\w*|rozwija\w*|rozbudow\w* prowincj\w*", "development", "development", "",
     "rozwój prowincji", 0.7),
    (r"centr\w* handl\w*", "center of trade", "center_of_trade", "centers_of_trade", "centrum handlu"),
    (r"port\w* swiatow\w*|swiatow\w* port\w*", "World Port", "world_port", "centers_of_trade",
     "port światowy (monument handlowy)"),
    (r"emporium|emporia", "Emporium", "emporium", "centers_of_trade", "emporium"),
    (r"entrepot\w*", "Entrepot", "entrepot", "centers_of_trade", "entrepot (centrum handlu 3)"),
    (r"sil\w* handl\w*|potega handl\w*", "trade power", "global_trade_power", "tradenodes", "siła handlu"),
    (r"wartosc\w* handl\w*", "trade value|local trade value", "", "tradenodes", "wartość handlu"),
    (r"(?:efektywnosc|wydajnosc)\w* handl\w*", "trade efficiency", "trade_efficiency", "",
     "efektywność handlu"),
    (r"zasieg\w* handl\w*", "trade range", "trade_range_modifier", "", "zasięg handlu"),
    (r"(?:sterow|przekier|kierow|kieruj|przesyl|przekaz)\w* handl\w*|steer\w* trade",
     "trade steering|steer trade", "trade_steering", "tradenodes", "przekierowanie handlu"),
    (r"(?:zbier|zbior|pobier)\w* (?:\w+ )?handl\w*|zbier\w*(?= w wez)", "collect trade|collecting",
     "", "tradenodes", "zbieranie handlu w węźle"),
    (r"(?:glown|domow|macierzyst)\w* wez(?:el|l)\w*|wez(?:el|l)\w* (?:glown|domow|macierzyst)\w*",
     "home trade node|home node", "", "tradenodes", "węzeł macierzysty"),
    (r"wez(?:el|l)\w*(?: handlow\w*)?", "trade node", "", "tradenodes", "węzeł handlowy"),
    (r"kup(?:iec|c)\w*", "merchant|merchants", "merchants", "tradenodes", "kupcy"),
    (r"dochod\w* z handl\w*|zysk\w* z handl\w*|przychod\w* z handl\w*", "trade income", "", "",
     "dochód z handlu"),
    (r"handl\w*|handel", "trade", "", "tradenodes", "handel", 0.5),
    (r"cen(?:a|y|e|ie|om|ach)\b|cen\w* towar\w*", "price|goods price", "", "prices", "ceny towarów"),
    (r"towar\w*|dobr\w* handlow\w*", "trade goods", "", "tradegoods", "towary handlowe"),
    (r"inflacj\w*", "inflation", "inflation_reduction", "", "inflacja"),
    (r"(?:odset|oprocentow)\w*", "interest", "interest", "", "odsetki od pożyczek"),
    (r"pozycz\w*|kredyt\w*|dlug\w*|zadluz\w*", "loan|loans", "", "", "pożyczki"),
    (r"bankruct\w*|bankrut\w*|zbankrut\w*", "bankruptcy", "bankruptcy BANKRUPTCY_DURATION", "",
     "bankructwo"),
    (r"korupcj\w*", "corruption", "yearly_corruption", "", "korupcja"),
    (r"skarb(?:ie|iec|cu|ca|u)?\b|skarbc\w*", "treasury", "treasury", "", "skarbiec"),
    (r"dukat\w*", "ducats", "", "", "dukaty"),
    (r"dochod\w*|przychod\w*|wplyw\w* (?:do|z) budzet\w*", "income", "", "", "dochody", 0.6),
    (r"wydat\w*|koszt\w* utrzyman\w*", "expenses|maintenance", "", "", "wydatki", 0.6),
    (r"budzet\w*", "budget", "", "", "budżet"),
    (r"warsztat\w*", "workshop", "workshop", "buildings", "warsztat (budynek produkcji)"),
    (r"manufaktur\w*", "manufactory|manufactories", "manufactory", "buildings", "manufaktury"),
    (r"budyn\w*|budynk\w*|budowl\w*", "building|buildings", "", "buildings", "budynki"),
    (r"swiatyn\w*", "temple", "temple", "buildings", "świątynia"),
    (r"katedr\w*", "cathedral", "cathedral", "buildings", "katedra"),
    (r"targowisk\w*|\brynek|rynk(?:u|i|ow|iem)\b", "marketplace", "marketplace", "buildings", "targowisko"),
    (r"sklad(?:y|u|ow)? handl\w*|magazyn\w* handl\w*", "trade depot", "trade_depot", "buildings",
     "skład handlowy"),
    (r"gield\w*|gielda", "stock exchange", "stock_exchange", "buildings", "giełda"),
    (r"kantor\w*|dom\w* rachunk\w*", "counting house", "counting_house", "buildings", "kantor"),
    (r"koszar\w*", "barracks", "barracks", "buildings", "koszary"),
    (r"pol(?:e|a) treningow\w*|plac\w* cwiczen", "training fields", "training_fields", "buildings",
     "pola treningowe"),
    (r"stocz\w*", "shipyard", "shipyard grand_shipyard", "buildings", "stocznia"),
    (r"sucho\w* dok\w*|dok(?:i|ow|u)?\b", "dock|drydock", "dock drydock", "buildings", "doki"),
    (r"\bsad(?:y|ow|u)?\b|sadow\w*", "courthouse", "courthouse", "buildings", "sąd (budynek)"),
    (r"ratusz\w*", "town hall", "town_hall", "buildings", "ratusz"),
    (r"uniwersytet\w*", "university", "university", "buildings", "uniwersytet"),
    (r"bateri\w* nadbrzezn\w*|bateri\w* morsk\w*", "naval battery", "naval_battery", "buildings",
     "bateria nadbrzeżna"),
    (r"wal(?:y|ow|ami)\b|szanc\w*", "ramparts", "ramparts", "buildings", "wały obronne"),
    (r"plantacj\w*", "plantation|plantations", "plantations", "buildings", "plantacje"),
    (r"kompani\w* handlow\w*", "trade company", "trade_company", "trade_companies", "kompania handlowa"),
    (r"inwestycj\w*|inwestow\w*", "investment|trade company investment", "", "tradecompany_investments",
     "inwestycje kompanii", 0.7),
    (r"lig\w* handlow\w*", "trade league", "", "", "liga handlowa"),
    (r"polityk\w* handlow\w*", "trading policy", "", "trading_policies", "polityka handlowa"),
    (r"monopol\w*", "monopoly", "", "estate_privileges", "monopol"),
    (r"embarg\w*", "embargo", "embargo", "", "embargo"),
    (r"ochron\w* handl\w*|chroni\w* handl\w*", "protect trade", "", "", "ochrona handlu"),
    (r"kaper\w*|korsar\w*", "privateer|privateering", "privateer_efficiency", "", "kaperstwo"),
    (r"pirac\w*|pirat\w*|piractw\w*", "pirates|pirate", "", "", "piraci"),
    (r"zlot(?:o|a|em|u)\b", "gold", "gold", "tradegoods", "złoto (towar)"),
    (r"zbo(?:z|ze|za|zem|zu)\b|zboz\w*", "grain", "grain", "tradegoods", "zboże"),
    (r"win(?:o|em)\b|winnic\w*", "wine", "wine", "tradegoods", "wino"),
    (r"weln\w*", "wool", "wool", "tradegoods", "wełna"),
    (r"sukn\w*|tkanin\w*", "cloth", "cloth", "tradegoods", "sukno"),
    (r"ryb(?:a|y|ie|ami|olow|ow)?\b|rybol\w*", "fish", "fish", "tradegoods", "ryby"),
    (r"sol(?:i|a)?\b", "salt", "salt", "tradegoods", "sól"),
    (r"futr\w*", "fur", "fur", "tradegoods", "futra"),
    (r"zaopatrzeni\w* morsk\w*|smol\w*", "naval supplies", "naval_supplies", "tradegoods",
     "zaopatrzenie morskie"),
    (r"zelaz\w*", "iron", "iron", "tradegoods", "żelazo"),
    (r"miedz(?:i|ia)?\b|miedzi\w*", "copper", "copper", "tradegoods", "miedź"),
    (r"jedwab\w*", "silk", "silk", "tradegoods", "jedwab"),
    (r"przypraw\w*", "spices", "spices", "tradegoods", "przyprawy"),
    (r"cukr\w*|cukier", "sugar", "sugar", "tradegoods", "cukier"),
    (r"tyto\w*", "tobacco", "tobacco", "tradegoods", "tytoń"),
    (r"kaw(?:a|y|ie|e)\b", "coffee", "coffee", "tradegoods", "kawa"),
    (r"herbat\w*", "tea", "tea", "tradegoods", "herbata"),
    (r"kakao", "cocoa", "cocoa", "tradegoods", "kakao"),
    (r"bawel\w*", "cotton", "cotton", "tradegoods", "bawełna"),
    (r"kosc\w* sloniow\w*", "ivory", "ivory", "tradegoods", "kość słoniowa"),
    (r"niewolni\w*", "slaves", "slaves", "tradegoods", "niewolnicy"),
    (r"kadzidl\w*", "incense", "incense", "tradegoods", "kadzidło"),
    (r"porcelan\w*", "chinaware", "chinaware", "tradegoods", "porcelana"),
    (r"barwnik\w*", "dyes", "dyes", "tradegoods", "barwniki"),
    (r"szkl(?:o|a|em|u)\b", "glass", "glass", "tradegoods", "szkło"),
    (r"papier\w*", "paper", "paper", "tradegoods", "papier"),
    (r"klejnot\w*|kamieni\w* szlachetn\w*", "gems", "gems", "tradegoods", "klejnoty"),
    (r"bydl\w*|hodowl\w*", "livestock", "livestock", "tradegoods", "bydło"),
    (r"drewn\w* tropikaln\w*|drzew\w* tropikaln\w*", "tropical wood", "tropical_wood", "tradegoods",
     "drewno tropikalne"),
    (r"gozdzik\w*", "cloves", "cloves", "tradegoods", "goździki"),
    (r"bron\w* palna|sprzet\w* wojskow\w*|uzbrojeni\w*", "arms|weapons", "weapons", "buildings",
     "uzbrojenie (manufaktura broni)"),
)

# --- Military ------------------------------------------------------------------------------------
MILITARY = (
    (r"dyscyplin\w*", "discipline", "discipline", "", "dyscyplina"),
    (r"\bmorale\b|moral\w* (?:armi|wojsk|flot)\w*", "morale", "land_morale naval_morale", "", "morale"),
    (r"taktyk\w*", "military tactics", "military_tactics", "", "taktyka wojskowa"),
    (r"szerokosc\w* (?:front|walk|bitw|linii)\w*|combat width", "combat width", "BASE_COMBAT_WIDTH combat_width", "",
     "szerokość frontu"),
    (r"limit\w* zaopatrz\w*|zaopatrzeni\w*", "supply limit|supply", "supply_limit", "", "zaopatrzenie"),
    (r"wyniszczeni\w*|atrycj\w*|attrition", "attrition", "land_attrition", "", "wyniszczenie (atrycja)"),
    (r"obleze\w*|oblega\w*|oblez\w*|oblezn\w*", "siege", "siege_ability", "", "oblężenia"),
    (r"szturm\w*", "assault", "", "", "szturm na fort"),
    (r"ostrzal\w*|bombard\w*", "artillery barrage", "", "wiki", "ostrzał artyleryjski"),
    (r"stref\w* kontrol\w*", "zone of control", "", "wiki", "strefa kontroli"),
    (r"konserwac\w* fort\w*|uspi\w* fort\w*|uspieni\w* fort\w*|mothball\w*", "mothball", "", "",
     "uśpienie fortu"),
    (r"fort(?:y|u|ow|ach|ami|em|ie|ecz\w*|ec\w*)?\b|twierdz\w*|zam(?:ek|ku|ki|kow|kach|kiem)\b",
     "fort|fortress", "fort_15th fort_16th fort_17th fort_18th", "buildings", "forty"),
    (r"garnizon\w*", "garrison", "garrison_size", "", "garnizon"),
    (r"najemn\w*|kondotier\w*", "mercenary|mercenaries", "mercenary_cost", "mercenary_companies",
     "najemnicy"),
    (r"general(?:a|i|ow|em|owie|ach|om|owi)?\b|dowodc\w*|wodz(?:a|owie|ow|em|u)?\b|wodz\b",
     "general", "", "", "generał / dowódca"),
    (r"admiral\w*", "admiral", "", "", "admirał"),
    (r"konkwistador\w*", "conquistador", "", "", "konkwistador"),
    (r"odkryw\w*|eksplor\w*|odkryc\w*", "explorer|exploration", "", "", "odkrywcy i eksploracja"),
    (r"profesjonaliz\w*", "army professionalism", "army_professionalism", "professionalism",
     "profesjonalizm armii"),
    (r"tradycj\w* (?:armi|wojsk|ladow)\w*", "army tradition", "army_tradition", "", "tradycja armii"),
    (r"tradycj\w* (?:flot|morsk|marynar)\w*", "navy tradition", "navy_tradition", "", "tradycja floty"),
    (r"musztr\w*|cwicz\w* (?:armi|wojsk)\w*", "drill", "drill_gain_modifier drill_decay_modifier", "", "musztra"),
    (r"piechot\w* morsk\w*|marines", "marines", "", "", "piechota morska"),
    (r"piechot\w*", "infantry", "infantry_power infantry_cost", "units", "piechota"),
    (r"kawaleri\w*|jazd(?:a|y|ie|e)\b|konnic\w*", "cavalry", "cavalry_power cavalry_cost", "units",
     "kawaleria"),
    (r"artyleri\w*|armat\w*", "artillery", "artillery_power artillery_cost", "units", "artyleria"),
    (r"flank\w*|oskrzyd\w*", "flanking", "cavalry_flanking", "", "flankowanie"),
    (r"faz\w* ogni\w*|ogni\w* (?:artyl|piech)\w*", "fire", "", "", "faza ognia"),
    (r"faz\w* szok\w*|szok(?:u|owa|owe|owy)\b", "shock", "", "", "faza szoku"),
    (r"limit\w* (?:sil|armi|wojsk|jednost)\w* ladow\w*|limit\w* (?:armi|wojsk|regiment|pulk)\w*",
     "land force limit", "land_forcelimit_modifier", "", "limit sił lądowych"),
    (r"limit\w* (?:flot|okret|statk|sil\w* morsk)\w*", "naval force limit", "naval_forcelimit_modifier", "",
     "limit floty"),
    (r"regiment\w*|pulk\w*", "regiment", "global_regiment_cost", "units", "regimenty"),
    (r"rekrut\w*|werbun\w*|werbow\w*|zaciag\w*", "recruit|recruitment", "global_regiment_recruit_speed",
     "", "rekrutacja"),
    (r"utrzyman\w* (?:armi|wojsk)\w*", "army maintenance|land maintenance", "land_maintenance_modifier", "",
     "utrzymanie armii"),
    (r"zasob\w* ludz\w*|sil\w* ludzk\w*|rezerw\w* ludz\w*|\bmanpower", "manpower",
     "global_manpower_modifier manpower_recovery_speed", "", "siła ludzka (manpower)"),
    (r"marynarz\w*|zalog\w*", "sailors", "global_sailors_modifier", "", "marynarze"),
    (r"\bmarsz\w*|szybkosc\w* (?:ruchu|marszu)|predkosc\w* (?:ruchu|marszu)", "movement speed",
     "movement_speed", "", "szybkość ruchu"),
    (r"przekracz\w* rzek\w*|przepraw\w*", "river crossing|crossing", "", "", "przeprawa przez rzekę"),
    (r"desant\w*|ladowan\w* z morza|wysadz\w* wojsk\w*", "amphibious landing|landing", "", "",
     "desant z morza"),
    (r"teren\w*", "terrain", "", "", "teren"),
    (r"bitw\w*|starci\w*", "battle", "", "", "bitwy", 0.6),
    (r"wypowie\w* wojn\w*", "declare war", "declare_war", "", "wypowiedzenie wojny"),
    (r"zmeczeni\w* wojn\w*|zmeczeni\w* wojenn\w*", "war exhaustion", "war_exhaustion", "",
     "zmęczenie wojną"),
    (r"(?:wynik|punkt)\w* wojn\w*|warscore|war score", "war score|warscore", "war_score warscore", "", "wynik wojny"),
    (r"cel\w* wojn\w*|cel\w* wojenn\w*", "wargoal|war goal", "", "wargoal_types", "cel wojny"),
    (r"casus\w* bel\w*|\bcb\b|pretekst\w*|powod\w* do wojn\w*", "casus belli", "cb_core", "cb_types",
     "casus belli"),
    (r"wojn\w* domow\w*", "civil war", "", "disasters", "wojna domowa"),
    (r"wojn\w* o niepodleg\w*", "independence war|war of independence", "", "", "wojna o niepodległość"),
    (r"wojn\w*|wojen\b", "war", "", "", "wojna", 0.4),
    (r"bial\w* pokoj\w*", "white peace", "", "peace_treaties", "biały pokój"),
    (r"reparacj\w*", "war reparations", "reparations PO_WAR_REPARATIONS_PRESTIGE", "peace_treaties", "reparacje wojenne"),
    (r"(?:osobn|oddzieln|odrebn|separat)\w* pokoj\w*", "separate peace", "", "", "osobny pokój"),
    (r"wymus\w* pokoj\w*|wymuszon\w* pokoj\w*", "enforce peace", "", "", "wymuszenie pokoju"),
    (r"pokoj\w*|traktat\w* pokojow\w*", "peace|peace treaty", "", "peace_treaties", "pokój", 0.6),
    (r"rebeli\w*|rebelian\w*|buntow\w*|zbunt\w*|bunt(?:y|u|ow|em|ach)?\b|powstan(?:ie|ia|iu|cy|cow|ca)\b",
     "rebels|rebellion", "", "rebel_types", "rebelie"),
    (r"separatyz\w*", "separatism", "", "", "separatyzm"),
    (r"okupac\w*|okupow\w*|okupuj\w*", "occupation|occupied", "", "", "okupacja"),
    (r"grabie\w*|grabi(?:c|ez)\w*|pladrow\w*|lupi\w*", "loot|looting", "", "", "grabież"),
    (r"dewastacj\w*|spustosz\w*", "devastation", "devastation", "", "dewastacja"),
    (r"armi(?:a|i|e|ach|ami)\b|wojsk(?:o|a|u|iem|ami)\b|wojsk\b", "army", "", "", "armia", 0.5),
    (r"flot\w*|marynark\w*", "navy|fleet", "", "", "flota"),
    (r"lekk\w* (?:okret|statk|jednost)\w*|fregat\w*", "light ship", "light_ship_power light_ship_cost",
     "units", "lekkie okręty"),
    (r"ciezk\w* (?:okret|statk|jednost)\w*|liniowc\w*|galeon\w*", "heavy ship",
     "heavy_ship_power heavy_ship_cost", "units", "ciężkie okręty"),
    (r"galer\w*", "galley", "galley_power galley_cost", "units", "galery"),
    (r"transport\w*", "transport", "transport_power transport_cost", "units", "transportowce"),
    (r"okret\w* flagow\w*|flagowc\w*", "flagship", "", "flagship_modifications", "okręt flagowy"),
    (r"okret\w*|statk\w*|statek", "ship|ships", "global_ship_cost", "units", "okręty", 0.7),
    (r"blokad\w*|blokow\w* port\w*", "blockade", "blockade_efficiency", "", "blokada"),
    (r"doktryn\w* morsk\w*|doktryn\w* flot\w*", "naval doctrine", "", "naval_doctrines", "doktryna morska"),
    (r"kozac\w*|kozak\w*", "cossacks", "estate_cossacks", "estates", "Kozacy (stan)"),
    (r"husar\w*", "hussars", "", "", "husaria"),
    (r"janczar\w*", "janissaries|janissary", "estate_janissaries", "estates", "janczarzy"),
    (r"strzelc\w*|streltsy|strielc\w*", "streltsy", "", "", "strzelcy (Streltsy)"),
    (r"tercio\w*|tercj\w*", "tercio", "", "", "tercios"),
    (r"jednost\w*", "unit|units", "", "units", "jednostki", 0.6),
)

# --- Diplomacy -----------------------------------------------------------------------------------
DIPLOMACY = (
    (r"agresywn\w* ekspansj\w*|ekspansj\w* agresywn\w*|\bae\b", "aggressive expansion",
     "ae_impact AE_COALITION_THRESHOLD", "", "agresywna ekspansja"),
    (r"koalicj\w*", "coalition", "AE_COALITION_THRESHOLD", "", "koalicja"),
    (r"wezwa\w* (?:do|na) (?:broni|wojn)\w*|call to arms", "call to arms", "CALL_TO_ARMS_COST", "",
     "wezwanie do broni"),
    (r"sojusz\w*|sprzymierz\w*|alians\w*", "alliance|ally", "", "", "sojusze"),
    (r"uni\w* personaln\w*|\bpu\b", "personal union", "personal_union", "subject_types", "unia personalna"),
    (r"(?:mlodsz|junior)\w* partner\w*", "junior partner", "", "", "młodszy partner unii"),
    (r"wasal\w*", "vassal", "vassal", "subject_types", "wasal"),
    (r"marchi\w*", "march", "march", "subject_types", "marchia"),
    (r"trybut\w*|danin\w*", "tributary|tributary state", "tributary_state", "subject_types", "trybutariusz"),
    (r"apanaz\w*", "appanage", "appanage", "subject_types", "apanaż"),
    (r"panstw\w* klient\w*|klient\w* (?:panstw|krol)\w*", "client state", "client_vassal", "client_states",
     "państwo klienckie"),
    (r"lenni\w*|podwladn\w*|podleg\w* (?:panstw|kraj)\w*", "subject|subject nation", "", "subject_types",
     "państwa podległe"),
    (r"pragnieni\w* (?:wolnosc|niepodleg|swobod)\w*|liberty desire", "liberty desire", "liberty_desire", "",
     "pragnienie wolności"),
    (r"rozejm\w*|zawiesz\w* bron\w*", "truce", "TRUCE_YEARS", "", "rozejm"),
    (r"fabrykac\w*|sfabryk\w*|fabrykow\w*", "fabricate claim", "", "", "fabrykacja roszczeń"),
    (r"roszczen\w*|pretensj\w*", "claim|claims", "", "", "roszczenia"),
    (r"popraw\w* (?:relacj|stosunk)\w*|polepsz\w* (?:relacj|stosunk)\w*", "improve relations",
     "improve_relation_modifier", "", "poprawa relacji"),
    (r"relacj\w* dyplomatyczn\w*|limit\w* relacj\w*", "diplomatic relations", "diplomatic_upkeep", "",
     "relacje dyplomatyczne (limit)"),
    (r"opini\w*|stosunk\w*|relacj\w*", "opinion|relations", "", "opinion_modifiers", "opinia i relacje", 0.6),
    (r"reputacj\w*", "diplomatic reputation", "diplomatic_reputation", "", "reputacja dyplomatyczna"),
    (r"dyplomac\w*|dyplomat\w*", "diplomat|diplomats", "", "", "dyplomaci"),
    (r"malzenst\w*|slub\w*|\brm\b|royal marriage", "royal marriage", "", "", "małżeństwo królewskie"),
    (r"gwarancj\w*|gwarant\w*", "guarantee", "", "", "gwarancja niepodległości"),
    (r"subsydi\w*|dotacj\w*", "subsidies|subsidize", "", "", "subsydia"),
    (r"dostep\w* wojsk\w*|przemarsz\w*|prawo przejscia", "military access", "", "",
     "prawo przemarszu"),
    (r"rywal\w*", "rival|rivals", "", "", "rywale"),
    (r"zniewag\w*|obraz\w* (?:wladc|kraj|panstw)\w*", "insult", "", "", "zniewaga"),
    (r"zaufan\w*", "trust", "", "", "zaufanie"),
    (r"przyslug\w*", "favors", "", "", "przysługi"),
    (r"aneks\w*|anekt\w*|wchlon\w*", "annex|annexation", "annex", "", "aneksja"),
    (r"integracj\w*|integrow\w*|zintegr\w*", "integrate|integration", "INTEGRATE_UNION_MIN_YEARS", "",
     "integracja"),
    (r"niepodleg\w*|suwerenn\w*", "independence", "", "", "niepodległość"),
    (r"mocarstw\w*|wielk\w* potega\w*|great power", "great power", "", "", "mocarstwa"),
    (r"projekcj\w* sil\w*|power projection", "power projection", "", "powerprojection", "projekcja siły"),
    (r"hegemon\w*", "hegemon|hegemony", "", "hegemons", "hegemonia"),
    (r"szpieg\w*|wywiad\w*|siatk\w* szpieg\w*", "spy network|spy", "add_spy_network_in", "", "siatka szpiegowska"),
    (r"podburz\w*|wspier\w* rebel\w*|wsparci\w* rebel\w*", "support rebels", "", "", "wspieranie rebeliantów"),
    (r"nastawien\w*|sztuczn\w* inteligencj\w*|\bai\b", "AI|attitude", "", "ai_attitudes",
     "zachowanie AI"),
)

# --- Administration, government and society ------------------------------------------------------
ADMINISTRATION = (
    (r"rdzeniow\w*|(?:tworz|utworz|nadaw|nadan|zrob)\w* rdzen\w*|koszt\w* rdzen\w*", "core creation|coring",
     "core_creation", "", "tworzenie rdzeni (rdzeniowanie)"),
    (r"rdzen\w*|rdzeni\w*", "core|cores", "core_creation", "", "rdzenie prowincji"),
    (r"nadmiern\w* ekspansj\w*|\boe\b|przerozszerz\w*", "overextension",
     "over_extension OVEREXTENSION_THRESHOLD", "", "nadmierna ekspansja"),
    (r"autonomi\w*", "autonomy|local autonomy", "local_autonomy", "", "autonomia"),
    (r"niepokoj\w*|niezadowol\w*", "unrest", "global_unrest", "", "niepokoje"),
    (r"wplyw\w*(?= (?:\w+ )?(?:stan|szlach|ducho|kler|miesz|kozak|kozac))", "estate influence|influence",
     "", "estates", "wpływ stanu"),
    (r"lojaln\w*", "loyalty|estate loyalty", "", "estates", "lojalność stanu"),
    (r"szlacht\w*|szlachec\w*|szlachcic\w*|arystokrac\w*|magnat\w*", "nobility|nobles", "estate_nobles",
     "estates", "szlachta (stan)"),
    (r"duchowien\w*|duchown\w*|kler(?:u|em|owi)?\b", "clergy", "estate_church", "estates",
     "duchowieństwo (stan)"),
    (r"mieszczan\w*|mieszczanst\w*", "burghers", "estate_burghers", "estates",
     "mieszczaństwo (stan)"),
    (r"dhimmi", "dhimmi", "estate_dhimmi", "estates", "dhimmi (stan)"),
    (r"bramin\w*|brahmin\w*", "brahmins", "estate_brahmins", "estates", "bramini (stan)"),
    (r"marath\w*", "marathas", "estate_maratha", "estates", "Marathowie (stan)"),
    (r"radzput\w*|rajput\w*", "rajputs", "estate_rajput", "estates", "Radźputowie (stan)"),
    (r"wajsj\w*|vaishya\w*", "vaishyas", "estate_vaisyas", "estates", "wajśjowie (stan)"),
    (r"dzinij\w*|dzin(?:i|ow)\b|jain\w*", "jains", "estate_jains", "estates", "dżiniści (stan)"),
    (r"eunuch\w*", "eunuchs", "estate_eunuchs", "estates", "eunuchowie (stan)"),
    (r"ghulam\w*|gulam\w*", "ghulams", "estate_ghulams", "estates", "ghulamowie (stan)"),
    (r"kyzylbas\w*|kizilbas\w*|qizilbash", "qizilbash", "estate_qizilbash", "estates", "kyzyłbasze (stan)"),
    (r"plemion\w*(?= (?:\w+ )?(?:stan|estat))|plemion\w* koczown\w*", "tribes", "estate_nomadic_tribes",
     "estates", "plemiona (stan)"),
    (r"stan(?:y|ow|ami|ach|om)\b|estat\w*", "estate|estates", "", "estates", "stany (estates)"),
    (r"przywilej\w*", "privilege|estate privilege", "", "estate_privileges", "przywileje stanów"),
    (r"agend\w*", "estate agenda|agenda", "", "estate_agendas", "agendy stanów"),
    (r"ziem\w* koronn\w*|crown land", "crown land", "", "estate_crown_land", "ziemie koronne"),
    (r"efektywnosc\w* administr\w*|wydajnosc\w* administr\w*", "administrative efficiency",
     "administrative_efficiency", "", "efektywność administracyjna"),
    (r"zdolnosc\w* (?:zarzadz|rzadz|administr)\w*|pojemnosc\w* administr\w*|governing capacity",
     "governing capacity", "governing_capacity", "", "zdolność zarządzania"),
    (r"utrzyman\w* stan\w*|koszt\w* stan\w*", "state maintenance", "state_maintenance_modifier", "",
     "utrzymanie stanów-prowincji"),
    (r"absolutyzm\w*", "absolutism", "absolutism max_absolutism", "", "absolutyzm"),
    (r"prawowitosc\w*|legitymac\w*|legitymiz\w*", "legitimacy", "legitimacy", "", "prawowitość"),
    (r"stabilnosc\w*|stabiliz\w*", "stability", "stability_cost_modifier", "", "stabilność"),
    (r"prestiz\w*", "prestige", "prestige", "", "prestiż"),
    (r"punkt\w* (?:adm|admin)\w*|\badm\b|administracyjn\w* punkt\w*|mana administr\w*",
     "administrative power|adm power", "", "", "punkty administracyjne (ADM)"),
    (r"punkt\w* (?:dyp|dip)\w*|\bdip\b|\bdyp\b|dyplomatyczn\w* punkt\w*", "diplomatic power|dip power", "",
     "", "punkty dyplomatyczne (DIP)"),
    (r"punkt\w* (?:mil|wojsk)\w*|\bmil\b|militarn\w* punkt\w*", "military power|mil power", "", "",
     "punkty militarne (MIL)"),
    (r"punkt\w* (?:monarch|wladz|wladc|many)\w*|\bman(?:a|y)\b", "monarch power", "", "",
     "punkty władzy monarchy"),
    (r"koszt\w* technolog\w*", "technology cost", "technology_cost", "technologies", "koszt technologii"),
    (r"grup\w* technolog\w*", "technology group", "", "technologies", "grupa technologiczna"),
    (r"technolog\w*|\btech\b", "technology", "", "technologies", "technologia"),
    (r"(?:grup|zestaw|drzew)\w* ide(?:a|e|i|ami|ach|om)?\b", "idea group", "", "ideas", "grupa idei"),
    (r"narodow\w* ide\w*|ide(?:a|e|i) narodow\w*", "national ideas", "", "ideas", "idee narodowe"),
    (r"ide(?:a|e|i|ami|ach|om)\b|ideow\w*", "idea|ideas", "idea_cost", "ideas", "idee"),
    (r"ambicj\w*", "ambition", "", "ideas", "ambicja (idee narodowe)"),
    (r"(?:przyj|akcept|osw|wdroz)\w* instytucj\w*", "embrace institution|embracement",
     "EMBRACE_INSTITUTION_COST", "institutions", "przyjęcie instytucji"),
    (r"instytucj\w*", "institution|institutions", "", "institutions", "instytucje"),
    (r"renesans\w*", "renaissance", "renaissance", "institutions", "renesans"),
    (r"kolonializm\w*", "colonialism", "new_world_i", "institutions", "kolonializm (instytucja)"),
    (r"pras\w* drukarsk\w*|druk(?:u|arn\w*|arsk\w*)?\b", "printing press", "printing_press", "institutions",
     "prasa drukarska"),
    (r"globaln\w* handl\w*", "global trade", "global_trade", "institutions", "handel globalny"),
    (r"oswieceni\w*", "enlightenment", "enlightenment", "institutions", "oświecenie"),
    (r"industrializ\w*|rewolucj\w* przemysl\w*|uprzemysl\w*", "industrialization", "industrialization",
     "institutions", "industrializacja"),
    (r"feudaliz\w*|feudal\w*", "feudalism", "feudalism", "institutions", "feudalizm"),
    (r"konwersj\w* kultur\w*|zmian\w* kultur\w*|przekonwert\w* kultur\w*", "culture conversion|convert culture",
     "culture_conversion_cost", "", "konwersja kultury"),
    (r"(?:akcept|promow|przyj)\w* kultur\w*|kultur\w* (?:akcept|promow|przyj)\w*",
     "accepted culture|promote culture", "PS_ADD_ACCEPTED_CULTURE", "", "kultura akceptowana"),
    (r"kultur\w* (?:glown|pierwotn|panujac)\w*|(?:glown|pierwotn)\w* kultur\w*", "primary culture", "",
     "cultures", "kultura główna"),
    (r"grup\w* kultur\w*|kultur\w* grup\w*", "culture group", "", "cultures", "grupa kultur"),
    (r"kultur\w*", "culture", "", "cultures", "kultura"),
    (r"tolerancj\w*", "tolerance", "tolerance_own tolerance_heretic tolerance_heathen", "", "tolerancja"),
    (r"misjonar\w*|misyjn\w*", "missionary|missionaries", "missionaries global_missionary_strength", "",
     "misjonarze"),
    (r"konwersj\w*|nawrac\w*|nawroc\w*|konwert\w*", "convert|conversion", "global_missionary_strength",
     "religious_conversions", "konwersja religijna"),
    (r"jedno(?:sc|li)\w* religij\w*", "religious unity", "religious_unity", "", "jedność religijna"),
    (r"herety\w*|herezj\w*", "heretic|heresy", "tolerance_heretic", "", "heretycy"),
    (r"pogan\w*|poganin", "heathen|pagan", "tolerance_heathen", "", "poganie"),
    (r"gorliwosc\w*|zapal\w* religij\w*|fervor", "fervor", "", "fervor", "gorliwość (fervor)"),
    (r"harmoni\w*", "harmony", "harmony", "", "harmonia"),
    (r"karm(?:a|y|e|ie)\b", "karma", "karma", "", "karma"),
    (r"pobozn\w*|piet(?:y|a)\b", "piety", "piety", "", "pobożność"),
    (r"autorytet\w* patriarch\w*|patriarch\w*", "patriarch authority", "patriarch_authority", "",
     "autorytet patriarchy"),
    (r"autorytet\w* (?:cesar|imperi)\w*", "imperial authority", "imperial_authority", "imperial_reforms",
     "autorytet cesarski"),
    (r"ikon\w*", "icon", "", "", "ikony prawosławne"),
    (r"dekret\w*", "decree", "", "decrees", "dekrety"),
    (r"blogoslaw\w*", "blessing", "", "church_aspects", "błogosławieństwa"),
    (r"aspekt\w*|sil\w* kosciol\w*", "church aspect|church power", "", "church_aspects", "aspekty kościoła"),
    (r"bostw\w*|bog(?:a|ow|owie|ini\w*)\b", "deity|personal deity", "", "personal_deities", "bóstwa"),
    (r"kult(?:y|u|ow|em|ach)?\b|fetysz\w*", "cult|fetishist cult", "", "fetishist_cults", "kulty"),
    (r"zakon(?:y|u|ow|ami|ach|em|ie|nik\w*)?\b|zakon\w* rycer\w*", "holy order", "", "holy_orders",
     "zakony"),
    (r"obronc\w* wiary|obrona wiary", "defender of the faith", "", "defender_of_faith", "obrońca wiary"),
    (r"krucjat\w*|swiet\w* wojn\w*|dzihad\w*|dzihad", "crusade|holy war", "", "", "krucjaty i święta wojna"),
    (r"ekskomuni\w*|klatw\w*", "excommunicate|excommunication", "", "", "ekskomunika"),
    (r"kardyna\w*", "cardinal|cardinals", "", "", "kardynałowie"),
    (r"kontroler\w* kuri\w*|kuri\w*", "curia controller|curia", "", "", "kuria papieska"),
    (r"wplyw\w* papie\w*", "papal influence", "papal_influence", "", "wpływ papieski"),
    (r"papie\w*|papiest\w*", "papacy|pope", "papacy", "", "papiestwo"),
    (r"kontrreformac\w*", "counter-reformation|counter reformation", "counter_reformation", "", "kontrreformacja"),
    (r"centr\w* reformac\w*", "center of reformation", "can_have_center_of_reformation_trigger", "",
     "centrum reformacji"),
    (r"reformac\w*", "reformation|protestant", "protestant", "", "reformacja"),
    (r"sobor\w* trydenc\w*|trydenc\w*|trydent\w*", "council of trent", "council_of_trent_participation", "", "sobór trydencki"),
    (r"protestan\w*|luteran\w*", "protestant", "protestant", "religions", "protestantyzm"),
    (r"reformowan\w*|kalwin\w*", "reformed", "reformed", "religions", "kalwinizm"),
    (r"katolic\w*|katolik\w*", "catholic", "catholic", "religions", "katolicyzm"),
    (r"prawoslaw\w*", "orthodox", "orthodox", "religions", "prawosławie"),
    (r"anglikan\w*", "anglican", "anglican", "religions", "anglikanizm"),
    (r"husyc\w*|husyt\w*", "hussite", "hussite", "religions", "husytyzm"),
    (r"koptyj\w*|kopt\w*", "coptic", "coptic", "religions", "kościół koptyjski"),
    (r"sunnic\w*|sunni\w*|sunnit\w*", "sunni", "sunni", "religions", "sunnizm"),
    (r"szyic\w*|szyit\w*|szyizm\w*", "shiite|shia", "shiite", "religions", "szyizm"),
    (r"ibadyc\w*|ibadyt\w*|ibadi\w*", "ibadi", "ibadi", "religions", "ibadyzm"),
    (r"islam\w*|muzulman\w*|mahomet\w*", "muslim|islam", "", "religions", "islam"),
    (r"buddy\w*", "buddhism|buddhist", "buddhism mahayana vajrayana", "religions", "buddyzm"),
    (r"hinduiz\w*|hinduist\w*|hindus\w*", "hinduism|hindu", "hinduism", "religions", "hinduizm"),
    (r"konfucj\w*", "confucianism", "confucianism", "religions", "konfucjanizm"),
    (r"szinto\w*|shinto", "shinto", "shinto", "religions", "shinto"),
    (r"judaiz\w*|zyd(?:zi|ow|owsk\w*)\b|zydowsk\w*", "jewish|judaism", "jewish", "religions", "judaizm"),
    (r"tengr\w*", "tengri", "tengri_pagan_reformed", "religions", "tengryzm"),
    (r"zoroastr\w*", "zoroastrian", "zoroastrian", "religions", "zoroastryzm"),
    (r"sikh\w*", "sikhism|sikh", "sikhism", "religions", "sikhizm"),
    (r"religi\w*|wyznan\w*|wiar(?:a|y|e|ze)\b", "religion", "", "religions", "religia", 0.6),
    (r"kosciol\w*|kosciel\w*", "church", "", "", "kościół", 0.7),
    (r"cesarz\w* (?:\w+ )?chin\w*|cesarstw\w* (?:niebian|chin)\w*|niebiansk\w*",
     "Emperor of China|Celestial Empire", "", "", "cesarz Chin (Niebiańskie Cesarstwo)"),
    (r"mandat\w*", "mandate|Mandate of Heaven", "", "", "Mandat Niebios"),
    (r"merytokrac\w*", "meritocracy", "meritocracy", "", "merytokracja"),
    (r"izolacj\w*", "isolationism", "", "isolationism", "izolacjonizm"),
    (r"szogun\w*|siogun\w*", "shogun|shogunate", "", "", "szogunat"),
    (r"dajmi\w*|daimyo\w*", "daimyo", "daimyo_vassal", "subject_types", "daimyo"),
    (r"elektor\w*", "elector|electors", "elector", "", "elektorzy cesarstwa"),
    (r"reform\w* (?:cesar|imperi)\w*", "imperial reform", "", "imperial_reforms", "reformy cesarskie"),
    (r"incydent\w*", "imperial incident|incident", "", "imperial_incidents", "incydenty cesarskie"),
    (r"woln\w* miast\w*", "free city|free cities", "free_city", "", "wolne miasta Rzeszy"),
    (r"zlot\w* bull\w*", "golden bull", "", "golden_bulls", "złota bulla"),
    (r"cesarstw\w*|\bhre\b|\brzesz\w*", "Holy Roman Empire|HRE", "hre", "imperial_reforms",
     "Święte Cesarstwo Rzymskie"),
    (r"cesarz\w*", "emperor", "emperor", "", "cesarz"),
    (r"kolonial\w* naro\w*|naro\w* kolonial\w*|koloni\w* narod\w*", "colonial nation", "", "",
     "naród kolonialny"),
    (r"region\w* kolonial\w*", "colonial region", "", "colonial_regions", "region kolonialny"),
    (r"zasieg\w* koloni\w*|zasieg\w* kolonizac\w*", "colonial range", "range", "", "zasięg kolonizacji"),
    (r"kolonist\w*|osadni\w*", "colonist|colonists", "colonists global_colonial_growth", "", "koloniści"),
    (r"koloni\w*|koloniz\w*", "colony|colonization", "colonists", "", "kolonie"),
    (r"tubyl\w*|krajow\w* ludnos\w*|rdzenn\w* ludnos\w*|indian\w*", "natives|native", "", "natives",
     "ludność tubylcza"),
    (r"terra incognita|nieznan\w* (?:ziem|teren|obszar)\w*", "terra incognita", "", "", "terra incognita"),
    (r"wiek\w* odkryc\w*|epok\w* odkryc\w*", "Age of Discovery", "age_of_discovery", "ages", "wiek odkryć"),
    (r"wiek\w* reformac\w*|epok\w* reformac\w*", "Age of Reformation", "age_of_reformation", "ages",
     "wiek reformacji"),
    (r"wiek\w* absolutyzm\w*|epok\w* absolutyzm\w*", "Age of Absolutism", "age_of_absolutism", "ages",
     "wiek absolutyzmu"),
    (r"wiek\w* rewolucj\w*|epok\w* rewolucj\w*", "Age of Revolutions", "age_of_revolutions", "ages",
     "wiek rewolucji"),
    (r"zlot\w* er\w*|zlot\w* wiek\w*", "golden era|golden age", "", "", "złota era"),
    (r"splendor\w*|blask\w*", "splendor", "", "ages", "splendor"),
    (r"epok\w*", "age|ages", "", "ages", "epoki"),
    (r"osiagni\w*|achievement\w*", "achievement", "", "common", "osiągnięcia"),
    (r"drzew\w* misj\w*", "mission tree|missions", "", "missions", "drzewo misji"),
    (r"misj(?:a|e|i|om|ami|ach)\b", "mission|missions", "", "missions", "misje"),
    (r"decyzj\w*", "decision|decisions", "", "decisions", "decyzje"),
    (r"wydarzen\w*|zdarzen\w*|event\w*", "event|events", "", "events", "wydarzenia"),
    (r"katastrof\w*", "disaster|disasters", "", "disasters", "katastrofy"),
    (r"(?:formow|uformow|utworz|zjednocz|stworz)\w*", "form|formation", "", "decisions", "formowanie państwa",
     0.6),
    (r"(?:postep|punkt)\w* reform\w*", "reform progress|government reform progress", "reform_progress_growth",
     "government_reforms", "postęp reform"),
    (r"reform\w* (?:rzad|ustroj|panstw)\w*", "government reform", "", "government_reforms", "reformy rządu"),
    (r"reform(?:a|y|e|ie|om|ami|ach)?\b", "reform|government reform", "", "government_reforms",
     "reformy", 0.7),
    (r"monarch\w* elekcyj\w*|woln\w* elekcj\w*|elekcj\w*", "elective monarchy|election", "elective_monarchy", "",
     "monarchia elekcyjna"),
    (r"liberum veto", "liberum veto", "liberum_veto", "", "liberum veto"),
    (r"zlot\w* wolnosc\w*", "golden liberty", "golden_liberty plc_golden_liberty", "", "złota wolność"),
    (r"krolestw\w*", "kingdom", "", "", "królestwo (ranga)"),
    (r"imperi(?:um|a|ow|ach)\b|ranga imperium", "empire", "", "", "imperium (ranga)"),
    (r"ksiestw\w*", "duchy", "", "", "księstwo (ranga)"),
    (r"monarchi\w*", "monarchy", "monarchy", "governments", "monarchia"),
    (r"republik\w* kupieck\w*|kupieck\w* republik\w*", "merchant republic", "merchants_reform", "government_reforms",
     "republika kupiecka"),
    (r"tradycj\w* republik\w*|republikansk\w* tradycj\w*", "republican tradition", "republican_tradition",
     "", "tradycja republikańska"),
    (r"republik\w*", "republic", "republic", "governments", "republika"),
    (r"teokrac\w*", "theocracy", "theocracy", "governments", "teokracja"),
    (r"plemi(?:e|on|ona|enn\w*|ienn\w*)\b|plemien\w*|plemion\w*", "tribal|tribe", "tribal", "governments",
     "plemię (ustrój)"),
    (r"jednosc\w* hord\w*", "horde unity", "horde_unity", "", "jedność hordy"),
    (r"hord\w*|ord(?:a|y|zie)\b|koczown\w*|nomad\w*", "horde|steppe horde", "", "", "horda koczownicza"),
    (r"ustroj\w*|form\w* rzad\w*|rzad(?:u|y|ow|em|zie|ami)?\b", "government", "", "governments",
     "ustrój / rząd", 0.7),
    (r"parlament\w*|sejm\w*", "parliament|parliament issue", "", "parliament_issues", "parlament"),
    (r"frakcj\w*", "faction|factions", "", "factions", "frakcje"),
    (r"dwor(?:u|ze|em|y|ow|ach)?\b|dworzan\w*", "court", "", "", "dwór"),
    (r"doradc\w*", "advisor|advisors", "advisor_cost advisor_pool", "advisortypes", "doradcy"),
    (r"cech\w* (?:wladc|monarch|krol|nastepc)\w*", "ruler personality|personality", "", "ruler_personalities",
     "cechy władcy"),
    (r"cech\w* (?:general|dowodc|admiral|przywodc)\w*", "leader personality", "", "leader_personalities",
     "cechy dowódcy"),
    (r"nastepc\w*|dziedzic(?:a|e|em|owi|u)?\b", "heir", "heir", "", "następca tronu"),
    (r"sukcesj\w*|dziedziczen\w*|dziedzictw\w*", "succession|inheritance", "", "", "sukcesja"),
    (r"regencj\w*|regent\w*", "regency|regency council", "regency", "", "rada regencyjna"),
    (r"malzonk\w*|krolow(?:a|ej|a|e)\b|krolowa", "consort", "consort", "", "małżonek władcy"),
    (r"wladc\w*|krol(?:a|em|owi|ow|owie)?\b|monarch(?:a|y|ow|owie|owi|e)?\b", "ruler|monarch", "", "",
     "władca"),
    (r"wielk\w* projekt\w*|monument\w*|pomnik\w*|cud(?:a|ow|u)?\b", "great project|monument", "",
     "great_projects", "wielkie projekty (monumenty)"),
    (r"kanal(?:y|u|ow|em|ie)?\b", "canal", "", "great_projects", "kanał (wielki projekt)", 0.7),
    (r"edykt\w*", "edict|state edict", "", "state_edicts", "edykty"),
    (r"polityk\w*", "policy|policies", "", "policies", "polityki (policies)"),
    (r"stolic\w*", "capital", "capital", "", "stolica"),
    (r"prowincj\w*", "province", "", "", "prowincja", 0.7),
    (r"terytori\w*", "territory", "", "", "terytorium"),
    (r"obszar\w*", "area|state", "", "", "obszar (stan)"),
    (r"rewolucj\w*", "revolution", "", "revolution", "rewolucja"),
)

# --- Geography and terrain -----------------------------------------------------------------------
GEOGRAPHY = (
    (r"subkontynent\w*", "subcontinent", "", "map", "subkontynent"),
    (r"superregion\w*", "superregion", "", "map", "superregion"),
    (r"kontynent\w*", "continent", "", "map", "kontynent"),
    (r"region\w*", "region", "", "map", "region", 0.7),
    (r"ciesnin\w*", "strait", "", "", "cieśnina"),
    # "z gory" / "od gory" mean "in advance" / "from the top", not mountains.
    (r"(?<!\bz )(?<!\bze )(?<!\bod )gor(?:y|ach|ami|a)\b|gorsk\w*|gorzyst\w*", "mountains", "", "", "góry"),
    (r"wzgorz\w*|pagor\w*", "hills", "", "", "wzgórza"),
    (r"wyzyn\w*", "highlands", "", "", "wyżyny"),
    (r"bagn\w*|mokrad\w*|moczar\w*", "marsh", "", "", "bagna"),
    (r"rzek(?:a|i|e|ach|ami|om)?\b|rzeczn\w*", "river", "", "", "rzeki"),
    (r"las(?:y|u|ach|ami|ow|em|ie)?\b|lesn\w*|lesist\w*|puszcz\w*", "forest|woods", "", "", "lasy"),
    (r"dzungl\w*", "jungle", "", "", "dżungla"),
    (r"pustyn\w*", "desert", "", "", "pustynia"),
    (r"step(?:y|ie|ach|ow|owe\w*|owy\w*)?\b", "steppe", "", "", "stepy"),
    (r"pol(?:a|e) uprawn\w*|uprawn\w*", "farmlands", "", "", "pola uprawne"),
    (r"lak(?:a|i|ach)\b|rownin\w*|trawiast\w*", "grasslands", "", "", "równiny trawiaste"),
    (r"suchy\w* teren\w*|susz\w*", "drylands", "", "", "tereny suche"),
    (r"lodowc\w*|arktyk\w*|arktyczn\w*", "glacier|arctic", "", "", "lodowce"),
    (r"wybrzez\w*|nadmorsk\w*|przybrzezn\w*", "coastal|coast", "", "", "wybrzeże"),
    (r"morz(?:e|a|u|ach|ami|em|om)?\b|morsk\w*", "sea", "", "", "morze", 0.6),
    (r"ocean\w*", "ocean", "", "", "ocean"),
    (r"jezior\w*", "lake", "", "", "jeziora"),
    (r"wysp\w*", "island", "", "", "wyspy"),
)

# --- Named regions (English names as used by the map/localisation) -------------------------------
REGIONS = (
    (r"europ\w*", "Europe", "kontynent Europa"),
    (r"azj\w*|azjatyc\w*", "Asia", "kontynent Azja"),
    (r"afryk\w*|afrykan\w*", "Africa", "kontynent Afryka"),
    (r"ameryk\w* (?:pol|pn)\w*", "North America", "Ameryka Północna"),
    (r"ameryk\w* (?:poludn|pd)\w*", "South America", "Ameryka Południowa"),
    (r"now\w* swiat\w*", "New World", "Nowy Świat"),
    (r"ameryk\w*", "America", "Ameryka"),
    (r"skandynaw\w*", "Scandinavia", "Skandynawia"),
    (r"balkan\w*|balkansk\w*", "Balkans", "Bałkany"),
    (r"anatoli\w*|anatolij\w*", "Anatolia", "Anatolia"),
    (r"kaukaz\w*", "Caucasus", "Kaukaz"),
    (r"syberi\w*|syberyj\w*", "Siberia", "Syberia"),
    (r"karaib\w*|antyl\w*", "Caribbean", "Karaiby"),
    (r"arabi\w*|arabsk\w*|pol\w*sp\w* arab\w*", "Arabia", "Arabia"),
    (r"magreb\w*|maghreb\w*", "Maghreb", "Maghreb"),
    (r"indi(?:e|i|ach|om)\b|indyjsk\w*|hindustan\w*", "India", "Indie"),
    (r"chin(?:y|ach|om|ami)\b|chinsk\w*|chinczy\w*", "China", "Chiny (region)"),
    (r"indochin\w*", "Indochina", "Indochiny"),
    (r"iberi\w*|iberyj\w*|pirenejsk\w*", "Iberia", "Półwysep Iberyjski"),
    (r"itali\w*|apenin\w*", "Italy", "Italia"),
    (r"bengal\w*", "Bengal", "Bengal"),
    (r"syjam\w*", "Siam", "Syjam"),
    (r"brazyli\w*|brazylij\w*", "Brazil", "Brazylia"),
    (r"meksyk\w*", "Mexico", "Meksyk"),
    (r"kanad\w*|kanadyj\w*", "Canada", "Kanada"),
    (r"austral\w*|oceani\w*", "Australia|Oceania", "Australia i Oceania"),
    (r"baltyk\w*|morz\w* baltyck\w*", "Baltic Sea", "Bałtyk (węzeł handlowy)"),
    (r"la manche|kanal\w* la manche", "English Channel", "kanał La Manche (węzeł)"),
    (r"przyl\w*dek\w* dobrej nadziei|przylad\w* dobrej nadziei", "Cape of Good Hope", "Przylądek Dobrej Nadziei"),
    (r"wybrzez\w* kosci sloniowej", "Ivory Coast", "Wybrzeże Kości Słoniowej"),
    (r"lubek\w*|lubeck\w*", "Lubeck", "Lubeka (węzeł)"),
    (r"krakow\w*", "Krakow", "Kraków (węzeł)"),
    (r"wied(?:en|nia|niu|niem)\b|wiedensk\w*", "Wien", "Wiedeń (węzeł)"),
    (r"sewill\w*", "Sevilla", "Sewilla (węzeł)"),
    (r"kanton\w*", "Canton", "Kanton (węzeł)"),
    (r"malakk\w*|malak(?:a|i|ce)\b", "Malacca", "Malakka (węzeł)"),
    (r"ormuz\w*|hormuz\w*", "Hormuz", "Ormuz (węzeł)"),
    (r"aleksandri\w*|aleksandryj\w*", "Alexandria", "Aleksandria (węzeł)"),
    (r"konstantynopol\w*|stambul\w*|istambul\w*|carogrod\w*", "Constantinople", "Konstantynopol"),
    (r"zanzibar\w*", "Zanzibar", "Zanzibar (węzeł)"),
    (r"timbuktu", "Timbuktu", "Timbuktu (węzeł)"),
)

# --- Countries whose Polish name differs from the English one: (pattern, English name, TAG, gloss) -
COUNTRIES = (
    (r"rzecz\w*\s?pospolit\w*|\bplc\b|rzplit\w*|unia lubelsk\w*", "Commonwealth", "PLC",
     "Rzeczpospolita Obojga Narodów"),
    (r"polsk\w*|polsc\w*|polac\w*|polak\w*", "Poland", "POL", "Polska"),
    (r"litw\w*|litew\w*|litwin\w*", "Lithuania", "LIT", "Litwa"),
    (r"wegr\w*|wegier\w*|wegiersk\w*", "Hungary", "HUN", "Węgry"),
    # Polish players say "Osmanowie", "Turcja" or "Porta" for the Ottoman tag.
    (r"osman\w*|turc\w*|turek|turk\w*|wysok\w* port\w*", "Ottomans", "TUR", "Imperium Osmańskie"),
    (r"niderland\w*|zjednoczon\w* prowincj\w*", "Netherlands", "NED", "Niderlandy"),
    # "Holandia" colloquially means the Netherlands, but HOL is the separate County of Holland.
    (r"holandi\w*|holender\w*|holendr\w*", "Holland|Netherlands", "HOL NED", "Holandia"),
    (r"kastyli\w*|kastylij\w*", "Castile", "CAS", "Kastylia"),
    (r"hiszpan\w*", "Spain", "SPA", "Hiszpania"),
    (r"aragon\w*|aragoni\w*", "Aragon", "ARA", "Aragonia"),
    (r"portugal\w*", "Portugal", "POR", "Portugalia"),
    (r"nawar\w*", "Navarra", "NAV", "Nawarra"),
    (r"grenad\w*", "Granada", "GRA", "Grenada"),
    (r"wielk\w* brytani\w*|brytyj\w*|brytan\w*", "Great Britain", "GBR", "Wielka Brytania"),
    (r"angli(?:a|i|e)\b|angielsk\w*|anglik\w*", "England", "ENG", "Anglia"),
    (r"szkocj\w*|szkock\w*|szkot\w*", "Scotland", "SCO", "Szkocja"),
    (r"irlandi\w*|irlandz\w*", "Ireland", "IRE", "Irlandia"),
    (r"francj\w*|francu\w*|francuz\w*", "France", "FRA", "Francja"),
    (r"burgund\w*", "Burgundy", "BUR", "Burgundia"),
    (r"bretani\w*|bretons\w*", "Brittany", "BRI", "Bretania"),
    (r"prowansj\w*", "Provence", "PRO", "Prowansja"),
    (r"lotaryngi\w*", "Lorraine", "LOR", "Lotaryngia"),
    (r"flandri\w*|flamand\w*", "Flanders", "FLA", "Flandria"),
    (r"brabanc\w*|brabant\w*", "Brabant", "BRB", "Brabancja"),
    (r"moskw\w*|moskiew\w*|moskal\w*", "Muscovy", "MOS", "Księstwo Moskiewskie"),
    (r"rosj\w*|rosyj\w*|rosjan\w*", "Russia", "RUS", "Rosja"),
    # "Ruś" is Ruthenia (UKR), not Russia; "Ruś Kijowska" -> Kiev.
    (r"rus(?:i|ia)?\b|rusin\w*|rusk\w*", "Ruthenia", "UKR", "Ruś"),
    (r"kij(?:ow|owa|owie|owsk\w*)\b|kijow\w*", "Kiev", "KIE", "Kijów"),
    (r"nowogrod\w*", "Novgorod", "NOV", "Nowogród Wielki"),
    (r"psk(?:ow|owa|owie)\b|pskow\w*", "Pskov", "PSK", "Psków"),
    (r"twer\w*", "Tver", "TVE", "Twer"),
    (r"riazan\w*", "Ryazan", "RYA", "Riazań"),
    (r"kazan\w*|kazansk\w*", "Kazan", "KAZ", "Chanat Kazański"),
    (r"krym\w*", "Crimea", "CRI", "Chanat Krymski"),
    (r"zlot\w* ord\w*|zlot\w* hord\w*", "Golden Horde", "GLH", "Złota Orda"),
    (r"wielk\w* ord\w*|wielk\w* hord\w*", "Great Horde", "GOL", "Wielka Orda"),
    (r"austri\w*|austriac\w*|habsburg\w*", "Austria", "HAB", "Austria"),
    (r"czech(?:y|ach|om|ami)?\b|czesk\w*", "Bohemia", "BOH", "Czechy"),
    (r"brandenburg\w*", "Brandenburg", "BRA", "Brandenburgia"),
    (r"prus(?:y|ach|om|ami)?\b|prusk\w*|prusa\w*", "Prussia", "PRU", "Prusy"),
    (r"krzyzac\w*|krzyzak\w*|zakon\w* krzyzack\w*|zakon\w* niemieck\w*", "Teutonic Order", "TEU",
     "Zakon Krzyżacki"),
    (r"zakon\w* inflanck\w*|kawaler\w* mieczow\w*", "Livonian Order", "LIV", "Zakon Inflancki"),
    (r"inflant\w*", "Livonia", "LVA", "Inflanty"),
    (r"kurlandi\w*", "Kurland", "KUR", "Kurlandia"),
    (r"mazowsz\w*|mazowieck\w*", "Mazovia", "MAZ", "Mazowsze"),
    (r"slask\w*|slasz\w*", "Silesia", "SIL", "Śląsk"),
    (r"pomorz\w*|pomorsk\w*", "Pomerania", "POM", "Pomorze"),
    (r"meklemburgi\w*", "Mecklenburg", "MKL", "Meklemburgia"),
    (r"saksoni\w*|saskon\w*|saksonsk\w*|saski\w*", "Saxony", "SAX", "Saksonia"),
    (r"bawari\w*|bawarsk\w*", "Bavaria", "BAV", "Bawaria"),
    (r"hanower\w*", "Hanover", "HAN", "Hanower"),
    (r"westfali\w*", "Westphalia", "WES", "Westfalia"),
    (r"kolonii\w* nad renem|kolon(?:ia|ii)\b(?= nad renem)", "Cologne", "KOL", "Kolonia"),
    (r"moguncj\w*", "Mainz", "MAI", "Moguncja"),
    (r"niemc(?:y|ami|om|ach)\b|niemiec\b|niemieck\w*", "Germany", "GER", "Niemcy"),
    (r"szwajcar\w*", "Switzerland", "SWI", "Szwajcaria"),
    (r"dani(?:a|i|ii)\b|dunsk\w*|duncz\w*|dunczyk\w*", "Denmark", "DAN", "Dania"),
    (r"szwecj\w*|szwedz\w*|szwed(?:zi|ow|om|ami)?\b", "Sweden", "SWE", "Szwecja"),
    (r"norwegi\w*|norwesk\w*|norweg\w*", "Norway", "NOR", "Norwegia"),
    (r"kalmar\w*|uni\w* kalmarsk\w*", "Scandinavia", "SCA", "Skandynawia (formacja)"),
    (r"wenecj\w*|wenec(?:i|ki|ka)\w*|weneck\w*", "Venice", "VEN", "Wenecja"),
    (r"genu(?:a|i|e)\b|genuen\w*", "Genoa", "GEN", "Genua"),
    (r"mediolan\w*", "Milan", "MLO", "Mediolan"),
    # Florence uses the LAN tag in 1.37; Tuscany (TUS) is a separate formable.
    (r"florencj\w*|florenck\w*|florentyn\w*", "Florence", "LAN", "Florencja"),
    (r"toskani\w*|toskan\w*", "Tuscany", "TUS", "Toskania"),
    (r"neapol\w*", "Naples", "NAP", "Neapol"),
    (r"sycyli\w*|sycylij\w*", "Sicily", "SIC", "Sycylia"),
    (r"sabaudi\w*|sabaudz\w*", "Savoy", "SAV", "Sabaudia"),
    (r"panstw\w* koscieln\w*|panstw\w* papiesk\w*", "The Papal State", "PAP", "Państwo Kościelne"),
    (r"wloch(?:y|ach|om|ami)\b|wlosk\w*", "Italy", "ITA", "Włochy"),
    (r"raguz\w*|dubrownik\w*", "Ragusa", "RAG", "Raguza"),
    (r"bizanc\w*|bizantyj\w*", "Byzantium", "BYZ", "Bizancjum"),
    (r"serbi\w*|serbsk\w*", "Serbia", "SER", "Serbia"),
    (r"bosni\w*|bosniac\w*", "Bosnia", "BOS", "Bośnia"),
    (r"albani\w*|albansk\w*", "Albania", "ALB", "Albania"),
    (r"moldawi\w*|moldawsk\w*|moldaw\w*", "Moldavia", "MOL", "Mołdawia"),
    (r"woloszczyzn\w*|wolos\w*|woloch\w*", "Wallachia", "WAL", "Wołoszczyzna"),
    (r"mameluc\w*|mameluk\w*|mamluk\w*", "Mamluks", "MAM", "Mamelucy"),
    (r"egipt\w*|egipsk\w*", "Egypt", "EGY", "Egipt"),
    (r"marok\w*|marokan\w*", "Morocco", "MOR", "Maroko"),
    (r"tunez\w*|tunis\w*", "Tunis", "TUN", "Tunezja"),
    (r"algier\w*|algiersk\w*", "Algiers", "ALG", "Algier"),
    (r"etiopi\w*|abisyn\w*", "Ethiopia", "ETH", "Etiopia"),
    (r"mali\b|malijsk\w*", "Mali", "MAL", "Mali"),
    (r"songhaj\w*|songhai\w*", "Songhai", "SON", "Songhaj"),
    (r"persj\w*|persk\w*|pers(?:ow|owie)\b", "Persia", "PER", "Persja"),
    (r"timuryd\w*|tamerlan\w*|timur\w*", "Timurids", "TIM", "Timurydzi"),
    (r"mogol\w*|wielk\w* mogol\w*", "Mughals", "MUG", "Wielcy Mogołowie"),
    (r"delhi|dehl\w*", "Delhi", "DLH", "Sułtanat Delhi"),
    (r"bahmani\w*|bahmanid\w*", "Bahmanis", "BAH", "Bahmanidzi"),
    (r"widzajanagar\w*|vijayanagar\w*", "Vijayanagar", "VIJ", "Widźajanagara"),
    (r"ming\w*", "Ming", "MNG", "Chiny Ming"),
    (r"qing|cing\w*", "Qing", "QNG", "Qing"),
    (r"mandzur\w*|mandzu\w*|dzurczen\w*", "Manchu", "MCH", "Mandżurowie"),
    (r"kore\w*", "Korea", "KOR", "Korea"),
    (r"japoni\w*|japonsk\w*|japonc\w*", "Japan", "JAP", "Japonia"),
    (r"ajutthaj\w*|ayutthay\w*", "Ayutthaya", "AYU", "Ajutthaja"),
    (r"dai viet|wietnam\w*", "Dai Viet", "DAI", "Đại Việt"),
    (r"madzapahit\w*|majapahit\w*", "Majapahit", "MAJ", "Majapahit"),
    (r"aztec\w*|aztek\w*", "Aztec", "AZT", "Aztekowie"),
    (r"inkas\w*|ink(?:a|ow|owie|om)\b|imperi\w* ink\w*", "Inca", "INC", "Inkowie"),
    (r"majow(?:ie)?\b|majansk\w*", "Maya", "MAY", "Majowie"),
    (r"stan\w* zjednoczon\w*|\busa\b|amerykan\w*", "United States", "USA", "Stany Zjednoczone"),
    (r"hanz\w*|hanzeatyc\w*", "Lubeck", "HSA", "Hanza / Lubeka"),
    (r"swiet\w* cesarstw\w* rzymsk\w*", "Holy Roman Empire", "HLR", "Święte Cesarstwo Rzymskie (formacja)"),
)

_TAG_TOKEN = re.compile(r"\b[A-Z][A-Z0-9]{2}\b")
POLISH_STOP = frozenset(
    "ale albo aby bardzo bede bez bo byc byl byla bylo by cala calo caly chce chcialbym chyba co czy czyli "
    "dla do dlaczego duzo dzialaj dziala dzialaja daje daja dac dostac dobre dobry dobrze gdy gdzie gra grac "
    "gram grze ile ich im jak jaka jaki jakie jakiej jakim jako jakos jeden jego jej jesli jest jestem juz "
    "kazdy kiedy kosztuje kosztuja kto ktora ktore ktory lepiej lepszy lub ma maja mam mamy mial mi mnie "
    "moge mogl moj moja moje mozna musze my na nad najlepiej najlepszy najszybciej nam nie niz no o od "
    "ok oraz po pod podczas potem potrzebuje przed przez przy robic sa sie skad sobie szybko szybciej "
    "tak takze tam ten to tylko trzeba tu twoj u w warto wiecej wszystko wtedy wziac z za zeby ze zrobic "
    "zmniejszyc zwiekszyc obnizyc podniesc zdobyc uzyskac poprawic mniej mozliwe moc uformowac".split()
)
MORPH_END = re.compile(r"(?:owego|owej|owych|ami|ach|em|om|ie|[aeyęąu])$")
_WORD = re.compile(r"[a-z0-9]+")


def normalize(value):
    """Same normalisation as search.normalize (kept here to avoid a circular import)."""
    plain = unicodedata.normalize("NFKD", value.casefold().replace("ł", "l"))
    return "".join(char for char in plain if not unicodedata.combining(char))


def _split(value):
    return [part.strip() for part in value.replace("|", " ").split() if part.strip()]


def _build():
    concepts = []
    groups = (("economy", ECONOMY), ("military", MILITARY), ("diplomacy", DIPLOMACY),
              ("administration", ADMINISTRATION), ("geography", GEOGRAPHY))
    for theme, rows in groups:
        for row in rows:
            pattern, english, symbols, families, gloss = row[:5]
            concepts.append({
                "theme": theme, "pattern": pattern, "en": [term.strip() for term in english.split("|")],
                "symbols": symbols.split(), "families": families.split(), "tags": [], "gloss": gloss,
                "weight": row[5] if len(row) > 5 else 1.0,
            })
    for pattern, english, gloss in REGIONS:
        concepts.append({"theme": "region", "pattern": pattern, "en": english.split("|"), "symbols": [],
                         "families": ["map"], "tags": [], "gloss": gloss, "weight": 0.8})
    for pattern, english, tags, gloss in COUNTRIES:
        concepts.append({"theme": "country", "pattern": pattern, "en": english.split("|"), "symbols": [],
                         "families": ["countries", "country_tags"], "tags": tags.split(), "gloss": gloss,
                         "weight": 1.0})
    for concept in concepts:
        concept["regex"] = re.compile(r"(?<![a-z0-9])(?:" + concept["pattern"] + ")")
    return concepts


CONCEPTS = _build()
KNOWN_TAGS = frozenset(tag for concept in CONCEPTS for tag in concept["tags"])


def matches(question):
    """Non-overlapping concept matches as (start, end, concept), longest span first, then list order."""
    text = normalize(question)
    found = [(match.start(), match.end(), index)
             for index, concept in enumerate(CONCEPTS) for match in concept["regex"].finditer(text)
             if match.end() > match.start()]
    found.sort(key=lambda item: (item[0] - item[1], item[2], item[0]))
    taken, chosen = [], {}
    for start, end, index in found:
        if any(start < other_end and other_start < end for other_start, other_end in taken):
            continue
        taken.append((start, end))
        chosen.setdefault(index, (start, end))
    return [(start, end, CONCEPTS[index]) for index, (start, end) in sorted(chosen.items(), key=lambda i: i[1])]


def expand(question, max_terms=12):
    """English lookup terms for a Polish question.

    Primary terms of specific concepts come first (in question order), then generic concepts
    (weight < 0.75), then alternative English spellings at reduced weight.
    """
    text = normalize(question)
    primary, generic, alternatives = [], [], []
    for start, end, concept in matches(question):
        base = {"symbols": list(concept["symbols"]), "families": list(concept["families"]),
                "tags": list(concept["tags"]), "matched": text[start:end], "gloss": concept["gloss"],
                "theme": concept["theme"]}
        weight = concept["weight"]
        (primary if weight >= 0.75 else generic).append({"en": concept["en"][0], **base, "weight": weight})
        alternatives.extend({"en": term, **base, "weight": round(weight * 0.6, 2)} for term in concept["en"][1:])
    result, seen = [], set()
    for entry in primary + generic + alternatives:
        key = entry["en"].casefold()
        if key not in seen:
            seen.add(key)
            result.append(entry)
    return result[:max(0, max_terms)]


def families_for(question):
    return list(dict.fromkeys(family for _, _, concept in matches(question) for family in concept["families"]))


def tags_for(question):
    tags = [(start, tag) for start, _, concept in matches(question) for tag in concept["tags"]]
    tags.extend((match.start(), match.group()) for match in _TAG_TOKEN.finditer(question)
                if match.group() in KNOWN_TAGS)
    return list(dict.fromkeys(tag for _, tag in sorted(tags)))


def _phrase(value):
    words = _WORD.findall(normalize(value))
    return '"' + " ".join(words) + '"' if words else ""


def fts_query(question, max_terms=24):
    """FTS5 MATCH expression: quoted English phrases OR Polish leftover stems as prefix terms."""
    text = normalize(question)
    spans = matches(question)
    parts = []
    for _, _, concept in spans:
        parts.extend(_phrase(term) for term in concept["en"])
    covered = [(start, end) for start, end, _ in spans]
    for match in _WORD.finditer(text):
        word = match.group()
        if any(start <= match.start() < end for start, end in covered):
            continue
        if len(word) < 3 or word in POLISH_STOP or word.isdigit():
            continue
        stem = MORPH_END.sub("", word) if len(word) >= 5 else word
        if len(stem) >= 3:
            parts.append(f'"{stem}"*')
    return " OR ".join(list(dict.fromkeys(part for part in parts if part))[:max_terms])


def validate(db_path):
    """Check English terms, symbols, families and tags against an index; return a report dict."""
    uri = Path(db_path).expanduser().resolve().as_uri() + "?mode=ro"
    report = {"concepts": len(CONCEPTS), "terms": 0, "terms_ok": 0, "symbols": 0, "symbols_ok": 0,
              "families_unknown": [], "tags": 0, "tags_ok": 0, "zero_hit_terms": [], "low_hit_terms": [],
              "missing_symbols": [],
              "missing_tags": [], "tag_name_mismatch": []}
    with closing(sqlite3.connect(uri, uri=True)) as db:
        families = {row[0] for row in db.execute("SELECT DISTINCT family FROM record")}
        identifiers = set()
        for (payload,) in db.execute("SELECT json FROM record"):
            identifiers.update(re.findall(r"[A-Za-z0-9_.]+", json.loads(payload).get("text", "")))
        names = {}
        for (payload,) in db.execute("SELECT json FROM record WHERE family = 'country_tags'"):
            record = json.loads(payload)
            names[record["symbol"]] = record["title"]
        for concept in CONCEPTS:
            for term in concept["en"]:
                report["terms"] += 1
                phrase = _phrase(term)
                hits = db.execute("SELECT count(*) FROM lookup WHERE lookup MATCH ?", (phrase,)).fetchone()[0]
                if hits:
                    report["terms_ok"] += 1
                    if hits < 5:
                        report["low_hit_terms"].append(f"{term}={hits}")
                else:
                    report["zero_hit_terms"].append(term)
            for symbol in concept["symbols"]:
                report["symbols"] += 1
                known = symbol in identifiers or db.execute(
                    "SELECT 1 FROM record WHERE symbol = ? UNION SELECT 1 FROM alias WHERE symbol = ? LIMIT 1",
                    (symbol, symbol)).fetchone()
                if known:
                    report["symbols_ok"] += 1
                else:
                    report["missing_symbols"].append(symbol)
            report["families_unknown"].extend(family for family in concept["families"] if family not in families)
            for tag in concept["tags"]:
                report["tags"] += 1
                if tag not in names:
                    report["missing_tags"].append(tag)
                    continue
                report["tags_ok"] += 1
                if not any(_WORD.findall(normalize(term)) == _WORD.findall(normalize(names[tag]))
                           for term in concept["en"]):
                    report["tag_name_mismatch"].append(f"{tag}={names[tag]}")
    report["families_unknown"] = sorted(set(report["families_unknown"]))
    return report


def main():
    parser = argparse.ArgumentParser(description="Pokaż angielskie terminy EU4 dla polskiego pytania.")
    parser.add_argument("question", nargs="?")
    parser.add_argument("--validate", type=Path, help="ścieżka do knowledge.sqlite3")
    args = parser.parse_args()
    if args.validate:
        print(json.dumps(validate(args.validate), ensure_ascii=False, indent=2))
    if args.question:
        print(json.dumps({"expand": expand(args.question), "fts": fts_query(args.question),
                          "families": families_for(args.question), "tags": tags_for(args.question)},
                         ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
