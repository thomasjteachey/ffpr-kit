"""Exercise the paired replay without ROMs, saves, or a running game."""

from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tools"))
import event_replay as replay


def example():
    return json.loads((HERE / "fixtures/event_replay/narshe-first-guards.json").read_text(encoding="utf-8"))


PR_REPLIES = """
[03:15:01] > state
frame 20; scene field; map 999; field state Player
[03:15:02] > ping event-replay/start
pong
[03:15:02] > state
frame 30; scene field; map 3; script sc_map_20010; field state Player
[03:15:02] > eventstate ScenarioFlag1:1
party 1 31 32; gil 3000; ScenarioFlag1:1 0
[03:15:03] > ping event-replay/encounter
pong
[03:15:03] > units
p0 Terra HP 50/50 MP 10 [] | e0 monster 1 HP 35/35 MP 0 [] | e1 monster 1 HP 35/35 MP 0 []
[03:15:04] > ping event-replay/return
pong
[03:15:04] > state
frame 90; scene field; map 3; field state Player
[03:15:04] > eventstate ScenarioFlag1:1
party 1 31 32; gil 3096; ScenarioFlag1:1 1
"""


def pr_result(case, transcript=PR_REPLIES):
    result = {"observations": {}, "errors": []}
    replay.read_pr(case, "win", transcript, result)
    return result


