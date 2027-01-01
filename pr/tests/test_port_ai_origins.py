"""The porters find the kit's own data tables when they run from a host repository whose pr/data lacks them (the kit
pinned as a submodule: prdata.ROOT is the host's pr/; prdata.data_file): a port made there drops the same vanilla AI
remnants and ties the same story flags."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parents[1] / "tools"
KIT_TABLE = TOOLS.parent / "data" / "pr_battle_origins_ff6.json"


@unittest.skipUnless(KIT_TABLE.exists(), "the kit's data/pr_battle_origins_ff6.json is not in this checkout")
class TestOriginsTable(unittest.TestCase):
    def origins(self, root):
        env = dict(os.environ, FF6PR_ROOT=root, PYTHONIOENCODING="utf-8")
        p = subprocess.run([sys.executable, "-c", "import port_ai; print(port_ai.ORIGINS)"], cwd=str(TOOLS), env=env,
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(p.returncode, 0, p.stderr[-800:])
        return Path(p.stdout.strip().splitlines()[-1]).resolve()

    def test_host_without_the_table_reads_the_kits(self):
        with tempfile.TemporaryDirectory() as host:
            os.makedirs(os.path.join(host, "data"))
            self.assertEqual(self.origins(host), KIT_TABLE.resolve())

    def test_host_with_its_own_table_keeps_it(self):
        with tempfile.TemporaryDirectory() as host:
            os.makedirs(os.path.join(host, "data"))
            own = Path(host, "data", "pr_battle_origins_ff6.json")
            own.write_text("{}", encoding="utf-8")
            self.assertEqual(self.origins(host), own.resolve())

    def test_story_flag_ties_from_the_kit(self):
        with tempfile.TemporaryDirectory() as host:
            env = dict(os.environ, FF6PR_ROOT=host, PYTHONIOENCODING="utf-8")
            p = subprocess.run([sys.executable, "-c", "import event_translate as T; print(len(T.maps()['flags']))"],
                               cwd=str(TOOLS), env=env, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(p.returncode, 0, p.stderr[-800:])
            self.assertGreater(int(p.stdout.strip().splitlines()[-1]), 400)


class TestEventLines(unittest.TestCase):
    """What a monster says around a battle event the PR's script plays takes the places of vanilla's lines there."""
    OPS = [{"at": 30, "key": "a", "origin": ["message", 66, 259]}, {"at": 31, "key": "b", "origin": ["message", 66, 259]},
           {"at": 40, "key": "c", "origin": ["event", [7]]}, {"at": 45, "key": "d", "origin": None},
           {"at": 60, "key": "e", "origin": ["message", 18, 259]}, {"at": 105, "key": "f", "origin": ["message", 80, 259]}]

    def put(self, mod, events, exits=None, ops=OPS):
        sys.path.insert(0, str(TOOLS))
        import port_ai
        settings = {"snes_ai_events": {259: events}, "snes_ai_entry_events": {259: exits or {}}}
        with mock.patch.object(port_ai, "profile_setting", settings.get), \
             mock.patch.object(port_ai.A, "script", lambda rom, m: (rom, [("end", ())])):
            return port_ai.event_lines([259], ops, lambda i: i // 100, mod, lambda n: [f"M{n}_{k}" for k in range(n % 10)])

    def test_before_and_after(self):
        mod = [("message", (1, 0)), ("event", (7,)), ("message", (12, 0)), ("wait", ()), ("message", (3, 0)), ("end", ())]
        self.assertEqual(self.put(mod, {7: 1}), ({30: ["M1_0"], 60: ["M12_0", "M12_1"]}, []))

    def test_an_event_only_talked_about_stays_the_plugins(self):
        self.assertEqual(self.put([("message", (1, 0)), ("event", (7,)), ("end", ())], {7: None}), ({}, []))

    def test_no_place(self):
        self.assertEqual(self.put([("event", (7,)), ("message", (12, 0)), ("end", ())], {7: 1}, ops=self.OPS[:3]), ({}, [12]))

    def test_an_event_of_the_mods_own(self):
        mod = [("message", (1, 0)), ("enemies", (6, 1, 1)), ("message", (12, 0)), ("end", ())]
        put, _ = self.put(mod, {7: 1, 0x80: 2}, {(6, 1, 1): 0x80})
        self.assertEqual(put, {105: ["M1_0", "M12_0", "M12_1"]})

if __name__ == "__main__":
    unittest.main()
