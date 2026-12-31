# The duet: one route, played by the SNES game and by its port

A port is checked rule by rule (`docs/port-audit.md`, `docs/rom-judge.md`), and still nobody has seen both games do the same
thing side by side from New Game to the end. The duet does that. One route file says where the party goes, in the SNES game's
rooms and cells. The emulator plays it, the port plays it, and after every stop the two are compared: where the party stands,
the battles, the lines (in a battle's scenes too), the song, gil, items, espers, story flags, chests, and each character's level, stats, gear and spells. There is nothing to expect in the route: what the SNES game does is what the port must do.

    python tools/duet_run.py CONFIG tape                      the SNES side, recorded (no window, no machine needed)
    python tools/duet_run.py CONFIG explore --at LEG          let it look for the way on, and print the lines of the next leg
    python tools/duet_run.py CONFIG play --zip ZIP --machine laptop+LANE      the port side on a test machine, then the comparison
    python tools/duet_run.py CONFIG compare                   the comparison again, after an edit to what is accepted
    python tools/duet_run.py CONFIG mechanics --zip ZIP --machine laptop+LANE     the rules, without the story

CONFIG is the mod's own file (`pr/data/duet/<mod>.json` in its repository), the ROM lies in the workshop. What comes out is in
`<workshop>/pr/build/duet/<mod>/`: `report.html` (each stop with both games' pictures, and what differs), `report.txt`, `rules.txt`.

## Why it is quick

- **The SNES side is played once.** The emulator gives the same run every time, so each leg is a tape: its record, a picture a
  stop and the machine's state at its end. It is made again only when the ROM, the driver or the route up to it changed. A
  whole opening (17 stops, 7 battles) takes about a minute, and nothing at all after that.
- **The port side skips the walking and the waiting**, not the events: the last step onto a cell or the talk is real, so the
  game starts the event itself. Each leg ends in a save, so `--from LEG --to LEG` plays one leg alone. The New Game's
  opening, two minutes of fixed scenes, is played once for each build's data and then loaded (`--fresh`: again).
- **`--no-pictures`** plays the port without drawing. That is faster and runs on machines that can't take screenshots.
- **The route writes itself, mostly.** `explore` tries every door, trigger and person in reach on copies of the
  machine's state, follows what moves the story, and prints route lines. It passes by people whose script only talks, and
  chests. `scout` tells what each thing in reach does, those too.

## The route

    leg mines The mines                     a leg: an id and a title
    c42,9                                   step onto a cell (a door, a trigger, a stair)
    e1 answer 1                             talk to person 1 of the room, answer the second choice
    a55,30                                  the action key at a cell (a chest, a sign)

    e2 loose                                enemies walk into the party on the way: the port fights the same ones first
    e0 does=5                               the party does this in the stop's battles, no blows (a SNES command; 5: Steal)
    switch                                  the next of the parties a scene split the characters into

The rest (the airship, the parties for a party menu, a cell that is elsewhere on the port, a stop only one of them has) is in
`tools/duet/route.py`. A door is found on the port by where it leads (an event that is a door too, and a room's whole edge), and
a cell is told for each of the rooms the remaster has for the SNES one, so a redrawn room rarely needs a cell of its own.
Where one does, the report says the step sets nothing off on the port: `c11,32 port=c11,31` gives the port's cell.
The party on the SNES side can't be killed, and enemies die to a player's ordinary commands: a story battle is there for
what it does to the story. A boss that stands at 0 HP until a certain skill hits it gets that skill, as its own script names it,
on both games (`fights skill`). A battle the port's party loses fails the stop.
How battles are fought is the mechanics pass.

## What may differ

Cells are allowed to be two off, as rooms were redrawn. Everything else counts until someone says it is fine, with a reason:

    "accepted": [{"stop": "mines.3", "what": "stands \\+3", "why": "the remaster's room is wider"}]

`stop` is a stop, a leg or `*`; `what` is a regular expression on the difference as the report words it. It stays in the
report, greyed out, and isn't counted. A lasting difference (an item too many) is told once, at the stop where it begins, and
those of one character are one. A story flag is compared when a script of the remaster asks for it, and one the remaster never
clears may stay on after the SNES has cleared it. When the party ends in another room than on the SNES, that is told, and the stops after it aren't
compared until both are in the same room again.

## The mechanics pass

`mechanics` needs no story. On FF VI it has three parts:

- **Gear**: every character in every piece of gear they can wear. The ROM's own routine works the stats out, the port shows its
  Status page. The ROM is given the very gear the port had on. Evade is a share of 256 on the SNES and of 100 on the port; the
  attack isn't compared, as the two games add the same things to it at different moments.
- **Growth**: max HP, max MP and experience of every character at a few levels, up to the last one the ROM has.
- **Hit rates**: every attack on three ordinary monsters both games have, 128 throws of the dice through the ROM's own battle code, 100 through the
  port's own check. Only a gap that chance doesn't explain is told. An attack that can do nothing to that monster (Escape,
  or Dispel with nothing to dispel) isn't compared: the ROM reports no miss, the remaster does.

What attacks deal is the ROM judge's (`docs/rom-judge.md`): offline, for every attack.

## A mod's file

    {"mod": "...", "game": "ff6", "rom": "build/.../x.sfc", "route": "x.route",
     "dialog": ["path in the player zip", "part"], "items": "module:function", "tools": ["../../tools"],
     "run": {"reqfile": "..."}, "accepted": []}

`--beside ZIP` lays another mod's plugins over the player's zip, as players run them. It also replaces what a test copy still
holds of one.

`dialog`: where the player's zip holds the mod's lines. `items`: a function that sets the mod's own item numbers, from a module in
`tools`. `run`: what its test batches need beside the usual. The last four can be left out.

A randomizer has a ROM for every seed. Its duet file belongs to one seed: the ROM, and the player's zip made from it.

## Another game

`tools/duet_run.py` looks for three modules by the game's id (`GAMES`): `duet/<game>.py`, a `Player` (`duet/snes.py`) that knows the
game's memory: how to walk, talk, fight and read a `picture()`; `duet/<game>_ids.py`, the SNES numbers as the remaster has them;
and `duet/<game>_mechanics.py`, its `requests` and `compare`. The route, tapes, exploring, the port side, the comparison and the
page are shared. The port side runs already in the FF IV and FF V builds (`picture`, `snesev play`).
