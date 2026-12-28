"""tools/pr_scene_cut.py (kit): a cut scene keeps its indices, labels and state steps; menus take the given answer.

  .venv/Scripts/python -m unittest tests.test_pr_scene_cut -v

The cut is checked in a small script model of its own: flow (Branch on story flags, variables and the menu answer,
Jump, Call/Return, Exit, ChangeMap/ChangeScript ending the run) and the state steps it went through; every other
instruction is a step that just happens.
"""
import copy
import glob
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
PR = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(PR, "tools"))
import prdata as P  # noqa: E402
import pr_script as S  # noqa: E402
import pr_scene_cut as C  # noqa: E402
import story_walk as SW  # noqa: E402

CMP = {"＝": lambda a, b: a == b, "≠": lambda a, b: a != b, "≧": lambda a, b: a >= b, "≦": lambda a, b: a <= b,
       "＞": lambda a, b: a > b, "＜": lambda a, b: a < b}
FLOW = {"Nop", "Branch", "Jump", "Call", "Return", "Exit", "ChangeMap", "ChangeScript"}


def run(sc, answers=(), limit=50000):
    """(the steps that aren't flow or show, how it ended): a Select takes the next answer (0 when none left)."""
    ms, vals, stack, steps, out = sc["Mnemonics"], {}, [], 0, []
    answers = list(answers)
    pc = 0
    while pc < len(ms):
        steps += 1
        if steps > limit:
            return out, ("loop",)
        o = ms[pc]
        mn, iv, sv = o["mnemonic"], o["operands"]["iValues"], o["operands"]["sValues"]
        nxt = pc + 1
        if mn == "Branch":
            b = iv[1] if sv[2] == "imm" else vals.get((sv[2], iv[1]), 0)
            key = ("MessageSelection", 0) if sv[0] == "MessageSelection" else (sv[0], iv[0])   # one answer, any index
            if CMP.get(sv[1], lambda a, b: False)(vals.get(key, 0), b):
                nxt = iv[2] + 1
        elif mn == "Jump":
            nxt = iv[0] + 1
        elif mn == "Call":
            stack.append(pc + 1)
            nxt = iv[0] + 1
        elif mn == "Return":
            if not stack:
                return out, ("Return",)
            nxt = stack.pop()
        elif mn == "Exit":
            return out, ("Exit",)
        elif mn in ("ChangeMap", "ChangeScript"):
            return out, (mn, tuple(iv[:2]), sv[0])
        elif mn == "Select":
            vals[("MessageSelection", 0)] = answers.pop(0) if answers else 0
        elif mn in ("SetFlag", "ResetFlag"):
            vals[(sv[0], iv[0])] = 1 if mn == "SetFlag" else 0
        elif mn == "Calc" and sv[1] == "←":
            vals[(sv[0], iv[0])] = iv[1] if sv[2] == "imm" else vals.get((sv[2], iv[1]), 0)
        elif mn == "Calc" and sv[1] == "＋":
            vals[(sv[0], iv[0])] = vals.get((sv[0], iv[0]), 0) + (iv[1] if sv[2] == "imm" else vals.get((sv[2], iv[1]), 0))
        if mn not in FLOW and mn not in C.SHOW:
            out.append((mn, tuple(iv[:3]), tuple(sv[:2])))
        pc = nxt
    return out, ("end",)


def menu_script():
    ops = [S.label("Main"), S.op("Msg", s=["K1"]), S.op("Select", s=["A", "B", "C"]),
           S.op("Branch", i=[0, 1, "@b"], s=["MessageSelection", "＝", "imm"]),
           S.op("Branch", i=[0, 2, "@c"], s=["MessageSelection", "＝", "imm"]),
           S.op("SetFlag", i=[1], s=["ScenarioFlag1"]), S.op("Exit"),
           S.label("b"), S.op("Wait", r=[1.0]), S.op("SetFlag", i=[2], s=["ScenarioFlag1"]), S.op("Exit"),
           S.label("c"), S.op("SetFlag", i=[3], s=["ScenarioFlag1"]), S.op("Exit")]
    S._resolve(ops, 0)
    return {"Mnemonics": ops, "Segments": [{"Label": "Main", "EntryPoint": 0, "Count": len(ops)}], "Name": "t"}


