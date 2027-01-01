"""The boxes a mod's scenes have and the remaster's don't (tools/dialog_boxes.py), without the game's files."""
import collections
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import dialog_boxes as DB  # noqa: E402
import dialog_place as DP  # noqa: E402
import pr_script as S  # noqa: E402


def script(*ops):
    return {"Segments": [], "Mnemonics": [S.op(name, i=i, s=s, label=label) for name, i, s, label in
                          ((*o, *((), (), "")[len(o) - 1:]) for o in ops)]}


def play(sc, limit=60):
    """What the script does, in the order the game does it: a Jump [t] goes on at t + 1."""
    out, n, ms = [], 0, sc["Mnemonics"]
    for _ in range(limit):
        m = ms[n]
        if m["mnemonic"] == "Exit":
            return out
        if m["mnemonic"] == "Jump":
            n = m["operands"]["iValues"][0] + 1
            continue
        if m["mnemonic"] != "Nop":
            out.append(DB._said(m) or m["mnemonic"])
        n += 1
    raise AssertionError("the script doesn't end")


class Insert(unittest.TestCase):
    def test_boxes_come_around_their_line(self):
        sc = script(("Wait", (1,)), ("Msg", (), ("A",), "here"), ("Msg", (), ("B",)), ("Exit",))
        done, left = DB.insert(sc, {"A": {"before": ["BOX_1"], "after": ["BOX_2", "BOX_3"]}, "B": {"after": ["BOX_4"]}})
        self.assertEqual((done, left), (["BOX_1", "BOX_2", "BOX_3", "BOX_4"], []))
        self.assertEqual(play(sc), ["Wait", "BOX_1", "A", "BOX_2", "BOX_3", "B", "BOX_4"])
        self.assertEqual(sc["Mnemonics"][1]["label"], "here")          # (who jumps to the line still finds it)

    def test_a_box_for_one_member_of_the_party(self):
        sc = script(("Msg", (), ("A",)), ("Exit",))
        DB.insert(sc, {"A": {"after": ["BOX_1", "BOX_2"]}}, only={"BOX_2": 5})
        ms = sc["Mnemonics"]
        n = next(i for i, m in enumerate(ms) if m["mnemonic"] == "BranchByCharacter")
        self.assertEqual(ms[n]["operands"]["iValues"][:3], [6, 1, 0])      # (character 5 is the remaster's 6: not here -> past the box)
        self.assertEqual(DB._said(ms[n + 1]), "BOX_2")
        self.assertEqual(ms[n]["operands"]["iValues"][3], n + 2)
        self.assertEqual(ms[n + 2]["mnemonic"], "Nop")
        self.assertEqual([DB._said(m) for m in ms if DB._said(m)], ["A", "BOX_1", "BOX_2"])

    def test_nothing_comes_between_a_question_and_its_choices(self):
        sc = script(("Msg", (), ("Q",)), ("Select", (), ("C",)), ("Exit",))
        done, left = DB.insert(sc, {"Q": {"before": ["BOX_1"], "after": ["BOX_2"]}})
        self.assertEqual((done, left), (["BOX_1"], ["BOX_2"]))
        self.assertEqual(play(sc), ["BOX_1", "Q", "Select"])

    def test_a_line_said_twice(self):
        sc = script(("Msg", (), ("A",)), ("Wait", (1,)), ("Msg", (), ("A",)), ("Exit",))
        DB.insert(sc, {"A": {"after": ["BOX_1"]}})
        self.assertEqual(play(sc), ["A", "BOX_1", "Wait", "A", "BOX_1"])

    def test_a_script_without_the_lines_stays(self):
        sc = script(("Msg", (), ("A",)), ("Exit",))
        was = copy.deepcopy(sc)
        self.assertEqual(DB.insert(sc, {"Z": {"after": ["BOX_1"]}}), ([], []))
        self.assertEqual(sc, was)


def placed(pre, dmap, cha=None, unsaid=()):
    """A Placement over a few made-up lines (its own set-up reads the game's files)."""
    p = object.__new__(DP.Placement)
    p.turn_overrides, p.centered_widths, p.unsaid = {}, {}, set(unsaid)
    p.pre, p.dmap, p.option = pre, dmap, set()
    p.mode = {k: "plain" for k in pre}
    p.names = {k: (cha or {}).get(k, "") for k in pre}
    p.cha = {k: DP.speaker_key(v) for k, v in p.names.items()}
    p.jp = {d: ["x"] * (1 + max(b for k, (e, a, b, *_) in dmap.items() if e == d)) for d, *_ in dmap.values()}
    p.by_dlg = collections.defaultdict(list)
    for k, (d, a, b, *_) in dmap.items():
        p.by_dlg[d].append((a, b, k))
    return p


