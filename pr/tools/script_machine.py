"""A small model of the remaster's script machine, to run a field script (sc_*.json, "Mnemonics") in a test without the
game: the flags and variables it sets, the menus it offers, the lines that open on a black screen, and how it ends.

    st = State(); st.set("ScenarioFlag1", 11, 1)
    r = Run(script, st, answers=[1])          # the menu answers, by position or by line key
    r.did("GetItem"), r.offered, r.end        # end: ("ChangeMap", map, point, script), ("ChangeScript", name)...

One run on one story state, step by step. (tools/audit/prscript.py reads the same scripts the other way: every way one
can go, for the audits.) As the game's interpreter does, Branch / Jump / Call go on after their target. Scenario and
treasure flags are one 1024-flag array each in four 256-flag segments, so an index past 255 is a flag of the next
segment, as in the game's storage. SysCalls do nothing unless the test gives a function for them (syscalls={name: f(state)}),
nor does an instruction this model leaves out (ops={mnemonic: f(state, iValues, sValues)}; what it returns, if anything, is
how the run ends).
"""
import collections

SEGMENT = 256
SCENARIO = {"ScenarioFlag1": 0, "ScenarioFlag2": 1, "ScenarioFlag3": 2, "ScenarioFlag4": 3}
TREASURE = {"TreasureFlag1": 0, "TreasureFlag2": 1, "TreasureFlag3": 2, "TreasureFlag4": 3}
CMP = {"＝": lambda a, b: a == b, "≠": lambda a, b: a != b, "≧": lambda a, b: a >= b,
       "≦": lambda a, b: a <= b, "＞": lambda a, b: a > b, "＜": lambda a, b: a < b}


class State:
    """The game's DataStorage (flags, local variables, the last menu answer) and a party."""

    def __init__(self):
        self.scenario = [0] * (4 * SEGMENT)
        self.treasure = [0] * (4 * SEGMENT)
        self.vars = collections.defaultdict(int)
        self.selection = 0
        self.party = [1, 2, 3]
        self.facing = None                  # which way the player looks: up, right, down, left (None: not asked)
        self.roster = None                  # everyone who has joined, for the tests that ask for them (None: the party)

    def _slot(self, cat, i):
        if cat in SCENARIO:
            return self.scenario, SCENARIO[cat] * SEGMENT + i
        if cat in TREASURE:
            return self.treasure, TREASURE[cat] * SEGMENT + i
        return None, None

    def get(self, cat, i):
        if cat == "MessageSelection":
            return self.selection
        arr, k = self._slot(cat, i)
        return arr[k] if arr is not None else self.vars[(cat, i)]

    def set(self, cat, i, v):
        arr, k = self._slot(cat, i)
        if arr is not None:
            arr[k] = v
        else:
            self.vars[(cat, i)] = v

    def flag(self, f):
        return self.get(*f)


class Run:
    """One script run: the instructions it went through, the menus it offered, how it ended."""

    def __init__(self, sc, state, answers=(), syscalls=None, max_steps=20000, black=False, start=0, ops=None):
        self.ms = sc["Mnemonics"]
        self.state = state
        self.answers = list(answers)
        self.syscalls = {} if syscalls is None else syscalls
        self.trace, self.offered, self.stack = [], [], []
        self.end = None
        self.black = black                  # the screen faded out (FadeOut / FadeIn)
        self.black_lines = []               # lines that open while it is (nobody sees them)
        pc, steps = start, 0
        while pc < len(self.ms):
            steps += 1
            if ops is not None and steps >= max_steps:
                self.end = ("Loop",)            # it asks the same again until the answer is another
                break
            assert steps < max_steps, f"{sc['Name']} loops"
            m = self.ms[pc]
            mn, iv, sv = m["mnemonic"], m["operands"]["iValues"], m["operands"]["sValues"]
            self.trace.append((pc, mn, iv, sv))
            nxt = pc + 1
            if mn == "Branch":
                b = iv[1] if sv[2] == "imm" else state.get(sv[2], iv[1])
                if CMP[sv[1]](state.get(sv[0], iv[0]), b):
                    nxt = iv[2] + 1
            elif mn == "Jump":
                nxt = iv[0] + 1
            elif mn == "Call":
                self.stack.append(pc + 1)
                nxt = iv[0] + 1
            elif mn == "Return":
                if not self.stack:
                    self.end = ("Return",)
                    break
                nxt = self.stack.pop()
            elif mn == "Exit":
                self.end = (mn,)
                break
            elif mn == "ChangeScript" and iv[0] and mn in (ops or {}):
                ops[mn](state, iv, sv)      # (with 1 the game runs that script and comes back)
            elif mn == "ChangeScript":
                self.end = (mn, sv[0])
                break
            elif mn == "ChangeMap":
                self.end = ("ChangeMap", iv[0], iv[1], sv[0])
                break
            elif mn == "SetFlag":
                state.set(sv[0], iv[0], 1)
            elif mn == "ResetFlag":
                state.set(sv[0], iv[0], 0)
            elif mn == "Calc":
                v = iv[1] if sv[2] == "imm" else state.get(sv[2], iv[1])
                state.set(sv[0], iv[0], v if sv[1] == "←" else state.get(sv[0], iv[0]) + v)
            elif mn == "Select":
                keys = [k for k in sv if k]
                self.offered.append(keys)
                a = self.answers.pop(0) if self.answers else 0
                state.selection = keys.index(a) if isinstance(a, str) else a
            elif mn == "SysCall":
                f = self.syscalls.get(sv[0])
                if f:
                    f(state)
            elif mn in ("FadeOut", "FadeIn"):
                self.black = mn == "FadeOut"
            elif mn in ("Msg", "MsgFunfare") and self.black:
                self.black_lines.append(sv[0])
            elif mn == "BranchByPlayerDirection" and state.facing is not None:
                nxt = iv[state.facing] + 1
            elif mn == "BranchByLeader":
                if state.party and state.party[0] == iv[0]:
                    nxt = iv[1] + 1
            elif mn == "BranchByCharacter":
                present = iv[0] in (state.roster if iv[2] == 1 and state.roster is not None else state.party)
                if (iv[1] == 0 and present) or (iv[1] == 1 and not present):
                    nxt = iv[3] + 1
            elif mn == "BranchByNumOfMember":
                if CMP[sv[0]](len(state.party), iv[1]):
                    nxt = iv[2] + 1
            elif mn in (ops or {}):
                self.end = ops[mn](state, iv, sv)
                if self.end:
                    break
            pc = nxt

    def did(self, mnemonic, s0=None):
        return [t for t in self.trace if t[1] == mnemonic and (s0 is None or t[3][0] == s0)]
