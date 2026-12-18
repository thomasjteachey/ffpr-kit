"""port_tools: a tool that casts a spell takes the spell's accuracy, and 255 when the spell can't miss
(content flag 1). An item has no content flags, so CalcExecuteFF6.MagicExecution would roll the
spell's accuracy against the target's magic evasion: a mod's Mana Battery (accuracy 100) missed
allies, shown as "0 MP" (Deck, BNW, 2026-12-16 and 12-18). Offline, seconds; the check against a
ported mod's tables skips without them (FF6PR_PORT_MASTER = a port's .../Serial/Data/Master).

    .venv/Scripts/python -m unittest tests.test_port_tools -v
"""
import csv
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import port_tools as T  # noqa: E402

GROUPS = [{"id": "1", "group_id": "2", "content_flag_id": "2"},
          {"id": "2", "group_id": "11", "content_flag_id": "5"},
          {"id": "3", "group_id": "11", "content_flag_id": "1"}]


class SpellAccuracy(unittest.TestCase):
    def test_cant_miss_spell_gives_255(self):
        a = {"content_flag_group_id": "11", "accuracy_rate": "100"}
        self.assertTrue(T.cant_miss({"content_flag_group": GROUPS}, a))
        self.assertEqual(T.spell_accuracy({"content_flag_group": GROUPS}, a), 255)

    def test_other_flags_keep_the_spell_accuracy(self):
        a = {"content_flag_group_id": "2", "accuracy_rate": "150"}   # no-split only
        self.assertFalse(T.cant_miss({"content_flag_group": GROUPS}, a))
        self.assertEqual(T.spell_accuracy({"content_flag_group": GROUPS}, a), "150")

    def test_no_group(self):
        for g in ("0", "", None):
            a = {"content_flag_group_id": g, "accuracy_rate": "100"}
            self.assertEqual(T.spell_accuracy({"content_flag_group": GROUPS}, a), "100")


# the workshop's pr/ when the test runs there, else the workshop beside a kit clone or worktree (ffpr/)
WORKSHOP_PR = next((d for d in (os.path.normpath(os.path.join(HERE, "..")),
                                os.path.normpath(os.path.join(HERE, "..", "..", "..", "..", "workshop", "pr")))
                    if os.path.isdir(os.path.join(d, "mods", "BraveNewWorld"))),
                   os.path.normpath(os.path.join(HERE, "..")))
TAIL = ("master", "Assets", "GameAssets", "Serial", "Data", "Master")
MASTER = os.environ.get("FF6PR_PORT_MASTER") or os.path.join(WORKSHOP_PR, "mods", "BraveNewWorld", *TAIL)


def _vanilla():
    import prdata as P
    for d in (P.MASTER, os.path.join(WORKSHOP_PR, "vanilla", *TAIL)):
        if os.path.exists(os.path.join(d, "ability.csv")):
            return d
    return None


def rows(name):
    """A port's table: the PR's rows with the port's (an overlay of changed rows) on top."""
    out = {}
    for d in (_vanilla(), MASTER):
        with open(os.path.join(d, name + ".csv"), encoding="utf-8") as f:
            out.update({r["id"]: r for r in csv.DictReader(f)})
    return list(out.values())


@unittest.skipUnless(os.path.exists(os.path.join(MASTER, "ability.csv")) and _vanilla(), "no ported tables")
class PortedMod(unittest.TestCase):
    """BNW's Defibrillator and Mana Battery spells (SNES 154/155 -> PR abilities 155/156) can't miss."""

    def test_bnw_tool_spells(self):
        tables = {"content_flag_group": rows("content_flag_group")}
        ab = {r["id"]: r for r in rows("ability")}
        for k in ("155", "156"):
            self.assertEqual(ab[k]["accuracy_rate"], "100")
            self.assertEqual(T.spell_accuracy(tables, ab[k]), 255)


if __name__ == "__main__":
    unittest.main()
