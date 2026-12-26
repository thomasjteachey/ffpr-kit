"""The fight runner (tools/audit/fights.py) without a game: which battles it plays, the batch it writes, what it reads
back from a run's log and what it calls a fault.

    python -m unittest tests.test_fights -v
"""
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))
from audit import ff5, fights  # noqa: E402

ROOM = "Map_1_1"
TABLES = {
    "monster_party": {i: {**{f"monster{k}": "0" for k in range(1, 10)}, **{f"monster{k + 1}": str(m) for k, m in enumerate(ms)}, "script_name": s}
                      for i, ms, s in ((10, [1, 1], "0"), (11, [2], "7"), (12, [3], "0"), (13, [4], "0"))},
    "monster": {i: {"mes_id_name": f"M{i}"} for i in range(1, 5)},
    "script": {7: {"script_name": "sc_b_x"}},
}
TEXT = {"M1": "Goblin", "M2": "Siren", "M3": "Mimic", "M4": "Rare Mimic"}


class Seed(SimpleNamespace):
    def __init__(self, **kw):
        super().__init__(name="seed", owned={5}, pkg={"packs": {"1": {"party": 10}, "2": {"party": 11, "rare": {"party": 10}}}, "items": {"33": 133}},
                         chest=None, **kw)

    def table(self, name):
        return TABLES[name]

    def text(self, _name):
        return TEXT

    def script_names(self):
        return {9: "sc_box"}

    def room_ids(self):
        return {ROOM: 1}

    def room_files(self, _room):
        return {"sc_box.json"}

    def room_objects(self, _room):
        p = {"action_id": fights.CHEST, "content_id": 50, "content_num": 1, "script_id": 9, "entity_id": 4}
        return [{"x": 3, "y": 4, "props": p}, {"x": 3, "y": 4, "props": dict(p)}, {"x": 9, "y": 9, "props": dict(p, script_id=0, entity_id=5)}]

    def room_rel(self, room):
        return (room,)

    def json_file(self, *_rel):
        return {"Mnemonics": [{"mnemonic": "Msg"}, {"mnemonic": "Encount", "operands": {"iValues": [12, 13, 0], "sValues": ["after"]}}]}

    def snes_maps_of(self):
        return {ROOM: [(5, {})]}

    def area(self, _room):
        return ", A Cave"


class Ev:
    """Three events: 100 and 101 fight group 1 and do the same, 200 fights group 2 (with a rarer formation)."""
    BATTLES = {100: [1], 101: [1], 200: [2], 300: []}

    def __init__(self, _seed):
        pass

    def roots(self):
        return {e: ["a trigger"] for e in self.BATTLES}

    def entry_events(self, entry):
        return [entry]

    def effects(self, e):
        return SimpleNamespace(battles=self.BATTLES[e], rewards=[], warps=[], party=[], vehicles=[], bits=[], pr_ops=[], lines=[])


def played(_seed, asked, _evidence, _jobs):
    return [{"id": "x", "key": f["key"], "kind": "routed", "room": ROOM, "map": 1, "point": 1, "snes_map": 5, "target": "e1",
             "events": [f["detail"]["event"]], "near": None} for f in asked]


def fight(**kw):
    f = {"n": 1, "case": "c0000", "party": 11, "end": "Win", "over": True, "phase": "WinResult", "phases": ["Play", "WinResult"], "scripts": [],
         "forms": [{"at": 1.0, "party": 11, "monsters": [{"id": 2, "u": 0, "hp": 5, "max": 5, "x": .3, "y": .5, "w": .1, "h": .1, "drawn": True}]}],
         "unseen": {}, "outside": {}, "still": 1, "acts": 4, "down": 0, "exp": 1, "ap": 1, "gil": 1, "drops": [], "secs": 9, "game": 30, "now": None}
    return {**f, **kw}


