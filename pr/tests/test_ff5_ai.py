"""FF V's monster scripts for the kit's SNES AI host (tools/ff5_ai.py), and the dialect that runs them against the ROM's own
code (tools/romjudge/ai_ff5.py; docs/ff5-monster-ai.md). The ROM's part needs the English ROM and the .NET SDK.

    python -m unittest tests.test_ff5_ai -v
"""
import glob
import json
import os
import shutil
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import ff5_ai as A  # noqa: E402
import ff5snes as F5  # noqa: E402

ROM = os.path.exists(F5.vanilla_rom_path())
JUDGE = ROM and shutil.which("dotnet")


class Bytes(unittest.TestCase):
    def test_a_script_as_the_battle_copies_it(self):
        raw = bytes.fromhex("00FE 8081FE" "0100 0001 FE AAFF" "0E000000FE 24FE" "00FF" "77")
        turns, reacts = A.script(raw, 0)
        self.assertEqual([(c.hex(), a.hex()) for c, a in turns], [("00fe", "8081fe"), ("01000001fe", "aaff")])
        self.assertEqual([(c.hex(), a.hex()) for c, a in reacts], [("0e000000fe", "24fe")])
        self.assertEqual(A.conditions(bytes.fromhex("010D0004040000FE")), [b"\x01\x0d\0\x04", b"\x04\0\0\xfe"])

    def test_actions_longer_than_their_place(self):
        long, short = bytes(range(1, 71)) + b"\xfe", b"\x80\x81\xff"
        self.assertEqual(A._held([(b"\0\xfe", long), (b"\0\xfe", short)]), [(b"\0\xfe", long[:64] + short), (b"\0\xfe", short)])
        self.assertFalse(A.overrun([(bytes(16) + b"\xfe", long)]))
        self.assertTrue(A.overrun([(bytes(17) + b"\xfe", short)]))

    def test_commands(self):
        got = A.commands(bytes.fromhex("80 FDF30500 FD241225 FDF702F08081 FF"))
        self.assertEqual([k for k, _ in got], ["attack", 0xF3, "one of", 0xF7, "attack", "attack"])
        self.assertEqual(list(A.attacks(got)), [0x80, 0x24, 0x12, 0x25, 0x80, 0x81])

    def test_the_shim_shows_an_acts_lines(self):
        """Without an ExecMsg row SyncAI never waits after an act with lines: the script runs in circles, the game stands still."""
        rows = A.shim()["Mnemonics"]
        self.assertEqual([r["mnemonic"] for r in rows[1:3]], ["SyncAI", "ExecMsg"])
        self.assertEqual(rows[2]["operands"], {"iValues": [2, 0], "rValues": [3]})
        self.assertEqual(rows[rows[1]["operands"]["iValues"][0]]["mnemonic"], "Exit")
        for path in glob.glob(os.path.join(HERE, "..", "games", "ff5", "vanilla", "monster_ai", *A.AI_PATH.split("/"), "*.json")):
            with open(path, encoding="utf-8") as f:
                own = json.load(f)["Mnemonics"]
            if any(any((r.get("operands") or {}).get("sValues") or []) and r["mnemonic"].endswith(("Act", "Loop", "Ability")) for r in own):
                self.assertIn("ExecMsg", [r["mnemonic"] for r in own], os.path.basename(path))


class ScriptedEnds(unittest.TestCase):
    def test_target_changes_and_no_forced_finish(self):
        import ff5_ai_batch as batch

        requests = batch.ends("port", "host.dll")["runs"][0]["requests"][1:]
        self.assertEqual([r["id"] for r in requests], [f"ends-{p}" for p in batch.BY_SCRIPT])
        for req in requests:
            with self.subTest(fight=req["id"]):
                commands = "\n".join(req["steps"])
                self.assertNotRegex(commands, r"\b(?:unithp|enemyhp|finishfight|endfight|killall)\b")
                self.assertIn("battle phase Win", commands)
                self.assertIn("until scene field", commands)
                if req["id"] in ("ends-448", "ends-502"):
                    self.assertIn("autobattle off", req["steps"])
                    self.assertIn("press left", commands)
                else:
                    self.assertIn("repeat snesai auto", commands)
                if req["id"] == "ends-502":
                    self.assertRegex(commands, r"until monster 386 [^\n]+\nautobattle off\nuntil monster 477 [^\n]+\nsnesai auto\nuntil .*Win")


