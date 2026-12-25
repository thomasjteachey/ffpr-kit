"""tools/palette_swap.py and tools/ff6_palettes.py: a randomizer's palette rule as text, and what the remaster draws in each
of FF VI's SNES palettes.

  python -m unittest discover -s pr/tests -p "test_ff6_palettes.py"

The table's own check (pr/data/ff6_palette_use.json against the ROM and the remaster's tables) needs both; without them it
is skipped.
"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, os.pardir, "tools"))
import ff6_palettes as F  # noqa: E402
import palette_swap as S  # noqa: E402


class Text(unittest.TestCase):
    def test_short_forms(self):
        self.assertEqual(S.Swap.all(3, -40).text(), "swap:0:3-40")
        self.assertEqual(S.Swap.by_light({0: (1, 5), 93: (1, 5)}).text(), "swap:0:1+5")

    def test_places_between(self):
        """A brightness between two known ones takes the nearer one's rule."""
        by_light = S.Swap.by_light({10: (1, 0), 20: (2, 0)})
        self.assertEqual([by_light.rules[by_light.places[p]][0] for p in (0, 14, 16, 93)], [1, 1, 2, 2])
        self.assertEqual(len(by_light.text().split(":")[1]), 94)

    def test_too_many_rules_for_one_text(self):
        many = [S.Swap.by_hue({p: (p % 8, p)}) for p in range(12)]
        self.assertIs(S.merged(many), many[0])

    def test_hue(self):
        self.assertEqual(S.hue(30, 14, 3), 7)            # all apart
        self.assertEqual(S.hue(20, 20, 20), 0o70)        # all alike
        self.assertEqual(S.hue(0, 0, 0), 0o70)


class Use(unittest.TestCase):
    def test_what_is_named(self):
        colors = F.Colors()
        colors.field(24, "swap:0:1+0")
        colors.sheet("map217", "swap:0:2+0")
        colors.world("ruin", "swap:0:1+0")
        d = colors.data()
        self.assertEqual(len(d["grades"]), 2)            # one text, one name
        self.assertEqual(d["sheets"]["wmap_chip_001"], d["sheets"][colors.use["field"]["24"][0]])
        self.assertTrue(all(d["sheets"][name] == "" for name in F.OWN_COLORS))
        self.assertFalse(F.Colors())

    def test_up_to_date(self):
        try:
            import prdata as P
            made = F.text(F.build()) if os.path.exists(P.VANILLA_ROM) else None
        except (ImportError, OSError):
            made = None
        if made is None:
            self.skipTest("no vanilla ROM or remaster tables")
        with open(F.USE, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), json.loads(made), "ff6_palettes.py build")


if __name__ == "__main__":
    unittest.main()
