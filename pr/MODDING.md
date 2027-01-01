# Modding kit: any Final Fantasy Pixel Remaster

The kit (PrKit, 2026-11-11) is the shared layer for mods of FF1-FF6 Pixel Remaster: the tooling
that finds and extracts a game, writes and checks its data, builds, installs, packages and tests
a mod; and the plugin library every BepInEx plugin compiles in. A new feature is one class, and a
new mod is one command. PORTING.md holds the FF6 port's history and its lessons. This file is
how to build on them.

| Layer | Where | What it gives a mod |
|---|---|---|
| Game registry | `tools/prkit/games.py` | the six PRs, found through Steam's own library list, else the Xbox app's folders; every path (exe, `_Data`, bundles, BepInEx, Magicite, the Deck's copy) |
| Game data | `tools/prkit/data.py`, `magicite.py` | read the extracted tables/text; write a Magicite folder (changed rows only); check one loads |
| Scripts | `tools/pr_script.py`, `tools/pr_script_text.py` | find, print and change an event script from Python; any event, AI or battle script as text, one line per command, to read, compare or edit, and back to the game's JSON |
| Manifest | `pr/modkit.json`, `tools/prkit/mods.py` | every mod: its game, plugin, data, build steps, conflicts |
| Build, install, ship | `tools/prkit/deploy.py`, `package.py`, `bepinex.py` | PC + Steam Deck installs, player zips, BepInEx for a new game |
| Tests | `tools/prkit/headless.py`, `plugin/PrKit/TestRun.cs`, `Harness.cs` | headless runs (no window, no sound, no saves), commands over TCP |
| Plugin library | `plugin/PrKit/*.cs` (+ `PrKit.props`) | safe hooks, switchable features, master data/text, live data, gamepad fix |
| Start a mod | `tools/prkit/scaffold.py` | plugin + example feature + data script + test + manifest entry |
| Seeds in game (randomizers) | `plugin/PrKit/Seeds` (opt-in `<PrKitSeeds>`), `tools/seed_live.py`, `seed_info.py` | a randomizer's flags screen, its generator run in the background, seeds applied live and kept per save (Worlds Collide, Beyond Chaos), a run timer with splits, LiveSplit, tracker and races (`docs/hooks.md`, "Seed runs") |
| Multiworld rooms (Archipelago) | `plugin/PrKit/Multiworld` (opt-in `<PrKitMultiworld>`) | a randomizer joins an Archipelago room: `ApClient` (the server's protocol), `ApWebRoom` (a room link: its players, port and patch files), `ApSession` (checks kept until sent, items given in order and counted in the save, the goal, reconnecting: a mod says what its game knows), `ApSlotReader` (what a slot holds, for a generator that has no patch file), `ApJoin` (from a room link or an address to that slot, for a seed screen), `PortRoom` (an FF V port's `room.json`: its places by the port's own checks, its items as script commands), `ApTestServer` (a room to test against, offline or in the game harness). Game-free (Worlds Collide, Career Day) |

Everything is behind one command: `.venv/Scripts/python tools/kit.py <command>` (from `pr/`).

## A new mod in five commands

Read [what earlier ports got wrong](docs/port-lessons.md) first: what a player saw, why, and what finds or fixes it now.

```bash
.venv/Scripts/python tools/kit.py games                          # what's installed, BepInEx/interop/Magicite
.venv/Scripts/python tools/kit.py new-mod FiveJobs --game ff5    # plugin, feature, data script, test, manifest
.venv/Scripts/python tools/data_fivejobs.py                      # the mod's game data -> build/FiveJobs/magicite
.venv/Scripts/python tools/kit.py deploy fivejobs --pc           # build + install (the game closed)
.venv/Scripts/python tools/kit.py package fivejobs               # build/dist/FiveJobs-PR-0.1.0.zip
```

`new-mod` options: `--title`, `--id`, `--no-data` (a plugin only), `--no-plugin` (data only).
The scaffold's plugin builds as made (`PRKIT_BUILD=1` in `tests/test_prkit.py` checks that).

## A new game (FF5 and the others)

[What earlier ports got wrong](docs/port-lessons.md) lists the faults to expect; most came from tables and readers a new game
needs too (the line map, the room pairs, the ROM's own records of guests and gear).

None but FF6 is installed on this PC (2026-11-11). With one installed through Steam:

1. `kit.py games`: finds it from Steam's `libraryfolders.vdf` and `appmanifest_<appid>.acf`
   (`PRKIT_FF5_DIR=...` if it's somewhere else).
2. `kit.py setup ff5`: BepInEx 6 + Magicite copied from FF6's install (the same files for every
   PR), listed in `pr/games/ff5/install-files.txt`.
3. Start the game once yourself: BepInEx generates `BepInEx/interop` (the game's code as .NET
   assemblies) on that first start. Close it.
4. `kit.py games --write-props`: `plugin/PrKit/Games.props` gets the game's folder, so every plugin
   with `<PrGame>ff5</PrGame>` builds against it.
5. `kit.py extract ff5`: its tables, text and scripts -> `pr/games/ff5/vanilla` (FF6's stay in
   `pr/vanilla`). `kit.py api ff5`: every type/field/method -> `pr/games/ff5/vanilla/Assembly-CSharp.api.txt`,
   where hook targets are found. Decompiling (Ghidra, PORTING.md "Decompiled game code") takes
   the game's `GameAssembly.dll` and `global-metadata.dat` the same way.

The first `kit.py deploy` of a mod to the Deck sends BepInEx there and sets that game's Proton
prefix to load BepInEx's `winhttp.dll` (`tools/deck_winhttp_override.py <appid> <process>`).
A PC that must never push to a Deck keeps a note in `~/.prkit/no-deck-installs`: `kit.py deploy` and
`tools/deploy.sh` then install on the PC only, and `--deck` stops with the note's text.

## Microsoft Store copies

The Xbox app's copies take BepInEx 6 and Magicite like Steam's (seen in the game on FF1 and FF2 1.2.1.0,
November and December 2026; of FF3 to FF6 only the files were read). `kit.py games` finds one in
`<drive>:/XboxGames/<title>/Content` when Steam doesn't have the game and marks it `(Microsoft Store)`;
in Python it's `g.store`. What differs:

- **Text** is the group `message_xbox` (`Serial/Data/MessageXbox`); there is no `message` group. `GameData`
  and `MagiciteMod` follow the extract they're given (one with both groups counts as Steam's, so
  `kit.py extract` stops rather than put one copy over the other), and a mod for both copies needs its text
  in both groups (`kit.py package` warns when only the Store's has it). `LiveData` reads `message` only, so
  it doesn't apply a Store mod's text live.
- **Bundles** are named `<group>_assets_all.bundle`, without Steam's hash, and their text can start with a
  byte-order mark. `kit.py extract` handles both; the tools that look for `<group>_assets_all_*.bundle`
  themselves (the art and tile ones, `gamedata.py`) don't yet.
- **The exe** can't be read by other programs (`GameAssembly.dll`, `global-metadata.dat` and the bundles
  can), and the game starts through its package: start it from the Xbox app. `kit.py run` refuses a Store copy,
  and `kit.py deploy` doesn't push one to the Deck.
- **Saves** go to Xbox containers (`XGamingRuntime.SDK.XGameSave*`, kept in
  `%LOCALAPPDATA%\Packages\<package>\SystemAppData\wgs` and synced to the cloud), not to the folder
  `SaveSlotManager.GetSavePath` names. `ModSaves` works on that folder's file names, so don't count on it
  here: back up the saves, and expect a mod to use the player's own.
- **The porters** and `prdata.py` still expect the `message` group, and `deploy.sh` Steam's folder.

## Game data (Magicite)

Every PR keeps its data the same way: `master/.../Master/<table>.csv` (tables), `message/.../Message/<file>_<lang>.txt`
(text: `key<TAB>text`), map/battle scripts and other JSON in their own groups. A Magicite mod folder
holds only what it changes, plus `keys/*.json` per group naming each asset by the game's address
(`assetspath/.../AssetsPath.json`: `item` for a table, `Map_20011_2/sc_e_0021` for a map script).

```python
from prkit import data, magicite
game = data.GameData("ff5")                     # the extract
mod = magicite.MagiciteMod(OUT, game, keys_name="fivejobs")
items = mod.table("item")                       # an editable copy; only changed rows are written
items.set(1, "buy", 25)
new_id = items.add({"buy": 500}, copy_of=1)     # a new row from an existing one
mod.text()["MSG_ITEM_NAME_1"] = "Potion+"
mod.asset("battleextradata", "Assets/GameAssets/Serial/Data/BattleExtraData/battle_extra_data.json", {...})
mod.write()
problems, notes = magicite.validate(OUT, game)
```

`validate` (also `kit.py check <mod>`) flags what doesn't load or does nothing: a keys entry with no
file, a file no keys entry names, a table whose columns differ from the game's (it reads them by
position), a text line without a tab, an address that is the game's but for another file. Notes are
new assets and new row ids (often intended). BNW's and WC's folders pass with no problems.

Tables a mod usually touches (FF6 names; the other PRs share most): `character_status`,
`growth_curve`, `exp_table`, `item`/`weapon`/`armor`, `content` (names/icons for everything),
`ability`, `command`, `job_group` (who equips what), `monster`, `monster_party`, `monster_set`,
`product`/`product_group` (shops), `treasure_box`. Text: `system_en.txt` (names, descriptions),
`story_mes_en.txt` (dialogue). PORTING.md "PR data model" maps them in detail.

### Running the SNES porter (FF6: `tools/port.py`, `tools/port_<mod>.py`)

The porter first checks which tables the mod moved, using the code that reads them
(`tools/snes_tables.py`), and reads each one where the mod keeps it. It stops, naming the table, on
a move it can't follow. `--ignore-moved` overrides that. To see the verdict without porting, run
`python tools/snes_tables.py MyMod.sfc`. Details are in docs/porter.md "Moved tables".

The porter makes the mod's whole folder (`mods/<Mod>/`) afresh. Anything else kept there must be made
by the port too: a profile's `extra_data(rom)` returns `{file name: data}` written beside the rest (BNW:
`bnw_data.json`, and `bnw_dialog.json` remade from `build/dialog`'s line map).
One port per folder at a time, and nobody reads a half-written one (2026-11-20): `port.main` holds
`mods/<Mod>.porting` (a folder made atomically, `owner.txt` inside: pid, start, command) for the whole
port; a second port of the same folder waits for it (`PORT_LOCK_WAIT` seconds, default 900, then stops
naming the holder), and a lock whose process has ended is taken over. The port writes `mods/<Mod>.new`
and renames it over `mods/<Mod>` at the end, so `mods/<Mod>` is always the last complete port and a
failed port leaves it as it was. Installs and tests of a ported mod wait while `<Mod>.porting` exists.
Every step writes through `profile.out` / its `out_dir` argument, never a path of its own. Files several
ports share (an event flag allocation in `data/`) are written to a temporary file and renamed over.
Its log prints mod names and SNES text: with the output redirected to a file, set
`PYTHONIOENCODING=utf-8`, or a cp1252 console encoding error stops the port half-way.

**What the port could not carry over** (`tools/port_misses.py`, 2026-12-23). The porter builds each spell on a
vanilla template row and converts values with tables learned from vanilla; when a mod's value has no translation
the template's stays. Every port now ends by writing `port_misses.json` beside `port_report.txt`:

- `kept`: a spell whose SNES field (accuracy, elements, targets, mp, power; any other field when no battle
  column moved) differs from its template's while the PR columns that field decides still hold the template's.
- `twins`: a PR row no SNES record reaches (a monster's variant of a spell, a Coliseum or story copy of a
  monster) that shares its name with a row the port changed and kept vanilla's value where vanilla had the two
  equal.
- `unknown`: the porters' "not portable as data" counters, and a step the port skipped after an error
  (`steps: room overlays skipped (MemoryError)`).
- `lookups` (not gated): each learned lookup that had no entry, with its rows.

`kit.py port-misses show <port>` lists them. `kit.py port-misses check <port> --accepted
pr/data/port_misses_accepted.json` exits 1 on an entry the mod's accepted list doesn't hold; `accept` writes
that list (each entry with a `why`; a key may be a pattern, `monster:5*`). With no accepted list the check
passes and says nobody reviewed the entries. Chests, Coliseum wagers and monster places are not in the list.

**Two ports compared** (`tools/port_diff.py`): `kit.py port-diff A B`, each a port folder or a player zip (a
zip's Magicite folder lines up with a port folder). Master tables are compared by row id and column, text files
by message key, JSON by value; a file that only reformats is the same. `--only ability.csv`, `--json OUT`,
`--exit-code`.

**The mod's own file names** (`profile.file_tag`): the tag in `sc_ai_<tag>_NNN`, `<tag>_chests.json` and the
other files a port names itself. Set it in the profile to what the mod's released folders use; `PRKIT_FILE_TAG`
still works for tools that write those files outside a port.

Opt-in text a profile can ask for: `monster_names = True` (`tools/port_names.py`: the mod's monster
names onto the PR's keys, a key of its own for a monster whose PR key another monster keeps or that has none; with
`rename_all` every monster's, else only those the mod renamed); a `rage_descriptions()` method
(`{SNES monster: (first attack, second attack)}`: each Rage's description, `port_dances.describe_rages`;
other Rages get their two attacks' names); `dance_descriptions = True` (each dance lists its steps).

Equipment effects in the PR's data (what `port_effects` writes): a weapon's or armor's `wear_function_group_id`
names a `function_group` row of up to three (function, value1-3). Function 62 gives an equip ability:
value1 is an `ability` id whose `menu_function_group_id` holds the effect, e.g. function 60 = (stat 1 HP /
2 MP, numerator, denominator): ability 245 = HP +1/8 (Green Beret), 244 = MP +1/8, 286 = HP +2/8 (Red Cap),
287 = MP +2/8; abilities 256-259 = function 67 (MBlock +10/20/30/50). Function 67 with value1 directly is
MBlock + value1 (the porter uses it for +40 and the negatives). New group ids always come after the table's
current highest: several porters add rows to the same tables (`port_spells`, `groups.GroupTable`).

### A mod that rebuilt FF6's item list (FF6: `tools/item_identity.py`)

The porter puts SNES item slot s on a fixed PR row (`idmap.item`), which holds for mods that keep FF6's
list. A mod that moved items to other slots or changed their kind (T-Edition: a weapon in a shield slot)
sets `item_identity = True` in its profile (and `item_mod_items(rom)` for names its ROM doesn't hold in
the menu table: T-Edition's are Mato's full names). Each slot then gets its identity (the vanilla item of
the same kind and name), its row (the identity's, a free row of its table, or a new one) and a template
whose look the row takes; `idmap.ITEM_OVERRIDES` and a vanilla baseline in the mod's item numbering keep
every other porter as it is. `python tools/item_identity.py tedition` prints the choices. New rows a port
makes go in `prdata.ADDED_ROWS` and get `MSG_PORT_*` text keys. More drop slots than the SNES's two: a
profile's `monster_drop_slots(e)` and `game_constants` for the PR's `MONSTER_DROP_RATE_1..8` odds.

### More monsters and formations than FF6's (FF6: `tools/port_monster_ext.py`)

The porter reads FF6's tables at the US ROM's sizes: 384 monsters, 576 formations, AP for 512. A mod
that grew them (T-Edition: 512 monsters, 768 formations) writes the whole grown tables into its image
past the US layout and registers them from its profile's image build:

```python
import port_monster_ext as X
X.register(data, {"formations": (0x320000, 15, 768), "monsters": (0x324000, 32, 512), ...},
           monster_base=1000, monster_names=[...], special_names=[...], sprites=reader, event_maps={f: [maps]},
           formation_monsters={f: [(e, x, y, shown)]}, event_backgrounds={f: bg}, drop_slots={e: [4 items]})
```

`ff6snes.extended(rom, name)` then gives a table's (offset, size, count), or the profile's data: names,
a sprite reader (`sprite(e)` -> a `snes_sprites.Sprite`), where the mod's events fight each formation.
Names: formations, formation_flags, formation_ap, monsters, monster_items (US 4 bytes), sketches,
monster_graphics, map_properties. `idmap.monster(e)` is e + 1, or `monster_base + e` for a monster past
384 (`idmap.MONSTER_EXT`; the PR's own monster rows end at 611). From there the shared porter reads past
the US tables wherever it builds parties: `port_encounters.formation` / `formation_raw` /
`formation_ap`, random sets, the Veldt, monster-in-a-box chests. Parties of formations 600+ get ids of
their own, 30000 + 1000 k + f (under 600 nothing changes: 2000 + f, then 4000 + 600 k + f);
`port_encounters.first_party_id(f)` is the one a mod's event battles fight.

`port_monster_ext.port` (port.py runs it after the encounters; nothing without a registry) makes a PR
monster row per new monster a formation uses: a copy of a template row (the vanilla monster with the
same art, matched by sprite content; for a recolor the vanilla shape; else a normal monster of the
nearest sprite size as a stand-in), with the mod's stats, name (`MSG_PORT_MONSTER_NAME_<id>`), steals,
drops (`monster_drop_slots`), undead flag, elements, immunities, initial statuses, a special attack of
its own (ability 6000 + e from the SNES special byte, `MSG_PORT_MONSTER_ATK_<id>`), Sketch; and the
first party of every grown formation no random set needed, on a learned look (the background of the
SNES map where the mod's events fight it, the music its formation flags ask for, boss settings for a
boss). `monster_ext.json` beside the port lists each new monster's template and art kind (same /
recolor / new: the monster-art work) and the parties with their formations. A mod whose plugin runs the
monsters' SNES scripts (snes_ai) adds the new monsters to port_ai's export with
`port_monster_ext.snes_ai_extend(sa)` from its profile's extra_data (copies {PR id: e}, scripts, shims,
the grown formations' party slots).

### One mod, several tools: merging Magicite folders (`tools/magicite_merge.py`)

The game reads one copy of each asset: if two Magicite folders both ship a map group's `package.json`, an
entity file or the same partial master table, one folder's additions vanish. A mod built by several tools
(a porter, new maps, translated events) ships one folder, merged three-way against the game's own files:
`magicite_merge.merge(dest, [folder, ...])` merges JSON recursively (lists of objects by `id` or `name`,
so a package's maps and scripts and a layer's entities from both sides are kept), master tables by row and
column, text by key, and each group's `keys/*.json` into one file; two sides changing the same thing
differently is reported as a conflict (`tests/test_magicite_merge.py`). T-Edition's `tools/ted_build.py`
uses it: the porter's output (`mods/TEditionPort`) + `mods/TEditionMaps` + `mods/TEditionEvents` ->
`mods/TEdition`, then `prkit.magicite.validate`.

### SNES field maps as pictures, FFIV / FFV / FFVI (`tools/snes_tile_sources.py`)

`Source(game)` reads every SNES field map of the three games from the ROM: tile numbers per cell and
layer, each tile's pixels (under and over the sprites), FFIV's and FFVI's tile animation. Built for
Extra Options' SNES Tiles (`docs/snes-tiles.md`), useful to anything that needs to see or compare a
SNES room:

- `tools/snes_tile_register.py` finds the SNES map and offset behind every PR field layout of a game
  (`data/snes_tile_alignment_ff<N>.json`). Its `Colours` class locates any room-sized picture on the
  SNES maps by colour correlation (FFT), with no tile matched.
- `tools/snes_tile_room_view.py N <PR map id> --out DIR [--at SNES_MAP OX OY]` draws a PR room beside
  the SNES map at the chosen (or a given) offset.
- `tools/snes_tile_emu_check.py` sends the windowless emulator into every FFIV field map and compares
  the screen with the reader's picture: how to check a hand-written ROM reader against the game itself.
- Three facts about PR layouts that any tool working per cell needs, each a function of
  `snes_tile_register.py` (cached in `build/snes_tile_cache`):
  - `map_ranges(game)`: FFVI stores most rooms on a 64x64 sheet (the SNES map, many rooms to a sheet)
    and marks the room with a `MapRange` object. **The running game's layers are that rectangle only**
    (a 21x23 room has 483 cells, numbered inside the rectangle), so a cell index made from the stored
    layout's width is wrong for 406 FFVI layouts. FFIV and FFV have none.
  - `walkable_cells(game)`: where the party can stand (collision.json: 1 is a wall). A cell more
    than 8 across or 7 up/down from all of them was never on the SNES screen: what the SNES map holds
    there is often filler or leftovers the remaster painted over for its wider screen.
  - `paired(game)`: `data/snes_pr_maps.json` (next section) as (SNES map, offset) per PR map, with
    `sure` for pairs found by doors and chests rather than by tiles.
  - `stacks(data)`: a layout's tiles per cell and layer, **only the seven layers the game makes**
    (Bottom/Ground/Upper/Ceil Layer, Bottom/Ground/Upper Water). A layout can hold more: the map makers'
    notes (`流れ確認`, `滝確認` on FFVI's Lethe River), which the game never loads.
- `tools/snes_tile_report.py DIR [--csv FILE]` reads the `tile_parity.json` of the three games: totals
  per game and one row per room (cells shown, SNES cells, why the rest kept PR tiles).
- **World maps** are fields too: `Source.fields[WORLD + n]` (`WORLD` = 0x8000; FFIV overworld,
  underworld, moon; FFV worlds 0-4; FFVI World of Balance and Ruin), one layer, no animation.
  `snes_tile_register.py N --worlds` lays every PR world layout and world scene map on them (rows
  `"by": "world"`, `"wraps": true`; FFV and FFVI at (0, 0), FFIV's three shifted). Three facts about
  PR world layouts (`snes_tile_retile.in_place`, `docs/snes-tiles.md` "World maps"):
  - a world event (FFVI's sinking land, FFIV's Damcyan, FFV's) is a tile animation of two frames that
    the game holds on one or the other, with **no `TileAnimRegion` in the layout's files** to say so;
  - the first frame is **not always "before"** (Damcyan's is the ruin), and an animated tile's own
    slot need not be one of its frames (FFIV's 437 plays 436 and 405);
  - the sea is **blank tiles** over the PR's own water, and FFV uses one blank frame both for "the
    land is gone" and for "the cover is gone, see the layer beneath".

### SNES maps and places → PR maps (FF6: `tools/snes_maps.py`)

Anything an SNES mod places by map and tile (a chest, an NPC, a door, an event tile, a new room's exit) goes
through one table instead of each tool working out its own offsets:

```python
import snes_maps
snes_maps.to_pr(126, 55, 5)          # ('Map_30851_2', 55, 8): SNES map 126 (55, 5) on the PR
snes_maps.pr_maps(126)               # every PR map (room) of SNES map 126, with dx, dy, how and walk
snes_maps.snes_maps("Map_30851_2")   # the other way
snes_maps.map_data(rom, m)           # a map's properties, NPCs, event tiles, exits, chests
snes_maps.layout(rom, m), snes_maps.tile_props(rom, m), snes_maps.tileset(rom, ts)
```

One SNES map is often several PR maps (the PR split big interiors into one map per room, each drawing the
whole SNES layout but walkable only in its room; `to_pr` picks the room walkable at that tile), and one SNES
layout can be several PR maps (World of Balance / Ruin, story states). Each pair says how it was found:
`chests` (contents pair and the tiles agree), `exits` (reached by following doors: the SNES exit, the PR
object with a map_id at the same spot - GotoMaps, the world map's town entrances, doors in ev_*.json story
layers - their destinations and arrival points), `tiles` (the layouts agree: mutual information between the
SNES tile and the PR tile stack per cell), `layout` (an event copy: another placed map's layouts), `manual`
(`data/snes_pr_maps_overrides.json`; the world maps 0 and 1 are seeded there). Every pair carries `walk`: the
share of the PR map's walkable cells on SNES tiles that the SNES tile properties don't make walls (right
pairs 0.9+); pairs that don't walk where the SNES walks are dropped. `door` / `door-in`: rooms reached by
vanilla's doors from a pair (its doors on the SNES map's exits; `grow_doors`, from Beyond Chaos's entrance
index). Each pair also carries `world` (WoB / WoR / both / null: each side's nearest world map by its doors,
a hint) and `cross` (the SNES map is one world's, the PR map the other's), and `lookalike`: a tiles/layout
pair whose PR room belongs to another place (FF6 reuses interior layouts: Mobliz's inn and Thamasa's rooms).
Lookups list a map's own pairs first (chests / exits / manual, then doors, then tiles), so `to_pr` and
`pr_maps(m)[0]` aren't misled; **a tool that reads every pair should skip `lookalike` rows** (and `cross`
rows when it follows exits). 357 of 416 SNES maps are placed (2026-11-21); the rest are unused slots, scene
maps the PR redid as events, and a few with no confirmed match. `python tools/snes_maps.py build [--reuse]`
(needs numpy) rebuilds `data/snes_pr_maps.json`; `show <map>` and `pr <PR map>` print pairs. A layout can be
shorter than its map's size (the airship decks 6/10/13 and ~20 BG2/BG3 layers: BG1 32x16 under a 32x32 map);
`layout_rows` pads the rest with tile 0 as the field code leaves it (before 2026-11-29 they had no layout, so
the Blackjack's deck paired only by tiles, with castle map 67).
`pr_links(dir, detail=True)` gives a PR map's doors and arrival points with object ids, files and layers
(for editing doors in place); `PrDoors()` holds them for every map.

A mod with its own table addresses gives a `snes_maps.Tables` (T-Edition: `ted_maps.TED`, 511 maps, tables
in the ExHiROM expansion found from the field code's long loads); every reader takes it (`t=`). A mod on the
Japanese ROM is read through `tools/jp_layout.py` for the porter's tables.

### A new map from an SNES room (`tools/snes_rooms.py`)

The PR kept the SNES grid: each SNES cell is a stack of PR tiles (Bottom/Ground/Upper/Ceil layers on the map
group's atlases) plus a collision value (0 walkable, 1 blocked, 2-11 special). `snes_rooms.model(rom, m)`
learns from the vanilla rooms that look like SNES map m what the PR drew for each SNES cell: first by the
cell's SNES picture (`Look`: the map's graphics sets, palette and tilesets decoded, BG2 under BG1), then by
tile numbers with their neighbours, tier by tier (same graphics, same tilesets, same BG1 tileset); collision
by the SNES tile properties. `model.convert(bg1, bg2, tile_props)` redraws a room the PR never had in one map
group's atlases; `write_map` adds it to that group as a new map (files, package.json entry, keys,
map.csv / map_script.csv rows, an empty map script, objects on the map's own entity layer);
`clone_map` copies a vanilla PR map as a new map (its tiles and collision, cells to patch, its decoration
objects, your doors). `render` and `snes_picture` draw the PR and SNES sides as PNGs without the game.
`python tools/snes_rooms.py eval` measures it on held-out vanilla rooms (collision 98%).
`tools/mod_maps.py` (next section) is the full use for any mod; `tools/ted_rooms.py` the one-room example.

### Copies of the game's rooms and moved doors (FF6: `tools/room_clones.py`)

For a mod or a randomizer that builds a place out of the game's rooms: a copy of a room under a map number the game
doesn't use, with doors of its own, and rooms whose doors lead somewhere else. It needs no ROM of the game's when it
runs (the player's generator reads its tables from the seed's image).

```python
import ff6snes as S, room_clones as RC, port_encounters as E
c = RC.Cloner(vanilla, mod, {403: 75}, rewired={334: None})     # SNES map 403 is a copy of 75; 334's doors changed
S.extend(mod, own_rooms=c.own_rooms())      # before the port: 403's battles go to the copy, not to the room that had 403
...                                         # the port (port_encounters fills E.ROOM_SETS: {PR map id: monster_set id})
files = c.write(out, E.ROOM_SETS)           # the rooms' files, their key lists, the changed files of rewired rooms
c.map_rows, c.script_rows, c.door_rows      # rows for map.csv, map_script.csv and script.csv
c.boxes                                     # {PR map id: {treasure flag: event battle pack}}: seed_info.box_parties
c.problems                                  # what found no place: empty for a layout that works
```

`copies` and `rewired` come from the mod (its own list, or a comparison of the two images' exit tables). `groups` says
which of a copy's entrances one can walk between, when the mod knows; `map_row(copy)` gives columns of its map.csv row
over the source room's (`RC.settings(vanilla, mod, map)` reads the song and the Warp flag from the SNES map's settings).
A copy keeps the room's tiles, collision, layer changes, lights and animated tiles; it has no people, events or save
points but those the mod gives it: `people={SNES map: [room_people.Person(...)]}`, each with its tile, look, the script one
gets by talking and the story flag that takes it away, in a copy or in one of the game's own rooms (`tools/room_people.py`).
`no_saves` names the game's maps whose save points the mod took away. New map ids start at `mod_maps.FIRST_MAP_ID`, new treasure flags at `mod_maps.CHEST_FLAGS`.

- `data/snes_room_doors.json` (`python tools/room_doors.py build`, needs the ROM) says for each entrance of each SNES
  map which PR object it is, where one stands having come in by it, and which PR room holds it. A door is never placed
  by a tile offset alone: the PR moved many.
- `room_clones.game_files(rewired)` lists the game's files a copy may need, for a mod's player bundle.
- A moved door (`tools/moved_doors.py`) is a plain GotoMap where one arrival point will do. Some need more: two SNES maps
  that are one PR room at different times (Narshe before and after the ruin), a house the PR has once for each world, an
  event on the door's own tile, a scene that waits where one lands, flags the mod sets on the way in. Those become doors
  with a script of their own, as the game has them; no plugin code runs for them. `rules=moved_doors.Rules(...)` gives the
  script ids and names, the flags per map (`enters`), the first free flag for the versions and the walls the mod opens.
  `c.doors.left` lists the entrances the PR has no place for, each with its reason.
- For the people's scripts: `SysCall "KIT:save_here"` lets the player save on the tile he stands on until he leaves it
  (`PrKit/FieldSaves.cs`, all games: `FieldSaves.Enable(harmony, active)`, harness `kitsave`). `"KIT:party_menu 4|5|6,7 12"`
  opens the game's menu for three parties with these characters locked in theirs, as the opera's locks two, and 12 out of
  reach (`PrKit/Ff6/FieldParty.cs`: `EnableMenu(harmony, active)`; `Parties()`, `Active()` and `SetParties(...)` read and set
  all three). A mod that brings everyone in at a level of its own sets the seed rule `first_level=1`
  (`profile.seed = seed_rules.SeedRules(...)`), so that nobody has the game's. `PrKit/RowMenu.cs` (every game with rows):
  `RowMenu.Enable(harmony, active)` makes the main menu's Formation change rows at the first pick and never places; harness
  `kitrows`.
- `door_check.DoorCheck(c, files)` reads the written files back and compares every door with the mod's table, in both
  worlds, every version of the room and every outcome of the event on its tile: `.wrong` must be empty. `.walk(landings,
  story)` gives every entrance one can get to from some landings, through all the doors.
- `room_clones.world(files, c.report()["rooms"])` is the finished layout for `prkit/room_walk.World.explore`, which
  walks it on the game's collision, through doors, layer changes and scripts that move the party: which cells a party
  reaches from a start, and which doors lead nowhere. A mod's test should compare that with the mod's own table.

### A mod's new and changed maps (FF6: `tools/mod_maps.py`)

The porter's map step. A `--rom X --name Y` port runs it after the data (`profile.port_maps`; `--no-maps` leaves
it out), and `python tools/mod_maps.py MOD.sfc [--json report.json] [--build OUT --name Mod]` runs it alone.
- `locate(mod, vanilla)` finds where the mod keeps each map table from the field code that reads it, as
  `snes_tables` does for the data tables: properties, layouts, NPCs, event tiles, short and long exits, chests,
  palettes, graphics sets, entrance events, tile properties, tilesets and battle packs. A per-map list is voted
  in two parts, its offsets and its records, so a mod that moved only the records is followed. A pointer table
  also gets the base the code adds to it (`ADC #imm` after the read). The map count comes from the offset lists.
  It returns a `snes_maps.Tables`. It finds T-Edition's hand-found `ted_maps.TED` unaided, and RotDS's 512-map
  tables in the ExHiROM half, with its layouts re-based to 51/0000.
- `diff(mod, t, vanilla)` classes each vanilla map: `same`; `records` (NPCs, event tiles, exits, chests or a
  palette only: the event, chest and art steps' work); `cells` (BG1/BG2 cells redrawn, or tiles that walk
  differently); or `room` (a new room on the slot: its own layout, size or graphics sets).
- `Builder` makes the PR maps. A new map (slot 416+) is a copy of the PR room(s) of the vanilla map whose layout
  it still uses (`clone_map`, with changed cells redrawn), else a room converted by `snes_rooms.Model`. A
  `cells`/`room` vanilla map keeps its PR map(s), with the redrawn cells patched in place
  (`snes_rooms.patch_map`: tilemap and collision at the vanilla path, named in `keys/mod_maps.json`). Doors
  become GotoMaps (the doors on vanilla maps that lead in included), arrival spots become PointIns, and chests on
  new maps become chest objects (flags 300-369). NPCs and event tiles go into the report (`mod_maps.json` in the
  mod's folder) with their PR spots, for the event translator. PR map ids start at 644 and script ids at 629.
  Ids stay put from port to port (the last `mod_maps.json`).
- A mod's own rooms and rules go in a subclass: `tools/ted_maps.py`'s Builder is T-Edition's (its location
  names, its rooms that replace vanilla rooms, Falcon and Ultima fixes, its events).
- A redrawn cell takes a tile of the map's own atlases first, then of its group's others, which join the map's
  tilesets. **The game draws a room from its first tileset alone** (`MapTileGroupData.TileTexture`; none of its own rooms
  names two), so a mod's build ends with `one_sheet.lower(folder, room colors file, {PR map: map id})`: it puts each such
  room on one sheet, moves the numbers in the room's scripts along, and writes into the room colors file which tiles of
  the other sheets go to squares the room's own leaves empty (`RoomColors` copies them there while the room is up). The
  packager warns of a room that still has two tilesets. A cell no rule has a tile for takes the nearest one of its wall or floor.
- Not yet: a new room's random battles and song wait for the encounter and music steps to name a monster set and BGM
  (`map_extra`). A whole new room on a vanilla slot is drawn over the PR map's area, and that map's own doors and
  arrivals stay where the PR had them.

### A mod's rooms in other colors (FF6: `tools/snes_room_colors.py`, `tools/ff6_palettes.py`; `PrKit/RoomColors.cs`)

An SNES map names one of the ROM's palettes, so a mod makes a snowfield of a green field, or a blue palace of a brown
castle, without drawing a tile. The remaster's tiles are painted, one atlas for all rooms of a group.
- **In the map step**: `Builder.room_colors` finds every room whose tiles were painted for other colors, and writes
  `room_colors.json` beside the maps: a table of colors per place (one look, one group of tiles; `tools/color_grade.py`)
  and the PR maps that use it. The table is fitted from the remaster's own painting of the room to the colors the mod's
  SNES picture shows in the same cells (`fitted`), because the remaster paints some rooms in other colors than the
  SNES had: vanilla's palette against the mod's would grade those wrong. It keeps the remaster's light and shade, leaves
  a color that didn't change alone, and is dropped when it doesn't bring the room clearly nearer. A look the remaster
  has painted itself in that group needs none (`own_look`). `room_pairs` {map: pairs} sets a room's colors by hand.
  `python tools/snes_room_colors.py MOD.sfc` lists the vanilla maps a mod recolored.
- The SNES picture of a room honors the priority bit: a BG2 tile with it (a column's shaft, a curtain, the dark beyond a
  door) lies over a BG1 tile without it.
- A converted room is drawn as far as the screen reaches from a cell the party can stand on (`SCREEN`), so high walls and
  cliffs don't end in black, and the void's own tile reaches as far as the remaster's.
- Which tile a cell gets (`snes_rooms.Model.stack`): a tile seen only in another atlas is drawn by the group's atlas that
  holds the same picture (`twin`: the castles repeat most of theirs); furniture on BG2 comes from other cells with that
  BG2 tile (`_over`); a ledge's see-through edge gets the wall behind it (`backed`). A copy of a room is void where the
  remaster draws those cells in another of the vanilla map's rooms: `Builder.gaps` redraws the ones among changed cells.
- One atlas name can be another image in each map group that has it (67 of the game's: the first tiles agree, the lamps,
  furniture and moving tiles after them don't, so tile 253 is a chair in one castle and a sword in the next). The learned
  tables name such a tile after its group (`snes_rooms.variants`, `_learned`), and a room takes it only in that group or
  as a `twin`.
- What no rule knows, a mod sets by hand: `Builder.adjust_patch` (a copied room's cells) and `adjust_convert`.
- **In the plugin** (FF IV, V, VI): `RoomColors.Install(harmony, file)` once and `RoomColors.Tick()` every frame. The
  atlases are repainted in place on the GPU (`PrKit/PaintedTextures.cs`) while the party is in such a room, and put back
  in the next. A room's `tiles` (the entry above) are copied in first. No picture ships. An add-on with room art of its own leaves a room to the mod while
  `ArtClaims.By(ArtClaims.OfRoom(map))` names one.
- By tile sheet instead (`sheets` in the same file; `tools/ff6_palettes.py` writes it): every map that draws with a sheet
  takes its change, with the sheet's animated colors, the pictures behind and before the map and the water's color. For a
  mod or a seed that changes the palettes themselves; `Install` again with each seed's file, null for the game's colors.
- Harness: `roomcolors` (the room's or the sheet's state, how many textures are repainted).

### A mod's new BG3 layers (FF6: `tools/snes_bg3_overlay.py`, PrKit `Events/RoomOverlays`)

The PR has no BG3 layer: vanilla's BG3 water and mist are painted into each map group's own tiles. A room the mod
gives a BG3 layer vanilla's lacked (Brave New World floods the ladder room of the Cave to the Ancient Castle, SNES
maps 401/402) would lose it, since the map step redraws BG1/BG2 cells only. The porter runs this step after the
map step (`port.port_room_overlays`: on with the map step, a `--rom` port, or with `profile.room_overlays = True`,
as BNW's profile has it; a seed generator's port skips it; an error is logged and the port goes on), and
`python tools/snes_bg3_overlay.py MOD.sfc [--out DIR] [--maps ...]` runs it alone (about 15 s a map).
- `bg3_maps` picks the vanilla slots whose mod room has a BG3 layout where vanilla's has none. A BG3 the mod
  changed where vanilla already had one is logged, not drawn: the PR's tiles show vanilla's.
- `capture` starts the SNES on the map at points across it and takes each screen four times with Snes9x's layer
  switches (all, all but BG3, BG3 alone, none). A pixel BG3 changes on screen is BG3's, placed by the BG1 scroll
  plus the game's `screen_origin` (FF VI: (-8, 1); without it BNW's pool stood half a cell right of its ladders).
  The blend under it is fitted (`blend_errors`: opaque, half, add, sub, half sub). FF VI's water is half.
- An animated BG3 (BNW's pool: 8 pictures, each held 8 SNES frames) is found first (`probe`: BG3 alone watched
  for 256 frames on the first screen that shows it; `cycle` finds the period and holds). Every screen is then
  taken once per picture, in the middle of its hold, from a save state, so the four layer switches see one
  moment (the boots are frame-exact, so all screens keep one clock). BG3 that changes without a cycle keeps one picture.
- `covers_sprites` finds whether the layer covers the characters too (BG3's priority bit, as BNW's pool and FF VI's
  mist): the party stands on a cell the picture covers, one moment is taken with BG3 on and off (a save state), and
  the party's pixels are fitted (`sprite_order`). It records `over`: `sprites` or `tiles`.
- It writes `room_overlays.json` and `room_overlays/snes_<map>.png` (plus `snes_<map>_<n>.png` for a cycle's other
  pictures) into the port's Magicite folder, one entry per PR room the `snes_maps` pairing is sure of:
  `{"pr_map", "png", "x", "y", "blend", "over"}`, and `"frames"` and `"timeline"` (one cycle of [frame, SNES frames held])
  when BG3 animates. The pictures are cropped to the cells BG3 shows on; x, y is the PR cell under the picture's cell 0, 0.
- In game, `PrKit.Events.RoomOverlays` draws each picture as a sprite parented to the room's ground layer mesh, in
  front of its nearest tile, at alpha 128 for a half blend. With `over: tiles` the upper layers and the characters
  stay over it; with `over: sprites` it goes just past the field camera's near plane, after everything that camera
  draws (queue 4000), so a character in BNW's pool is under the water as on the SNES. The
  layer meshes are a window around the camera's centre cell (`BaseMapRenderer.centerCellX/Y` sits at the mesh's
  local 0, 0), so the picture moves back by a cell each time the window refills: in a postfix on
  `BaseMapRenderer.UpdateMapScrollIfNeed`, the moment the field moves the window, not in the next `Update` (which
  left the picture a cell off for a frame at each crossing: BNW's pool flashed on the Deck). An animated picture
  steps through its frames at the SNES's 60.1 frames a second. FeatureHost starts it; a plugin
  without one calls `RoomOverlays.Start()` once and `RoomOverlays.Update()` every frame (BNW's `BnwRunner`). Only
  the first kit copy that finds overlays draws them. Harness: `overlay [off|on|renderers|where]`.
- Overlays aren't a port package (`PortData`), so they don't wake the event, shop or reward hosts.

### SNES events → PR scripts (FF6: `tools/snes_events.py`, `tools/event_translate.py`)

An SNES mod's events (a new scene, a changed NPC, a quest) are bytecode in banks CA+; the PR's are JSON
scripts (`tools/pr_script.py`). Two kit tools turn one into the other:

```python
import snes_events as E, event_translate as T
rom = E.load("us")                         # "jp", or a mod's: ted_events.load() (its own commands)
prog = E.Program(rom).walk_all()           # every script from every map's entrances, tiles and NPCs
prog.coverage()                            # reachable instructions, unknown opcodes (0 on US/JP/T-Edition)
for ins in E.script(rom, E.parse_addr("CC/B148")): print(ins)
sc, t = T.translate(rom, 0x2B133, "sc_my_scene", snes_map=20, prog=prog)   # a PR script (pr_script format)
t.stubs, t.after                           # what's left per command class; after-battle / arrival scripts
```

`snes_events.py`: field commands with sizes from the ROM's own command table, object queues, the world
map's vehicle scripts (after a load of maps 0-2), branches/calls/choices/switches followed; a mod adds or
changes commands with a `Dialect` (and its map tables with `Tables`: T-Edition's are in `ted_events.py`).
`snes_events.py coverage us|jp|all`, `map <n>`, `dump CA/xxxx`. A mod's ROM loads through its own module,
which registers it in `snes_events.LOADERS` at import (`load("ted")` after `import ted_events`); on the command
line add `--module <its module>`, e.g. `coverage ted --module ted_events` (event_translate.py takes it too).

`event_translate.py`: `learn` pairs each vanilla SNES scene with the PR scene that shows its dialogue
(dialog_map) and ties SNES event bits to PR story flags, songs to BGM, sounds to SE
(`data/snes_event_maps.json`; hand ties in `data/snes_event_overrides.json`). `Translator` emits PR
ops command class by command class (flow, dialogue, flags, puppets, battles, warps, gifts, party, music,
screen); a mod subclasses it for its text (`dialog(key)` -> message keys), its NPCs (`npc_entity(n)`) and
new places (`place(map, x, y)`), and gives a `FlagAlloc` for bits vanilla's PR has no flag for. What
it can't translate is a `SysCall "SNES:<command>"` stub with the SNES bytes in its comment, counted.
`validate` compares 12 translated vanilla scenes with the PR's own (dialogue order, flags, items,
battles, maps); `tests/test_snes_events.py`. A battle ends the script (the PR's Encount names the
script to run after it), and so does a map load (ChangeMap names the arrival script): a scene can be
several scripts, each listed in its map's package.json.

What the kit translator does by itself since 2026-12-09 (moved out of T-Edition's dialect, so every
port gets it):

- NPC visibility: setting an untied NPC show bit (300-6FF) shows or hides the NPC's PR entity in
  the room (`npc_show_bits`, `untied`); hiding or deleting an NPC the PR room has no entity for is
  nothing, and showing one records it in `needs_npcs` for the builder to add.
- The room's colors (50-57, 60, 61): `snes_tints.py` keeps what the commands have made of each palette color and the script
  gets the one `ColorFade` closest to it: a loop of steps is one fade of the same length, a change to a few palettes or
  to the people alone shows nothing, 55 flashes in its own color.
- Tile changes (73/74/75): a change over a TileAnimRegion cues it, a change the PR map already
  shows is nothing, any other becomes `SysCall "KIT:tiles px,py=sx,sy[:attr] ..."` (`tiles_command`,
  `tiles_call`: cells copied from the same PR map, `snes_rooms.tile_plan`, with the cell's collision
  on passability changes). PrKit answers it (`PrKit/Ff6/FieldTiles.cs`, since 2026-12-09, was
  T-Edition's TedTiles.cs): the plugin opts in once with
  `PrKit.Ff6.FieldTiles.Enable(harmony, () => modActive, cellsPath)` (T-Edition, BNW and Beyond Chaos
  do). `cellsPath` is the mod's optional walkability table `{pr map: [[x, y, load-time collision],
  ...]}` (T-Edition's `ted_tile_cells.json`, `ted_events.py tilecells`). A mod overrides `plan_tiles` /
  `room_offset` for its own layouts and rooms; `tiles_command = None` keeps the old stub. TedPlugin
  still answers `TED:tiles` (builds before the change) and the harness's `tedtile` (now `tiles`).
  Cells are x, y in the room's `tilemap.json`. A layer's `MapTileUvDatas` holds only the map's
  `MapAssetData.mapRange` (Map_20451_1: a 64x64 tilemap, range 0,18 27x37): cell i is tilemap
  (range.x + i % range.width, range.y + i / range.width) and its TileId is the tilemap's gid; the
  game's world-to-cell conversion counts from the range's corner too. Before this, T-Edition's tile
  changes never showed in game (it indexed by a layer width that is always 0, wrote gid - 1, and
  keyed its walk table by map id where the file has map names). Harness: `tiles map`, `tiles at X Y`,
  `tiles where`, `tiles apply ITEMS`; check batch `build/batches/ted-kit-tiles-player.json`.
- Kit SysCalls (`PrKit/SysCalls.cs`): `SysCall "KIT:<name> ..."` lines are the kit's own commands for
  engine behaviour every port needs. `SysCalls.Register(harmony, "KIT:<name>", handler, active)` answers
  one; the first copy of the kit to register a name answers it (each plugin compiles its own copy, so
  Extra Options beside a mod never doubles a call).
- Sounds: `data/snes_event_overrides.json` `se` adds 9 ties `learn` lacks (learned ties win).
- Party: 88 → RemoveCondition, 46 → ChangePartySlot, a run of 8D over all 14 characters →
  everyone unequipped, 40/7F giving a character its own properties or name → nothing (the PR's
  join does that).
- Engine bits 1B0-1CF the PR keeps no state for → nothing, and `if_battle_bit_clear 40` right
  after a battle → won (Encount ends a loss in game over).
- Split rooms: a warp to the event's own SNES map at a tile inside the room it runs in stays in
  that room (`_same_room`, `same_room_ok`). The shared inn interior, SNES map 206, is four PR
  inns.
- The case word (1A0-1AF, later on 2026-12-09, was T-Edition's dialect): a call to the ROM's facing
  routine (found by its bytes, `facing_routines`) and tests of 1B0-1B3 → `BranchByPlayerDirection`;
  the party loads (DE-E4) and the roster bits (2E0 + c recruited, 2F0 + c available) → `BranchByCharacter` / `BranchByLeader`; word set/add/sub/compare on the
  shared counters (`WORD_VARIABLES`) → `Calc` / `Branch` on their ScenarioVariable; BE switches after
  either. 1B5 (cleared by the map load; scenes guard a once-a-visit run with it) reads as clear, like
  the other walk-in bits (`STATIC_ENGINE_BITS`, a review note: the PR entity may run again in the
  same visit).
- Shops (9B) → `SysCall "KIT:shop <PR product group>"` (`shop_command`, `shop_groups`; default: the
  porter's stock match of vanilla's shops, `vanilla_shop_groups`). PrKit opens the group with the
  game's own opener (`PrKit/Ff6/FieldShops.cs`, `FieldShops.Enable(harmony, active)`; harness
  `kitshops off` logs the shop and goes on, for headless runs).
- One character's 8D → `SysCall "KIT:unequip <PR character>"` (`unequip_command`;
  `PrKit/Ff6/FieldEquip.cs`, which also answers `KIT:optimize`; `FieldEquip.Run(command, who)` for a
  mod's own call names; harness `kitequip <id> [unequip|optimize]` lists the slots, where the PR's empty
  slot is a placeholder item: content 93 for hands, 198-200 for head, body and relics). TedPlugin opts
  in, and its `TED:`/`BNW:` unequip and optimize calls use it (batch `ted-kit-timers-equip-player`).
- Field timers (A0/A1) → `SysCall "KIT:timer_start <n> <frames> <flags> <script>"` / `KIT:timer_reset
  <n>`, the expiry event translated as a script of the room (`timer_command`, `timer_script`).
  `PrKit/Ff6/FieldTimers.cs` (from T-Edition's TedTimers): `FieldTimers.Enable(harmony, active)`, and
  the plugin calls `FieldTimers.Update()` each frame and `FieldTimers.OnGUI()` (the countdown).
  T-Edition uses it since 2026-12-09 (TedTimers.cs removed): its translator writes the `KIT:` calls, and
  TedPlugin still sends `TED:timer_start/_reset/_left` from older builds to the same timers.
- Conditions (2026-12-24): C0-C7 jump when any of their terms holds, C8-CF when all of them do (`snes_events.matches_any`;
  the engine's C0/B2C8 and C0/B32D). The kit had them the other way round, and guards of two or more terms with it.
- Who is in the parties (2026-12-24): a run of 3F, and 3C → `SysCall "KIT:party <PR character>:<party> ..."` /
  `"KIT:party_order ..."` (`party_command`). `PrKit/Ff6/FieldParty.cs` answers them: `FieldParty.EnableEventCommands(harmony,
  active)`. The active party never empties, also across a warp: the old members stay until the first new one arrives.
  Harness: `kitparty [<character>:<party> ...]`. `PrKit/Ff6/EventCommands.cs` turns on every `KIT:` command of FF VI's
  translated events in one call.
- An actor the room hasn't loaded (2026-12-24, FF IV, V, VI): `PrKit/Events/MissingActors.cs`, `MissingActors.Enable(harmony,
  active)`. The PR's script waits for good on a puppet whose entity isn't there; it is left out instead.
- Story bits no walked event sets (or none clears) have one value for the whole game (`Program.constant_bit`), so a test of
  one is decided when the scene is translated.
- Poses, speeds, diagonals, jumps, sounds that loop, volumes, statuses and HP per character, the mosaic, battle bits
  nothing tests: translated (2026-12-24). A command the PR has no form for keeps its stub with the reason
  (`NO_PR_FORM`, and `left(ins, why)` at the place that decides).
- FF VI's "songs" that are a place's noise (wind, windy shore, waterfall, explosions, the burning house) play as the PR's
  environment sounds, as its own scenes do (`snes_event_overrides.json` `song_env`). F6 82 lowers the effects through
  `KIT:sound_volume` (`PrKit/Events/SceneSounds.cs`; the scripts' own SetVolume takes the player's music setting for them),
  and F5's and F6 83's place is PlaySE's pan.
- A mod's dialogue: `index_dialog_hook(<port_checks>/<Mod>_dialogue.json)` gives its own dialogues'
  keys and choice keys, and the PR's keys for a dialogue the index doesn't list (the porter wrote the
  mod's text onto the PR's own lines).

Stub census (every reachable instruction translated once with its map's first PR room;
`event_translate` hooks only, no mod dialect):

| ROM | Before (2026-12-09) | After | With a runtime tile command |
| --- | ---: | ---: | ---: |
| Vanilla US, 44,016 instructions | 6,465 (14.7%) | 5,219 (11.9%) | 4,738 (10.8%) |
| T-Edition with its dialect, 60,827 | 5,980 (9.8%) | 5,894 (9.7%) | (had `TED:tiles`) |

`KIT:tiles` is the kit's default since later on 2026-12-09: vanilla then measured 4,269 (9.7%) with
`tiles_command = None` (other translator work landed the same day) and 3,788 (8.6%) with it, map class
700 → 219; T-Edition's count doesn't move (same cells, new name). The census is a script that translates
each reachable instruction once with `Translator.instr` (no recursion into calls or continuations), with
one translator per SNES map on its first PR room.

Vanilla by class, before → after: object 1,337 → 1,066, map 1,070 → 700, sound 856 → 770,
flag 479 → 172, party 393 → 198, flow 1,245 → 1,228. T-Edition's dialect already did these
things, so its count barely moves; the work now sits in the kit. What's left: dialogue with no PR
key (vanilla only), untied sounds, NPCs the PR room lacks (a builder adds them from `needs_npcs`), BG
scrolls and palettes, and the world map's vehicle scripts.

Return of the Dark Sorcerer (21,669 reachable instructions, kit `Translator` with its dialogue index
and songs, `native_random_jump`; tests of 1B4 count as translated when both trigger kinds translate
them, as the binder decides 1B4 from the trigger): 1,770 (8.2%) after the case-word work, 1,345
(6.2%) with shops, timers, one-character unequips, 1B5, the facing routine's own body and the index
hook. Left: sounds the PR has no SE for (414), NPCs the PR room lacks and their spawns (278), the
world map's vehicle scripts (132), BG palettes and scrolls, and 7B (party restore, 28).

### Porting a field event

Use the [batch binding review](docs/event-bindings.md) to suggest PR rooms, triggers and arrivals
from the inventory and stage approved bindings in a Magicite build.

A blind port (`port.py --rom`) binds the confident matches with no review: `tools/event_autobind.py`
([Automatic binding](docs/event-bindings.md#automatic-binding)). It adds the NPCs and step-on tiles
the PR room lacks, Nops cosmetic stubs, switches off the PR scenes of triggers the mod removed and
lists every trigger it left, with the reason, in `mods/<Mod>/event_bindings.json`. A mod with a
reviewed manifest or its own builder doesn't need it (`--no-events`).

Start a port with an inventory of the patched ROM's event code.

```powershell
python tools/event_port.py MyMod.sfc --json event-inventory.json
```

The report pins the source and base ROM by SHA-256. It groups changed script units by the entrances,
NPCs, and tiles that reach them and lists undecoded commands and unwalked entries. Check those gaps
before using the inventory as a checklist. The preflight stops before decoding if the configured
table offsets produce misaligned records. Use `--ranges` for extra event-code banks. For relocated
tables or new commands, register a loader in a mod-owned adapter and
run `event_port.py loader_name --module my_mod_events --base us --json event-inventory.json`.

The inventory follows calls into extra code banks that it can identify and shows added callees
with their addresses and opening commands. Review those calls before classifying a scene as
shortened. For example, BNW moved its Ebot's Rock chest logic into bank E6. The FFVI porter reads
the coral threshold and reset rule from that routine and applies them to Pixel Remaster's native
chest, which shares a counter with the native coral pickups.

Some SNES bits are not story flags in Pixel Remaster. A battle bit can switch on a rule that a PR
battle script runs as a SysCall, and an event bit can be an important item. List those bits in
`data/snes_native_bits.json`. The FFVI porter (`tools/port_native_bits.py`) checks the mod's events
against them. When vanilla sets a listed battle bit and the mod never does, the PR's SysCall is
switched off. When the mod sets or clears a listed item bit where vanilla doesn't, the item is given
or taken at the start of the PR script that shows the scene's next dialogue. If the mod replaced a
chest with an event that sets the bit, the PR chest at that spot holds the item instead.
`event_diff.py` lists each changed scene's bit and item commands under `state_added` and
`state_removed`.

When the layout preflight fails, scan the ROM and review the proposed offsets before inventorying
its events. Run these commands from `pr/`.

```powershell
python tools/event_layout.py MyMod.sfc --json event-layout.json --scaffold tools/my_mod_events.py
python tools/event_port.py my_mod_events --module my_mod_events --base us --json event-inventory.json
```

The report uses headerless file offsets and lists the engine reads, pointer spans, and event
references that support each candidate. Discovery recognizes the vanilla entrance pointers,
event tiles, and NPC records (3, 5, and 9 bytes). It locates moved bases through recognizable
field-loader code and scans for packed tile and NPC tables. Unknown or ambiguous layouts exit
with status 2. Review the candidate evidence and use `--map-count` or repeated
`--select npc_ptrs=500000`-style arguments to supply known values. The scaffold is written once all
three tables pass layout checks. Review the inventory's decoding gaps to identify code banks and
command or dialogue changes the adapter still needs. `--ranges` on discovery sets the full code
range list, using hexadecimal offsets from CA/0000. `--code-end` sets the NPC event cutoff.
To check a registered loader while keeping its command and dialogue decoder, run
`event_layout.py loader_name --module my_mod_events --json event-layout.json`.

Keep the port's decisions with its adapter or profile. Bind each source trigger to a PR room and
entity, and supply mappings for the mod's story flags, dialogue, encounters, and arrival points.
Only enable scenes with a reviewed binding. A clone can share the original room's tiles and still
have different walkable space, entities, and story state.

Bind each event to the actual PR interaction before compiling it. For a tile event, read the PR
object type from the matched entity. An examine object (5 or 10) and NPC talk set SNES bit `1B4`.
Step-on triggers and room entrances clear it.

```python
import event_port as EP

t = T.Translator(rom, script_name, snes_map=snes_map, pr_map=pr_map, prog=prog, alloc=flags)
draft = EP.compile_scene(t, entry, kind=kind, object_type=object_type)
# rooms maps PR room names to (map group, map folder).
EP.stage_scripts(mod, [draft], rooms)
```

`compile_scene` sets the interaction and handles continuations. `stage_scripts` registers the room
scripts and refuses a batch with unresolved commands, missing formations, or conflicting scripts.
Review `draft.review` for inferred arrivals and other translation choices that need a gameplay check.
The mod binds the trigger's script ID in the entity layer and `script.csv`, or grafts an entrance
into the room script. Native PR event builders can use `pr_script.list_in_map` for scripts and
entity layers. Call `pr_script.require_continuations` on the assembled output before packaging it.

A mapped `Encount` resumes in the same PR room. A named `ChangeMap` continuation belongs in the
destination room's `package.json`, even if another builder owns that room. For field scenes that
call battle-containing subroutines, give equivalent entry points one shared
`T.BattleContinuations("sc_mod_cave_after_battle")` instance via `t.battle_continuations`.
Use a unique prefix and share the instance only within one decoded program and equivalent hooks,
flags, and entity bindings. The kit keeps the caller's return path for ordinary SNES field calls
(`B2`) across a battle. Check repeated calls and returns across a warp separately. The mod supplies
any special defeat behavior.

When the mod changes the entry to a sequence Pixel Remaster already has, reuse the appropriate
native script with `Translator.graft` and apply the mod's changes at that boundary. Keep the native
entity setup and story flags the rest of the game reads.

Verify each risky scene under the same story flags and starting party on SNES and PR. Add a
headless case that drives the trigger, checks its battle, rewards, flag changes, or arrival room,
and waits for the player to regain field control. Exercise alternate choices and any special
defeat or restart path. A passing asset check covers script structure and room references.
Gameplay parity comes from those paired cases.

What a mod changed (`tools/event_diff.py <mod.sfc> [--ranges 230000-260000] [--json out.json]`): both
ROMs walked as above, every map entry's script and every subroutine compared once (calls not inlined,
callees paired through their callers, addresses as labels, a second pass without dialogue numbers):
rows `text` (only dialogue), `changed` (with the commands added and removed), `new`, `removed`, and the
map entries reaching each. `--ranges` adds event-code ranges a mod put outside vanilla's (BNW: bank ED).
BNW's audit with it: PORTING.md "BNW's changed scenes beyond its text".

T-Edition's events (`tools/ted_events.py`): its 22 changed commands and tables, Mato's dialogue
(`tools/ted_dialog.py`: 3-byte pointer tables at 5C/9CE0 and 51/E600, a 112-word dictionary) as new story
keys, and `build()` -> `mods/TEditionEvents` (scripts in their PR maps, the map group's package.json,
story_mes/story_cha keys).

#### Reviewing coverage across subsystems

Run the coverage report alongside the field event inventory. For a patch that retains the US
dialogue layout, run this from `pr/`.

```powershell
python tools/event_coverage.py MyMod.sfc --dialogue-layout us --kit-references --json build/coverage.json
```

The report includes the event inventory and lists changed text at shared source IDs, missing or
ambiguous PR mappings, decode gaps, and changes in known engine routine windows. Each event finding
links its command addresses to source trigger IDs in `event_entries`, including triggers whose
bytecode is unchanged. Keep review decisions by finding `id`. Text and reference IDs use source
IDs, routine IDs use configured names, and undecoded commands are grouped by mode and opcode.
ROM hashes and addresses record the revision-specific evidence.

Use `--module` and `--base` as for `event_port.py`. `us` and `jp` select their own dialogue readers.
A mod loader can set `rom.coverage_dialogue = DialogueReader(format, read, evidence)` from
`event_coverage.py`. Its reader returns a mapping from source IDs to comparable text or tokens.
Both readers must use the same comparison format. The report stores hashes of the reader output.
Keep local reports under `build/`, since engine diffs can contain disassembly from the ROM.

Use `--kit-references` for sources that retain vanilla IDs. It uses the local learned event ties
and the generated dialogue map when available. A mod can supply candidate PR IDs and routine
windows with `--profile coverage-profile.json`.

```json
{
  "references": {
    "dialogue": {"42": ["MSG_EXAMPLE"], "EE:10": []},
    "pack": {"9": ["party:701", "party:702"]}
  },
  "routines": [
    {"id": "rand256", "base": "C2/4B5A", "size": 11, "evidence": "engine.asm"}
  ]
}
```

Each supplied reference kind replaces its kit table. An absent ID or an empty candidate list
is unresolved, and two or more distinct candidates are ambiguous. Supported kinds are `dialogue`,
`flag`, `map`, `arrival`, `pack`, `song`, `sound`, `item`, `esper`, and `shop`. Use decimal source IDs,
`EE:<id>` for secondary dialogue, and `map:x:y` for arrivals. Findings cover references in reachable
decoded commands.

The default US comparison checks `Mul8x8`, `Div16by8`, and `Rand256` at their US v1.0 locations.
A profile's `routines` list replaces those windows. Supply `source` for a relocated routine and
set `m8` or `x8` to `false` for a 16-bit entry width. Each window stays within one bank. The report
marks areas as `unassessed` when they lack a usable reader, reference table, or routine window.

#### Time the kit saves on a new mod

In one local run with T-Edition's existing ROM adapter, the inventory produced 2,118 trigger
candidates in 2.5 seconds. Candidate review, Pixel Remaster bindings, and playtesting follow the scan.

For a new mod with 100 changed field triggers, assume 60 use existing Pixel Remaster rooms and
ordinary event commands. The table estimates hands-on time saved compared with doing the same steps
by hand. Use the per-trigger assumptions to scale the estimate to a different mod.

| Work the kit handles today | Planning assumption | Estimated saving |
| --- | --- | ---: |
| Finding source triggers and the changed routines they reach | 100 triggers at 2–5 minutes each | 3–8 hours |
| Generating and registering room scripts and continuations after bindings are known | 60 routine triggers at 5–10 minutes each | 5–10 hours |

That is roughly **8–18 hours** for event discovery and script packaging in this example. ROM setup,
custom engine behavior, room creation, and gameplay verification take their own time.

#### Shared tools for the next port

Start with layout discovery for an overhaul whose tables have moved. Once the ROM decodes, a
reviewed binding manifest has the largest recurring payoff across event batches and patch updates.

| Tool | Manual work it replaces | Estimated saving on a new mod |
| --- | --- | ---: |
| ROM layout discovery (`event_layout.py`) | Propose moved table offsets and supported record layouts, validate pointers and references, and scaffold a ROM adapter. | 1–4 hours per compatible relocated table that must otherwise be located and checked by hand. |
| [Reviewed trigger bindings](docs/event-bindings.md) | Suggest room, trigger, and arrival matches using the existing map evidence. Save confirmed matches and generate the entity edits, entrance hooks, and `script.csv` rows in one batch. | 5–10 hours for 60 routine matches at 5–10 minutes saved each. |
| [Route manifest: conditions, patches, spawned NPCs](docs/event-bindings.md#conditions-patches-and-spawned-npcs) | A per-mod binding script for each quest that needs a gate flag, an extra item or flag at one instruction, a fixed room, an examined tile, a shared arrival, or a new NPC carrying the scene. T-Edition's pub, esper and Molulu routes (`ted_pub_routes.py`, `ted_esper_routes.py`, half of `ted_character_quests.py`) are now rows of `data/ted_event_bindings.json`; its build output stayed the same. | About 30–60 minutes per route, which was a script to write and review. |
| Kit translator handlers (NPC show bits, tiles, sounds, party, split rooms) | A mod dialect re-implementing vanilla command semantics. T-Edition's `ted_events.py` is 132 lines shorter (217 removed, 85 added, mostly the manifest stager), and 2 route scripts (114 lines) are gone. | A new mod's dialect starts at its own commands only. |
| [Coverage report across subsystems](#reviewing-coverage-across-subsystems) | List changed text at existing dialogue IDs, unmapped references, and edits to known engine routines alongside event code. Carry decisions forward when the source patch changes. | 2–4 hours for an initial pass, assuming four manual comparisons at 30–60 minutes each. |
| [Paired SNES and PR replay](docs/event-replay.md) | Drive both harnesses from one scene case and compare rewards, flags, party changes, battles, arrival, and return of field control. Declare each applicable choice and battle outcome as a path. | About 3–7 hours for 20 cases at 10–20 minutes saved each after shared fixture setup. |

Reusable battle outcome handling would also help scenes like Soul Shrine. Let the mod declare the
rules for a win, a loss, and a retry, then share the code that resumes the right scene and preserves
its state. Estimate that work from the number of scenes that can share the same outcome behavior.
The estimates above describe separate tasks with different prerequisites.

### Cutting a scene down to what it does (`tools/pr_scene_cut.py`)

A mod that removes cutscenes wants each scene's effects without the scene. `pr_scene_cut.cut(script, answer=0)`
turns a PR script's show (lines, menus, puppets, moves, animations, waits, fades out, shakes, flashes, sounds:
`SHOW`) into plain Nops in place and keeps everything else: story flags, variables, party joins/leaves, items and
gil, entity layers, battles, map changes, vehicles, music, recoveries, autosaves, every SysCall. Every instruction
stays at its index (labels too), so all jump targets stay valid. A menu takes `answer`: its Select becomes a Nop
and the MessageSelection branches after it a Jump (the first whose comparison holds for the answer) or Nops.
`pr_scene_cut.py NAME` prints what a cut keeps. Which scripts to cut (a scene's own, not optional talk) and each
menu's answer stay the mod's call; `tests/test_pr_scene_cut.py` checks every vanilla scene's cut against the
original in a small script model (same state steps, same end). First user: Beyond Chaos's notawaiter
(`tools/bc_events.py`, 159 scene scripts; 2026-11-20, bc-events).

### SNES code: the 65816 disassembler (`tools/snes_disasm.py`)

For a mod whose rules live in SNES assembly with no source (T-Edition's battle engine), or to check
an assembly patch (Beyond Chaos's, BNW's) against the ROM it built:

```python
import snes_disasm as D
rom = D.Rom.load(path)                         # HiROM / ExHiROM / LoROM from the size and header
for i in D.linear(rom, 0xC250B3, count=8):     # straight down; REP/SEP and PHP/PLP followed
    print(i)                                   # C2/50B3: 20 C9 26     JSR $26C9
code = D.trace(rom, [(0xC20000, True, True)])  # recursive from entry points, (address, m8, x8)
code.routines[0xC24B5A].calls / .tables        # JSR/JSL targets; ROM tables it reads (TableRef)
print(code.listing(0xC24B5A, 0xC24B70))        # labels (sub_/L_ or yours), "from" xrefs, table notes
D.align(jp_insns, us_insns)                    # {addr: addr} for two builds of the same code
```

The tracer follows branches, JSR/JSL (a callee returns with the widths all its returns agree on),
JMP/JML (tail calls into other banks), `JSR ($xxxx,X)` / `JMP ($xxxx,X)` jump tables (sized by a hint,
`tables={addr: n}`, or read until an entry doesn't look like code; guessed tables are read only
after the sure code is traced, so data can't push real code aside), and records the long (or,
with `db=`, absolute) reads into ROM per routine. `widths={addr: (m8, x8)}` forces widths,
`stop={addr}` ends a path (data after a JSR). `code.conflicts` lists instructions reached with
widths that would decode them differently; `code.overlaps` paths that ran into the middle of an
instruction (both empty on vanilla FF6's battle bank). The listing follows the community
disassemblies (and BNW's comments): `$` hex, branch targets as in-bank addresses, `LDA $D85000,X`.
Command line: `tools/snes_disasm.py ROM C2/50B3 -n 20 [--m16] [--x16]`, `--trace [--bank C2]`.
Tested (`tests/test_snes_disasm.py`) against the vanilla listings quoted in BNW's source and BNW
3.0's own patches decoded from its ROM (471 of 501 `org` blocks, 3,213 instructions; the rest were
overwritten by later patches).

A mod's own reading of it goes in its own tool (T-Edition: `tools/ted_battle.py`, JP vs mod
report in `build/t-edition/battle_code.txt`; the JP v1.0 battle bank is US code at shifted
addresses, `ted_battle.py jp C2/xxxx` gives the US address and BNW's section name).

### Known SNES patches (FF6: `tools/patch_catalog.py`, `data/snes_patches.json`)

Most FF6 hacks reuse the same assembly patches: bug fixes, community engine changes, and code from
earlier big mods. The catalogue lists every patch the kit has met, with a fingerprint and the PR's
answer to it. Scan a new mod's ROM first. Its engine work then starts as a list of known patches,
each with its answer, plus the changed code that nothing explains.

```powershell
python tools/patch_catalog.py scan MyMod.sfc [--base jp] [--json build/patch_catalog/scan_mymod.json] [--all]
python tools/patch_catalog.py set wc/bug_fixes/evade --status pr-native --evidence "docs/engine.md 'Evade works'"
python tools/patch_catalog.py harvest-known        # re-read every known source; reviews are kept
python tools/patch_catalog.py --extra ../data/my_patches.json scan MyMod.sfc   # with a mod's own entries
python tools/patch_catalog.py --catalog ../data/my_patches.json merge CANDIDATES.json
```

Where the entries live:

- The kit ships `data/snes_patches.json`: entries for FF IV, V and VI (each entry's `base`) that many
  mods reuse, such as community fixes and the patches of public mods that others copy.
- A mod's own patches go in a file of the same shape in the mod's repository. Its tools register
  the file before they scan or port: `patch_catalog.add_catalog(path)`, or the
  `PRKIT_PATCH_CATALOGS` environment variable (paths joined by `;` on Windows, `:` elsewhere), or
  `--extra` on the command line. Entries of a mod whose source isn't public stay in that file and
  never go into the kit's.
- A checkout that holds several mods' sources (the maintainer's) keeps their files beside the kit's,
  named `data/snes_patches_<mod>.json`. Every tool there reads them too, without registering them.
  The kit publishes only `data/snes_patches.json`.
- Reading is loud. A missing catalogue file stops the scan or the port (`CatalogMissing`), and so
  does an id that two files both define. A port that finds no entries for its game says so on
  stderr. A mod whose port needs its patches also checks that the port found them, because a scan
  of the wrong file finds nothing.
- Writes (`harvest-*`, `merge`, `set`) go to one file, `--catalog`, which defaults to the kit's.

- **Sites** are bytes at a fixed vanilla address (the hooks a patch writes over the game's code).
  **Bodies** are code in free space, matched anywhere in the ROM.
- An operand that points into the patch's own code or tables is `??`. A relocated copy still
  matches.
- Bytes equal to vanilla are never stored. A piece over 64 bytes keeps only its first and last
  32 bytes and its length.
- The scan reports each entry as `present`, `partial` (another version of the patch, or changed
  further) or `absent`. A match needs at least 3 fixed bytes, and a partial at least 8 and a fifth
  of the entry's pieces.
- A piece made of generic bytes is left out, as if the entry didn't have it. Any ROM has such
  bytes somewhere, so a match proves nothing. A piece counts only if its fixed bytes have at least
  2 values, and at least 3 of them (all, if fewer) lie outside runs, which must also be a fifth of
  them or more. A run is 3 or more bytes 1 to 4 apart that change by one constant step: a fill, a
  counter (`00 01 02 ..`), a tile-index run, an interleaved pointer table, or a short repeated
  animation step. A body must also not occur anywhere in the vanilla ROM the scan compares
  against. A site skips that test, because its address is the evidence: a hook such as
  `22 ?? ?? ??` is everywhere in vanilla. A row's `uninformative` (JSON) counts the pieces left out.
  An entry whose pieces are all left out shows as `absent 0/0`.
- `unclaimed` lists changed spans in C0-C3 and EE, and code added in vanilla free space, that no
  entry covers. That is the code to review by hand. Once reviewed, it becomes the next entries.

Each entry's `pr.status` is one of these:

| Status | Meaning |
| --- | --- |
| `pr-native` | The PR already behaves this way. |
| `prkit` | A PrKit feature does it. `pr.feature` names it, and `pr.data` names the inputs the mod supplies. |
| `mod-plugin` | A mod plugin does it. |
| `missing` | Nothing does it yet. |
| `data` | Not engine work: the porter, event, map or art tools handle it. |
| `unreviewed` | No answer yet. |

Mod-specific values stay in the mod's data. The catalogue names only the shared feature and its
inputs.

`harvest-known` re-reads every known source (`KNOWN` in the tool) in about 15 seconds:

- `harvest-asm`: BNW 3.0's assembly, one entry per `.asm` file. Each block's extent is measured
  against the IPS the assembly was built over, and capped by a size estimate from the source.
- `harvest-ips`: each IPS file is one entry. Sources: BNW's base ROM patches, the named community
  fixes in `misc.ips content`, BNW's post-2.1 and optional patches.
- `harvest-wc`: Worlds Collide's own generator, with every `Reserve`/`Allocate` write recorded. Each
  WC module is one entry, named by WC's own descriptions.

A new mod's source goes into `KNOWN`, and into `KNOWN_CATALOG` too when its entries belong in
the mod's own file. JP-based ROMs (T-Edition) are matched on bodies only,
because sites use US addresses.

First scans (2026-12-09), counting only patches from other mods:
- **BC CE 6.1.3**: WC's Evade and Sketch fixes, and part of BNW's MP and Reflect colours.
- **BNW**: 8 of the 11 community fixes, plus WC's Sketch fix.
- **Return of the Dark Sorcerer 2.13** (never ported; `build/rotds/patch_scan.json`): 17 known
  patches, among them WC's Evade, Sketch and enemy-damage-counter fixes, Leet Sketcher's and
  Gi Nattak's fixes, and BNW's MP and Reflect colours.
- **Unclaimed engine code**: BNW 13 KB, BC 19 KB, WC 1.5 KB, T-Edition 30 KB (against JP),
  RotDS 73 KB.

Of 161 entries, 13 had a reviewed answer at first. Reviewing the rest is the payoff: each one
answered once is answered for every later mod that carries it. `tests/test_patch_catalog.py`
covers the tool and checks the catalogue file.

Review of 2026-12-09 (evidence from the plugin sources, `docs/engine.md`, `docs/bnw.md`, the BNW
audit and `docs/wc.md`; each entry's `pr.evidence` names it): 42 `data`, 28 `missing`,
26 `mod-plugin`, 16 `pr-native`, 6 `prkit`, 43 still `unreviewed`. Those 43 need a probe or a
look in game, for example whether the PR's own menus already show what a BNW menu patch adds.

Candidates for new PrKit features are the `missing` code entries that more than one mod carries.
Matches made only of generic bytes don't count. These include T-Edition's hits on
`random-battle-songs` (a zero-filled block) and on `custom-animations` (tile-index runs).

| Entry | Carried by | What it does | Where it would go |
| --- | --- | --- | --- |
| `bnw-base/d8f000-cinematic-title-isle-gfx` | BNW (3/7), RotDS (6/7) | Title and floating-island cinematic graphics | Art tools: a mod's own title screen and opening |
| `bnw-base/c2686c-cinematic-program` | RotDS (5/7) and BNW's base patches | The title, intro-credits and ending cinematic program | With the entry above: a shared "mod title and credits" feature |

Two more shared entries stay unreviewed until a probe settles them. Either could become a PrKit
rule:
- `wc/bug_fixes/enemy_damage_counter` (WC, RotDS): in `SnesAi`, the FC 05 "if hit" condition
  passes on every counter pass. A probe should check whether a hit that does no damage triggers a
  counter.
- `bnw-base/docilenpcs` (BNW, RotDS): whether PR NPCs step onto the tile the player faces.

Single-mod `missing` entries that another mod could reuse: a random battle-song and fanfare pool
(`SnesBgm`), a monster ATB multiplier knob for hard modes (`SnesAtbRules`), Blitz and Bushido
picked without inputs, a Slot outcome menu, and greyed unlearned Rages.

### Monster images: a mod's recolors and new art (FF6: `tools/port_sprites.py`, `PrKit/MonsterImages.cs`)

The PR's battle monster images are RGBA32 sprites the size of the SNES sprite's opaque box, redrawn in
its (at most 16) colors, in bundles `mn_ff6_NNN` (key `MN_FF6_NNN_C00`; bestiary thumbnails 226x226 in
`mt_ff6_NNN_c00`). A distributed mod ships no game art, so its images are made on the player's machine:

- Porter (profile `sprite_images = True`): `port_sprites.py` compares the mod's SNES sprites with
  vanilla's as drawn (`tools/snes_sprites.py`; `tools/sprite_compare.py` prints the result) and writes a
  recipe: a recolor is a color table over the closest vanilla art (lossless: one new color per PR
  color), a swap points the monster at another PR image, `sprite_new_art {monster: stand-in}` ships the
  mod's own pixels, `sprite_final_tiers` repaints FF6's final-battle tower (`tools/final_tiers.py`, from
  windowless SNES captures). New images get monster_asset rows 2000+monster, key `{GROUP}_B{monster}`.
  `tools/pr_images.py` reads the game's textures with the standard library; `tools/sprite_sheet.py`
  draws a before/after contact sheet.
- A recolor's table in the recipe: `"map": ["RRGGBB:RRGGBB"]` (PR color -> new) or, keeping the PR's
  colors out of the mod's data, `"colors": n, "map_slots": ["k:RRGGBB"]`: the k-th of the source image's
  n distinct opaque colors (sorted as 0xRRGGBB) -> new, resolved on the player's machine against their
  own image, which must match `from_sha1` (`MonsterImages.ResolveSlots`). T-Edition writes this form
  (`tools/ted_art.py slot_table`).
- Plugin: `MonsterImageRecipe.FromJson(json, "<property>")` then `MonsterImages.Ensure(gameRoot,
  MagiciteDir.FolderPath("<Mod>"), recipe, warn)` in the plugin's `Load`, before Magicite scans its
  folder: game-free, reads the game's bundles itself (~0.5 s once; a marker skips it after), writes
  PNG + `.spriteData` + `keys/Export.json` that Magicite serves. Brave New World:
  `BnwPlugin/BnwMonsterImages.cs` (recipe in bnw_data.json `monster_images`; harness `resload`).
- Tests: `PrKit.Tests` (synthetic recipes), BNW's `Rules.Tests` (every image's sha1 from this PC's game).

### SNES sprites → PR art: characters, portraits, monsters, live (FF6: `tools/snes_charsprites.py`, `tools/pr_art.py`, `PrKit/ArtSwap.cs`)

Any mod's own SNES art (randomizer sprite packs, a mod's costumes, redrawn sprites and portraits, new
monsters) as the PR's own, made on the player's machine and swapped live. What the PR draws (2026-11-20):

- **Characters** are SNES-sized: a character's field frames (`mo_ff6_pNNN`, one SpriteAtlas) and battle
  frames (`bc_ff6_pNNN`, one 32x32 RGBA32 texture each) are the same pixels, 50-62 named frames
  (`Default_00..02`, `WalkB/L/R_*`, `Idle_00`, `Ready_00`, `Win_00`, `Down_00`, `Tent_00`, ...), the
  character 16 px wide at x 8-23, feet on row 31, pivot (0.5, 0), 1 px per unit, point filtered. So an SNES
  sheet goes in 1:1: no scaling, no added outline (SNES sheets carry theirs, as the PR's redraws do).
- **Portraits** (`fa_ff6_pNNN/Default_00`, pivot centre) are the SNES 40x40 portraits.
- **Monsters** are images the size of the SNES sprite's opaque box (`mn_ff6_NNN`, key `{GROUP}_{ASSET}`),
  pivot bottom-centre, with a 226x226 bestiary thumbnail each (group `mt_<group>_<asset>`, key Thumbnail).
- **UI** (window frames, gradients) are sprites in `common`, 100 px per unit, 9-sliced.

**1. Convert** (`snes_charsprites.py`, data `data/ff6_charsprites.json`: maps and slot numbers only, no game
data):
- `group_frames(sheet, palette, names)`: an SNES character sheet (4bpp, 0x16A0 bytes with riding poses) +
  its 16 colors -> {PR frame name: 32x32 RGBA}, for `frame_names(group)`. The pose map ("frames": each PR
  frame -> a pose of the ROM's table at C0/CE3A, mirrored for the R frames, Float raised with a shadow;
  matched on all 14 characters, walk cycles from the PR's own anim_info) covers every character group's
  frames, the per-character extras too (Terra's Wind, Locke's and Celes' blushing Red*).
- `portrait(raw, pal)`: an SNES portrait (0x320 bytes) + its 16 colors -> 40x40 RGBA.
- "slots": SNES sprite slot 0-21 -> the PR's groups (0-13 the cast p001-p014; Soldier p021 (+ green c01),
  Imp p016, Leo p020, Banon p017 (+ c01), Esper Terra p015 + p001_tr (battle trance), Ghost p019, Kefka p018;
  Merchant has no PR character art), with each slot's vanilla palette index and portrait id.
- The PR's own art in other SNES colors (a palette shuffle, a recolour): `GameArt().maps(group)`
  (`ColorMaps`: "color_slots" paired with the player's own frames) + `recolor(rgba, maps, old_pal,
  new_pal)` (Lab, each slot's shades centred on the PR's average: its retouched hues follow);
  `vanilla_palettes(rom)` from the caller's ROM or generator base data.
- `python tools/snes_charsprites.py sheet FILE.bin OUT.png [--pal P.pal] [--portrait P-p.bin]`: a contact
  sheet of every frame; `build [--rc DIR]` (dev PC: ROM + game) remakes the data.

**2. Write** (`pr_art.py`): `GameArt()` reads the player's game (textures per group, cached; `frames`,
`maps`, `face`, `textures_named` for a few textures of a big group). `ArtWriter(folder)` writes PNG sheets +
`art.json` (merged with what's there): `character(group, frames, field="mo_ff6_...")` (battle addresses and
the field atlas), `face(fa_group, rgba)`, `ui(name, w, h, rgba, border)`, `monster(m, group, asset_row, w,
h, rgba, pivot, thumb)` (SNES monster m on an image of its own: key `{GROUP}_B{m:03}` in its own image's
group, monster_asset row 2000+m, its thumbnail; `pivot(box, w, h, x0, y0)` places new art where the SNES
draws it, `monster_asset(m)` gives group and row), `save()`; then `write_monster_tables(master_dir,
writer.monster_rows)` (monster.csv / monster_asset.csv). `apply_table(rgba, {rgb: rgb})` recolours fast.

**3. Serve, live** (`PrKit/ArtSwap.cs`): `ArtSwap.Install(harmony)` once, `ArtSwap.Load(folder)` whenever the
art changes (a seed applied, a costume put on; null: none). `art.json`: `sprites` {address: {png, rect
(top-down px), pivot, ppu, border, preload}} (in ResourceManager's completeAssetDic when the game checks the
address or goes through its group's keys, as a battle does for a character's frames, or at Load for ones it already
holds; the game's own put back when no longer served; a rect of a bigger PNG gets a texture of its own, since the
battle's renderer draws a sprite's whole texture), `atlases`
{atlas name: {frame: ...}} (a field SpriteAtlas: GetSprite/GetSprites/spriteCount answer from it; characters
already on the map change when it reloads) and `keys` {group: {key: address}} the game lacks (added to
AssetBundlePathMatch, as Magicite adds its own). Its CheckCompleteAsset postfix runs after Magicite's.
Magicite can't swap live (it maps only files present at its start and keeps its atlases' sprites).
**Layers**: `ArtSwap.SetLayer(name, folder)` puts a named set over the base (`Load` is the layer "") and
the layers set before it; later layers win where they serve the same address or atlas frame; `folder`
null turns that layer off and what it covered comes back (the base's, else the game's: a preloaded address
the game never loaded itself is asked of the game again by its path-list group + key). For 20 s after a change,
`ArtSwap.Tick()` (call it every frame from the mod that switches layers) puts what's on screen right: UI Images
and SpriteRenderers showing a sprite or atlas frame no longer served get the game's (or, switched on, ours);
harness `bo snes screen` counts them. Field characters re-set frames from their own cache, so they may keep
the old look until the map reloads. One per thing
switched on its own: T-Edition's costumes (`"costume:<Name>"`), battle-only looks set at a battle's start
and cleared at its end. Both return a line for the log.
**New field groups** (`PrKit/ArtNewGroups.cs`, art.json `new_groups` {group: {like, atlas, grade}} plus a mapobject row):
an NPC look the game never shipped, a copy of `like`'s atlas under a new name. The mod's frames go in `atlases`; frames
it doesn't give are `like`'s own, repainted by `grade` (a ColorGrade table) if there is one, so one of the game's figures
in a mod's colors ships no picture. For FF VI, `tools/ff6_npc_looks.py` decides by comparing sheets which of the
remaster's groups an SNES sprite and palette is: that group, that group repainted, or the mod's own drawing.
**Whose art shows** (`PrKit/ArtClaims.cs`): a mod's own art for what the mod changed, an add-on's (another look for the
game's art, e.g. SNES sprites) for everything else, whichever plugin loaded first. A mod whose art is its own calls
`ArtClaims.Own()` before its first `ArtSwap.Load`; what its layers serve is then claimed, layer by layer, and every
other plugin's ArtSwap leaves it out until the claim goes back (a costume taken off): `Tick` watches for that, so an
add-on calls it every frame. A character is claimed whole (all of a battle or portrait group, all of a field atlas),
so two artists' frames never mix on one; any other address (a monster's picture, an icon) alone. The rule needs a kit
with it in both plugins; an older copy neither claims nor stands aside.
Static monster art loaded once at startup can instead go through `PrKit/MonsterImages.cs` (Magicite files,
"Monster images" above). Keep the folder with the mod's data (`BepInEx/<Mod>/...`), never under plugins.

**A whole mod's art from its ROM** (`tools/snes_mod_art.py`, port_sprites `sprite_images = "snes"`, 2026-12-09):
every cast battle group, field atlas, portrait and monster whose SNES pixels differ from vanilla's, read through the
mod's own pointers and its battle code's monster-graphics readers (`snes_sprites.layout_from_code`), into
`<port>/art`; `SnesModMedia.Load` serves it. A blind `port.py --rom` does it (docs/porter.md "Songs and art").

**What a mod supplies**: its SNES sheets (+ palettes) and portraits (+ .pal), or pictures; which PR group or
SNES slot each is for; for a recolour, the old and new SNES palettes. Nothing of the game's ships: the PR's
art is read from the player's game when needed.

**Checks offline**: `tests/test_bc_sprites.py` (the pose map against the PR's Terra, all 677 of Beyond
Chaos' sheets, lossless recolour, the data holds no colors, pivots, packing, an `art.json`'s rects;
`BC_SPRITES_SEED=DIR` for a seed folder); contact sheets (`snes_charsprites.py sheet`); against the SNES:
render the same sheet from the ROM with `group_frames` and compare. In game: `PrKit/ArtHarness.cs`,
registered under a mod's own name (`ArtHarness.Register("bcart", "the seed's")`): `bcart [load GROUP KEY |
atlas GROUP ATLAS FRAME]` says whether a loaded sprite is the mod's or the game's.

**NPCs and other atlas groups** (`tools/pr_atlas.py`, standard library): the field NPC groups
(`mo_ff6_nNNN_cMM`, which map objects use) are one packed texture with a Sprite per frame; `frames(bundle)`
cuts them out ({name: (w, h, rgba)}), `sprites(bundle)` gives each frame's rect and pivot, for drawing
replacements under the same frame names (`ArtWriter` `atlases`). NPC frames are 32x32 like the cast's, but
their sheets are the SNES's 0x28 standard tiles plus a few extra per sprite (BC's opera: `bc_sprites.opera`);
which PR map objects stand for an SNES NPC sprite: `event_translate.sprite_assets`, or the PR map's entities.
Tests: `tests/test_pr_atlas.py`.
Beyond Chaos uses all of it per seed: `tools/bc_sprites.py` (makeover, `s`, `c`), `bc_monsters.py`
(remonsterate, `c`+`m` monster colours), `bc_palettes.py` (`n` windows), `BcPlugin/BcSprites.cs`.

**Every PR sprite group -> its SNES sheet, palette and pose** (`tools/snes_art.py`, 2026-11-29; Battle Options'
SNES Graphics row): `build` writes `plugin/BattleOptionsPlugin/snes_art.json` (numbers only: ROM offsets, palette and
pose numbers, the PR's frame names, sizes, pivots and addresses) for the cast's battle and field groups (the slots
above), 110 townsfolk/object atlases, the 19 portraits and 313 monster images. An NPC group's SNES sheet is found by
its pixels (the PR's frames are the SNES poses redrawn in place: silhouette IoU over a few walk frames, then the
spread of the PR's colours per SNES palette slot breaks ties between look-alike sheets); its palette is the one the
SNES maps show that sheet in where the PR places the group (snes_maps.to_pr + the PR's entity files), else the
nearest by colour. Field palette 6 is the table's 9th (`field_pal`). The PR's tight NPC frames (16x24, 14x16...)
get the pose bottom-centred in their own size. A walker's frame is drawn only when its sheet holds every tile of
the pose (`whole()`, 2026-12-03): the townsfolk's sheets (46-56 tiles) end before the tiles of raised hands, a bowed
head or closed eyes, and such a frame came out as the part the sheet did hold (Narshe's old man bowed as hands and
feet; 59 frames in 24 atlases). It stays the PR's, like a frame with no SNES pose. `npcs OUT.png` and `sheet OUT.png` draw PR-beside-SNES contact
sheets; `render OUT` the PNGs. The C# twin (`BattleOptionsPlugin/SnesArtBuild.cs`, no game code) draws the same
images from the player's ROM: both hash them the same way (`fingerprint`, stored in the json), so a ROM that draws
anything differently is refused; `plugin/SnesArt.Tests` (`dotnet run -c Release -- <rom> [out]`) checks it offline
(US 1.0 / 1.1, headered or not: the same art). Not covered yet: the world map, effects, menus, the 7 monsters the PR
redrew at another size, NPC groups no SNES sheet looks like (174, mostly large objects and effects).

**Battle backgrounds** (`snes_art.py backgrounds`, `SnesArtBuild.Background`): the SNES table at 0x270000 (6 bytes:
graphics sets x3, layouts x2, palette & 0x7F); graphics pointers 0x271650 (3 bytes; LZSS when in banks E7+, raw below:
8 KB with bit 7, else 4 KB), layouts 0x271848 (2-byte offsets from 0x270000, LZSS -> 32x32 tilemap), palettes 0x270150
(48 colours). VRAM: set 1 at chars 0-127 (an 8 KB set: 0-255), set 2 at 128-255, set 3 at 896-1023; tile palettes 5-7.
The picture is the top 152 lines. SNES entry b = the PR sprite `bg_ff6_<b + 1>` (512x256, pivot centre, 1 px/unit,
address `Res/Battle/Background/BG_FF6_NN/BG_FF6_NN`): the SNES picture at 2x, lines 30-151, bottom at y 244 (where the
PR's painting ends). 53 entries, in the fingerprint. The battle shows its background as a prefab whose SpriteRenderer
has the sprite baked in, so ArtSwap serving the address never reaches it: `SnesBattleBg` puts the PNG on that renderer
after `BattleBackgroundController.CreateInstance` / `SwitchBgSprite` (the PR sprite's pivot and pixels per unit kept;
harness `bo snesbg`).

**Field map tiles** (`snes_art.py maps`, `SnesMapBuild.cs` + `SnesMaps.cs`): `"maps"` {PR map id: [SNES map, dx, dy,
flags]} (567 PR maps over 266 SNES maps: per PR map the most trusted `snes_maps` pair; flag 1 = the PR has a FarBG
layer, so the SNES BG2 is left to it; a short layout is padded with tile 0, see snes_maps above) and `"map_fingerprint"` (sha256 over each used map's decoded inputs: properties,
BG1/BG2 layouts, both tilesets, the 24 KB of graphics sets, the palette; `map_inputs`). Per PR map the plugin draws the
SNES BG2 (shifted by property bytes 18/19, tiles) and BG1 into two W x H x 16 px pictures split by the tile priority bit
(`map_layers` is the Python twin; `mappic ID OUT.png`): "low" under the characters, "high" over them. How the PR draws a
field (measured, `bo snesmap`): MainViewMapRenderer keeps per Tiled layer an opaque and a transparent MapLayerMesh
(Last/MapOpaque|TransparentTileShader) at z 350 Bottom / 250 Ground / 150 Upper / 50 Ceil, characters at 249; the
meshes are view-sized grids drawn by CameraTileMap, which stays at the origin while the PR rewrites their UVs as the
view scrolls. A cell's world point (FieldController.ConvertCellPositionToWorldPosition) is its centre, 16 units a cell.
CameraFieldMain follows the player (the characters are seen from it); its culling mask reads 0 outside its render.
So the SNES quads are whole-map meshes in world space on the PR layers' own Unity layers and render queues (Sprites/
Default: the PR's tile shaders draw a plain texture black), moved just before CameraTileMap culls (`Camera.onPreCull`)
by (tile camera - field camera), and the PR's tile/water meshes get `forceRenderingOff`; Far/NearBG layers stay.
No ROM: `snes_art/maps.bin` (SnesArt.Tests writes it beside the sprites; gzip of the decoded inputs, each shared
graphics block once: ~1 MB) gives the same maps, checked against the same fingerprint. Not done: tile and palette
animation, the SNES's event tile edits (doors, entrance changes), BG3, the world maps (Mode 7).

### A mod's battle backgrounds: the game's in other colors (`PrKit/BackdropLooks.cs`, `tools/port_backdrops.py`)

- **In the plugin** (FF IV, V, VI): `BackdropLooks.Install(harmony, file)` once. A mod's `battle_background_asset` row
  names one of the game's assets; `file` gives that row a table of colors (`PrKit/ColorGrade.cs`, made by
  `tools/color_grade.py` from the old and the new palette), and the game's own picture is repainted by it when a battle
  loads the row (`BattleBackdropTextures`, on the GPU texture, put back for the next). No picture ships. An add-on that
  draws its own picture there passes it through `BackdropLooks.Repainted`, so the mod's colors hold over it too.
- **In the porter** (FF VI): a profile that registers its ROM's tables (`battle_backgrounds=port_backdrops.Tables(...)`,
  `battle_backgrounds_file=...`) gets those rows, the file, sets of their own for the maps whose background the mod
  changed (map.csv's with `place_sets_in_maps`, for a plugin without the encounter hook), the event parties fought
  there, and the world grounds' backgrounds (foot_information). An entry with one of the game's drawings and colors
  is the game's row; a drawing no vanilla entry has is named in the log (`PrKit/BattleBackdrop.cs` can show one).
- Harness: `battlebackdrop` (the row the last battle loaded, what was repainted).

### A battle effect's look, a battle entry, a Rage's weapon (`PrKit/EffectLooks.cs`, `PrKit/Ff6`)

- **Effect looks** (FF IV, V, VI: `EffectLooks.Install(harmony, looks, pngFolder)`): a battle_effect_asset row drawn
  another way. The mod's data names the effect's particle layers and gives each a colour, a size, a PNG or `hide`, and
  can add layers of another effect. Timing, place and sound stay the game's, and rows that share the prefab keep
  their look. Harness: `effectlooks` lists the layers of the last effect built.
  A layer's `ramp` (`tools/color_grade.py`) gives its picture a palette's colors by how light each pixel is.
  `reactions` with `hide` leaves out what the effect does to its target, such as `DamageColor`, the flash of a hit.
- **Spells and attacks in a mod's colors** (FF VI: `tools/port_attack_looks.py`, `attack_looks` in a profile): each of the
  mod's attacks takes the effect of the original attack it is animated as, in ramps of its own palettes where they
  differ; `likes` and `layers` in the profile settle what the tables can't. To see one: `tools/snes_attack_film.py`
  films any attack of a ROM beside the original's.
- **Weapons** (FF VI: `PrKit/WeaponLooks.cs`, `tools/port_weapon_looks.py`, `weapon_looks` in a profile): each weapon
  row takes the battle sprite that is its SNES drawing, in the mod's colors, with the pixels the mod changed, and the
  hit it had there. The file holds color tables and the mod's own pixels only. Harness: `weaponlooks`.
- **SNES battle animations** (FF VI: `tools/ff6_battle_anim.py`): `BattleAnims(rom).sprites(animation, palette)` cuts an
  animation's sprites out of a ROM (for those PNGs), `.entries(slots)` reads the table of battle-start motions.
- **Battle entries** (FF VI: `BattleEntryMotions.Apply(harmony, whose, active)`): a character comes into battle with
  another's motion; `whose(character status id)` says with which.
- **Rage with the weapon in hand** (FF VI: `RageOwnWeapon.Apply(harmony, active)`): the game gives a raging fighter the
  raged monster's weapon and motion; with this they keep the look, sound, motion and hit of the one they hold.

### SNES music player: a mod's SNES songs in place of the game's tracks (`PrKit/Snes`, `tools/snes_songs.py`)

**Any mod, no code of its own** (`tools/snes_music.py`, 2026-12-09): finds the mod's driver tables from the sound
code's own readers (every copy of the loader), keeps vanilla's songs on the game's tracks, writes the rest as a pack
with `bgm.json` (area songs, battle songs, 1000 + n ids) and `song_bgm.json` for the event translator; a blind
`port.py --rom` runs it into `<port>/music`, and `PrKit/Snes/SnesModMedia.cs` loads it (docs/porter.md "Songs and
art"). Beyond Chaos and T-Edition read their drivers through it.

**A mod's own sound effects** (`tools/recorded_sounds.py`, `PrKit/Snes/RecordedSounds.cs`, FF IV, V, VI): the mod's
`data/snes_sounds.json` lists the cues its hack changed (`replace`: PR sound id -> cue) and the ones no PR sound is tied to
(`cues`, and `loops` for the endless ones, `silent`). `write(rom, folder)` records them from the hack's ROM with the
windowless SNES core (an endless one is cut to whole rounds), `add_rows` gives the new ids their `se_asset` rows, and the
event translator and the AI porter tie the cues to them. The plugin calls `RecordedSounds.Load(harmony, folder)`: the ids
then play from the recordings in battle, from event scripts and as looping environment sounds, with the game's volumes,
pan, stops and pauses.

Songs in FF6's SNES sound format (its "AKAO" sequences, as mfvitools/johnnydmad compile MML) play in game
on the kit's player: an S-DSP and FF6's sound driver re-implemented in C# (no SPC700, no Square code or
samples shipped), streamed through its own sound output (the PRs ship with Unity audio off: winmm, also
under Proton). Any mod, any PR (the hooks are the shared engine's). Beyond Chaos uses it per seed
(`tools/bc_music.py`, `BcPlugin/BcMusic.cs`); T-Edition's songs are next.

1. **A song pack** (`DIR/songs.json + songs.bin`, `SongPack.Load(dir)`): each song as FF6's driver keeps it at
   SPC $1C00 (base address, "no voice" marker, 8 + 8 voice pointers, script) with its 16 instruments
   (programs $20-$2F) by sample id; each sample its BRR blocks, loop offset (bytes), two pitch bytes
   (FF6's multiplier: < $80 = 1 + t/256, else t/256; a finer second byte) and ADSR. Make it with
   `tools/snes_songs.py`: `read ROM --out DIR` reads an FF6-layout ROM's driver tables (the pointers at
   C5/0539, 01E3, 0222, 041C, 049C, 04DE and the count at C5/3C5E; relocated tables are followed), or from
   Python `read_ff6_songs(rom)` then `write_pack(dir, songs, samples, meta)` with your own songs (any slot
   numbers; `"lookahead_patch"`: BC's mfvitools ROM patch, false for an unpatched FF6 driver;
   `"echo_delay"`: 5 = FF6's). `check DIR` lists songs that use the driver's resident waveforms, game
   sound effects or run off their end. Slots are any numbers: a mod with a second driver table (T-Edition's
   bank 43 copy) numbers those songs apart (e.g. $100 + n) in the same pack: `tools/snes_songs.py read ROM
   --tables song=..,inst=..,brr=..,loop=..,pitch=..,adsr=..,count=N --slot-offset 0x100 --sample-offset 0x100
   --out DIR --merge` reads tables at any address (6 MB ExHiROM banks too; `--pointers` for pointer slots
   elsewhere). Packs are data: ship a mod's
   own converted songs and samples, never a ROM's (FF6's 63 instrument samples are byte-identical in
   Beyond Chaos's MIT repo, `music/samples/legacy/01..3F`, johnnydmad's `brr_legacy` table; Beyond Chaos
   builds its pack on the player's machine per seed). FF6's driver keeps 8 built-in waveforms of its own
   (programs $00-$07: wind, rain, train and other layers some songs use); `tools/snes_songs.py resident
   ROM --pack DIR` adds them to a pack (`"resident"` rows), `--file F` writes them to a small JSON file a
   mod's bundle carries and `add_resident(DIR, F)` adds that file to a pack made later. FF6's sound driver
   and built-in instrument samples may ship with a mod; nothing else from a ROM does.
2. **What plays where** (`BgmRules.Load(json)`, `bgm.json`): `"tracks"` {PR bgm id: slot}; `"songs"`
   {slot (hex): {name, title, pr_bgm}} (pr_bgm: a slot holding one of the game's own songs, the game plays
   that track); `"maps"` {PR map id: {from: [PR bgm ids], slot}} (an area's own song); `"battles"` {monster
   party: {slot}} (-1: the field song carries on); `"fanfares"` {monster party: {slot}} (that battle's victory
   fanfare in place of the game's `"fanfare_track"`, default 7; -1: none); `"jumps"` [[PR bgm id, slot]] (asked for while that slot
   plays: its conditional jump, FF6's Dancing Mad parts); `"carrier"` (a PR track the game loads and plays
   muted behind a new song; default its first BGM). **New songs** (no PR track): give each a PR bgm id
   the game lacks (convention 1000 + its song number) in `map.csv`'s `bgm_id` and scripts' `PlayBGM`, and a
   `"tracks"` entry to its slot; SnesBgm makes the game load/check/play the carrier for it (the game's
   audio code dereferences an unknown id's asset unchecked). FF6's SNES song -> PR track table:
   `snes_songs.FF6_SONG_PR_BGM` (+ `PR_BGM_EXTRA`, `pr_bgm_to_song()`).
3. **In the plugin** (`<PrKitSnes>true</PrKitSnes>` in the .csproj; namespace `PrKit.Snes`): `SnesBgm.Tag`,
   `.Name`, `.On = () => modActive`; `SnesBgm.Patch(harmony)` once; `SnesBgm.SetMusic(pack, rules)` (null,
   null: the game's music again; any time, e.g. a seed's apply); `SnesBgm.Update()` every frame;
   `SnesBgm.RegisterHarness("mymusic")`. It lets every BGM request through to `AudioManager` (the game's
   state queries keep working), mutes the game's instance where one of the pack's songs plays and follows
   it: fades, stops, battle songs over the field's (the field song resumes where it was, with FF6's
   driver's fade-in), per-party battle songs (`BattleController.PlayBGM`'s id rewritten) and victory
   fanfares, jumps, pitch, the
   master and BGM volumes, the driver's pauses. Below it, `SnesMusicPlayer` (`Play(slot, fadeIn, suspend)`,
   `Stop`, `Suspend`/`Resume`, `ConditionalJump`, `Pitch`/`Tempo`, `Volume`, `Paused`, levels/load stats;
   `Start(silent: TestRun.Running)`: no sound card in test runs), `Ff6Driver`, `SnesDsp`, `SystemWaves`.
   Keep the pack in the mod's data folder (`BepInEx/<Mod>`), not under plugins.
4. **Limits**: FF6's driver format only (a mod that changed the driver needs its changes in `Ff6Driver`);
   16 instruments a song; programs $00-$07 are FF6's resident waveforms when the pack has `"resident"` rows,
   else synthesized stand-ins (close, not the same), $08-$1F silent; a game sound effect command in a song
   (E9/EA) ends that voice; ~130 ms output latency; ~1-2% of one core (render thread).
5. **Checks offline**: `plugin/Snes.Tests` (`dotnet run -c Release -- check | render PACK SLOT SECONDS OUT.wav
   | renderall PACK DIR SECONDS | bench PACK | compare REF.wav OURS.wav | bands | lags`);
   `tools/snes_song_ref.py check ROM PACK --slots 24,14 --seconds 20` records each song from Snes9x
   (`tools/snes_harness.py capture_audio()`, a test copy of the ROM in build/snes-test) and compares level,
   loudness over time, spectrum, tempo and waveforms (Beyond Chaos, 28 songs with the resident waveforms:
   levels within 0.41 dB, spectra within 0.8 dB, tempo within 0.5%). In game: the harness command (state: each channel, the player's song,
   levels before/after volume, load, late ticks; `play SLOT`, `stop`, `vol V` (the game's BGM volume, as its config
   sets it), `log`).

## Plugin features (C#)

A plugin's `.csproj` sets `<PrGame>` and imports `plugin/PrKit/PrKit.props`, which compiles the kit
in and references the game's BepInEx and interop assemblies. The kit is compiled into each plugin,
so mods never depend on one another's kit or version, and it registers no IL2CPP classes, so any
number of kit plugins load side by side.

```csharp
public override void Load()                      // Plugin.cs (the scaffold writes it)
{
    Kit.Init(Log, "Five Jobs");
    if (!Game.Require(PrGame.FF5)) return;       // built on FF5's own code
    if (!MagiciteDir.Has("FiveJobs")) { Kit.Warn("data not installed: off"); return; }
    Features = new FeatureHost(Config, new Harmony(Guid));
    Features.Add(new JobLimits());
    Features.Add(new SingleGamepad());            // the kit's Steam Deck double-press fix
    Features.ApplyAll();
    AddComponent<FiveJobsRunner>();              // its own runner class name (IL2CPP registers by name)
}

class JobLimits : Feature                        // one class per thing the mod changes
{
    public JobLimits() : base("Jobs", "JobLimits", true, "Four jobs per run.") { }
    ConfigEntry<int> count;
    public override void Bind() => count = Setting("Count", 4, "How many jobs.");
    public override void Apply(Harmony h) =>
        Hooks.Patch(h, Hooks.TypeByName("Serial.FF5.Management.JobManager"), "ChangeJob", typeof(JobLimits), prefix: nameof(ChangeJob_Prefix));
    public static bool ChangeJob_Prefix(Il2CppSystem.Object __instance) { ... }
    public override string Check() => Master.Ready ? $"{Master.All<Last.Data.Master.Job>()?.Count} jobs" : null;
}
```

(The FF5 names above are placeholders; find the real ones in `kit.py api ff5`.)

What the host does: a `[Section] Key = default` switch per feature in `BepInEx/config/<guid>.cfg`;
only enabled features are applied; a feature that throws while starting is turned off and logged,
the others still start; `Update`/`OnGUI` are called every frame with each feature's exceptions
logged once; `Check()` runs once the game's data has loaded and its line goes to the log
(`[check] JobLimits: 22 jobs`), which is how a headless run shows a feature works; `[Kit] PerfLog`
times every feature.

Rules every hook follows (from the FF6 crashes in PORTING.md "Plugin"; the engine is the same in
every PR):

- `Hooks.Patch` refuses methods whose machine code is tiny (empty, a jump, a ret within 6 bytes):
  the linker folds identical functions, so hooking one hooks many, and reading the wrong object's
  fields closes the game. Hook the method that does the work. It also refuses a hook that can't skip the game's code (postfix
  only, or a prefix that returns no bool), and warns about any other, on a short method with a short jump inside it (`[patch] X not patched: its native code is N
  bytes with a short jump ...`): the detour moves the method's first instructions, the moved jump lands in the
  padding, and the game's own call closes the game (an int3; BNW 2026-11-21: `BattleUtility.GetBattleModeByConfigValue`
  = xor / test / je / mov / cmp / cmove / ret, 17 bytes). A short method without a jump is fine
  (`ColosseumInfomationData.IsRewardNameUnknown`: cmp / sete / ret). Don't hook such a method; set the value it
  feeds instead, or do its whole work in a prefix that always returns false (`DamageScope.Clamp_Prefix`: a void prefix
  there closed the game at a clamp below its minimum, 2026-12-28). To look: `dump.cs`'s Offset for the method, then its bytes in GameAssembly.dll.
- Check the instance before touching it: `if (!Hooks.IsA<T>(__instance)) return;`.
- Harmony can't patch `MasterManager`'s generic methods. Read data with `Master.Get<T>(id)` /
  `Master.All<T>()`, text with `GameText.Get/Set`.
- Hooks run on several threads (stat getters do): lock what they share. Log with `Hooks.WarnOnce`
  / `NoteOnce`, never every call.
- `Last.*` types are the shared engine (the same in all six games); `Serial.FF<n>.*` is one game's
  own code. A plugin built against FF6 that touches only `Last.*` usually runs in FF5 too; for
  anything else use `Game.Require` or `Hooks.TypeByName("Serial.FF5....")`.
- UI found in a screen's first frame has stale positions (it slides in), and anything added under a
  layout group becomes a layout item: parent new UI to an existing text (PORTING.md, the EL display).
- Icons inside text (`PrKit/TextIcons.cs`): the PR's Text draws no pictures, so a message can carry `<EL_Fire>`
  (Ice, Bolt, Earth, Water, Poison/Dark, Holy, Wind) and `TextIcons.Apply(harmony, name)` + `TextIcons.LateUpdate()`
  in the runner draw the game's own attribute icon there, in any window (a `Text.set_text` prefix swaps the tag for
  no-break spaces; the icon is placed with the Text's own layout). BNW's descriptions use it
  (`bnw_text.sections(rom, icons=True)`); a mod without the hook would show the tag, so only pass `icons=True` with it.
- Screen flashes for light-sensitive players (`PrKit/FlashLimiter.cs`, 2026-12-09; WC `-frw`/`-frm` since 0.6.41,
  Extra Options' Reduce Flashes since 0.4.86): set `FlashLimiter.Current = () => <Off|Worst|Most>` from your rules
  and call `FlashLimiter.Apply(harmony, "[tag]")` once. It hides spell effects' screen fills (EF_Square layers as big
  as the effect camera's 256-unit view) and screen-sized glows (one to four light billboards past 512 units), skips
  battle background colour reactions, the critical-hit fade and event `Fader.Flash` light, all with timing kept;
  `Report()` / `HiddenDrawing()` for tests. Don't hook `EffectReaction.End`: its native code throws at a battle's end,
  and through a managed hook that exception is logged as an error. To find a spell's bright layers: WC's `flashes_scan`
  check + `tools/flash_scan.py`.
- A mod's own logo (2026-12-26): `TitlePicture.Install(harmony, png)` puts it on the title screen (any game: 1728x530, the
  logo 986 wide in its middle), and in FF VI `Ff6.TitleDemoLogo.Install(harmony, letters, emblem)` in the title's demo, on
  one 2048x1024 sheet each. The demo's letters are a stencil: an opaque sheet with clear holes, and the flames show through
  the holes only, without a soft edge. `Ff6.TitleDemoColors` recolours the demo and leaves pictures named `logo_*` alone.
- A mod's own cursor stops in a game menu (`PrKit/MenuKeys.cs`; BNW's esper screen: the name and EL rows around the
  spell list): `MenuKeys.Apply(harmony)` once; in the screen's input update `Begin()`, `Hide(key)` for keys your stop
  owns this frame, `Pressed(key)` to read them, `End()` in its postfix. When a press moves the hand between your stop
  and the game's cursor, `Take(key)`: a pad press lasts several frames and the game's cursor counts a key held past a
  frame it didn't see as a new press (one Down went two rows). When the game's cursor gets the hand back, set its
  `Cursor.Index` too: screens' select calls can move the hand and leave the index, and the next press lands on the
  row already shown (BNW's "Down twice past the first spell", Deck 2026-12-04).
- The game's build strips the Unity code it doesn't use. The interop DLLs still list it, so it
  compiles, but the call throws `Method unstripping failed`. IMGUI's `GUI.DrawTexture` and
  `GUI.DrawTextureWithTexCoords` are stripped: draw with `GUI.Box(rect, content, style)` where
  `style.normal.background` is the texture (Battle Options' EnemyAtb, the WC flags screen).
  A no-graphics headless run never paints, so it can't catch this. `kit.py check <mod>` reads the
  built DLL and names every stripped method it calls (needs `ilspycmd`).

### Battle ledger and bug reports (`PrKit/BattleLedger.cs`, `PrKit/BugReport.cs`)

A player's "this fight did something odd" can't be reproduced without a record of the fight. Every plugin on a
`FeatureHost` gets both of these with no code (FF IV, V and VI builds; `Last.*` types only):

- **The ledger** keeps the newest 4,000 rows of battle history in memory. Nothing is written per hit. Row kinds:
  - `battle`: a battle began (the party and the monsters with their HP) or ended (the judgment).
  - `act`: an action started executing. Attacker (`atk_side` P/E, `atk_id` character or monster id, `atk_slot`,
    name), `command`, `ability`, and that ability's master data: `power` (`standard_value`), `accuracy`
    (`accuracy_rate`), `hits` (`attack_count`), `ability_type`, `element`; the item used; its target or target list;
    `mp_spent` as a note.
  - `hit`: one damage, healing or miss number on one target. The action's columns again, `result` (hit, crit, miss,
    heal), the game's `hit_type`, `value` as the popup got it (negative for an absorbed hit), `value_kind` (hp/mp),
    `tgt_hp_before`, `tgt_hp_after`, `tgt_hp_max`, `st_added`, `st_removed`. `src` says how the attacker was found:
    `function` (the popup's own battle function), `act` (the action executing, when the unit is one of its targets),
    or empty (a poison or regen tick). `atk_stats` and `tgt_stats` are both units' stats, HP and statuses, so the
    number can be worked out again: `tools/romjudge/log.py` has the mod's ROM do it (`docs/rom-judge.md`).
  - To see the whole game rather than one rule, play a route on the SNES game and on the port and have them compared, stop by
    stop (`tools/duet_run.py`, `docs/duet.md`).
  - `status`: a unit's statuses changed and no hit row showed it (a status-only spell, a timer). Written when the
    next action starts.
  The game applies an action's results before the action plays and long before it shows their numbers, so the HP
  columns are sampled, not read from the hit: the ledger reads every unit's HP once a frame. `tgt_hp_after` is the
  HP when the number appeared; `tgt_hp_before` is the HP before the newest change seen up to the action's start
  (the action's own result), or the HP at its start when nothing had changed yet. All of one action's hits on a
  target share both. A change nothing showed (a mod or the harness writing HP directly) just before an action
  counts as that action's.
- **The bug report**: F11 writes `<game>/BepInEx/bugreports/<yyyyMMdd-HHmmss>.zip` and shows the path on screen (where
  the plugin's runner calls `Features.OnGUI()`) and in the log. Nothing is uploaded. The zip holds `ledger.csv`,
  `report.json` (the game, map, position and battle; every BepInEx plugin with its version and DLL hash; the kit; the
  Magicite folders; the active seed for a mod on the kit's seed library), `LogOutput.tail.log` (the last 512 KB of
  BepInEx's log), `saves/` (read-only copies of the current slot's save, the newest saves beside it, and their
  sidecars) and `bundle-notes.txt` when something was left out. The log tail and `report.json` can name the player's
  Windows user folder, so the zip is for sending to the mod's author, not for posting in public.

Config, in any kit plugin's file (the first plugin that changes a key decides for the process):

| `[Kit]` key | Default | |
| --- | --- | --- |
| `BattleLedger` | `true` | `false` stops the recording. |
| `BattleLedgerCsv` | `false` | Also append every row to `BepInEx/battle_ledger.csv` as it happens (a file with other columns is kept aside). |
| `BugReportKey` | `F11` | A Unity key name; `None` turns the key off. On a Steam Deck, map a back button to it in Steam Input. |

Harness: `ledger [rows]` answers with the newest rows as CSV (`ledger clear`, `ledger note <key> <value>`,
`ledger record <kind> <text>`), and `bugreport [reason]` writes a zip and answers with its path.

A mod adds what only it knows. Every call is safe from any plugin, whichever plugin's kit copy owns the ledger, and
does nothing when no ledger runs:

```csharp
BattleLedger.Column("bnw_factor");                    // at load: a CSV column of its own (other notes share "notes")
BattleLedger.NoteNext(target, "bnw_factor", "1.5");   // when a hit is calculated: onto that target's next hit row
BattleLedger.Note("proc", "Wind Slash");              // onto the newest row
BattleLedger.Record("morph", "Terra reverted");       // a row of the mod's own kind
BugReport.AddInfo("data_version", () => "3.0-frc");   // a fact for report.json
BugReport.AddFile("mymod/state.json", () => path);    // a file copied into the zip (null: none now)
string zip = BugReport.Create("the player's menu entry");
```

`NoteNext` keeps a short queue per target: a key noted a second time starts the notes of that target's following
hit, so a multi-hit action's calculations line up with its numbers. A plugin without a `FeatureHost` (BNW) calls
`BattleLedger.Bind(Config)`, `BugReport.Bind(Config)`, `BattleLedger.Start(harmony)` and `BugReport.Start(harmony)`
at load, `BattleLedger.Update()` and `BugReport.Update()` every frame, and `BugReport.OnGUI()` for the on-screen
line. A build made with `-p:PrKitCommit=<sha>` carries the kit's commit, and `report.json` names it per plugin.
The ring, the CSV and the zip's file plan are tested offline (`PrKit.Tests`: `LedgerChecks`).

## Testing

- Offline, in seconds: `.venv/Scripts/python -m unittest discover -s tests` (each scaffolded mod gets
  a `tests/test_<id>.py` that validates its Magicite folder), `cd plugin/PrKit.Tests && dotnet run -c Release`
  (the kit's game-free logic), `kit.py check <mod>`. `tools/run_tests.ps1 -Offline` runs them all.
- A new or changed kit C# file, before it goes into `plugin/PrKit` (every plugin compiles it at once):
  `tools/kit_cs_check.py MyFile.cs` compiles it with the live kit (every part on) in a throwaway project;
  `--replace plugin/PrKit/Ff6/X.cs:C:/scratch/X.cs` checks an edited copy in the kit file's place. Then move
  it in and build the FF6 plugins (`dotnet build -c Debug`).
- The kit alone: `cd plugin/PrKit.Build && dotnet build -c Debug --no-restore -nologo -v q` compiles every
  kit file with every part on (FF6, Seeds, Snes) and no mod code, in ~15 s; its errors can only name kit
  files. First after any kit edit, before the plugins.
- A mod's in-game checks (`plugin/PrKit/SelfTests.cs`): each is one static method in any file of the plugin,
  found by name at load, so a new check never edits a shared test file:

  ```csharp
  [SelfTest("jobs.limit", Needs = "field", Timeout = 120)]
  static IEnumerable<TestStep> JobLimit(TestContext t)
  {
      yield return t.Until(() => Master.Ready, 30, "the master data");   // polled each frame
      t.Check(JobLimits.Count == 4, $"{JobLimits.Count} jobs");          // a PASS/FAIL line
      yield return t.Wait(1.5);                                          // game seconds
  }
  ```

  The plugin starts them from its test request (`selftest=jobs.limit,jobs.*` or `*`):
  `SelfTests.Start(typeof(Plugin).Assembly, spec, line => Log.LogInfo(line))`, then
  `SelfTests.Update(gameTime)` each frame until `SelfTests.Done`. `Needs` names a fixture the mod
  registers (`SelfTests.Fixtures["field"] = t => <steps that reach the field>`), run before the test.
  A step or test that times out, throws or lacks its fixture fails and the next one starts. Lines:
  `[selftest] PASS|FAIL <test>: <what>`, then `[selftest] <test> pass|fail (<n> checks, <f> failed)`.
  The runner itself is game-free (PrKit.Tests runs it on a fake clock).
- In the game, headless, **only with the user's OK and never while they play**:
  `kit.py run ff5 --harness` starts the game with no window and no sound, and a kit plugin of that
  game takes the request: every save is blocked for the run (if the save hooks can't be installed,
  it quits instead), the sound is muted each frame, the harness listens on 127.0.0.1:47811. The run
  stops its own game if a window appears, if anyone else starts the game, on `--until <regex>`, or
  after `--minutes`. Talk to it with the same client as BNW's harness:
  `.venv/Scripts/python tools/game_harness.py state "press action" "wait 60"`. Built-in commands: ping,
  help, state, press, wait, skipmsg, newgame, slots, load, warp, script, battle, encount, log, shot,
  shotinfo, quit.
- Screenshots, still headless: `kit.py run <game> --harness --graphics` (BNW: `probe_headless.ps1
  -Graphics`) keeps a graphics device with no window; `shot <file.png> [width [height]] [layers] [world]`
  draws the frame from the game's cameras (a windowless run draws nothing by itself) and writes a
  PNG, `layers` each off-screen layer too (field, UI), `world` without the canvases (a title demo: the game turns its UI camera off for it); `shotinfo` lists the cameras and canvases. Something quick (a
  casting motion, a battle entry): `film <count> <every> <sheet.png> [width] [when <regex>]` puts a picture each few
  frames on one sheet, starting at the battle log line that matches; `film` alone says when it's written.
  A mod adds its own: `Harness.Register("jobs", args => "...", "jobs: each character's job")`; a
  handler that returns null is called again each frame until it answers (waiting for a battle, a map).
- Story-state fixtures (FF6, 2026-11-28: `tools/story_layers.py`, `PrKit/Ff6/HarnessStory.cs`): a scene past
  a New Game state needs its NPC on the field, and a room's load script shows a story layer
  (`SetEntities ev_e_0063`) or un-hides an NPC only behind flag tests. `story_layers.py ROOM LAYER [ENTITY]
  [--mod DIR]` walks the load script symbolically (both ways on each unknown flag; SetFlag/Calc, Call/Return,
  puppet Hide/Show tracked) and gives the fewest story flags and party members that show it (a flag both of
  whose values work is left out), as harness commands; `layer_state()` / `harness_args()` for a batch
  generator. In game, a plugin that calls `PrKit.Ff6.HarnessStory.Register()` gets `story flags
  ScenarioFlag1:55=1 ...` (each flag's earlier value kept), `story undo` (back to them: the next request
  starts clean), `story join 4` (the game's own JoinCharacter); then `warp` into the room (its load script
  runs again) and trigger the NPC. T-Edition's gate: `build/batches/ted-gate-story.py`.
- Never by driving the screen (no computer-use, no visible launches).

## Install and ship

`pr/modkit.json` lists every mod. `kit.py deploy <mod>` builds (the entry's `build` commands, then
the plugin, then `post_plugin_build`), installs on the PC (the game closed), then pushes to the Deck
(`--pc` / `--deck` for one side, `--full` resends BepInEx, `--dry-run` shows the plan and the Deck
script). Mods with the same `exclusive` tag for a game are never installed together: the others move
to `BepInEx/mod-shelf` (their Magicite folder beside them as `<Mod>.magicite`), and come back with
their `keep` folders (player data) when deployed again. Brave New World and Worlds Collide keep their
own `tools/deploy.sh` (its WC seed sync and bundle steps); `kit.py deploy bnw|wc` runs it.
`kit.py package <mod>` (= `tools/package_mod.py`) writes the player zip: the plugin folder, the
Magicite folder under the game's own `_Data` name, a README (BepInEx build, Magicite, the Proton
launch option `WINEDLLOVERRIDES="winhttp=n,b" %command%`, the mod's `readme_note`); never a ROM
(`.sfc`/`.smc` are refused), and never the game's own files: a file byte-identical to one in the
game's extract (`pr/vanilla`, `kit.py extract`) is refused (Magicite `keys/` lists aside). A mod
that needs copies of game files makes them on the player's machine from their own game:
`tools/pr_bundle.py` reads any PR's text assets with the standard library alone (byte-identical to
`extract.py`'s on all 2,374 of FF6's text bundles, 30 s), and modkit.json's `package_leave_out` /
`package_magicite: false` keep the made parts out of the zip. `player_setup` names the script the
plugin runs to make them; the packager refuses the mod until the plugin's DLL names it.

Every zip `kit.py package` writes holds a release manifest (`tools/prkit/manifest.py`, 2026-12-23):
`BepInEx/plugins/<Mod>/release_manifest.json` with the mod, its version, the kit commit and the mod
repository's commit it was built from, the port's miss counts, and each file's SHA-256. `kit.py manifest <zip>`
prints it; `kit.py manifest <zip> --stamp --mod <mod> [--kit SHA] [--source SHA]` writes one into a zip put
together another way (an earlier zip with a new DLL). An installer that reads it removes what the last install
listed and this one doesn't (`manifest.stale`), so a release that renames or drops files leaves none behind.
A mod whose zip holds its whole Magicite folder says so with modkit.json `"package_complete": true`: the
manifest's `complete` then names that folder, and an installer also removes anything there the zip doesn't hold.
Never for a seed mod (its seeds live in that folder) or a mod with `player_setup`. The release gate's build
identity doesn't count the manifest, so stamping a tested zip changes nothing it checks.

Worlds Collide is public (2026-11-12, the user: "just make a github release and make the entire WC
thing public"): https://github.com/thomasjteachey/ff6pr-worlds-collide. `tools/wc_publish.py`
re-exports its tree into `../ff6pr-worlds-collide` (the WC plugin, all of `tools/*.py`, prkit, the WC
tests, these docs; WC itself as the `mods/worlds-collide` submodule at the commit used here; the
same game-file check as the zip), then commit and push from there. Releases carry
`build/dist/WorldsCollide-PR.zip`; it's over the Chrome extension's 10 MB upload limit, so it goes
up in two parts that the release page's JavaScript rejoins into one File (SHA-256 checked) and hands
to its `#releases-upload` input (v0.6.0, 2026-11-12), or by hand. No GitHub CLI on this PC.
Releases through v0.6.3 are marked Pre-release: v0.6.0, v0.6.1 (the setup recipe: first start
~10 s), v0.6.2 and v0.6.3 (playtest and SNES-WC parity fixes). Bump `Plugin.Version` with each.

Worlds Collide's (2026-11-12): `tools/wc_gamedata.py`. Every copy of the game has the same files, so
`wc_bundle.py` works out the player's files once (`make_recipe`, ~40 s): `generator/gamedata_recipe.json`
says how to make each of the 1,633 (a copy of a game file, a game monster AI script under a slot's
name, a line patch of a game file's JSON or text with WC's changes, a duplicate, or one of ours
shipped in `generator/gamedata/`: key lists, the cache), each with its sha1, and
`generator/gamedata.json` lists the 1,584 game files that takes. `wc_gamedata.py setup` (bundled
Python, ~10 s on the PC: 5.5 extract, 4.5 make) reads them from the game's bundles, makes and checks
every file, gives the shipped cache this folder's vcache stamp, then writes `generator/vanilla/.complete`
(the manifest's id). `wc_gamedata.py status` exits 0 when that's current; `selftest` makes a player's
install from the build and compares it file by file.

### Game files made on the player's machine, and a mod's in-game generator (kit; bc-seeds, 2026-11-20)

The kit's versions of WC's, for any mod (WC keeps its own files): `tools/gamedata.py` (a `Spec`: the
mod's folder name and its `package_leave_out`; `make_recipe`, `setup`, `selftest`, `status`, `main`) with a
thin `tools/<mod>_gamedata.py` (Beyond Chaos: `tools/bc_gamedata.py`), and `plugin/PrKit/Seeds/GameData.cs`
(`new GameData { Tag, Title, Script = "<mod>_gamedata.py", MagiciteFolder, Data, Generator }`,
`EnsureSetUp()` first thing in `Load`; the DLL then names the script, which `player_setup` needs). A made
file that isn't any game file is shipped as the mod's own and named in the recipe's output, for a look.
`tools/gen_bundle.py`: the generator's Python (`python_runtime(dst, packages=["PIL"])`: CPython from this
PC's install plus site-packages a mod's randomizer imports, with their licenses), the tool scripts its
entry scripts need (`copy_tools`), bytecode (`precompile`), `no_roms`. A whole player bundle writes
`generator/bundle.json` last (the Deck tooling counts an install as complete by it).

### A randomizer without the SNES ROM: tracing what it reads (`tools/bc_trace.py`, `bc_basedata.py`)

How Beyond Chaos's generator went ROM-free, reusable for any randomizer that runs on ROM bytes:
`bc_trace.py record` runs it with every random draw recorded (each `random.Random`, labelled by where
it's made; seeds too) and every ROM byte it reads (input buffer, and output bytes not yet written)
filed under the function that asked; whole-ROM copies (checksums, mirrors) and `fout.read()` style
reads show as bulk, their bytes recording what's used of them. `diff` compares two runs stage by stage
(a randomizer that reseeds per stage only needs each stage's own reads); `port` lists what our side
(porter and post-steps) reads of both ROMs. `bc_basedata.py` turns the traces into shipped regions by
category (data, maps, palettes, events, code, shapes), less the reads of content the randomizer only
copies or rewrites (stand-ins: `bc_romfree.py`), and `bc_parity.py` makes a seed both ways and compares
the folders. The porter's `port_sprites` takes `profile.sprite_identity = "pointer"` (a monster's sprite
by its graphics pointer, not its pixels) for an input with no graphics.

## Where BNW and WC stand, and what's left

- **The seed system is the kit's** (2026-11-20, `plugin/PrKit/Seeds`, compiled in only with
  `<PrKitSeeds>true</PrKitSeeds>`): `FlagSet`/`FlagValues` (flags JSON from a mod's exporter: WC's
  `-flag value` or BC's `name:value` style), `SeedGenerator` (the mod's `<mod>_seed.py` in a hidden
  process, "[tag] ..." progress), `SeedLibrary` (seeds/<id>/ with full tables + text + changed files,
  `LiveData` apply, Magicite file swaps (a file the baseline hasn't, such as a new room's, is put in with the seed
  and deleted with it), the save hooks that remember each save's seed; the mod's rules as
  callbacks), `SeedScreen` (the options screen; subclass it), `TitleMenuEntry`, `PadInput`, `ModDataDir`,
  `ChestBattles`. Python: `seed_live.py` (managed tables/files, the baseline) and `seed_info.py`. Worlds
  Collide's classes are facades over these; Beyond Chaos (`plugin/BcPlugin`) is built on them.
  `LiveData` sets every `*_en.txt` in a seed's message folder as texts, except `story_cha_<lang>.txt`
  (2026-11-21): the game's own speaker format (story line key -> its name box, e.g. `(GAU)` or `Impresario`),
  set in `MessageManager.speakerDictionary`. A mod that writes one keeps the vanilla lines of the keys it
  changes in its baseline, as for story text (Beyond Chaos: `bc_events.speaker_keys()`).
  A seed that is a whole port (its own Magicite folder: tables, texts, map files, the port hosts' packages;
  Career Day) is taken in at the title screen without a restart (2026-12-14, `Seeds/LivePort.cs`):
  `LivePort.Before(folder)` before the folder is replaced, then `LivePort.After(features, folder, vanillaDir)`.
  That rebuilds Magicite's registry (`MagiciteLive`: Magicite's own GenOurFiles/FillOurFiles again, so new
  and dropped files take effect). It sets the port's tables and texts, and puts back to the game's own any
  row or text the earlier port changed and this one doesn't (`LiveData.Apply(dir, vanillaDir)`, `LiveData.Note`).
  The game keeps lookups it built from the tables it started with: the caps, the experience curve, the element and
  status groups, the characters' picture names. `LiveData.Apply` builds them again whenever it set a row, so a seed
  taken in at the title screen levels, resists and looks as after a restart; `LiveData.CheckLookups()` counts them for
  a mod's own seed check (2026-12-26).
  It also reloads the port hosts (`FeatureHost.ReloadPort`: the event VM reads its package again, and hosts
  that found no port at load start now). An AI or engine package that a host already runs still needs a restart.
  **Which plugin hosts a port** (2026-12-16, `PortClaim.cs`): each kit plugin compiles its own kit copy, and
  one copy per process runs the event VM, the monster AI, the battle engine and FF V's ATB. A plugin that ships
  a port calls `PortClaim.Own("<its Magicite folder>")` in `Load`, before `FeatureHost.ApplyAll`; its copy
  claims that port's hosts at once. Any other kit plugin (one that only plays a data-only port) waits for the
  first frame, when every plugin has loaded, and stands aside if a plugin owns the folder. Kit copies from
  before this rule claim at load whatever they find, so an older plugin that loads first still takes the port;
  the owner then logs `hosted by <plugin>, which claimed <folder> before its owner could`. Harness: each host's
  status (`snesev host`, `snesai`, `atb`) says `left to <plugin>` in the copies that stood aside.

- **Brave New World is on the kit** (2026-11-11, plugin v0.22.1): `BnwPlugin.csproj` imports `PrKit.props`,
  its 236 hook calls use `Hooks.*` (the same code `EsperHooks` held), `GameHarness` is the kit's `Harness`
  plus BNW's `party`/`skipmsg`/`quit`, and `FormulaProbe` blocks saves and mutes with `TestRun`. Its log now
  starts with a `[kit]` line and says `[test] saves blocked ...` / `[test] save to slot N skipped` where it
  said `[probe] ...`. Built and unit-tested (Rules.Tests); not yet deployed or run in game.
- **Worlds Collide is on the kit** (2026-11-19): `WcPlugin.csproj` imports `PrKit.props` (from `../PrKit`, or
  the `kit/` submodule in ff6pr-worlds-collide), WC's `LiveData.cs`/`PadFix.cs` gave way to the kit's
  `LiveData`/`SingleGamepad` (same `[Input] SingleGamepad` switch), `using PrKit;` in five files, WcTest's
  device check and mute go through the kit, `Kit.Init` starts `Load`. WC's own `h.Patch` hooks stay as they
  are, and its `FeatureHost` has `TestRuns = false`: WC's self-tests are WcTest's, not `prkit_test`
  requests. `plugin/Shared` and the one-off `migrate_wc.py` are gone.
- **The SNES monster AI interpreter is the kit's** (2026-11-19): `PrKit/Ff6/SnesAi.cs`, namespace
  `PrKit.Ff6`, compiled into FF6 plugins only (`PrKit.props`: `Ff6\*.cs` when `PrGame` is ff6). WC's
  `WcEnemyAi*.cs` run it in the PR's battles; WcAi.Tests checks it on WC's scripts. Brave New World's
  plugin compiles it too, for its own monsters next (BNW's AI changes are a few conditions: c2.asm FC 06/07,
  counters that can't trigger counters, the Lore range from $84, the vindictive-targeting fix).
  A mod whose boss changes formation (AI F2) on the SNES has no F2 in the kit's host yet: make the fight one PR
  party listing every form (later forms hidden at the start or brought in), and rewrite each F2 as F5 show (0 =
  refill when the F2 has 0x80, else 2) + F5 hide over the merged slots; slot masks and $30-$35 targets of a
  form moved to another slot are renumbered, and after an F2 the block's slot references are the new
  formation's (tools/ted_ex_ai.py rewrite()). HP carried over by an F2 without 0x80 isn't reproduced (each form
  keeps its own). A second mod's battle lines that collide with the first's go on numbers the first's scripts
  never show (the host keys F3 by one byte).
  Two SNES rules the host keeps for every mod (2026-11-29, BNW's Number 128 on the user's Deck):
  (1) **an attack its script gives no target** (no F1, no condition that set one) goes where the SNES sends it:
  the attack's targeting byte from the mod's own ROM (`port_ai.snes_ai_data` exports `attack_targets`, spell
  data byte 0, for any mod the porter runs), seen from the caster's side: `$40` "enemy by default" is the party
  for a monster, otherwise its own side; `$08` everyone there, otherwise one at random; `$00` itself; `$04`
  (whole field), `$80` and Battle/Special stay the PR's pick (`SnesAi.DefaultTargets`, WcAi.Tests
  DefaultTargetsTest). The PR's pick reads its ability range from its own side: BNW's HasteX (spell 0x25,
  `$2A`) hit a party member. The target keeper (`SnesAiTargets.cs`) also puts the script's targets back when
  the PR moves an act wholly to the other side. A data file without `attack_targets` keeps the old behaviour.
  (2) **a monster its script hid (F5 modes 3/4) keeps running its script** out of sight, its timers too, as
  the SNES's hidden monsters do; what it picks can't act, its variables, entries and misc effects apply
  (`SnesAiHostEntries.HiddenTurns`, one turn every 2.5 s). Scripts that bring themselves back depend on it
  (Number 128's arms: "if I'm gone and the timer has passed, restore me"). An F5 restore then hide on a
  dead monster in one list (vanilla's arms' death) leaves it dormant: nothing brought in until its script
  shows it. Porter side: `port_ai.READ_ONLY_ROUTINES` lists PR battle routines in `ENTRANCE_SCRIPTS` that
  never hide a monster (decompiled: sc_b_2010's No128RebornCheck only revives a dead arm), so a mod's own F5 entries in those fights
  stay its own (SNES_AI_STATUS ports; WC keeps the PR's AI for those fights).
- **The SNES's random battles are the kit's** (2026-11-20): `PrKit/Ff6/SnesEncounters.cs` (the danger counter
  on the PR's move counter, the roll before the game's own check, the party drawn against the set's weights)
  with a per-mod `SnesEncounterMod`, and `SnesEncounterRules.cs` (game-free: the rate tables, the roll, mean
  steps, the zone/terrain and set codes a mod's data may carry; PrKit.Tests checks it). `tools/
  port_encounter_rates.py` reads a mod's rules from its ROM. WC keeps vanilla's (its own tables in
  `WcEncounters.cs`); BNW reads its own from `bnw_data.json`. The harness has `encounters`.
- **Battle opening weights**. FF6 mods can opt into `PrKit.Ff6.SnesBattleOpenings.Apply` and
  supply formation weights, frontal preemptive odds, the equipment multiplier, a minimum
  party size for side attacks, and equipment content IDs. The game still selects and sets up
  the battle opening. T-Edition loads its rules from `ted_data.json` and uses the shared
  encounter importer for changed formation flags. The harness command `opening` reports the
  calculated weights and the live battle state. It can also select an eligible result in a test run.
- **The SNES's Offering and Genji Glove penalties** (2026-11-20): `PrKit/Ff6/SnesRelicPenalties.cs` with a
  per-mod `SnesRelicPenaltiesMod` (Offering x0.5 on every physical hit by a character, as the SNES's damage
  formula C2/2B9D does, not only on Attack; Genji Glove: `GenjiRule.SnesBug` = vanilla's own -25% when NOT
  dual wielding, `Pr`, or `None`). It turns the PR's Attack-only corrections off where its rule takes over and
  applies its own on `CalcControllerProvider.GetFightStatus` / `GetThrowStatus`. `SelfTest()` runs Fight and
  Mug through the game's functions in a battle. WC uses it (`WcSnesRules`, config `[Battle] GenjiGlove`); BNW
  keeps its own (BNW fixed the Genji bug and gates by command: `RelicRules`, `BattleFormulas`).
- **Equipment conditions that override immunity**. FF6 mods can call
  `EquipmentConditionPriority.Apply(harmony, () => modEnabled, rules)` from `PrKit.Ff6`.
  Each optional battle-entry rule lists the required equipped content IDs and the condition IDs
  whose immunity yields to the worn condition. The kit masks those immunities while the game
  resolves the worn conditions and then restores the native resistance map. T-Edition resolves
  the Cursed Shield and Ribbon content IDs from its generated equipment data.
- **Repeatable desperation attacks**. FF6 mods can pass a `DesperationAttackSettings` to
  `PrKit.Ff6.DesperationAttacks.Apply`. The mod supplies the successful rolls and die size, a map
  from character status IDs to ability IDs, and any blocking equipment content IDs. The kit handles
  the Fight and Near Fatal checks and replaces the native timer and per-battle limit.
- **The SNES's desperation-attack conditions** (2026-12-16): `DesperationAttacks.SnesTargets(harmony, tag)`,
  installed by `AutoTargets.Apply`. The PR's selector (`BattleProgressATBFF6.CheckAndChangeDyingSpecialAbility`,
  decompiled `tools/decomp/battle`) checks Near Fatal, its 25.6 s gate, `CantUseDyingSpecialAbilityConditions`
  and a 1-in-16 roll, but not what the SNES also requires (C2/15C8): the attacker not Muddled and without Image,
  Zombie or Clear, and a monster among the Fight's targets. Without that, a Muddled character at low HP could
  turn a swing at itself into its desperation attack and kill itself. The check runs in front of the PR's selector
  and inside the `Apply` replacement. Harness: `desperation [status | tries <N> | guard on|off]` (`tries` runs
  the game's selector up to N times on the next party Fight, to stand in for the 1-in-16 roll).
- **An item's abilities past its first function slot** (2026-12-03): `PrKit/Ff6/EquipAbilitySlots.cs`. The PR
  gives only slot 1 of an item's wear function group (`EquipmentAbilityData.AddAbility(ref character, item)`
  reads `Function1Id`, decompiled `tools/decomp/relics`); vanilla never lists one past it, ported items do
  (BNW's Fire Lance: HP +12.5% then the grip, which never applied). The game keeps equipment abilities in
  `OwnedAbilityList`, one per granting item (saved with the character); `OwnedCharacterData.EquipmentAbilitys`
  stays empty. A postfix on `UpdateEquipParameter` (equip, battle setup, save load) tops each ability some
  group lists past slot 1 up (or down) to one per equipped item granting it, through the game's own
  `AddAbility/RemoveAbility(ref character, id)`. `Has(character, id)` is the check to use. BNW (HP/MP
  percentages left to `SnesEquipmentMax`), T-Edition and BC apply it; WC's items have none.
- **No criticals on one's own side** (2026-12-28): `PrKit/Ff6/OwnSideCriticals.cs`, on where a mod calls
  `OwnSideCriticals.Apply(harmony, tag, on)`. The SNES's 1-in-32 roll is only for a target on the other side (C2/33FC,
  the same in the ROMs of BNW, WC's base, Beyond Chaos and T-Edition); the PR rolls for any target, so a strike on an
  ally could double. For such a strike the attacker's critical rate reads 0 inside `PhysicalExecution`. A weapon that
  pays MP for its critical still doubles on an ally, as on the SNES. Harness: `critrate <0-100> [every-side]|game` sets
  every strike's rate for a test (`every-side`: without this rule).
- **Suplex and the monsters that can't be suplexed** (2026-11-20): `PrKit/Ff6/SnesSuplex.cs` with a per-mod
  `SnesSuplexMod` (its list of PR monster ids, its Suplex ability, `Enabled`): the SNES's monster byte $13 bit 2
  makes Suplex miss. The PR has its own list for it, `battle_extra_data.json`'s `monster_meteor_list` (132 monsters,
  `meteor_flg` 0 = Suplex misses; read by `CalcControllerProvider.GetFightStatus` for ability 134 only): 52 of the
  SNES's monsters aren't on it and 7 are that the SNES lets Suplex hit. `BattleFunction2.HitCalc`'s prefix gives the
  game's list the mod's word, and its postfix turns the mod's Suplex on a listed monster into a miss (for those the
  game's list lacks); `SelfTest()` runs it through the game's functions in a battle. `SnesSuplexRules.cs` (game-free, PrKit.Tests): `VanillaNoSuplex` (159 PR ids: 146 named
  monsters and 13 unnamed slots; `tests/test_snes_rules.py` checks it against the US ROM) and `Misses()`. A mod that
  changes the bit lists its own from its ROM: `[idmap.monster(e.id) for e in ff6snes.enemies(rom) if e.raw[19] & 4]`.
  WC uses vanilla's list (WC never changes the bit).
  A mod whose seed gives other commands the same Suplex names them in `Copies`; one whose seed clears the
  bit on every monster answers `Everyone` (Beyond Chaos: `suplexwrecks`). `skillhits <ability> [n]` in the harness
  counts the game's own hit check on each monster of a battle, with the hooks on, and says how each try came out
  (`Zero` is a blow that landed for no damage; a try that picked another target isn't counted).
- **Long Blitz inputs** (2026-12-27): the PR's row of input icons (`SpecialAbilityCommandImageController`) holds ten, its own
  longest input with the confirm press. A longer one threw while the battle windows were set up, and both stayed empty with
  no order to give. `SnesBlitzInputs` gives the row the icons it lacks, so an input may have any length.
- **An ability list in a fixed order** (2026-12-27): `AbilitySort.KeepOrder(harmony, command, on)`. The game puts a newly learned
  ability at the end of the character's list; while `on()` says so, a list the player hasn't rearranged stays in the abilities' sort order
  (`ability.sort_id`), as the SNES's fixed lists do. A mod whose seed sorts a list writes the sort ids and calls this.
- **A mod's own ATB: Speed Balance, Quickfill, time held for actions, locked battle settings** (2026-11-21, for
  Brave New World; all off unless a mod turns them on; vanilla's numbers stay the defaults):
  `SnesAtbRules` takes a mod's multipliers and biases (`NormalK/HasteK/SlowK`, `CharBias`, `MonsterBias`,
  `MonsterBattleSpeed`, `MonsterHalfMore`: BNW's C2/09D2 is characters k 75/90/60 with Speed + 51, monsters
  k + k/2 with Speed + 20 and no battle-speed term), and `SnesAtb.Patch(h, chants: false)` hooks the fill rates only
  (a mod with its own command waits). `SnesQuickfill` (BNW's EF/FBC8): x2 battle time while no character waits for
  a command (`battleATBOrderUiStack` empty): gauges x2, chants, status timers and running away's charge
  (`UpdateEscape`) run twice that frame. `SnesBattleClock.Dt()` is that clock for what runs outside the ATB update
  (the AI scripts' timers: `SnesAiMod.BattleClockDt`).
  `SnesActionFreeze` (BNW's nATB, C2/1124): no gauge, chant, status timer or running-away charge moves while an action plays
  (`BattleActExection.GetStatingAct()`; `nowState` is never written by the game), Battle Options' Pause hooks,
  the held frame on the "pr.battle.timeHeldFrame" channel, a 20 s give-up (`TimeHold`, game-free).
  `BattleSettingsLock`: battles in Wait without writing the player's saved config (the battle speed isn't pinned:
  both BattleUtility readers are too short to detour safely; waits that read the same value come out right),
  and the Active/Wait and Battle Speed rows hidden (`ConfigRows.Hide(h, type, when)`). Hook order on
  `ATBCalc`: the mod's rate, then Quickfill's x2 (`Priority.Low`), then the freeze's 0 (`Priority.Last`):
  `Hooks.Patch` takes a Harmony priority. PrKit.Tests: "BNW's Speed Balance, Quickfill, time held for actions".
- **Skills given on the party's behalf** (2026-11-20, bc-events): `PrKit/Ff6/StartSkills.cs`. The SNES's SwdTechs,
  Blitzes, Lores, Dances and Rages are the party's; the PR's are each character's abilities (skill level 100 =
  known). `StartSkills.Teach(command, abilities)` teaches them to every owned character holding the command
  (`Sets`: PR command and ability ranges; Rage = 799 + PR monster id); with no holder they wait until
  `TeachPending()` (call it on joins). Opt-in: nothing runs unless a mod calls it. Generalized from WC's
  `WcRages`/`WcSkills` (WC moves onto it after its next release); Beyond Chaos's worringtriad start Lores use it.
- **Config rows** (2026-11-20): `PrKit/ConfigRows.cs` adds a mod's On/Off rows to the game's Config menu
  (a copy of one of the game's On/Off rows with a command type of the mod's own, after the battle rows and
  other mods' rows there; Battle Options' way). BNW's Encounters row is the first.
- **Worlds Collide's player setup** (2026-11-12, `WcGameData.cs`): the first thing in `Plugin.Load`,
  when `generator/vanilla/.complete` is missing or isn't `generator/gamedata.json`'s `"id"`, runs
  `wc_gamedata.py setup` with the bundled Python (42 s on the PC, in the console before the game
  window), then `WcMode` needs its success. BepInEx loads WC before Magicite (independent plugins
  go by GUID), so Magicite reads the folder made on that same start: no restart (headless check:
  setup, startup apply, 534 of 534 Magicite files the seed's). A deploy's install is already set up
  (`wc_bundle.py` writes `.complete` into the build deploy mirrors). The packager checks the DLL
  names `wc_gamedata.py`.
- **T-Edition's plugin** (2026-11-20, `plugin/TedPlugin`, AssemblyName `TEdition.PR`, GUID `ff6mod.tedition`):
  T-Edition's battle rules on the PR's engine, from `pr/ted/BATTLE_SPEC.md`. Built on the kit like Beyond Chaos
  (PrKit.props, FeatureHost features with `[Battle]` switches: Damage, Statuses, Commands, Victory), its
  game-free numbers in `plugin/TedRules` (offline tests in `plugin/Ted.Tests`: `dotnet run -c Release`). The PR
  computes vanilla FF6's formulas, so each rule is T-Edition's step over the game's on the same inputs
  (`CalcControllerProvider.GetFightStatus` / `GetMagicStatus` / `GetRecoveryStatus`: the prefix reads the
  elements, Def/MDef, Safe/Shell, Defend, row, Morph and the ignore-defense flag, the postfix scales the value);
  an attack with several elements reads a view of the target's element table (`ConfirmedResistanceAttributeList`),
  so the game's one-response rule gives 0 or a heal where T-Edition's sum does. The PR's defense block
  (decompiled PhysicalExecution / MagicExecution) is skipped as a whole for content flag 5, heals, Valiant Knife
  (by weapon row 11) and Drill/Chainsaw (by item), so "ignore-defense attacks meet Safe/Shell" is a factor too.
  Kit modules it runs on: SnesAtb (T-Edition's command waits), SnesStatusTicks (the SNES status clock, held while
  an act plays through the AppDomain "pr.battle.timeHeldFrame" channel), SnesHitRates (both lists emptied),
  SnesEsperBonus (every esper "none"), SnesUmaro, SnesAiHost (`ted_ai.json` + EX's `ted_ex_ai.json`, merged; EX's
  attack overrides through `SnesAiMod.AbilityFor`). Its data is in `BepInEx/TEdition` (`tools/ted_plugin_data.py`:
  item slots -> PR content ids/rows/names, new weapon rows, flagged monsters, named items/abilities, vanilla
  esper bonuses), its saves are its own (`ModSaves "TEdition"`), and its success counters (Steal, for
  Orichalcum) live in the save's `OwnedKeyWaordList` behind the marker "TED1" (as BNW's esper data, "BNW1").
  Each rule logs `[ted] rule N: ...` the first time it fires. Harness: `ted`, `tedcheck` (the port as the game
  has it: new weapon rows, every item slot's name, drop slots, the drop-rate constants), `tedgive`, `tedkeep`,
  `enemyhp`, `tedrules`, `teddamage` (each damage rule through the game's own functions, nothing applied: rules
  off vs on against the computed factor), `tedsteal`, `tedgil`, `tedcast`, `tedcond`, `tedcounters`,
  `teddrops`. A test install: `tools/ted_testinstall.py install|restore|status` (through the PC test runner;
  never writes `build.json`).
- The kit hasn't run in a game yet: the first headless run of a kit plugin (or BNW's next probe run)
  should show `[kit]`, `[check]` and `[test] saves blocked` lines.
- FF1-FF5 paths are Steam's names and app ids, not yet seen on this PC.
- The SNES-to-PR porter (`tools/port*.py`, `ff6snes.py`, `idmap.py`) reads FF6's ROM layout; a port of an
  FF5 SNES mod needs FF5's layout first (the converters' approach carries over, the tables don't).
