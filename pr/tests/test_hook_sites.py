"""tools/ghidra/hook_sites.py on a made-up FF V: the game choice (listing, DLL and compiled files), each kind of
finding, and the comparison with what a run really patched."""
import io
import json
import os
import struct
import sys
import tempfile
import unittest
from unittest import mock

TOOLS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
sys.path.insert(0, os.path.join(TOOLS, "ghidra"))
sys.path.insert(1, TOOLS)
import callers  # noqa: E402
import hook_scan  # noqa: E402
import hook_sites  # noqa: E402

KIT = os.path.join(os.path.dirname(TOOLS), "plugin")


def method(rva, line, slot=""):
    return [f"\t// RVA: {rva:#x} Offset: {rva:#x} VA: {0x180000000 + rva:#x}{slot}", f"\t{line}"]


DUMP = "\n".join(
    ["// Namespace: Game.UI", "public class Menu // TypeDefIndex: 1"] +
    method(0x40, "public void Called() { }") +
    method(0x80, "public void Dead() { }") +
    method(0xC0, "public void Delegated() { }") +
    method(0x100, "public virtual void Engine() { }", " Slot: 4") +
    method(0x140, "public void Helped() { }") +
    method(0x180, "public void Grouped() { }") +
    method(0x1C0, "public void Unread() { }") +
    method(0x240, "public void Theirs() { }"))

RULES = """namespace PrKit
{
    static class Rules
    {
        public static void Apply(Harmony h)
        {
            Hooks.Patch(h, typeof(Game.UI.Menu), "Called", typeof(Rules), postfix: nameof(After));
            Hooks.Patch(h, typeof(Game.UI.Menu), "Dead", typeof(Rules), postfix: nameof(After));
            Hooks.Patch(h, typeof(Game.UI.Menu), "Delegated", typeof(Rules), postfix: nameof(After));
            Hooks.Patch(h, typeof(Game.UI.Menu), "Engine", typeof(Rules), postfix: nameof(After));
            Hooks.Patch(h, typeof(Game.UI.Menu), "Gone", typeof(Rules), postfix: nameof(After));
            One(h, "Helped");
            new HookGroup(h, typeof(Rules), "grouped").Add(typeof(Game.UI.Menu), "Grouped", prefix: nameof(After)).Apply();
#if FF6_BUILD
            Hooks.Patch(h, typeof(Game.UI.Menu), "OnlyInSix", typeof(Rules), postfix: nameof(After));
#endif
        }

        static void One(Harmony h, string name) => Hooks.Patch(h, typeof(Game.UI.Menu), name, typeof(Rules), postfix: nameof(After));

        public static void NeverAsked(Harmony h) => Hooks.Patch(h, typeof(Game.UI.Menu), "Nobody", typeof(Rules), postfix: nameof(After));
    }
}
"""

PROPS = """<Project>
  <PropertyGroup>
    <DefineConstants Condition="'$(PrGame)' == 'ff5'">$(DefineConstants);FF5_BUILD</DefineConstants>
    <DefineConstants Condition="'$(PrGame)' == 'ff6'">$(DefineConstants);FF6_BUILD</DefineConstants>
  </PropertyGroup>
  <ItemGroup>
    <Compile Include="$(PrKitDir)Ff5\\*.cs" Condition="'$(PrGame)' == 'ff5'" />
    <Compile Include="$(PrKitDir)Ff6\\*.cs" Condition="'$(PrGame)' == 'ff6'" />
  </ItemGroup>
</Project>
"""


def fake_dll():
    """Code at file offset == address: the methods, one call to Called, one delegate of Delegated."""
    data = bytearray(b"\xcc" * 0x300)
    for at in (0x40, 0x80, 0xC0, 0x100, 0x140, 0x180, 0x1C0):
        data[at:at + 40] = bytes(range(0x50, 0x50 + 39)) + b"\xc3"
    for site, to in ((0x200, 0x40), (0x208, 0x140), (0x210, 0x180)):
        data[site:site + 5] = b"\xe8" + struct.pack("<i", to - (site + 5))
    data[0x220:0x227] = b"\x48\x8b\x05" + struct.pack("<i", 0x1000 - 0x227)   # mov rax, [Delegated's MethodInfo]
    return bytes(data)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(text if isinstance(text, bytes) else text.encode("utf-8"))
    return path


