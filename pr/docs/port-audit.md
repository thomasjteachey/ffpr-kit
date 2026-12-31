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

What only shows when both games are played, stop by stop, is the duet's: `docs/duet.md`.

## The verdict

Every finding has a key that names the place, not the seed. `pr/data/audit/baseline.json` lists the keys that are
known, each with why. A high or medium finding that isn't listed fails the run; a listed key that no port produces
any more is printed as FIXED until it is taken out. So the list only shrinks by fixing things, and a change that
breaks something new stops at once, while what is already known doesn't block.

A baseline entry that reads "untriaged" was listed by the first run and nobody has looked at it: it is a worklist,
not a decision. Replace the reason when you check one (a real bug: fix it and take the entry out; as intended: say
why). Every run says how many there are and shows the first ones (`NOBODY LOOKED`), and `accept` takes such a reason for
no high finding.

## The audits

| Audit | Ports | Finds |
|---|---|---|
| `lint` | any | a script jump past the end, a script handed to that no file holds, a line key with no text, an object whose script id has no row; an event package's line (an event's or a person's) with no text; a song, a sound or a sound-driver command an event plays, or an owned map's own song, with nothing in the port; a text in the base translation's own wording (`lint/wording`, against `data/<game>_wording.bin`, hashes of its word runs) |
| `checks.*` | any | a mod's own tests and tools under the same gate: each failing test, each bad line of a generator's log (a step that failed while the run ended 0), a tool's report read by a parser |
| `columns` | fixed FF VI ports | a spell, monster, item, weapon or armor row that kept its template's value where the mod's ROM record differs; which column follows which byte is learned from the vanilla game |
| `effects` (`ff6.spell_effects`) | fixed FF VI ports whose profile names its effect routines | a spell whose ability row, with the plugin's rule for it, does something else than the mod's battle code does with its ROM record; a menu or Reflect bit that disagrees; a plugin rule that isn't the ROM's |
| `damage` (`ff6.damage`) | FF VI ports with the mod's ROM | an attack whose damage or healing isn't what the mod's own battle code makes of it: the ROM's code is run for both ([rom-judge.md](rom-judge.md)). It needs no word from the mod, so it also finds what `effects`' tables have wrong |
| `damage` (`ff5.damage`) | FF V ports with the seed's ROM and the plain game's | a weapon, piece of armor, monster, spell, item or job command that fights otherwise than on the seed's ROM: numbers, strikes, hit chances, statuses, stats |
| `native` | event-VM ports | a scene, reward or trigger of the remaster's that still runs beside the mod's events |
| `rooms` | event-VM ports | an SNES map the player can get to that no PR room stands for; a warp with no arrival, or one on another cell; a PR door that leads elsewhere than its SNES exit |
| `rewards` | event-VM ports | a reward slot nothing gives, or that two things give |
| `compare` (`snes`) | FF V event-VM ports | every event a trigger, a timer or an item starts, every way it can go, run on the SNES and on the port's VM: flags, map, fights, gil, rewards, questions and a game that is over that differ, what the event leaves behind it (`left-*`: party, vehicles, timer, who is hidden, a dark picture), and an event nobody could compare (`unrecorded`) |
| `lasting` (part of `compare`) | the same | such a state that only a later event takes back, and a way for the player to get out with it still on that the SNES doesn't have |

`columns` and `native` report candidates: a porter or a mod may leave something on purpose. `compare` reports facts
about the SNES game (it found that FF V's `gil_add` gives ten times its operand).

`lint` also reports a script's fight (`Encount`) whose party has no row in `monster_party.csv`, a payment (`RemoveGil`,
`SetGilTag`) whose product group no row of `product.csv` is in, and an item no `content.csv` row has.

And three things of the tables that a player meets as a dead command or an empty room: `gear` (a character starts with
something its slot doesn't take, so the slot is missing and its lookups throw in the first fight), `learns` (a character
learns an ability by level and has no command that lists it), `battles` (a room with monsters whose steps don't count
down: `subtract_steps` 0).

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

## Every way an event goes

