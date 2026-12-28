"""snes_rooms' learned-tiles cache (pr/cache/snes_rooms_tiles.pickle) registers the PR maps' tileset entries exactly
as learning does (roadmap item 6, 2026-11-20). room_tilesets writes, for each atlas, the entry of the first PR map that
registered it, and 77 of FF6's 173 atlases have entries that differ between maps (tile animations, some images), so a
run that reads the learned Tiles from disk must register the same entries, in the same order, as one that learns them.

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_snes_rooms.py" -v

Each case runs in its own process (the registry is module state) with a temporary cache file, never the live one;
~1 min (it learns twice). Skips without the PR extract (pr/vanilla) or the vanilla ROM.
"""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.normpath(os.path.join(HERE, "..", "tools"))
sys.path.insert(0, TOOLS)
import prdata as P  # noqa: E402

HAVE = os.path.isdir(P.VANILLA) and os.path.exists(P.VANILLA_ROM)

# learn tiers in order (or read them from the cache) until 20+ atlases are registered (the first tiers have one or
# two maps; the 11th, ~90, brings 27 atlases, 18 of them with entries that differ between maps), then print the
# registry's hash and its atlas names
SCRIPT = r"""
import hashlib, json, sys
sys.path.insert(0, sys.argv[1])
import snes_rooms as R
cache = sys.argv[2]
R.Vanilla._disk_path = staticmethod(lambda: cache)
v = R.vanilla()
for key in v.by_key:
    v.tiles(key)
    if len(R._tileset_entries) >= 20:
        break
reg = json.dumps(list(R._tileset_entries.items()), sort_keys=True)
print(hashlib.sha1(reg.encode()).hexdigest())
print(json.dumps(sorted(R._tileset_entries)))
"""


def differing_atlases():
    """Atlases whose tileset entries differ between the PR's maps (firstgid aside)."""
    import collections
    import json
    import snes_maps as SM
    seen = collections.defaultdict(set)
    for path in SM.pr_tilemaps().values():
        with open(path, encoding="utf-8") as f:
            for ts in json.load(f).get("tilesets", []):
                seen[ts["name"]].add(json.dumps({k: v for k, v in ts.items() if k != "firstgid"}, sort_keys=True))
    return {n for n, v in seen.items() if len(v) > 1}


@unittest.skipUnless(os.path.isdir(os.path.join(P.VANILLA, "master")), "no PR extract (pr/vanilla)")
class Groups(unittest.TestCase):
    def test_the_dream_is_nobodys_castle(self):
        """A mod's room drawn like Doma Castle goes to the castle's group, however many cells Cyan's dream of it shows: the
        dream's rooms bring their own area name, step count and sepia look."""
        import port_chests as C
        import snes_rooms as R
        counts = {"map_30851": 3716, "map_20101": 3538, "map_20451": 3539, "map_20421": 833}
        self.assertEqual(R.groups_by_cells(counts), ["map_20451", "map_20101", "map_20421", "map_30851"])
        dream = {name for name, area in ((r["map_name"], r["area_id"]) for r in P.Table("map")) if area == C.TWIN_AREAS[126]}
        self.assertEqual({R.group_of(name) for name in dream}, R.COPY_GROUPS)


@unittest.skipUnless(HAVE, "needs pr/vanilla and the vanilla ROM")
class TilesCache(unittest.TestCase):
    def run_once(self, cache, **env):
        e = dict(os.environ, PYTHONHASHSEED="0", **env)
        e.pop("SNES_ROOMS_NOCACHE", None) if "SNES_ROOMS_NOCACHE" not in env else None
        r = subprocess.run([sys.executable, "-c", SCRIPT, TOOLS, cache], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=e, timeout=900)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        sha, names = r.stdout.strip().splitlines()[-2:]
        return sha, names

    def test_cached_registers_like_learning(self):
        import json
        with tempfile.TemporaryDirectory() as d:
            cache = os.path.join(d, "snes_rooms_tiles.pickle")
            off = self.run_once(cache, SNES_ROOMS_NOCACHE="1")
            self.assertFalse(os.path.exists(cache), "SNES_ROOMS_NOCACHE wrote a cache")
            names = set(json.loads(off[1]))
            # the case that matters: atlases whose entry depends on which map registered them first
            self.assertGreaterEqual(len(names & differing_atlases()), 10, f"too few contested atlases learned: {names}")
            cold = self.run_once(cache)
            self.assertTrue(os.path.exists(cache), "the cold run kept no cache")
            warm = self.run_once(cache)
            self.assertEqual(off, cold, "learning with the cache on registers differently")
            self.assertEqual(off, warm, "the learned Tiles read from disk register differently")


