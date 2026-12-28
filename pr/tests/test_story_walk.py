"""tools/story_walk.py: a stretch of the story played on the game's files."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import prdata as P  # noqa: E402
import script_machine as M  # noqa: E402
import story_walk as SW  # noqa: E402
from pr_script import label, op  # noqa: E402

GAME = os.path.exists(os.path.join(P.MASTER, "script.csv"))


def ground(*rows):
    """A room of one floor: '.' free, '#' wall."""
    return SW._Room({"layers": [{"type": "tilelayer", "name": "GroundCollision", "width": len(rows[0]), "height": len(rows),
                                 "data": [int(c == "#") for r in rows for c in r]}]}, {})


class Walk(SW.StoryWalk):
    """The walk over scripts of the test's own, in one room."""

    def __init__(self, scripts, room=None):
        self.files, self.world, self.opened, self.won, self.closed, self.maps = None, set(), {}, {7: [40]}, set(), {}
        self.instead, self.log, self.visited, self.people = (lambda at: ()), (lambda *a: None), set(), {"ロック": 2, "カイエン": 3}
        self.problems, self._made, self._ground = SW.collections.Counter(), scripts, room or ground("....", "....", "....")

    def script(self, name, room=None):
        ops = self._made.get(name)
        return ops and {"Name": name, "Mnemonics": [label("Main"), *ops]}

    def doc(self, room, name):
        return {"route_instruction_5": {"instruction_list": [{"instruction_type": 1, "cellx": x, "celly": y} for x, y in ((1, 0), (1, 2))]}
                }.get(name)

    def room(self, name, layers, people):
        return self._ground


class Shown(Walk):
    """A room of which the game shows only a part."""
    def __init__(self):
        super().__init__({})
        self._rooms = {}

    def doc(self, room, name):
        tile = lambda kind, x, y, w=1, h=1: {"x": 16 * x, "y": 16 * y, "width": 16 * w, "height": 16 * h,  # noqa: E731
                                             "properties": [{"name": "object_type", "value": kind}]}
        return {"collision": {"layers": []}, "entity_default": {"layers": [
            {"type": "objectgroup", "name": "GroundObject", "objects": [tile(27, 36, 2, 25, 24), tile(0, 44, 20)]}]}}.get(name)

    room = SW.StoryWalk.room


def start(cell=(1, 0, 0)):
    st = M.State()
    st.party, st.roster = [1], {1}
    return SW.At(st, "Room", cell)


class Scenes(unittest.TestCase):
    def test_a_cell_as_the_game_counts_it(self):
        self.assertEqual(Shown().room("Room", (), {}).in_game(44, 20), (8, 18))

    def test_where_a_scene_leaves_people(self):
        w = Walk({"sc": [op("SetPuppet", i=[0, 8, 5]), op("SetPuppet", i=[1, SW.PARTY, 9]), op("Exit"), op("Nop"),
                         label("a"), op("SetPos", i=[3, 1]), op("Move", i=[2, 1]), op("Exit"),
                         label("b"), op("SetPos", i=[0, 0, 0, 1, 8]), op("Move", i=[3, 2]), op("Lerp", i=[1, 2, 3]), op("Hide"), op("Exit")]})
        at, _, played = w.scene(start(), "sc")
        self.assertEqual((played, at.people[8][0], at.cell), ([("Room", "sc")], (3, 2), (2, 1, 2)))

    def test_who_comes_and_goes_and_what_a_fight_brings(self):
        w = Walk({"sc": [op("SysCall", s=["メンバー加入：ロック"]), op("SysCall", s=["控えに移動：カイエン"]), op("Encount", i=[7], s=["after"])],
                  "after": [op("SysCall", s=["メンバー離脱：ロック"]), op("Exit")]})
        at, _, _ = w.scene(start(), "sc")
        self.assertEqual((at.state.party, at.state.roster, at.state.get("ScenarioFlag1", 40)), ([1], {1, 3}, 1))

    def test_a_question_asked_until_the_answer_is_yes(self):
        w = Walk({"sc": [label("again"), op("Select", s=["No", "Yes"]), op("Branch", i=[0, 0, 1], s=["MessageSelection", "＝", "imm"]),
                         op("SetFlag", i=[3], s=["ScenarioFlag1"]), op("Exit")]})
        self.assertEqual(w.scene(start(), "sc")[0].state.get("ScenarioFlag1", 3), 0)
        self.assertEqual(w.scene(start(), "sc", answers=[0, 1])[0].state.get("ScenarioFlag1", 3), 1)

    def test_a_route_is_walked_up_and_down_or_once(self):
        w = Walk({"sc": [op("AssignMoveRoute", i=[8, 5, 1]), op("AssignMoveRoute", i=[9, 5]), op("Exit")]})
        at, _, _ = w.scene(start(), "sc")
        self.assertEqual((at.people[8][2], at.people[9][0]), (((1, 0), (1, 1), (1, 2)), (1, 2)))


class Patrols(unittest.TestCase):
    def reach(self, rows, beat, cell=(1, 0, 0)):
        room = ground(*rows)
        return {c[1:] for c in Walk({}, room)._past(room, start(cell), [(1, x, y) for x, y in beat])}

    def test_a_guard_shuts_a_narrow_way_wherever_he_is(self):
        self.assertEqual(self.reach((".....", "#.###", "#.###", "....."), ((1, 1), (1, 2))) & {(0, 3), (4, 3)}, set())

    def test_there_is_a_way_past_him_where_there_is_room(self):
        self.assertIn((4, 3), self.reach((".....", "#..##", "#..##", "....."), ((1, 1), (1, 2))))


@unittest.skipUnless(GAME, "needs the game's files (pr/vanilla)")
class Game(unittest.TestCase):
    def test_from_the_new_game_to_the_castle_in_the_desert(self):
        w = SW.StoryWalk(world=["Map_10010"])
        at, _, _ = w.scene(M.State(), "sc_e_0001_0", "Map_20010")
        way, at = w.play(at, lambda at: at.state.get("ScenarioFlag1", 21), limit=200)
        scenes = [s for _, s in way]
        self.assertLess(scenes.index("sc_e_0002"), scenes.index("sc_e_0012"))
        self.assertEqual(scenes[-1], "sc_e_0033")


if __name__ == "__main__":
    unittest.main()
