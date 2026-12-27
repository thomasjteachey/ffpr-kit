"""The PR's own scenes kept where a mod changed a part of them (tools/event_native.py), on small made-up events and scripts:
no ROM and no game data needed."""
import os
import sys
from types import SimpleNamespace as NS
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import event_native as N  # noqa: E402
import event_translate as T  # noqa: E402
import pr_script as S  # noqa: E402
import snes_events as E  # noqa: E402

FLAGS = {0x10: ("ScenarioFlag1", 5), 0x11: ("ScenarioFlag1", 6)}


def ins(off, name, op=0, cls="misc", flow="next", targets=(), size=2, **args):
    i = E.Instr()
    i.off, i.op, i.size, i.name, i.args, i.targets, i.flow, i.cls = off, op, size, name, args, list(targets), flow, cls
    i.raw, i.actions, i.mode, i.next_mode = bytes([op]), (), "field", "field"
    return i


def bit(off, b, on=True):
    return ins(off, "bit_set" if on else "bit_clear", cls="flag", bit=(b, on))


def wait(off):
    return ins(off, "wait_30", cls="wait")


def end(off, name="return"):
    return ins(off, name, 0xFE, flow="end", cls="flow", size=1)


def call(off, to):
    return ins(off, "call", 0xB2, cls="flow", targets=[("call", to)], event=to)


def test_bit(off, b, on, to):
    return ins(off, "if", 0xC0, cls="flow", flow="cond", targets=[("jump", to)], bits=[(b, on)], event=to)


def program(*code):
    return NS(code={(i.off, "field"): i for i in code}, dead=set(), map_ends=set())


def script(*ops, name="sc_e_1"):
    main = [S.label("Main"), *ops, S.op("Exit")]
    return {"Name": name, "Mnemonics": main, "Segments": [{"Label": "Main", "EntryPoint": 0, "Count": len(main)}]}


def flag(n, on=True, category="ScenarioFlag1"):
    return S.op("SetFlag" if on else "ResetFlag", i=[n], s=[category])


def answer(n, to):
    return S.op("Branch", i=[0, n, to], s=["MessageSelection", T.EQ, "imm"])


def branch(n, value, to, category="ScenarioFlag1"):
    return S.op("Branch", i=[n, value, to], s=[category, T.EQ, "imm"])


class Compared(unittest.TestCase):
    def names(self, steps):
        return [s.ins.name for s in steps]

    def test_code_a_mod_only_moved_is_no_difference(self):
        base = program(bit(0x100, 0x10), wait(0x102), bit(0x104, 0x11), end(0x106))
        mod = program(bit(0x100, 0x10), call(0x102, 0x800), end(0x106), wait(0x800), bit(0x802, 0x11), end(0x804))
        with mock.patch.object(T.Translator, "game_over_check", lambda *a: False):
            c = N.Comparison(mod, base, 0x100, 0x100)
        self.assertEqual([h for h in c.hunks if any(s.ins.name != "return" for s in (*h.mod, *h.base))], [])

    def test_an_added_command_is_one_hunk_in_its_place(self):
        base = program(bit(0x100, 0x10), bit(0x102, 0x11), end(0x104))
        mod = program(bit(0x100, 0x10), ins(0x900, "item_add", cls="item", item=7), bit(0x902, 0x11), end(0x904))
        mod.code[0x100, "field"].size = 0x800
        c = N.Comparison(mod, base, 0x100, 0x100)
        self.assertEqual([(self.names(h.mod), self.names(h.base), h.at) for h in c.hunks], [(["item_add"], [], 1)])

    def test_a_room_of_one_world_settles_the_world_test(self):
        code = [test_bit(0x100, N.WORLD_BIT, True, 0x200), bit(0x102, 0x10), end(0x104), bit(0x200, 0x11), end(0x202)]
        for world, sets in ((True, 0x11), (False, 0x10)):
            steps = N.flatten(program(*code), 0x100, known={N.WORLD_BIT: world})
            self.assertEqual([s.ins.args["bit"][0] for s in steps if s.ins.name == "bit_set"], [sets])

    def test_what_the_pr_has_no_use_for_is_no_difference(self):
        """A battle's background, and a warp that shows the map's name."""
        base = program(ins(0x100, "battle", 0x4D, pack=5, bg=1), ins(0x103, "map", 0x6B, map=7, mapflags=0x400), end(0x109))
        for bg, flags, hunks in ((2, 0xC00, 0), (1, 0x000, 1)):
            mod = program(ins(0x100, "battle", 0x4D, pack=5, bg=bg), ins(0x103, "map", 0x6B, map=7, mapflags=flags), end(0x109))
            for code in (base, mod):
                code.code[0x100, "field"].size, code.code[0x103, "field"].size = 3, 6
            self.assertEqual(len(N.Comparison(mod, base, 0x100, 0x100).hunks), hunks)

    def test_a_routine_taken_whole_isnt_looked_into(self):
        base = program(call(0x100, 0x800), end(0x104), bit(0x800, 0x10), end(0x802))
        mod = program(call(0x100, 0x800), end(0x104), bit(0x800, 0x11), end(0x802))
        base.code[0x100, "field"].size = mod.code[0x100, "field"].size = 4
        with mock.patch.object(T.Translator, "game_over_check", lambda *a: False):
            self.assertEqual(len(N.Comparison(mod, base, 0x100, 0x100).hunks), 1)
            self.assertEqual(N.Comparison(mod, base, 0x100, 0x100, whole={0x800}).hunks, [])