@unittest.skipUnless(ROM, "needs the English ROM")
class ThePlainGame(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import ff5_idmap as M5
        cls.game = F5.Game.load()
        cls.pkg, cls.kept, cls.lost = A.package(cls.game, cls.game, M5.load(), {})

    def test_what_runs_and_what_keeps_the_games_script(self):
        d = self.pkg["dialect"]
        self.assertEqual((len(d["scripts"]), self.lost, self.pkg["mended"]), (353, {}, []))
        self.assertEqual(sorted(self.kept), sorted(A.KEPT))
        self.assertTrue(all(self.kept.values()))
        self.assertEqual(sorted(d["run"]), sorted({int(p) for p, s in d["monsters"].items() if str(s) in d["scripts"]}))

    def test_the_status_bits(self):
        """A spell that gives one status says which condition stands for its bit: the ROM's record beside the remaster's row."""
        import csv
        master = os.path.join(HERE, "..", "games", "ff5", "vanilla", "master", "assets", "gameassets", "serial", "data", "master")

        def table(name):
            with open(os.path.join(master, name + ".csv"), encoding="utf-8-sig") as f:
                return {int(r["id"]): r for r in csv.DictReader(f)}
        ability, group, condition = table("ability"), table("function_group"), table("condition")
        with open(os.path.join(HERE, "..", "data", "ff5_idmap.json"), encoding="utf-8") as f:
            rows = json.load(f)["spells"]
        byte, adds, told = {0x12: 0, 0x13: 1, 0x14: 2, 0x16: 2}, 9, {}       # attack types; the function that adds a condition
        for s in self.game.spells():
            bits = s.props["param3"]
            if s.props["atk_type"] & 0x7F in byte and bits and not bits & bits - 1 and str(s.id) in rows:
                g = group[int(ability[rows[str(s.id)]]["battle_function_group_id"])]
                for k in "123":
                    if g[f"function{k}_id"] == str(adds):
                        told.setdefault(f"{byte[s.props['atk_type'] & 0x7F]}.{bits.bit_length() - 1}", set()).add(int(condition[int(g[f"function{k}_value1"])]["condition_type"]))
        self.assertGreater(len(told), 12)
        for bit, types in told.items():
            self.assertIn(A.STATUS[bit], types, bit)

    def test_every_attack_of_a_script_has_an_ability(self):
        d = self.pkg["dialect"]
        for m, s in d["scripts"].items():
            for part, sets in s.items():
                for k, (_c, acts) in enumerate(sets):
                    for a in A.attacks(A.commands(bytes.fromhex(acts))):
                        self.assertTrue(str(a) in d["attacks"] or a == A.SPECIALTY and m in d["special"] or f"{part}{k}:{a}" in d["own"].get(m, {}),
                                        f"monster {m} {part}{k}: {a:02X}")

    def test_a_monster_that_jumps_comes_down_again(self):
        """E8, Jump: the PR's row of that name (485) is the way up alone, 909 the whole of it"""
        d = self.pkg["dialect"]
        self.assertEqual([d["attacks"][str(0xE8)], d["hits"].get("909"), d["hits"].get("485")], [909, 0xE8, None])


@unittest.skipUnless(JUDGE, "needs the English ROM and .NET")
class AgainstTheRom(unittest.TestCase):
    def test_the_dialect_plays_as_the_roms_code_does(self):
        from romjudge import ai_ff5
        code, text = ai_ff5.run(each=1, seed=11)
        self.assertEqual(code, 0, text[-3000:])

    def test_a_monster_kept_at_its_last_point_reacts_as_one_that_falls(self):
        """The remaster keeps some bosses at 1 HP until their script says they go: Gilgamesh (291) could never be beaten
        while only 0 HP counted as a fall (2026-12-28)."""
        from romjudge import ai_ff5
        code, text = ai_ff5.run(each=12, seed=5, monsters=[275, 291, 310, 333], held=True)
        self.assertEqual(code, 0, text[-3000:])


if __name__ == "__main__":
    unittest.main()
