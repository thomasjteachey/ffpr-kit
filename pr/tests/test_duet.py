"""The duet's own rules (tools/duet, docs/duet.md): what a route may say, what a difference is and when it is told. No ROM, no game."""
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
from duet import compare, ff6_growth, ff6_hits, ff6_ids, page, port, snes, tape  # noqa: E402
from duet.route import Route, bets  # noqa: E402

ROUTE = """# how it starts
leg one The first
c3,4            # a door
e2 answer 1 0
port do fights off
leg two The second
c5,6 side=below party=0,4/5
a7,8 skip=port the chest is a scene here
"""


class Routes(unittest.TestCase):
    def test_reads(self):
        r = Route(ROUTE)
        self.assertEqual([x.id for x in r.legs], ["one", "two"])
        self.assertEqual([s.id for s in r.legs[0].stops], ["one.1", "one.2"])
        self.assertEqual(r.legs[0].stops[1].answers, [1, 0])
        self.assertEqual(r.legs[0].steps[2], "fights off")
        self.assertEqual(r.legs[1].stops[0].parties, [[0, 4], [5]])
        self.assertEqual((r.legs[1].stops[1].skip, r.legs[1].stops[1].why), ("port", "the chest is a scene here"))

    def test_refuses(self):
        for text in ("c1,2", "leg a A\nx1,2", "leg a A\nc1,2 upwards", "leg a A\nleg a B", "leg a A\nc1,2 skip=port"):
            with self.assertRaises(ValueError, msg=text):
                Route(text)

    def test_a_bet_a_hunt_and_a_room_without_its_people(self):
        stops = Route("leg a A\ne9 bet=41:2 secs=300 answer 0\nhunt\nc6,20 side=below tame\ne1").legs[0].stops
        self.assertEqual([bets(s.options) for s in stops], [(41, 2), None, None, None])
        self.assertEqual([s.target for s in stops[1:3]], ["hunt", "c6,20"])
        self.assertIn("tame", stops[2].options)
        self.assertEqual(bets(["bet=7"]), (7, 0))

    def test_rooms_drawn_by_lot(self):
        stops = Route("leg a A\nroam404e0/e2 until=7:22 skip=port a room of chance\nroam405c23,19 skip=port a room of chance").legs[0].stops
        self.assertEqual([(s.target, s.skip) for s in stops], [("roam404e0/e2", "port"), ("roam405c23,19", "port")])
        with self.assertRaises(ValueError):
            Route("leg a A\nroam404")

    def test_a_tape_is_stale_from_the_change_on(self):
        a, b = Route(ROUTE).keys(b"rom", "1"), Route(ROUTE.replace("c5,6", "c5,7")).keys(b"rom", "1")
        self.assertEqual(a["one"], b["one"])
        self.assertNotEqual(a["two"], b["two"])
        self.assertNotEqual(a["one"], Route(ROUTE).keys(b"other", "1")["one"])
        self.assertEqual(a, Route(ROUTE.replace("port do fights off\n", "")).keys(b"rom", "1"))        # (the SNES game doesn't play it)
        plain, port = (Route("leg a A\ne9 answer 0 1" + x).keys(b"rom", "1") for x in ("", " skip=port it has no such person"))
        self.assertEqual(plain, port)
        self.assertEqual(Route("leg a A\ne9 answer 0 1 skip=port no such person").legs[0].stops[0].answers, [0, 1])


class Tapes(unittest.TestCase):
    def test_a_whole_run_reaches_its_goals(self):
        tapes = {"a": {"stops": {"a.1": {"change": {"flags": {"+": [0xD2], "-": [0xD3]}, "items": {"209": 1, "7": -1}, "gil": 5}},
                                 "a.2": {"change": {"espers": {"+": [10]}, "characters": {"3": {"level": [1, 2]}}}}}}}
        goals = {"the mountain": "flag 0xD2", "the glove": "items 209", "the esper": "espers 10", "the cave": "flag 0xD3", "the lot": "items 7"}
        self.assertEqual(tape.missed(tapes, goals), ["the cave", "the lot"])

    def test_a_stop_of_chance_is_played_until_it_brings_what_is_wanted(self):
        class Game:
            log, lot, tries = [], 0, []
            class snes:
                frame = 0
                state = restore = save_state = screenshot = staticmethod(lambda *a, **k: None)
            def picture(self): return {"map": 1, "cell": (1, 1)}
            def frames(self, n): pass
            def reroll(self, n): self.lot = n
            def play(self, *a):
                self.tries.append(self.lot)
                return {"how": "done", "from": [1, 1, 1], "at": [1, 1, 1], "log": [], "change": {"items": {str(90 + self.lot): 1}}}
        with tempfile.TemporaryDirectory() as work:
            t = tape.play(Game(), Route("leg a A\ne1 gain=93").legs[0], "key", work, log=lambda x: None)
        self.assertEqual((t.get("failed"), Game.tries, t["stops"]["a.1"]["change"]["items"]), (None, [0, 1, 2, 3], {"93": 1}))


class Differ(unittest.TestCase):
    def test_what_changed(self):
        a = {"map": 1, "cell": (1, 2), "flags": {1, 2}, "gil": 10, "items": {1: 2}, "party": [0], "characters": {0: {"level": 1, "hp": 5}}}
        b = {"map": 2, "cell": (3, 2), "flags": {2, 3}, "gil": 30, "items": {1: 1, 4: 1}, "party": [0, 1], "characters": {0: {"level": 2, "hp": 5}}}
        self.assertEqual(snes.differ(a, b), {"flags": {"+": [3], "-": [1]}, "gil": 20, "items": {"1": -1, "4": 1}, "party": [[0], [0, 1]],
                                             "characters": {"0": {"level": [1, 2]}}})