class Voices(unittest.TestCase):
    KEYS = ("E1_00_001_a_01", "E1_00_001_a_02")

    def shown(self, text, names=("Owner", "Owner"), van="", lines=2):
        keys = self.KEYS[:lines]
        p = placed({k: "The remaster's own words" for k in keys}, {k: [7, n, n, 1.0, "jp"] for n, k in enumerate(keys)}, dict(zip(keys, names)))
        p.touch, p.instead, p.said, p.speakers, p.turn_overrides, p._van = {}, {}, {}, {}, {}, {7: van}
        if lines == 1:
            p.jp = {7: ["x"]}
        caps = {7: text}
        got = p.lines(caps, collections.Counter())
        add, hide = p.boxes(caps, got)
        return p, caps, got, [(k, side, j) for k, side, d, j in add], hide

    def test_a_box_has_one_speaker(self):
        text = "Owner: It's mine!<EOP><A8>: You've had enough of it_<EOP>Owner: One last time!<EOP><A8>: No!"
        p, caps, got, add, _ = self.shown(text, lines=1)
        self.assertEqual(got, {self.KEYS[0]: ["It's mine!"]})
        self.assertEqual(add, [(self.KEYS[0], "after", 1), (self.KEYS[0], "after", 2), (self.KEYS[0], "after", 3)])

    def test_the_mods_name_on_the_box(self):
        p, caps, got, _, _ = self.shown("Leeroy: I am Leeroy!", van="GUNGHO: I am Gungho!", lines=1)
        self.assertEqual(p.plates(caps, got), {self.KEYS[0]: "Leeroy"})
        p, caps, got, _, _ = self.shown("<A5>: There are a lot of them.", names=("",), lines=1)
        self.assertEqual(p.plates(caps, got), {self.KEYS[0]: DP.NAMES[5]})
        # (the original's own word for them: the remaster's translation of it stays; and a name already right)
        p, caps, got, _, _ = self.shown("Trooper: Halt, you!", names=("Soldier",), van="TROOPER: Halt!", lines=1)
        self.assertEqual(p.plates(caps, got), {})
        p, caps, got, _, _ = self.shown("Owner: Halt, you!", lines=1)
        self.assertEqual(p.plates(caps, got), {})


