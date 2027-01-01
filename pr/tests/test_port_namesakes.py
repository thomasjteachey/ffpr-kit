"""A party of the remaster's that fights another monster of the same name (port_encounters.namesakes), without game files."""
import collections
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import port_encounters as E  # noqa: E402

PARTY, FORMATION = 486, 485
SOLDIER, NAMESAKE, OTHER = 2, 378, 40                    # the remaster's rows; the SNES's monsters are one less


class Rows(dict):
    @property
    def rows(self):
        return self


def party(*monsters):
    return {f"monster{k}": str(monsters[k - 1] if k <= len(monsters) else 0) for k in range(1, 10)}


def port(changed, theirs, snes):
    """The port's party after namesakes(): theirs, the remaster's monsters; snes, the formation's; changed, the monster rows
    the mod gives other numbers."""
    maker = next(c for c in vars(E).values() if isinstance(c, type) and hasattr(c, "namesakes"))
    p = object.__new__(maker)
    van = bytearray(0x0F4000)
    mod = bytearray(van)
    for row in changed:
        mod[0x0F0000 + 32 * (row - 1)] = 99
    p.van, p.mod = types.SimpleNamespace(data=van), types.SimpleNamespace(data=mod)
    p.vmp, p.mp = Rows({PARTY: party(*theirs)}), Rows({PARTY: party(*theirs)})
    p.changed, p.stats = collections.defaultdict(set), collections.Counter()
    names = {SOLDIER: "guard", NAMESAKE: "guard", OTHER: "wolf"}
    table = types.SimpleNamespace(rows={k: {"mes_id_name": v, "monster_asset_id": v} for k, v in names.items()})
    with mock.patch.object(E.P, "Table", return_value=table), mock.patch.object(E.M, "monster", lambda e: e + 1), \
            mock.patch.object(E.M, "party_formation", return_value={PARTY: FORMATION}), \
            mock.patch.object(E, "formation", lambda rom, f: [(e, 0, 0) for e in snes]):
        p.namesakes()
    return [int(p.mp[PARTY][f"monster{k}"]) for k in range(1, len(theirs) + 1)], sorted(p.changed["monster_party"])


class Namesakes(unittest.TestCase):
    def test_the_monster_the_snes_fights_stands_there(self):
        got = port([SOLDIER], [SOLDIER] * 3, [NAMESAKE - 1] * 3)
        self.assertEqual(got, ([NAMESAKE] * 3, [PARTY]))

    def test_as_it_is_where_the_mod_changes_neither(self):
        self.assertEqual(port([], [SOLDIER] * 3, [NAMESAKE - 1] * 3), ([SOLDIER] * 3, []))

    def test_another_fight_stays_the_remasters(self):
        self.assertEqual(port([SOLDIER], [SOLDIER] * 2, [OTHER - 1] * 2), ([SOLDIER] * 2, []))
        self.assertEqual(port([SOLDIER], [SOLDIER] * 2, [NAMESAKE - 1] * 3), ([SOLDIER] * 2, []))


if __name__ == "__main__":
    unittest.main()