class Ids:
    """Both games alike, and every song and battle numbered the same."""
    names = {}

    def facts(self, state):
        return state

    def strangers(self, state):
        return ()

    def actor(self, state, i):
        return i + 1

    def inside(self, m):
        return []

    def pr_facts(self, state, strangers=()):
        return self.facts(state)

    def same_place(self, snes_at, pr_map, cell):
        return snes_at[0] == pr_map, (cell[0] - snes_at[1], cell[1] - snes_at[2])

    def also(self, *a, **k):
        return []

    def used(self, *a):
        return None

    def doers(self, *a):
        return []

    def answer(self, *a):
        return []

    def speaks(self, line):
        return "turtle" in line

    def tied(self, bit):
        return bit != 624

    def options(self, line):
        return []

    def battle(self, monsters):
        return monsters

    def held_back(self, formation, monsters):
        return [m for m in (monsters if isinstance(monsters, list) else []) if str(m).startswith("late")]

    def pr_battle(self, fight):
        return fight["party"]

    def song(self, n):
        return n

    def said(self, n):
        return (n if isinstance(n, str) else n[1]).split()

    pr_said = said

    def by_monster(self, key):
        return key.startswith("grr")

    def drawn(self):
        return [["oh", "maria"]]

    def untouched(self, n):
        return str(n).startswith("old")

    def remasters(self, key):
        return key.startswith("new")

    def name(self, what):
        return what

    def stays(self, fact):
        return fact == "flag kept"


def stop(at, state, log=()):
    return {"from": [1, 0, 0], "at": at, "log": [list(x) for x in log], "state": state, "how": "done"}


def seen(at, state, fights=(), messages=(), lines=()):
    whole = {**state, "map": at[0], "cell": at[1:]}
    return {"how": "done", "lines": list(lines), "errors": [], "before": whole, "after": whole, "messages": list(messages),
            "fights": [{"party": p, "end": e, "over": True} for p, e in fights]}