def ends(ms, entry, entity):
    """Where a puppet's instructions leave it (other entities stand somewhere of their own), its layer, whether hidden."""
    def stands(e):
        return 1000 + 7 * e, 2000 + 3 * e
    todo, hidden = SW.moves(ms, entry)
    (x, y), layer = stands(entity), None
    for how, a, b in todo:
        if how == "layer":
            layer = a
        elif how == "at":
            (x, y) = stands(a) if a != entity else (x, y)
        elif how == "column":
            x = stands(a)[0] + b
        elif how == "row":
            y = stands(a)[1] + b
        elif how == "to":
            x, y = x if a is None else a, y if b is None else b
        else:
            x, y = x + a, y + b
    return x, y, layer, hidden


def puppet(*ops):
    """A scene that sends the party (-1001) through `ops` while a guard (5) steps aside and leaves, and one (6) only talks."""
    ops = [S.label("Main"), S.op("Call", i=["@go", 1]), S.op("Wait", r=[1.0]), S.op("FinishPuppet"), S.op("SetFlag", i=[1], s=["ScenarioFlag1"]),
           S.op("Exit"), S.label("go"), S.op("SetPuppet", i=[0, -1001, "@party"]), S.op("SetPuppet", i=[1, 5, "@guard"]),
           S.op("SetPuppet", i=[2, 6, "@talk"]), S.op("ExecPuppet", i=[1]), S.op("Return"),
           S.label("party"), *ops, S.op("Exit"),
           S.label("guard"), S.op("Move", i=[1, 2, 6]), S.op("Wait", r=[0.5]), S.op("Hide", r=[0.3]), S.op("Exit"),
           S.label("talk"), S.op("LookAt", i=[2]), S.op("PlayAnim", i=[0, 2], s=["nod"]), S.op("Exit")]
    S._resolve(ops, 0)
    return {"Mnemonics": ops, "Segments": [{"Label": "Main", "EntryPoint": 0, "Count": len(ops)}], "Name": "t"}


class Places(unittest.TestCase):
    def after(self, *ops):
        """What stays of the party's instructions: [(mnemonic, its operands)]."""
        sc = puppet(*ops)
        C.cut(sc)
        ms = sc["Mnemonics"]
        at = next(k for k, o in enumerate(ms) if o["label"] == "party")
        return [(o["mnemonic"], o["operands"]["iValues"][:5]) for o in ms[at:at + len(ops) + 1] if o["mnemonic"] != "Nop"]

    def test_a_walk_becomes_its_end(self):
        self.assertEqual(self.after(S.op("Move", i=[0, 3]), S.op("Move", i=[1, 2])), [("SetPos", [2, -3, 0, 1, -1001])])
        self.assertEqual(self.after(S.op("SetPos", i=[9, 9, 3], s=["Default"]), S.op("Move", i=[2, 1]), S.op("Wait")),
                         [("SetPos", [9, 10, 3, 0, 0])])
        self.assertEqual(self.after(S.op("MoveTo", i=[1, 0, 7]), S.op("MoveTo", i=[0, 0, 4])), [("SetPos", [4, 7, 0, 0, 0])])
        self.assertEqual(self.after(S.op("SetPos", i=[0, 1, 0, 1, 5]), S.op("Move", i=[3, 1])), [("SetPos", [-1, 1, 0, 1, 5])])

    def test_a_walk_to_a_row_stays_one(self):
        self.assertEqual(self.after(S.op("Move", i=[1, 1]), S.op("MoveTo", i=[1, 0, 7])),
                         [("SetPos", [1, 0, 0, 1, -1001]), ("MoveTo", [1, 0, 7, 0, C.RUN])])

    def test_there_and_back_is_nothing(self):
        self.assertEqual(self.after(S.op("Move", i=[0, 3]), S.op("Move", i=[2, 3])), [])

    def test_two_who_share_their_steps_keep_them(self):
        """The first's instructions run on into the second's."""
        ops = [S.label("Main"), S.op("SetPuppet", i=[0, 5, "@a"]), S.op("SetPuppet", i=[1, 6, "@b"]), S.op("ExecPuppet"), S.op("Exit"),
               S.label("a"), S.op("Move", i=[1, 1]), S.label("b"), S.op("Move", i=[1, 2]), S.op("Wait", r=[1.0]), S.op("Exit")]
        S._resolve(ops, 0)
        C.cut({"Mnemonics": ops})
        self.assertEqual([(o["mnemonic"], o["operands"]["iValues"][:3]) for o in ops[5:] if o["mnemonic"] != "Nop"],
                         [("Move", [1, 1, C.RUN]), ("Move", [1, 2, C.RUN]), ("Exit", [0, 0, 0])])

    def test_the_guard_leaves_and_is_waited_for(self):
        sc = puppet(S.op("Move", i=[0, 1]))
        C.cut(sc)
        ms = sc["Mnemonics"]
        self.assertEqual([(o["mnemonic"], o["operands"]["iValues"][:2]) for o in ms if o["mnemonic"] in ("Call", "SetPuppet", "ExecPuppet")],
                         [("Call", [6, 0]), ("SetPuppet", [0, -1001]), ("SetPuppet", [1, 5]), ("ExecPuppet", [0, 0])])
        self.assertEqual([o["operands"]["rValues"][0] for o in ms if o["mnemonic"] == "Hide"], [0])

    @unittest.skipUnless(os.path.isdir(os.path.join(P.VANILLA, "master")), "no PR extract (pr/vanilla)")
    def test_vanilla_scenes_leave_everybody_in_place(self):
        n = 0
        for f in glob.glob(os.path.join(P.VANILLA, "map_*", "**", "sc_e_*.json"), recursive=True):
            with open(f, encoding="utf-8") as fh:
                try:
                    sc = json.load(fh)
                except ValueError:
                    continue
            was = copy.deepcopy(sc["Mnemonics"])
            C.cut(sc)
            for k, o in enumerate(was):
                if o["mnemonic"] != "SetPuppet":
                    continue
                _, entity, entry = C._at(o)[:3]
                if C.places(was, entry, entity) is None:            # (it jumps about: a scene to look at by hand)
                    continue
                want = ends(was, entry, entity)
                got = ends(sc["Mnemonics"], entry, entity) if sc["Mnemonics"][k]["mnemonic"] == "SetPuppet" else ends([], 0, entity)
                self.assertEqual(got, want, (os.path.basename(f), k))
                n += 1
        self.assertGreater(n, 10000)


