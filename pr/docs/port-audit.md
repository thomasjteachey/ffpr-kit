# The offline port audit

`tools/audit` checks a port without starting the game: it reads the port's files, the mod's ROM and, for FF V, runs
the SNES game itself in the emulator. A mod's audit is one command in its repository:

    python -B tools/<mod>_audit.py run            make any missing port, run every audit, exit 1 on a new finding
    python -B tools/<mod>_audit.py run --only NAME --audit lint
    python -B tools/<mod>_audit.py list --severity high
    python -B tools/<mod>_audit.py accept KEY "why"      (or: accept --new "why", every new finding of the last run)

The ports (a randomizer's set of seeds, or a fixed mod's one port) are made once and kept under
`pr/build/audit/seeds` until a tool or data file they are made from changes, so a second run only audits. The report
is `pr/build/audit/report.md` and `report.json`.

## The verdict

Every finding has a key that names the place, not the seed. `pr/data/audit/baseline.json` lists the keys that are
known, each with why. A high or medium finding that isn't listed fails the run; a listed key that no port produces
any more is printed as FIXED until it is taken out. So the list only shrinks by fixing things, and a change that
breaks something new stops at once, while what is already known doesn't block.

A baseline entry that reads "untriaged" was listed by the first run and nobody has looked at it: it is a worklist,
not a decision. Replace the reason when you check one (a real bug: fix it and take the entry out; as intended: say
why).

## The audits

| Audit | Ports | Finds |
|---|---|---|
| `lint` | any | a script jump past the end, a script handed to that no file holds, a line key with no text, an object whose script id has no row; an event package's line (an event's or a person's) with no text; a song, a sound or a sound-driver command an event plays, or an owned map's own song, with nothing in the port; a text in the base translation's own wording (`lint/wording`, against `data/<game>_wording.bin`, hashes of its word runs) |
| `checks.*` | any | a mod's own tests and tools under the same gate: each failing test, each bad line of a generator's log (a step that failed while the run ended 0), a tool's report read by a parser |
| `columns` | fixed FF VI ports | a spell, monster, item, weapon or armor row that kept its template's value where the mod's ROM record differs; which column follows which byte is learned from the vanilla game |
| `effects` (`ff6.spell_effects`) | fixed FF VI ports whose profile names its effect routines | a spell whose ability row, with the plugin's rule for it, does something else than the mod's battle code does with its ROM record; a menu or Reflect bit that disagrees; a plugin rule that isn't the ROM's |
| `native` | event-VM ports | a scene, reward or trigger of the remaster's that still runs beside the mod's events |
| `rooms` | event-VM ports | an SNES map the player can get to that no PR room stands for; a warp with no arrival, or one on another cell; a PR door that leads elsewhere than its SNES exit |
| `rewards` | event-VM ports | a reward slot nothing gives, or that two things give |
| `compare` (`snes`) | FF V event-VM ports | every event a player can start, run on the SNES and on the port's VM: flags, map, fights, gil and rewards that differ, and what the event leaves behind it (`left-*`: party, vehicles, timer, who is hidden, a dark picture) |
| `lasting` (part of `compare`) | the same | such a state that only a later event takes back, and a way for the player to get out with it still on that the SNES doesn't have |