class Compare(unittest.TestCase):
    def run_it(self, snes_stops, pr_stops, accepted=()):
        route = Route("leg a A\n" + "c1,1\n" * len(snes_stops))
        tape = {"a": {"start": pr_stops[0]["before"], "stops": {f"a.{k + 1}": s for k, s in enumerate(snes_stops)}}}
        rows = compare.run(Ids(), route, tape, {f"a.{k + 1}": s for k, s in enumerate(pr_stops)}, accepted)
        return [[d.what for d in found if d.grave and not d.why] for *_, found in rows]

    def test_a_difference_is_told_once(self):
        state = lambda gil: {"gil": gil, "map": 1, "cell": [1, 1]}  # noqa: E731
        snes_side = [stop([1, 1, 1], state(g)) for g in (100, 200, 300)]
        self.assertEqual(self.run_it(snes_side, [seen([1, 1, 1], state(g)) for g in (100, 250, 350)]), [[], ["gil"], []])
        self.assertEqual(self.run_it(snes_side, [seen([1, 1, 1], state(g)) for g in (100, 250, 360)]), [[], ["gil"], ["gil"]])

    def test_stops_the_port_played_in_one_go(self):
        route = Route("leg a A\nc1,1\ne1 with\ne2 with\nc1,2")
        s = lambda gil: {"gil": gil, "map": 1, "cell": [1, 1]}  # noqa: E731
        said = lambda word, n: stop([n, 1, 1], s(n), [("text", word)])  # noqa: E731
        tape = {"a": {"start": s(0), "stops": {f"a.{k}": said(w, k) for k, w in enumerate(("one more", "two more", "three more", "four more"), 1)}}}
        rows = compare.run(Ids(), route, tape, {"a.1": {**seen([3, 1, 1], s(3), messages=["one more", "two more", "three more"]), "before": {**s(0), "map": 1}}, "a.4": seen([4, 1, 1], s(4), messages=["four more"])})
        self.assertEqual([(r[0].id, [str(d) for d in r[3] if d.grave and "map" not in d.what]) for r in rows], [("a.1", []), ("a.4", [])])
        self.assertEqual(route.legs[0].text, "c1,1\ne1\ne2\nc1,2")             # (the SNES plays the same: its tape stays)

    def test_on_the_way(self):
        s = {"map": 1, "cell": [1, 1]}
        mine = [stop([1, 1, 1], s, [("text", "stay a while"), ("battle", 257, 7), ("song", 3)])]
        self.assertEqual(self.run_it(mine, [seen([1, 1, 1], s, [(7, "Win")], ["stay a while"], ["song 3"])]), [[]])
        found = self.run_it(mine, [seen([2, 1, 1], {**s, "map": 1}, [(8, "Lose")], ["go away now"], ["song 4"])])[0]
        for word in ("another room", "battles differ", "ended Lose", "never says: stay", "only the port says: go", "another song"):
            self.assertTrue(any(word in x for x in found), (word, found))

    def test_who_a_scene_shows(self):
        s = {"map": 1, "cell": [1, 1], "party": [5, 7]}
        both = lambda mine, theirs: self.run_it([{**stop([1, 1, 1], s), "cast": mine}], [{**seen([1, 1, 1], s), "cast": theirs}])[0]  # noqa: E731
        there, walks = [120, 0, [1, 1], [1, 1]], [240, 6, [1, 1], [7, 1]]
        self.assertEqual(both({"6": there}, {"7": [1.5, 1, [1, 1], [1, 1], 0]}), [])
        self.assertEqual(both({}, {"7": [0.2, 0, [1, 1], [1, 1], 0]}), [])                      # (a glimpse)
        self.assertEqual(both({}, {"5": [3.0, 2, [1, 1], [1, 1], 0]}), [])                      # (the leader, whom no list has)
        self.assertEqual(both({}, {"7": [3.0, 2, [1, 1], [1, 1], 0]}), ["character 7 takes part in the scene on one side only"])
        self.assertEqual(both({"6": walks}, {"7": [3.0, 0, [1, 1], [1, 1], 0]}), ["character 7 walks in the scene on one side only"])
        self.assertEqual(both({}, {"5": [3.0, 2, [1, 1], [1, 1], 2.0]}), ["character 5 is on the screen twice, as the leader and beside them"])

    def test_a_scene_of_the_rooms_own_people(self):
        s = {"map": 1, "cell": [1, 1], "party": [5, 7]}
        both = lambda mine, theirs: self.run_it([{**stop([1, 1, 1], s), "crowd": mine}], [{**seen([1, 1, 1], s), "crowd": theirs}])[0]  # noqa: E731
        none, few, many = ({"people": p, "leader": n} for p, n in (([0, 0], 0), ([1, 2], 3), ([5, 30], 9)))
        self.assertEqual(both(none, few), [])
        self.assertEqual(both(many, many), [])
        self.assertEqual(both(many, none), ["the scene walks the room's people about on one side only", "the scene walks the party's leader on one side only"])
        self.assertEqual(both(none, {**many, "leader": 0}), ["the scene walks the room's people about on one side only"])

    def test_what_is_said_in_a_battle(self):
        s = {"map": 1, "cell": [1, 1]}
        scene = [stop([1, 1, 1], s, [("speech", "scene", "don t attack the shell")])]
        self.assertEqual(self.run_it(scene, [seen([1, 1, 1], s, messages=["don t attack the shell"])]), [[]])
        self.assertIn("never says", self.run_it(scene, [seen([1, 1, 1], s)])[0][0])
        self.assertIn("never says", self.run_it([stop([1, 1, 1], s, [("speech", "monster", "i m hungry")])], [seen([1, 1, 1], s)])[0][0])
        # what only the port's monster got round to saying is told, not counted
        self.assertEqual(self.run_it([stop([1, 1, 1], s)], [seen([1, 1, 1], s, messages=["grr come on"])]), [[]])

    def test_what_a_monster_says_is_drawn_by_lot(self):
        s = {"gil": 1, "map": 1, "cell": [1, 1]}
        snes_side = [stop([1, 1, 1], s, [("speech", "monster", "i am your father")])]
        self.assertEqual(self.run_it(snes_side, [seen([1, 1, 1], s, messages=["grr to be or not to be"])]), [[]])

    def test_a_line_the_mod_left_alone(self):
        s = {"gil": 1, "map": 1, "cell": [1, 1]}
        snes_side = [stop([1, 1, 1], s, [("text", "old that s him then")])]
        self.assertEqual(self.run_it(snes_side, [seen([1, 1, 1], s, messages=["new what on earth"])]), [[]])
        self.assertIn("never says", self.run_it(snes_side, [seen([1, 1, 1], s)])[0][0])
        self.assertEqual(len(self.run_it(snes_side, [seen([1, 1, 1], s, messages=["the mod says it wrong"])])[0]), 2)

    def test_monsters_called_in(self):
        s = {"map": 1, "cell": [1, 1]}
        boss = [stop([1, 1, 1], s, [("battle", 5, ["boss", "late one"])])]
        fight = lambda *who: [seen([1, 1, 1], s, fights=[([*who], "Win")])]  # noqa: E731
        self.assertEqual(self.run_it(boss, fight("boss", "late one")), [[]])
        self.assertEqual(self.run_it(boss, fight("boss")), [[]])            # (it was over before the call)
        self.assertIn("battles differ", self.run_it(boss, fight("late one"))[0][0])
        self.assertIn("battles differ", self.run_it(boss, fight("boss", "somebody"))[0][0])

    def test_a_chest_says_what_was_in_it(self):
        s = {"map": 1, "cell": [1, 1]}
        self.assertEqual(self.run_it([stop([1, 1, 1], s, [("text", "received")])], [seen([1, 1, 1], s, lines=["chest +10"])]), [[]])

    def test_a_room_drawn_two_cells_wider(self):
        s = {}
        off = lambda x: any("cells off" in w for w in self.run_it([stop([1, 5, 5], s)], [seen([1, x, 5], s)])[0])  # noqa: E731
        self.assertFalse(off(7))
        self.assertTrue(off(9))

    def test_one_character_is_one_difference(self):
        was, now = {"character 0 vigor": 1, "character 0 speed": 1, "gil": 5}, {"character 0 vigor": 2, "character 0 speed": 3, "gil": 5}
        level = {"character 0 level": 1, "map": 1, "cell": [1, 1]}
        found = self.run_it([stop([1, 1, 1], {**was, **level})] * 2, [seen([1, 1, 1], {**was, **level}), seen([1, 1, 1], {**now, **level})])
        self.assertEqual(found, [[], ["character 0: speed: SNES 1, port 3; vigor: SNES 1, port 2"]])

    def test_a_flag_the_remaster_never_clears(self):
        here = {"map": 1, "cell": [1, 1]}
        on, off = ({**here, "flag kept": v, "flag x": v} for v in (True, False))
        found = self.run_it([stop([1, 1, 1], on), stop([1, 1, 1], off)], [seen([1, 1, 1], on), seen([1, 1, 1], on)])
        self.assertEqual(found, [[], ["flag x"]])
        early = self.run_it([stop([1, 1, 1], off)] * 2, [seen([1, 1, 1], off), seen([1, 1, 1], on)])       # (the SNES never had it on)
        self.assertEqual(early, [[], ["flag kept", "flag x"]])

    def test_story_flags(self):
        maps = {"004": ["ScenarioFlag1", 15, 1, 1, 1, "set-single"], "253": ["ScenarioFlag1", 15, 2, 2, 3, "set-votes"],
                "64F": ["ScenarioFlag1", 15, 1, 1, 1, "set-single"], "029": ["ScenarioFlag3", 45, 1, 1, 1, "set-order"],
                "030": ["ScenarioFlag1", 16, 3, 3, 3, "set-votes"], "031": ["TreasureFlag1", 1, 1, 1, 1, "set-single"]}
        used = {("ScenarioFlag1", 15): {"test": [1], "reset": []}, ("ScenarioFlag3", 45): {"test": [], "reset": []},
                ("ScenarioFlag1", 16): {"test": [1], "reset": [1]}}
        self.assertEqual(ff6_ids.story_flags(maps, used), ({"1:15": [4], "1:16": [0x30]}, {"1:15"}))
        self.assertEqual(ff6_ids.story_flags(maps, used, {0x30}), ({"1:15": [4]}, {"1:15"}))      # (another scene's flag elsewhere)

    def test_the_snes_answers_are_the_ports_too(self):
        self.assertEqual(port.picks({"log": [["text", 5], ["choice", 2, 0], ["choice", 3, 2]]}), [0, 2])
        self.assertEqual(port.picks(None), [])

        class Here(Ids):
            def answer(self, line, pick):
                return ["C_02"] if (line, pick) == (5, 0) else []
        self.assertEqual(port.picks({"log": [["text", 5], ["choice", 2, 0], ["choice", 3, 2]]}, Here()), ["0:C_02", 2])

    def test_what_the_port_has_no_flag_for(self):
        snes = {"at": [1, 1, 1], "log": [], "change": {"flags": {"+": [624]}}}
        pr = {"how": "done", "lines": ["stepped, nothing answers"], "errors": [], "after": {"map": 1, "cell": [1, 1]}}
        self.assertEqual(compare.happened(Ids(), "x.1", snes, pr), [])
        snes["change"]["flags"]["+"].append(625)
        self.assertEqual(len(compare.happened(Ids(), "x.1", snes, pr)), 1)

    def test_other_answers_to_choose_from(self):
        class Here(Ids):
            def options(self, line):
                return [["take", "her"], ["leave", "her"]]

            def pr_said(self, key):
                return {"A": ["leave", "her"], "B": ["take", "her"], "C": ["no"]}.get(key, [])
        snes = {"at": [1, 1, 1], "log": [["text", "5"], ["choice", 2, 0]]}
        pr = {"how": "done", "lines": ["asked A/B 1"], "errors": [], "after": {"map": 1, "cell": [1, 1]}}
        what = lambda p: [d.what for d in compare.happened(Here(), "x.1", snes, p) if "answers" in d.what]  # noqa: E731
        self.assertEqual(what(pr), [])
        self.assertEqual(what({**pr, "lines": ["asked A/C 0"]}), ["other answers to choose from"])

    def test_the_remasters_plain_yes_or_no(self):
        class Here(Ids):
            def options(self, line):
                return [["yes"], ["no"]] if line == "5" else [["fight"], ["flee"]]
        pr = {"how": "done", "lines": ["asked  0"], "errors": [], "after": {"map": 1, "cell": [1, 1]}}
        what = lambda line: [d.what for d in compare.happened(Here(), "x.1", {"at": [1, 1, 1], "log": [["text", line], ["choice", 2, 0]]}, pr) if "answers" in d.what]  # noqa: E731
        self.assertEqual(what("5"), [])
        self.assertEqual(what("6"), ["other answers to choose from"])

    def test_a_wait_ends_where_the_scene_leads(self):
        class Here:
            everywhere = staticmethod(lambda step, m, x, y: {40: (x, y + 1)})
        stop = Route("leg a A\nwait").legs[0].stops[0]
        self.assertEqual(port.elsewhere(stop, {"from": [7, 1, 1], "at": [0, 5, 6], "log": []}, Here(), "wait"), ["in=40:5,7"])
        self.assertEqual(port.elsewhere(stop, {"from": [7, 1, 1], "at": [7, 5, 6], "log": []}, Here(), "wait"), [])

    def test_the_doors_inside_a_room_of_the_snes(self):
        class Here:
            inside = staticmethod(lambda m: [(40, 9, 4, 41)] if m == 7 else [])
        self.assertEqual(port.between({"from": [7, 1, 1]}, Here(), ["in=41:2,2"]), ["door=40:9,4:41"])
        self.assertEqual(port.between({"from": [7, 1, 1]}, Here(), ["in=40:2,2"]), [])

    def test_a_party_that_got_lost_is_told_once(self):
        s = {"map": 1, "cell": [1, 1]}
        went, lost = {**stop([2, 1, 1], s), "from": [1, 0, 0]}, {**stop([2, 2, 2], s, [("battle", 257, 7)]), "from": [2, 1, 1]}
        found = self.run_it([went, lost], [seen([1, 1, 1], s), seen([1, 2, 2], s)])
        self.assertEqual((found[0][0], found[1]), ("the party ends in another room", []))

    def test_accepted_with_a_reason(self):
        s = {"map": 1, "cell": [1, 1]}
        mine, theirs = [stop([1, 1, 1], s, [("battle", 257, 7)])], [seen([1, 1, 1], s, [(8, "Win")])]
        self.assertEqual(len(self.run_it(mine, theirs)[0]), 1)
        self.assertEqual(self.run_it(mine, theirs, [{"stop": "a.1", "what": "battles differ", "why": "one row for both"}]), [[]])


