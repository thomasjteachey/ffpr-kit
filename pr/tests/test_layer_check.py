"""tools/layer_check.py: a breach planted at each level (shared, game, mod) is found, and the known list only shrinks."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import layer_check as L  # noqa: E402

CS = "pr/plugin/PrKit/"
KIT = {CS + "PrKit.props": "<Project />\n",
       CS + "Hooks.cs": "// Shared.\nstatic class Hooks { }\n",
       CS + "Ff6/Clock.cs": "using Serial.FF6.Battle;\nstatic class Clock { }\n",
       CS + "Ff5/Jobs.cs": "using Serial.FF5.Battle;\nstatic class Jobs { }\n",
       "pr/tools/snes_asm.py": "import os\n",
       "pr/tools/ff5_rom.py": "import snes_asm\n",
       "pr/tools/ff4_rom.py": "import snes_asm\n",
       "pr/tools/port_spells.py": "import snes_asm\n\n\ndef power(row, table):\n    \"\"\"what a row hits for\"\"\"\n"
                                  + "".join(f"    row[{i}] = table[{i}]\n" for i in range(9)) + "    return row\n",
       "pr/data/spells.json": "{}\n"}
MOD = {"pr/tools/bc_seed.py": "import port_spells\nimport kitpath\n",
       "pr/plugin/BcPlugin/Plugin.cs": "static class Plugin { }   // works like Worlds Collide's\n"}


def write(root, files):
    for name, text in files.items():
        path = os.path.join(root, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)


def git(root, *args):
    subprocess.run(["git", "-C", root, "-c", "user.name=t", "-c", "user.email=t@example.com", *args], check=True,
                   capture_output=True)


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.kit, self.mod = os.path.join(tmp.name, "kit"), os.path.join(tmp.name, "mod")
        with open(os.path.join(HERE, "..", "data", "layers.json"), encoding="utf-8") as f:
            write(self.kit, dict(KIT, **{L.LEVELS: f.read()}))
        write(self.mod, MOD)
        self.known(self.kit)
        self.known(self.mod, mod="bc")

    def known(self, root, *groups, **more):
        write(root, {L.BASELINES[0]: json.dumps(dict(more, known=list(groups)))})

    def commit(self, root):
        if not os.path.isdir(os.path.join(root, ".git")):
            git(root, "init", "-q", "-b", "main")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "x")

    def run_check(self, root, *args):
        from contextlib import redirect_stdout
        from io import StringIO
        out = StringIO()
        with redirect_stdout(out):
            code = L.main(["--repo", root, "--kit", self.kit, *args])
        return code, out.getvalue()

    def breach(self, root, files, *words):
        write(root, files)
        code, out = self.run_check(root)
        self.assertEqual(code, 1, out)
        for w in words:
            self.assertIn(w, out)

    def clean(self, root, *args):
        code, out = self.run_check(root, *args)
        self.assertEqual(code, 0, out)
        return out


class Shared(Case):
    def test_clean(self):
        self.clean(self.kit)

    def test_a_shared_tool_imports_a_games(self):
        self.breach(self.kit, {"pr/tools/snes_asm.py": "def f():\n    import ff5_rom\n"},
                    "shared-to-game", "snes_asm.py:2", "ff5_rom")

    def test_shared_cs_names_a_games_code(self):
        self.breach(self.kit, {CS + "Hooks.cs": "// Shared.\nstatic class Hooks { Serial.FF6.Battle.X x; }\n"},
                    "game-type", "Hooks.cs:2")

    def test_shared_cs_calls_a_games_part(self):
        self.breach(self.kit, {CS + "Hooks.cs": "static class Hooks { static void F() => Ff6.Clock.Start(); }\n"},
                    "shared-to-game", "Hooks.cs:1")

    def test_a_games_file_in_a_shared_folder(self):
        self.breach(self.kit, {CS + "Snes/Ff6Driver.cs": "static class Driver { }\n"}, "game-type", "Ff6Driver.cs")

    def test_a_comment_may_name_the_games_code(self):
        write(self.kit, {CS + "Hooks.cs": "// Serial.FF6 and Ff6.Clock have their own.\nstatic class Hooks { }\n"})
        self.clean(self.kit)


class Game(Case):
    def test_a_games_tool_imports_a_mods(self):
        self.breach(self.kit, {"pr/tools/port_spells.py": "try:\n    import bc_entrances\nexcept ImportError:\n    pass\n"},
                    "import", "port_spells.py:2", "ff6pr-beyond-chaos")

    def test_an_import_by_name(self):
        self.breach(self.kit, {"pr/tools/port_spells.py": "import importlib\nimportlib.import_module('port_bnw_rewards')\n"},
                    "ff6pr-brave-new-world")

    def test_a_game_uses_another(self):
        self.breach(self.kit, {"pr/tools/ff5_rom.py": "import ff4_rom\n"}, "game-to-game", "ff5_rom.py:1")

    def test_a_games_folder_names_another_games_code(self):
        self.breach(self.kit, {CS + "Ff5/Jobs.cs": "using Serial.FF6.Battle;\n"}, "game-type", "Jobs.cs:1")

    def test_a_mods_name_in_code_data_and_comments(self):
        for name, text in (("pr/tools/port_spells.py", "if mod == 'bnw':\n    pass\n"),
                           (CS + "Ff6/Clock.cs", "// T-Edition's own numbers\n"),
                           ("pr/data/spells.json", '{"_about": "for Worlds Collide"}\n')):
            with self.subTest(name):
                self.breach(self.kit, {name: text}, "kit-names-mod", name + ":1")
                write(self.kit, {name: KIT[name]})

    def test_documents_may_name_mods(self):
        write(self.kit, {"pr/docs/x.md": "Worlds Collide uses it.\n"})
        self.clean(self.kit)


class Mod(Case):
    def test_clean(self):
        self.clean(self.mod)             # (a comment that names another mod is fine)

    def test_a_mod_imports_another(self):
        self.breach(self.mod, {"pr/tests/test_bc_events.py": "def f():\n    import test_wc\n"},
                    "import", "test_bc_events.py:2", "ff6pr-worlds-collide")

    def test_a_mods_code_names_another(self):
        self.breach(self.mod, {"pr/plugin/BcPlugin/Plugin.cs": 'static class P { string s = "WorldsCollide.PR"; }\n'},
                    "mod-names-mod", "Plugin.cs:1")

    def test_a_copy_that_hides_the_kits(self):
        self.breach(self.mod, {"pr/tools/port_spells.py": "import snes_asm\n"}, "copies-kit", "pr/tools/port_spells.py")

    def test_a_copy_the_pin_keeps_equal_is_no_breach(self):
        write(self.mod, {"kit.json": json.dumps({"path": "pr/plugin/PrKit", "tools": {"tools/port_spells.py": "pr/tools/port_spells.py"}}),
                         "tools/port_spells.py": "import snes_asm\n"})
        self.clean(self.mod)
        self.breach(self.mod, {"tools/ff4_rom.py": "import snes_asm\n"}, "copies-kit", "tools/ff4_rom.py")

    def test_a_function_copied_from_the_kit(self):
        self.breach(self.mod, {"pr/tools/bc_power.py": KIT["pr/tools/port_spells.py"].replace("def power", "def strength")},
                    "copies-kit", "strength()", "power()")

    def test_the_pinned_kit_inside_the_mod_is_not_the_mods(self):
        write(self.mod, {"kit/pr/tools/port_spells.py": KIT["pr/tools/port_spells.py"]})
        self.clean(self.mod)

    def test_against_a_revision_of_the_kit(self):
        self.commit(self.kit)
        os.remove(os.path.join(self.kit, "pr", "tools", "port_spells.py"))
        self.assertEqual(self.run_check(self.mod)[0], 1)              # (the kit there now lost what the mod imports)
        self.clean(self.mod, "--kit", self.kit + "@HEAD")

    def test_a_mod_must_say_which_it_is(self):
        self.known(self.mod)
        self.assertEqual(self.run_check(self.mod)[0], 2)


class KnownList(Case):
    WHERE = "pr/tools/port_spells.py"

    def setUp(self):
        super().setUp()
        write(self.kit, {self.WHERE: "A = 'bnw'\nB = 'bnw'\n"})

    def names(self, n, reason="its file names are released", **more):
        return dict(rule="kit-names-mod", reason=reason, where={self.WHERE: n}, **more)

    def test_known_ones_pass_and_new_ones_fail(self):
        self.known(self.kit, self.names(2))
        self.clean(self.kit)
        self.breach(self.kit, {self.WHERE: "A = 'bnw'\nB = 'bnw'\nC = 'bnw'\n"}, "3 now, 2 before")

    def test_a_reason_is_required(self):
        self.known(self.kit, self.names(2, reason=" "))
        self.assertEqual(self.run_check(self.kit)[0], 2)

    def test_the_list_may_not_grow(self):
        self.known(self.kit, self.names(2))
        self.commit(self.kit)
        write(self.kit, {self.WHERE: "A = 'bnw'\nB = 'bnw'\nC = 'bnw'\n"})
        self.known(self.kit, self.names(3))
        self.clean(self.kit)                                          # the list alone says yes
        code, out = self.run_check(self.kit, "--base", "HEAD")        # the target says no
        self.assertEqual(code, 1, out)
        self.assertIn("may only shrink", out)

    def test_a_fixed_breach_may_not_come_back(self):
        self.known(self.kit, self.names(2))
        write(self.kit, {self.WHERE: "A = 1\n"})
        self.assertIn("lower the list", self.clean(self.kit))         # fixed: only a note
        self.commit(self.kit)
        write(self.kit, {self.WHERE: "A = 'bnw'\n"})
        self.assertEqual(self.run_check(self.kit, "--base", "HEAD")[0], 1)

    def test_open_work_may_bring_what_the_list_allows(self):
        self.known(self.kit, self.names(2, arriving=True))
        write(self.kit, {self.WHERE: "A = 1\n"})
        self.commit(self.kit)
        write(self.kit, {self.WHERE: "A = 'bnw'\n"})
        self.clean(self.kit, "--base", "HEAD")

    def test_a_moved_file_keeps_its_known_breaches(self):
        self.known(self.kit, self.names(2))
        self.commit(self.kit)
        os.remove(os.path.join(self.kit, *self.WHERE.split("/")))
        write(self.kit, {"pr/tools/port_magic.py": "A = 'bnw'\nB = 'bnw'\n"})
        self.known(self.kit, dict(self.names(2), where={"pr/tools/port_magic.py": 2}))
        self.clean(self.kit, "--base", "HEAD")

    def test_the_change_that_brings_the_list(self):
        os.remove(os.path.join(self.kit, *L.BASELINES[0].split("/")))
        self.commit(self.kit)
        self.known(self.kit, self.names(2))
        self.clean(self.kit, "--base", "HEAD")

    def test_update_only_lowers(self):
        self.known(self.kit, self.names(5), dict(self.names(1), where={"pr/tools/gone.py": 1}))
        self.clean(self.kit, "--update")
        with open(os.path.join(self.kit, *L.BASELINES[0].split("/")), encoding="utf-8") as f:
            self.assertEqual([g["where"] for g in json.load(f)["known"]], [{self.WHERE: 2}])
        self.known(self.kit, self.names(1))
        self.assertEqual(self.run_check(self.kit, "--update")[0], 1)
        later = self.names(4, arriving=True)
        self.known(self.kit, self.names(2), later)
        self.assertNotIn("lower the list", self.clean(self.kit, "--update"))
        with open(os.path.join(self.kit, *L.BASELINES[0].split("/")), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["known"][1], later)


class ThisKit(unittest.TestCase):
    def test_nothing_new(self):
        r = subprocess.run([sys.executable, os.path.join(HERE, "..", "tools", "layer_check.py")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