class TilePlan(unittest.TestCase):
    """snes_rooms.tile_plan on a made-up 4x3 room (no game files): an event opening a wall cell."""
    FLOOR, WALL = (0, ("a", 1), 0, 0), (0, ("a", 2), 0, 0)

    def setUp(self):
        import snes_rooms as R
        self.R = R
        self.bg1 = [[1, 1, 1, 1], [1, 2, 2, 1], [1, 1, 1, 1]]
        self.bg2 = [[0] * 4 for _ in range(3)]
        self.props = [(0, 0)] * 256
        self.props[2] = (0xF7, 0)                                    # tile 2: a wall
        self.cells = [[(self.WALL if t == 2 else self.FLOOR, 1 if t == 2 else 0) for t in row] for row in self.bg1]

    def plan(self, x, y, tiles, writes=None, **kw):
        return self.R.tile_plan(self.cells, (0, 0), self.bg1, self.bg2, self.props, x, y, len(tiles), 1, bytes(tiles),
                                writes=writes, **kw)

    def test_open_a_wall(self):
        p = self.plan(1, 1, [1])
        self.assertEqual(p["tag"], "passability")
        (px, py, src, attr), = p["cells"]
        self.assertEqual((px, py), (1, 1))
        self.assertEqual(self.cells[src[1]][src[0]][0], self.FLOOR)   # copied from a floor cell of the same map
        self.assertIsNone(attr)                                       # no model: no collision value

    def test_unchanged_and_put_back(self):
        self.assertEqual(self.plan(1, 1, [2])["tag"], "none")
        p = self.plan(1, 1, [2], writes={(0, 1, 1): True})           # another event opens it: put back as loaded
        self.assertEqual(p["cells"], [(1, 1, (1, 1), 1)])

    def test_a_part_the_remaster_left_out(self):
        """A mod's room has a floor (tile 1, seen under other scenery there: BG2 5) where vanilla's empty tile is a floor nobody
        gets to: the remaster drew nothing and made it a wall. It opens, with the floor's look rather than a hole."""
        drawn = [[3, 1, 1, 1], *self.bg1[1:]], self.bg2
        self.cells[0][0] = ((0, 0, 0, 0), 1)
        self.bg1[0][0], self.bg2 = 3, [[5, 0, 0, 0], *self.bg2[1:]]
        model = type("Model", (), {"collision": lambda *a: 0, "stack": lambda *a: (None, None)})
        p = self.plan(0, 0, [1], drawn=drawn, model=model)
        (px, py, src, attr), = p["cells"]
        self.assertEqual((p["tag"], (px, py), self.cells[src[1]][src[0]][0], attr), ("passability", (0, 0), self.FLOOR, 0))
        self.assertEqual(dict(p["why"]), {"bg1": 1})
        # without what the remaster drew, there is nothing to tell the look by and nothing to open
        self.assertEqual([(c[2], c[3]) for c in self.plan(0, 0, [1])["cells"]], [(None, None)])

    def test_what_is_drawn_already(self):
        """An entrance event's tiles that vanilla's map has, and the mod's doesn't: the remaster shows them."""
        drawn = [row[:] for row in self.bg1], self.bg2
        self.bg1[1][1] = 1
        self.assertEqual(dict(self.plan(1, 1, [2], drawn=drawn)["why"]), {"unchanged": 1})
        self.cells[1][1] = (self.FLOOR, 0)                            # (drawn as the mod's map loads)
        self.assertEqual(self.plan(1, 1, [2])["tag"], "passability")

    def test_a_closed_door_on_an_exit_is_floor(self):
        """A door drawn where the map has an exit: a wall tile on the SNES like the wall before it, floor in the remaster."""
        self.props[3] = (0xF7, 0)                                    # tile 3: a closed door
        drawn = [row[:] for row in self.bg1], self.bg2
        self.assertEqual([c[3] for c in self.plan(1, 1, [3], drawn=drawn)["cells"]], [None])
        p = self.plan(1, 1, [3], drawn=drawn, exits={(1, 1)})
        self.assertEqual((p["tag"], [c[3] for c in p["cells"]]), ("passability", [0]))

    def test_the_fill_of_unseen_parts_is_no_look(self):
        """The remaster fills what nobody sees with one black tile; the SNES map may have a room there."""
        black = (("a", 9), 0, 0, 0)
        for tile in (1, 1, 1, 4):                                    # (what borders the floor is seen)
            self.cells.append([(black, 1)] * 4)
            self.bg1.append([tile, 1, 1, 1])
            self.bg2.append([0] * 4)
        drawn = [row[:] for row in self.bg1], self.bg2
        (_, _, src, _), = self.plan(1, 1, [4], drawn=drawn)["cells"]
        self.assertIsNone(src)

    def test_layers(self):
        self.assertEqual(self.plan(1, 1 | 2 << 6, [1])["tag"], "bg3")
        self.assertEqual(self.R.stack_gids([{"name": "a", "firstgid": 10}], self.WALL), (0, 12, 0, 0))
        self.assertIsNone(self.R.stack_gids([{"name": "b", "firstgid": 1}], self.WALL))

    def test_a_floor_in_a_room_made_for_a_scene(self):
        """The remaster gives a room nobody walks in no collision at all: a patch that opens a floor there brings the layer."""
        tm = {"tilesets": [], "width": 3, "height": 2, "layers": []}
        coll = {"id": 6, "name": "CollisionGroup", "type": "group", "layers": []}
        self.R._put_patch(tm, coll, {(0, 0): ((0, 0, 0, 0), 1)})
        self.assertEqual(coll["layers"], [])                          # (another look only: nothing to open)
        self.R._put_patch(tm, coll, {(1, 1): ((0, 0, 0, 0), 0)}, level="UpperObject")
        layer, = coll["layers"]
        self.assertEqual((layer["name"], layer["data"]), ("UpperCollision", [1, 1, 1, 1, 0, 1]))
        self.R._put_patch(tm, coll, {(2, 1): ((0, 0, 0, 0), 0)})
        self.assertEqual([lay["data"] for lay in coll["layers"]], [[1, 1, 1, 1, 0, 0]])

    def test_a_patch_on_a_layer_the_room_left_out(self):
        """Many rooms have no BottomLayer or CeilLayer: cells drawn there bring the layer (they were black holes)."""
        ground = {"id": 3, "name": "GroundLayer", "type": "tilelayer", "width": 2, "height": 2, "data": [5, 5, 5, 5]}
        tm = {"tilesets": [{"name": "a", "firstgid": 1, "tilecount": 9}], "width": 2, "height": 2, "nextlayerid": 7,
              "layers": [{"id": 1, "name": "TileGroup", "type": "group", "layers": [ground]}]}
        coll = {"id": 6, "name": "CollisionGroup", "type": "group", "layers": []}
        self.R._put_patch(tm, coll, {(1, 0): ((("a", 2), 0, 0, ("z", 1)), 1)})
        self.assertEqual([(lay["name"], lay["id"], lay["data"]) for lay in tm["layers"][0]["layers"]],
                         [("BottomLayer", 7, [0, 3, 0, 0]), ("GroundLayer", 3, [5, 0, 5, 5])])

    def test_a_room_without_a_tile_has_no_layers(self):
        """As the remaster's black rooms: the game never finishes loading layers of nothing but zeros."""
        import types

        def drawn(ground):
            layers = [{"id": n, "name": name, "type": "tilelayer", "width": 1, "height": 1, "data": [5]}
                      for n, name in ((2, "BottomLayer"), (3, "GroundLayer"))]
            tm = {"tilesets": [{"name": "a", "firstgid": 1, "tilecount": 9}], "width": 1, "height": 1, "nextlayerid": 7,
                  "layers": [{"id": 1, "name": "TileGroup", "type": "group", "layers": layers}]}
            room = types.SimpleNamespace(width=2, height=1, layers={"BottomLayer": [[0, 0]], "GroundLayer": [ground]})
            group, = self.R.drawn_map(tm, room)["layers"]
            return {lay["name"]: lay["data"] for lay in group["layers"]}
        self.assertEqual(drawn([0, 0]), {})
        self.assertEqual(drawn([0, 4]), {"BottomLayer": [0, 0], "GroundLayer": [0, 4]})