class Captions(unittest.TestCase):
    def test_a_short_centered_line_takes_the_mods_words(self):
        pre = {"E1_00_001_a_01": "<CT>Hold it right there!", "E1_00_001_a_02": "<CT>Z", "E1_00_001_a_03": "<CT>10 soldiers",
               "E1_00_001_a_04": "<CT>Two years later...", "E1_00_001_a_05": "<CT>Dad!!!"}
        p = placed(pre, {k: [7 + n, 0, 0, 1.0, "jp"] for n, k in enumerate(pre)})
        p.touch, p.mode = {}, {k: DP.mode_of(v) for k, v in pre.items()}
        was = {7: "WAIT!", 8: "y", 9: "10 soldiers", 10: "Two years later_", 11: "Dad!"}
        caps = {7: "Just a damn minute!", 8: "v", 9: "10", 10: "Two  years later_", 11: "<A4>: Here we go!"}
        self.assertEqual(p.captions(caps, was, set(caps), collections.Counter()),
                         {"E1_00_001_a_01": ["Just a damn minute!"], "E1_00_001_a_03": ["10"]})
        self.assertEqual(p.captions(caps, was, set(), collections.Counter()), {})       # (another scene says it now)

    def test_a_sign_in_capitals_is_no_single_letter(self):
        p = placed({"E1_00_001_a_01": "<CT>HERE LIES DARILL"}, {"E1_00_001_a_01": [7, 0, 0, 1.0, "jp"]})
        p.touch, p.mode = {}, {k: DP.mode_of(v) for k, v in p.pre.items()}
        self.assertEqual(p.captions({7: "R.I.P. DARYL"}, {7: "DARYL SLEEPS HERE"}, {7}, collections.Counter()),
                         {"E1_00_001_a_01": ["R.I.P. DARYL"]})

    def test_speech_in_a_notices_place_is_a_box_and_the_notice_goes(self):
        pre = {"E1_00_001_a_01": "<CT>Obtained X-Potion!<P>\\n<CT>Obtained Elixir!", "E1_00_002_a_01": "<CT>Take it along?",
               "E1_00_002_a_02": "What now?", "E1_00_003_a_01": "<CT>He purged his mind."}
        p = placed(pre, {"E1_00_001_a_01": [7, 0, 1, 1.0, "jp"], "E1_00_002_a_02": [8, 0, 0, 1.0, "jp"],
                         "E1_00_002_a_01": [8, 1, 1, 1.0, "jp"], "E1_00_003_a_01": [9, 0, 0, 1.0, "jp"]})
        p.touch, p.instead, p.said, p.speakers = {}, {}, {}, {}
        p.mode = {k: DP.mode_of(v) for k, v in pre.items()}
        was = {7: "[X-Potion]!<EOP>\n[Elixir]!", 8: "What now?<EOP>\nTake it?", 9: "His soul cleared itself."}
        caps = {7: "<A1>: Here, I didn't use this.", 8: "<A4>: What now?<EOP>\n<A4>: Take it?",
                9: "<A2>: I must believe!<EOP>\n Got [Sword]"}
        lines = p.captions(caps, was, set(caps), collections.Counter())
        self.assertEqual(p.spoken, {"E1_00_001_a_01": 7, "E1_00_003_a_01": 9})      # (8: a line beside it says the dialogue)
        add, hide = p.boxes(caps, lines)
        self.assertEqual(add, [("E1_00_001_a_01", "after", 7, 0), ("E1_00_003_a_01", "after", 9, 0)])
        self.assertEqual(hide, {"E1_00_001_a_01", "E1_00_003_a_01"})


