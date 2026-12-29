"""The story runner (tools/audit/story.py): a route read, its batch, the verdict on what the game wrote down.

    python -m unittest tests.test_story_run -v
"""
import os
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
from audit import story  # noqa: E402

ROUTE = """
# a comment
seed 7
def shard
do press menu
free -> 656, loose
leg one The first
ride
fly10,20          # there
c5,6 side=below -> 203, fight, key Bell
use shard
leg two
e4/5 answer 0 1 -> item 12 1
"""
PORT = types.SimpleNamespace(table=lambda name: {})
NAMES = {"key Bell": "bit +1BF"}


def log(*lines):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "run.log")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        return story.read_log(path)


class StoryRun(unittest.TestCase):
    def test_scripted_end_requires_the_exact_complete_battles(self):
        def verdict(want, fights, count=2):
            stop = story.Route("leg test\nfree -> " + want).legs[0].stops[0]
            seen = {"lines": ["battle"] * count, "how": "done", "fights": fights, "errors": []}
            return story.judge(PORT, stop, seen, {})[0]

        first = dict(party=12, end="Win", over=True, unseen={}, outside={})
        last = dict(first, party=15, end="Forced")
        want = "fight 12=Win 15=Forced"
        self.assertEqual(verdict(want, [first, last]), [])
        self.assertTrue(verdict("fight", [first, last]))
        self.assertTrue(verdict(want, [first, last], 1))
        self.assertTrue(verdict(want, [last, first]))
        self.assertTrue(verdict(want, [first, dict(last, over=False)]))
        self.assertTrue(verdict(want, [first, dict(last, party=16)]))
        self.assertTrue(verdict(want, [first, dict(last, end="Win")]))
        for bad in ("fight, fight 15=Forced", "fight Forced", "fight 15=anything"):
            with self.assertRaises(ValueError):
                story.Route("leg test\nfree -> " + bad)

    def test_package_gets_saves_from_the_lane_that_ran_it(self):
        from pathlib import Path
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            saves = Path(d) / "saves"
            saves.mkdir()
            (saves / "slot").write_text("before")
            def fetch(workshop, machine, game, rel, dest):
                self.assertEqual(machine, "laptop+second")
                self.assertTrue(rel.startswith("BepInEx/test-sandbox/story-"))
                os.mkdir(dest)
                (Path(dest) / "slot").write_text("after")
                return True

            doc = {"name": "route", "runs": [{"name": "route", "game": "ff4"}]}
            logs = ["20261229-111111_route@laptop+second.log"]
            with patch.object(story.walker, "run_batch", return_value=(logs, "")) as run, \
                    patch.object(story.walker, "fetch", side_effect=fetch):
                story.play(doc, d, d, "laptop+first", str(saves), {}, zip_path="build.zip")
            self.assertEqual(run.call_args.kwargs["zip_path"], os.path.abspath("build.zip"))
            self.assertEqual((saves / "slot").read_text(), "after")

    def test_returning_saves(self):
        from pathlib import Path
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            back, saves = Path(d) / "back", Path(d) / "saves"
            back.mkdir()
            saves.mkdir()
            (saves / "old").touch()
            with self.assertRaises(ValueError):
                story.replace_saves(back, saves)
            (back / "new").touch()
            rename = os.rename

            def busy(src, dst):
                if src == back:
                    raise PermissionError("busy")
                rename(src, dst)

            with patch.object(os, "rename", busy), self.assertRaises(PermissionError):
                story.replace_saves(back, saves)
            self.assertTrue((saves / "old").exists())
            self.assertTrue((back / "new").exists())
            story.replace_saves(back, saves)
            self.assertEqual(os.listdir(saves), ["new"])

    def test_a_route_is_read(self):
        r = story.Route(ROUTE)
        self.assertEqual(r.settings, {"seed": "7"})
        self.assertEqual([x.id for x in r.legs], ["one", "two"])
        one, two = r.legs
        self.assertEqual([s.id for s in one.stops], ["one.1", "one.2", "one.3", "one.4"])
        self.assertIsNone(one.stops[0].wants)
        self.assertEqual(one.stops[2].wants, ["203", "fight", "key Bell"])
        self.assertEqual(one.stops[2].options, ["side=below"])
        self.assertEqual(one.steps[3], "press menu")
        self.assertEqual(two.stops[0].answers, [0, 1])
        self.assertEqual(two.stops[0].wants, ["item 12 1"])

    def test_follow_reaches_the_game_only_for_a_roaming_entity(self):
        route = story.Route("leg forest\ne4 follow secs=12 -> 1, riding 6")
        steps = story.steps_of(route.legs[0].stops[0])
        self.assertIn("snesev play forest.1 e4 follow secs=12", steps)
        for target in ("c1,2 follow", "ride follow", "e4 follow stand=4,2"):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, "follow"):
                story.Route("leg forest\n" + target)

    def test_a_wrong_line_is_said(self):
        for text in ("leg a\nx5,6", "leg a\nc5,6 fast", "leg a\nleg a", "leg a\nuse none"):
            with self.assertRaises(ValueError):
                story.Route(text)

    def test_the_batch_goes_on_from_the_runs_own_save(self):
        r = story.Route(ROUTE)
        whole = story.batch("s", r, ["newgame"], ["load SLOT title"], ["fixture heal"], "C:/shots", {"run": {"game": "ff5"}})
        first, one, two = whole["runs"][0]["requests"]
        self.assertEqual(first["steps"][0], "newgame")
        self.assertEqual(first["steps"][-1], "fixture heal")
        self.assertEqual(one["steps"][-2:], ["shot C:/shots/one.png 1280", "save 1"])
        self.assertEqual(two["steps"][-1], "save 2")
        self.assertIn(r"until play done one\.3\b(?=.*; battle;).*; at 203 \d 2 check snesev play status every 0.5", one["steps"])   # a failed stop ends it, and the wrong room
        self.assertIn("snesev answer 0 1", two["steps"])
        self.assertEqual(two["steps"][-4], "snesev answer")
        later = story.batch("s", r, ["newgame"], ["load SLOT title"], ["fixture heal"], "C:/shots", {}, first="two")["runs"][0]["requests"]
        self.assertEqual(later[0]["steps"][0], "load 1 title")
        self.assertNotIn("fixture heal", later[0]["steps"])
        self.assertEqual(len(later), 2)

    def test_legs_tried_by_themselves_start_from_the_saves_they_name(self):
        r = story.Route(ROUTE)
        one, two = story.tries("s", r, ["two@one", "one@two"], ["load SLOT title"], ["reset", "load SLOT title"], "C:/shots", {})["runs"][0]["requests"]
        self.assertEqual(one["steps"][:2], ["load 1 title", story.OWN[0]])
        self.assertEqual(two["steps"][:3], ["reset", "load 2 title", "fights case one.1"])
        self.assertFalse([s for q in (one, two) for s in q["steps"] if s.startswith("save")])

    def test_a_stop_is_judged_by_what_it_was_to_do(self):
        r = story.Route(ROUTE)
        seen = log("[Info :x] [play] play done one.3 | from 202 5,7; way 3; bit +1BF; battle; song 12; at 204 5,6; seconds 9.1",
                   "[Error  : Unity] NullReferenceException", "[Info :x] [play] play failed two.1 | absent e4/5; from 204 5,6")
        bad, look = story.judge(PORT, r.legs[0].stops[2], seen["one.3"], NAMES)
        self.assertEqual(bad, ["the party is on PR map 204, not 203", "its battle never came to its end"])
        self.assertFalse(look)
        self.assertEqual(story.judge(PORT, r.legs[1].stops[0], seen["two.1"], NAMES)[0], ["absent e4/5"])

    def test_what_nobody_asked_for_is_a_fault(self):
        r = story.Route("leg a\nc1,1 -> 5\nc2,2")
        seen = log("[play] play done a.1 | from 4 1,2; way none; party -3; screen faded out; player hidden; song 0; at 5 1,1; seconds 1",
                   "[play] play done a.2 | from 5 1,1; way 2; battle; song 3; at 5 2,2; seconds 1")
        bad, look = story.judge(PORT, r.legs[0].stops[0], seen["a.1"], {})
        self.assertEqual(bad, ["the party changed: party -3", "screen faded out", "player hidden"])
        self.assertEqual(look, ["no song plays", "no way on foot to where it starts (from 4 1,2)"])
        self.assertEqual(story.judge(PORT, r.legs[0].stops[1], seen["a.2"], {})[0][0], "1 battle(s) nobody asked for")


if __name__ == "__main__":
    unittest.main()
