"""The battles a random encounter group can give (port_encounters.pack_draws, set_draws): four, or sixteen;
and those of a group a scene names (event_groups)."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import port_encounters as E


def rom(*entries, pack=5):
    data = bytearray(E.PACKS + 8 * 256)
    for i, value in enumerate(entries):
        data[E.PACKS + 8 * pack + 2 * i] = value & 0xFF
        data[E.PACKS + 8 * pack + 2 * i + 1] = value >> 8
    return SimpleNamespace(data=bytes(data))


class PackDraws(unittest.TestCase):
    def setUp(self):
        # formation 203 has no monster
        p = patch.object(E, "formation", lambda r, f, include_hidden=False: [] if f == 203 else [(f % 7, 0, 0)])
        p.start()
        self.addCleanup(p.stop)

    def test_four(self):
        self.assertEqual(E.pack_draws(rom(10, 20, 20, 30), 5), [(10, 80), (20, 80), (20, 80), (30, 16)])

    def test_sixteen(self):
        draws = E.pack_draws(rom(*(0x8000 | f for f in (10, 20, 30, 40))), 5)
        self.assertEqual([f for f, _ in draws], [b + i for b in (10, 20, 30, 40) for i in range(4)])
        self.assertEqual([r for _, r in draws], [80] * 12 + [16] * 4)      # each group of four: 5/16 or 1/16 of 1024
        # one marked entry among plain ones keeps the four's odds
        mixed = E.pack_draws(rom(10, 0x8000 | 20, 30, 40), 5)
        self.assertEqual(mixed, [(10, 320), (20, 80), (21, 80), (22, 80), (23, 80), (30, 320), (40, 64)])

    def test_a_next_formation_without_monsters_is_not_fought(self):
        draws = E.pack_draws(rom(0x8000 | 200, 10, 20, 30), 5)
        self.assertEqual(draws, [(200, 320), (201, 320), (202, 320), (10, 960), (20, 960), (30, 192)])

    def test_the_rows_columns(self):
        row = {f"monster_set{k}{c}": "0" for k in range(1, 17) for c in ("", "_rate")}
        row.update({f"monster_set{k}_rate": str(r) for k, r in enumerate(E.SLOT_RATES, 1)})
        four = dict(row)
        E.set_draws(four, [(10, 80), (20, 80), (30, 80), (40, 16)], lambda f: 1000 + f)
        self.assertEqual([four[f"monster_set{k}"] for k in range(1, 6)], ["1010", "1020", "1030", "1040", "0"])
        many = dict(four)
        E.set_draws(many, [(f, 64) for f in range(16)], lambda f: 1000 + f)
        self.assertEqual((many["monster_set16"], many["monster_set16_rate"], many["monster_set1_rate"]), ("1015", "64", "64"))
        # back to four in a row that held sixteen: none of the old ones is left
        E.set_draws(many, [(10, 80), (20, 80), (30, 80), (40, 16)], lambda f: 1000 + f)
        self.assertEqual(many, four)

    def test_a_scenes_group(self):
        def event_rom(*entries):
            data = bytearray(E.EVENT_PACKS + 4 * 256)
            for i, value in enumerate(entries):
                data[E.EVENT_PACKS + 4 * 9 + 2 * i:E.EVENT_PACKS + 4 * 9 + 2 * i + 2] = value.to_bytes(2, "little")
            return SimpleNamespace(data=bytes(data))

        def drawn(*entries):
            made = SimpleNamespace(mod=event_rom(*entries), van=event_rom(20, 30), stats={}, log=lambda m: None,
                                   vmp=SimpleNamespace(rows={21: {}, 31: {}}), mp=SimpleNamespace(rows={21: "look 21", 31: "look 31"}),
                                   party_for=lambda f, row, alike: f"{f} {row}")
            return E.EncounterPorter.event_groups(made)
        with patch.object(E.M, "party_formation", lambda: {21: 20, 31: 30, 41: 40}):
            self.assertEqual(drawn(20, 30), {})
            self.assertEqual(E.LAST_EVENT_GROUPS, {})
            # the scene's own party stays one of its four; a formation the mod put there is another party with its look
            out = drawn(0x8000 | 20, 0x8000 | 29)
            self.assertEqual(out[21], [21, "21 look 21", "22 look 21", "23 look 21"])
            self.assertEqual(out[31], ["29 look 31", "30 look 31", "31 look 31", "32 look 31"])
            self.assertIs(E.LAST_EVENT_GROUPS, out)
            E.LAST_EVENT_GROUPS = {}


if __name__ == "__main__":
    unittest.main()