class AtlasVariants(unittest.TestCase):
    """One atlas name can be another image in each map group: a tile learned there never stands for this group's."""

    def setUp(self):
        import snes_rooms as R
        self.R, self.was = R, R._variants
        R._variants = {"castle": {"map_2": frozenset({253})}}

    def tearDown(self):
        self.R._variants = self.was

    def test_names(self):
        R = self.R
        self.assertEqual(R._learned(("castle", 253), "map_2"), ("castle@map_2", 253))
        for ref, group in ((("castle", 253), "map_1"), (("castle", 7), "map_2"), (("cave", 253), "map_2"), (0, "map_2")):
            self.assertEqual(R._learned(ref, group), ref)
        self.assertEqual(R._mine(("castle@map_2", 253), "map_2"), ("castle", 253))
        self.assertIsNone(R._mine(("castle@map_2", 253), "map_1"), "a sword there, a chair here")
        self.assertIsNone(R._mine(("castle", 253), "map_2"))
        self.assertEqual(R._mine(("castle", 7), "map_2"), ("castle", 7))

    def test_a_room_takes_its_own_groups_drawing(self):
        def model(group):
            m = self.R.Model.__new__(self.R.Model)
            m.group, m.textures, m._mines, m._oks, m._twins_oks = group, {"castle"}, {}, {}, {}
            return m
        chair, sword = (0, ("castle", 253), 0, 0), (0, ("castle@map_2", 253), 0, 0)
        self.assertTrue(model("map_1").ok(chair) and model("map_2").ok(sword))
        self.assertFalse(model("map_1").ok(sword) or model("map_2").ok(chair))
        self.assertEqual(model("map_2").twin(sword[1]), ("castle", 253), "named as the group's rooms name it")

    def test_same_drawing(self):
        import numpy as np
        tile = np.zeros((256, 4), np.uint8)
        tile[:, 3], tile[::2, :3] = 255, 200
        dim, other, hole = tile.copy(), tile.copy(), tile.copy()
        dim[:, :3] = tile[:, :3] // 2 + 20
        other[:, :3] = 0
        other[:128, :3] = 200
        hole[:64, 3] = 0
        same = self.R._same_drawing
        self.assertTrue(same(tile, tile) and same(tile, dim) and same(None, None))
        self.assertFalse(same(tile, other) or same(tile, hole) or same(tile, None))
        tip = tile.copy()
        tip[20:, 3] = 0
        self.assertTrue(same(tip, None) and same(None, tip), "a rail's last pixels")


@unittest.skipUnless(HAVE, "needs the PR extract")
class Copies(unittest.TestCase):
    def test_a_copy_uses_the_games_own_roofs(self):
        import json

        import snes_rooms as R
        with tempfile.TemporaryDirectory() as out:
            rows = {}
            assets = R.clone_map(out, "Map_20081_3", "Map_20081_99", 899, 1899, [], rows=rows)
            folder = os.path.join(out, "map_20081", *R.RES.split("/"), "Map_20081")
            with open(os.path.join(folder, "package.json"), encoding="utf-8") as f:
                entry = next(m for m in json.load(f)["map"] if m["name"] == "Map_20081_99")
            self.assertEqual((entry["hidden_passage"], entry["tilemap"]), ("Map_20081_3/hidden_passage", "Map_20081_99/tilemap"))
            self.assertNotIn("hidden_passage.json", os.listdir(os.path.join(folder, "Map_20081_99")))
            self.assertFalse([a for a in assets if "hidden_passage" in a[0]])


if __name__ == "__main__":
    unittest.main()
