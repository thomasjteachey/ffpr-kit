"""port_native_bits: which SNES bit changes reach the remaster's own rules, items and chests."""
import sys
import unittest
from unittest import mock
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import port_native_bits as N  # noqa: E402
import pr_script as Sc  # noqa: E402


def ins(off, name, **args):
    return NS(off=off, op=0x4B, name=name, args=args, cls="dialog" if "dlg" in args else "flag", size=2)


def prog(*instrs):
    return NS(code={(i.off, "field"): i for i in instrs})


def check(off, bit, on, to):
    i = ins(off, "if", bits=[(bit, on)])
    i.flow, i.targets, i.size = "cond", [("bits", to)], 6
    return i


class ConditionsGone(unittest.TestCase):
    def test_a_check_blanked_with_nops(self):
        plain = lambda off, name="dialog": NS(off=off, name=name, args={}, flow="", targets=[], size=1)  # noqa: E731
        van = prog(check(10, 0x4F, False, 30), plain(16))
        self.assertEqual(N.conditions_gone(van, prog(*(plain(10 + k, "nop") for k in range(6)), plain(16))), [(10, 0x4F, 1, 30)])
        self.assertEqual(N.conditions_gone(van, van), [])
        # (something else stands there, or the rest of the scene is another: no check that was only taken out)
        self.assertEqual(N.conditions_gone(van, prog(*(plain(10 + k, "wait") for k in range(6)), plain(16))), [])
        self.assertEqual(N.conditions_gone(van, prog(*(plain(10 + k, "nop") for k in range(6)), plain(16, "battle"))), [])

    def test_the_remasters_check_goes_too(self):
        branch = lambda flag, value, to, cat="ScenarioFlag1": Sc.op("Branch", i=[flag, value, to], s=[cat, "＝", "imm"])  # noqa: E731
        make = lambda: {"Mnemonics": [branch(5, 1, 6), branch(145, 0, 4), Sc.op("Msg"), Sc.op("Wait"), Sc.op("Wait"), branch(7, 1, 6), Sc.op("Exit")]}  # noqa: E731
        names = lambda s: [m["mnemonic"] for m in s["Mnemonics"]]  # noqa: E731
        s = make()
        self.assertEqual(N.assume(s, None, None, 1, near=2), 1)
        self.assertEqual(names(s), ["Branch", "Nop", "Msg", "Wait", "Wait", "Branch", "Exit"])
        s = make()
        self.assertEqual(N.assume(s, "ScenarioFlag1", 5, 1), 1)         # always 1: it always jumps
        self.assertEqual((names(s)[0], s["Mnemonics"][0]["operands"]["iValues"][0]), ("Jump", 6))
        self.assertEqual(N.assume(make(), "ScenarioFlag2", 5, 1), 0)