class Cut(unittest.TestCase):
    def test_menu_takes_the_answer(self):
        for answer in (0, 1, 2):
            sc = menu_script()
            want = run(copy.deepcopy(sc), answers=[answer])
            C.cut(sc, answer)
            self.assertEqual(run(sc), want, answer)
            self.assertFalse([o for o in sc["Mnemonics"] if o["mnemonic"] in C.SHOW])     # (nobody in it goes anywhere)

    def test_nobody_stays_a_shadow(self):
        """HideMob takes time and RestoreMob came after a wait: with the wait gone the darkening ended last."""
        ops = [S.label("Main"), S.op("HideMob", i=[61], r=[0.7]), S.op("Wait", r=[0.7]), S.op("Msg", s=["K1"]),
               S.op("RestoreMob", r=[0.7]), S.op("Exit")]
        S._resolve(ops, 0)
        sc = {"Mnemonics": ops, "Segments": [{"Label": "Main", "EntryPoint": 0, "Count": len(ops)}], "Name": "t"}
        C.cut(sc)
        self.assertEqual([(o["mnemonic"], any(o["operands"]["rValues"])) for o in sc["Mnemonics"] if o["mnemonic"] != "Nop"],
                         [("RestoreMob", False), ("Exit", False)])

    def test_indices_labels_and_segments_stay(self):
        sc = menu_script()
        before = [(o["label"], o["mnemonic"] in C.SHOW) for o in sc["Mnemonics"]]
        segs = copy.deepcopy(sc["Segments"])
        C.cut(sc)
        self.assertEqual([o["label"] for o in sc["Mnemonics"]], [b[0] for b in before])
        self.assertEqual(sc["Segments"], segs)

    @unittest.skipUnless(os.path.isdir(os.path.join(P.VANILLA, "master")), "no PR extract (pr/vanilla)")
    def test_vanilla_scenes_keep_their_state(self):
        """Every vanilla scene script (sc_e_*): the cut reaches the same state steps and end as the original, menus
        answered 0 (the model's limit: scripts that loop in it are compared as looping)."""
        files = glob.glob(os.path.join(P.VANILLA, "map_*", "**", "sc_e_*.json"), recursive=True)
        self.assertGreater(len(files), 1000)
        cut_any = 0
        for f in files:
            with open(f, encoding="utf-8") as fh:
                try:
                    sc = json.load(fh)
                except ValueError:
                    continue
            c = copy.deepcopy(sc)
            cut_any += C.cut(c) > 0
            self.assertEqual(len(c["Mnemonics"]), len(sc["Mnemonics"]), f)
            self.assertEqual(run(c), run(sc), os.path.basename(f))
        self.assertGreater(cut_any, 1000)


if __name__ == "__main__":
    unittest.main()
