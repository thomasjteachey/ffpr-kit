"""An FF IV or FF V port's shared atlases are learned from its own game, also with the port cache on (PRKIT_KEEP): the
step then runs in a process of its own, which starts with FF VI's folders."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import keep  # noqa: E402
import pr_images  # noqa: E402
import prdata as P  # noqa: E402
import snes_rooms as R  # noqa: E402
import vcache  # noqa: E402


class VariantsApart(unittest.TestCase):
    def test_the_other_process_gets_the_games_folders(self):
        seen = {}

        def apart(_name, key, module, function, *args):
            """what the other process does: the module's defaults, then the function"""
            with mock.patch.object(R, "GAME", "ff6 game"), mock.patch.object(P, "VANILLA", "ff6 extract"):
                with mock.patch.object(R, "_find_variants", lambda: seen.update(game=R.GAME, vanilla=P.VANILLA) or {}):
                    seen["key"] = key
                    self.assertEqual(module, "snes_rooms")
                    return getattr(R, function)(*args)
        here = os.path.dirname(os.path.abspath(__file__))       # (a folder that exists)
        with mock.patch.object(R, "GAME", "ff4 game"), mock.patch.object(P, "VANILLA", here), \
                mock.patch.object(R, "_variants", None), mock.patch.object(pr_images, "bundle_folder", lambda _g: "bundles"), \
                mock.patch.object(keep, "on", lambda: True), mock.patch.object(keep, "apart", apart), \
                mock.patch.object(vcache, "stamp", lambda: "stamp"):
            self.assertEqual(R.variants(), {})
        self.assertEqual((seen["game"], seen["vanilla"]), ("ff4 game", here))
        self.assertIn("ff4 game", seen["key"])


if __name__ == "__main__":
    unittest.main()
