"""Monster names on the PR's shared name keys (tools/port_names.py), on made-up rows."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import port_names as N  # noqa: E402


class Table:
    def __init__(self, rows):
        self.rows = rows

    def __getitem__(self, i):
        return self.rows[i]

    def __iter__(self):
        return iter(self.rows.values())


PR = {"MSG_MON_NAME_01": "Yeti", "MSG_MON_NAME_02": "Behemoth King"}


def port(keys, theirs, ours, rename_all=False):
    tables = {"monster": Table({r: {"mes_id_name": k} for r, k in keys.items()}),
              "content": Table({5: {"id": "5", "type_id": "4", "type_value": "801", "mes_id_name": keys[2]}})}
    messages = {}
    with mock.patch.object(N, "monster_names", lambda rom: rom), mock.patch.object(N.P, "messages", lambda: PR), \
            mock.patch.object(N.P, "Table", lambda name: tables[name]):
        changed = N.port_monster_names(theirs, ours, tables, messages, rename_all, log=lambda _: None)
    row = {r: messages.get(v["mes_id_name"], PR.get(v["mes_id_name"], "")) for r, v in tables["monster"].rows.items()}
    return row, tables, changed


class MonsterNames(unittest.TestCase):
    def test_two_new_monsters_on_one_key(self):
        shown, tables, changed = port({1: "MSG_MON_NAME_01", 2: "MSG_MON_NAME_01"}, ["Umaro", "Umaro"], ["Triceras", "Soldier"])
        self.assertEqual(shown, {1: "Triceras", 2: "Soldier"})
        self.assertEqual((changed["monster"], changed["content"]), ({2}, {5}))
        self.assertEqual(tables["content"][5]["mes_id_name"], tables["monster"][2]["mes_id_name"])      # its Rage

    def test_the_monster_that_stays_keeps_the_key_and_its_copies(self):
        keys = {1: "MSG_MON_NAME_02", 2: "MSG_MON_NAME_02", 500: "MSG_MON_NAME_02"}
        shown, *_ = port(keys, ["KingBhmoth", "KingBhmoth"], ["Vampiress", "Behemoth King"])
        self.assertEqual(shown, {1: "Vampiress", 2: "Behemoth King", 500: "Behemoth King"})

    def test_a_monster_the_game_never_names(self):
        keys = {1: "None", 2: "MSG_MON_NAME_99", 3: "None"}
        shown, tables, _ = port(keys, ["", "Colossus", "Shadow"], ["Haniel", "Vilia", "Shadow"], rename_all=True)
        self.assertEqual((shown[1], shown[2], tables["monster"][3]["mes_id_name"]), ("Haniel", "Vilia", "None"))


if __name__ == "__main__":
    unittest.main()
