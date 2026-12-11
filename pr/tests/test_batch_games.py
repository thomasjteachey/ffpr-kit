"""tools/test_batch.py: a run follows its own game. A "kit" run on FF V reads FF V's BepInEx log (pass/fail matches,
the report's log), checks FF V's BepInEx locks, Magicite folder and save folder; any Pixel Remaster's process blocks a
launch. Offline: a fake FF V install and save folder, a fake process list, no launch."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import test_batch  # noqa: E402
from prkit import games  # noqa: E402


class RunGame(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ff5 = os.path.join(self.tmp.name, "FINAL FANTASY V PR")
        os.makedirs(os.path.join(self.ff5, "BepInEx"))
        self.ff5_log = os.path.join(self.ff5, "BepInEx", "LogOutput.log")
        with open(self.ff5_log, "w", encoding="utf-8") as f:
            f.write("[Info   :   PrKit] ff5 line\n")
        self.ff5_saves = os.path.join(self.tmp.name, "saves5")
        os.makedirs(self.ff5_saves)
        with open(os.path.join(self.ff5_saves, "slot1.dat"), "w") as f:
            f.write("save")
        env = mock.patch.dict(os.environ, {"PRKIT_FF5_DIR": self.ff5, "PRKIT_FF5_SAVES": self.ff5_saves,
                                           "PRKIT_FF4_DIR": os.path.join(self.tmp.name, "none")})
        env.start()
        self.addCleanup(env.stop)
        games.forget()
        self.addCleanup(games.forget)

    def same(self, a, b):
        self.assertEqual(os.path.normcase(a), os.path.normcase(b))

    def test_run_game(self):
        self.assertEqual("ff5", test_batch.run_game({"kind": "kit", "game": "ff5"}))
        self.assertEqual("ff5", test_batch.run_game({"kind": "kit", "game": "FFV"}))
        self.assertEqual("ff6", test_batch.run_game({"kind": "kit"}))
        self.assertEqual("ff6", test_batch.run_game({"kind": "harness", "game": "ff5"}))   # (FF VI-only kinds)

    def test_kit_run_log(self):
        self.same(self.ff5_log, test_batch.game_log({"kind": "kit", "game": "ff5"}))
        self.assertEqual(test_batch.LOG, test_batch.game_log({"kind": "kit", "game": "ff6"}))
        self.assertEqual(test_batch.LOG, test_batch.game_log({"kind": "harness", "game": "ff5"}))

    def test_game_folders(self):
        self.same(self.ff5, test_batch.game_dir("ff5"))
        self.same(os.path.join(self.ff5, "BepInEx"), test_batch.game_bepinex("ff5"))
        self.assertEqual(test_batch.GAME, test_batch.game_dir("ff6"))
        self.assertEqual("FINAL FANTASY VI.exe", test_batch.game_exe("ff6"))
        self.assertEqual("FINAL FANTASY IV.exe", test_batch.game_exe("ff4"))   # (not installed: its title)
        self.same(self.ff5_saves, test_batch._saves_dir("ff5"))
        self.assertEqual(["slot1.dat"], list(test_batch.save_digest("ff5")))

    def test_probe_lock_is_the_games(self):
        self.assertFalse(test_batch.probe_lock_held("ff5"))
        with open(os.path.join(self.ff5, "BepInEx", "probe_run.lock"), "w") as f:
            f.write(str(os.getpid()))
        self.assertTrue(test_batch.probe_lock_held("ff5"))

    def test_processes(self):
        listing = '"explorer.exe","100","Console","1","1 K"\n"FINAL FANTASY V.exe","200","Console","1","1 K"\n'
        with mock.patch.object(test_batch.subprocess, "run", return_value=mock.Mock(stdout=listing)):
            self.assertEqual([200], test_batch.game_pids())
            self.assertEqual([200], test_batch.game_pids("ff5"))
            self.assertEqual([], test_batch.game_pids("ff6"))
            with mock.patch.object(test_batch, "tasks", return_value=[]):
                self.assertEqual("FINAL FANTASY V.exe is running", test_batch.blocked())   # any PR blocks a launch

    def test_launch_follows_the_run_then_restores(self):
        seen = {}

        def fake_run(run, stamp, opts=None):
            seen["log"], seen["size"] = test_batch.read_log(0), test_batch.log_size()
            seen["lines"] = test_batch.read_log_lines(0)[0]
            seen["game"], seen["saves"] = test_batch.RUN_GAME, list(test_batch.save_digest())
            seen["bep"] = test_batch.game_bepinex()
            return {"run": run["name"]}

        with mock.patch.object(test_batch, "launch_run", fake_run):
            test_batch.launch({"name": "ff5", "kind": "kit", "game": "ff5"}, "stamp")
        self.assertIn("ff5 line", seen["log"])
        self.assertEqual(["[Info   :   PrKit] ff5 line"], seen["lines"])
        self.assertEqual(os.path.getsize(self.ff5_log), seen["size"])
        self.assertEqual(("ff5", ["slot1.dat"]), (seen["game"], seen["saves"]))
        self.same(os.path.join(self.ff5, "BepInEx"), seen["bep"])
        self.assertEqual((test_batch.LOG, "ff6"), (test_batch.RUN_LOG, test_batch.RUN_GAME))

    def test_game_not_installed_skips(self):
        with mock.patch.object(test_batch, "launch_run", side_effect=AssertionError("launched")):
            for game in ("ff4", "ff99"):
                r = test_batch.launch({"name": game, "kind": "kit", "game": game}, "stamp")
                self.assertIn(f"no game '{game}' here", r["skipped"])
        self.assertEqual((test_batch.LOG, "ff6"), (test_batch.RUN_LOG, test_batch.RUN_GAME))


if __name__ == "__main__":
    unittest.main()