class Boxes(unittest.TestCase):
    def shown(self, p, caps, **how):
        lines = p.lines(caps, collections.Counter())
        add, hide = p.boxes(caps, lines, **how)
        return lines, add, hide

    def test_a_line_that_says_the_dialogue_before_gets_its_own_after_it(self):
        pre = {"E1_00_001_a_01": "How does that say gentleman?", "E1_00_001_a_02": "What did you say!?"}
        p = placed(pre, {"E1_00_001_a_01": [7, 0, 0, 1.0, "jp"], "E1_00_001_a_02": [8, 0, 0, 1.0, "jp"]},
                   {"E1_00_001_a_01": "(EDGAR)", "E1_00_001_a_02": "(ROCK)"})
        lines, add, _ = self.shown(p, {7: "<A4>: How does that say gentleman?<EOP>\n<A1>: You're a tool.", 8: "<A4>: At least I'm no thief."})
        self.assertEqual(lines["E1_00_001_a_02"], ["You're a tool."])
        self.assertEqual(add, [("E1_00_001_a_02", "after", 8, 0)])

    def test_a_turn_no_line_says_becomes_a_box(self):
        pre = {"E1_00_001_a_01": "You will?", "E1_00_001_a_02": "I will."}
        p = placed(pre, {"E1_00_001_a_01": [7, 0, 0, 1.0, "jp"], "E1_00_001_a_02": [8, 0, 0, 1.0, "jp"]},
                   {"E1_00_001_a_01": "(EDGAR)", "E1_00_001_a_02": "(EDGAR)"})
        p.jp[7] = ["x", "y"]
        lines, add, _ = self.shown(p, {7: "<A4>: You will?<EOP>\n<A5>: Of course.", 8: "<A4>: Good."})
        self.assertEqual(add, [("E1_00_001_a_01", "after", 7, 1)])
        self.assertEqual(DB.texts({7: "<A4>: You will?<EOP>\n<A5>: Of course."}, add), {"BOX_0007_01": ["(MASH)", "Of course."]})

    def test_a_reply_comes_between_the_halves_of_a_speech(self):
        # (one line of the remaster's for what the mod's speaker says before and after somebody else)
        pre = {"E1_00_001_a_01": "They've found us!", "E1_00_001_a_02": "Right."}
        p = placed(pre, {"E1_00_001_a_01": [7, 0, 0, 1.0, "jp"], "E1_00_001_a_02": [8, 0, 0, 1.0, "jp"]},
                   {"E1_00_001_a_01": "Banon", "E1_00_001_a_02": "(EDGAR)"})
        p.turn_overrides = {"E1_00_001_a_01": [0, 2]}
        p.jp[7] = ["x", "y", "z"]
        caps = {7: "Banon: They've found us!<EOP>\n<A4>: What of the town?<EOP>\nBanon: We are doomed.<EOP>\nAll of us.", 8: "<A4>: Right."}
        lines, add, _ = self.shown(p, caps)
        self.assertEqual(lines["E1_00_001_a_01"], ["They've found us!"])
        self.assertEqual(add, [("E1_00_001_a_01", "after", 7, 1), ("E1_00_001_a_01", "after", 7, 2), ("E1_00_001_a_01", "after", 7, 3)])
        self.assertEqual(DB.texts(caps, add, p.named)["BOX_0007_03"], ["Banon", "All of us."])

    def test_a_line_inside_a_dialogue_that_says_none_of_it_is_hidden(self):
        pre = {"E1_00_001_a_01": "A chat with an esper.", "E1_00_001_a_02": "With an esper!?", "E1_00_001_a_03": "It may wake up.", "E1_00_001_a_04": "Esper?",
               "E1_00_001_a_05": "Yes."}
        p = placed(pre, {"E1_00_001_a_01": [7, 0, 0, 1.0, "jp"], "E1_00_001_a_03": [7, 1, 1, 1.0, "jp"], "E1_00_001_a_05": [7, 2, 2, 1.0, "jp"]},
                   {"E1_00_001_a_01": "Banon", "E1_00_001_a_02": "(ROCK)", "E1_00_001_a_03": "Banon", "E1_00_001_a_04": "(TINA)", "E1_00_001_a_05": "(EDGAR)"})
        p.turn_overrides = {"E1_00_001_a_01": [0], "E1_00_001_a_03": [1], "E1_00_001_a_05": [3]}
        lines, add, hide = self.shown(p, {7: "Banon: A chat with an esper.<EOP>\nBanon: It may wake up.<EOP>\n<A0>: _<EOP>\n<A4>: Yes."})
        self.assertEqual((add, hide), ([], {"E1_00_001_a_02"}))
        self.assertEqual(lines["E1_00_001_a_04"], ["..."])             # (its speaker's turn, though it is only dots)

    def test_the_rest_of_a_dialogue_the_mod_made_shorter_is_hidden(self):
        pre = {"E1_00_001_a_01": "That's odd...", "E1_00_001_a_02": "There aren't any guards...", "E1_00_001_a_03": "Let's go."}
        p = placed(pre, {"E1_00_001_a_01": [7, 0, 0, 0.57, "order"], "E1_00_001_a_02": [7, 1, 1, 0.55, "order"], "E1_00_001_a_03": [8, 0, 0, 1.0, "jp"]},
                   dict.fromkeys(pre, "(TINA)"))
        p.turn_overrides = {"E1_00_001_a_02": []}
        _, _, hide = self.shown(p, {7: "<A0>: That's odd_ <D>where are the soldiers?", 8: "<A0>: Let's get this over with."})
        self.assertEqual(hide, {"E1_00_001_a_02"})

    def test_the_last_of_several_lines_the_mod_left_out_is_hidden_too(self):
        pre = {"E1_00_001_a_01": "I'm not gonna cry!", "E1_00_001_a_02": "I'll be good!", "E1_00_001_a_03": "Don't forget, you promised!", "E1_00_001_a_04": "Thank you."}
        p = placed(pre, {"E1_00_001_a_01": [7, 0, 0, 1.0, "jp"], "E1_00_001_a_02": [7, 1, 1, 0.67, "order"],
                         "E1_00_001_a_03": [7, 2, 2, 0.38, "order"], "E1_00_001_a_04": [8, 0, 0, 1.0, "jp"]})
        p.turn_overrides = {"E1_00_001_a_02": [], "E1_00_001_a_03": []}
        _, _, hide = self.shown(p, {7: "I'm not gonna cry!", 8: "Thank you."})
        self.assertEqual(hide, {"E1_00_001_a_02", "E1_00_001_a_03"})

    def test_a_line_whose_dialogue_is_an_items_notice_is_hidden(self):
        pre = {"E1_00_001_a_01": "I want you to have this.", "E1_00_001_a_02": "<CT>Obtained Gauntlet!"}
        p = placed(pre, {"E1_00_001_a_01": [7, 0, 0, 1.0, "jp"]})
        p.mode["E1_00_001_a_02"] = "obtained"
        self.assertEqual(self.shown(p, {7: "Got [Safety Glove]"})[2], {"E1_00_001_a_01"})

    def test_a_gift_no_notice_tells_takes_the_line_it_hides(self):
        pre = {"E1_00_001_a_01": "Those are all the treasures!", "E1_00_001_a_02": "Let's go."}
        dmap = {"E1_00_001_a_01": [7, 0, 0, 1.0, "jp"], "E1_00_001_a_02": [7, 1, 1, 1.0, "jp"]}
        caps = {7: "Got [Tear]<EOP>\n<A6>: That makes sense."}
        lines, _, hide = self.shown(placed(pre, dmap), caps)
        self.assertEqual((lines["E1_00_001_a_01"], hide), (["Obtained Tear!"], set()))
        p = placed(pre, dmap, {"E1_00_001_a_01": "Bob"})
        lines = self.shown(p, caps)[0]
        self.assertEqual(p.plates(caps, lines).get("E1_00_001_a_01"), "")          # (the box was Bob's)

    def test_a_line_nothing_says_takes_no_turn(self):
        # (the touch screen's wording of an explanation: the said one has it all)
        pre = {"E1_00_999_a_02": "Tap the button. Defeat him!", "E1_00_999_a_03": "Press the button. Defeat him!"}
        dmap = {"E1_00_999_a_02": [7, 0, 1, 1.0, "jp"], "E1_00_999_a_03": [7, 0, 1, 1.0, "jp"]}
        p = placed(pre, dmap, unsaid=["E1_00_999_a_02"])
        p.jp = {7: ["x", "y"]}
        lines, add, _ = self.shown(p, {7: "Press it.<EOP>\nDefeat him!"})
        self.assertEqual(lines["E1_00_999_a_03"], ["Press it.", "Defeat him!"])
        self.assertEqual(add, [])

    def test_a_line_the_scene_lost_goes_beside_the_next_one(self):
        pre = {"E1_00_318_a_01": "Now we've got her!", "E1_00_318_a_02": "Wonderful..."}
        dmap = {"E1_00_318_a_01": [49, 0, 0, 1.0, "jp"], "E1_00_318_a_02": [50, 0, 0, 1.0, "jp"]}
        caps = {49: "Now we've got her!", 50: "Bob: Great_"}
        p = placed(pre, dmap, {"E1_00_318_a_01": "Guard"}, ["E1_00_318_a_01"])
        _, add, _ = self.shown(p, caps)
        self.assertEqual(add, [("E1_00_318_a_02", "before", 49, 0)])
        self.assertEqual(DB.texts(caps, add, p.named), {"BOX_0031_00": ["Guard", "Now we've got her!"]})
        self.assertEqual(self.shown(p, caps, heard={50})[1], [])                 # (no scene of the mod's says it)
        p = placed({**pre, "E1_00_318_a_01": "Now!<WAIT04><AUTO_P>"}, dmap, unsaid=["E1_00_318_a_01"])
        self.assertEqual(self.shown(p, caps)[1], [])                             # (a scene that runs by the clock)

    def test_a_line_given_to_somebody_else_is_said_by_them(self):
        pre = {"E1_00_180_a_02": "People want power.", "E1_00_180_a_03": "I wanted you to teach me.", "E1_00_180_a_04": "That's a nasty wound!"}
        dmap = {k: [7 + n, 0, 0, 1.0, "jp"] for n, k in enumerate(pre)}
        who = {"E1_00_180_a_02": "Terra", "E1_00_180_a_03": "Terra", "E1_00_180_a_04": "Locke"}
        caps = {7: "Terra: People want power.", 8: "Celes: I don't know any more.<EOP>\nLocke: Celes_ I-", 9: "Locke: You're hurt!"}
        p = placed(pre, dmap, who)
        lines, add, hide = self.shown(p, caps)
        self.assertNotIn("E1_00_180_a_03", lines)
        self.assertEqual(add, [("E1_00_180_a_04", "before", 8, 0), ("E1_00_180_a_04", "before", 8, 1)])
        self.assertEqual(hide, {"E1_00_180_a_03"})
        caps[8] = "Celes: What now?<EOP>\nCeles: Shall we?\n<C> Yes\n<C> No"      # (a question stays with its choice)
        self.assertEqual(self.shown(p, caps)[1:], ([], set()))

    def test_answers_keep_the_branches_of_the_scene(self):
        p = placed({}, {})
        p._van = {7: "<C> (Find the Floating Continent)<C> (Lift-off)<C> (Not just yet)", 8: "<C> Yes<C> No", 9: "<C> Fight on<C> Run"}
        self.assertEqual(p.as_asked(7, ["Lift off", "Go to the Floating Continent", "Do nothing"]), ["Go to the Floating Continent", "Lift off", "Do nothing"])
        self.assertEqual(p.as_asked(8, ["No", "Yes"]), ["Yes", "No"])
        self.assertEqual(p.as_asked(9, ["Run away", "Stay"]), ["Run away", "Stay"])      # (one word alike says nothing of the other)

    def test_a_yes_no_window_takes_the_mods_own_answers(self):
        said = {"E1_00_431_c_01": "No", "E1_00_431_c_02": "Yes", "E2_00_145_c_01": "Yes", "E2_00_145_c_02": "No"}
        sc = script(("Msg", (), ("E1_00_431_a_01",)), ("Select", (0, 0, 1)), ("Branch", (0, 0, 5), ("MessageSelection", "=", "imm")), ("Exit",))
        self.assertEqual(DB.named_answers(sc, {"E1_00_431_c_01": ["(Stay)"], "E1_00_431_c_02": ["(Jump)"]}, said), ["E1_00_431_a_01"])
        ask, branch = (m["operands"] for m in sc["Mnemonics"][1:3])
        self.assertEqual((ask["sValues"][:3], branch["iValues"][:3]), (["E1_00_431_c_01", "E1_00_431_c_02", ""], [0, 1, 5]))
        sc = script(("Msg", (), ("E2_00_145_a_01",)), ("Select",), ("Branch", (0, 0, 5), ("MessageSelection", "=", "imm")), ("Exit",))
        self.assertEqual(DB.named_answers(sc, {"E2_00_145_c_01": ["Yes"], "E2_00_145_c_02": ["No"]}, said), [])
        self.assertEqual(DB.named_answers(sc, {"E2_00_145_c_01": ["Geshtal"], "E2_00_145_c_02": ["Gestahl"]}, said), ["E2_00_145_a_01"])
        self.assertEqual(sc["Mnemonics"][2]["operands"]["iValues"][:3], [0, 0, 5])


