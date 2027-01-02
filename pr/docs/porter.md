# The shared porter (FF6 SNES -> Pixel Remaster data)

Owner: kit lead. Moved verbatim from `pr/PORTING.md` on 2026-11-20 (roadmap item 5); `git log --follow` / the split commit trace any paragraph. Status rows stay in `pr/PORTING.md`.

## Modding kit (any Pixel Remaster; 2026-11-11)

`pr/MODDING.md` is the guide. `tools/kit.py` (package `tools/prkit`) knows all six PRs through Steam's
library list and does extract / api / setup (BepInEx + Magicite into another PR) / new-mod / check /
package / deploy (PC + Deck) / run (headless) for any mod in `pr/modkit.json`. `plugin/PrKit` is the
plugin library new mods compile in (`PrKit.props`): the hooking rules below as code (`Hooks`),
switchable `Feature`s, `Master`/`GameText`, `TestRun` (no saves, muted) and `Harness` (BNW's harness for
every PR), `LiveData`, `SingleGamepad`. Since 2026-11-19 the kit is its own public repository (ff6pr-kit), pinned as kit/ by ff6pr-worlds-collide and ff6pr-brave-new-world (tools/kit_publish.py, wc_publish.py, bnw_publish.py). BNW's plugin is on it since 2026-11-11 (v0.22.1); WC's waits for
the WC session to free WcPlugin (MODDING.md, "Where BNW and WC stand"). `tools/package_mod.py` now reads
the manifest (the same zips, checked file by file).

## Shared porter

`tools/port.py <profile>` diffs a modded US-v1.0-layout ROM against vanilla and
writes `mods/<ModName>/` (Magicite). All converters are mod-agnostic; a profile
(`tools/profiles.py`) only sets the ROM, output name, text policy and extras:

