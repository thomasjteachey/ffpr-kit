"""tools/port_misses.py: the list of what a port kept from its templates or left behind, and its gate.

    .venv/Scripts/python -m unittest tests.test_port_misses -v
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import learn  # noqa: E402
import port_misses as PM  # noqa: E402
import prdata as P  # noqa: E402


def table(name, rows):
    cols = list(rows[0])
    text = ",".join(cols) + "\n" + "\n".join(",".join(str(r[c]) for c in cols) for r in rows) + "\n"
    return P.Table(name, text)


class Lookups(unittest.TestCase):
    def test_a_lookup_with_no_entry_is_recorded_under_the_row(self):
        PM.start()
        fm = learn.FieldMap("accuracy", "accuracy_rate", {100: "100"}, 1.0, 1)
        PM.REC.at("ability", 64)
        self.assertEqual(fm.convert(100), "100")
        self.assertIsNone(fm.convert(101))
        self.assertIsNone(fm.convert(101))
        self.assertEqual(PM.REC.lookups[("accuracy_rate", "accuracy", 101)], {"count": 2, "rows": {("ability", 64)}})
        learn.on_miss = None

    def test_convert_is_unchanged_without_a_port(self):
        learn.on_miss = None
        self.assertIsNone(learn.FieldMap("a", "b", {}, 1.0, 0).convert(5))


class Twins(unittest.TestCase):
    def rows(self, power_slot, power_copy, mp_copy="5"):
        return [{"id": 40, "sort_id": 1, "standard_value": power_slot, "use_value": "5", "renge_id": "1"},
                {"id": 1305, "sort_id": 9, "standard_value": power_copy, "use_value": mp_copy, "renge_id": "4"}]

    def test_a_copy_that_kept_vanilla_where_its_twin_changed(self):
        van, port = table("ability", self.rows("20", "20")), table("ability", self.rows("33", "20"))
        out = PM.twins("ability", van, port, {40: "FIRE", 1305: "FIRE"}, reached={40})
        self.assertEqual([e["key"] for e in out], ["ability:1305"])
        self.assertEqual(out[0]["columns"], {"standard_value": {"kept": "20", "source": "33"}})
        self.assertEqual(out[0]["source"], 40)

    def test_a_copy_that_followed_or_never_matched_is_not_listed(self):
        van = table("ability", self.rows("20", "20"))
        self.assertEqual(PM.twins("ability", van, table("ability", self.rows("33", "33")), {40: "FIRE", 1305: "FIRE"}, {40}), [])
        # vanilla had the two differ in that column: the copy's value is its own
        van2 = table("ability", self.rows("20", "25"))
        self.assertEqual(PM.twins("ability", van2, table("ability", self.rows("33", "25")), {40: "FIRE", 1305: "FIRE"}, {40}), [])
        # another name, or a row the mod reaches itself
        self.assertEqual(PM.twins("ability", van, table("ability", self.rows("33", "20")), {40: "FIRE", 1305: "ICE"}, {40}), [])
        self.assertEqual(PM.twins("ability", van, table("ability", self.rows("33", "20")), {40: "FIRE", 1305: "FIRE"}, {40, 1305}), [])


class Gate(unittest.TestCase):
    DOC = {"version": 1, "mod": "T", "counts": {},
           "kept": [{"key": "ability:64:accuracy", "row": 64, "name": "Scan", "field": "accuracy", "template": "Scan",
                     "snes_template": "0x64", "snes_mod": "0xFF", "kept": {"accuracy_rate": "100"}}],
           "twins": [{"key": "monster:531", "table": "monster", "row": 531, "source": 8, "name": "M", "column_count": 1,
                      "columns": {"hp": {"kept": "1", "source": "2"}}}],
           "unknown": [{"key": "effects:relic bit", "stage": "effects", "what": "relic bit", "count": 2}]}

    def run_check(self, accepted):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, PM.FILE), "w", encoding="utf-8") as f:
                json.dump(self.DOC, f)
            acc = os.path.join(d, "accepted.json")
            if accepted is not None:
                with open(acc, "w", encoding="utf-8") as f:
                    json.dump({"accepted": [{"key": k, "why": "x"} for k in accepted]}, f)
            return PM.main(["check", d, "--accepted", acc])

    def test_no_accepted_list_passes(self):
        self.assertEqual(self.run_check(None), 0)

    def test_a_miss_nobody_accepted_fails(self):
        self.assertEqual(self.run_check(["ability:64:accuracy", "monster:531"]), 1)

    def test_everything_accepted_passes_and_a_pattern_covers_a_class(self):
        self.assertEqual(self.run_check(["ability:64:accuracy", "monster:5*", "effects:*"]), 0)

    def test_compare_names_accepted_entries_that_no_longer_occur(self):
        new, gone = PM.compare(self.DOC, {"ability:64:accuracy": "", "monster:*": "", "effects:relic bit": "",
                                          "ability:1:power": "", "item:*": ""})
        self.assertEqual(new, [])
        self.assertEqual(gone, ["ability:1:power", "item:*"])

    def test_accept_writes_a_list_that_then_passes(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, PM.FILE), "w", encoding="utf-8") as f:
                json.dump(self.DOC, f)
            acc = os.path.join(d, "data", "accepted.json")
            self.assertEqual(PM.main(["accept", d, "--accepted", acc, "--why", "seen"]), 0)
            self.assertEqual(PM.main(["check", d, "--accepted", acc]), 0)
            self.assertEqual(len(json.load(open(acc, encoding="utf-8"))["accepted"]), 3)


if __name__ == "__main__":
    unittest.main()