class PartyOnly(unittest.TestCase):
    """A script: an everyday line, "who is in the party", a jump past the next line when number 11 isn't, that line, the end."""
    def read(self, ask, test=(0x1AB, False)):
        from types import SimpleNamespace as Row
        row = lambda off, name, size=1, flow="next", targets=(), **args: ((off, "field"), Row(  # noqa: E731
            off=off, name=name, size=size, flow=flow, targets=targets, args=args, next_mode="field"))
        code = dict([row(0, "dialog", 3, dlg=7), row(3, ask), row(4, "if", 6, "cond", [("cond", 13)], bits=[test], event=13),
                     row(10, "dialog", 3, dlg=8), row(13, "return", flow="end")])
        was, DB._code = DB._code, lambda data: code
        try:
            return DB.party_only(b"")
        finally:
            DB._code = was

    def test_a_line_passed_over_without_the_character(self):
        self.assertEqual(self.read("case_party"), {8: 11})

    def test_another_question_is_no_party_member(self):
        self.assertEqual(self.read("case_leader"), {})
        self.assertEqual(self.read("case_party", (0x0B4, False)), {})
        self.assertEqual(self.read("case_party", (0x1AB, True)), {})


class EitherOr(unittest.TestCase):
    """The original says 7 and then 8; the mod asks first, and says one of them."""
    def read(self, mod_too=False):
        from types import SimpleNamespace as Row
        row = lambda off, name, size=1, flow="next", targets=(), **args: ((off, "field"), Row(  # noqa: E731
            off=off, name=name, size=size, flow=flow, targets=targets, args=args, next_mode="field"))
        van = dict([row(0, "dialog", 3, dlg=7), row(3, "if", 6, "cond", [("cond", 12)], bits=[(5, True)], event=12),
                    row(9, "dialog", 3, dlg=8), row(12, "return", flow="end")])
        mod = dict([row(0, "if", 6, "cond", [("cond", 10)], bits=[(5, True)], event=10), row(6, "dialog", 3, dlg=8),
                    row(9, "return", flow="end"), row(10, "dialog", 3, dlg=7), row(13, "return", flow="end")])
        was, DB._code = DB._code, lambda data: {b"van": van, b"mod": van if mod_too else mod}[data]
        try:
            return DB.either_or(b"van", b"mod")
        finally:
            DB._code = was

    def test_the_mod_says_one_or_the_other(self):
        self.assertEqual(self.read(), {(7, 8)})
        self.assertEqual(self.read(mod_too=True), set())

    def test_the_question_comes_before_the_first_line(self):
        for flag, want in ((0, ["B"]), (1, ["A"])):
            sc = {"Mnemonics": [S.label("Main"), S.op("Msg", s=["A"]), S.op("Branch", i=[105, 1, 4], s=["ScenarioFlag2", "=", "imm"]),
                                S.op("Msg", s=["B"]), S.label("End"), S.op("Exit")], "Segments": []}
            self.assertEqual(DB.part(sc, {("A", "B")}), ["A"])
            ms, n, out = sc["Mnemonics"], 0, []
            for _ in range(30):
                m = ms[n]
                if m["mnemonic"] == "Exit":
                    break
                if m["mnemonic"] == "Msg":
                    out.append(m["operands"]["sValues"][0])
                if m["mnemonic"] == "Jump":
                    n = m["operands"]["iValues"][0]
                elif m["mnemonic"] == "Branch" and flag:
                    n = m["operands"]["iValues"][2]
                n += 1
            self.assertEqual(out, want)

    def test_a_line_with_no_question_after_it_stays(self):
        sc = {"Mnemonics": [S.op("Msg", s=["A"]), S.op("Msg", s=["B"]), S.op("Exit")], "Segments": []}
        self.assertEqual(DB.part(sc, {("A", "B")}), [])


