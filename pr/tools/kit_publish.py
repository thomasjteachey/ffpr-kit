"""The public modding-kit repository (ffpr-kit): what every mod of this project builds on.

    .venv/Scripts/python tools/kit_publish.py [OUT]     (default: ../../ff6pr-kit)

The porter (SNES FF6 mod -> Pixel Remaster data), PrKit (the C# library plugins compile in),
prkit/kit.py (games, extract, package, deploy, headless runs), the harnesses and the decompiling
tools, with the project's layout (pr/...). No mod's own code: some mods
have their own repositories and pin this one as their kit/ submodule (tools/repo_publish.py).
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ff6_text  # noqa: E402
import repo_publish as R  # noqa: E402

DEFAULT_OUT = R.KIT_REPO

PARTS = [
    ("pr/plugin/PrKit", ["**"]),
    ("pr/plugin/PrKit.Tests", ["**"]),
    ("pr/tools", ["*.py", "*.sh", "*.ps1"]),
    ("pr/tools/prkit", ["**"]),
    ("pr/tools/ghidra", ["**"]),
    ("pr/tools/TypeDump", ["**"]),
    # the mod switcher (several mods in one game: Steam tiles / shortcuts make one active); not install.sh,
    # which pushes this PC's setup to the user's Deck over ssh (its game path and host are the user's)
    ("pr/tools/modswitch", ["ff6-mod-switch.sh", "Switch-Ff6Mod.ps1", "install_pc.ps1", "make_art.py"]),
    ("pr/tests", ["test_prkit.py", "test_magicite_merge.py", "test_snes_disasm.py", "test_snes_events.py",
                  "test_event_coverage.py",
                  "test_event_layout.py",
                  "test_port_lock.py", "test_snes_rules.py", "test_magicite_check.py", "test_snes_maps.py",
                  "test_event_bindings.py",
                  "test_event_replay.py",
                  "test_porter_items.py", "test_pr_scene_cut.py", "test_pr_art.py", "test_pr_atlas.py",
                  # the rooms cache: the tileset registry off/cold/warm (lands with wt/rooms-registry)
                  "test_snes_rooms.py",
                  # the patch catalogue tool and the shipped catalogue (synthetic ROMs)
                  "test_patch_catalog.py"]),
    ("pr/tests/fixtures/event_replay", ["narshe-first-guards.json"]),
    ("pr", ["MODDING.md", "PORTING.md"]),
    # PORTING.md's shared chapters (2026-11-20 split); the mods' own (wc.md, bnw.md, bc.md, tedition.md ...) go in
    # their repositories
    ("pr/docs", ["porter.md", "engine.md", "testing.md", "event-bindings.md", "event-replay.md"]),
]
NOT_PUBLISHED = {"pr/tools/ghidra/dream_curlax.txt"}   # a mod's dream fight's routine (a mod's query without a mod prefix)
# a mod's own Ghidra queries (tools/ghidra/<mod>_*.txt ...) stay out of the kit
MOD_PREFIXES = ("bnw_", "bc_", "ted_", "wc_")

README = """# FINAL FANTASY Pixel Remaster modding kit

The shared base of this project's mods for the Steam FINAL FANTASY Pixel Remasters:
what turns an SNES FF6 mod into Pixel Remaster data, the library their BepInEx plugins
compile in, and the tools to build, test, package and install them.

The mods have their own repositories and pin this one as their `kit/` git submodule:

