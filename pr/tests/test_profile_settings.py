"""What a mod tells the porter: a profile written for an older kit stops the port (profiles.check), and a seed's rules
(seed_rules) are vanilla's until a seed tool sets them. Offline, seconds.

    .venv/Scripts/python -m unittest tests.test_profile_settings -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
import profiles  # noqa: E402
import seed_rules  # noqa: E402


def profile(**settings):
    return type("P", (profiles.Profile,), settings)()


class Check(unittest.TestCase):
    def test_a_current_profile_passes(self):
        profiles.check(profile())
        profiles.check(profile(esper_learning="sp", drill_saps=True, snes_ai_rules="other", marked_boss_death=False))

    def test_an_older_kits_setting_stops_the_port(self):
        for settings, word in (({"tool_rules": "a mod"}, "drill_saps"), ({"esper_learning": "a mod"}, '"sp"'),
                               ({"snes_ai_rules": "other"}, "marked_boss_death")):
            with self.assertRaises(ValueError) as e:
                profiles.check(profile(**settings))
            self.assertIn(word, str(e.exception))


class Seed(unittest.TestCase):
    def tearDown(self):
        seed_rules.use(None)

    def test_vanilla_until_a_seed_says_otherwise(self):
        seed_rules.use(None)
        now = seed_rules.now()
        self.assertEqual((now.sell_divisor, now.bushido_charge_divisor, now.free_scan, now.live), (2, 1, False, False))
        seed_rules.use(seed_rules.SeedRules(sell_divisor=4, live=True))
        self.assertEqual((seed_rules.now().sell_divisor, seed_rules.now().live), (4, True))


if __name__ == "__main__":
    unittest.main()