class Heard(unittest.TestCase):
    def test_the_dialogue_commands_of_the_event_code(self):
        rom = bytearray(0x0CE610)
        rom[0x0A0010:0x0A0013] = bytes((0x4B, 0x31, 0x80))          # dialogue 0x31, the window at the bottom
        rom[0x0B0000:0x0B0003] = bytes((0x48, 0x05, 0x41))
        heard = DB.heard(rom)
        self.assertTrue({0x31, 0x105, DP.M.BATTLE + 3} <= heard)
        self.assertNotIn(0x32, heard)

    def test_a_question_the_scene_has_no_line_for(self):
        def scene(*ops):
            return {"Mnemonics": [S.op("Msg", s=[x]) if isinstance(x, str) else S.op("Select", s=x) for x in ops], "Segments": []}
        ask, told = {"c_02": {"before": ["BOX_1"]}, "x_c_02": {"before": ["BOX_1"]}}, {"A": ["Keep reading?"], "B": ["Dear diary"], "BOX_1": "Keep reading?"}
        def shown(sc):
            ms, n, out = sc["Mnemonics"], 0, []
            while n < len(ms) and len(out) < 9:
                if ms[n]["mnemonic"] == "Jump":
                    n = ms[n]["operands"]["iValues"][0]
                elif ms[n]["mnemonic"] in ("Msg", "Select"):
                    out.append(ms[n]["operands"]["sValues"][0])
                n += 1
            return out
        for ops, want in (([["c_01", "c_02"], "Z"], ["BOX_1", "c_01", "Z"]), (["B", ["c_01", "c_02"], "Z"], ["B", "BOX_1", "c_01", "Z"]),
                          (["A", ["c_01", "c_02"], "Z"], ["A", "c_01", "Z"]), (["A", "x_c_02", "Z"], ["A", "x_c_02", "Z"]),
                          (["B", "x_c_02", "Z"], ["B", "BOX_1", "x_c_02"])):
            sc = scene(*ops)
            DB.insert(sc, ask, told)
            self.assertEqual(shown(sc)[:len(want)], want)

    def test_a_message_in_the_place_of_another(self):
        was = {2: {1}, 3: {2}, 7: {3}}                                     # 1 2 3 7
        self.assertEqual(DB._stand_ins(was, {5: {1}, 3: {5}, 7: {3}}), {(1, 2): 5})          # 1 5 3 7
        self.assertEqual(DB._stand_ins(was, {5: {1}, 2: {5}, 3: {2}, 7: {3}}), {})           # 1 5 2 3 7: one more


if __name__ == "__main__":
    unittest.main()