class Port(unittest.TestCase):
    def test_reads_a_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "run.log")
            with open(path, "w", encoding="utf-8") as f:
                f.write("[script message] BEFORE\n[fight] case a.1\n[picture] a.1 before " + json.dumps({"gil": 1}) + "\n[script message] HELLO\n[script message] GIFT = <CT>A SWORD LIES HERE\n"
                        "[picture] a.1 after " + json.dumps({"gil": 2}) + "\n[play] play done a.1 | from 3 1,1; song 4; seconds 2.0\n")
            got = port.read(path)["a.1"]
        self.assertEqual((got["how"], got["before"], got["after"], got["messages"], got["words"]),
                         ("done", {"gil": 1}, {"gil": 2}, ["HELLO", "GIFT"], {"GIFT": "<CT>A SWORD LIES HERE"}))


class Chance(unittest.TestCase):
    def test_only_what_chance_does_not_explain(self):
        self.assertFalse(ff6_hits.apart(0.50, 128, 0.60, 100))
        self.assertTrue(ff6_hits.apart(0.50, 128, 0.90, 100))
        self.assertTrue(ff6_hits.apart(1.0, 128, 0.75, 100))
        self.assertFalse(ff6_hits.apart(1.0, 128, 0.99, 100))


    def test_a_scene_that_raises_somebody_is_no_chance(self):
        old = {"character 6 level": (10, 11)}
        self.assertTrue(compare.raised("character 6 level", old, (18, 11)))
        self.assertFalse(compare.raised("character 6 level", old, (12, 12)))    # (an average one off)
        self.assertFalse(compare.raised("character 6 exp", old, (18432, 5837)))
        self.assertTrue(compare.raised("character 9 level", old, (21, 10)))
        self.assertTrue(compare.raised("character 9 level", old, (21, 6), fought=True))     # (one fight pays no fifteen levels)
        self.assertFalse(compare.raised("character 6 level", old, (16, 12), fought=True))


