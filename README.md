# FINAL FANTASY Pixel Remaster modding kit

The shared base of this project's mods for the Steam FINAL FANTASY Pixel Remasters:
what turns an SNES FF6 mod into Pixel Remaster data, the library their BepInEx plugins
compile in, and the tools to build, test, package and install them.

## Play a mod

1. Download the mod's release ZIP and read the instructions inside it. For example, download
   `WorldsCollide-PR.zip` for FINAL FANTASY VI. [Worlds Collide releases](https://github.com/thomasjteachey/ff6pr-worlds-collide/releases/latest)
2. Close the game. On Steam Deck, switch to **Desktop Mode** to extract the files. In your Steam
   library, right-click the game and choose **Manage → Browse local files**. Use that folder, where
   the game's `.exe` is, for the rest of the steps.
3. If the mod requires BepInEx, extract the **Windows x64 Unity IL2CPP** build of BepInEx 6 into the
   game folder. Use the version specified by the mod. Check that `winhttp.dll` is next to the game's
   `.exe`. [BepInEx downloads](https://builds.bepinex.dev/projects/bepinex_be)
4. If the mod requires Magicite, extract the Magicite ZIP into the same game folder. Check that
   `Magicite.dll` is in `BepInEx/plugins/`. [Magicite downloads](https://github.com/Silvris/Magicite/releases)
5. Extract the mod ZIP into the game folder, keeping the folder structure inside the ZIP. Launch
   the game from Steam. The first launch with BepInEx can take longer while it prepares files.

On **Steam Deck** or **Linux with Proton**, use the same Windows BepInEx build. In Steam, open the
game's **Properties → General → Launch Options** and enter this before launching.

```text
WINEDLLOVERRIDES="winhttp=n,b" %command%
```

## Make a mod

Install the target Pixel Remaster through Steam on Windows. Install Git and Python 3.12,
then open PowerShell in the folder where you want to keep the kit.
[Git for Windows](https://git-scm.com/install/windows) · [Python for Windows](https://www.python.org/downloads/windows/)

If you're building a C# plugin, install the .NET SDK. Kit plugins target `net6.0`.
[Download the .NET SDK](https://dotnet.microsoft.com/download)

```powershell
git clone https://github.com/thomasjteachey/ffpr-kit.git
Set-Location ffpr-kit\pr
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe tools/kit.py games
```

Check that `games` lists the game and the right install folder. Keep PowerShell open in
`ffpr-kit/pr` and follow [game setup](pr/MODDING.md#a-new-game-ff5-and-the-others), then
[build your first mod](pr/MODDING.md#build-your-first-mod).

The mods have their own repositories and pin this one as their `kit/` git submodule.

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
  switchable features, master data and text, headless test runs, a test harness. See
  [game hooks](pr/docs/hooks.md) for patch groups and FF6 Esper equip policies.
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

## Use the kit in a mod repository

```powershell
git submodule add https://github.com/thomasjteachey/ffpr-kit.git kit
```

As a mod repository's `kit/` submodule, the tools work on that repository's `pr/` (its data,
builds and output): `prdata.ROOT`, `prkit.PR` and `deploy.sh` find it themselves
(`FF6PR_ROOT` overrides), and the mod's own tools put the kit on their path (`kitpath.py`).

The FF6 SNES porter also needs your own copy of the US v1.0 SNES ROM.

## Credits

BepInEx, Il2CppInterop, HarmonyX; Magicite by Silvris; Il2CppDumper, Ghidra. FINAL FANTASY is
Square Enix's; this is unofficial fan tooling.