class NativeBits(unittest.TestCase):
    def test_rules_ship_for_ff6(self):
        spec = N.rules("ff6")
        self.assertTrue(spec["battle_bits"] and spec["item_bits"])
        self.assertEqual(N.rules("ff4"), {})

    def test_missing_kit_data_is_loud(self):
        """Every reader of a table the kit ships stops without it: a port (or a generator bundle that didn't copy
        it) would otherwise quietly leave out what it gives."""
        import port_native_counters as C
        import kit_data
        gone = Path(__file__).resolve().parent / "no_such_table.json"
        with self.assertRaises(kit_data.KitDataMissing):
            N.rules("ff6", gone)
        with self.assertRaises(kit_data.KitDataMissing):
            C.rules("ff6", gone)
        import event_translate as T
        for name in ("MAPS_FILE", "OVERRIDES_FILE"):        # the sounds monsters' scripts play, story flags
            with mock.patch.object(T, name, str(gone)), mock.patch.object(T, "_maps", None):
                with self.assertRaises(kit_data.KitDataMissing):
                    T.maps()
        import ff5_events as E
        saved = E.DATA
        E.DATA = str(gone.parent)
        try:
            with self.assertRaises(kit_data.KitDataMissing):
                E.native_flags()
        finally:
            E.DATA = saved

    def test_battle_bits_set(self):
        van = prog(ins(1, "battle_bit_set", bit=56), ins(3, "battle_bit_clear", bit=56))
        mod = prog(ins(1, "battle_bit_clear", bit=56), ins(3, "battle_bit_clear", bit=56))
        self.assertEqual(N.battle_bits_set(van), {56})
        self.assertEqual(N.battle_bits_set(mod), set())

    def test_a_rule_that_ends_with_the_story(self):
        rule = N.rules("ff6")["battle_bits"][0]
        base = {"Name": "x", "Segments": [], "Mnemonics": [
            Sc.op("Nop", label="Main"), Sc.op("SysCall", s=[rule["syscall"]]), Sc.op("Exit")]}
        name, script = N.rule_until(rule["bit"], ("ScenarioFlag3", 7), script=base)
        self.assertEqual(name, rule["pr_script"])

        def runs(on):
            ms, i, out = script["Mnemonics"], 0, []
            while ms[i]["mnemonic"] != "Exit":
                m, iv = ms[i], ms[i]["operands"]["iValues"]
                if m["mnemonic"] == "SysCall":
                    out.append(m["operands"]["sValues"][0])
                if m["mnemonic"] == "Jump" or m["mnemonic"] == "Branch" and on == iv[1]:
                    i = iv[0 if m["mnemonic"] == "Jump" else 2]
                i += 1
            return out
        self.assertEqual(runs(0), [rule["syscall"]])
        self.assertEqual(runs(1), [])

    def test_a_manifest_ends_a_rule(self):
        import json
        import tempfile
        import event_bindings as B
        import event_translate as T
        rule = N.rules("ff6")["battle_bits"][0]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "x.json"
            path.write_text(json.dumps({"battle_rules": [{"bit": rule["bit"], "until": ["ScenarioFlag3", 7]}]}), encoding="utf-8")
            routes = B.Routes(str(path))
        self.assertEqual(routes.translator(T.Translator).battle_rules_ended, {rule["bit"]})
        self.assertEqual(T.Translator.battle_rules_ended, frozenset())
        base = {"Name": "x", "Segments": [], "Mnemonics": [Sc.op("SysCall", s=[rule["syscall"]])]}
        with patch.object(N.Sc, "load_path", return_value=base):
            [(name, script)] = routes.battle_scripts(None)
        self.assertEqual(name, rule["pr_script"])
        self.assertTrue(any(m["mnemonic"] == "Branch" and m["operands"]["iValues"][:2] == [7, 1] for m in script["Mnemonics"]))

    def test_item_changes_only_where_vanilla_differs(self):
        van = prog(ins(10, "party_char", char=6, party=0), ins(20, "bit_set", bit=(0x1E3, True)))
        mod = prog(ins(10, "bit_clear", bit=(0x1E3, False)), ins(20, "bit_set", bit=(0x1E3, True)),
                   ins(30, "bit_set", bit=(0x1E3, True)), ins(40, "bit_set", bit=(0x2A0, True)))
        self.assertEqual(N.item_changes(van, mod, {0x1E3}), [(10, 0x1E3, False), (30, 0x1E3, True)])

    def test_script_after_takes_the_next_paired_dialogue(self):
        s = N.Scenes.__new__(N.Scenes)
        s.dk = {1: ["K1"], 2: ["K2"], 3: ["K3"]}
        s.ks = {"K1": ["sc_e_0607_1"], "K2": ["sc_e_0607_6"], "K3": ["sc_e_0608"]}
        scene = [ins(5, "dialog", dlg=1), ins(15, "dialog", dlg=0x8000 | 2), ins(25, "dialog", dlg=3)]
        self.assertEqual(s.script_after(scene, 10), "sc_e_0607_6")     # the flag bit of 0x8002 is no dialogue
        self.assertIsNone(s.script_after(scene, 30))

    def test_input_without_event_code_is_skipped(self):
        def unreadable(rom_path):
            raise IndexError("index out of range")
        lines, real = [], N.program
        N.program = unreadable
        try:
            self.assertEqual(N.port("data_only.bin", "out", log=lines.append), ())
        finally:
            N.program = real
        self.assertIn("native bits not ported", lines[0])

    def test_give_hooks_once(self):
        script = {"Mnemonics": [Sc.op("Nop", label="Main"), Sc.op("Call", i=[86]), Sc.op("Exit")],
                  "Segments": [{"Label": "Main"}]}
        self.assertTrue(N._give(script, "native_bit_1e3_clear", [Sc.op("RemoveItem", i=[58, 1])]))
        size = len(script["Mnemonics"])
        self.assertTrue(N._give(script, "native_bit_1e3_clear", [Sc.op("RemoveItem", i=[58, 1])]))
        self.assertEqual(len(script["Mnemonics"]), size)
        self.assertEqual(script["Mnemonics"][1]["mnemonic"], "Jump")
        self.assertIn("RemoveItem", [m["mnemonic"] for m in script["Mnemonics"]])


if __name__ == "__main__":
    unittest.main()