`columns` and `native` report candidates: a porter or a mod may leave something on purpose. `compare` reports facts
about the SNES game (it found that FF V's `gil_add` gives ten times its operand).

`lint` also reports a script's fight (`Encount`) whose party has no row in `monster_party.csv`.

## What an event leaves behind it

An event can set every flag right and still leave the player wrong: a party member who should have gone, a vehicle that
stands where it was, a party nobody sees. Until 2026-12-26 `compare` scored flags, the last map, fights, gil and rewards
only and named the rest beside a flag difference, so such an event passed. Now both sides' states at the event's end are
read and set side by side (`audit/left.py`), each kind its own rule:

| Rule | What | On the SNES (FF V's RAM, `snes_ff5.state`) | Counts as |
|---|---|---|---|
| `left-party` | who is in the party | the four slots at `$0500` (Krile sits in Galuf's) | high |
| `left-riding` | the vehicle the party rides | `$0ADC` | high; low in a room, where the party walks whatever it says |
| `left-vehicles` | where the other vehicles stand | `$0ADD`, 4 bytes each | high |
| `left-timer` | the timer: its event, whether it shows, the frames left | `$0AFB` | high; the frames may differ by the event's own length |
| `left-hidden` | the party isn't drawn | `$0BBD` | high |
| `left-people` | which people of the map are drawn | each object's flags, `$1485` on | medium; info when only a switch did it |
| `left-dark` | the picture is black once its fade is over | `$0B43`, `$0B45` | high; info when the trigger under the party goes on and fades in |
| `left-tint` | a colour stays over the picture | `$0B44`, `$0B46` | medium; info while the port draws no tints (the dialect's `limit`) |

The port's side isn't the game: the offline VM writes down each act of the event that lasts (`vmrun`'s `acts`), and
`left.play` works out what they leave, from the state the SNES run started with. What a PR command does to a state is
`snes_ff5.Facts`, from the porter's own tables (`ff5_events`), so a vehicle or a party call the porter adds is
known there too. What the engine does by itself (a warp lights the picture and draws the people by their switches)
is written once at the top of `left.py`.

What it can't tell, so nothing is said about it:

- **The circle mask** over the picture (`$1690` on) is recorded and not compared: the port draws circles its own way.
- **Tints** are read on the SNES; the port draws none, so each is said and doesn't count.
- **A run that didn't finish** on the SNES (a menu, a choice, a long scene) has no end state: `unrecorded`.
- **Where a run starts.** The recorder always starts on foot, with Bartz, Lenna, Galuf and Faris and a New Game's
  vehicles and flags. An event that takes the party's vehicle away, or one that goes by who is there, is only seen from there.
- **Whether the remaster's commands do what the table says** (that a boarding call boards, that a black fade stays over a
  map change) is the game's to show: the walker or a test batch.

### States that last (`lasting`)

Most of the Worlds Collide port's bugs were a state one scene set and a later scene undid, carried out of the stretch
between the two (`tools/wc_state_audit.py` is that mod's own list). `audit/lasting.py` is the rule for any event-VM port. For each event
whose run in the port leaves part of the party behind, a vehicle on no map, a timer, or the party or the picture
unseen, it walks from the map the event ends on, through the exits and through every event that doesn't take the state
back, and looks for a way to a world map: walking out, the Warp spell on a map where it works, an item whose use
runs an event (Career Day's WarpShard, the package's `item_events`, with the maps that refuse it).

- `way-out` (high): the player can get out in the port and not on the SNES. The remaster has its own say on where Warp works
  (`map.csv`'s `moving_availability`; the SNES has a bit in the map's properties), so this is where the two can part.
- `as-snes` (info): the SNES has a way out as well. The mod's own doing; read it when a player reports such a state.

A party or a vehicle that no event near gives back isn't a stretch, but the story moving on, and isn't listed. The walk ignores the
flags an event needs and the walls in a room, so "no way out" is sure and a way out is a place to look at.

`tests/test_audit_left.py` holds the check to its job: a made-up port that leaves everything right passes, and each undo or party
change taken out of it makes the audit command end with 1.

### The records

A record (`compare.record_path`) now also keeps the RAM the states are read from (`snes_ff5.WINDOWS`), raw, so a later reading of
it needs no new recording. `snes_ff5.VERSION` is in the file's name (`<key>.v2.json`): a checkout with an older recorder goes
on using its own files in the shared folder. Raise it when `WINDOWS` changes.

## Wiring a mod

    PROFILE = gate.Profile("my-mod", __file__, PR, SEEDS, make, open_port,
                           audits={"lint": lint.run, "tests": checks.unittests("tests", "tests.test_mod", cwd=PR, once=True)},
                           depends=[(folder, lambda name: name.endswith(".py"))])
    if __name__ == "__main__":
        sys.exit(gate.main(PROFILE))

`make(spec, dest)` writes one port into `dest` (or `dest/port`) with whatever belongs beside it (`*_seed.json`, a
log); `open_port(folder)` returns a `model.Port`, with `under=[...]` for a randomizer's static part. `ff6.make_port`
ports a fixed FF VI mod and writes what `columns` reads. The profiles in the mod repositories are the examples:
`cd_audit.py` (Career Day), `wc_audit.py`, `bc_audit.py`, `bnw_audit.py`, `ted_port_audit.py`.

## In the train

`data/regress.json` (the workshop) runs a mod's audit as the last step of its seed check, in a checkout of the mod
with the kit under test as `kit/`: exit 1 fails that mod. A checkout without the tool, or with a kit from before this
package, skips the step. Career Day keeps its SNES records in `build/career-day/audit-snes` (`compare.run(cache=)`),
which every checkout shares: a record is named by a digest of all it depends on.

## The walker

Some candidates only the game can settle: whether a script of the remaster's that still stands in an owned room
really gives its reward from a ported game's story state, whether the object on an unfired trigger's cell does the
mod's event anyway, where a warp really lands. The walker plays them, many to a launch, and its verdicts go back
into the gate.

    python -B tools/cd_audit.py walk [--only NAME ...] [--machine laptop+cd] [--limit N] [--dry] [--event N ...]
    python -B tools/cd_audit.py walk --starts [STATE ...] [--event N ...]      (see "Start states")

That one command, port by port: runs the audits, takes every high or medium finding that has no evidence yet,
records the SNES events the cases are set against, builds the host DLL from this kit (`kit.py build-all --only
battleoptions-ff5@main --kit-src`), writes a `test_batch.py` batch, runs it on a test machine (the workshop's
`remote_batch.py`), reads the records out of the run logs and writes `data/audit/walker.json`. The next `run` reads
that file. A later port only plays what the earlier ones left open: most findings are the base's, the same in every
seed. It needs the maintainer's workshop (`--workshop`, or `PRKIT_WORKSHOP`): the runner, the test machines and the
host build are there.

A launch installs the audited port itself (the seed folder's `port/`, a Magicite folder) on Extra Options' FF V
build, which hosts the event VM, so the game plays the files the audit read and no seed is made in the game. Then a
New Game of the port, and one case after another.

| Case | From | What is played | Harmless when |
|---|---|---|---|
| `live` | `native/live-reward`, `live-scene` | the object's action, as talking to it or stepping on it asks | the game gives nothing, fights nothing, goes nowhere (the object isn't on the field, its script ends at once, or the router gives it to the mod's event) |
| `enter` | `native/entry-scene` | the room is entered | the same |
| `unfired` | `native/unfired` with a PR object on the cell (the finding's `objects`: a script, a line, a door) | that object's action | the game leaves what the SNES record of the trigger's event leaves (of its case list's events, the one that does the most: `walker.target_event`) |
| `look` | `native/unfired` with nothing on the cell | the room is loaded and the objects within 2 cells listed | never: the record is the evidence that nothing answers there |
| `routed` | a `snes` difference on a routed trigger, `--event N` or `--trigger M:X,Y` | its PR object's action, or for a step trigger answered by cell one step onto the cell, from the flags the SNES run started with | the game agrees with the SNES |

`--event N` plays an SNES event whether a finding names it or not (from the trigger `compare` starts it at) and
prints what the game did beside the verdict: the way to look at one event in the game. `--trigger M:X,Y` (or
`@FILE`, a JSON list of `[map, x, y]`) plays the trigger at that cell of SNES map M, whatever answers it, against the
event of its case list that does the most: the proof that a trigger the port answers itself starts in the game.

The game's side is the harness command `snesev walk` (`PrKit/Events/SnesEventWalker.cs`):

    snesev walk base                                   the story state every case starts from (after New Game)
    snesev walk start ID MAP POINT SNESMAP e<entity>|c<x>,<y>|enter [bits=HEX] [set=+N,-N] [face=D] [secs=N] [near=X,Y]
                      [party=ID,..] [down=ID,..] [leader=ID] [keep]
    snesev walk status                                 "walk ID: <phase>", then "walk done ID | line; line; ..."

A case puts the game back (a fight ended, a scene ended, the remaster's story and chest flags, the party, the bag,
the gil and the VM's bits as `base` had them, or `bits`), then sets what the trigger's own case list asks (`set`:
flags; `face`: the way the party faces; `walker.conditions`: the SNES recorder calls an event itself, the game goes
through the list, so the case's flags are set and one flag of each case before it is turned the other way), loads
the room (`SNESMAP` says which SNES map it stands for), waits for the room's own
script and the mod's entrance event, takes a picture of the state, asks the object's action, runs the scene to its
end (messages skipped, action pressed for windows, fights ended), takes a second picture. The record is what
differs, in the SNES recorder's lines (`bit +1F`, `item C N` by content id, `gil N`, `job +J`, `battle`, `stuck`)
plus the game's own (`routed ...` or `own ...`, `absent`, `prflag +2:17`, `map M X Y`, `script NAME`, `near ...`,
`here N owned|unowned`: the SNES map the router says the room it ended in stands for),
so `walker.against_snes` compares it with `compare.shape` of the SNES record: fights, what was given, gil, the map
the party ends on (the PR room must stand for the SNES map, and the router must be on it), and the flags any of the
port's case lists goes by.

The SNES names a map by the id it loads under. In FF V a map's properties start with that id, and ten maps of the
original game load under another's (the Pyramid of Moore's rooms, 322): their event triggers and NPCs are that
map's, only their exits are their own (`ff5_events.Rom.loads_as`; the package lists them as `loads_as`, and gives
each the triggers of the id it loads under). `compare` and the walker read the SNES's map through that table, and
`native` reports such a map's triggers once, under the map whose they are.

Evidence is kept per finding with a digest of the finding as the audit words it (its key, text and detail). While
the digest matches, a harmless finding leaves the report (one `walker/harmless` info line counts them) and a
confirmed one is high, with what was seen after `WALKED`. When the port, the script or the event changes the
finding's words, the evidence counts for nothing and the finding is a candidate again: walk it again. The digest is
the finding's, not the whole port's, so a kit change that leaves a finding alone doesn't ask for a new walk. Two
ports can word one finding two ways (a legacy seed's events aren't the website's): the entry keeps each wording's
evidence (`others`), and each port's finding is judged by its own.

A `c<x>,<y>` target is a step trigger the router answers by cell, and an `e<entity>` target that is an object the party
steps on (not one it talks to) is played the same way: the party is put on a cell beside it that it can walk from (each
side in turn: a door lets the party in from one only) and the direction key is held until it stands on the cell, so the
game itself starts the router (`routed map N: step on (x,y) -> ...`, `... tile (x,y) object ...`). It has to be a real
step: the game asks for an object's action in `EventProcedure.RequestEntityAction` when the player talks to it and in
`ReuqestAction` when the party steps on it, and until 2026-12-24 the router hooked the first alone, which a walker that
asked by hand never showed (`snesev talk e<entity>` asks by hand still: no proof of a step). `placed` before `routed`
says no side let the party in and the router was asked for the cell. `own nothing answers` is a step no event took, `own action started`
one the remaster's own object took, `stuck the party can't step on the cell` a cell the room's collision closes.

What the walker can't do: it starts every case from a New Game's story state (or that one with another party, "Start
states" below), so a script that needs a later state is `absent` or ends at once (the same state a ported game is in unless one of the remaster's own scenes ran); the
party stands on the object's own cell; a question is answered with its first choice; jobs, spells and abilities
gained by one case stay for the next (the party, the bag and the gil are put back). A scene that leaves the field in
its own state with nothing running is `stuck the field's state is Event`, and ends at the next case's room load.

A run of one port: about 90 s to launch, install and start a New Game, then 4-6 s for a case that only loads a room
(`look`, `enter`, an object that isn't there) and 6-30 s for one that plays a scene or a fight (a scripted fight is
about 17 s; a battle its own script holds is ended by force after 20 s); 150 cases to a launch by default
(`--per-launch`). Career Day's first seed, 2026-12-24: 202 cases in two launches, 36 and 7 minutes (2,075 s of
cases), and 57 cases in one 15-minute launch when the audit's list changed; the other seeds add only the findings
they word differently (9 for a legacy seed, one to three for a website seed). The command also waits for the test
machine, which other runs may hold: the seconds it prints include that wait.

With a fight in it, a case is held to what the event's own commands give: what the two games' fights drop or teach
differs and isn't the event's. A fight ended by force counts against a case only when something the SNES leaves is
missing.

Two NPCs on one cell are story variants, one shown at a time. A `routed` case takes the one whose case list holds
the event and sets the show flags that way (`walker.shown`: its own on, the others of the cell off), because the
router gives the cell's talk to the first NPC shown.

### Start states

Most scenes that broke in a finished port broke for the party the player brought, not for the scene: one that waits
for somebody who left, adds a fifth member or takes away somebody who was never there. A New Game's party shows none of
that, so `walk --starts` plays the scenes that can depend on who is there from the parties a player can really bring.
It is a module of the game's (`Profile.party`; FF V: `tools/audit/party_ff5.py`), read from the package:

- **The scenes** (`scenes`): every event a trigger starts that adds or removes a character, moves, shows or hides one's
  figure (by the figures the package names on that map), or asks or changes something of one by number (HP, MP, a
  status, their data, a name). What an event does decides, not what the story says it is about.
- **The parties** (`parties`): from a New Game, every party scene whose trigger's flags can stand is run on the party
  until nothing new comes out, in any order, because the order of a seed's checks is open. That gives each party with
  the shortest way to it, and for each party scene the parties it can meet. A party nothing makes is never played.
- **The plays** (`plays`), each a start state's name and its scenes:

| State | Party | Scenes |
|---|---|---|
| `full` | the New Game's | all of them: what the others are held to |
| `krile` | Krile where Galuf was | all but the party scenes she can't meet |
| `trio` | Faris away (asleep at Tule's inn), Bartz knocked out, Lenna walking for the party | the same |
| `tower-NNN` | a part of the party alone in the Fork Tower | the tower's |
| `chainN`, `chainN-krile` | whatever the scene before left | the party scenes one after another on the way to each party and back, with nothing put back between |

`party=` puts a party together the way the port's own scenes do (Krile through the change that makes Galuf's record
hers), `down=` knocks out, `leader=` picks who walks, and `keep` starts a case from what the last one left: no story
state, party or flags put back. A chain is never split between launches. The record gains `members 1,2,5,4` (who is
there, in order), `placeless N` (with the player, in no place of the party), `down N` and `up N`, `cell X,Y`, and the
first `[Error` line the game logged while the case ran.

The SNES record of a start (`party_ff5.records`) comes from the same recorder: the start's own event commands (B7, BB)
run behind the New Game's, the scenes before it run in their order, then the scene itself. One with a fight stands in
a chain with its party and flag commands alone. The verdict is `against_snes`'s with three more questions: is the same
party there in the same order, are the same members knocked out, and does the party end on the same cell as it does
from `full` (the SNES doesn't care who walks in front). Evidence is kept as `start/<state>/event:<N>`.

`--only DIR` takes a port folder as it is (one made before a fix, to see its fault again), kept out of the evidence;
`--dll FILE` takes a host build made already; `--logs FILE ...` judges the run logs of the same cases again without
playing them. All of a seed's starts: about 600 cases. Name the states to queue them one by one (`--starts full`, then
`--starts krile`, ...): each is a batch of its own, and other runs get the machine in between.

**A scene that names no character isn't on the list.** A line somebody of the party speaks is only text in both games:
it shows with or without them. The ending isn't either: its fights, scenes, credits and closing pictures run for minutes
and end on the title screen, so it is played on its own, to the title, from a party with Galuf and from one with Krile.

Before the walker, `native` cuts its own list: a trigger or NPC the mod left exactly as the original game has it
(the same cell, case list and events, byte for byte: `ff5_events.vanilla_triggers`, from the two ROMs) is
`unfired-vanilla`, info, unless it sets a flag one of the mod's own case lists goes by. The port carries the mod,
not the original game: there the remaster plays its own version of the place, as in a map the mod didn't change.

## The remaster's own events in a room the mod owns

The event router runs the mod's event for a PR object the package ties to an SNES trigger, and the remaster's own
script for every other object. In a room that stands for a map the mod changed, that script can give a vanilla
reward or start a fight or scene the mod took out. The porter settles each such object by rule, from the mod's ROM
tables and the remaster's scripts. The rules are game-free (`tools/snes_native_scripts.py` and the front end,
`snes_event_common.FrontEnd`); a game gives them its ROM reader and its data (FF V: `ff5_events`, `data/ff5_*`), and a
mod gives nothing but its ROM:

1. **The right pair.** `data/ff5_room_pairs.json` corrects the tile alignment where the objects say otherwise: the
   NPCs, triggers and exits of the map against what stands on those cells in the room. A map whose parts the remaster
   moved apart gets one offset per part, with the SNES cells each takes (`parts` in the package's room row).
2. **Only rooms the map uses.** Maps that share a layout share its alignment; `FrontEnd.rooms_in_use` leaves a room to the maps
   that have something in it, or the port owns the room for a map that never shows it.
3. **Every copy of an object.** The remaster has one object per story layout, and lays some scripts over more cells
   than the SNES does: all of them are tied to the trigger (`snes_event_common.story_copies`).
4. **What is left is cut.** An object with no trigger whose script is a "reward" or a "scene"
   (`data/<game>_script_weights.json`, written by `python -m audit.prscript weights <game>` from `tools/`) goes in the
   room row's `cut` (`NativeScripts.cut_objects`), and the router starts nothing for it. Left alone: chests (the chest tables decide those), an object on one
   of the map's exits, one parked off the room, and the world maps.

   A person of the original game's whom the mod took off the map is hidden in the room (the row's `gone`,
   `NativeScripts.left_behind`). FF V's Exdeath stands on the cell that starts his fight; Career Day's map doesn't have him,
   and while the remaster's figure stood there nobody could finish the game. `native/unfired` lists a step trigger with
   such a figure on its cell.
5. **Maps the mod left alone can still be the port's.** One whose own objects give, fight or play a scene by the
   remaster's story flags (`NativeScripts.flag_driven`: a port sets those only where the mod's bits say so), and one an event of an
   owned map warps the party onto a step trigger of (`NativeScripts.landed_on`: FF V's Fork Tower sets each half of the party up
   there). On the SNES the trigger under an arriving party runs; `SnesEventRouter.EventDone` runs it when the event
   that warped is over and the party still stands on the cell.
6. **Walls and switches.** An event that changes the map's tiles can't show it in a PR room, whose walls are objects
   with scripts of their own. Where the tied object's script only shows such a change, its fight apart (`"shows"` in
   the weights file), the room row's `shows` names it (`NativeScripts.room_changes`) for those events and the router starts it once the event is
   over. A script whose fight the mod took out runs from after the fight. Scripts that also move the party
   are left out: the event moves the party already.

`native` judges each SNES map of a room by its own ties and cuts, so a finding means the package leaves a script
running. After a remaster update, or when `prscript.weight` changes, write the weights again.

## Triggers the port answers itself

`native/unfired` was Career Day's largest class: the router starts an SNES event only from a PR object tied to its
trigger, and a mod puts triggers and NPCs where the remaster has nothing. The FF V package now answers them
(`snes_event_common.FrontEnd.answer`, any game's; FF V's wiring is `ff5_events._answer_untied`; by the rule `FrontEnd.unanswered` shares with the audit: the mod's own, or the
original game's with an event that writes a flag the mod's case lists go by), room by room:

| What | In the package | In the game |
|---|---|---|
| a step trigger, cell inside the room | the room's `steps`: `[x, y, entry]` | `SnesEventRouter.Stepped`: the party stepped onto the cell and the game's own checks of it are done (`FieldCellEntry`) |
| a door of the remaster's on that cell | also a `triggers` row with an eighth column 1 (pass) | the trigger's event runs in the door's place; the door opens when the case list runs none |
| an NPC with a scripted object of the remaster's on its cell or beside it (a crystal shard, a sealed weapon, a piano) | a `triggers` row for that object with an eighth column 3 (stand-in) | the mod's event while the SNES NPC's own switch is set; nothing once it is off (the object's own script never runs) |
| an NPC a scene-actor match gave a PR entity | a `triggers` row for that entity with an eighth column 2 (gated) | the entity's talk while the SNES NPC's own switch is set; the remaster's own otherwise |
| any other NPC | an NPC object of the port's own (`added`, entities 9000+), on the NPC record's cell, with the PR look of its SNES sprite (none known: the look of the SNES's unseen NPCs) | shown while the room stands for the map and the NPC's switch is set |

One PR object can stand for several of these (an NPC and the step cell before it, story variants, neighbouring cells the
remaster made one object). The router takes the one whose case list runs an event now, and among several the step cell
the party stands on (`SnesEventRouter.Pick`).

An object only stands for a trigger where the player can meet it. The remaster keeps many of a room's objects on story
layouts (`ev_*.json`) which the room's load script adds, or hides, by its own scenario flags, and a port sets none of
those but the package's `native_flags`. `tools/room_layouts.py` (`Layouts`, any game's) walks the load script under the
flags a port leaves and says for each object whether it can be on the field and whether it can be missing. A trigger
whose every object can be missing is answered as in the table too, whoever's trigger it is: a step cell, or an NPC with
the missing object's look. Where the object does come, it wins: `SnesEventRouter.Stepped` leaves the cell to it, and the
port's NPC stays hidden. An object beside a step cell that only shows the event's change of the room has the eighth
column 4 (beside) and takes nothing from the cell. The audit reads the same `Layouts` (`Port.met`), so a trigger tied
only to objects that never come is `native/unfired`. (Career Day: 190 of 1,312 tied triggers, 21 of them fights.)

What stays `native/unfired` after that is a cell no room of the map draws (a map with no PR room, or a part of it
the rooms leave out): the alignment's business, not a trigger's. For FF V that is `data/ff5_room_pairs.json`: a pair is
an SNES map, a PR room and the offset between them, found by the exits, arrivals and doors the two share (`pairs`
before the twins are looked for, `after` once they are). A room that draws several parts of a map, or a part across the
edge the SNES map wraps at, names the cells of each part. An NPC whose show switch a new game leaves clear and no event
sets is never seen on the SNES, so the audit doesn't list it (`Events.written_bits`).

A mod's own code can also give one trigger or NPC a case list of its own instead of moving the trigger. FF V's reader
finds those lists where the hook swaps them in (`ff5_mod_code._spot_lists`: `cond_overrides` for a step trigger,
`npc_overrides` for talking to an NPC), appends them to the game's own and points the trigger or the NPC at them. The
NPC keeps the show switch of its own script (`npc_switch`). The package lists both under the same names.

## Known gaps

- Beyond Chaos's `tests/test_bc_events.py` runs its scripts in Worlds Collide's `tests/test_wc.py` script machine, so
  it only runs in the workshop; its audit leaves it out.
- `compare` is FF V only. An FF IV or FF VI event-VM port needs its own recorder (`snes_ff5.py` is the pattern: a
  scratch start that runs one event, the RAM it changed, `state()` and `Facts` for what it leaves). `left.py` and
  `lasting.py` are any game's.
- Only the walker plays the game, and only FF V event-VM candidates (`native`, `snes`): `columns` lists
  candidates, and a choice is answered one way.