The recorder plays an event as a player would, with what the event waits for given to it (`snes_ff5.Hands`), and the
offline VM is given the same. One way to play one event is a `snes_ff5.Play`:

- **answers**: a yes/no question (`F0`), an inn's offer (`AD`) and the name a mod's own command asks for (`name_check`: the name
  it compares, or the one that is there). The first run takes the first answer to everything; the port's run says how many
  questions came, and each is then played the other way too, with what is asked behind it.
- **draw**: the number every random draw (`F1`) of the event gives, one play for each it can give.
- **gil**: what the party has: a new game's, and enough for an inn that asks more.

A shop is left without buying. An event runs until it ends, stands still at one command for `STILL` frames or takes `BUDGET`
of them; one that ends the game (the credits, a game over) is `over` there. The baseline's key of a play other than the
plain one has the play behind the event: `snes/flags/event:<digest>-a1` (answered no), `-d2` (each draw 2), `-a0-g50500`
(yes, with 50500 gil).

**An event that isn't compared fails the run**: `unrecorded`, high, with the command the SNES run stood at. First teach the
recorder to get past it. Where it can't, play the event in the game (`walk --event N`), judge it against its own
commands, and put the key in the baseline with why the recorder can't and what the game showed. An event with more
than `MOST` ways is said the same way.

A long shown timer is the remaster's own in FF V (`ff5_events.TIME_UP`), and its script stands in for the event: the VM's run
isn't what plays there. That script is read instead, for the one thing those events do: the game is over at its end.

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
- **Every mix of answers and draws at once.** An event with two draws gets the same number for both.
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
it needs no new recording. `snes_ff5.VERSION` is in the file's name (`<key>.v3.json`, with the play behind the key:
`<key>-a1.v3.json`): a checkout with an older recorder goes on using its own files in the shared folder. Raise it when `WINDOWS`
or what the recorder does changes. `FINISHED` is the oldest version whose finished, plain plays are still good (`compare.kept`),
so teaching the recorder more doesn't cost every event again.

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

