import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sqlite3
import tempfile
import time
import unittest

import numpy as np
from PIL import Image

import extract_map

GAME = Path("K:/Program Files/steamc/steamapps/common/Europa Universalis IV")

# 7 x 4 pixel map. 1, 2, 5, 7 land, 3 wasteland, 4 sea, 6 lake.
# Column 6 touches column 0 through the x wrap: 7-1 (land), 4-1 and 4-5 (coast).
LAYOUT = [
    [1, 1, 2, 2, 3, 4, 7],
    [1, 1, 2, 2, 3, 4, 4],
    [5, 5, 5, 6, 6, 4, 4],
    [5, 5, 5, 6, 6, 4, 4],
]
COLOURS = {1: (10, 0, 0), 2: (20, 0, 0), 3: (30, 0, 0), 4: (0, 0, 200), 5: (50, 0, 0), 6: (0, 0, 100),
           7: (70, 0, 0), 8: (80, 0, 0)}
FILES = {
    "map/definition.csv": "province;red;green;blue;x;x\n" + "".join(
        f"{number};{r};{g};{b};{name};x\n" for (number, (r, g, b)), name in zip(
            COLOURS.items(), ["Krakow", "Sandomierz", "Tatra", "Baltic", "Skåne", "Lake", "Isle", "Unused"])),
    "map/default.map": "width = 7\nheight = 4\nsea_starts = { 4 }\nlakes = {\n\t6 # a lake\n}\n",
    "map/adjacencies.csv": "From;To;Type;Through;start_x;start_y;stop_x;stop_y;Comment\n"
                           "5;7;sea;4;-1;-1;-1;-1;Test strait\n-1;-1;;-1;-1;-1;-1;-1;-1;\n",
    "map/area.txt": "a_area = {\n\t1 2\n}\nb_area = {\n\t5 7\n}\nsea_area = { 4 }\n#c_area = { 1 }\n",
    "map/region.txt": "r_region = {\n\tareas = {\n\t\ta_area\n\t\tb_area\n\t}\n}\n",
    "map/superregion.txt": "s_superregion = {\n\tr_region\n\trestrict_charter\n}\n",
    "map/continent.txt": "europe = { 1 2 3 5 6 7 }\nisland_check_provinces = { 1 }\n",
    "map/climate.txt": "arctic = { 5 }\nimpassable = { 3 }\nequator_y_on_province_image = 2\n",
    "map/terrain.txt": "categories = {\n\tfarmlands = {\n\t\tcolor = { 1 2 3 }\n"
                       "\t\tterrain_override = { 1 }\n\t}\n}\n",
    "common/tradenodes/00_tradenodes.txt": "node_a = {\n\tlocation = 1\n\toutgoing = {\n\t\tname = \"b\"\n"
                                           "\t\tpath = { 7 1 }\n\t}\n\tmembers = { 1 2 4 }\n}\n",
    "history/provinces/1 - Krakow.txt": "owner = POL\ncontroller = POL\nculture = polish\nreligion = catholic\n"
                                        "trade_goods = grain\nbase_tax = 3\nbase_production = 2\nbase_manpower = 1\n"
                                        "latent_trade_goods = { coal }\n"
                                        "1444.1.1 = { add_base_tax = 1 revolt = { type = x } controller = REB }\n"
                                        "1500.1.1 = { owner = HAB }\n",
    "history/provinces/2-Sandomierz.txt": "culture = polish\nreligion = catholic\n",
    "localisation/english/test_l_english.yml": "\ufeffl_english:\n PROV1:0 \"Kraków\"\n PROV2:0 \"Sandomierz\"\n"
                                               " PROV5:0 \"Lund\"\n POL:0 \"Poland\"\n a_area:0 \"Lesser Poland\"\n"
                                               " r_region:0 \"Poland\"\n node_a:0 \"Krakow\"\n",
}


def make_game(root):
    for relative, text in FILES.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    pixels = np.array([[COLOURS[number] for number in row] for row in LAYOUT], dtype=np.uint8)
    Image.fromarray(pixels, "RGB").save(root / "map/provinces.bmp")


def build(root):
    db = sqlite3.connect(":memory:")
    records, log = [], {}
    extract_map.contribute(db, root, "1.37.5.0", records.append, log)
    return db, records, log


class HelpersTest(unittest.TestCase):
    def test_history_state_applies_dated_blocks_up_to_start(self):
        state = extract_map.history_state(FILES["history/provinces/1 - Krakow.txt"])
        self.assertEqual(state["owner"], "POL")
        self.assertEqual(state["controller"], "REB")
        self.assertEqual(state["base_tax"], 4)
        self.assertEqual(state["trade_goods"], "grain")

    def test_pixel_borders_and_wrap(self):
        ids = np.array(LAYOUT, dtype=np.uint16)
        borders = extract_map.pixel_borders(ids, wrap=True)
        self.assertEqual(borders[(1, 2)], 2)
        self.assertEqual(borders[(2, 5)], 1)
        self.assertEqual(borders[(1, 7)], 1)
        self.assertNotIn((1, 7), extract_map.pixel_borders(ids, wrap=False))

    def test_fold(self):
        self.assertEqual(extract_map.fold("Sjælland"), "sjaelland")
        self.assertEqual(extract_map.fold(" KRAKÓW "), "krakow")
        self.assertEqual(extract_map.fold("Øresund"), "oresund")

    def test_no_game_is_noop(self):
        log = {}
        extract_map.contribute(sqlite3.connect(":memory:"), None, "1.37.5.0", lambda record: None, log)
        self.assertIn("skipped", log)


class FixtureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        root = Path(cls.folder.name)
        make_game(root)
        cls.db, cls.records, cls.log = build(root)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        cls.folder.cleanup()

    def test_province_table(self):
        rows = {row[0]: row for row in self.db.execute("SELECT id, kind, area, region, superregion, continent, "
                                                         "trade_node, climate, terrain, owner_1444, development "
                                                         "FROM province")}
        self.assertNotIn(8, rows)  # no pixels on the map
        self.assertEqual(rows[1], (1, "land", "a_area", "r_region", "s_superregion", "europe", "node_a", None,
                                   "farmlands", "POL", 7))
        self.assertEqual(rows[3][1], "wasteland")
        self.assertEqual(rows[4][1], "sea")
        self.assertEqual(rows[6][1], "lake")
        self.assertEqual(rows[5][7], "arctic")
        self.assertEqual(self.log["province_kinds"], {"lake": 1, "land": 4, "sea": 1, "wasteland": 1})

    def test_adjacency_kinds_symmetric(self):
        edges = set(self.db.execute("SELECT a, b, kind FROM adjacency"))
        for a, b, kind in edges:
            self.assertIn((b, a, kind), edges)
        expected = {(1, 2, "land"), (1, 5, "land"), (1, 7, "land"), (1, 4, "coast"), (2, 6, "lake"),
                    (2, 3, "impassable"), (3, 4, "impassable"), (4, 7, "coast"), (5, 7, "strait"), (4, 6, "lake")}
        self.assertLessEqual(expected, edges)
        through = self.db.execute("SELECT through, border FROM adjacency WHERE a=5 AND b=7").fetchone()
        self.assertEqual(through, (4, 0))
        self.assertEqual(self.log["trade_path_steps_across_map_edge"], 1)

    def test_neighbors_path_resolve(self):
        land = extract_map.neighbors(self.db, 1, kinds=("land",))
        self.assertEqual([item["id"] for item in land], [7, 5, 2])  # Isle, Lund, Sandomierz
        self.assertEqual(extract_map.shortest_path(self.db, 2, 7), [2, 1, 7])
        self.assertEqual(extract_map.shortest_path(self.db, 5, 7, kinds=("strait",)), [5, 7])
        self.assertEqual(extract_map.shortest_path(self.db, 2, 4), [])
        self.assertEqual(extract_map.resolve_province(self.db, "krakow"), 1)
        self.assertEqual(extract_map.resolve_province(self.db, "KRAKÓW"), 1)
        self.assertEqual(extract_map.resolve_province(self.db, "PROV2"), 2)
        self.assertEqual(extract_map.resolve_province(self.db, "2"), 2)
        self.assertEqual(extract_map.resolve_province(self.db, "skane"), 5)  # definition.csv name
        self.assertIsNone(extract_map.resolve_province(self.db, "Atlantis"))
        self.assertIsNone(extract_map.resolve_province(self.db, 99))

    def test_cards(self):
        cards = {record["chunk_id"]: record for record in self.records}
        self.assertEqual(sum(record["family"] == "provinces" for record in self.records), 4)
        card = cards["map:province:1"]
        self.assertEqual(card["source_type"], "derived_index")
        self.assertIn("Kraków", card["aliases"])
        self.assertIn("PROV1", card["aliases"])
        self.assertIn("1", card["aliases"])
        self.assertIn("prowincja", card["tags"])
        self.assertIn("Poland (POL)", card["text"])
        self.assertIn("kontroler REB", card["text"])
        self.assertIn("rozwój 7", card["text"])
        self.assertIn("Sandomierz (2)", card["text"])
        self.assertIn("obszar Lesser Poland (a_area)", card["text"])
        strait = cards["map:province:5"]["text"]
        self.assertIn("Isle (7) przez Baltic (4)", strait)
        self.assertIn({"path": "map/adjacencies.csv", "lines": [2, 2]}, cards["map:province:5"]["refs"])
        area = cards["map:area:a_area"]
        self.assertEqual(area["family"], "map_areas")
        self.assertEqual(area["lines"], [1, 3])
        self.assertIn("b_area", area["text"])
        for record in self.records:
            self.assertLessEqual(len(record["text"]), 3600)


@unittest.skipUnless((GAME / "map/provinces.bmp").is_file(), "brak instalacji EU4")
class GameTest(unittest.TestCase):
    def test_real_map(self):
        started = time.perf_counter()
        db, records, log = build(GAME)
        self.assertLess(time.perf_counter() - started, 180)
        krakow = extract_map.resolve_province(db, "Kraków")
        self.assertEqual(krakow, 262)
        land = {item["id"] for item in extract_map.neighbors(db, krakow, ("land",))}
        self.assertTrue({259, 263} <= land)
        sjaelland, skane = extract_map.resolve_province(db, "Sjælland"), extract_map.resolve_province(db, "Skåne")
        strait = [item for item in extract_map.neighbors(db, sjaelland, ("strait",)) if item["id"] == skane]
        self.assertEqual(strait[0]["through"], 1258)
        self.assertGreater(log["trade_path_steps_across_map_edge"], 0)
        self.assertGreater(log["province_kinds"]["land"], 3000)


if __name__ == "__main__":
    unittest.main()
