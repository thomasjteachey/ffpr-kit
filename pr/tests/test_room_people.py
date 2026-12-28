"""room_people: people and things in the rooms room_clones.Cloner makes, and save points taken out of the game's rooms.

Map 403 copies map 413 (the Coliseum, whose counters pass a talk on) and gets people of its own. Needs the PR extract
(pr/vanilla) and the vanilla ROM.

    .venv/Scripts/python -m unittest tests.test_room_people -v
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import prdata as P  # noqa: E402

HAVE = os.path.isdir(P.VANILLA) and os.path.exists(P.VANILLA_ROM)
NEW, SOURCE, TOWER = 403, 413, 412
COUNTER, HALL, GUEST, STONE, NOWHERE = (52, 16), (42, 6), (54, 18), (44, 16), (0, 0)
GUEST_FLAG = ("ScenarioFlag3", 100)


@unittest.skipUnless(HAVE, "needs pr/vanilla and the vanilla ROM")
class People(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import ff6snes as S
        import room_clones as RC
        import moved_doors as MD
        import room_people as RP
        import snes_maps as SM
        from pr_script import op
        van = S.rom_bytes(P.VANILLA_ROM)
        mod, real = bytearray(van), SM.exits                  # map 403 has map 413's doors

        def guest(s):
            after = s.more([op("Msg", s=["AFTER"]), op("Exit")])
            return [op("SetFlag", i=[GUEST_FLAG[1]], s=[GUEST_FLAG[0]]), *s.leave(), op("EncountBoss", i=[1], s=[after]),
                    op("Exit")]
        cls.tmp = tempfile.TemporaryDirectory()
        people = [RP.Person(COUNTER, 34, lambda s: [op("Msg", s=["INN"]), op("Exit")]), RP.Person(HALL, 36),
                  RP.Person(GUEST, 120, guest, facing=1, gone=GUEST_FLAG),
                  RP.Person(STONE, 96, lambda s: [op("Exit")], thing=True, gone=("ScenarioFlag3", 101)),
                  RP.Person(NOWHERE, 34)]
        with mock.patch.object(SM, "exits", lambda rom, m, *a: real(van, SOURCE if rom is mod and m == NEW else m, *a)):
            cls.c = RC.Cloner(van, mod, {NEW: SOURCE}, log=lambda *a: None, people={NEW: people}, no_saves={TOWER},
                              rules=MD.Rules(script_id=12000))
            cls.files = cls.c.write(cls.tmp.name, {r.map_id: 4000 + r.map_id for r in cls.c.rooms})
        cls.placed = {tuple(p["snes_at"]): p for p in cls.c.people.placed}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def load(self, name, fname="entity_default"):
        path = next(f for f in self.files if f.endswith(f"/{name}/{fname}.json"))
        with open(os.path.join(self.tmp.name, path), encoding="utf-8") as f:
            return json.load(f)

    @staticmethod
    def objects(doc):
        from prkit import room_walk as W
        return [(W.props(o), W.cells(o)) for lay in W.object_layers(doc) for o in lay.get("objects") or []]

    def script(self, sid):
        row = next(r for r in self.c.door_rows if int(r["id"]) == sid)
        path = next(f for f in self.files if f.endswith(f"/{row['script_name']}.json"))
        with open(os.path.join(self.tmp.name, path), encoding="utf-8") as f:
            return json.load(f)

    def test_each_stands_where_the_mod_put_him(self):
        self.assertEqual({COUNTER, HALL, GUEST, STONE}, set(self.placed))
        self.assertEqual([f"people of {NEW}: nobody can get to {NOWHERE}"], self.c.problems)
        entry = self.c.of[NEW][0].entry
        for at, p in self.placed.items():
            self.assertEqual([at[0] + entry["dx"], at[1] + entry["dy"]], p["at"])
            who, cells = next((o, c) for o, c in self.everyone(p["room"]) if o.get("entity_id") == p["entity"])
            self.assertEqual((p["look"], [tuple(p["at"])]), (who["asset_id"], list(cells)))

    def everyone(self, room):
        out = self.objects(self.load(room))
        for f in self.files:
            if f"/{room}/ev_" in f:
                out += self.objects(self.load(room, os.path.basename(f)[:-5]))
        return out

    def test_a_counter_passes_the_talk_on(self):
        from prkit import room_walk as W
        p = self.placed[COUNTER]
        relays = [c for o, cells in self.objects(self.load(p["room"])) if o.get("object_type") == 16 for c in cells]
        self.assertIn((p["at"][0], p["at"][1] + 1), relays)
        self.assertTrue(W)

    def test_what_he_does(self):
        self.assertEqual(["INN"], [t for m in self.script(self.placed[COUNTER]["script"])["Mnemonics"] if m["mnemonic"] == "Msg"
                                   for t in m["operands"]["sValues"] if t])
        self.assertEqual(0, self.placed[HALL]["script"])

    def test_who_is_gone_stays_gone(self):
        p = self.placed[GUEST]
        always = {o.get("entity_id") for o, _ in self.objects(self.load(p["room"]))}
        self.assertIn(self.placed[COUNTER]["entity"], always)
        self.assertNotIn(p["entity"], always)
        room = self.load(p["room"], f"sc_map_{p['room'][4:].lower()}")
        ms = room["Mnemonics"]
        k = next(i for i, m in enumerate(ms) if m["mnemonic"] == "SetEntities" and m["operands"]["sValues"][0].startswith("ev_"))
        test, lay = ms[k - 1], ms[k]["operands"]["sValues"][0]
        self.assertEqual(("Branch", GUEST_FLAG[1], 1, GUEST_FLAG[0]),
                         (test["mnemonic"], *test["operands"]["iValues"][:2], test["operands"]["sValues"][0]))
        self.assertGreater(test["operands"]["iValues"][2], k)
        self.assertEqual({p["entity"]}, {o.get("entity_id") for o, _ in self.objects(self.load(p["room"], lay))})

    def test_what_comes_after_is_a_script_of_the_room(self):
        sc = self.script(self.placed[GUEST]["script"])
        after = next(m["operands"]["sValues"][0] for m in sc["Mnemonics"] if m["mnemonic"] == "EncountBoss")
        self.assertTrue(any(f.endswith(f"/{after}.json") for f in self.files))
        jumps = [i for m in sc["Mnemonics"] for i in m["operands"]["iValues"] if isinstance(i, str)]
        self.assertEqual([], jumps)                      # every label is an instruction by now

    def test_the_games_files_know_of_them(self):
        p = self.placed[GUEST]
        group = next(f for f in self.files if f"/{p['room']}/ev_" in f).split("/", 1)[0]
        with open(os.path.join(self.tmp.name, group, "keys", "room_clones.json"), encoding="utf-8") as f:
            keys = json.load(f)
        self.assertTrue([k for k in keys["keys"] if f"{p['room']}/ev_" in k])

    def test_a_save_point_taken_away(self):
        import room_doors as D
        for r in D.own_rooms(TOWER):
            got = self.objects(self.load(r["pr"]))
            self.assertFalse([o for o, _ in got if o.get("object_type") == 9])
            self.assertTrue([o for o, _ in got if o.get("object_type") == 3])


if __name__ == "__main__":
    unittest.main()