class Lost(unittest.TestCase):
    """What lost() says about a scene that a mod's translation replaces."""

    def lost(self, old, new, base, mod, readers=()):
        scripts = {"sc_e_1": old, **{r["Name"]: r for r in readers}}
        with mock.patch.object(S, "index", lambda: dict.fromkeys(scripts, "")), \
                mock.patch.object(S, "load", lambda n: scripts[n]), \
                mock.patch.object(S, "path", lambda n: "Map_1/x.json"), \
                mock.patch.object(N, "_readers", None), \
                mock.patch.object(T, "maps", lambda: {"flags": FLAGS, "arrivals": {}, "bgm": {}}), \
                mock.patch.object(T, "map_ids", lambda: ({"Map_1": 1}, {1: "Map_1"})):
            scene = N.Scene("sc_e_1")
            plan = NS(script="sc_e_1", scene=scene, finder=N.Finder(base, scene),
                      comparison=NS(prog=mod, base=base, entry=0x100, base_entry=0x100),
                      probe=NS(instr=lambda i, *a: ([S.op("GetItem", i=[i.args["item"] + 500, 1])], True)))
            return N.lost(plan, {"sc_mod": new})

    def test_a_flag_the_mod_still_sets(self):
        same = program(bit(0x100, 0x10), end(0x102))
        self.assertEqual(self.lost(script(flag(5)), script(), same, same), {("SetFlag", "ScenarioFlag1", 5): "sc_e_1"})
        self.assertEqual(self.lost(script(flag(5)), script(flag(5)), same, same), {})

    def test_a_flag_the_mod_took_out_itself(self):
        self.assertEqual(self.lost(script(flag(5)), script(), program(bit(0x100, 0x10), end(0x102)), program(end(0x100))), {})

    def test_a_member_the_mod_no_longer_sends(self):
        joins = program(ins(0x100, "party_char", cls="party", char=8, party=1), end(0x102))
        old = script(S.op("SysCall", s=[T.JOIN + T.PR_NAMES[8]]))
        self.assertEqual(self.lost(old, script(), joins, program(end(0x100))), {})
        self.assertEqual(set(self.lost(old, script(), joins, joins)), {("SysCall", T.JOIN + T.PR_NAMES[8])})

    def test_a_thing_the_mod_no_longer_takes(self):
        import idmap
        takes = program(ins(0x100, "esper_remove", cls="item", esper=0x38), end(0x102))
        old = script(S.op("RemoveItem", i=[84, 1]))
        with mock.patch.object(idmap, "esper_content", lambda n: 82 + n):
            self.assertEqual(self.lost(old, script(), takes, program(end(0x100))), {})
            self.assertEqual(set(self.lost(old, script(), takes, takes)), {("RemoveItem", 84)})

    def test_the_prs_own_flag_counts_when_something_else_asks_for_it(self):
        nothing, asks = program(end(0x100)), script(branch(77, 1, 0), name="sc_map_1")
        self.assertEqual(self.lost(script(flag(77)), script(), nothing, nothing), {})
        self.assertEqual(self.lost(script(flag(77)), script(), nothing, nothing, [asks]), {("SetFlag", "ScenarioFlag1", 77): "sc_e_1"})

    def test_a_battle_a_warp_and_a_member(self):
        nothing = program(end(0x100))
        old = script(S.op("Encount", i=[40]), S.op("ChangeMap", i=[2]), S.op("SysCall", s=[T.JOIN + "x"]))
        self.assertEqual({k[0] for k in self.lost(old, script(), nothing, nothing)}, {"Encount", "ChangeMap", "SysCall"})
        self.assertEqual(self.lost(script(S.op("ChangeMap", i=[1])), script(), nothing, nothing), {})      # the same room again

    def test_a_gift_under_the_mods_own_number(self):
        same = program(ins(0x100, "item_add", cls="item", item=7), end(0x102))
        with mock.patch.object(N.Finder, "marks", lambda self, i: [("item", 7)] if i.name == "item_add" else []):
            self.assertEqual(self.lost(script(S.op("GetItem", i=[7, 1])), script(S.op("GetItem", i=[507, 1])), same, same), {})
            self.assertEqual(self.lost(script(S.op("GetItem", i=[7, 1])), script(), same, same), {("GetItem", 7): "sc_e_1"})


