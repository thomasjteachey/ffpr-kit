"""The attacks only Edgar's tools make on the SNES (Bio Blast, Flash), given to a dance, a Rage or a monster by a mod
(idmap.TOOL_ATTACKS, port_spells.tool_attacks, port_dances): each is an ability of its own, built from the PR's tool. And a
step the PR has nothing for never reaches the table as "None", at which the game stopped reading that table (every dance and Rage after it lost).
Skips without the US ROM in rom/vanilla and the PR's tables in vanilla/.

    .venv/Scripts/python -m unittest tests.test_port_tool_attacks -v
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import ff6snes as S  # noqa: E402
import idmap as M  # noqa: E402
import port_dances  # noqa: E402
import port_effects  # noqa: E402
import port_flags  # noqa: E402
import port_spells as PS  # noqa: E402
import prdata as P  # noqa: E402
import profiles  # noqa: E402

HAVE_DATA = os.path.exists(P.VANILLA_ROM) and os.path.exists(os.path.join(P.MASTER, "ability.csv"))
BIO_BLAST, FLASH, MEGAHIT, STORM, FIRE = 125, 126, 130, 84, 0
IDS = {BIO_BLAST: 9125, FLASH: 9126}


def quiet(*_):
    pass


@unittest.skipUnless(HAVE_DATA, "needs the US ROM and the PR's tables")
class ToolAttacks(unittest.TestCase):
    def port(self, relocations):
        van, mod = S.Rom(P.VANILLA_ROM), S.Rom(P.VANILLA_ROM)
        mod.data = bytearray(mod.data)
        mod.data[port_dances.TABLE + 1] = BIO_BLAST         # the first dance's second step
        mod.data[port_dances.TABLE + 4 + 3] = FLASH         # the second one's last
        mod.data[port_dances.TABLE + 8] = MEGAHIT           # the third one's first
        mod.data[port_dances.TABLE + 9] = FIRE              # a spell: its name starts with an icon
        mod.data[port_effects.RAGES + 2 * 3 + 1] = FLASH    # a Rage's second attack
        M.SPELL_OVERRIDES.update(relocations)
        self.addCleanup(M.SPELL_OVERRIDES.clear)
        profile, tables, messages = profiles.Profile(), {"monster": P.Table("monster")}, {}
        profile.spell_relocations = relocations
        PS.SpellPorter(van, mod, tables, messages, quiet, profile).port()
        port_flags.port(van, mod, tables, quiet, profile)
        port_effects.port_rages(van, mod, tables, quiet)
        port_dances.port(van, mod, tables, quiet, profile, messages)
        return mod, tables, messages

    def group(self, tables, gid):
        return [(r["ability_id"], r["invocation_rate"]) for r in tables["ability_random_group"] if r["group_id"] == str(gid)]

    def test_each_is_an_ability_like_its_tool(self):
        mod, tables, messages = self.port(IDS)
        items = P.Table("item")
        for slot, item in M.TOOL_ATTACKS.items():
            row = tables["ability"][IDS[slot]]
            for col in PS.SpellPorter.TOOL_COLUMNS:
                self.assertEqual(row[col], items[item][col], (slot, col))
            self.assertEqual(row["use_value"], "0")
        flags = {}
        for r in tables.get("content_flag_group") or P.Table("content_flag_group"):
            flags.setdefault(r["group_id"], set()).add(r["content_flag_id"])
        bio, flash = (tables["ability"][IDS[s]] for s in (BIO_BLAST, FLASH))
        self.assertEqual(flags[bio["content_flag_group_id"]], {"1", "2"})     # can't miss, full damage to each
        self.assertEqual(flags[flash["content_flag_group_id"]], {"2"})        # can miss, as on the SNES
        self.assertLess(int(flash["accuracy_rate"]), 255)
        self.assertEqual(self.group(tables, port_dances.NATIVE)[1], (str(IDS[BIO_BLAST]), "37"))
        self.assertEqual(self.group(tables, port_dances.NATIVE + 1)[3], (str(IDS[FLASH]), "7"))
        rage = tables["monster"][4]["rage_ability_random_group_id"]
        self.assertIn(str(IDS[FLASH]), [a for a, _rate in self.group(tables, rage)])
        self.assertEqual(port_dances.describe_steps(mod, messages, tables), 8)
        content = {r["type_value"]: r for r in tables["content"] if r["type_id"] == "4"}
        self.assertEqual(messages[content[str(IDS[BIO_BLAST])]["mes_id_name"]], "Bioblaster")
        dance = messages[content["164"]["mes_id_description"]].split(" / ")
        self.assertEqual((len(dance), dance[1]), (4, "Bioblaster"))

    def test_megahit_is_shock_storm_its_own_and_no_icon_codes_in_the_text(self):
        mod, tables, messages = self.port({**IDS, MEGAHIT: 9130, STORM: 9084})
        self.assertEqual(self.group(tables, port_dances.NATIVE + 2)[0][0], "9130")
        same = ("standard_value", "attribute_id", "renge_id", "battle_effect_asset_id", "battle_function_group_id")
        shock, own = tables["ability"][9130], P.Table("ability")[19]
        self.assertEqual([shock[c] for c in same], [own[c] for c in same])
        self.assertEqual(port_dances.describe_steps(mod, messages, tables), 8)
        content = {r["type_value"]: r for r in tables["content"] if r["type_id"] == "4"}
        texts = [messages[content[str(164 + k)]["mes_id_description"]] for k in range(8)]
        self.assertEqual(texts[2].split(" / ")[:2], ["Shock", "Fire"])
        self.assertNotEqual(content["9130"]["mes_id_name"], content["19"]["mes_id_name"])   # a mod may rename the command
        # Umaro's orb keeps ability 199, the Rages with Storm have the new one
        storm, orb = tables["ability"][9084], P.Table("ability")[199]
        self.assertEqual([storm[c] for c in same], [orb[c] for c in same])
        cast = [r["ability_id"] for r in tables["ability_random_group"]]
        self.assertEqual((cast.count("199"), cast.count("9084")), (0, 2))
        self.assertFalse([t for t in texts if "<" in t or " /  /" in t or t.endswith("/ ")])

    def test_without_ids_the_game_keeps_its_own_step(self):
        _mod, tables, _messages = self.port({})
        for row in tables["ability_random_group"]:
            self.assertTrue(row["ability_id"].isdigit(), row)
        own = P.Table("ability_random_group")
        for k in (0, 1):
            for at in (port_dances.NATIVE + k, port_dances.ELSEWHERE + k):
                self.assertEqual(self.group(tables, at), self.group({"ability_random_group": own}, at))


if __name__ == "__main__":
    unittest.main()