class Fights(unittest.TestCase):
    def setUp(self):
        for target, new in ((fights, "Events"), (fights.walker, "cases"), (fights.walker, "_point")):
            p = mock.patch.object(target, new, {"Events": Ev, "cases": played, "_point": lambda *_a: 1}[new])
            p.start()
            self.addCleanup(p.stop)
        self.seed = Seed()

    def cases(self, **kw):
        return {c["key"]: c for c in fights.cases(self.seed, {}, **kw)[0]}

    def test_each_battle_once_its_rarer_formation_and_the_boxes(self):
        c = self.cases()
        self.assertEqual(sorted(c), ["box:Map_1_1:e4", "event:100", "event:200", "event:200:second", "party:13"])
        self.assertEqual(c["event:100"]["same"], [101])
        self.assertEqual((c["event:200"]["parties"], c["event:200:second"]["parties"], c["event:200:second"]["second"]), ([11], [10], True))
        self.assertEqual((c["box:Map_1_1:e4"]["parties"], c["box:Map_1_1:e4"]["content"]), ([12, 13], 50))

    def test_every_event_and_only_what_no_other_port_had(self):
        self.assertIn("event:101", self.cases(every=True))
        known = {fights.signature(self.seed, p) for p in (10, 12, 13)}
        self.assertEqual(sorted(self.cases(known=known)), ["event:200"])

    def test_the_batch_leaves_the_battle_alone_and_ends_on_the_ending(self):
        todo = list(self.cases().values())
        last = {next(c["id"] for c in todo if c["key"] == "event:100")}
        doc = fights.batch("f", "port", "dll", todo, {}, ["fixture level party 99"], "C:/shots", per_launch=3, last=last)
        self.assertEqual([len(r["requests"]) for r in doc["runs"]], [4, 3])
        steps = [s for r in doc["runs"] for q in r["requests"] for s in q["steps"]]
        self.assertTrue(all("fight=own" in s for s in steps if s.startswith("snesev walk start")))
        self.assertFalse([s for s in steps if s.startswith(("endfight", "enemyhp"))])
        first = doc["runs"][0]["requests"][0]["steps"]
        self.assertEqual(first[-1], "snesev walk base")
        self.assertLess(first.index("fixture level party 99"), first.index("fights on auto"))
        self.assertEqual({doc["runs"][-1]["requests"][-1]["id"]}, last)

    def test_a_loss_is_a_launch_of_its_own_and_goes_on_to_a_new_game(self):
        todo = list(self.cases().values())[:2]
        doc = fights.batch("f", "port", "dll", todo, {}, [], "C:/shots", way="lose")
        self.assertEqual([len(r["requests"]) for r in doc["runs"]], [2, 2])
        self.assertIn("newgame", doc["runs"][0]["requests"][1]["steps"])
        self.assertNotIn("fights on auto", doc["runs"][0]["requests"][0]["steps"])

    def read(self, *lines):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.log")
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
            return fights.read_log(path)

    def test_a_log_is_read_case_by_case(self):
        out = self.read("[Error] before the first case", "[Info   :Kit] [fight] case c0000", "[fight] " + json.dumps(fight(over=False)),
                        "[Error  :x] NullReferenceException", "[fight] " + json.dumps(fight()),
                        "[walk] walk done c0000 | routed a; battle; seconds 9.0", "[fight] step stepped down from 1,2, field state Player",
                        "[fight] case c0001")
        self.assertEqual(out["c0000"]["walk"], ["routed a", "battle", "seconds 9.0"])
        self.assertEqual((len(out["c0000"]["fights"]), len(out["c0000"]["errors"]), out["c0000"]["step"][:7]), (1, 1, "stepped"))
        self.assertEqual(out["c0001"]["fights"], [])

    def test_what_stands_behind_a_stuck_case_is_played_again(self):
        case = "[fight] case c000%d"
        done = "[walk] walk done c000%d | routed a; %s"
        out = self.read(case % 0, "[fight] " + json.dumps(fight()), done % (0, "battle"), case % 1, "[fight] " + json.dumps(fight(over=False, case="c0001")),
                        done % (1, "stuck a battle"), case % 2, case % 3)
        self.assertEqual(fights.held_up(out), ["c0002", "c0003"])
        self.assertEqual(fights.held_up(self.read(case % 0, "[fight] " + json.dumps(fight()), done % (0, "battle"), case % 1)), [])

    def judge(self, key="event:200", walk=("routed a", "battle"), step="stepped down", **kw):
        case = self.cases()[key]
        seen = {"walk": list(walk), "fights": [fight(**kw)], "step": step, "errors": [], "under": None}
        with mock.patch.object(fights.walker, "rewards_of", lambda *_a: []):
            return fights.judge(self.seed, case, seen, {}, set())[0]

    def test_a_won_fight_is_no_fault(self):
        self.assertEqual(self.judge(), [])

    def test_what_is_a_fault(self):
        for want, kw in (("undrawn for 9 s", {"unseen": {"0:2": 9.0}}), ("outside the picture", {"outside": {"0:2": 9.0}}), ("ended Lose", {"end": "Lose"}),
                         ("party 13 came", {"party": 13}), ("it began with nobody", {"forms": []}), ("can't walk", {"step": "no step from 1,2"}),
                         ("didn't start the event", {"walk": ["own no action"]})):
            with self.subTest(want):
                self.assertIn(want, "; ".join(self.judge(**kw)))
        self.assertEqual(self.judge(unseen={"0:2": 1.0}), [])

    def test_a_chests_content_comes_once(self):
        kw = dict(key="box:Map_1_1:e4", party=12, forms=[{"at": 1, "party": 12, "monsters": [{"id": 3}]}])
        self.assertEqual(self.judge(walk=["own action started", "item 50 1"], **kw), [])
        self.assertEqual(self.judge(walk=["own action started", "item 50 2"], drops=[[50, 1]], **kw), [])
        self.assertIn("came 2 time(s)", self.judge(walk=["own action started", "item 50 2"], **kw)[0])
        self.assertIn("came 0 time(s)", self.judge(walk=["own action started"], **kw)[0])

    def test_the_table(self):
        case = self.cases()["event:100"]
        seen = {"walk": [], "fights": [fight(party=10)], "step": "", "errors": [], "under": None}
        row = fights.row_of(self.seed, case, seen, [], [])
        self.assertIn("| event 100 (and 1 that do the same) | A Cave (Map_1_1) | Goblin x2 | - | 30 s | good |", fights.table([row]))