class PairedReplay(unittest.TestCase):
    def test_normalization_and_mismatch_show_both_observed_values(self):
        case = example()
        replay.validate(case)
        pr = pr_result(case)
        self.assertEqual(pr["errors"], [])
        snes = deepcopy(pr)
        self.assertEqual(replay.compare(case, "win", snes, pr)["status"], "PASS")

        pr = pr_result(case, PR_REPLIES.replace("gil 3096; ScenarioFlag1:1 1", "gil 3075; ScenarioFlag1:1 0"))
        report = replay.compare(case, "win", snes, pr)
        self.assertEqual(report["status"], "MISMATCH")
        output = StringIO()
        with redirect_stdout(output):
            replay.show(report)
        self.assertIn("return/rewards.gil: SNES 96, PR 75, expected 96", output.getvalue())
        self.assertIn("return/flags.first_guards_defeated: SNES True, PR False, expected True", output.getvalue())

    def test_matching_sides_still_fail_when_starting_story_is_wrong(self):
        case = example()
        pr = pr_result(case)
        pr["observations"]["start"]["flags.first_guards_defeated"] = True
        rows = replay.compare(case, "win", pr, pr)["checks"]
        self.assertIn({"checkpoint": "start", "observation": "flags.first_guards_defeated", "snes": True,
                       "pr": True, "expected": False, "status": "MISMATCH"}, rows)

    def test_missing_checkpoint_does_not_use_reply_from_another_phase(self):
        case = example()
        cut = PR_REPLIES.index("[03:15:04] > ping")
        pr = pr_result(case, PR_REPLIES[:cut])
        self.assertIn("return/arrival: reply to 'state' is missing", pr["errors"])
        self.assertEqual(replay.compare(case, "win", pr_result(case), pr)["status"], "ERROR")

    def test_alternate_choice_loss_retry_and_reload_keep_their_step_order(self):
        case = example()
        case["paths"]["decline"] = [{"id": "declined", "snes": [{"press": ["down"], "frames": 2}],
                                     "pr": ["answer 1", "script scene"], "check": {"field_control": {}}}]
        case["paths"]["accept-loss-retry-reload"] = [
            {"id": "loss", "snes": [{"frames": 1800}],
             "pr": ["answer 0", "script scene", "until end judgment Lose 90"], "check": {"field_control": {}}},
            {"id": "retry", "snes": [{"press": ["a"], "frames": 5}],
             "pr": ["press action", "until scene battle 45"], "check": {"battle": {}}},
            {"id": "reload", "snes": [{"load": True}],
             "pr": ["totitle", "load 2", "freefield 60"], "check": {"arrival": {}}},
        ]
        replay.validate(case)
        branch = "accept-loss-retry-reload"
        steps = replay.pr_steps(case, branch, Path("out"))
        self.assertLess(steps.index("answer 0"), steps.index("ping event-replay/loss"))
        self.assertLess(steps.index("ping event-replay/loss"), steps.index("ping event-replay/retry"))
        self.assertLess(steps.index("ping event-replay/retry"), steps.index("load 2"))
        self.assertLess(steps.index("load 2"), steps.index("ping event-replay/reload"))
        self.assertNotIn("answer 1", steps)
        self.assertIn("answer 1", replay.pr_steps(case, "decline", Path("out")))
        self.assertEqual([p["id"] for p in replay.phases(case, branch)], ["start", "loss", "retry", "reload"])

    def test_alternate_paths_can_reuse_game_copy_with_fresh_saves(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ):
            root = Path(tmp)
            game = root / "game"
            (game / "BepInEx").mkdir(parents=True)
            (game / "FINAL FANTASY VI.exe").touch()
            fixture = root / "fixture"
            fixture.mkdir()
            (fixture / "slot2").write_text("story fixture", encoding="utf-8")
            args = SimpleNamespace(pr_game=game, pr_saves=fixture, pr_port=47811)
            runner = SimpleNamespace(GAME=str(root / "live-game"), _saves_dir=lambda: root / "live-saves",
                                     PY=sys.executable, LOGS=str(root / "logs"))
            for branch in ("accept", "decline"):
                out = root / branch
                out.mkdir()
                _, saves = replay.configure_runner(runner, args, out)
                self.assertEqual((saves / "slot2").read_text(encoding="utf-8"), "story fixture")
                (saves / "slot2").write_text(branch, encoding="utf-8")
            self.assertEqual((fixture / "slot2").read_text(encoding="utf-8"), "story fixture")

    def test_cli_writes_verdict_and_returns_nonzero_for_mismatch(self):
        case = example()
        pr = pr_result(case)
        snes = deepcopy(pr)
        snes["observations"]["return"]["rewards.gil"] = 3120
        fixture = HERE / "fixtures/event_replay/narshe-first-guards.json"
        with TemporaryDirectory() as tmp, patch.object(replay, "run_snes", return_value=snes), \
                patch.object(replay, "run_pr", return_value=pr), redirect_stdout(StringIO()):
            out = Path(tmp) / "result"
            self.assertEqual(replay.main([str(fixture), "--path", "win", "--snes-rom", str(fixture),
                                          "--snes-state", str(fixture), "--pr-game", tmp, "--out", str(out)]), 1)
            report = json.loads((out / "win/report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "MISMATCH")


class FakeSnes:
    def __init__(self):
        self.ram = bytearray(0x20000)
        self.inputs = []
        self.held = ()
        self.state = None

    def rd(self, address):
        return self.ram[address]

    def press(self, *buttons):
        self.held = buttons

    def release(self):
        self.held = ()

    def run(self, frames=1):
        self.inputs.extend([self.held] * frames)
        self.ram[0xE5] = len(self.inputs)

    def load_state(self, path):
        self.state = path


class SnesReplay(unittest.TestCase):
    def test_wram_and_ff6_observations(self):
        snes = FakeSnes()
        snes.ram[0x1860:0x1863] = bytes([0xB8, 0x0B, 0])
        snes.ram[0x1EC0] = 2
        snes.ram[0x1850:0x1853] = bytes([9, 1, 2])
        snes.ram[0x1869:0x186B] = bytes([15, 15])
        snes.ram[0x1969:0x196B] = bytes([1, 2])
        self.assertEqual(replay.snes_value(snes, {"gil": True}), 3000)
        self.assertTrue(replay.snes_value(snes, {"flag": "0x201"}))
        self.assertEqual(replay.snes_value(snes, {"item": 15}), 3)
        self.assertEqual(replay.snes_value(snes, {"party": 1}), [1, 0])
        self.assertTrue(replay.snes_value(snes, {"ram": "0x7e1860", "size": 2, "eq": 3000}))

    def test_bounded_pulses_release_input_and_reload_uses_fixture(self):
        snes = FakeSnes()
        step = {"press": ["a"], "pulse": 3, "frames": 12, "until": {"ram": "0xe5", "eq": 5}}
        replay.snes_step(snes, None, step)
        self.assertEqual(snes.inputs, [("a",), (), (), ("a",), ()])
        self.assertEqual(snes.held, ())
        fixture = Path("chapter.state")
        replay.snes_step(snes, fixture, {"load": True})
        self.assertEqual(snes.state, fixture)
        with self.assertRaisesRegex(ValueError, "timed out after 12 frames"):
            replay.snes_step(snes, fixture, step)
        self.assertEqual(snes.held, ())


if __name__ == "__main__":
    unittest.main()