| Profile | ROM | Text | Extras |
|---|---|---|---|
| `bnw` | build/brave-new-world/…FRC.sfc | BNW names everywhere + BNW descriptions (own encoding) | `bnw_data.json` (esper rules); Rage odds 2/3 : 1/3 |
| `beyond-chaos` | latest build/beyond-chaos/*.sfc | only names/descriptions the seed changed | — |
| `worlds-collide` | latest build/worlds-collide/*.sfc | same | — (events not portable as data) |
| `tedition` | build/t-edition/T-Edition 3.0.7 (Mato).sfc (JP ROM; a US-layout image in memory, tools/jp_layout.py) | Mato's full names where they differ from the PR's | item identity, 4 drop slots; writes mods/TEditionPort, which `tools/ted_build.py` merges with the maps' and events' folders into mods/TEdition |
| `--rom X --name Y` | any US v1.0-based mod | same | — |

Opt-in profile options for what a mod changes in its code rather than its data (all off unless the profile sets them):
- `table_overrides = {table: {row id: {column: value}}}`: single values a mod sets in its event code (BNW: Shadow's
  hire costs 1000 GP, product 562; Phoenix Tear's item row takes Phoenix Down's revive).
- `function_overrides = {table: {row id: {"battle" / "menu": [(function, v1, v2, v3), ...]}}}`: a row's whole effect;
  each list becomes a function group found or made by the spell porter's allocator (`sp.function_group`, past the
  table's highest id). BNW: Restore and Regen / RegenX also cure HP, Elixir and Megalixir lift statuses (2026-11-21).
- `port_exp_table = True`: the mod's character EXP curve (SNES ED/8220, 99 words, x8 cumulative) onto exp_table
  group 1, up to the mod's last non-zero entry; later levels kept non-decreasing. A level cap goes through
  `game_constants` (`MAX_LV`). BNW: level 2 at 64 (the PR's 32), cap 50 (2026-11-21).
- `sync_monster_copies = True`: the PR's Coliseum copies of monsters (500+) take their regular's ported stats. A copy a story fight uses (an SNES formation's party, 1-576: White-D 611 in Fanatics' Tower, Chaser 551, Ifrit 552) takes its regular's steals, drops, EXP and gil too; Coliseum copies keep their own.

`port_bnw.py` is a wrapper for `port.py bnw`. Test any port with
`PR_MOD=<ModName> pr/.venv/Scripts/python -m unittest discover -s pr/tests`.
Only one ported mod should be installed in the game's Magicite folder at a time.

Beyond Chaos (New Player seed 9859608359) ports with no BC-specific code:
characters/commands/names, equipment (98 new equip groups), 348 enemies,
espers, shops, 193 chests, 151 encounter sets. Not portable as data: BC's
custom commands, sprite/palette/music shuffles, weapon procs.
T-Edition (2026-11-20): `port.py tedition` through `tools/jp_layout.py` + `profile_tedition.py`
(see "T-Edition feasibility"). Before that: T-Edition needed a Japanese-ROM layout profile (different table offsets, JP text
encoding, 6 MB ExHiROM relocations) — not started.

## Moved tables (`tools/snes_tables.py`, 2026-12-09)

Every porter reads FF6's tables at the US v1.0 file offsets. A mod that moves a table, to grow it
or to make room in an expanded ROM, used to be ported from whatever was left at the old place, with
no error. Usually that is vanilla's data.

Before reading anything, `port.py` now runs `snes_tables.detect`. For each of the 46 tables the
porters read, it takes vanilla's long-operand readers in the code banks (C0-C3, EE), for example
`LDA $CFC050,X`, and looks at the same instructions in the mod:

| What the mod's code says | Result |
| --- | --- |
| The same operand | The table is `kept`. |
| A new operand | The table `moved` there. The new operand minus the field's offset gives its new start. |
| Different code | The reader was `rewritten`. |
| Readers disagree | `split`: most readers agreeing counts as moved. |

For name tables, the detector also measures the record size whose records decode as clean names.

The port then follows the moves:
- A moved fixed-size table is copied back to its US offset in an image of the ROM held in memory
  (`ff6snes.MEMORY`). Every porter reads it unchanged.
- Lengthened names and tables reached through pointers (monster AI, chests) are read through
  `ff6snes.LAYOUT` (`ff6snes.layout(rom, name, default)`). That covers the readers in `ff6snes`,
  `snes_ai.script`, `port_chests.snes_chests`, `port_specials`, `port_spells` (Bushido) and
  `port_events`.

A move it can't follow stops the port, naming each table: a split, or a US place another table now
occupies. The report goes to `build/port_checks/<Mod>_tables.json`. `--ignore-moved` (or
`profile.ignore_moved`) ports anyway. A profile that builds its own US-layout image sets
`table_check = False` (T-Edition).

Checked 2026-12-09:
- **BNW**: the detector finds, unaided, exactly the name layout `ff6snes.SPELL_NAMES_BNW` hard-codes
  (magic names at 0x2FFC00 in 8-byte records, espers at 0x2FFDB0 in 9, skills at 0x26F567 in 11).
  Readers return identical names.
- **BC and WC**: nothing moved, and the image is the ROM as it was.
- **Return of the Dark Sorcerer 2.13**: 8 tables moved. Magic, esper and skill names moved and were
  lengthened to 9, 12 and 16 bytes. Monster AI moved to 0x4A0300, monster graphics to 0x2CD000,
  chests to 0x50E000 and 0x50E400, and map properties to 0x1A0000. Ported blind, the port had read
  vanilla's AI and changed 0 chests. Following the moves, it compiles RotDS's own AI (281 scripts,
  36 bosses plus 21 hybrids), changes 204 PR chests in 121 maps, and gets full names ("Will-o'-the-Wisp").

A table a porter starts reading goes into `snes_tables.TABLES`, so the check covers it.
`tests/test_snes_tables.py` covers the detector.

## Songs and art (`tools/snes_music.py`, `tools/snes_mod_art.py`, port_sprites "snes", 2026-12-09)

A blind port (`port.py --rom`, `profile.mod_media`) brings a mod's own soundtrack and art with no code of the
mod's own. Everything is found from the mod's code, as moved tables are:

- **Songs** (`snes_music.py`): each copy of FF6's sound driver loader is found by its readers' code (operands
  masked; vanilla's 8 readers, a copy where 5+ agree), so moved song, instrument and sample tables are followed
  and a second driver (T-Edition's bank 43) shows up by itself. The pause list's reader may be vanilla's or the
  common rewrite (0-terminated: T-Edition, RotDS; up to an id >= $80: Beyond Chaos). A song is vanilla's when its
  bytes are (same slot, <= 5% changed, or exact anywhere); the rest go in the pack. `<port>/music`: `songs.json` +
  `songs.bin`, `bgm.json` (BgmRules: song n = PR bgm 1000 + n; a vanilla slot the mod filled takes over that
  song's PR tracks; area songs through `data/snes_pr_maps.json`, surest pair first; battle songs per party unless
  the mod rewrote C2/BDB7), `song_bgm.json` for `event_translate.use_mod_songs` (`event_port.py --songs`).
  Beyond Chaos (`bc_music.py`) and T-Edition (`ted_music.py`) read their drivers and share the map rules through it:
  BC's output is byte-identical; T-Edition's `pause_songs` is now its own list (its rewritten reader), not
  vanilla's C5/06F9 it no longer reads.
- **Monsters** (`port_sprites`, `sprite_images = "snes"`): `snes_sprites.layout_from_code` reads the battle code's
  monster-graphics readers (C1/208C entries and its AND #$7FFF, C1/2087's dummy entry for the record size, the
  3bpp flag's byte, the tile base immediates at C1/210E-211A, palettes, stencil pointers and bank). Every monster
  that isn't vanilla's look or a swap is drawn from its SNES sprite into `<port>/art` (`pr_art.ArtWriter.monster`,
  monster_asset rows 2000 + m, in its own PR group, placed where the SNES draws it).
- **Characters and portraits** (`snes_mod_art.py`): the kit's map of vanilla's art (`snes_art.json`: battle groups,
  field atlases, portraits) turned back into SNES sprite numbers, read through the mod's own sprite pointers
  (C0/D0F2, D23C) and palettes (the per-slot index C2/CE2B), written to `<port>/art` where they differ from vanilla.
  snes_tables now also follows the sprite pointers, character palettes, portrait graphics and palettes and the
  battle song list.
- **In game**: `PrKit/Snes/SnesModMedia.cs` (`Patch`, `Load(<port folder>)`, `Update`) plays the pack on SnesBgm and
  serves the art through ArtSwap. A mod's plugin makes the three calls.

Return of the Dark Sorcerer 2.13 (2026-12-09): 254 of its 255 songs are its own (instruments at FB/0000, samples
in banks FC), 274 PR rooms take an area song; its battle-song code is rewritten (C2/BDB7 jumps to its own), so
battles keep the game's music. Its monster entries are 6 bytes at EC/D000 with 16-bit pointers into $60/0000:
all its monsters are drawn. Its cast, townsfolk and 19 portraits are all its own. Tests:
`tests/test_snes_music.py`, `tests/test_snes_mod_art.py`.

## Dialogue from the ROM (`tools/snes_dialog.py`, `tools/rom_dialog.py`, 2026-12-09)

A mod that grows FF6's script rewrites the dialogue reader. Return of the Dark Sorcerer uses 3-byte
pointers at CC/E600 with text in banks 40+, and T-Edition uses 3-byte pointers at 5C/9CE0. So the
porter doesn't assume a layout. It runs the game's own reader (C0/7FBF, called by event commands
4B/48) for each dialogue number in a small 65816 model (`snes_dialog._Cpu`) and takes the address
the routine builds.

- If the routine runs an instruction the model doesn't cover, it stops with `UnknownReader`; add the
  opcode to `_Cpu.run`.
- The text table is found from its reader's code as well (`dte_base`).
- Text is decoded in FF3usME's caption form, so BNW's `turns`/`convert` read it as they read BNW's
  scripts. On BNW's ROM, 3,068 of 3,083 dialogues convert the same as BNW's own script dump; the
  rest differ on button glyphs.

`rom_dialog.build(mod, vanilla, prefix)` turns that into PR lines:

- An unchanged dialogue keeps the PR's translation.
- A changed dialogue that is still its vanilla scene (same speakers, or a word overlap of at least 0.3)
  goes onto the PR lines `dialog_map` places on that number, through `tools/dialog_place.py`
  (`Placement`): the module that turns SNES captions into the PR's text and places them, for this step and
  for a mod with its own script files. A mod's exceptions are arguments (`dialogues`, `turn_overrides`,
  `centered_widths`), kept in the mod's own repository.
  Each line keeps the PR line's own timing tags (`compose`, the port-time twin of BNW's
  `DialogText.Compose`).
- Everything else gets keys of its own, `<Mod>_D<number>_<turn>`, with speakers, choices as
  `_c_NN`. They are listed in `build/port_checks/<Mod>_dialogue.json` for the event translator.
- A turn a mod writes in quotes loses them (`unquote`), as the PR writes speech.

- A turn the PR has no box for gets a box in the PR's scene, and a line the mod's scene doesn't have stays away
  (`Placement.boxes`, `tools/dialog_boxes.py`). The port lists them in `story_boxes.json`; the mod's plugin calls
  `StoryBoxes.Apply(harmony, tag)` and `StoryBoxes.Load(MagiciteDir.FolderPath("<Mod>"))`.
- The gear of whoever leaves the party goes back to the bag, where the mod's events still do that (`tools/port_unequip.py`);
  the plugin calls `FieldEquip.Enable`.

Before a new port, read [port-lessons.md](port-lessons.md): what earlier ones got wrong and what stops it now.

The step runs when `profile.rom_dialogue` is true, which is the default for a new mod. BNW (its
scripts), T-Edition (`ted_dialog`), BC and WC turn it off.

`snes_events.dialog_choices` uses the same reader, so event decoding counts a mod's choices (B6)
right. Event-layout scaffolds use it.

`tests/test_rom_dialog.py` covers the reader, the conversion and the placement.

### Dialogue check (`tools/dialog_lint.py`, 2026-12-17)

Every placement is checked before its lines ship. `rom_dialog.build` puts the findings in `res.lint`, its
stats and `build/port_checks/<Mod>_dialogue.json`; BNW's build prints them and writes
`build/port_checks/BraveNewWorld_dialog_lint.json`.

- **pages** (error when longer): a key that a PR script shows with two `Msg` in a row, given more
  pages than the PR's. In FF VI's Gau's-father house a two-page line there left the next box open and
  empty, a soft lock. Fewer pages is a warning.
- **speaker**: the PR line's speaker (`story_cha_en`) isn't the speaker of any SNES turn placed on it.
  Only story characters are compared (`named`); crowd names differ between scripts.
- **scene**: a weak line-map match (not `jp`/`pinned` at 0.7 or more) more than 15 dialogue numbers
  outside its scene's strong matches.

An open **pages** error stops `port.py`. Fix it, or list a key checked in game in the profile's
`dialog_reviewed` ({key: reason}); BNW's build lists its own in `bnw_dialog.LINT_REVIEWED`.

**Line-map corrections are shared.** `pr/data/dialog_map_corrections.json` fixes the line map for every
port, read through `dialog_map.load_map()`: `place` puts a key on the right dialogue and turns
(`[dialogue, first turn, last turn]` in the Japanese ROM's turns), `keep_pr` keeps the PR's text where
no SNES dialogue says the line, and `reviewed_scene` lists weak matches that are right (the check
counts them as reviewed for every mod). A wrong placement found in one mod's port goes here, not in
the mod's own tool, unless it only concerns that mod's rewritten turns (BNW's `TURN_OVERRIDES`).
`tests/test_dialog_lint.py` covers the checks and the loader.

## FF IV's maps (`tools/ff4_map_port.py`, 2026-12-27)

`port_ff4`'s stage `port_rooms`, before the events (they find the port's rooms through `ff4_events.use_rooms`). Vanilla as a mod
changes nothing (`tests/test_ff4_rooms.py`).

1. **Where can one come to?** `ff4_ways.World` follows every exit, warp and step past an edge from the worlds and the events:
   the maps in use, the cells walked there, and `ways(m)`, every way out with where it lands. A step back leads where one came
   from (the SNES keeps a stack of maps): a map with several ways in at one spot gets a room for each (`copies`).
2. **Which room?** `MapPort.plan`: the map's own PR room where the mod left it alone or changed some cells; a new PR map where it
   redrew the map, where the remaster has no room for it (or only one shown in scenes, without walls), and where maps that share a
   PR room no longer look alike.
3. **Drawing.** `ff4_rooms.Learned` knows which stack of PR tiles the remaster drew for each vanilla cell; `build` draws a whole
   map with it, `MapPort.patch` some cells of a room. Levels (a bridge over a river, a gallery) become the remaster's two walking
   layers with their layer changes (`ff4_rooms.Levels`).
4. **Walking it.** `MapPort.settle` walks each patched room as the game will and opens or shuts what differs from the SNES; where
   that isn't enough the map is drawn anew. `python tools/ff4_map_check.py MOD.sfc NAME` walks a finished port's rooms from every
   way in and tries every way out: no line it prints may be new to the mod.
5. **What is in them.** Doors, arrival points, chests (monsters in them too), save points, floors that hurt, names, monsters met,
   and what the remaster puts on such a tile (torches, doors that open, counters). People and events are the event step's.
6. **Colors.** A map in another palette is graded (`room_colors.json`, the kit's `RoomColors`).
7. **The worlds** (`tools/ff4_worlds.py`, first of all). The remaster's three worlds are the SNES's cell for cell, shifted. A
   changed cell takes its picture, terrain and vehicles' rules from the remaster's cell with the same SNES tile among the likeliest
   neighbours. A mod's land beyond the part the remaster has gives the map the SNES's whole size, going round (`loop_type`). A
   tile whose rules changed gets the terrain with these rules, one of the game's or a spare number (`foot_information`,
   `transportation_group`, `landing_group`). The map menu's pictures come from the game's own at run time: `world_pictures.json`
   lists which cell looks like which (the kit's `WorldPictures`). The remaster's load scripts change the ground by its own story
   flags (the mountains at Mist, Damcyan's ruin, the hole at Agart); the port's ask the same flags, and the event package answers
   them with the SNES's switches (`native_flags`, `ff4_worlds.STORY`; `BOOK` does it for the bestiary's worlds). New crystal
   spires on the moon are figures put together from the palace's own (`"pieces"` in `art.json`, the kit's `ArtNewGroups`).
8. **The map menu** (`tools/ff4_map_menu.py`, after the rooms). Its places (`gps_point`) follow the mod's ways in from the worlds:
   a place whose way is gone goes, a new way or place gets a point and a flag past the remaster's own. Chests count for the place
   their room is in, shop signs come from what the events of a place's rooms sell. `map_menu.json` says which flag makes a place
   known (the kit's `KnownPlaces`): the game sets it in a room's load script, which a mod's rooms don't have.
9. **Music and magic.** `MapPort.moods`: a room's song, the sound of the place, and whether Teleport leads out or back a room.
10. **Hidden passages** (`tools/ff4_passages.py`). The remaster marks a secret way and the roof over it (`hidden_passage.json`) and
   lets the party be seen there. Rooms drawn anew and changed stretches get theirs from the tiles the remaster marked in its own.
11. **One sheet a room.** The game draws a room from one tile sheet; `one_sheet.lower` puts a mixed room on one, last of all.

The bestiary's map (`tools/ff4_habitats.py`, a stage of the monsters', last of all) takes its places from the same ways in and its
points out on the worlds from the remaster's own, with one more for each stretch of land the mod built.

## FF IV's people and scenes (`tools/ff4_people.py`, `tools/ff4_cinematics.py`, 2026-12-27)

A mod's events run on the kit's event VM (`PrKit/Events`), and it owns every map: no person, line or story layer of the
remaster's is left in a room.

**People.** `ff4_people.clear` empties a room of the remaster's story (chests, doors, torches and moving tiles stay; a load script
keeps only what marks the place as visited). `People.place` then puts in one object for each NPC of the SNES map, in each PR room
the map is drawn as: its look by its sprite and palette (`ff4_sprites.py` finds the remaster's figure; a picture the remaster has
none of comes from the mod's ROM through `art.json`), its facing, whether it turns to who talks to it, and its walk.

- A wanderer gets its ground cell by cell (`added` rows' `Ground`): the cells one can walk to on the SNES from where it stands.
- An NPC that looks like whoever is with the party (a row of friends) has a body for each; the story picks one as the room loads.
- Attacks that only show something (effect 7E) are acts without a blow: `ff4_helpers.py` ties them to the remaster's own scenes, and
  `helpers` of the battle rules says whom a mod shows in the last fight (`SnesHelpers`, `EffectLooks.Shown`).
- A script names a party member by their number (`ff4_party`: Kain is 2, then 15); `ff4_ai.members` says who that is in the remaster, and
  each of a person's numbers fits them. When the one it names isn't there, only that act is left out: an FD..FC chain goes on (03/BB89).
- In the last fight nobody gets a command before the last helpers have come (03/A37B): `held` of the battle rules (`SnesHeld`).
- Show switches (F4/F5) count at the next map load, as on the SNES (`npc_switches_at_load`).
- The game loads a figure once, as whatever names it first: a thing's one picture (object type 5) or a person's movements. A room
  whose story layers have one as a thing while one of the mod's people wears it never opens (field state `ChangeMap`, a black
  screen, nothing in the log). `ff4_people.one_use` takes such layers out of the room's package.
- An NPC on a cell that the remaster's room doesn't have (a second copy of a corridor, a row above the walls) is there but `off`.
- `snesev people` in a test run compares the room with the package: who is there, where, with a picture ("faults 0"). `snesev loads`
  lists what a room that doesn't open is waiting for.

**Actors.** An action byte is a person (or the party, C0 on) and one of sixteen actions (`ff4_events.NPC_ACTIONS`, `PARTY_ACTIONS`).
`SnesActorPlan` gathers what an event does until it has to wait and keeps the ROM's frames (an NPC's action by its pace, a party's
step 16 frames, 8 after D7); `SnesActors` plays the plan through the SysCall `KIT:actors`. Poses are the remaster's animations by
name (`ACTORS["poses"]`). Who was talked to looks the way they did before once their event is over (`talk_turns_back`).

**Rooms and the view.** The remaster fades every room in by itself, so a room an event warps to stood there for half a second with everyone
in their usual places, the world with the party outside the castle, before the event's next command had played. With `rooms_open_black`
the room loads on a black picture (`EventGotoMap` with skipFade) and `SnesEventCurtain` decides when it is seen: turning, showing or
hiding somebody first is setting up, the first step, line, wait or tremor opens it. A screen the SNES keeps black (DA, a warp without
bit 0x20 of its last byte on a black screen) stays black until the event says so; a line or a fight in the dark opens it and says so in the
log. A new game starts black too (`PortStart`): the SNES has no map loaded before the first event shows one. The view goes with
the figure the event walks, not with the player hidden where the script began (`FollowFigure`), which made it jump after each walk. In a scene whose camera
goes back to the party, the party waits where the scene's picture begins (`Scenes.cut`), not at the map's arrival point,
and every scene ends on a black picture of its own, so the party's place isn't seen after it. `CheckPicture`
reports a view that jumps and a room seen too early as faults of the event (`fault:` in the log, `stuck` in a walk's record).

FF V's events say what they do to the light each time, so nothing is guessed there: a dialect row's `light` is `in` (C3, E0, a menu,
a shop, a fight, the map's title), `out` (C4, E3) or `keep` (E1: the new room comes up on the screen as it was). A room loaded in the
dark stays black until the event's own C3. After an E1 on a lit screen the first command that takes time shows the room;
`rooms_open_black` names the ones that take none (`{"set_up": ["tiles"]}`). E0 lights the room before the event goes on, as the
remaster's own map change does. A seed made before the rows had `light` plays as it did.

**Pictures.** The FD commands run code of the game's own: an airship's flight, a hole that opens, a town that burns. The remaster has
scripts for nearly all of them, on maps of their own, with its story in them. `ff4_cinematics.Scenes` makes cuts of these (`PICTURES`
says which): story flags, items, lines, songs and its party's figures are taken out, what a scene leaves on (a tremor, a sound that
goes round) is ended. The package's row for the command names them, and `PrKit/Events/SnesEventScenes.cs` plays them:

| Row key | What it says |
|---|---|
| `scenes` | `[{map, point, script, lands}]`, one after the other; no `map`: in the party's room; `lands`: the script leaves the party there; `{riding}` and `{y}` in a name: the vehicle, the party's row |
| `lit` | the last one ends with the picture on |
| `when`, `else` | the row holds while these story bits are so; else the other row |
| `bits` | story bits written after it |
| `ahead` | a warp that nobody sees before the next scene: its room is loaded when the event needs it |
| `skip` | a scene before shows this command too |
| `fight` | the command begins with this fight |
| `ride`, `left` | the party comes with this vehicle; to where it left that world |
| `view` | of a scene or of a warp with `ride`: 1 opens the map in the airships' view, so the party is in the air at once; without it the game shows the map's arrival point and the take-off first |

The party's room is loaded again when the next command needs it, with everyone where the event had them. Commands that play in the
party's room use effects of the remaster's that the port parks there out of sight (`Scenes.effects`). The ship's passages, which the
remaster has no script for, are made from the event's own steps (`passages`).

**Vehicles.** The remaster has a transportation for each state of an airship (with a hook, with a drill), the SNES one record.
`vehicle_rows` says from which story bit on it is which (`PrKit/Events/VehicleRows.cs`), and an event's ops name the first. Where an
FD command's code puts a vehicle is read from the ROM (`Scenes.vehicle_writes`); a chocobo waits where the party got down if the mod
changed the code that has it leave (`stays`, `PrKit/Ff4/Vehicles.cs`). The whale's button and the tunnels at Agart start scripts of
the port's that run the SNES's own events (`KIT:snesev_run`). The worlds' layers (the tunnels, the dwarves' tanks, the tower's glow,
the ship at Fabul, the Enterprise down below) are loaded by story flags the package answers with the SNES's switches.

Tests: `tests/test_ff4_people.py`, `test_ff4_cinematics.py`, `plugin/PrKit.Tests` (`PeopleChecks`, `ActorChecks`, `SceneChecks`); in the
offline audit `tools/audit/snes_ff4.py` compares what each event leaves (party, vehicles, people, picture) with the SNES.

## Maps (`tools/mod_maps.py`, 2026-12-09)

A `--rom X --name Y` port ends with the map step (`port.port_maps`, `profile.port_maps`; `--no-maps` skips it).
`python tools/mod_maps.py MOD.sfc [--json FILE] [--build OUT --name Mod] [--shots]` runs it alone. It does
three things:

1. **Find the tables.** `locate(mod, vanilla)` reads where the mod keeps its 14 map tables (properties,
   layouts, NPCs, event tiles, short and long exits, chest offsets and records, palettes, graphics sets,
   entrance events, tile properties, tilesets, battle packs) from the field code that reads them. Each
   table's long reads in vanilla (field bank C0 and the world map's EE) are looked up at the same place in
   the mod, as `snes_tables` does. Per-map lists have two kinds of reader: the first two reads of a routine
   take map m's and m+1's offsets, and the rest read the records. These are voted apart, because T-Edition
   moved only its NPC and event-tile records, not their offsets. A table reached through a pointer plus a
   base also takes its base from the immediates the code adds after the read. The number of map slots is
   the size of the offset lists whose records follow them. Result: a `snes_maps.Tables`, which now also
   carries entrance, tile property, tileset, graphics base and pack addresses.
2. **Diff against vanilla.** `diff()` classes each vanilla map as `same`, `records`, `cells` or `room`. A
   palette-only change is a `records` map, reported as a recolour, since the PR draws with its own art.
   Tiles that walk differently count as changed cells. A new layout, size or graphics set is a `room`.
3. **Build.** `ModBuilder` is the T-Edition builder made general. A new map copies the PR room(s) of the
   vanilla map whose layout it still has (at least half of BG1 the same: RotDS reuses layout numbers for
   rooms of its own). Otherwise it is converted by `snes_rooms`. A changed vanilla map's PR rooms (the
   `snes_maps` pairs, lookalikes left out) get the redrawn cells in place (`snes_rooms.patch_map`). Doors,
   arrivals and chests are as in T-Edition, with chest flags 300-1023 (the PR's own use 0-272). The report
   is `mods/<Mod>/mod_maps.json`, and its ids are kept from port to port.
4. **Levels.** A PR room can have up to three levels, each with its own walls and objects, and an object only answers
   a party on its own level. `tools/room_levels.py MOD_FOLDER VANILLA_FOLDER` walks every room from its arrivals and lists the
   objects a mod added on a level the party isn't on there (`--place` moves them). A port calls `room_levels.place`
   as the last step of its merge, after every tool that adds objects. In the untouched FF VI it reports 6 of 3,217 objects.
5. **World maps.** `tools/snes_world.py MOD.sfc` lists the cells of FF VI's two world maps a mod changed (new islands, moved
   mountains) and draws them with the remaster's tiles for the same SNES tile: picture, terrain and who may travel there.
   `mod_maps.Builder.build` runs it before the doors. A cell with a picture of the mod's own is reported and kept as it was.
   2026-12-26: T-Edition changes 47 cells, Brave New World 2 (84,32-33: its own pictures), Beyond Chaos none, Return of the
   Dark Sorcerer most of both maps.

`tools/ted_maps.py`'s Builder is now a subclass. T-Edition's rules stay there: its rooms that replace
vanilla rooms, the gallery, the Shrine, Falcon and Ultima fixes, other workstreams' doors, its location
names and its events. Its build (maps without events) was checked byte-identical before and after the
split (every file of `mods/TEditionMaps` and `data/ted_maps.json`).

Checked 2026-12-09:
- **T-Edition 3.0.7** against the Japanese ROM: `locate` finds, unaided, every address `ted_maps.TED` was
  given by hand (properties 4D/0000, layout pointers 41/0000, NPC records 4D/7CC0, event-tile records
  4B/0000, exit records 4B/9BFE, chests ED/8584 and 4B/4000, palettes 4B/6000, graphics 40/0B00), with
  505 maps in use.
- **Return of the Dark Sorcerer 2.13**: 512 slots. Properties are at DA/0000, NPCs at 50/0000, exits at
  50/9000 and 50/D000, and chests at 50/E000 and 50/E400. Its layouts are re-based by the code to 51/0000
  (`ADC #$0000` / `ADC #$51`). Event tiles grew in place at C4/0000. Of vanilla's 416 maps, 25 are the
  same, 123 changed only records or palettes, 252 have cells redrawn and 16 are new rooms on old slots,
  with 95 new maps (416-510). The build (2.5 minutes): 87 new maps as 88 PR maps (11 cloned, 76 converted; 8
  have no BG1 layout), 37 doors, 116 arrival points (80 at a default spot until events say where), 10
  chests, and 30,721 cells redrawn on 340 vanilla PR maps. 43 changed vanilla maps have no PR room. Chest
  and NPC lists that run into free space (all FF bytes) are skipped. In a headless graphics run, new maps
  644, 657 and 658 and patched vanilla map 38 load and draw.

`tests/test_mod_maps.py` covers the locator (vanilla, a made-up move, T-Edition, RotDS), the diff,
`patch_map` and a RotDS port's maps.

## Setup (done 2026-11-04)

- Game: `D:\SteamLibrary\steamapps\common\FINAL FANTASY VI PR`
- BepInEx 6.0.0-pre.2 (IL2CPP x64) + Magicite 2.2.0 installed; added files are
  listed in `pr-install-files.txt` (delete them to uninstall).
- Magicite mods go in `FINAL FANTASY VI_Data/StreamingAssets/Magicite/<mod>/`.
- `pr/.venv` — Python 3.12 venv with UnityPy (`.venv/Scripts/python`).
- `tools/extract.py` — dumps every text asset from the game's bundles into
  `vanilla/<group>/<container path>` with `keys/Export.json` (Magicite layout).
  8,173 assets, 141 MB, audio skipped unless `--audio`.

## Sources of truth

- BNW ROM: `build/brave-new-world/Brave New World 3.0 FRC.sfc` vs vanilla
  `rom/vanilla/Final Fantasy III (USA).sfc` (US v1.0).
- BNW source: `mods/brave-new-world/source` (git clone of Gens81/brave-new-world,
  `asm/banks/*.asm` = every code change, commented).
- BNW manual: `mods/brave-new-world/3.0-final-rc/.../Printme 3.0.pdf`,
  `full_changelog.txt` (3.0 delta only).
- SNES table layouts: Worlds Collide's `mods/worlds-collide/data/*.py`.

## PR data model (vanilla/master/.../Master/*.csv, 96 tables)

| SNES table | PR table(s) |
|---|---|
| Character init + level growth | `character_status`, `growth_curve`, `exp_table` |
| Items (one 256 list) | `item` (consumables), `weapon`, `armor` (armor/shield/helm/relic), `content` (names/icons for everything) |
| Spells / skills | `ability`, `ability_group`, `command`, `condition_group`, `attribute_group` |
| Espers + spell learning | `learning`, `ability` (summons), `content` |
| Equip permissions | `job_group` (character combos) via `equip_job_group_id` |
| Enemies | `monster`, `monster_asset`, `monster_flag_group` |
| Enemy AI | `monster_ai/.../MonsterAI/sc_ai_*.json` (72 mnemonics: StartTable/Act/CounterAct/Is*...) |
| Formations / packs | `monster_party`, `monster_set`, `encount_*` |
| Shops | `product`, `product_group` |
| Chests | `treasure_box` + map entity JSON |
| Text | `message/.../Message/system_en.txt` (names, descriptions), `story_mes_en.txt` (dialogue); TSV `KEY\tvalue` |

Stat names in PR: strength=Vigor, agility=Speed, vitality=Stamina(BNW "Spirit"), magic=Magic.

Magicite partial CSVs: header row + only the edited rows (full rows).
Partial TXT: only edited lines.

## Verified mappings (tools/idmap.py, checked against PR vanilla)

- Characters: PR `character_status` id = SNES id + 1 (stats identical).
- Items: weapons 0-89 → `weapon` +2; shields/helms 90-131 → `armor` −85; body
  armor 132-162 → `armor` −84 (PR armor 47 unused); relics 176-230 → `armor` −97;
  tools 163-170 → `item` 30-37; skeans 171-175 → `item` 25-29; consumables
  232-254 → `item` 1-23 (GBA names: Tonic→Potion…); Rename Card 231 → `item` 24.
  254/255 match on stats; stat boosts match 100%.
- Consumables: `port_items` copies only the price. The PR heals by the row's `standard_value`
  (= the SNES power for vanilla's Tonic, Potion, Tincture, Ether, Dried Meat) through function 1
  (value1 1, value2 2 = HP / 3 = MP). `port_item_effects` (run last, so the groups it adds take the
  highest ids) handles a mod's fixed-amount heals (SNES byte 19 0x08 HP / 0x10 MP, without 0x80
  fraction or 0x20 lift; byte 0 bit 5 = battle, bit 6 = menu). If only the power changed, the
  mod's power goes in (BNW's Dried Meat 150 → 100). If the slot held another item, the row is
  rebuilt from the vanilla heal that works the same way, plus the statuses the mod's item adds in
  battle (BNW's Red Bull on Echo Screen's row: 200 HP + Float; Slim Jim on Smoke Bomb's:
  100 HP + Regen + Haste, battle only). T-Edition's Potion, Hi-Potion, Ether and Hi-Ether get its
  powers this way too (90, 255, 100 MP, 250 MP). Fractional heals stay with the mod's plugin
  (BnwPlugin ItemHealRules). Revives and status cures keep the rules they already have, except the
  slots a profile lists in `item_status_cures` (`port_item_cures`): each gets one condition group
  with every status its SNES item lifts. If the item also heals (BNW's Snake Oil on Gold Needle's
  row: 4/16 of max HP), the heal is the row's first function, because the remaster never heals after
  a cure in battle; a fraction gets a stand-in amount, and the plugin sets the real one.
- Enemies: `monster` id = SNES id + 1 (372/384 identical; rest are dummies).
  Bat.Pwr→`attack`, magic→`ability_attack`. Steal: slot1 = common, slot2 = rare.
  Drops: common only → rate 87, rare only → 12, both → 100 (d1 common, d2 rare).
- Equip permissions: SNES char bit b → PR job b+1, plus jobs 15-18 (guests) for any
  wearable item and job 19 when Terra (job 1) can equip.
- Spells: `idmap.spell()`: black/gray +40, white −14, espers by table, Bushido/Blitz
  +39, dance moves +71, Magitek +87, Lores +1, enemy skills +137, desperation −12.
  241/251 match on MP+power (rest are PR tweaks/removed duplicates).
- Ability fields (learned by tools/learn.py): mp→use_value, power→standard_value,
  accuracy→accuracy_rate, elements→attribute_id/attribute_group_id,
  targets→renge_id/battle_renge_id (range 9, the whole field, only on a template that is range 9 itself:
  another function given 9 hits the wrong side, so port_spells makes it 4, all of one side; BNW's Exploder
  blew up the Bomb's own Conjurers, 2026-11-28). Status effects live in
  `battle_function_group_id` → `function_group` (function 9 = add status, value1 =
  condition id; function 3 = damage).
- How a monster's special attack looks when it hits is a number a monster (vanilla: CF/37C0) and 8 bytes a number
  (EC/E6E8). A mod that changed them sets `special_looks = {}` in its profile (tables where vanilla has them), or
  registers `special_looks=port_special_looks.Specials(rom, monsters, records)` on an image of its own, and
  `special_looks_file` for new colors: each special takes the game's effect with its animation, in its palette's colors.
  A monster that kept its special but hits with another look gets a copy of the row that differs in the effect alone.
- A mod that rewrote the special effect routines (record byte 9) names them in its profile's `effect_routines`,
  and every ability row is built from what the record does under them (`tools/snes_spell_effects.py`; what no
  function does goes to the plugin, hooks.md "FF6 spell effects"). Without it the vanilla meanings are taken
  piece by piece from the templates.
- Learning (`learning.csv`): type 1 = level-up (job = character), type 2 = esper
  spells (value1 = esper content id 61+n, value2 = rate), type 3 = Mog dances,
  type 4 = equipment-taught spells (value1 = equipment content id).
- Growth: `growth_curve` group 1, `hp_value1`/`mp_value1` per level; SNES HP table at
  0x26F4A0 matches PR exactly; PR rebalanced MP (BNW overrides it anyway).

## Spell port design (tools/port_spells.py)

Slot-based: PR ability `idmap.spell(i)` becomes BNW spell i (all BNW references
use slot numbers). Each slot borrows presentation (animation, school, icon, menu
SE, base effect functions) from a *template*: the vanilla spell with BNW's name
(or `ALIASES`), read from an untouched copy of vanilla. Numbers come from BNW via
learned value tables; statuses are rebuilt as function 9 (one status), 10 (status
group) or 12 (removal group, flags3 & 0x04) only when BNW's statuses differ.
Text: names from BNW's relocated tables (Bushido at 0x0F3C40), descriptions
decoded from the BNW ROM's own pointer tables (`tools/bnw_text.py`; the repo asm
is slightly ahead of the 3.0 build, so data always comes from the ROM).
Keys shared with items (`MSG_ITEM_*`, e.g. scrolls) are left to the item pass.

`mods/BraveNewWorld/bnw_data.json`: per-esper SP costs, EL bonus (text + id),
equip bonus text and which characters may equip it, for the plugin.

## Resistances (tools/port_resist.py, tools/groups.py)

Elements: SNES bit → PR attribute [1 fire,2 ice,3 bolt,6 poison/dark,8 wind,7 holy,
4 earth,5 water]; type 4 absorb, 3 null, 2 half, 1 weak (enemies bytes 23-25;
armor half 15, absorb 22, null 23, weak 24; weapon element byte 15). Status
protection bytes 6-7, auto-status byte 8, enemy immunity bytes 20-22, enemy
initial statuses bytes 27-29 (byte 30 = flags). Groups are only rebuilt where BNW
differs from vanilla. Element map rebuilds all 373 vanilla enemies exactly.

## Encounters (tools/port_encounters.py)

PR re-zoned the world maps: areas 164-188 (WoB) / 264-297 (WoR) each use one
`monster_set` (401-425 / 451-484) equal to one SNES pack; dungeons use
`map.monster_set_id`; sets are 4 parties at 80/80/80/16 (up to 16: below). Sets are matched to
vanilla packs by enemy line-ups (184/188). For each set: SNES places that used
that pack (world zone/terrain slots 0x0F5400/0x0F5500, dungeon maps 0x0F5600
with random battles on: map props 0x2D8F00 byte 5 bit 7) → the mod's pack at each
of them. When they all have the same pack, the set is refilled with it, with new parties
2000+formation (vanilla parties untouched so event battles keep theirs). When they differ,
each place whose pack the set doesn't hold gets a set of its own (`make_place_sets`, sets
3001 up). World maps key it by (world, SNES zone, the cell's PR set), other maps by
(PR map, set). `pr_map_places` pairs a PR map with its SNES maps by map name, using the
surest pairing in `snes_pr_maps.json`. The rules carry them as `place_sets`, and the kit's
`SnesEncounters` fights the place's own set in the drawn slot (`EncountTable.GetEncountData`).
The game asks that twice, on the step (to preload) and again where the battle starts, so a test
compares the party the battle's AI starts with, not the one the step's log line names. The shared
set then holds the pack most of its places use, which matters only to a game without the kit's hook.
Before 2026-12-10 that majority was all
every place got: BNW's Stray Cat packs, at 2 of the 6 places of vanilla's pack 5, lost a
2-2 tie and were fought nowhere. Then, 54 of BNW's 394 places and 306 of RotDS's 619
fought another pack. Twin packs: vanilla has identical packs at different places (the same
monsters), so a set's line-ups can't tell which one it holds. `resolve_twins` asks the set's own
places: a PR map's SNES maps by name, a world cell's zone and terrain group. A set using several
twins keeps them all (`SetPacks.twins`). Where a twin group has as many sets as twins, a set
with no evidence of its own takes the twin left: the PR's Umaro's Cave sets 225/226 are packs
167/168, so PR map 496 (Umaro's den) is SNES map 283. Before 2026-12-10 such sets were never
refilled: 9 of BNW's kept vanilla's monsters (about 3,600 world cells in BNW and RotDS each).
Rooms with battles only in the mod (`gained_maps`): a PR map with no set whose surest SNES
maps all have battles only in the mod, with one pack, gets a set of that pack and its
`map.csv` row overridden (`monster_set_id`, and `subtract_steps` from the map whose look it takes:
a map of its asset, else of its area). `port.py` writes the rows with `snes_rooms.add_rows`. BNW: 6
SNES maps, 9 PR maps. Layouts: copied from a vanilla party with the
same line-up, else nearest free cell of the 3×3 grid (cells 1-3 front, 4-6
middle, 7-9 back; top/middle/bottom). Packs that are all empty formations are
left alone, and places the mod gives such a pack (BNW's pack 0: its unused maps and terrains
with no battles) aren't counted (2026-11-20: 15 sets had kept vanilla's monsters). A random battle's
party odds are the mod's (C0/C258, C0/C3F1 thresholds; BNW 80/80/48/48) as the sets' weights.
Sixteen battles (2026-12-27, `pack_draws`): a pack entry with bit 15 stands for its formation or one of the next three,
each as likely (C2/310F takes the bit off and adds a random 0-3). Vanilla marks one pack (112; the PR's set 290 holds its
sixteen battles) and a mod can mark any (BNW 9, a randomizer nearly all), so a set gets up to 16 parties, their weights in
the mod's odds times 4 (times 12 where a next formation has no monster and can't come). `SnesEncounters` draws against the
weights' sum. Until then such a place fought only the four formations named. A group an event names
can carry the mark too (`event_groups`: {the party a scene starts: the parties it may be}); a mod whose groups do calls
`SnesEncounters.PatchEventGroups`, which draws as the script starts the battle.
Rates (tools/port_encounter_rates.py -> the mod's data -> the kit's PrKit/Ff6/SnesEncounters.cs, the SNES
danger counter on the PR's steps): the rate tables C0/C29F and C0/C2BF, the battle roll (C0/C48C; BNW
4 + random x 233 / 256), world codes per zone (CF/5800, CF/5840) and the cell's terrain group from its
PR ground (foot_information type -> SNES group, learned from vanilla's packs: WoB 2,3,4,7,19 grass, 9
forest, 15 desert; WoR 19,26,28 group 0, 30 forest, 29 desert, 5,6,8,20,25 group 3), other maps per PR
monster set (the codes of the SNES maps of its vanilla pack; BNW's 3 maps without random battles are
NoBattles). Not mappable without SNES map <-> PR map: SNES map 53 (BNW very high) and Fanatics' Tower's
roof (BNW off) share PR sets with other floors; 6 maps BNW gave random battles have no PR set.

## Equipment effects, procs, Rages (tools/port_effects.py, port_procs.py)

Command swaps that follow a story flag (2026-12-11, `EffectPorter.flag_commands`, plugin `PrKit.Ff6.FlagCommands`).
The SNES menu reads a character's relic effects for its command swaps at C3/6176 (`LDA $11D6`, item byte 10); a
mod may JSR from there to code that forces an effect bit while an event bit is set (BNW: bit 0E4, set for the
escape from the Floating Continent, makes everyone's Runic Shock; cleared at the World of Ruin's start).
`flag_relics` reads that code (`LDA $1Exx; BIT #m; BEQ +5; LDA #r; TSB $11D6` ..., anything else is reported),
`relic_funcs` translates the effect bit as for items (wear function 61, command value1 -> value2), and the event
bit gets its PR flag from `event_translate.story_flag` (vanilla's tie, else the mod's FlagAlloc file). The plugin
calls the game's own `EquipmentAbilityData.ChangeCommand` while the flag is set (after `UpdateEquipParameter` and
on the field), and swaps back once it's clear unless gear or the character's own commands give the swap. The
bits a mod's inserted event subroutine adds to a vanilla scene: `event_translate.added_bits` (BNW's scene
additions use it: port_bnw_rewards' "bits").

Source of truth for the bits: a research pass over BNW's asm (bnw 3.0/asm overrides
asm/banks where they differ; e.g. RandomCast is item.asm:310). Item bytes 5/9/10/11/12/13
-> battle RAM $11DF/$11D5-$11D9, $3C58/$3C59 = bytes 12/13, $3CBC = byte 27.

Relics/armor: `wear_function_group_id` functions 60 HP/MP % (value1 1 HP, 2 MP), 61
command change (from, to), 62 add equip ability (HP+25/50/12.5% = 286/288/245, MP =
287/289/244, Gauntlet 251, Genji 252, Offering 253, MBlock +10..+50 on weapons 256-259),
67 MBlock, 75 MP cost; learned per SNES bit from vanilla (`G.learn_bits`). Cover,
counter, always-hit and SOS live in **`wear_condition_group_id`** instead (conditions
29/48/49/46/47; `CONDITION_BITS`, checked against vanilla armor), built as multi-row
condition groups for BNW's combinations (Leo's Crest = cover + counter + always-hit).
BNW puts relic bits on **weapons** too (HP%, counter, cover, two-hand, dual wield,
Offering, proc rate): applied there as well. BNW-only bit meanings come from the profile
(`relic_bit_funcs`: 10.4 Leo's Crest = Runic -> Shock, 61(16,28)).

Weapons (rebuilt from vanilla's own data: 90/90 weapons for functions, species, evade;
89/90 for program and on-hit condition): byte 26 = MBlock (high nibble, function 62
256-259) + evade/10 (`evasion_rate`); byte 27 high nibble = special effect (low nibble is
only the parry graphic): 1 steal THIEFS_KNIFE, 3 X-Kill ASSASIN_WEAPON + condition group
100, 4 x2 vs humans (`effective_species` 2), 5 drain fg 13, 6 MP drain 77+13, 8 HAWK_EYE,
9 DICE, B Tempest (change_ability_by_weapon), D SWORD_THAT_CUTS_IRON (1/3/4/8/D also
function 23). 2 Atma, 7 MP crit, A Valiant, C heal, E Ogre Nix are id lists in code.
BNW's meanings (`profiles.BraveNewWorld.weapon_specials`): 3 = x2 humans + 50% Net, 5 =
x2 humans + ignore Defense, 6 = 50% Net, B = Windslash, E = 50% Aero replacing the swing,
F = undead slayer (plugin todo). Conditions no SNES bit explains stay only where the mod kept
the same weapon, but for the PR's own parry (`GEAR_PARRY`, condition 64 `EquipmentEvasion`, on
Guardian/SwordBreaker/Falchion/Murasame), which no port keeps: it cancels 25% of the physical
attacks that already hit, an ally's Healing Shiv too. The SNES has no such roll. A weapon's
Evade counts in the hit roll (C2/220D), and byte 27's low nibble only picks the picture of a
miss (C2/23BF). Worlds Collide, Beyond Chaos, T-Edition and BNW don't add one (read 2026-12-26).

Weapon spell procs (`tools/port_procs.py`): the spell is data after all, in the
`battleextradata` group (`battle_extra_data.json`): `add_ability_weapon`
{weapon_id, ability_id, ability_per} (vanilla 18 entries, 25%); `process_prog =
ADD_MAGIC` only marks the weapon. ability_id is a *proc copy* of the spell (vanilla
263-276: the spell's row with type 629, invalid_reflection 1, ability_wait 0,
content_flag 0, nameless content row). SNES byte 18 bit 6 = cast randomly, bits 0-5 =
spell; vanilla data and ROM agree on all 18. BNW: 25 proc weapons (12 new, 7 other
spell, 5 removed), 11 new proc copies (ids 5918+), the 13 vanilla copies carry BNW's
changes to their spell. The file is written whole (Magicite merges JSON by top-level
key, `MergeJsonDictsInPath`). The plugin (`WeaponProcs.cs`) sets every entry's
ability_per to the acting character's chance before each action is built
(`FunctionProvider.CreateActFunction` prefix; BNW: 1 in 4, 1 in 2 with "High Proc
Rate"). Odds (bnw 3.0 item.asm RandomCast, `profiles.proc_odds`): 1 in 4; "Use Brush
Odds" (byte 11 bit 2: Soul Sabre, brushes) 1 in 2; "High Proc Rate" (byte 12 bit 7, on
5 relics and 6 weapons) 1 in 2, or 3 in 4 with brush odds. Weapons' own odds are data
(ability_per); the relic part is the plugin (bnw_data.json procs.weapons rate/high_rate).
Special-effect procs (`special_procs`): 50% Net on Kusarigama and both Kagenui;
change_ability_by_weapon Kazekiri -> Windslash 25%, Mutsunokami/Windbreaker -> Aero 50%.
Relm's brushes need no retargeting: their attack heals/targets allies (NormalAttackHeal
list), so their Safe/Shell/Reflect/Haste procs land on the ally. A mod that clears "cast
randomly" on most vanilla proc weapons but keeps their spells (Beyond Chaos) has its own
proc rules: vanilla procs and rods are kept for it.

Items the PR keys effects on in code (`HardItems.cs`, bnw_data.json hard_items): static
members such as SpcialFlagData.EncountDownItemId/NonEncountItemId/HealingItemId,
CalcExecuteCorrection.Physical/MagicCorrectionAccessoryIds (dict of arrays),
UseMpCriticalWeaponIds, NormalAttackHeal, IgnoreDefenseItemIds, bloodSwordId,
BattleActExectionSerial.UseBrokenWeaponIds, SerialBattleUtility.ArmorIdHornOfDragon,
ParameterProvider.RingsOfTheDeadId, PassiveContentProvider.ContentId* — all static,
settable. BNW reused those slots (Moogle Charm would block encounters, Daryl's Soul double
EXP, Black Belt halve encounters), so each list is rewritten to BNW's items, but only if it
holds exactly the expected vanilla items (as item ids or content ids, whichever it uses);
re-checked every 300 frames until settled (a late static constructor would undo it).
x2 EXP/gil: PassiveContentProvider.GetExp/GetGil postfix returns the base value (BNW has
neither). DashItemId is left alone (BNW: everyone dashes; turning it off might stop dashing).

**Two IL2CPP traps (both shipped once, both fixed):**
- v0.11.0 crashed the game (AccessViolation, uncatchable) writing
  `SpcialFlagData.EncountDownItemId`: it is a C# *constant* (literal field, no storage);
  Il2CppInterop still exposes a settable static property. Before any static write the
  plugin now reads the field's flags (`HardItems.WriteProblem`:
  `NativeFieldInfoPtr_<name>` -> `IL2CPP.il2cpp_field_get_flags`, FIELD_ATTRIBUTE_LITERAL
  0x40) and never writes constants. Constants found: SpcialFlagData.EncountDownItemId /
  NonEncountItemId / HealingItemId, Tamanosuzu.HealingItemId,
  SerialBattleUtility.ArmorIdHornOfDragon, PassiveContentProvider.ContentIdGaleHairpin /
  ContentIdAlarmPiercing, BattlePassiveConstants.BlackBeltCounterPercentage (75).
  Real static fields (rewritten fine): CalcExecuteCorrection lists, bloodSwordId,
  BattleActExectionSerial.UseBrokenWeaponIds.
- v0.11.2 patched SpcialFlagData.IsEncount/GetEncountValue/IsMoveHealing, which take the
  party as `ref List<OwnedCharacterData>`: Il2CppInterop's Harmony support emits invalid
  IL for a by-reference *object* parameter (InvalidProgramException on every call: ~200
  per minute of walking, encounter checks failing). Don't patch such methods. Hooks with
  `ref int` parameters (IsUseMpCriticalOccurrence, GetAccessoryMagicCorrectionValue) have
  not thrown. Still todo: the encounter relics (Moogle Charm slot still blocks
  encounters, Charm Bangle slot halves them) — candidate hook points are the lambdas
  `SpcialFlagData.__c._IsEncount_b__20_0` / `_GetEncountValue_b__22_0`
  (KeyValuePair<EquipSlotType, OwnedItemData> by value), untested. Walking regen is
  cancelled at `Last.Map.Tamanosuzu.CheckUseItem` (no by-ref parameter). Dragon Horn is
  redone in `CanContiniusJumpAttack` on BNW's items (Dragon Helm).
- Physical correction dictionary (`CalcExecuteCorrection.PhysicalCorrectionAccessoryIds`,
  key = PhysicalType): 0 PilgrimsPassport = Offering [armor 114], 1 GenchisBasho = Genji
  Glove [112], 2 BasketsOfGiants = Atlas Armlet/Hero Ring (rewritten to BNW's +25%
  relics), 3 Gauntlet [111]. 0/1/3 key on vanilla relic slots that are dead in BNW, whose
  abilities BNW put on weapons (62(253/252/251)): so Offering weapons/Daryl's Soul likely
  get 4 hits without the damage cut and two-hand/dual wield get no correction. Todo:
  postfix GetAccessoryPhysicalCorrectionValue for 0/1/3 by the wearer's equipment
  abilities, with BNW's values (Offering 2 hits at -25%, dual wield -25%, two-hand x1.5)
  once the value format (multiplier vs fraction) is seen in a log.
  EquipmentAbilityData.TwoHandedMagnification is 2, not 175: it doubles the attack (2026-11-06:
  the grip, below; RelicRules applies BNW's x1.5).
Same porter, weapon usage bits (checked equal on every vanilla weapon): byte 0 bit 4
"throwable" = `throw_flag` (BNW makes Throw a property of a chosen few weapons: the
manual's "Throwable" tag; ~50 weapons lose it) and byte 18 bit 7 "break it from the
Item menu to cast" = `destroy_rate` 100 (BNW: only the Fire/Ice/Thunder Rods;
Windbreaker, Doomstick, Quartrstaff are plain staves).
Rages: SNES 0x0F4600 (2 attacks per monster) → the monster's
`rage_ability_random_group_id` rows (BNW odds 67/33).

## Formations, shops, chests

2026-11-06 (BNW re-port): chests 159 PR chests in 93 map files, 5 of the PR's scripted chests
filled (the game's own Tag / SetGilTag + "Obtained" line + GetItem, as vanilla's pick-ups),
6 boxes with BNW's monsters on their box's background. Shops: 82 matched + 10 PR copies;
SNES shop 86 is new in BNW (vanilla's is unused): a merchant NPC BNW added in Cyan's dream of Doma
Castle (SNES map 126, NPC 16). The PR opens each shop with its own SysCall ("ショップを開く:<town>...",
one game method per shop with its group id), so a new shop needs a new NPC and a plugin call.

2026-11-07: the rest. The merchant (tools/port_merchants.py, profile added_merchants; BnwPlugin
ShopCalls.cs): an NPC copied from South Figaro WoR's shopkeeper, placed by the profile (behind a
counter: its cells get the PR's RelayInteraction objects, "counter"; until 2026-12-26 he stood in the
World of Ruin's castle, on the open side of it), script 9901 = the shopkeeper's script with SysCall
"BNW:shop <group>", which the plugin answers with the game's Current.OpenShopCommon(group,
isFirstClock). Every new script must be in its map's entry of the map group's package.json
(pr_script.list_in_map): a map loads only the scripts listed there (MapModel.GetScript), and
the field looks scripts up there by name. The six chest changes left were four SNES places with
no vanilla chest and two item chests made boxes. By event bit: map 44's Moogle Charm moved two
tiles up (inside the PR room's wall; the PR's chest keeps its spot, same contents); map 72's
1000 gil is the third SNES copy of a chest already ported (bit 97: maps 68/69/72); map 414's is a
copy of map 296's (bit 235; no exit or event leads to map 414, and its copy holds BNW's blank
item 208); map 408's box moved from its twin map 406 (bit 205). port_chests.moved_chests: a
mod's chest at a new spot whose bit is exactly one vanilla chest's that the mod dropped is that
chest. The two boxes (South Figaro's Earring in both PR copies, Mt. Zozo's Red Cap) get box
scripts of their own (port_chests.new_box: the PR's box script sc_e_0641 opening the chest's
entity, its after-battle script with only the fade-in; script ids 9801-9803; listed in their
maps' package.json), fighting on the map's random-encounter background (map.csv
monster_set_id's first party). Box battles: a box took idmap.party(formation), vanilla's party
for that formation number, but BNW renumbers and edits formations (its 351 is vanilla's 465,
Katanasoul; its 256 is a Dinosaur where vanilla's is four other monsters), so
port_chests.seed_party now uses a vanilla party with BNW's line-up, else a new one from the
encounter porter (party_for). WC seeds don't edit formations: unchanged. Headless (FormulaProbe
"shopcheck=<map>:<point>:<script>" and "boxcheck=..."): the shop opens, both box kinds start
their battle with BNW's monsters.

The Veldt (tools/port_veldt.py): the PR's table is the misc asset's beast_field_encount_table,
group N = SNES formation block N - 1, one entry per formation (flag_index, monster_party_id,
encount_target_party_id + encount_target_other_ids: the parties whose battle opens it). The SNES
offers any met formation its flags allow ($F5900 + 4f, byte 3 bit 1: not on the Veldt); BNW
allows 74. The mod ships its copy with a keys file (misc/keys/mod_misc.json), as battleextradata.

Chests, 2026-11-05 (later): matching rewritten (`port_chests.match_flags`). The old content-only
match let one place's chests take another's when they share common items (SNES map 226's
Running Shoes landed on map 378's chest in PR map 20241, so BNW's item for one place went into
another's chest) and filled only one copy of places the PR keeps twice (Figaro Castle
20051/20371, South Figaro 20071/20361...; the copies share the chest's flag_id). Now: per SNES
map and PR map file, the offset under which the most of its chests sit on same-contents PR
chests; every chest of the map (empty and monster-in-a-box too) takes the flag at its spot
(every matched content chest lands on vanilla-equal PR contents); the content match stays as a
fallback inside groups the layout tied to that map; where the PR merged a place's two SNES maps
into one set of chests, the chest the mod changed wins. Writes go to every entity of the flag;
a vanilla monster-in-a-box that BNW made a plain chest loses its battle script (Zephyr Cape,
Umaro's Bone Club, a Dried Meat). BNW: 121 of its 129 item/gil chest changes placed (was 118,
some at the wrong spot), 135 PR chests written (was 118); left: 5 with no PR chest near
(Psycho Belt, Phoenix Down, Green Beret, 1000 gil, Wing Edge) and 3 on chests the PR shares
with another changed chest.

- AP: SNES magic-point table 0x1FB400 (512) → `monster_party.get_value` (PR id = formation + 1).
- Formations: SNES 0x0F6200 × 15 bytes (mold, slot mask, ids, positions, id msb);
  455/576 match PR party f+1 by enemy set. BNW reshuffled 559 of 576 formations.
- Shops: SNES 0x047AC0 × 9; PR `product` rows grouped by `group_id`; matched by
  stock overlap (82 exact). Extra rows are parked in group 9999.
- Chests: SNES ptrs 0x2D82F4 → data 0x2D8634 (5 bytes: x, y, bit, type|bit9,
  contents; type by priority item 0x40 > gold 0x80 > monster 0x20 > empty 0x08).
  PR chests are `entity_default.json` objects (action_id 6, content_id = content.csv
  id, 1 = Gil with content_num). PR flag_ids are renumbered, so chests are matched
  per map by contents (`tools/port_chests.py`, 222/233), then by position (16 px tiles,
  per-map offset from the paired chests). The 13 BNW chests left have no PR entity of their
  own: two SNES chests share one spot where the PR has one entity (e.g. bits 116/257 on map
  378, World of Balance/Ruin versions), or vanilla's chest was empty/monster and the PR has
  none there. Adding chests needs new entities and save flags: not done (known limit). Modified map files are
  written whole, keyed from `vanilla/assetspath/.../AssetsPath.json`
  (map keys look like `Map_20011_1/entity_default`).
- Enemy slots: BNW renamed/re-statted 288 enemy slots mostly in place (same sprite).

### BNW's changed scenes beyond its text (event audit, 2026-11-20, `tools/event_diff.py`)

`tools/event_diff.py <mod.sfc> --ranges 230000-260000` (kit; on `tools/snes_events.py`): both ROMs'
field scripts decoded from every map's entrance, event tiles and NPCs, each script and each subroutine
compared once (calls not inlined, callees paired through their callers; addresses as labels; once with
and once without dialogue numbers). BNW's added event code is in bank ED (event addresses 0x23xxxx)
and in freespace in CA-CC; 17 spots still stop the decoder (opcodes 66/BD/C1 and calls into code it
doesn't reach yet). Against vanilla: 195 script units changed, 39 entries new, 36 removed, 15 text-only.
By kind (rows = script units or entries; a place listed once per unit):

| Kind | Rows | Where | Status |
|---|---:|---|---|
| Dialogue only | 15 | Narshe, Nikeah, Owzer's, Esper Cave, Kefka's Tower... | ported (DialogText) |
| Event battles (formations; 4 also flip a battle flag: Phantom Train, Zozo, Cultists' Tower, map 119) | 6 | Narshe, Doma, Phantom Train, Zozo, Cultists' Tower | formations ported (port_events); the battle flags not checked |
| Julian's Schematics (SNES 55), Kaiser after the 8 dragons (304, the tally), the Sealed Gate's Kefka fight + lines | 4+ | Figaro, Kefka's Tower, Sealed Gate | ported (Julian earlier; Kaiser and the Sealed Gate by bnw-enemy-ai, tools/port_boss_events.py) |
| The new merchant in Cyan's dream of Doma | 1 | Doma Castle (dream) 126 | ported (port_merchants) |
| New save points | 22 (11 places) | Figaro Castle 63, Zozo 225, Zone Eater 276, Yeti's Cave 281, Burning Home 351, Cave on the Veldt 353, Cave to the Sealed Gate 384, Cultists' Tower 369, Ancient Castle 408, Kefka's Tower 337, map 414 | ported 9 (bnw-enemy-ai, tools/port_bnw_mechanics.py: the PR's SavePoint + sparkle pair on the room that draws the cell walkable); Figaro 63's room isn't among the PR maps snes_maps pairs with it, map 414 has no PR room |
| Event rewards changed (items, espers, gil the scripts give) | 18 | Returners' Hideout (Banon's gifts), Narshe Mines, Figaro Castle 58, South Figaro 15, Mobliz (Phunbaba's magicite), Owzer's hidden items (4), Darill's Tomb, Floating Continent, Cave to the Sealed Gate ("ninja stuff"), Cultists' Tower 368, Ancient Castle (Odin/Raiden), Fenrir (398) | ported (bnw-enemy-ai, tools/port_bnw_rewards.py: 15 PR scripts' GetItem/RemoveItem changed, 11 given BNW's new gifts: 5 Dried Meat after Tritoch's flash, Daryl's Soul, Dadaluma's Hell Claw when fed Dried Meat (his battle bit on a PR flag), the Imperial and Celes optimized on the Floating Continent, the party restored before its escape fight, the Veldt cave's Kagenui swap; Odin's statue gives none, the Queen's gives Odin and takes nothing); the blacksmith is bnw-text-ui's, Leo's Crest bnw-scenes' |
| The auction house gone; its espers sold by "Bob" (gil_remove + esper_add) | 18 removed + 3 added | Jidoor 200 (the auction's NPCs), Dragon's Neck Cabin 186, Coliseum 413, Cultists' Tower 362 | ported (port_bnw_mechanics): BNW's Jidoor has no exit into the auction house (map 198), so the PR's two town maps lose that door; Bob sells Golem and Zoneseek in the Dragon's Neck Cabin (a new script on its old man) and the Coliseum, Alexandr in the Cultists' Tower, BNW's prices and conditions (plugin SysCall "BNW:pay", flags ScenarioFlag4 0-2) |
| Join levels (vanilla's 32 `char_level_avg` 77s: BNW turned 13 World of Ruin recruitments into its command 66, level = max(own, 21; Edgar 19, Sabin/Celes 18, Setzer 20; c0.asm Level18/RejoinLvl), removed 15 World of Balance rejoins' (Terra and the IMTRF four, Thamasa after Leo x7, Mog, Locke and Terra after the banquet), kept Shadow's 3 and Setzer's 1; first-join offsets (ED/7CB5) all 0 but Gogo -3 / Umaro +5; the audit's 10 rows were the decoded ones) | 10 | Mt. Zozo (Cyan), Tzen (Sabin), Cultists' Tower (Strago x4), Terra after the IMTRF, the banquet 250/251 (Locke, Terra) + the undecoded rest | ported (bnw-engine): `BnwPlugin/JoinLevels.cs` takes over the PR's `CorrectLevel` (the rule: `Rules/JoinRules.cs`, Rules.Tests); harness `joinlv` checks it through the game's JoinCharacter (run pending) |
| Leavers unequipped (char_unequip added) | 4 | Baren Falls, Narshe 20/30, map 391 | ported: all are Shadow leaving (Baren Falls 156/391, Narshe 20); the PR's own leave (sc_e_0216, sc_e_0286/_1) is followed by the plugin's "BNW:unequip 4" (the game's OwnedCharacterClient.RemoveAllEquip, as its party-wide SysCalls do: decompiled tools/decomp/unequip); Narshe 30's 24 unequips are the "Unequip anyone?" NPC (not needed: the PR's Equip menu has Remove All) |
| Scenes added or extended | 11 | Narshe 24 (the blacksmith: forge Apocalypse or Illumina), Imperial Palace 250 (the banquet, x2), Falcon 17 (before Kefka's Tower), Kohlingen 191 (Shadow's fee and a full party), Thamasa 340/344 (Leo's grave, the traveller), South Figaro 81 | ported (2026-11-20; "The added scenes, ported" below): the blacksmith and the fee (bnw-text-ui), Kefka's Tower's barrier, Leo's Crest, the traveller, Shadow's full-party hire, South Figaro's wall (bnw-scenes, `tools/port_bnw_added_scenes.py`); the banquet needs nothing (the PR already asks) |
| Cyan's dream ("Cyan's Uneventful Dream", PowerPanda): no party split, rescue pieces of Cyan's psyche | ~33 (map 317) | Dreamscape | ported (bnw-dream, tools/port_bnw_dream.py: "Cyan's dream as BNW's" below) |
| Scenes cut or shortened (lines and moves removed) | 19 | Imperial Camp 117 (x2), South Figaro Cave 150, Figaro Castle 64, Owzer's Mansion 208, Ebot's Rock 405, South Figaro 78 (the cider thief), Cabin 115, map 7, map 340, Jidoor 198 (3 NPCs), Narshe 20 (2 NPCs) | to port where it's story (with the kit's scene skips, as WC cuts scenes); the NPC lines not needed |
| Party handling in scenes (who joins, leads, stays) | 10 | Doma 120/124, Cabin 116, Floating Continent 393/394, Kefka's Tower 261, Narshe 22 (the Battle for Narshe), Narshe Mines 44, map 7, map 55 | to review: some are BNW's speed-ups |
| Veldt freebies (a new command at the world's end marks the missable WoB formations met) | 1 | the World of Ruin's start | ported: veldt-freebies.asm's table (45 formations, all on BNW 3.0's Veldt) opened in the PR's world's-end scene (sc_e_0607_7) by the plugin's "BNW:veldt_open", the game's own BeastFieldEncount.EncounterMonsterParty for each one's Veldt party (decompiled tools/decomp/veldt_met) |
| Lines removed | 8 | Duncan (Dragon's Neck, his cabin), Imperial Observation Post, Thamasa, Narshe 107, maps 8/55/340 | small: skip those lines |
| Pacing and look (waits and moves turned into nops, palettes, small object changes) | 77 | across the game | not needed: the PR's scenes are its own redraws with their own timing |
| Tutorials and save-point help (BNW removed the save-point tutorial, the Narshe school's hints) | 4 | Narshe 34, 104-107 | not needed: the PR's own tutorials and save points |
| Game over goes to the load menu | 1 | map 3 | not needed: the PR's own game over |
| Other (Magitek Factory's escape: an esper gift and a restore replaced by "NO! BAD PLAYER!", the Coliseum's entry, Kohlingen, Phantom Train, Serpent Trench, the Returners' Hideout, Zozo, Imperial Palace 331...) | 30 | | to review one by one |

Rough size: save points, rewards, the level and unequip rules, Bob and the Veldt freebies are small
(about a day); the added scenes, Cyan's dream and the story cuts are the bulk (several days);
the "review" rows decide the rest.

Split (the coordinator, 2026-11-20): bnw-enemy-ai the mechanics (save points, rewards, the auction and
Bob, the Veldt freebies, leavers unequipped), bnw-engine the joins without level averaging, bnw-text-ui
the scenes (added, Cyan's dream, cuts) and the review rows. Done by bnw-text-ui so far
(`tools/port_bnw_scenes.py`, from profile_bnw.extra_data): the Narshe blacksmith (sc_e_0873: Forge
Apocalypse 121 / Forge Illumina 120 / Wait, BNW's option text, the third option under
BNW_E0873_00_010_c_03), and 8 lines BNW cut (NPC chatter in Narshe, Jidoor's "This is the Jidoor
Auction House", Mobliz WoR; the cabin's Empire exchange before Doma: the PR Msg ops jump past them; two
Jidoor NPCs say their lines from their map entities and keep them); Shadow's hire in Kohlingen costs BNW's 1000 GP (the PR's sc_e_0285 takes RemoveGil [203]: External.Misc.RemoveGil charges the coefficient of the product whose group is the operand, product 562; decompiled tools/decomp/bnw_gil; profile_bnw table_overrides, a new generic port.py option). The text side: a PR line placed on a
dialogue number BNW reuses in another scene (the auction's lines became the Sealed Gate's, Bob's...)
keeps the PR's text unless BNW's shares its wording (bnw_dialog.repurposed_dialogues: 13 lines).
The cut rows rechecked with calls followed (the per-unit diff doesn't inline calls, and BNW often rewrote a scene's start and calls into the rest of vanilla's): not cut, same dialogue restructured: the Imperial Camp (x2), the cider thief (78), map 8, Duncan (127, 128), the Observation Post (377); moved: map 340's two lines (into the Leeroy scene, bnw-scenes'); cut and skipped: Narshe 20 (2), Jidoor 198 (3, two said from entities and kept), Mobliz 340 CB/73FE, the cabin 115 (4), Owzer's 208 (BNW shows none of the five magicite lines; bnw-enemy-ai removes the gift); no PR line to skip: map 55 (0xB68, 0xB6A), Thamasa 349 (0xA16), Jidoor (0xA8B); tutorials (not needed): Narshe 104, 105, 107; mechanics (the party-change prompt on map 7, "ninja stuff"): bnw-enemy-ai's; not readable yet: Figaro Castle 64, South Figaro Cave 150, Ebot's Rock 405 (the decoder stops in BNW's code there; BNW's captions hold rewrites of their lines, so not cut). Review scenes kept by bnw-text-ui: Mog's two Dance tips after his World of Ruin join (BNW_E0778_01/02, sc_e_0778); Mikhail pointing Edgar to Julian (58, BNW CB/5201: "have you spoken with Julian?" unless the Schematics are fetched and the world hasn't collapsed; the PR's script can't read the plugin's flag, so DialogText swaps the text of the chancellor's E1036_00_031_a_01 by Schematics.Have and ScenarioFlag2 41); the Returners' briefing's end (CB/034D: Edgar "Uh, Locke...", Locke "Right.", Sabin "What do you see in that guy?" where vanilla had Sabin's "Guy's got a point": the PR's a_39 and a_40 take BNW's, Locke's inserted; BNW_D016B-D, both copies of sc_e_0062_1/_2). All the review rows are now decided or done.

Hand-over (bnw-text-ui, 2026-11-20, session ended to free RAM; the BNW lead takes these):
- Pending in game (QA batch bnw-11): the blacksmith's choice (harness: warp 10 1; script sc_e_0873; ~9 presses; shot the
  3-option box; choose Wait: no item, ScenarioFlag2 161 stays clear) and a draining cast bar (bnwui join 7 2; battle 26;
  turn 7; down, down, action = Celes's Magic; action, action; `bnwui bars` must say "Celes: waiting, N% left (cast bar)").
  Waits in harness requests are frames. Gau's Rage and Terra's Magitek have no chant in BNW, so they show no cast bar.
- Checked offline only: Mog's Dance tips (sc_e_0778), Mikhail's Julian hint (DialogText swaps E1036_00_031_a_01 by
  Schematics.Have and ScenarioFlag2 41), the Returners' briefing lines (sc_e_0062_1/_2), the 13 cut lines.
- Not readable yet: Figaro Castle 64, South Figaro Cave 150, Ebot's Rock 405 (the decoder stops in BNW's code there;
  judged "not cut" from BNW's captions holding rewrites of their lines). Calls into code outside the ranges given to
  event_diff.rom_for (CA-CC and bank ED) are the likely cause: more ranges would let the decoder reach them.
- Rage descriptions are one line ("2/3: ...; 1/3: ...") and fit the battle window; not looked at in the field menu's
  Skills > Rage list. FAIL/NULL are English only (other languages keep the game's Miss sprite).
- Open question for the kit lead: bnw_text.rage_descriptions (BNW's Rage table at C4/A820) sits in a kit file; it
  could move to a bnw_* file.
- Tools: event_diff.py (audit), port_bnw_scenes.py (blacksmith, Mog, briefing, CUT_LINES), bnw_dialog.ADDED_LINES /
  ADDED_DIALOGUES / EXTRA_OPTIONS / ADDED_SPEAKERS (BNW-only lines), notes for the scenes sessions in the shared notes
  folder (bnw-scenes-plan.md).

The added scenes, ported (bnw-scenes, 2026-11-20; `tools/port_bnw_added_scenes.py`, called from
port_boss_events.port with profile `bnw_added_scenes`; BNW's lines are bnw_dialog keys BNW_D<n> and, where the
speaker changes inside a dialogue, BNW_D<n>_T<nn> per speaker turn (ADDED_TURN_DIALOGUES); new flags
ScenarioFlag4 8 / 9 from data/snes_event_alloc_bnw.json; scripts 9981-9982). Read with BNW's bank-ED code:
- Kefka's Tower's barrier: the audit's "Falcon 17" and "Narshe 24" rows are one scene (CA/01A2 -> EE/AF50;
  the blacksmith NPC only shares the code block; `if 0x127 clear` is FF6's goto). Until the party has Terra's
  pendant (bit 0x2DB: the Cultists' Tower top's battle, the PR's ScenarioFlag2 168 set by sc_e_0881_1, so
  nothing gets stuck) Setzer won't fly in: the forcefield, the Warring Triad, the pendant lost with the
  Blackjack, back to the Falcon (the short version on later tries); with it, "The pendant is glowing!",
  "We're through!", then the PR's own scene. In the PR's sc_e_0966_3 after its first line, first visit only.
- Leo's Crest: World of Ruin South Figaro's cider deliveryman (BNW's CB/51FC; bit 0x0A4 = the World of
  Ruin) trades Celes's cider for "Leo's Spirits"; at Leo's grave in Thamasa (CC/0977) Celes pours it and
  gets Leo's Crest (SNES item 0xB0, the PR's content 275). The PR's World of Ruin town has no deliveryman:
  a new NPC with the World of Balance one's look in Map_20361_5; the grave (Map_20460 entity 44) runs
  sc_bnw_leo_grave. BNW lets the trade repeat, so each trade and visit gives another crest (ported as is).
- Thamasa's traveller (CB/756E): only his line about the Zone Eater's island; BNW gave the story trip's
  dialogue numbers to Celes's grave scene (the PR's trip line would have shown her farewell). sc_e_0941.
- Shadow in Kohlingen (CC/6FEB -> ED/8DC6): a full party is asked too; paid, "Choose 3 characters." and
  the one-party menu. BNW's SNES menu came before the join (Shadow not in it); since 2026-11-28 (the user:
  Shadow wasn't in the menu) he joins first (reserve), so the menu offers him, then BNW:party_refresh redraws
  the leader and he walks in; left out, he stays hired in reserve (no fee back). sc_e_0285 (the fee itself:
  bnw-text-ui's price override). Test: build/batches/bnw-shadow-hire.json (harness `partypick`).
- South Figaro (81's entrance, CB/51A5): the cell before the rich man's basement stairs is wall until the
  Lete River raft (bit 0x19, the PR's ScenarioFlag1 48 from sc_e_0063_1); the first visit can't go down
  early (Locke's scenario always comes after the raft). Map_20071_8: an invisible blocking object (the
  PR's own kind) in an entity set its map script shows.
- The banquet (Imperial Palace 250, CC/85E3 / CC/860D, "550 commands"): BNW's only change is the door's
  "Are you done talking to the soldiers?" (the unit grew because the banquet became reachable from the
  tile); the PR already asks it (sc_e_0471 / sc_e_0472). Its char_level_avg removal is bnw-engine's rule.
- Handed over by bnw-enemy-ai (review rows that are scenes): the Coliseum (413, CB/78C3) without vanilla's
  Shadow after the Striker match (the PR's code runs sc_e_0750 then: restore and fade-in only); Kefka's
  Tower's drop outside (331 = Map_30871_12, CB/5252) "Sealed by a mysterious force." until AtmaWeapon
  there falls (the PR's ScenarioFlag2 223; sc_e_0978); the Falcon's wheel (CB/5230, dialogue 0x6A5) with
  "Find Doom Gaze" until Bahamut (sc_e_FAoutboard: a third option taking off into the PR's Deathgaze fight,
  EncountBoss 464, through a new world-map script sc_bnw_find_deathgaze); the Zone Eater's three train
  conductors leave after knocking the party off once (276; BNW's new_events.asm, bits 0x0EE-0x0F0: scripts
  9983-9985 and Map_30791_2's map script hiding the ones met). Found on the way: BNW's Coliseum table (all
  256 wagers changed) isn't ported at all (WC's is, in WcPlugin/WcColiseum.cs); the BNW port still fights
  vanilla's Coliseum matches.

The review rows, decided (2026-11-20):
- mechanics, to bnw-enemy-ai: the Blackjack's timers and battles (map 6, CA/F532), the Phantom Train's
  status toggles (146), the Magitek Factory's "NO! BAD PLAYER!" gate in place of a restore and an esper
  (272, x2), the Imperial Palace door "Sealed by a mysterious force" (331), the Floating Continent's
  removed battle (393), the final battle's setup in Kefka's Tower (411, CC/193F), the Coliseum's changed
  entry (413, CB/78C3), the Zone Eater's exit (276), the raft's status cures (113), the party routine 73
  scenes share (map 8, CB/2E2B), the unequips at Kefka's Tower 261 and the Floating Continent 393/394;
- scenes, bnw-text-ui's: Shadow's fee in Kohlingen (191, x2: "enough to feed my dog, 1000 GP"),
  Mikhail asking Edgar about Julian (58, a new conditional line), Mog's World of Ruin join shortened (44),
  the Returners' briefing's two added lines (one routine at 109/241/263), Cyan's dream (317, x4);
- not needed: palette and object tweaks (149, 153, 394 CA/DD1E, 411 CA/055D), party_char vs
  party_active in Doma (120, 124) and Figaro (55), the Battle for Narshe's setup sped up (22), the
  "Unequip anyone?" NPC (map 7 CC/3510: the PR's Equip menu has Remove All), Gau's father's house
  party check (116), Setzer's WoR scene and Zozo's mugger (191 CC/3BF8, 221: their text is ported);
- not readable yet: the Serpent Trench's two units (175: the decoder stops in BNW's code there).

The mechanics rows, decided by bnw-enemy-ai (2026-11-20, each vanilla/BNW unit diffed):
- ported: the Floating Continent's "removed battle" (393 CA/DA48) isn't removed: BNW restores the party
  (CA/CFBD: HP, MP, statuses) before the escape's fight (pack 0x51, the PR's party 452): sc_e_0606 does
  the same with the PR's rest ops; the unequips added for Shadow's leaves (Baren Falls, Narshe 20);
- for bnw-scenes (scene changes with lines of their own): the Coliseum's entry (413 CB/78C3: BNW removes
  vanilla's Shadow recruitment there, the Striker bet and his join: the PR's sc_e_0750), the Imperial
  Palace door (331: "Sealed by a mysterious force", dialogue 0xFB, until BNW's own bit 0x0E1, which a
  trigger on the same map sets at CB/524F), the Blackjack's wheel (map 6 CA/F532: its choices reordered,
  a second menu (dialogue 0x6A5) once bit 0x0E2 is set and 0x0A4 clear, a call ED/8C34 before take-off),
  the Zone Eater's exit (276: vanilla's way out at CB/8251 is gone from that tile; BNW's counterpart unit
  is CB/84CD: where its exit went still to be read);
- not needed: the Magitek Factory's "NO! BAD PLAYER!" (272, x2) and the same line in the final battle's
  setup (411 CC/193F; its other change only reorders the tiers' switch): BNW's guards on its debug room
  and a debug path the PR doesn't have; the Phantom Train (146: vanilla's boarding sets the SNES's ghost
  status 0x0800 on the party, BNW plays a pose instead; the PR's train sets none); the raft (113: BNW's
  cure clears statuses 0x0840 instead of all: the PR's full cure kept); map 8's party routine (CB/2E2B:
  the PR merges parties its own way); the unequips at 261, 393 and 394 (vanilla's own, moved within
  the scene).

### Cyan's dream as BNW's (bnw-dream, 2026-11-20, `tools/port_bnw_dream.py`)

BNW (PowerPanda's "Cyan's Uneventful Dream", bnw 3.0/asm/cyans_uneventful_dream.asm; read with
snes_events: SNES map 317 and the Doma bed CB/82B1) changes only the Dreamscape and two calls of the bed.
Vanilla's bed puts the leader, then the next leader, as NPCs at two spots (CB/84FF, CB/854F) and the third
looks for them; BNW keeps all three together (Cyan still leaves: 3F 02 00) and sets the NPC bits of three
Cyans, pieces of his psyche (53A-53C, SNES (13,49), (17,46), (27,52)): talked to, each gets up, shakes his
head and vanishes in a flash (blue, red, green; sound 0x45). The door (46,56) pushes back until all three are
gone. Three Dream Stooges meet the party on the way ("...you again?", 0x0ACD): a new first one beside the first
Cyan (NPC (14,49), triggers (13,50)/(14,50), bit 0x188), vanilla's second, vanilla's third with its NPC moved
to (26,51). The fight is pack 0x5A = BNW's formation 346: Curly, Larry, Moe and Shemp (monster 37, hidden,
brought in by Larry's and Moe's counters). Nothing after it (the train, Doma, Wrexsoul, the waking) differs.

The PR's dream: the bed sc_e_0895 (map 300, Map_20451_4) moves Cyan to the reserve (MoveReserveCayenne) and
splits the party (夢のダンジョン：分離 = SeparateCorpsAtDreamscape, tools/decomp/dream) into map 520
(Map_30821_1 = SNES 317's west; PR objects at SNES + (2, 1), script coordinates + (2, 0)), where the two
companions lie (ev_e_0897/0899, the slot leaders shown by the map script's puppet swap; ScenarioFlag2
181/183) and two Stooges wait (ev_e_0896/0898, 180/182); map 521 (Map_30821_2, the door, SNES + (0, 1))
pushes back until 181 and 183 (ev_e_0900), then the fight (sc_e_0901, party 461; 184). Map 521's script
swaps the slot 2/3 leaders' puppets in on every entry; with nobody in those slots GetLeaderResidentEntityId
returns 0, i.e. entity 0 (decompiled: pr/tools/ghidra/dream_puppets.txt -> tools/decomp/dream_puppets).

Ported (from port_boss_events, profile `bnw_dream`; `--inplace` puts it onto an already ported folder):
- the bed: Cyan to the reserve as before, no split; the three Cyans set present, 181/183 set;
- map 520: Cyan #1 and Stooge #1 as new entity sets (ev_bnw_dream_cyan1/_stooge1: Cyan NPCs are asset 122,
  entities 63-65, Cyan #1's touch object 66, Stooge #1's boy 67 and triggers 68/69; scripts 9971
  sc_bnw_dream_cyan1, 9972 sc_bnw_dream_stooge1); Cyan #2/#3 on the companions' spots (their touch objects
  55/51 run the Cyans' scripts: the PR's step-aside moves, then the get-up, the flash and the vanish);
  Stooge #3's boy at BNW's spot; the map script lays the Cyans down ('Fall') and drops the puppet swaps;
- map 521: the push-back while any Cyan is left, no puppet swap; the fight on party 8346 (bnw-enemy-ai's
  snes_ai_new_fights {346: 461}: BNW's formation with Shemp on 461's look; 461 while a port lacks it).
Flags (data/snes_event_alloc_bnw.json): ScenarioFlag4 3-5 = Cyan #1-#3 still there (BNW's polarity),
6 = Stooge #1 met. The lines are the PR's keys (0x0ACD's E0896_00_520_a_01 for the new Stooge too: the line
map already shows BNW's text). Harness (BnwPlugin/DreamTest.cs): dreamparty [ids], dreamstate.
Shemp has BNW's own art (bnw-sprites, 2026-11-20: profile_bnw sprite_new_art). The Stooges' scene at the door (sc_e_0901) dropped vanilla's split-party puppets (entity 0, 9-11: the other groups' leaders, which BNW's no-split dream doesn't have; the scene waited on them for ever: QA bnw-11 dream-1, BNW lead 2026-11-20, port_bnw_dream.SPLIT_PUPPETS); its rerun is bnw-12's.

## Enemy AI (tools/snes_ai.py, ai_compile.py, port_ai.py)

BNW restructured 377/384 SNES AI scripts, so they're compiled, not patched.
PR AI JSON (`vanilla/monster_ai/.../MonsterAI/*.json`) is run by
`Last.Interpreter.BattleAICore`; each mnemonic is a static handler on
`Last.Interpreter.Instructions.BattleAI`. Model: `Main` → Is* checks jump to
labels (operand = mnemonic index) → `StartTable`…`EndTable` with one `Act` row
per turn (cycled), `CounterAct*`/`FinalAttackAct` rows active for that table →
`JumpBattleAI`. Conventions: SNES "Battle" → monster's own type-4 attack ability
(from its vanilla script, default 1); "Special" → the monster's own special
(port_specials.special_of: the type-3 ability its PR AI / Control group uses, or a copy
from 7700 where BNW split a shared one; it was 377 + SNES enemy id until 2026-11-07, right
for 25 monsters only);
"Nothing" → 696; HP ≤ n×128 → `IsCheckHp [n*128]`; timers in SNES units; SNES
cmd Fight→4, Magic→2, Bushido→601, Blitz→602, Steal→607.
v1: regular enemies compiled to `sc_ai_bnw_NNN` (monster.script_id = 3000 +
SNES id). Approximations: several random actions in one SNES turn become
consecutive turns; targeting and battle messages are dropped; unsupported
conditions skip their branch. PR dropped SNES slots 164/170; BNW's Bio Blast/Boil
get new ability + content rows there.

v2 (boss work, 2026-11-04): 320 compiled (271 regular + 49 bosses, 24 of them hybrids).
- Variables: PR AI variables are 0..14. SNES vars used whole keep their index;
  each tested/set bit (`FC 14/15 VV BB`, `F9`: BB is a bit NUMBER) and whole vars
  above 14 get a free PR index from the top. Setting a whole var also sets its bit
  vars (v1 kept them apart, so "first turn only" flags never cleared).
- Timers: `FB 00`/`FB 04` (reset monster/battle timer) after a timer check -> the
  branch's first action is `TimerAttackAct [0, ids] [0, rates]` (acts + resets),
  the PR's own idiom (Dadaluma, Inferno).
- Death: "monsters die like a boss" (`F5 xx 01/05 FF`) on death -> `FinalAttackAct
  [735]` (SM_ERASER: everyone vanishes, battle ends), as the PR's boss scripts do.
- Counters that change variables -> Main-section routes, like the PR's scripts:
  `IsCheckReceiveCommand [cmd, L]` / `IsRecevieAbility [ability, L]` /
  `DamagedJump [L]` -> table with the counter attack + the variable updates.
- `FD` (wait) inside a condition block continues the block next turn (until its
  `FE`): a branch can be several turns (v1 ended the block, leaking the rest into
  the default rotation). `F9 00` bit toggle = compare-and-jump (the PR has no XOR).
- `F5` modes: 00 bring in (HP restored), 01 kill, 02 bring in (HP as is), 03 hide
  (HP restored), 04 hide, 05 die like a boss; mask = formation slots, 0 = self.
  "Bring in" is resolved against every BNW formation the monster appears in
  (`port_ai.formation_slots`): slots that don't exist are no-ops (Heartfire); a
  monster bringing itself back on death right before "VAR >= n: die like a boss"
  with n reached in that same pass is FF6's trick for the boss death animation ->
  FinalAttackAct 735 (all eight legendary dragons). Real extra lives (Isis, Myria:
  n = 2) and real summons stay unsupported. The PR summons with special abilities
  made of battle function 20 = (add monster id, grid cell) entries (up to 3 per
  ability, e.g. 704, 708), guarded by alive checks/variables in its scripts; every
  boss that genuinely summons in BNW is also tied to a PR battle-event routine.
- `FA` animations are cosmetic: a compiled script leaves them out (the plugin AI plays them, below). In a death block, `FB 0B 07` (give
  myself Death) is dropped, and `FB 02` (end battle) = erase all if death is the
  only condition, else dropped (the fight ends once everyone is dead: Crane).
- Still unsupported (script keeps the PR's): real summons, hiding/killing specific
  monsters (`F5` 01/03/04 with a mask) outside hybrids, extra lives, events
  (`F7`), command changes (`F4`), formation change (`F2`), end battle / self-Death
  outside death blocks.

Bosses (`port_ai.BossPolicy`): 49 of 88 changed bosses run BNW's AI. The PR
moves many boss mechanics into hard-coded routines called from the fights' battle
event scripts (`Last.Interpreter.Instructions.SystemCall.Current`: IfritMoveCheck,
HiddenEnemyCheck, ChadarnookSwich, No128RebornCheck, AirForceDeadCheck,
TentacleBattle, CurlaxsBattle, InfernoEnemyCheck, OrthrusMove*, CheckSoulSaver,
AnglerWhelk*, Deathgaze HP...). Their code isn't readable here, so the event
scripts were read by hand and sorted:
- cosmetic/flow only, or checked to ignore the boss's AI (`GENERIC_SYSCALLS`,
  `SAFE_SCRIPTS`: Veldt/Gau, Cultists' Tower statuses) -> normal compile;
- the routine owns who is on screen (`ENTRANCE_SCRIPTS`: Chadarnook, Hidon, Inferno,
  Air Force, No.128, tentacles, Dream Stooges, Ultros at the Esper Cave, Soul Saver)
  -> hybrid: BNW's AI with its own F5 bring-in/hide/kill left out
  (`Context.pr_entrances`), the PR routine handling entrances (24 bosses; F9 log
  marks them). UNTESTED: if a routine also reads the PR AI's variables, its
  mechanic (e.g. ghosts appearing) may not trigger; the fight should still end.
- everything else keeps the PR's script: the PR script sets modes (Vargas, Hell
  Angel, Doom Gaze, Kefka 298, Ultros 300/302, event 371) or uses abilities that
  write battle variables a routine reads (`COUPLING_PROGS`: Ifrit/Shiva, Asura,
  Isis), story event scripts (Vargas/Bear, Phunbaba #4, Kefka 372, Nerapa timer,
  Intangir 281, Soul Train), the final battle's 9 tiers, monsters only brought in
  by another fight (Chupon, Rizopas...), Dadaluma and Guardian
  274 (`F4` command), Myria (extra life), and 3 whose PR script isn't extracted.
  Rules applied to every boss: it has a formation of its own, and every other
  changed boss in its fights compiles too (all-or-nothing).
  Decompiled (2026-11-05, `pr/tools/ghidra/boss_routines.txt` -> tools/decomp/bosses): 17
  routines (IfritMoveCheck, ChadarnookSwich, No128RebornCheck, TentacleBattle,
  CurlaxsBattle, HiddenEnemyCheck, InfernoEnemyCheck, AirForceDeadCheck, CheckSoulSaver,
  NerapaDoomAttack, Orthrus*, AnglerWhelk*). They talk to the bosses through the AI
  variables (`SetEnemyCurrentVariableArray`) and battle-script flags (`DataStorage`), and
  some force acts (`InstanseActAbility`), so the remaining bosses need, per boss, the
  variables its routine writes kept out of (or read by) the compiled BNW AI.

Vanilla AI left in the PR's battle scripts (2026-12-11, `port_ai.drop_vanilla_ai_remnants`,
`tools/pr_battle_origins.py` -> `data/pr_battle_origins_ff6.json`). The PR moved part of some
monsters' SNES AI into their fights' battle scripts: lines the AI shows (F3 messages, F7 event
dialogues) and acts it makes (system calls such as NerapaDoomAttack, the opening Doom of SNES monster
280, which casts PR ability 140 by id, i.e. whatever the mod put in that slot). When every monster of
such a script runs on the mod's own SNES script in the plugin, the vanilla copy plays beside the
mod's: a mod's Aqualung at Lv 99 on turn one, vanilla intro lines the mod rewrote or removed.
The data file records, per battle script, each line's SNES origin (an F7 event via dialog_map +
snes_battle_events, or monster message n of monster m matched through the Japanese against the JP
ROM's table at CF/E000; ids only, no text, so a player-side port reads it without a ROM) and each
forced act. The porter then Nops: forced acts (except `STALLING_ACTS`, BattleActFury, whose controller
waits on the act: reported), message-origin lines, event-origin lines of events the vanilla AI calls
and the mod's doesn't, and whole scenes (labelled blocks whose lines are all dropped: their effects,
waits, sounds, adds). A script left with nothing gets a labelled Return at EventMain (no index
shift). Lines of unknown origin stay (counted in the log). Output: the changed scripts plus
`battle_script/keys/vanilla_ai_remnants.json`.
`port_ai.own_low_hp`: a 1-HP placeholder (the PR's HP where the mod has 1) only stays where the PR's
AI or an HP-tracking routine needs it; a monster on its own SNES script in a fight with no risky,
entrance or intro routine gets the mod's 1 HP back.
`port_ai.zero_hp_waits` (2026-12-11; was a hand list per mod, `snes_ai_zero_hp_wait`, still merged in):
of the monsters HP loss doesn't kill (`boss_death`), those whose counter never tests their own HP
(FC 06 on self) and only ends or changes the fight (F5, F7, F2) in a block conditioned on what hit
them (FC 01/02/03) wait at 0 HP for that hit: the host runs their counter on every hit and never kills
them on its one-minute timer (a boss only Pummel, Sketch or Shock finishes). The kit host shows such a
held boss's last words before its erase-all on the PR's idle act, and its death waits for them (20 s
at most): its own final attack was spent when it was first held at 0 HP, so its death raises none.

Testing: plugin F9 (with [Testing] TestKit) starts the next BNW-AI boss fight from
the field via `FieldMap.fieldController.ExcuteEncount(party, bg)`; F10 in battle
defeats every enemy left (`BattlePlugManager.Instance().GetEnemyUnits()`: HP 0 +
`BattleConditionController.InterruptAddCondition(unit, UnableFight)`), so the fight
ends as a normal win whatever the party's level. Tried: the win screen shows; EXP and
gil are paid only for monsters on `BattleAddExpPlug.SetExpditionMonsters`, which
normal kills join, so v0.8.3 adds each F10 kill there too (v0.8.2 paid 0 EXP).
Still 0 in v0.8.5 against Holy Dragon (monster 37: 0 EXP in vanilla, 5000 in BNW):
vanilla bosses give no EXP (111 of 113 have 0) and the result came out 0 with the
dragon on the list, so the PR seems to leave bosses out of its total. v0.8.6
(`BattleRewards.cs`, config [Battle] BossExp) prefixes `BattleResultProvider.Genelate`:
if the EXP of the monsters on `expeditionMonsters` beats `GetExp(partyId)`, it adds
the difference (through `CheatSettingsClient.GetResultExp`, the Boost setting) to
`expValue`, so levels, EP and EL follow. The 5 formations with capped called-monster
EXP (`monster_party_max_exp`) keep the game's figure. F10 also records its kills'
EXP as a fallback. Logs "[rewards] formation N: game EXP ..." for the first 3
battles and every corrected one (to confirm the boss theory).
v0.8.6 log: list [37, 37] (the game adds a dead monster itself, so F10's own
SetExpditionMonsters doubled it: removed in v0.8.7), GetExp 10000, yet expValue 0,
and `BattlePlugManager.MonsterParty` already null when the result is built. So the
zeroing is in the caller (`SystemCall.Current.GetBattleResult`), not GetExp; either
bosses or F9-started fights (no MonsterParty?) get 0. v0.8.7 raises expValue to the
game's own `GetExp(party)` total, with the formation tracked during the battle
(`BattleRewards.Track`, every 10 frames) so the 5 capped formations keep their caps.
Tried v0.8.7 on the Deck: "game passed EXP 0, its total 5000 -> paying 5000 EXP";
4 in the party, so 1250 XP each, (1250/8)*10 = 1560 EP; from EP 5887 (test kit) to
7447: EL 11 at 5888 and EL 12 at 6912, so EL 10 -> 12 is right. MonsterParty was -1
for the whole F9 fight, so F9-started fights lack it; whether a boss met normally
also gets 0 is still open (the first 3 "[rewards]" lines of a session will say).
Formation reward columns: `get_value` = Magic AP (matches SNES AP for all 463
formations); EXP/gil come from the monsters. Battle result hook confirmed in game:
SP for EP = `BattleResultData.GetMp` (the "Magic AP" total).

### More conditions (2026-11-05): skipped branches 189 -> 86

The compiler dropped a branch whenever it couldn't translate an SNES condition. Matched
against the game's own scripts (vanilla monsters that use both forms), it now emits:
- FC 08/09 44 st (a random party member has / lacks a status) -> `IsCheckUnitStatus [1,
  condition type, 1/0, J]` (Earth Dragon: Float -> [1, 409, 1, J]; the type comes from
  condition.csv for the status's condition id);
- FC 0F 44 n (a random party member's level >= n) -> `IsLevelCheck [1, n, J]` (Silver Lobo);
- FC 1A 36 elements (I'm weak to one of them) -> `IsWeakCheck [PR element, J]` per element
  (Number 024 checks 1-8 = PR attribute ids: ELEM_ATTR);
- counters "hit by element" (FC 04) that change variables -> `IsReverseAttribute [PR
  element, J]` (Number 024's "炎属性の攻撃を受ける" branches);
- counter blocks that start with a plain condition ("if VAR001 >= 3") run on every hit, as
  in the SNES: their own trigger first if they have one, else "any hit" (DamagedJump).
70 compiled scripts use the new checks (36 status, 28 element hits, 10 level, 2 weakness).
Still skipped (68 in the compiler, 86 in the port): "monster in slot" (FC 19) and "these
monsters alive/dead" (FC 11/12): the PR's IsEnemyUnitIndex / IsUnitAlive number units per
formation, not by SNES slot mask.
2026-11-05 (later): FC 1B "this battle is formation a + 256 b" -> IsCheckMonsterPTId [PR party,
J] (vanilla Chaser: FC 1B 7B 00 -> 123 and the PR copy 3088) for party f + 1 (the PR numbers
parties from 1: 255 vanilla formations match), the party port_encounters made for a BNW
formation (2000 + f) and the PR's own copies of party f + 1 (ids past 576 with the same
monsters, at most 6 checks): skipped 86 -> 81 (WC 65). FC 19 can't follow: IsEnemyUnitIndex is
the PR party's monster column (Opera Ultros: SNES slots 1/2/4/8 -> columns 5/4/9/3), and the
PR hand-placed its formations (nearest-cell placement predicts the column for only 605 of
1264 vanilla monsters). tests/test_mod.py checks mnemonics, operand shapes and
jump targets against the game's own scripts (passes). Not yet seen in a battle: the probe
run on formation 4 (two monsters with the new checks) was interrupted.

### Battle lines (2026-11-05, `tools/battle_text.py`, profile battle_messages)

The SNES AI's "message xx" (F3 xx yy) shows monster speech from one table: C1/9846 `LDA
$CFDFE0,X` (pointer read from that instruction), menu encoding, $01 new line, $05 pause, $02 nn
= character nn's name, BNW's $D3 opening quote and icons ($D0/$D1 arrows, $D6 the confirm
button, $D5 a music note). BNW renumbered the table (its #0 is vanilla's #12, Ultros). The PR
shows battle lines from story_mes_en keys given in an act's sValues (Cactuar: Act [696]
s[M109_01]; Ultros: FirstAttackAct with three keys in turn), speaker in story_cha_en (empty for
monsters), names as codename tags "(MASH)". Now each message line becomes BNW_BTL_<msg>_<line>
in story_mes_en/story_cha_en (port.write_messages writes extra text files; Magicite merges
them: headless, the game has both BNW_BTL_018_01 "BARF!" and its own E0055_02_343_b_13), and
the compiler puts a turn's/counter's/death's lines on its first act (a block that only talks
gets a do-nothing act, 696). 45 lines in the compiled scripts (dragons, Ultros, the Stooges,
Atma, Crane, Guardian's song...); 41 on Act/FinalAttackAct/TimerAttackAct (types the game uses
with lines), 6 on CounterAct/CounterActReceiveCommand (the game has no example: may stay
silent). BNW only (WC's live seeds apply system_en only). Not seen in a battle yet.

### Bosses still on the PR's AI (39, analysed 2026-11-05)

From port_report: 9 final-battle tiers (policy), 7 whose PR script sets/counts modes for
their battle event (Vargas 259, Tunnel Armor 260, Deathgaze 285, Kefka at Narshe 298, Ultros
300/302, an event monster 371), 6 with special battle-event routines (Phantom Train 262,
timers 280, King Behemoth 281, 333, Phunbaba 364, 372), 4 Ifrit/Shiva/Vargas variable
couplings (264, 265, 295, 296), 4 without a formation of their own, 3 PR scripts not found,
5 using commands/events/enemies/self-revival, 1 sharing a fight. The mode group looks
closest: `ModeCount` is a per-turn counter the battle event reads, but it sits only in some
phases (Tunnel Armor and Narshe Kefka count only while above an HP threshold; Deathgaze every
turn; Ultros 300 on its final attack). A hybrid (BNW's compiled AI + the PR's ModeCount at the
same phase) needs the battle event read first (what the count triggers) and a played fight to
check; not done unattended.

### Every reachable monster on BNW's own script (2026-11-20, the enemy-AI session)

Now 327 monsters run BNW's SNES scripts on the kit's interpreter (was 286 + 16 compiled + 10
unsupported); nothing is compiled any more (`sc_ai_bnw_NNN` are all shims). What it took:
- **BNW's formation numbers in the story fights** (`port_ai.event_formations`, profile
  `snes_ai_event_formations`): the PR's event scripts start their battles by party (vanilla's
  formation + 1); BNW renumbered its boss formations (Vargas and his bears are 0x142, not 435;
  the Whelk 0x140; the Guardian 0x18c with two monsters brought in later; Ultros + Chupon 0x16b...).
  The AI data had given those parties vanilla's number, so FC 1B checks (the Bears' "formation
  0x142", Phunbaba's 0x182/0x183) never matched and the slots (FC 19, F5 masks) came from a
  formation of other monsters (by cell order). Each event party now gets the formation BNW's own
  event calls at that place (port_events' anchored pack entries, kept when the party's monsters
  are in it; a boss party no pack names gets the one formation holding exactly its monsters;
  `snes_ai_formations` overrides: 423 = 0x182, the first Phunbaba). The 7000+ parties port_events
  made for BNW's line-ups (the Cranes' 7441) count as their monsters' fights.
- **FB misc effects read off the ROM** (C2/1E5E: command $30's table at C2/1F09, the same in BNW):
  01/05 invincible on/off ($3A3C: C2/13B0 zeroes the damage; the host puts back what a hit took),
  06/07 targetable/untargetable ($2F46, what CheckTargetsPresent allows: the PR's NotTargeting
  667, which the interpreter's target filter now honours, with NoSelect 625), 09 the battle's end
  (as 02), 0D itself hidden (status 4 bit 5: as F5's hide). 03 (Gau joins) only !Gau 370 uses: no
  PR fight fields it. Crane, the Guardian (273), Nimufu, Clyde, Ultros 360 and the Stooges use them.
- **Battle events (F7) as the PR's modes** (profile `snes_ai_events`, data `event_modes`): a PR
  battle script that reads its boss's mode (GetEnemyMode: `EnemyCharacterParameter.CurrentMode`,
  what the PR AI's ModeSet/ModeCount write; ModeCount = +1, decompiled) plays the scene when
  BNW's script reaches the SNES event: Vargas 07 -> 1 (Mash joins), 09 -> 3 (Pummel ends it);
  Lete River Ultros 0a -> 1; Kefka's escape 1d -> 1; the Merchant/Trooper (Locke's disguise)
  0f/0e -> 1. In that pass the script's own entries and battle end are the PR scene's (dropped).
  Events with no PR counterpart or played by the PR's script anyway (Tunnel Armor's intro 10,
  Kefka 298's 20, Ziegfried's 13, the Whelk's 05) are skipped and logged once.
- **A turn the PR plays as the fight begins** (profile `snes_ai_opening_events`, data `opening_events`:
  {monster: [events]}): `sc_b_0939` shows Wrexsoul's line and has him possess someone before the first turn, so his
  script's own first turn (event 1F and the same possession) would be a second one. Its variables are
  kept and the next turn runs instead.
- **Moves that act on their user** (PR range Self: Barrier Change 330, Flee 331, the possession 355):
  the user is always the target, whatever the script aimed at before. The possession's status (Fury) ends
  when the unit it watches dies: the one the script named, else the PR's random pick.
- **Everyone dies with the boss** (`F5 xx 01/05 FF`): from then on nothing brings a monster back. The other
  monsters idle, the PR's Soul Saver check (`sc_b_0939`: both back a second after both are down) is skipped, and
  whoever still stands 12 s later dies too.
- **Bosses whose PR battle script is harmless alongside BNW's AI** (profile `snes_ai_hybrid_scripts`,
  read in `tools/decomp/bosses2`): Soul Train's MagicTrainAnimStart (party pose), Doom Gaze's HP
  save, Fiend's FiendCounterAttack and Ifrit/Shiva's IfritMoveCheck (both act only on the PR AI's
  variable 9, which nothing sets now; Shiva's NoSelect from sc_b_2009 is lifted in the battle's
  first seconds, `start_shows`: BNW shows both from the start), Phunbaba's breath routine (BNW's
  attack ea = the PR's 371; the PR ends that fight: `pr_ends`). Vargas fights on at 0 HP until
  Pummel (`zero_hp_wait`: no one-minute limit). Chupon comes in with Ultros 360's F5 (it and
  Rizopas, `snes_ai_brought_in`).
- **A boss's next form (F2)** in the plugin AI (`PrKit/Ff6/SnesAiHostFormations.cs`): the monster that asks for it is held
  at 0 HP, its script's lines and animations play while everyone stands, then the old formation's monsters leave and the
  new party's stand in, with the script's HP rule (F2's first byte) and entrance (its third). Which party comes in:
  `snes_ai_followups` (rows by hand), and with `snes_ai_formation_routes = True` every formation the compiled bosses'
  scripts name that a PR party stands for (same formation, same monsters: `port_ai.formation_routes`). A script that asks
  for a formation without one keeps the PR's AI.
- **Animations (FA)** in the plugin AI: each is the PR's own monster ability for it (`SnesAi.AnimationAbility`: the red
  flash, the slides, the steps, the laugh, the shimmer, the pale flash); 06 (the party runs past the monster and is in its
  back from then on) is staged by the host, 09 plays a sound (`cues` in the AI data, tied as the events' sounds are), 0D
  is the last boss's death, the PR's own scene.
- **Party commands in a monster's script** (F4): those with a monster's version of Square's as before; Health and Shock (1A,
  1B) get a monster's copy of the party's ability. A mod whose command casts something else names it in `snes_ai_commands`
  {command: PR ability}.
- **Monsters only the mod's own parties field** (`BossPolicy.add_own_parties`): a vanilla monster no PR party has (unused, or
  brought in by another fight) that the mod puts in its new formations counts as fighting there. Before, it had no fight,
  so it kept the PR row's AI: a monster of another number's, or none.
- **A script the port keeps** (a boss whose fight needs the PR's own routine) still gets the mod's numbers
  (`port_ai.kept_numbers`, `ai_kept.rewrite`): the two SNES scripts are laid side by side, and where they have one shape the
  mod's spells, HP limits and timers are written into the rows of a copy of the PR's script. A turn the mod took out goes, and
  the rows after it keep their numbers, since jumps count rows. A PR ability that casts a spell and also counts the fight's
  turns keeps its vanilla spell. The log names what has no place: "monster N's kept script: ...".
- A story fight that goes on with the PR's battle script also keeps the PR's cells (`port_monster_ext.in_their_cells`): the
  script names a monster by its cell.
- **Fights whose PR routine decides who is on screen** (Chadarnook, Air Force, Number 128,
  Inferno, the Stooges, Hidon, Chaser, the Piranhas, Ultros 301): their monsters run BNW's
  scripts in the plugin with their own F5/FB 0D left to the routine (`pr_entrances`, as the
  compiled hybrids did); "everyone dies like a boss" stays; no start-of-battle hides there; the
  PR's own off-field conditions (Escape, NoSelectChad, EventFadeOut) count as out for the scripts.
- Kit fix found on the way (WC too): `EventCommand.RecoveryConditionEnemy` takes a condition's
  *id*, AddConditionEnemy its *type*; the host lifted F5 hides and FB 0C statuses by type, which
  removes nothing for types past 111 (NoSelect, Hide, NoSelectChad...). Now by id (master Condition).

New fights (`port_ai.new_fights`, profile `snes_ai_new_fights`): BNW's fights the PR has no party
for get one (8000 + formation, the look of a template party, no battle routine; a formation in profile
`snes_ai_new_fights_keep_routine` keeps its template's script_name and not_escape instead, for a template that is
the same fight: BNW's 8346 Stooges on 461, whose sc_b_2028 puts them on stage): 8410 = Kaiser
(0x19A, BNW's post-game superboss; its opening event 0b skipped) and 8377 = Kefka with two
Centurions (0x179, where vanilla had only an event battle). Their triggers (`tools/port_boss_events.py`,
profile `bnw_boss_events`), read with tools/snes_events.py:
- Kaiser: BNW's dragon tally (CB/5090 -> CC/1F9F, event word 6) says "No dragons left..." at the eighth
  and sets bit 0x3A3, which shows Kaiser (NPC 0 of map 304 at (82, 33), dragon sprite) in a corridor BNW
  added to Kefka's Tower (new exits from maps 334/337); his talk (CB/52C5) is the fight, then "Broke the
  dragon seal! Got the magicite Ragnarok" and the esper (index 15, the PR's content 87). BNW's corridor is
  map 304's dragon-platform room (layout 315: the room the Yellow and Green Dragons stand in on maps
  335/354), which vanilla never let anyone into: BNW reroutes the door between maps 334 and 337 through it
  (334 (29, 36) -> 304 (82, 42), 304 (82, 30), a doorway cut into its back wall -> 337 (8, 29), and the
  way back), walls up its side alcoves and puts Kaiser on the platform. The PR gets the same room as a new
  map with the kit's room importer (tools/snes_rooms.py, the T-Edition sessions' shared tooling):
  `clone_map` of the PR's own drawing of that room (Map_30871_9) as Map_30871_33 (map 806, map script
  629), BNW's doorway drawn as the PR drew the room's other top-wall doorway, the pillars from
  snes_rooms' model of BNW's tiles. BNW's 8 dragon markers (statues around the platform, BG2 0x5F, that
  its entrance shows while each dragon lives and each dragon's tally takes away) are there the PR's way,
  as Kefka's Tower's floor switches do it (Map_30871_18): four statues where the PR drew vanilla's, four
  added (Ground 160, Upper 279 of map255), those two tiles given a second frame (map255's cell 1023, which
  no PR map uses: empty), a TileAnimRegion over each marker (entities 301-308) and the map script cueing
  a fallen dragon's region to that frame (CueAnim [1]); markers by the dragon whose tally clears them
  (Brown/Earth 178, Purple/Storm 108, White/Holy 166, Silver/Ice 138, Red 148, Blue 175, Green/Skull 220,
  Gold/Yellow 225). BNW's tally visit after each dragon (CB/5090 -> CB/4FE5, CC/1F9F; ported 2026-11-20,
  `port_boss_events.dragon_visits`, profile bnw_dragon_visits): each dragon's after-battle script hands
  its tally (ChangeScript sc_e_0975) to a trip: its visit flag (ScenarioFlag4 13-20, FlagAlloc 0x2000 +
  dragon flag), fade out, ChangeMap to the room (point 2) with `sc_bnw_dragon_tally`: the party hidden at
  (82, 34), fade in, a rumble (SE 187, a shake), that dragon's marker cued off (the room's map script
  skips a visiting dragon's marker), the tally's own "N dragons left" line, fade out, ChangeMap back with
  `sc_bnw_dragon_back` in the dragon's room: the party on the dragon's cell (free after the fight; Map_20440's
  on its after-battle spot (60, 44), BNW's own reload spot there), fade in, and what the after-battle did
  after a tally call (Map_20440: its line and the autosave). The PR's ChangeMap takes only an entry point
  (decompiled tools/decomp/changemap), hence the cell by SetPos. Not played yet (QA bnw-visit-1). The PR's doors from Map_30870 (29, 36) and Map_30871_7 (14, 31) lead into it, its own
  lead on to where those went. Its map script spawns Kaiser (ev_bnw_kaiser: the Yellow Dragon's entity
  with his script) once all 8 dragon flags (ScenarioFlag2 108, 138, 148, 166, 175, 178, 220, 225) are set
  and until the seal flag (221); the PR's 9 copies of the tally (sc_e_0975) stop at "No dragons left..."
  (E0981_00_551_a_01); sc_bnw_kaiser (the PR's dragon talk, EncountBoss 8410) and sc_bnw_kaiser_1 (he's
  hidden, the seal's effects, a_02, flag 221, GetItem 87). tests/test_mod.py checks the new map's files
  and lets doors into maps past the game's ids differ from vanilla.
- Kefka: BNW's Sealed Gate scene (CB/39CA) replaces vanilla's first event battle there with the fight,
  after six new lines (SNES 0xA60-0xA65); the PR's sc_e_0460_1 (map 40034) takes party 8377 in its first
  Encount, BNW's lines (bnw-text-ui's BNW_E0460_01..06, DialogText's added lines) before its fade to it.

Still on the PR's AI (16), each with its reason (`profile_bnw.snes_ai_keep`, port_report):
the final battle's 9 tiers (343-351: the PR's four-round battle event swaps parties, music and
backgrounds on its own signals); 281 Intangir (its death changes the formation to 0x153, Intangir
Z; the PR stages that as the same unit rising, KingBehemahInBattle, with its own AI's second
phase); 302 Ultros at the Esper Cave (Relm joins from the PR AI's own variables and timers; BNW's
Ultros moves among four slots the PR's party lacks); 359 Soulblazer (the PR's Wrexsoul fight,
party 463, fields vanilla's line-up: BNW's Wrexsoul is monster 13 in formation 0x15c, not staged
by the PR's event); 371 (a story scene its battle event plays on its own signal); 276 (BNW's script
is SNES event 04 + the end: the PR's ability 1414 plays that scene); 64 Chupon, 277 (no PR fight
fields them). Non-bosses off the plugin: 13 Wrexsoul (only in the PR's vanilla Dark
Force parties), 366/370/378/379 (no PR fight).

Testing: `BnwPlugin/AiFights.cs` adds harness commands (aikeep on|off: Active mode, auto, party
at 9999 HP; ko [PR id]: a knockout through the game's death check; aistat; endfight: everyone
left dies the game's way) and `tools/ai_fights.py` drives many fights in one run; runs go
through the PC test runner session (harness lists: boot; aikeep on; battle N; until scene
battle; sleep; ko; aistat; endfight; tofield; ...).

## New maps (`tools/prkit/new_map.py`, `SnesPort.own_map`, 2026-12-14)

A map a mod uses that the PR has no room for can't stand in another PR room: that room keeps its own collision,
exits, NPCs, ambient sound, music, encounters and name (Career Day's warp area in a Ship Graveyard room: the sea
sound, its walls, its turtles). `prkit.new_map.new_map(mm, gd, room, keep, walkable, row, size)` copies a room as a
new map of any SNES-era PR: next free room name in the room's map group, a map id after the game's maps (below the
system maps at 800), the group's package entry and a `map` master row (copied from the room's, with `row`: bgm,
ambient sound 0, no encounters, no title). `keep` picks the room's objects (default arrival points only), `size`
resizes its tile and collision layers, `walkable` sets collision (every other cell blocked).

`SnesPort.own_map(pkg, m, h)` runs it for a host room (`room_hosts` patch data with `own_map: {size, blocked}`):
the new map gets the port's added NPCs and arrival points for SNES map m; the host room gets back what the port
added; the event package's warps, `maps[m]` rooms, `added` and `added_points` point at the new map, and the map's
NPCs no longer mirror host objects. A game's porter supplies `host_room_id(room)` and `snes_map_bgm(pkg, m)` (FF V:
map_prop byte 25). FF V's Career Day warp area (510) is the first: 64 x 64, its blocked cells found by walking the
SNES map in Snes9x.

Still to do for "any new map any mod adds" (user, 2026-12-14): (1) find them without patch data: every SNES map the
mod's events or exits reach that has no aligned PR room and no twin; (2) read each one's size and walkable cells from
the ROM (per game: FF V map_prop byte 5 = tile properties, LZ-packed `map_tile_prop`, the field code's passability
bits at `$1186`; layouts from bytes 12-14) instead of an emulator walk; (3) a room to copy: any room of the game (the
tiles are hidden by a RoomBackdrops picture of the SNES map, or drawn from PR tiles by snes_rooms.Model where the
SNES tileset has PR counterparts); (4) FF IV / FF VI porters call own_map the same way.

## FF IV: a mod that reworked the whole game (`tools/ff4_rows.py`, 2026-12-27)

`port_ff4.Port` writes what changed between vanilla's record and the mod's. A mod that gave the ids new meanings uses
`ff4_rows.WholePort` instead: every record of the ROM is written whole onto its PR row.

- **Where the tables are** (`tools/ff4_layout.py`): asked of the ROM's own code, table by table (the operand of the instruction that
  reads it), never by a mod's address. Vanilla's old bytes stay in a moved table's old place, so a place that can't be proved stops the
  port (`LayoutError`). `tools/snes_cpu.py` runs the ROM's own routines where a value is made by code (names, level tables).
- **Whose row** (the mod's tables): `Is(row)` = the PR's own thing, `Like(row, name)` = a new row that looks like that one. What the
  thing does comes from its record (`tools/ff4_effects.py`), and so does the second line of its description.
- **Ids of new rows** are fixed: 1000 + the SNES id (attacks, items, shops, map battle sets, places), 1300 + slot for a monster in its
  egg (when the PR has no row of it), 2000 + weapon for its cast, 1200/1400/1600/1800/2200 + attack for a list's own copy of an attack.
- **For whoever builds rooms and events** (a `Port` after `run`): `content_of_item(item)`, `spell_row(attack)`, `monster_row(slot)`,
  party = formation + 1 (a chest's formation: `mod.chests()`, 1C0 + n, on maps from 256 up 1E0 + n), `map_battles(m)` (map.csv's random battle
  columns), `map_names(m)` (map.csv's title and area). The port's folder has the same as `snes_ids.json`, and `snes_battles.json` for
  what no PR column says (who hides, fights that play themselves, a map's background).
- **Text** (`tools/ff4_text.py`, `ff4_places.py`): lines in the PR's pages and name tags, words joined that the SNES window cut,
  battle messages, map titles and areas, the credits' head. The PR's own places, people and things get the PR's names by the mod's table
  (`phrases`); a name nobody spelled out is reported.
  Who speaks ("Cecil: ...") goes on the window's name plate (`story_cha_en`, `speeches`), one name a message: a line several people
  speak in is as many messages (`<key>`, `<key>_2`, ...; `keys` in `event_vm.json`), which the event VM shows one after the other. What the
  game itself says ("... joined!", "- Nirvana - Obtained!") has no name. `Msg` takes the time of *one page*, so a line that closes by itself
  shares its SNES time out over its messages and pages (`SnesEventPackage.PageSeconds`).
- **Tests**: `tests/test_ff4_rows.py`, `test_ff4_text.py`; a mod's own test reads each row back and compares it with the ROM.
