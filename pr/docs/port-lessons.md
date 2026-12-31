# What ports got wrong, and what stops it now

Every fault found by playing a port beside its SNES game ([duet.md](duet.md)), kept for the next port. Read it before
starting one, and add to it whenever one is fixed.

**An entry says**: what the player sees, why it happened, what fixes it, and what finds it without playing. "Built in" means a
new port gets the fix by itself; "data" means the kit's tables hold it for every mod of that game; "each mod" means its own
port still has to do something. A fault that nothing finds without playing is work left over: see [the last section](#still-found-only-by-playing).

**When you fix one**: fix it in the kit if another mod could have it, add the check that would have found it, then write the
entry. Name no mod here.

## Characters

| The player sees | Why | Fix | Found by |
|---|---|---|---|
| A guest or a new member has the wrong level, stats, gear or experience | The remaster keeps its own records for them | Built in: the porter reads the ROM's records | `duet_run.py mechanics`, the duet's comparison after each stop |
| Someone knows spells the mod took away, or joins without their first ones | The remaster builds two characters' magic into its code, and gives list spells only at a level-up | Built in: natural magic follows the mod's list, also at joining | the duet (spells after a join) |
| Gear disappears with somebody who leaves | The SNES scenes undress them; the remaster's scenes don't | Built in: `port_unequip.py` puts it into those scenes | the duet (items after the stop) |
| Magic evade on the menu pages is too high | The character's own part was counted twice | Built in | `mechanics` |

## Battles

| The player sees | Why | Fix | Found by |
|---|---|---|---|
| An attack that can't miss on the SNES misses | The remaster's physical attacks always roll | Built in: the ROM's own mark decides | `mechanics` (hit rates), [rom-judge.md](rom-judge.md) |
| A scene's fight has the wrong monster of that name | Several monsters share a name, and the first was taken | Built in: matched by the SNES battle | the duet (who fights) |
| Gear for imps works wrongly | It went by item number, and mods move items | Built in: it goes by the item's own mark | `mechanics` |
| A skill that removes a target fails in some fights | The remaster refuses it in more fights than the SNES | Built in | the duet, in a fight ended that way |
| What bosses say is the remaster's | Their lines sit in the monsters' own scripts, which the line map left out | Data, and the porter reads them | the duet (speech) |

## Scenes

| The player sees | Why | Fix | Found by |
|---|---|---|---|
| A scene lacks a line, or has one the mod cut | The mod's dialogue has more or fewer turns than the remaster has boxes | Built in: `dialog_boxes.py` adds and hides boxes | the duet ("the port never says", "only the port says") |
| A choice comes up without its question, or with the wrong options | The remaster asks it elsewhere | Built in | the duet |
| A mod's own event command is skipped with all that follows | The reader stops at a command it doesn't know | Built in: `event_layout.grow_commands` learns its length from its handler. What it *does* is each mod's | `event_diff.py` |
| A mod's own lines around a battle go missing | The remaster plays that battle's scene itself | Built in | the duet |
| A line, room or treasure is right in one place and not in its copy | The remaster splits one SNES room into several, by place or by time of the story | Data: every copy is paired (below) | the duet, `test_snes_maps.py` |

## Dialogue that keeps the remaster's words

All of these looked the same in play: one vanilla sentence in the middle of a changed scene.

| Example | Why | Fix |
|---|---|---|
| About 150 story and battle lines | The line map had no pair for them | Data: `dialog_map_corrections.json`, "place" |
| "Got 'em! Over here!" | Taken for an item notice, because it starts with "Got" | Built in: a notice also names a thing |
| A dying man's last words | A pause before a new row was taken for sung text | Built in: only timed rows are |
| A soldier's shout in a scene the mod moved to another map | The number counted as "given to another scene" | Built in for the mod that had it: only when the words changed too |
| "Food! Chop chop!" | The mod's event shows another number's line at that spot; the old number is left over in the ROM | Built in: `rom_dialog.other_lines` reads both games' events. A mod with its own text step has to call it |
| One person says the other's half | One box for a dialogue of two speakers | Built in: the box keeps its speaker's part, the other gets a box |
| "Biff!" "...biff?" loses its echo | The same words twice running counted as a repeat | Built in |

## Rooms

| The player sees | Why | Fix | Found by |
|---|---|---|---|
| Nothing yet: the mod's changes to a room never arrive | The SNES reuses one room for several places (train cars, an opera house's foyer and dressing room); the remaster has one each, and `snes_maps.py` leaves out look-alikes and rooms whose door sits a cell off | Data: pair them by walking both games' doors in step, and take a pair where the party can walk on the same cells | the duet ("the party ends in another room") |

## Not faults: where the remaster differs on purpose

Look here before "fixing" one of these.

- A scene may start a cell earlier or later, or with the action key where the SNES waits for a step.
- Two hidden treasures side by side may be one pick-up, in the room before (`port_chests.MERGED`).
- A fight can be a scene without a battle, and a place can be silent that has music on the SNES.
- Who joins by chance, and which of several fights is drawn, differs from run to run in both games.

## Mistakes in the testing itself

- **A boss never falls** in the SNES half: it heals more than the party's hits take. The tool now wears it down further with time.
- **"No way" in a corridor**: somebody stands in it. `loose` on the stop talks past them.
- **A run's saves are gone**: a reinstall after the last case wiped them. The runner no longer reinstalls with nothing left to run.
- **The same fault on ten later stops**: money, items and levels carry on. Fix the first stop and compare again before reading on.

## Still found only by playing

Each of these should become a check:

- A changed dialogue whose number no line of the remaster says.
- A room of the remaster that a paired room's door leads to and no SNES room is paired with.
- A treasure of the mod's with no treasure on the remaster's side: the porter counts them, but doesn't say which.