class Placed(unittest.TestCase):
    """Rules on where a mod's difference goes, or that it has nowhere to go."""

    def setUp(self):
        for name, value in (("maps", lambda: {"flags": FLAGS, "arrivals": {}, "bgm": {}}), ("map_ids", lambda: ({}, {}))):
            patch = mock.patch.object(T, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def plan(self, base, scene_script, *extra):
        scripts = {r["Name"]: r for r in (scene_script, *extra)}
        with mock.patch.object(S, "index", lambda: dict.fromkeys(scripts, "")), mock.patch.object(S, "load", lambda n: scripts[n]):
            scene = N.Scene("sc_e_1")
        plan = object.__new__(N.Plan)
        plan.scene, plan.finder, plan.regrouped, plan.same = scene, N.Finder(base, scene), set(), ()
        plan.comparison = N.Comparison(base, base, 0x100, 0x100)
        plan.finder.learn(plan._runs())
        return plan

    def test_a_way_the_pr_plays_in_another_room(self):
        """An inn whose event has the fire's night and a plain one: this room's copy of the scene has the plain one."""
        base = program(test_bit(0x100, 0x20, True, 0x110), bit(0x102, 0x10), end(0x104), bit(0x110, 0x11), end(0x112))
        plan = self.plan(base, script(flag(6)))
        night, plain = (next(r for r in plan._runs() if any(s.ins.off == off for s in r.steps)) for off in (0x102, 0x110))
        self.assertEqual((plan._elsewhere(night), plan._elsewhere(plain)), (True, False))
        both = self.plan(base, script(flag(5), flag(6)))
        self.assertEqual([both._elsewhere(r) for r in both._runs()], [False, False])

    def test_the_one_line_is_the_way_the_pr_took(self):
        """The fire's night has a line too, and the PR's room has one line: the plain way's, whose answer has a flag there."""
        ask = ins(0x112, "choice", cls="dialog", flow="choice", targets=[("choice", 0x120), ("choice", 0x130)])
        base = program(test_bit(0x100, 0x20, True, 0x110), ins(0x102, "dialog", cls="dialog", dlg=1), end(0x104),
                       ins(0x110, "dialog", cls="dialog", dlg=2), ask, bit(0x120, 0x11), end(0x122), end(0x130))
        inn = script(S.op("Msg", s=["INN"]), S.op("Select"), flag(6))
        with mock.patch.object(T, "dialog_keys", lambda: {1: ["FIRE_a_01"], 2: ["FAR_a_01"]}), \
                mock.patch.object(E, "dialog_key", lambda i: i.args["dlg"]):
            finder = self.plan(base, inn).finder
        self.assertEqual({off: [at for _, at in places] for off, places in finder.by_place.items()}, {0x110: [1]})

    def lines(self, said, keys, *code, native):
        """The PR's places for the SNES commands of a run: {address: [index in the script]}."""
        with mock.patch.object(T, "dialog_keys", lambda: keys), mock.patch.object(E, "dialog_key", lambda i: i.args["dlg"]), \
                mock.patch.object(N.Finder, "parties", lambda f, i: [i.args["pack"]] * 2):
            finder = self.plan(program(*code), native).finder
        return {off: [at for _, at in places] for off, places in finder.by_place.items() if off in said}

    def test_a_line_said_twice(self):
        """"..." and "...": each in its turn, when the PR's script says it as often."""
        code = [ins(0x100, "dialog", cls="dialog", dlg=1), wait(0x102), ins(0x104, "dialog", cls="dialog", dlg=1), end(0x106)]
        dots = S.op("Msg", s=["DOTS"])
        self.assertEqual(self.lines((0x100, 0x104), {1: ["DOTS"]}, *code, native=script(dots, S.op("Wait"), dots)), {0x100: [1], 0x104: [3]})
        self.assertEqual(self.lines((0x100, 0x104), {1: ["DOTS"]}, *code, native=script(dots, S.op("Wait"))), {})

    def test_a_battle_is_a_landmark_for_lines(self):
        """Two lines the PR words its own way, one before and one after a battle it has."""
        code = [ins(0x100, "dialog", cls="dialog", dlg=1), ins(0x102, "battle", 0x4D, cls="battle", pack=9),
                ins(0x104, "dialog", cls="dialog", dlg=2), end(0x106)]
        native = script(S.op("Msg", s=["OWN_1"]), S.op("Encount", i=[9]), S.op("Msg", s=["OWN_2"]))
        self.assertEqual(self.lines((0x100, 0x104), {1: ["FAR"], 2: ["FAR_2"]}, *code, native=native), {0x100: [1], 0x104: [3]})

    def test_gifts_the_scene_never_had_and_gifts_that_are_the_same(self):
        gift = lambda off, item: ins(off, "item_add", 0x80, cls="item", item=item)
        plan = self.plan(program(gift(0x100, 7), end(0x102)), script(flag(5)))
        plan.finder._marks[0x100] = [("item", 507)]
        self.assertTrue(plan._never_had(gift(0x100, 7)))
        numbered = lambda base: NS(instr=lambda i, *a: ([S.op("GetItem", i=[i.args["item"] + base, 1])], True))
        plan.probe, plan.base_probe = numbered(600), numbered(500)
        self.assertEqual([plan._same(gift(0x100, n), gift(0x100, 107)) for n in (7, 8)], [True, False])

    def test_a_battle_that_only_stages_a_scene_stays_the_prs(self):
        with mock.patch.object(N.Finder, "parties", lambda self, i: [9, 9]):
            plan = self.plan(program(ins(0x100, "battle", 0x4D, cls="battle", pack=9), end(0x102)), script(S.op("Encount", i=[9])))
            for scene, swaps in ((False, [([("sc_e_1", 1)], "battle", [30009])]), (True, [])):
                plan.swaps = []
                plan.probe = NS(battle_parties=lambda pack: [30009], pack_formation=lambda pack: 612, battle_scene=lambda f: scene)
                plan._parties()
                self.assertEqual(plan.swaps, swaps)

    def test_a_question_has_its_own_answers(self):
        """A merchant's first talk and the later ones: two questions close together, whose "no" is the same goodbye."""
        ask = ins(0x102, "choice", cls="dialog", flow="choice", targets=[("choice", 0x110), ("choice", 0x120)])
        base = program(ins(0x100, "dialog", cls="dialog", dlg=1), ask, bit(0x110, 0x11), end(0x112), end(0x120))
        shop = script(S.op("Msg", s=["ONE"]), S.op("Select"), answer(0, 9), answer(1, 11), S.op("Msg", s=["TWO"]), S.op("Select"),
                      answer(1, 11), S.op("Exit"), S.op("Nop", label="shop"), flag(6), S.op("Nop", label="bye"), S.op("Exit"))
        with mock.patch.object(T, "dialog_keys", lambda: {1: ["ONE"]}), mock.patch.object(E, "dialog_key", lambda i: i.args["dlg"]):
            plan = self.plan(base, shop)
            question = next(r for r in plan._runs() if r.came is None)
            self.assertEqual(plan.finder.answers(ask, question, 1), {0: ("sc_e_1", 9), 1: ("sc_e_1", 11)})
            self.assertEqual(plan.finder.way_in(next(r for r in plan._runs() if r.came and r.came[1] == 1)), N.Spot("sc_e_1", 12, False, (11, None)))

    def test_an_npcs_event_by_a_line_it_opens_with(self):
        """Two openings by a flag, the first in a call; the line after one of them tells nothing."""
        base = program(test_bit(0x100, 0x20, True, 0x110), call(0x102, 0x800), ins(0x106, "dialog", cls="dialog", dlg=3), end(0x108),
                       ins(0x110, "dialog", cls="dialog", dlg=2), end(0x112), ins(0x800, "dialog", cls="dialog", dlg=1), end(0x802))
        base.code[0x102, "field"].size = 4
        self.assertEqual({i.args["dlg"] for i in N.first_lines(base, 0x100)}, {1, 2})
        self.assertEqual({i.args["dlg"] for i in N.first_lines(base, 0x100, lambda i: i.args["dlg"] != 1)}, {2, 3})
        scripts = {"sc_e_1": script(S.op("Msg", s=["ONE"])), "sc_e_2": script(S.op("ChangeScript", s=["sc_e_1"])),
                   "sc_e_3": script(S.op("Msg", s=["THREE"]))}
        with mock.patch.object(T, "dialog_keys", lambda: {1: ["ONE"], 2: ["TWO"], 3: ["THREE"]}), \
                mock.patch.object(E, "dialog_key", lambda i: i.args["dlg"]), \
                mock.patch.object(S, "index", lambda: dict.fromkeys(scripts, "")), mock.patch.object(S, "load", lambda n: scripts[n]), \
                mock.patch.object(N, "_tells", {}):
            self.assertEqual([N.tells(base, 0x100, name) for name in scripts], [True, False, False])

    def test_flags_the_pr_sets_later(self):
        base = program(bit(0x100, 0x10), bit(0x102, 0x11), wait(0x104), end(0x106))
        plan = self.plan(base, script(flag(6), S.op("Wait"), flag(5)))
        due = N.Natives._due(plan, NS(run=plan._runs()[0], at=3), N.Spot("sc_e_1", 2, False))
        self.assertEqual([(m["mnemonic"], m["operands"]["iValues"][0]) for m in due], [("SetFlag", 5)])

    def test_the_prs_own_flag_for_a_show_bit(self):
        base = program(bit(0x100, E.NPC_BITS[0], False), end(0x102))
        asks = script(branch(77, 1, 0), name="sc_map_1")
        with mock.patch.object(N, "_readers", None), mock.patch.object(S, "index", lambda: {"sc_map_1": ""}), \
                mock.patch.object(S, "load", lambda n: asks):
            plan = self.plan(base, script(flag(77)))
            self.assertEqual(N.twins(plan.comparison, plan.scene), {(E.NPC_BITS[0], False): ("SetFlag", "ScenarioFlag1", 77)})
            self.assertEqual(N.twins(plan.comparison, self.plan(base, script(flag(77), flag(78))).scene),
                             {(E.NPC_BITS[0], False): ("SetFlag", "ScenarioFlag1", 77)})      # nothing asks for 78


class Scripts(unittest.TestCase):
    def test_a_puppets_code_isnt_the_scenes_own_line(self):
        sc = script(S.op("SetPuppet", i=[1, 3]), S.op("Jump", i=[4]), flag(1), S.op("Nop", label="after"), flag(2))
        self.assertEqual([N.step(sc["Mnemonics"][k])[2] for k in sorted(N.main_line(sc)) if N.step(sc["Mnemonics"][k])], [2])

    def test_steps_follow_a_battles_script(self):
        scripts = {"a": script(S.op("Encount", i=[9], s=["sc_e_after"])), "sc_e_after": script(flag(3))}
        self.assertEqual(set(N.steps("a", scripts.get)), {("Encount", 9), ("SetFlag", "ScenarioFlag1", 3)})

    def test_the_other_answers_go_past_the_mods_steps(self):
        """The shop's answer runs on into the goodbye, where the mod's steps for "no" were put in."""
        shop = script(answer(0, 3), answer(1, 5), S.op("Nop", label="shop"), flag(7), S.op("Nop", label="bye"), flag(8), S.op("Exit"))
        ms = shop["Mnemonics"]
        back = S.append(shop, "mod_back", [flag(8), S.op("Jump", i=[6])])
        N.Natives()._past(shop, 5, None, back, back)
        ms[6] = S.op("Jump", i=[99])                    # (the mod's steps)
        self.assertEqual([ms[k]["operands"]["iValues"][2] for k in (1, 2)], [3, 5])
        block = ms[4]["operands"]["iValues"][0]
        self.assertEqual([(m["mnemonic"], m["operands"]["iValues"][0]) for m in ms[block + 1:block + 3]], [("SetFlag", 7), ("Jump", back)])

    def test_two_events_cant_change_one_instruction_two_ways(self):
        natives = N.Natives()
        natives.scripts["sc_e_1"] = script(S.op("Encount", i=[9]))
        plan = lambda party: NS(swaps=[([("sc_e_1", 1)], "battle", [party])], gone=[], adds=[])  # noqa: E731
        natives.apply(plan(20))
        self.assertIsNone(natives.clash(plan(20)))
        self.assertEqual(natives.clash(plan(21)), ("sc_e_1", 1))
        self.assertEqual(natives.scripts["sc_e_1"]["Mnemonics"][1]["operands"]["iValues"][0], 20)

    def test_a_battle_with_two_line_ups(self):
        natives = N.Natives()
        natives.scripts["sc_e_1"] = script(S.op("Encount", i=[66, 67]), S.op("Encount", i=[66, 67]), S.op("EncountBoss", i=[5, 15, 39]))
        for at, parties in ((1, [70, 70, 70, 71]), (2, [70]), (3, [6])):
            natives.apply(NS(swaps=[([("sc_e_1", at)], "battle", parties)], gone=[], adds=[]))
        self.assertEqual([m["operands"]["iValues"][:4] for m in natives.scripts["sc_e_1"]["Mnemonics"][1:4]],
                         [[70, 70, 70, 71], [70, 0, 0, 0], [6, 15, 39, 0]])      # (a boss's: its field and song)
        t = NS(battle_party=lambda pack, which=0: (None, {1: (9, 9), 2: (9, 8), 3: (9, None)}[pack][which]))
        self.assertEqual([T.Translator.battle_parties(t, pack) for pack in (1, 2, 3)], [[9], [9, 9, 9, 8], [9]])

    def test_the_banquets_rewards_begin_at_their_score(self):
        tests = {at: S.op("Branch", i=[2, number, 32], s=["ScenarioVariable", "≦", "imm"]) for at, number in N.ONE_OFF["sc_e_0506"].items()}
        scene = {"Mnemonics": [tests.get(k) or S.op("Nop") for k in range(33)]}
        with mock.patch.object(S, "load", lambda name: scene):
            got = N.Natives().script("sc_e_0506")["Mnemonics"]
        self.assertEqual([got[at]["operands"]["iValues"][1] for at in tests], [49, 66, 76, 89])
        self.assertEqual(scene["Mnemonics"][26]["operands"]["iValues"][1], 90)      # (the game's own copy stays)

    def test_a_removed_command_leaves_its_place(self):
        natives = N.Natives()
        natives.scripts["sc_e_1"] = script(flag(1), flag(2))
        natives.apply(NS(swaps=[], gone=[("sc_e_1", 1, None)], adds=[]))
        self.assertEqual([m["mnemonic"] for m in natives.scripts["sc_e_1"]["Mnemonics"]], ["Nop", "Nop", "SetFlag", "Exit"])

    def test_a_show_bit_and_the_prs_own_flag_for_it(self):
        class Base:
            battle_returns, prog = (), None

            def _targets(self, *a):
                return set()

            def instr(self, ins, sub, last):
                return [], True
        t = N.joining(Base)()
        t.twins = {(0x6C3, False): ("SetFlag", "ScenarioFlag2", 160)}
        t.prog = program()
        ops, on = t.instr(bit(0x100, 0x6C3, False), False, None)
        self.assertEqual(([(m["mnemonic"], m["operands"]["sValues"][0], m["operands"]["iValues"][0]) for m in ops], on),
                         ([("SetFlag", "ScenarioFlag2", 160)], True))
        self.assertEqual(t.instr(bit(0x100, 0x6C3, True), False, None), ([], True))


class RoomSongs(unittest.TestCase):
    """The song a room's entrance event picks."""
    ENTRANCE = program(test_bit(0x100, 0x20, True, 0x200), test_bit(0x102, 0x21, True, 0x110), ins(0x104, "song", song=7),
                       test_bit(0x106, 0x22, True, 0x108), end(0x108), ins(0x110, "song", song=9), end(0x112), end(0x200))

    def test_only_the_tests_a_song_depends_on(self):
        self.assertEqual(N.songs(self.ENTRANCE, 0x100), {((0x20, False), (0x21, False)): 7, ((0x20, False), (0x21, True)): 9,
                                                         ((0x20, True),): None})
        self.assertEqual(N.songs(self.ENTRANCE, 0x100, {0x20: False, 0x21: True}), {(): 9})

    def test_beside_vanillas(self):
        base = program(test_bit(0x100, 0x21, True, 0x104), ins(0x102, "song", song=7), end(0x104))
        self.assertEqual(N.room_songs(self.ENTRANCE, base, 0x100, 0x100, 1, 2, {0x20: False}),
                         [({0x21: False}, 7, 7), ({0x21: True}, 2, 9)])
        self.assertEqual(N.room_songs(self.ENTRANCE, base, None, None, 1, 2), [({}, 2, 1)])

    def test_single_tests_that_tell_the_songs(self):
        ways = [({1: False}, "a"), ({1: True, 2: False}, "b"), ({1: True, 2: True}, "c")]
        self.assertEqual(N.decisions(ways), ([(1, False, "a"), (2, False, "b")], "c"))
        self.assertEqual(N.decisions([({1: True}, "a"), ({}, "a")]), ([], "a"))
        self.assertIsNone(N.decisions([({1: False, 2: False}, "a"), ({1: True, 2: True}, "a"),
                                       ({1: False, 2: True}, "b"), ({1: True, 2: False}, "b")]))


class Recast(unittest.TestCase):
    """pr_script.recast: the same scene, played by other people."""

    def scene(self, layer="ev_e_1"):
        return script(S.op("SetEntities", s=[layer]), S.op("SetPuppet", i=[0, 7, 20]), S.op("SetPuppet", i=[0, 8, 30]))

    def layer(self, *people):
        who = lambda e, asset: {"id": e, "properties": [{"name": "entity_id", "value": e}, {"name": "asset_id", "value": asset}]}
        return {"layers": [{"objects": [who(e, a) for e, a in people]}]}

    def cast(self, doc):
        return [tuple(q["value"] for q in o["properties"]) for o in doc["layers"][0]["objects"]]

    def test_a_layer_of_the_scenes_own(self):
        was, doc = self.scene(), self.layer((7, 127), (8, 130))
        new, people = S.recast(was, "sc_mod_1", doc, {7: 122}, room_layers=("ev_e_1",))
        self.assertEqual((new["Name"], new["Mnemonics"][1]["operands"]["sValues"][0]), ("sc_mod_1", "ev_mod_1"))
        self.assertEqual(self.cast(people), [(7, 122), (8, 130)])
        self.assertEqual((was["Mnemonics"][1]["operands"]["sValues"][0], self.cast(doc)), ("ev_e_1", [(7, 127), (8, 130)]))

    def test_people_of_the_room_itself(self):
        """The default layer stays: a stand-in of its own, whom the copy moves."""
        new, people = S.recast(self.scene(), "sc_mod_1", self.layer((7, 127), (8, 130)), {7: 122})
        self.assertEqual(self.cast(people), [(5900, 122)])
        self.assertEqual([m["operands"]["iValues"][1] for m in new["Mnemonics"][2:4]], [5900, 8])

    def test_somebody_who_isnt_there(self):
        with self.assertRaises(ValueError):
            S.recast(self.scene(), "sc_mod_1", self.layer((8, 130)), {7: 122})


if __name__ == "__main__":
    unittest.main()