class MonsterData(unittest.TestCase):
    """ff5.audit: a stat the porter never wrote is a finding on every boss the mod gave another one."""

    def ports(self, ported):
        ids = SimpleNamespace(monster=lambda i: i + 1)

        def game(mult):
            stats = [{**dict.fromkeys(ff5.STATS, 0), "hp": 100 + 3 * i, "attack_mult": mult.get(i, i % 7)} for i in range(40)]
            return SimpleNamespace(monsters=lambda: [SimpleNamespace(id=i, props=p, gfx=bytes(5)) for i, p in enumerate(stats)])
        rows = {i + 1: {"id": str(i + 1), "hp": str(100 + 3 * i), "attack_count": str(i % 7)} for i in range(40)}
        new = {k: {**r, **ported.get(k, {})} for k, r in rows.items()}
        port = SimpleNamespace(text=lambda _n: {}, vanilla_table=lambda _t: rows, table=lambda _t: new)
        return ff5.audit(game({}), lambda _p: game({5: 60}), ids)(port)

    def test_a_stat_left_behind(self):
        found = self.ports({})
        self.assertEqual([(f["detail"]["row"], f["detail"]["column"], ff5.field_name(f)) for f in found],
                         [(6, "attack_count", "attack_mult")])
        self.assertEqual(self.ports({6: {"attack_count": "60"}}), [])


if __name__ == "__main__":
    unittest.main()