`--event N[:ANSWERS]` plays an SNES event whether a finding names it or not (from the trigger `compare` starts it at) and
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
party stands on the object's own cell; a question is answered with its first choice unless the case says otherwise (a
finding behind another answer, or `--event 166:1`: event 166, answered no; the answer is given to the VM, the game's own
window isn't pressed); jobs, spells and abilities
gained by one case stay for the next (the party, the bag and the gil are put back). A scene that leaves the field in
its own state with nothing running is `stuck the field's state is Event`, and ends at the next case's room load. `stuck the
interpreter never let go of <script>` is a script whose end failed inside the game (FF V: nobody in the place of the one
who walks for the party): the game takes no script after it, so the walker frees it for the next case.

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
| `walks-N` | the fullest one the scene can meet, with character N walking for it | each scene that sends N away (or puts Krile in Galuf's place) |
| `chainN`, `chainN-krile` | whatever the scene before left | the party scenes one after another on the way to each party and back, with nothing put back between |

`party=` puts a party together the way the port's own scenes do: New Game's four in their places, Krile through the
change that makes Galuf's record hers, then whoever is away leaves and their place stays empty. `down=` knocks out,
`leader=` picks who walks, and `keep` starts a case from what the last one left: no story state, party or flags put
back. The party is level 60 in these runs: a member alone at level 1 falls to a boss's first blow, and the case then says
that the game was over before the event was. A chain is never split between launches. A party that can't be put back between two cases ends the case as
`walk error`, not as a result. The record gains `members 1,2,5,4` (who is
there, in order), `placeless N` (with the player, in no place of the party), `down N` and `up N`, `cell X,Y`, and the
first `[Error` line the game logged while the case ran.

The SNES record of a start (`party_ff5.records`) comes from the same recorder: the start's own event commands (B7, BB)
run behind the New Game's, the scenes before it run in their order, then the scene itself. One with a fight stands in
a chain with its party and flag commands alone. The verdict is `against_snes`'s with three more questions: is the same
party there in the same order, are the same members knocked out, and does the party end on the same cell as it does
from `full` (the SNES doesn't care who walks in front; one step to the side is the way in, no difference). A scene
whose last warp leaves the party on another step trigger starts that one at once, on the SNES and in the game
(`party_ff5.goes_on`): both events are run for the record. Evidence is kept as `start/<state>/event:<N>`.

**An end on another cell, often off the map (`86,-32`), is the figure of whoever walks.** A script of the remaster moves
the party's figures, one per member there when it starts, and at its end the party stands where the figure of whoever
walks for it stands. That figure is also the character's own (`-2` is Lenna's), so a scene that sends her aside takes the
party with her when she walks; and somebody who takes over in the middle of a script has a figure nobody placed. FF V's
`PartyPlaces.cs` lets the first member walk in such a scene (the SNES's party is Bartz there) and places whoever takes
over; a game whose player can't pick who walks has neither fault.

`--only DIR` takes a port folder as it is (one made before a fix, to see its fault again), kept out of the evidence;
`--blind` plays without a graphics device, faster on a machine that other runs share (a second of game time takes 60
frames, and with graphics three games at once draw 10 to 45): the way to play these, since nothing here is judged by a
picture. Leave the clock at the runner's own: at `turbo 3` a New Game never loads its first map, and the game's white
flash (`Flash`) never ends, so its scene never does.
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

## The fight runner

The walker ends every battle itself: it asks what an event leaves, not whether its fight can be won. A form that never
follows, a part that stays invisible, a battle script that holds the end, a reward that comes twice all pass it.
`tools/audit/fights.py` plays the same cases from the same triggers and leaves the battle alone.

    python -B tools/cd_fights.py [--only SEED ...] [--fight KEY ...] [--whole N] [--beside SEED ...] [--every]
                                 [--machine laptop+cd]
    python -B tools/cd_fights.py --flee [--fight KEY ...]              the party runs, wherever it may
    python -B tools/cd_fights.py --lose --fight KEY ...                it falls: one launch per fight, then a New Game
    python -B tools/cd_fights.py --only SEED --read RUN.log ...        judge a run's log again
    python -B tools/cd_fights.py --data [--only SEED ...]              no game: the monsters' data against the seed's ROM

- **What it plays**: each event a trigger, an item or the New Game starts that fights (events that do the same count
  once, `--every` plays them all), a battle group's rarer formation as a case of its own, every monster-in-a-box, and
  the rarer formation of a box (`box:ROOM:eN:second`: put straight into a battle). The first `--whole` seeds in full; a later seed only the
  line-ups no earlier one had, since its porter and its battle scripts are the same. `--beside SEED` names seeds
  played before: only what they don't have.
- **How**: the mod's script gives the party (Career Day: four of level 99, a Ragnarok each). They fight by auto battle
  under `keepalive fit`, the frame clock at `turbo 4`. The monsters keep their own HP and nothing ends the battle but
  the game. An event the game doesn't come back from (the last fight, its ending) is the last of its launch, played to
  the end of the battle. When the party's blows have hurt nobody for 40 s of the game (three images of a monster, where
  only a hit on all three counts), it makes one attack on everybody; the record's `all` counts them. After three of
  those (Omega dodges nearly every blow), after three monsters raised by another (Purobolos), and in a battle a monster begins again (`Restart`: Omniscient, at any blow of
  a weapon), the party fights on with that attack alone. It leaves the monsters room for a turn between two of
  them: one that is down falls, or takes its next form, in a turn of its own (the Sandworm's holes).
- **Where a case starts**: from its trigger as the walker does, except that a step trigger whose object is an NPC's too
  (the floor before one who asks first: Ramuh) is stepped on (`fights.by_cell`), a question with the fight behind "no"
  is answered so (`says_no`), and a fight a countdown starts is waited for after its event (`on_a_clock`). A fight that
  only begins under a party standing there once another event is over (Ramuh's, after the scene with his statue) is
  started by that one: the mod's script names the two and the answers (`after=`), and the walker's word `then` lets the
  second follow. A fight on board a vehicle comes last in its launch, with `fixture dismount` behind it (`aboard`).
- **Running away** (`--flee`) holds the two escape keys: the game's own `SetIsAEscape` does nothing. Only fights the
  port lets a party run from are played, and a chest whose guard was run from has to stay shut. **A loss** (`--lose`)
  is a launch of its own, since the game goes to its Game Over menu: the runner lets it stand for 15 s,
  answers "Return to Title" (`fights menu title`; `load` takes the last save), and starts a New Game. Nothing of the event
  may play on after the loss, and the New Game has to come through its opening.
- **A fight that hangs** is ended by force when the next case starts, its end written down as "Held", so the launch
  goes on. A case behind it that still got no battle is played again in a new launch (`fights.held_up`, at most
  `TURNS` batches). The walker's limit per case is `SECONDS`; its wait in the batch must
  stay longer, or a walk still under way refuses the next cases.
- **What it writes down**: the harness's `fights` (`PrKit/HarnessFights.cs`) puts a `[fight] {json}` line in the log
  per battle: the line-ups in order, how long a living monster went undrawn or stood off the picture, the battle
  scripts and phases, the end, what the victory window counts up, the game's seconds. `film ... each fight \d+ form`
  takes one picture per line-up, on one sheet per fight. `fights step` then walks the party a cell
  and waits until what that sets off (a way out of the room) is over. The walker puts the party on the one it talks to,
  who can stand in a wall: there the step is tried from the cells within two of it, and the line says so.
- **Two floors in one room**: each has walls of its own, and the party keeps the floor of the way in it came by. The
  walker takes it to the floor of the case's trigger (`floor GroundLayer to UpperLayer` in the record), for a trigger
  without an object to the floor whose walls let somebody step on it (Istory Falls); `snesev floor
  [upper|ground|bottom]` reads it, with the objects near it, or sets it. `snesev walkable` knows people and objects only,
  not walls; `snesev steps X Y` tells from which sides the walls let the party onto a cell (the game's own route
  search), and the walker steps onto a trigger from such a side. `hold=N` keeps the direction pressed for N frames, as
  a player's thumb does: the party has to stay with the scene.
- **A fight left to chance** (the Gil Cave's turtle: a step in eight): `draws=` in the mod's script gives the event's
  random draws in order, and the walker's word `draw=N,N` hands them to the event VM. A boss who must be talked to and
  also owns the step before him (an NPC trigger of that object itself) is talked to.
- **What is a fault** (`fights.judge`): another party or other monsters than the port's; a living monster undrawn or
  off the picture for 5 s (Pantera splits in 4; one just raised has 12 s: its HP is back before the raise is shown); an end other than a win; the event's end against the SNES's record of it
  (`walker.against_snes`); a reward that came more than once; more EXP than all its monsters are worth together (one
  its friends raise again pays once); a party that can't walk afterwards, or can't leave the
  cell it stepped on.
- **What a picture can't show**: a boss's stats. `--data` runs the column audit (`tools/audit/ff5.py`) over the seeds'
  monsters: the first port kept the game's attack count on 79 of a seed's bosses, and nobody had noticed.
- **Results**: `build/audit/fights/results.json`, `fights.md` (the table), `shots/<seed>/<case>.png`.

## The story run

The walker and the fight runner start each case from a state of their own. What an earlier scene leaves behind (a member
missing, a vehicle on the wrong shore, a song, a dark screen, a door shut from the inside) only shows when nothing is put
back. `tools/audit/story.py` plays one seed from New Game to its end, in an order a player can follow, as one game: the
party, the items, the flags, the vehicles and the story carry over, and it loads no save but its own.

It skips the walking. At each stop `snesev play` (plugin/PrKit/Events/SnesEventStory.cs) puts the party on a cell beside the
target and then takes the last step, or turns and presses the action key, for real: the game itself starts the event, opens the
door, boards the ship. Maps are changed only that way. The stops of a leg are lines of a route file (the grammar is at the top
of story.py):

    leg wind The Wind Shrine
    ride
    fly182,53
    land
    c182,52 -> 202
    c14,12 side=below -> fight, key Bracelet

A target is a cell to step on or to press the action key at (`c`), an object (`e`), or a vehicle's move: `ride` boards the one
that stands on this map, `fly` steers it to a cell, `climb` takes it up with the action key (to a ruin in the sky, or off the sea),
`land` leaves it, or puts it on the water. A room of several floors is entered on the floor a way leads from: the record says
"floor X to Y" where the party had to change floors first, so the stairs between are part of the walking the run doesn't show.
`side=below` picks the side to stand on.

What stands after the arrow must come of the stop; a fight, a change of the party or a map it doesn't name is a fault, and so
are a screen left dark, a hidden player, a battle that doesn't end in a win, a monster that stands undrawn, and an error line.

**The way.** Each record says how many steps the game's own route search (the one a tap on the field walks by) needs from where
the last scene left the party to where the stop starts. "way none" is listed for a look: the party may be shut in, or a bridge or
a stair fools the search. `snesev way X,Y ...` asks it for any cell. What a run can't show is the walk itself: write the steps
out by hand (one `c` stop a cell) where the path is what may be wrong.

**Its saves.** Each leg ends with a picture and a save made on the field (`save SLOT`). A test run never writes the save folder;
this one has a sandbox of its own (`savesandbox=<dir>` with `writesaves=1`, which does nothing without one), so its saves and
the mods' files beside them are written there as for a player. The folder comes back after the launch, and `--from LEG` goes on
from the save the leg before it left.

**The help it gives** is the mod's to name (Career Day: tools/cd_story.py `PARTY`): levels, gear, auto battle, no fall in battle,
no random battles. The bosses keep their HP and nobody ends a battle for the party.

## Where the party ends up

Three rules of the SNES field that the remaster doesn't share, all found by the story run (12-27):

- **The cell a door leads to is looked at too.** The SNES checks the cell the party rests on every turn, so a step trigger under
  the party answers with no step taken, also after a door or a warp. The remaster only fires on a step. The router asks once
  after each arrival (`SnesEventRouter.Underfoot`; the package's `arrival_facing` has the direction a condition asks for).
- **Which of the look-alike rooms.** An SNES map can be several rooms of the remaster's (each meteorite is the same map three
  times). A warp of a scene goes to the room the scene's own room is joined to: itself, the room behind the remaster's door on
  the trigger's cell, or the nearest one by doors (`snes_event_common.linked`; the package's `warp_rooms`, by start room).
- **A vehicle's cells.** An object answers only the vehicles it is laid out for. The router lets the port answer a cell whose
  object doesn't hear the vehicle ridden (a ship's gate, with the airship as the ship).

An exit with a step trigger in front of it can be one object in the remaster, a door with a script. The port ties the
trigger to it, so it answers for the exit as well (`NativeScripts.doors`, the room row's `doors`): when the trigger has no
event for a party that faces that way, or none any more after the one that ran, the way out is taken, by the remaster's
script or, where that script plays a scene, by the kit itself. The same row holds the switches of the place that the
script sets before the change of map (`ScenarioFlag2`: a wall that stands open for the party that comes back), which the
kit sets before the SNES's own warp. Without it a house in Crescent never let the party out, the top of the Phoenix Tower
couldn't be reached and the way back from the ruins' last fight was walled up (Career Day, 2026-12-28).

FF V's airship also has forms (climbing, diving) and a map of its own that the remaster sets in scripts a mod may have cut:
plugin/PrKit/Ff5/AirshipForms.cs goes by the SNES's flags instead.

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

   So are the people who wait off the room's cells, where their own script gives, fights or plays a scene and they act
   for none of the mod's NPCs: they are cut and hidden both. The player never walks up to them, but the room's own timer
   or a scene brings them in, and then they start their script when they touch the party. In the Pyramid of Moore the
   remaster's snakes come out of the wall a second after the party is in; their fight is party 478, which Career Day,
   without snakes, gave its last battle: Exdeath and Neo Exdeath in the middle of the dungeon. `native/live-reward` lists
   such a person now (`audit/native.py` `acts`).

   A scene the port still plays for what it shows of the room (`shows`) can move such a person, and one who is moved comes
   back on the field. The kit makes the `gone` invisible when the room loads and takes them off again after the scene
   (`SnesEventRouter.KeepAway`). On a map that lost people, whoever is cut is gone as well, also where the remaster stands
   them a cell or two from the original's place (the Pyramid's Machine Heads).

   A mod can also take an NPC off by writing zeros over its record, which keeps the numbers of the others. Such a slot is
   nobody (`Rom.empty_npcs`) and gets no figure of the room: an event of the map that is still in the data places and moves
   the slot, and would bring the figure on (one of the Pyramid's snakes, by event 309).
5. **Maps the mod left alone can still be the port's.** One whose own objects give, fight or play a scene by the
   remaster's story flags (`NativeScripts.flag_driven`: a port sets those only where the mod's bits say so), and one an event of an
   owned map warps the party onto a step trigger of (`NativeScripts.landed_on`: FF V's Fork Tower sets each half of the party up
   there). On the SNES the trigger under an arriving party runs; `SnesEventRouter.EventDone` runs it when the event
   that warped is over and the party still stands on the cell. FF V's field looks at the cell the party rests on every
   turn, not only at a step onto it (C0/0147 -> C0/061A; the dialect's `cell_after_event`), so there the same goes
   for any event: Ramuh's answer sets the bit the floor under the party waits for, and his fight begins. A trigger
   that asks for the button (F6, the entry's `button`) or the way the party faces waits for the player, and no event
   comes twice in one such chain. While the walker plays a case (`HoldActions`) nothing follows its event.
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

A person the mod left as the original has them is the remaster's to show, with one exception: whose own event switches them
off (a monster that is gone once beaten), and whose object waits for a scene of the remaster's that no port plays. The port
stands them on the map itself. (Three of the five monsters on Xezat's Fleet never came on deck.)

An object acts for the cell it stands on. Where the remaster made one object of two step triggers side by side, a step
on the cell it doesn't stand on started nothing, or its event came a cell late, when the other had none to run (Career
Day: nine events, among them the quake timer before the Fork Tower's last tablets). `FrontEnd.untie_beside` takes that tie away, and the cell is a
step cell as in the table. A tie to such an object left in a package is `native/unfired`. Not where the room's own walls
close the cell, and not for a button object with an NPC on its cell (pressed from the step cell, it starts that cell's event).

An object only stands for a trigger where the player can meet it. The remaster keeps many of a room's objects on story
layouts (`ev_*.json`) which the room's load script adds, or hides, by its own scenario flags, and a port sets none of
those but the package's `native_flags`. `tools/room_layouts.py` (`Layouts`, any game's) walks the load script under the
flags a port leaves and says for each object whether it can be on the field and whether it can be missing. A trigger
whose every object can be missing is answered as in the table too, whoever's trigger it is: a step cell, or an NPC with
the missing object's look. Where the object does come, it wins: `SnesEventRouter.Stepped` leaves the cell to it, and the
port's NPC stays hidden. An object beside a step cell that only shows the event's change of the room has the eighth
column 4 (beside) and takes nothing from the cell. The audit reads the same `Layouts` (`Port.met`), so a trigger tied
only to objects that never come is `native/unfired`. (Career Day: 190 of 1,312 tied triggers, 21 of them fights.)

A wall of the remaster's in a doorway goes by its story flags too, or by a switch's own script, and a port sets the first
only where `native_flags` says so. `native/shut` lists the doors where such a wall stands in every story the port can
show, nothing tied to a trigger takes it away and the SNES map has a way there (Castle Exdeath's front door, Career Day
2026-12-27). What settles one: the lock's NPC (the room row's `stands`, on maps the mod left alone too), a
`native_flags` row, or the game's own list of doors that are always open (`ff5_events.OPEN_DOORS`). It can't see a wall
the room's load script moves into the door (`SetPos`: the Tycoon Meteorite).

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
- Only the walker and the fight runner play the game, and only FF V event-VM candidates (`native`, `snes`): `columns` lists
  candidates, and a choice is answered one way.