class GameChoice(unittest.TestCase):
    def test_listing_and_dll_per_game(self):
        with tempfile.TemporaryDirectory() as tools:
            five = callers.paths("ff5", tools, "five.dll")
            self.assertEqual((five.game, five.dll), ("ff5", "five.dll"))
            self.assertEqual(five.dump, os.path.join(tools, "il2cpp_out_ff5", "dump.cs"))
            self.assertEqual(callers.paths(dumps=tools, dll="six.dll").dump, os.path.join(tools, "il2cpp_out", "dump.cs"))
            with mock.patch.dict(os.environ, {"FF5_GAME_DLL": "from-env.dll"}):
                self.assertEqual(callers.paths("ff5", tools).dll, "from-env.dll")

    def test_a_plugin_says_its_game(self):
        """PrKit.props as it is: an FF V plugin compiles the kit's FF V files and no other game's."""
        with tempfile.TemporaryDirectory() as d:
            for game, has, lacks in (("ff5", "Ff5", "Ff6"), ("ff6", "Ff6", "Ff5")):
                project = write(os.path.join(d, game, "P.csproj"),
                                f"<Project><PropertyGroup><PrGame>{game}</PrGame></PropertyGroup>"
                                f"<Import Project=\"PrKit/PrKit.props\" /></Project>")
                found, files, symbols = hook_scan.project(project, KIT)
                folders = {os.path.basename(os.path.dirname(f)) for f in files}
                self.assertEqual(found, game)
                self.assertIn(has, folders)
                self.assertNotIn(lacks, folders)
                self.assertIn(f"{game.upper()}_BUILD", symbols)
                self.assertNotIn(f"{lacks.upper()}_BUILD", symbols)


class Check(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        d = self.dir.name
        self.dll = write(os.path.join(d, "GameAssembly.dll"), fake_dll())
        self.tools = os.path.join(d, "tools")
        write(os.path.join(self.tools, "il2cpp_out_ff5", "dump.cs"), DUMP)
        write(os.path.join(self.tools, "il2cpp_out_ff5", "script.json"), json.dumps({
            "ScriptMethod": [{"Address": 0x200, "Name": "Game.UI.Caller$$Run"}],
            "ScriptMetadataMethod": [{"Address": 0x1000, "MethodAddress": 0xC0}]}))
        self.kit = os.path.join(d, "kit")
        write(os.path.join(self.kit, "PrKit", "PrKit.props"), PROPS)
        write(os.path.join(self.kit, "PrKit", "Ff5", "Rules.cs"), RULES)
        write(os.path.join(self.kit, "PrKit", "Ff6", "Six.cs"), "class Six { void P() => Hooks.Patch(h, typeof(Game.UI.Menu), \"SixOnly\", typeof(Six)); }")
        write(os.path.join(d, "mod", "plugin", "Mod", "Mod.csproj"),
              "<Project><PropertyGroup><PrGame>ff5</PrGame></PropertyGroup><Import Project=\"PrKit.props\" /></Project>")
        write(os.path.join(d, "mod", "plugin", "Mod", "Plugin.cs"), "class Plugin { void Load() => PrKit.Rules.Apply(harmony); }")

    def run_tool(self, *extra):
        whole = io.StringIO()
        with mock.patch.object(callers, "sections", lambda data: [("il2cpp", 0, 0, len(data))]), \
                mock.patch("sys.stdout", whole):
            code = hook_sites.main(["--dumps", self.tools, "--dll", self.dll, "--kit", self.kit, *extra,
                                    os.path.join(self.dir.name, "mod")])
        return code, whole.getvalue()

    def section(self, out, kind):
        lines = out.splitlines()
        at = next((i for i, line in enumerate(lines) if line.startswith(f"{kind} (")), None)
        if at is None:
            return []
        rows = []
        for line in lines[at + 1:]:
            if not line.startswith("  "):
                break
            rows.append(line.strip().split()[1].split(".")[-1])
        return rows

    def test_findings(self):
        code, out = self.run_tool()
        self.assertEqual(code, 1, out)
        self.assertIn("ff5: 7 patches in 1 of 2 files", out)   # not FF VI's file, its #if block or an unasked method
        self.assertEqual(self.section(out, "dead"), ["Dead"], out)
        self.assertEqual(self.section(out, "missing"), ["Gone"], out)
        self.assertEqual(self.section(out, "delegate"), ["Delegated"], out)
        self.assertIn("made a delegate by Game.UI.Caller.Run", out)
        self.assertNotIn("OnlyInSix", out)
        self.assertIn("2 to settle", out)

    def test_a_run_shows_what_the_reading_missed(self):
        rows = [("Called", "prmod.x"), ("Helped", "prkit.x"), ("Unread", "prmod.x"), ("Theirs", "other.plugin")]
        log = write(os.path.join(self.dir.name, "LogOutput.log"), "\n".join(
            f"[Info   :Mod] [hooks] Game.UI.Menu::{name} {owner}" for name, owner in rows))
        code, out = self.run_tool("--patched", log)
        self.assertIn("the run patched 4 methods; 2 of the", out)
        self.assertIn("patched in the run, not read from the source (1):", out)
        self.assertIn("Game.UI.Menu.Unread (prmod.x)", out)
        self.assertIn("another plugin's patches (1): Game.UI.Menu.Theirs (other.plugin)", out)
        self.assertIn("3 to settle", out)


if __name__ == "__main__":
    unittest.main()
