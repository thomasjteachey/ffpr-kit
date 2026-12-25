# Reviewing FF6 event bindings

Use `event_bindings.py` to review the room, interaction and arrival points for the changed
triggers in an [event inventory](../MODDING.md#porting-a-field-event). The output uses the FF6
Pixel Remaster extract in `pr/vanilla`.

```powershell
python tools/event_port.py MyMod.sfc --json event-inventory.json
python tools/event_bindings.py suggest MyMod.sfc event-inventory.json --output event-bindings.json
```

Run from `pr/`. Pass the same `--module` and `--ranges` used for the inventory if the ROM needs
them. `--module` registers the mod's ROM loader, while `--adapter` supplies its PR translation
policy.

Each `entries` row has a source trigger, mapped rooms, trigger candidates, and a list of
reachable SNES arrivals with candidate PR `PointIn` objects. Room evidence includes the
SNES-to-PR offset, how the rooms were matched, and any cross-world or lookalike tags.
Trigger candidates include the entity asset, Tiled object ID and position. An entrance
candidate names the load script from `map.csv` and `map_script.csv`. Arrival candidates include
nearest points in each matched room and points learned from paired vanilla scenes.

Review the story layer and room before choosing a target. A `candidate` row has one proposed
match, `ambiguous` has several, and `missing` has none. Check `conflicts` for candidates shared
by different SNES triggers and `evidence_problems` for missing extract files. Removed or
undecoded source entries have no binding candidates.

To approve a row, replace its `decision` value with an object containing these fields.

- `target` is a copy of one candidate's `target`. Keep the room and object or script evidence
  together. Approving an ambiguous row requires an explicit target.
- `script_name` is a unique name beginning with `sc_`. On an entrance it names the
  translated scene and prefixes its continuations. The entrance code itself is grafted into
  the room's load script.
- `script_id` is a positive mod-owned ID for a tile or NPC that is free in PR's `script.csv`.
- `arrivals` contains the approved `{"source": [map, x, y], "target": {...}}` pairs. Copy
  each source from the arrival row and its target from the chosen point candidate. Every
  warp the translator emits needs an approved point, including those reached after a warp
  or battle.

Entries with `"decision": null` stay pending. Keep the reviewed JSON with the mod's data.
The manifest pins the source and base ROM digests, source trigger and reachable code.
After a patch update, regenerate the inventory and pass the old manifest as `--reviewed`
to `suggest`. The new review shows prior decisions as `stale` and lists approvals for
triggers that disappeared in `missing_approvals`. Check them against the new evidence before
copying them into `decision`. The same ROM revision carries forward unchanged source decisions.

```powershell
python tools/event_bindings.py stage MyMod.sfc event-inventory.json --reviewed event-bindings.json --output build/MyModEvents
python tools/magicite_check.py build/MyModEvents
```

The stage command writes a Magicite folder into a new or empty directory. It edits the approved
entity's interaction and script ID, writes the partial `script.csv`, grafts reviewed entrances
after native room initialization, and registers generated scripts and continuations in their
rooms' packages. The batch rejects stale source or target evidence, conflicting ownership,
unapproved arrivals, and unresolved translations before it writes assets.

## Automatic binding

`tools/event_autobind.py` binds a mod's scenes with no review, for a blind port. `port.py --rom`
runs it after the map and dialogue steps (profile `bind_events`; `--no-events` leaves it out).
It can also run on its own, on a freshly ported folder:

```powershell
python tools/event_autobind.py MyMod.sfc --out mods/MyMod --name MyMod --dialogue build/port_checks/MyMod_dialogue.json --songs mods/MyMod/music
```

1. It finds the mod's event tables from the field code (`event_layout.discover`), widens the
   decoder's code ranges to every bank the events jump into (`event_layout.grow_code_ranges`: a
   mod's new events often sit in banks vanilla uses for data), lists the changed triggers (`event_port.inventory`) and reads the port's rooms from `mod_maps.json`
   (`event_translate.add_map_root` makes the translator read the port folder's rooms first).
2. It adds what the PR room lacks to its `entity_default`: an NPC for a changed NPC trigger with no
   PR NPC within 2 tiles, and a step-on trigger for a changed event tile with no PR trigger on it.
   Each goes in the one PR room of its SNES map (not another place's lookalike or another world's;
   of several, the one drawing the spot walkable). Before staging a scene, it also adds the NPCs the
   scene moves, shows or hides that the room lacks (`Translator.created` finds them). An NPC is
   shown as its SNES show bit says: one set for a new game (the table at C0/E0A0) is always shown;
   one that starts clear is hidden by the room's load script until a scene sets it; one that no event
   ever sets is not added. Added step-on triggers that no scene was bound to are taken out again.
3. It approves only confident proposals: one PR trigger left once lookalike and other-world rooms
   are set aside, claimed by no other trigger, and one PR arrival point for every warp the scene
   makes. A warp to the parent map (map 0x1FF, "back outside") lands on the world-map tile the
   place is entered from (`event_translate.parent_spot`: the one world entrance found by walking
   back through the maps that lead in; none or several and the scene stays out). A PR trigger
   proposed for several SNES triggers goes to the nearest one only. A trigger the mod removed has its PR scene switched off where one PR trigger stands at
   its spot.
4. It stages each approved scene on its own (`event_bindings.stage`), so one that doesn't
   translate leaves the rest. Its `drafts` hook turns sound, screen and camera stubs into Nops,
   each reported, and NPC palette changes too. Any other stub keeps the scene out. The mod's
   own flags are allocated from the PR's unused ranges (`event_translate.FREE_FLAG_RANGES`, then
   treasure flags above the port's chests). A battle whose formation the mod changed fights the
   port's party for it (`battle_parties`, the translator's `party_lookup`): the porter makes one
   (`event_parties`, 2000 + formation, vanilla's look and battle script) for each changed formation
   the mod's event battles fight and no random set needed. Vanilla's party would bring the wrong
   monsters.
5. It writes the scenes, the edited rooms and `<out>/event_bindings.json`: the bound entries, the
   switch-offs, the added NPCs and tiles, and every trigger left with its reason (`reasons` counts
   them). Script ids (20000 up) and the mod's own flags (`event_flags.json`) carry over from the
   last port's folder (`--prev`; port.py passes the finished folder).

Rerun it only on a fresh port: it refuses a folder it has already bound.

`tools/autobind_play.py` plays a sample of the bound scenes in the sandbox copy of the game
(headless, its own saves): it installs the port's folder as the only Magicite mod, warps to each
scene's room and talks to its NPC, steps on its tile or runs it by name, and passes a scene that
starts and ends with no exception in the log (a scene that only skips messages counts by its
message keys; a scene's battle is won with `endfight`). Scenes that open the party formation menu
are left out: a headless run can't choose the party. It needs a plugin DLL that answers the kit harness
(`--host`); the port itself ships without one.

## Conditions, patches and spawned NPCs

A decision can say more than where a trigger goes. These fields replace the small per-mod
binding scripts a port used to need (T-Edition's pub, esper and Molulu routes, 2026-12-09).
`stage` honours `conditions` and `patches`; a `spawn` is placed by the mod's builder.

- `conditions`: `[{"flag": ref, "value": 0 or 1}]`. The scene ends at once unless every
  condition holds, and a spawned NPC is hidden while one fails.
- `patches`: `{"CA/5763": patch}`, per SNES instruction of the scene. A patch has `before` or
  `after` (op specs around the instruction's own ops), `replace` (op specs instead of them, `[]`
  for nothing, with an optional `why` for the report), `match` (`"any"` or `"all"`: how a
  conditional's terms combine, for a mod whose engine combines them its own way), `case` (the
  DE-E3 load, by name, that a test of the case word counts on when its event has none) or
  `payment` (the runtime command an 85 literal payment uses).
- `spawn`: `{"at": [x, y], "look": asset}` puts a new NPC object in the room's `entity_default`
  carrying the scene. The look defaults to the SNES NPC's (`source.map`, `source.npc`). The kit's
  `npc_object`, `tile_object` and `visibility_ops` (hide an added NPC while its show bit is
  clear) build these objects and load-script lines for any builder. `tile_object` reads the event:
  one that does nothing without the action button gets a thing to examine on the tile the party
  has to face (`event_translate.examined_spot`), not a tile to step on.
- `retire`: script-name prefixes earlier builds registered for this entry, removed from packages.

An op spec is `{"op": "GetItem", "i": [42, 1]}`, with optional `s`, `r` and `comment`. With
`"flag": ref` the flag's category and index come first (`SetFlag`, `ResetFlag`, `Branch`).
A flag reference is `"bit:2E7"` (an SNES bit through the translator's ties and the mod's
allocation), `"alloc:2E7"` (the mod's own allocated flag, never a learned tie), a PR flag
`["ScenarioFlag2", 50]`, or a name from the manifest's top-level `flags`.

### A mod's route manifest

Bindings a builder stages itself go in `data/<mod>_event_bindings.json`, read with
`event_bindings.Routes`. It holds `entries` (`source` with `entry`, `map`, `npc`, `kind`, and a
`decision` with the fields above), top-level `patches` and `arrivals` (`{"source": [map, x, y],
"target": {"room", "point_id"}}`) shared by every scene translated through
`Routes.translator(base)`, and named `flags`. `battle_rules` (`{"bit": 56, "until": "bit:2DB"}`)
ends a rule the PR runs from a battle script (`data/snes_native_bits.json`) once a story flag is
set, where the mod's events clear that battle bit for good; `Routes.battle_scripts(translator)`
returns the scripts to ship. `Routes.spawns()`, `owned()`, `rooms(kind)`,
and `retired()` give a builder what to stage, skip, pin and unregister. T-Edition's is `data/ted_event_bindings.json`, staged by
`ted_events.stage_route_spawns` and `ted_quests`.

## Scenes a mod changed only in part (`tools/event_native.py`, 2026-12-24)

A mod's ROM holds the whole event even where it changed one line of it, and a translation of the
whole event loses what only the remaster's scripts do (their own story flags, split rooms, staging).
A builder that wires a mod's event over a script of the remaster's asks first:

    scenes = event_native.Scenes(program, vanilla, make_translator, owned=...)
    kept = scenes.take(entry, vanilla_entry, script, snes_map, room, layer, action)
    ...                             # None: the builder wires its translation, else the trigger keeps its script
    scenes.finish()                 # -> [(name, script, room)] to ship: the changed remaster scripts and what they lead to
    scenes.rows                     # each decision, for the mod's report and tests

- `keep`: only staging differs, the remaster's script stays. `edit`: the mod's steps go into it (another
  line, item or battle in its place, a removed step taken out, added steps in a block with a jump there and
  back). `replace`: the mod rewrote the scene, and `lost` lists the story steps (flags, battles, warps, joins,
  items) that the translation no longer does. A mod keeps the rows and fails its tests on a loss without a
  written reason.
- A mod's new event that goes on with vanilla's is translated up to there: `scenes.native()` is the script it goes
  on with.
- "Ask something before the remaster's innkeeper" needs nothing of its own: a question the mod puts in front
  of vanilla's event is an `edit`, whose "no" goes on in the remaster's script.
- Where the remaster gave an event's two ways two rooms (a town on fire and the same town at peace), the
  room's script tells which way it has, and the mod's change of the other way is left out.
- `tells` knows a remaster script as an event's by a line the event can open with, where the place and the look don't
  say it: a rider the remaster moved, a room of the world the map's doors don't lead from.
- NPCs added for a scene that stayed the remaster's are for nothing: `event_bindings.idle_actors` finds them.
- `snes_maps.own_rooms` keeps an event out of another town's rooms that are only drawn like its own.

**Story fights** (`port_events.story_parties` / `refight`, `port_monster_ext`): a mod can give a boss a new
monster number and leave the event as it was. Vanilla's number is another monster then, and the remaster's
scene, which names its party, fights that one. With `event_formations` in the profile the port makes
a party for each such formation (vanilla's own look, song and escape rule), and `refight` puts it into every script of the
remaster's that starts the old one.

## Mod build integration

An adapter can export `rooms` as a mapping of room names to `(map_group, map_folder)`,
`map_matches(snes_map)` to supply room evidence, and
`make_translator(program, source, decision)` to return a configured `event_translate.Translator`
for the approved source and room. Use the translator for mod dialogue, flags, formations,
entity conventions and entrance code that overlaps native initialization. The batch supplies
the approved arrivals to this translator and its continuations. For a load script that needs
mod-specific handling of timed commands, the adapter can export
`prepare_entrance(source, decision, translated)` and return the adapted PR script.

From an existing builder, call `event_bindings.stage(mod, inventory, manifest, program, ...)`
with its `MagiciteMod`. Its `drafts` callable gets each compiled scene (`event_port.SceneDraft`)
before the blocker check and returns the draft to stage. The automatic binder uses it to make
cosmetic stubs Nops. Existing staged packages and trigger layers are used as the starting
point. If another build owns the native entrance, make its output available through
`package_root` during both review and staging. The Python review API takes a
`RoomAssets(game_data, rooms, package_root=...)` for that purpose. Use the packaged
[headless test workflow](testing.md) to check the approved interaction, story flags
and destination in game.