class Growth(unittest.TestCase):
    def test_what_a_level_is_worth(self):
        g = ff6_growth.Growth.__new__(ff6_growth.Growth)
        g.people = {0: type("Someone", (), {"hp": 60, "mp": 45})()}
        g.hp, g.mp, g.exp, g.top = [12, 12, 14], [1, 1, 1], [8, 16, 24], 12
        self.assertEqual(g.at(0, 4), {"max HP": 98, "max MP": 48, "experience": 384})
        self.assertEqual(g.levels, [5, 10])                          # (the rows end at 12)
        row = {"level": 4, "max_hp": 98, "max_mp": 50, "exp": 384}
        self.assertEqual(ff6_growth.differences(g, {(0, 4): row}), [(0, 4, "max MP", 48, 50)])
        self.assertEqual(ff6_growth.differences(g, {(0, 3): row}), [])


class Hits(unittest.TestCase):
    def test_a_battle_both_games_have(self):
        import idmap as M
        record = bytearray(32)
        record[8] = 100
        game = type("Game", (), {"_record": lambda self, m: bytes(record), "_monsters_of": lambda self, f: {5: [7, 7], 9: [7, 8]}.get(f, [])})()
        self.assertEqual(ff6_hits.monsters(game, {40: [M.monster(7), M.monster(8)], 41: [M.monster(7)] * 3}), [(7, 5, 41)])
        self.assertEqual(ff6_hits.monsters(game, {40: [M.monster(8)]}), [])


class Awaited(unittest.TestCase):
    def test_the_skill_a_monster_stands_waiting_for(self):
        from duet import ff6
        g = ff6.Ff6.__new__(ff6.Ff6)
        g.rom = bytearray(ff6.Ff6.AI) + bytes.fromhex("fc 02 5d 5d f7 09 f3 01 00 f5 0b 04 ff fc 01 06 06 ff".replace(" ", ""))
        g.snes = type("Snes", (), {"rd16": lambda self, a: 0})()
        self.assertEqual(g.awaited(4), [(0x0A, 0x5D), (6, 0xFF)])   # (an FF among operands ends nothing)
        g.rom[ff6.Ff6.AI] = 0xFF
        self.assertEqual(g.awaited(4), [])


