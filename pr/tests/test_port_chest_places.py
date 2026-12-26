"""port_chests: every copy of a chest in the PR takes the contents of the SNES chest of its own place.

  pr/.venv/Scripts/python -m unittest discover -s pr/tests -p "test_port_chest_places.py" -v

The SNES and the PR both keep some places more than once, the copies sharing one treasure flag. Layout can't tell
two copies with the same chests apart: up to 2026-12-26 the World of Ruin's Doma Castle took the chests of Cyan's
dream, and the dream the castle's. Here the doors say which copy is whose, not the table the porter uses.
Tests needing the US ROM or the PR extract skip without them.
"""
import os
import sys
import unittest
from collections import defaultdict
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import port_chests as C  # noqa: E402
import prdata as P  # noqa: E402

# PR treasure flags no SNES chest stands for: the remaster's own chest objects for what the SNES does by event
# (Ebot's Rock's coral, the dream train's Lump of Metal, Owzer's four, the Phantom Train's empty one)
EVENT_CHESTS = {198, 221, 222, 223, 224, 225, 253, 254, 255, 256, 260}


def room(e):
    return os.path.basename(os.path.dirname(e["file"]))


class SettleTwins(unittest.TestCase):
    def test_each_copy_to_its_own_place(self):
        """The layout's answer (the dream's chest on the World of Ruin's copy, one copy on no chest) is put right."""
        ent = lambda area, flag: {"file": f"/{area}/entity_default.json", "obj": 1, "flag": flag, "battle": None, "area": area}
        castles, dream, other = [ent("18", 54), ent("18", 54)], ent("19", 54), ent("18", 60)
        side, side_dream = ent("18", 56), ent("19", 56)
        ents = castles + [dream, other, side, side_dream]
        chest = lambda m, x, y, bit: {"map": m, "x": x, "y": y, "bit": bit}
        vanilla = {k: chest(*k, bit) for k, bit in (((123, 28, 49), 53), ((126, 28, 49), 53), ((123, 33, 34), 96),
                                                    ((124, 33, 34), 96), ((126, 33, 34), 96), ((5, 1, 1), 7))}
        flags = {(123, 28, 49): [castles[0], dream], (126, 28, 49): [castles[1]], (123, 33, 34): [side], (5, 1, 1): [other]}
        with mock.patch.object(C, "pr_area", lambda f: f.split("/")[1]):
            got = C.settle_twins(flags, vanilla, ents)
        self.assertEqual(got[(123, 28, 49)], castles)
        self.assertEqual(got[(126, 28, 49)], [dream])
        self.assertEqual(got[(123, 33, 34)], [])                # no way to it: map 124's is the room's
        self.assertEqual(got[(124, 33, 34)], [side])
        self.assertEqual(got[(126, 33, 34)], [side_dream])      # a copy the layout gave to no chest
        self.assertEqual(got[(5, 1, 1)], [other])               # not a twin map's


class Leftovers(unittest.TestCase):
    def test_a_forgotten_copy_takes_the_others(self):
        chest = lambda m, contents, **kw: {"map": m, "x": 1, "y": 1, "bit": 5, "type": C.ITEM, "contents": contents, **kw}
        bc = {(123, 1, 1): chest(123, 47), (126, 1, 1): chest(126, 240), (9, 1, 1): chest(9, 3)}
        got = C.leftovers(bc, {(126, 1, 1): (123, 1, 1)})
        self.assertEqual(got, {**bc, (126, 1, 1): chest(126, 47)})
        self.assertEqual(bc[(126, 1, 1)]["contents"], 240)      # the ROM's own reading stays


class EveryCopy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not P.VANILLA_ROM or not os.path.exists(P.VANILLA_ROM):
            raise unittest.SkipTest("no US ROM")
        if not os.path.isdir(os.path.join(P.VANILLA, "master")):
            raise unittest.SkipTest("no PR extract (pr/vanilla)")
        import ff6snes as S
        cls.rom = S.Rom(P.VANILLA_ROM)
        cls.chests = C.snes_chests(cls.rom)
        cls.flags = C.match_flags(cls.chests)

    def test_no_copy_left_out(self):
        """Every chest object of the PR has one SNES chest, so a mod's change to it reaches every copy."""
        sources = defaultdict(list)
        for k, es in self.flags.items():
            for e in es:
                sources[(e["file"], e["obj"])].append(k)
        left = [f"flag {e['flag']}: {room(e)} #{e['obj']}" for e in C.pr_chests()
                if (e["file"], e["obj"]) not in sources and e["flag"] not in EVENT_CHESTS]
        self.assertEqual(left, [], "PR chests no SNES chest gives its contents to")
        self.assertEqual({k: v for k, v in sources.items() if len(v) > 1}, {}, "PR chests with two SNES chests")

    def test_each_copy_is_its_own_places(self):
        """A chest's SNES map and its PR room are in the same world by their doors (the World of Balance's, the World of
        Ruin's, both, or neither: Cyan's dream), wherever another copy of that chest would fit the room."""
        import snes_maps
        snes, pr = snes_maps.pair_worlds(self.rom.data)

        def fits(k, e):
            a, b = snes.get(k[0], set()), pr.get(room(e), set())
            return bool(a & b) if a and b else not a and not b
        copies = defaultdict(list)
        for k, c in self.chests.items():
            copies[(c["bit"], c["x"], c["y"])].append(k)
        wrong = []
        for k, es in self.flags.items():
            c = self.chests[k]
            others = [o for o in copies[(c["bit"], c["x"], c["y"])] if o != k]
            wrong += [f"flag {e['flag']}: {room(e)} takes SNES map {k[0]}'s chest, not {o[0]}'s"
                      for e in es for o in others if not fits(k, e) and fits(o, e)]
        self.assertEqual(wrong, [])

    def test_doma(self):
        """By hand: the World of Balance's castle, the World of Ruin's and Cyan's dream, from the SNES maps their doors
        and events lead to (123, with a side room on 124; 126)."""
        got = {k: sorted(room(e) for e in self.flags[k]) for k in self.chests if k[0] in (123, 124, 126)}
        want = {}
        for spot, n in (((52, 47), 3), ((55, 5), 2), ((28, 49), 5), ((31, 50), 5), ((56, 47), 3), ((33, 34), 6)):
            want[(123, *spot)] = [f"Map_20101_{n}", f"Map_20451_{n}"]
            want[(126, *spot)] = [f"Map_30851_{n}"]
        want[(124, 33, 34)], want[(123, 33, 34)] = want[(123, 33, 34)], []
        self.assertEqual(got, want)
        names = P.messages("system", "en")
        self.assertEqual({a: P.strip_tags(names[P.Table("area")[int(a)]["area_name"]]) for a in set(C.TWIN_AREAS.values())},
                         {"18": "Doma Castle", "19": "Dreamscape - Doma Castle"})


if __name__ == "__main__":
    unittest.main()