- [Worlds Collide](https://github.com/thomasjteachey/ff6pr-worlds-collide), the open-world randomizer, played in the Pixel Remaster
- [Brave New World](https://github.com/thomasjteachey/ff6pr-brave-new-world) (in development)

## What's here

- `pr/tools/port.py` and `port_*.py`: the porter. It diffs a modded FF6 ROM (US v1.0 layout)
  against vanilla and writes a Magicite mod: characters, items, spells, espers, monsters and
  their AI, formations, encounters, shops, chests, text. A mod's settings are its profile
  (`profiles.py`; a mod repository adds its own as `profile_<name>.py`).
- `pr/tools/prdata.py`, `ff6snes.py`, `idmap.py`: the Pixel Remaster's tables, the SNES game's
  tables, and the mapping between them.
- `pr/tools/snes_ai.py`, `ai_compile.py`, `port_ai.py`: FF6's monster AI scripts, read and
  compiled to the Pixel Remaster's.
- `pr/tools/event_port.py`: inventory FF6 field events from a patched ROM and stage their
  Pixel Remaster scripts using reviewed room bindings. [Field event porting guide](pr/MODDING.md#porting-a-field-event).
- `pr/tools/event_replay.py`: drive both game harnesses from one scene case and compare the
  [observed outcomes](pr/docs/event-replay.md).
- `pr/plugin/PrKit`: the C# library a plugin compiles in (`PrKit.props`): hooking rules,
  switchable features, master data and text, headless test runs, a test harness.
- `pr/tools/kit.py` (package `prkit`): every PR game Steam has installed, extract a game's data,
  set up BepInEx + Magicite, start a mod, check, package and deploy it, run the game headless.
  `pr/MODDING.md` is the guide.
- `pr/tools/snes_harness.py`: a windowless SNES (a libretro core in-process) for side-by-side
  checks against the SNES game. `pr/tools/game_harness.py`: talk to a plugin's harness in a
  headless game run.
- `pr/tools/ghidra`, `pr/tools/TypeDump`: decompile the game's code (Ghidra, headless) and dump
  its types, to find what to hook.
- `pr/PORTING.md`: the project's full development log.

No game files and no ROMs are here or in any mod built with it: a mod makes the copies it
needs on the player's machine from their own game.

## Use

    git clone <this repo> kit          # or: git submodule add <this repo> kit, in a mod repository
    cd kit/pr && python -m venv .venv && .venv/Scripts/pip install -r requirements.txt
    .venv/Scripts/python tools/kit.py games
    .venv/Scripts/python tools/kit.py extract ff6          # pr/vanilla from your game

As a mod repository's `kit/` submodule, the tools work on that repository's `pr/` (its data,
builds and output): `prdata.ROOT`, `prkit.PR` and `deploy.sh` find it themselves
(`FF6PR_ROOT` overrides), and the mod's own tools put the kit on their path (`kitpath.py`).

Needs Windows, the game with BepInEx 6 (IL2CPP) and Magicite, the .NET 9 SDK, Python 3.12, and the
US v1.0 SNES ROM for the porter (never shipped).

The plugins run on .NET 6 (BepInEx's runtime), but their source is C# 12, so the .NET 6 and 7 SDKs can't
build them. The .NET 8 SDK is the oldest that can; `kit.py api` (`TypeDump`) needs 9. The .NET 10 SDK and
newer don't work yet: they default to C# 14, where `Reverse()` on an array returns nothing.

## Credits

BepInEx, Il2CppInterop, HarmonyX; Magicite by Silvris; Il2CppDumper, Ghidra. FINAL FANTASY is
Square Enix's; this is unofficial fan tooling.
"""

AGENTS = """# Working with the shared kit

- For FF6 field events, follow the [event porting workflow](pr/MODDING.md#porting-a-field-event).
  Keep shared translation rules in the kit and each mod's story and room bindings in its own repository.
- Use the [headless testing guide](pr/docs/testing.md) to verify generated scenes in the intended story state.
"""


def main():
    out = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_OUT)
    # *.wip: a session's draft beside the live file (PrKit/ArtSwap.layers.cs.wip ...), not reviewed, not compiled
    entries = [(s, n) for s, n in R.collect(PARTS, exclude=R.mod_tools) if n not in NOT_PUBLISHED
               and not n.endswith(".wip")
               and not (n.startswith("pr/tools/ghidra/") and n.split("/")[-1].startswith(MOD_PREFIXES))]
    entries.append((ff6_text.VWF_TBL, "pr/data/vwf.tbl"))  # the menu font's text table (description decoding)
    # the SNES chests' areas for the chest matcher (port_chests' area table), from a mod (MIT)
    entries.append((os.path.join(R.PR, "data", "snes_chest_areas.json"), "pr/data/snes_chest_areas.json"))
    entries.append((os.path.join(R.PROJECT, "mods", "worlds-collide", "LICENSE.txt"), "pr/data/LICENSE-WorldsCollide.txt"))
    # SNES map -> PR map table with offsets (tools/snes_maps.py; ids and offsets only, no game data)
    for f in ("snes_pr_maps.json", "snes_pr_maps_overrides.json", "snes_unused_maps.json"):
        entries.append((os.path.join(R.PR, "data", f), "pr/data/" + f))
    # SNES event -> PR map table for the event decoder/translator (tools/snes_events.py, event_translate.py;
    # learned from vanilla, no game data). a mod's own snes_event_*ted*.json go in its repo.
    for f in ("snes_event_maps.json", "snes_event_overrides.json"):
        entries.append((os.path.join(R.PR, "data", f), "pr/data/" + f))
    # SNES character sprites -> PR frames (tools/snes_charsprites.py): poses, frames, slots, groups and palette-slot
    # indices only; the colours are made from the player's own game at run time (no colour or pixel values)
    entries.append((os.path.join(R.PR, "data", "ff6_charsprites.json"), "pr/data/ff6_charsprites.json"))
    # the SNES origin of each line and forced act of the PR's battle scripts (tools/pr_battle_origins.py;
    # port_ai.drop_vanilla_ai_remnants): script ops, line keys, SNES event/message/monster ids; no text
    entries.append((os.path.join(R.PR, "data", "pr_battle_origins_ff6.json"), "pr/data/pr_battle_origins_ff6.json"))
    # the known-patch catalogue (tools/patch_catalog.py): per-game entries for patches many mods reuse; a mod's own
    # entries stay in its own file (KNOWN_CATALOG), which its tools register
    entries.append((os.path.join(R.PR, "data", "snes_patches.json"), "pr/data/snes_patches.json"))
    texts = {"README.md": README, "AGENTS.md": AGENTS, ".gitignore": R.GITIGNORE_COMMON, "pr/requirements.txt": R.REQUIREMENTS,
             "pr/modkit.json": R.manifest(keep=())}
    print("kit publish:", R.write(out, entries, texts, mit_license=True), "->", out)


if __name__ == "__main__":
    main()