class Batch(unittest.TestCase):
    def test_the_skill_goes_to_the_port_too(self):
        class Here(Ids):
            def door(self, *a, **k):
                return None

            def place(self, m, x, y):
                return m, x, y

            step = place

            def everywhere(self, *a, **k):
                return {}

            def skill(self, command, attack):
                return f"{command + 5}:{attack}"

            def home(self, m, k):
                return 9, 8
        rec = {"from": [7, 1, 1], "at": [7, 1, 1], "log": [["person", 9, 9], ["skill", 10, 93]]}
        route, bad = port.translated(Route("leg a A\nc3,4\ne0"), {"a": {"stops": {"a.1": {**rec, "log": []}, "a.2": rec}}}, Here())
        self.assertEqual(bad, [])
        steps = [s for r in port.batch("x", route, "ff6", "m", None, None, None, 1)["runs"][0]["requests"] for s in r["steps"]]
        self.assertEqual(steps[steps.index("fights case a.2") + 1], "fights skill 15:93")
        self.assertEqual(sum(s.startswith("fights skill") for s in steps), 1)
        self.assertTrue(any("play a.2 n9,8" in s for s in steps))      # (a step off his place in the room: that place)

    def test_who_strolls_is_looked_for_at_home(self):
        def stop(at, walks):
            ids = types.SimpleNamespace(home=lambda m, k: (9, 8), strolls=lambda m, k: walks)
            return port.person({"from": [7, 1, 1], "log": [["person", *at]]}, types.SimpleNamespace(target="e0"), ids)
        far = types.SimpleNamespace(home=lambda m, k: (9, 8), place=lambda m, x, y: (70, x + 1, y))
        self.assertEqual([port.lives(types.SimpleNamespace(target="e0"), {"from": [7, 1, 1], "log": [["person", *at]]}, far) for at in ((9, 40), (9, 9))],
                         [["home=10,8"], []])
        self.assertEqual([stop((14, 9), False), stop((14, 9), True), stop((9, 40), False)], ["14,9", "9,8", "9,40"])

    def test_a_battle_the_story_wants_lost(self):
        rec = {"from": [7, 1, 1], "at": [7, 1, 1], "log": []}
        ids = types.SimpleNamespace(door=lambda *a, **k: None, used=lambda *a: None, step=lambda m, x, y: (7, x, y), everywhere=lambda *a, **k: {}, also=lambda *a: [],
                                    place=lambda m, x, y: (7, x, y), skill=lambda *a: None)
        route, _ = port.translated(Route("leg a A\nc3,4 lose\nc3,5"), {"a": {"stops": {"a.1": rec, "a.2": rec}}}, ids)
        steps = [s for r in port.batch("x", route, "ff6", "m", None, None, None, 1)["runs"][0]["requests"] for s in r["steps"]]
        self.assertEqual(steps[steps.index("fights case a.1") + 1], "fights lose")
        self.assertEqual(steps.count("fights lose"), 1)

    def test_who_a_party_menu_took(self):
        s = Route("leg a A\ne0\ne0 party=4,5").legs[0].stops
        self.assertEqual(port.groups(s[0], {"log": [("party menu", [1, 6, 255, 255])]}), [[1, 6]])
        self.assertEqual(port.groups(s[1], {"log": [("party menu", [4, 5, 255, 255])]}), [[4, 5]])
        self.assertFalse(port.groups(s[0], {"log": []}))

    def test_the_room_a_stop_begins_in(self):
        class Here(Ids):
            names = {40: "A", 41: "B"}

            def place(self, m, x, y):
                return "B", x, y

            def everywhere(self, *a, **k):
                return {40: (1, 2), 41: (3, 4)}
        self.assertEqual(port.begins({"from": [7, 1, 1]}, Here()), ["from=41:3,4", "from=40:1,2"])
        self.assertEqual(port.begins({"from": [0, 1, 1]}, Here()), [])
        self.assertEqual(port.ends({"from": [6, 1, 1], "at": [7, 1, 1], "log": [["text", 5]]}, Here()), ["to=40/41"])
        self.assertEqual(port.ends({"from": [7, 1, 1], "at": [7, 2, 2], "log": [["text", 5]]}, Here()), [])
        self.assertEqual(port.ends({"from": [6, 1, 1], "at": [7, 1, 1], "log": []}, Here()), [])      # a door

    def test_a_scene_that_starts_a_cell_away(self):
        """The port may start a scene on a neighbour of the SNES's cell: the walk is given both."""
        class Here(Ids):
            def door(self, *a, **k):
                return None

            def place(self, m, x, y):
                return m, x, y

            step = place

            def everywhere(self, *a, **k):
                return {}

            def also(self, m, x, y, room=None):
                return [(x, y - 1)]
        rec = {"from": [7, 1, 1], "at": [7, 1, 1], "log": []}
        route, bad = port.translated(Route("leg a A\nc3,4"), {"a": {"stops": {"a.1": rec}}}, Here())
        self.assertEqual(bad, [])
        steps = [s for r in port.batch("x", route, "ff6", "m", None, None, None, 1)["runs"][0]["requests"] for s in r["steps"]]
        self.assertTrue(any("or=3,3" in s for s in steps), steps)

    def test_a_scene_that_draws_its_battle_draws_the_same(self):
        class Here(Ids):
            def door(self, *a, **k):
                return None

            def place(self, m, x, y):
                return m, x, y

            step = place

            def everywhere(self, *a, **k):
                return {}

            def parties(self):
                return {40: [1, 2], 41: [3], 90: [1, 2]}

            def pr_monsters(self, rows):
                return sorted(rows)
        rec = {"from": [7, 1, 1], "at": [7, 1, 1], "log": [["battle", 9, [1, 2]], ["battle over"], ["battle", 9, [5]], ["battle", 9, [3]]]}
        route, bad = port.translated(Route("leg a A\nc3,4"), {"a": {"stops": {"a.1": rec}}}, Here())
        steps = [s for r in port.batch("x", route, "ff6", "m", None, None, None, 1)["runs"][0]["requests"] for s in r["steps"]]
        self.assertEqual(steps[steps.index("fights case a.1") + 1], "fights next 40,90 41")

    def test_a_hunt_is_the_one_fight_that_led_somewhere(self):
        class Here(Ids):
            def door(self, *a, **k):
                return None

            def parties(self):
                return {40: [1, 2], 41: [3]}

            def pr_monsters(self, rows):
                return sorted(rows)

            def everywhere(self, *a, **k):
                return {}

            def item(self, i):
                return 100 + i
        rec = {"from": [1, 1, 1], "at": [7, 1, 1], "log": [["battle", 9, [1, 2]], ["battle over"], ["battle", 9, [3]]]}
        play = lambda line: [s for r in port.batch("x", port.translated(Route("leg a A\n" + line), {"a": {"stops": {"a.1": rec}}}, Here())[0], "ff6", "m",  # noqa: E731
                                                   None, None, None, 1)["runs"][0]["requests"] for s in r["steps"]]
        steps = play("hunt")
        self.assertLess(steps.index("encount 41"), next(k for k, s in enumerate(steps) if s.startswith("snesev play a.1 wait")))
        self.assertEqual(steps[steps.index("encount 41") - 1], "fights lose")
        self.assertNotIn("encount 40", steps)
        steps = play("free bet=5:1")
        at = next(k for k, s in enumerate(steps) if s.startswith("snesev play a.1 "))
        self.assertIn("ItemSelect", steps[at + 1])
        self.assertIn("coliseumfocus 105", steps)
        self.assertEqual(steps.count("press down"), 1)

    def test_the_port_fights_what_walked_into_the_party(self):
        class Here(Ids):
            def parties(self):
                return {40: [1, 2], 41: [3]}

            def pr_monsters(self, rows):
                return sorted(rows)
        rec = {"log": [["battle", 9, [1, 2]], ["battle over"], ["battle", 9, [5]], ["battle", 9, [3]]]}
        self.assertEqual(port.chance_fights(rec, Here()), ([40], [[5]]))      # (the last one is the story's)


class Gear(unittest.TestCase):
    def test_a_guest_who_left_has_no_gear(self):
        ids = ff6_ids.Ids.__new__(ff6_ids.Ids)
        ids.gear, ids.flags = {5}, []
        who = lambda: {"gear": [[1, 5]]}  # noqa: E731
        state = {"gil": 0, "party": [1], "chests": [], "items": [[5, 3]], "flags": [], "characters": {"1": who(), "31": who()}}
        self.assertEqual(ids.pr_facts(state)["item 5"], 2)
        self.assertEqual(ids.pr_facts({**state, "party": [1, 31]})["item 5"], 1)


class Steps(unittest.TestCase):
    def test_a_trigger_one_cell_on(self):
        ids = ff6_ids.Ids.__new__(ff6_ids.Ids)
        ids.rom = b""
        ids.place = lambda m, x, y, room=None: ("Room", x, y)
        ids.stepped_on = lambda room: [((6, 16), 172), ((20, 24), 5), ((9, 9), 6), ((9, 11), 7)]
        tiles = ff6_ids.SM.event_tiles
        ff6_ids.SM.event_tiles = lambda rom, m: [{"x": x, "y": y} for x, y in ((6, 15), (20, 24), (20, 23), (9, 10), (6, 13))]
        try:
            self.assertEqual(ids.step(1, 6, 15), ("Room", 6, 16))
            self.assertEqual(ids.step(1, 20, 23), ("Room", 20, 23))     # (that one is another event's)
            self.assertEqual(ids.step(1, 9, 10), ("Room", 9, 10))       # (two: no telling)
            self.assertEqual(ids.step(1, 6, 14), ("Room", 6, 14))       # (no event there)
        finally:
            ff6_ids.SM.event_tiles = tiles


    def test_a_ladder_the_action_key_uses(self):
        ids = ff6_ids.Ids.__new__(ff6_ids.Ids)
        ids.rom = b""
        ids.place = lambda m, x, y, room=None: ("Room", x, y)
        ids.stepped_on = lambda room, kind=2: [((19, 24), 1)] if kind == 2 else [((19, 26), 408), ((11, 45), 410), ((5, 5), 1), ((5, 7), 2)]
        tiles = ff6_ids.SM.event_tiles
        ff6_ids.SM.event_tiles = lambda rom, m: [{"x": x, "y": y} for x, y in ((19, 24), (19, 25), (11, 45), (5, 6))]
        try:
            self.assertEqual(ids.used(1, 19, 25), ("Room", 19, 26))
            self.assertEqual(ids.used(1, 11, 45), ("Room", 11, 45))
            self.assertIsNone(ids.used(1, 19, 24))          # (a step there too)
            self.assertIsNone(ids.used(1, 5, 6))            # (two: no telling)
            self.assertIsNone(ids.used(1, 5, 5))            # (no event there)
        finally:
            ff6_ids.SM.event_tiles = tiles

    def test_a_door_on_another_exits_cell_is_not_this_exits(self):
        ids = ff6_ids.Ids.__new__(ff6_ids.Ids)
        ids.rom, ids.names = b"", {9: "There"}
        ids.place = lambda m, x, y, room=None: ("Room", x, y)
        ids.edge = lambda m, tiles, near, room=None: ("Room", *tiles[0])
        exits = [{"tiles": [(10, 2)], "dest": 90}, {"tiles": [(4, 4)], "dest": 90}]
        with mock.patch.multiple(ff6_ids.SM, exits=lambda rom, m: exits, pr_maps=lambda m: [types.SimpleNamespace(pr="There")],
                                 pr_map_dirs=lambda: {"Room": "."}, pr_links=lambda folder: ([(4, 4, 9)], [])):
            self.assertEqual(ids.door(68, 10, 2), ("Room", 10, 2))      # (a ride there, no door of the remaster's)
            self.assertEqual(ids.door(68, 4, 4), ("Room", 4, 4))

    def test_a_wide_exit_with_a_trigger_on_one_cell(self):
        ids = ff6_ids.Ids.__new__(ff6_ids.Ids)
        ids.place = lambda m, x, y, room=None: ("Room", x, y)
        ids.stepped_on = lambda room, kind=2: [((12, 30), 7), ((40, 40), 8)]
        exit = [(x, 30) for x in range(10, 15)]
        self.assertEqual(ids.edge(1, exit, (10, 28)), ("Room", 12, 30))
        self.assertIsNone(ids.edge(1, [(x, 5) for x in range(10, 15)], (10, 7)))

    def test_which_of_those_who_walk_about(self):
        ids = ff6_ids.Ids.__new__(ff6_ids.Ids)
        ids.flags = {"1:7": [0x30], "1:8": [0x31, 0x32]}
        ids.place = lambda m, x, y, room=None: ("Room", x, y)
        sets = lambda n: {"Mnemonics": [{"mnemonic": "SetFlag", "operands": {"iValues": [n, 0], "sValues": ["ScenarioFlag1"]}}]}  # noqa: E731
        people = [{"properties": [{"name": "script_id", "value": s}, {"name": "object_type", "value": 1}]} for s in (11, 12)]
        dirs, name = ff6_ids.SM.pr_map_dirs, ff6_ids.port_chests.script_name
        with tempfile.TemporaryDirectory() as d:
            for file, data in (("ev_e_0001", {"layers": [{"objects": people}]}), ("sc_a", sets(7)), ("sc_b", sets(8))):
                with open(os.path.join(d, file + ".json"), "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=1)
            ff6_ids.SM.pr_map_dirs, ff6_ids.port_chests.script_name = lambda: {"Room": d}, {11: "sc_a", 12: "sc_b"}.get
            try:
                with mock.patch.object(ff6_ids.SM, "pr_maps", lambda m: [types.SimpleNamespace(pr="Room")]):
                    self.assertEqual(ids.doers([1, 5, 5], [0x30]), [11])
                    self.assertEqual(ids.doers([1, 5, 5], [0x31]), [])      # (a flag that stands for two bits tells nothing)
            finally:
                ff6_ids.SM.pr_map_dirs, ff6_ids.port_chests.script_name = dirs, name

    def test_nobody_with_a_name(self):
        self.assertEqual(ff6_ids.Ids.named([" 372", "(Event) Kid", "Guard"]), ["Guard"])

    def test_a_crate_to_jump_on(self):
        ids = ff6_ids.Ids.__new__(ff6_ids.Ids)
        ids.rom = bytes.fromhex("C1F001B201B35E00" "C1B001B481B35E00")
        ids.place = lambda m, x, y, room=None: ("Room", x, y)
        ids.stepped_on = lambda room: [((43, 38), 402), ((9, 9), 6)]
        tiles = ff6_ids.SM.event_tiles
        ff6_ids.SM.event_tiles = lambda rom, m: [{"x": 43, "y": 38, "event": 0}, {"x": 9, "y": 9, "event": 8}]
        try:
            self.assertEqual(ids.faced(1, 43, 39), ("Room", 43, 38))
            ids.stepped_on = lambda room: [((43, 39), 402), ((9, 9), 6)]
            self.assertEqual(ids.faced(1, 43, 39), ("Room", 43, 39))
            self.assertIsNone(ids.faced(1, 44, 38))         # (it asks for another way to look)
            self.assertIsNone(ids.faced(1, 9, 8))           # (that one wants the key itself)
        finally:
            ff6_ids.SM.event_tiles = tiles


class Page(unittest.TestCase):
    def test_a_stop_with_a_picture_missing(self):
        leg = Route(ROUTE).legs[0]
        with tempfile.TemporaryDirectory() as d:
            shot = os.path.join(d, "one.1.png")
            open(shot, "wb").close()
            path = os.path.join(d, "report.html")
            page.write(path, "a <b>", "two", [(leg.stops[0], None, None, []), (leg.stops[1], None, None, [compare.Difference("one.2", "gil", 1, 2)])],
                       lambda s: shot if s.n == 1 else None, lambda s: None)
            with open(path, encoding="utf-8") as f:
                said = f.read()
        self.assertIn('src="one.1.png"', said)
        self.assertIn("gil: SNES 1, port 2", said)
        self.assertEqual(said.count('class="ok"'), 1)
        self.assertIn("a &lt;b&gt;", said)


if __name__ == "__main__":
    unittest.main()
