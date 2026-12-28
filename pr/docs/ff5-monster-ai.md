# FF V: the mod's own monster scripts

Under the SNES combat rules (`CombatRules`) an FF V port's monsters run the scripts of the mod's ROM. Under the Pixel
Remaster's rules they run the remaster's, exactly as they would without any of this. FF IV has the same on the same host
(`PrKit/Ai/SnesAiPort.cs`).

| Part | Where |
|---|---|
| The data writer: scripts, formations, forms and lines from the ROM | `tools/ff5_ai.py`, called by `port_ff5.py`; `data/ff5_ai.json` |
| The dialect: conditions, targets, commands, variables, event flags | `plugin/PrKit/Ff5/SnesAiFf5.cs` |
| The judge: the same battle in the ROM's own code | `tools/romjudge/ai_ff5.py` |
| The game run and its log reader | `tools/ff5_ai_batch.py` |

## How it gets into a battle

A port carries `snes_ai.json`, and one script of the remaster's that no monster uses is replaced by a shim: one turn and one
counter that ask the host. **No monster's row names it.** When a battle starts under the SNES rules, the host answers the
shim's number for each monster the port has a script for (`ISnesAiShim`, `Monster.ScriptId`). So the choice between the
rules is made battle by battle, and the other side needs no second set of data.

The scripts are read as bytes, not translated: the dialect does what the ROM's `CheckAICondition`, `GetAITarget`,
`ProcessAIScript` and `CheckReactionConditions` do with them. Three things the ROM does to scripts a mod wrote are kept:

- A set has room for 17 bytes of conditions and 64 of actions. Actions that are longer run into the next set's, which
  then overwrites them (`_held`).
- Conditions that are longer have no meaning a port could keep: that monster runs the plain game's script, and the porter
  says so ("mended").
- The copy at a battle's start looks for terminators alone, so a script that something else was written over ends where the
  next terminator is.

## What the remaster stages itself

The remaster's scripts are close copies of the SNES's. Where a SNES script shows other members of its formation (F2), the
remaster casts an ability that changes the monster's form, adds monsters or changes the party. `STAGE`, `SPECIAL` and
`LINES` in `ff5_ai.py` say which ability stands for which bytes. Effects, sounds and songs a script asks for (F0, F1, F5,
F8) aren't played; the trace names them.

A monster whose script needs a staging these tables lack keeps the remaster's script under both rules. `KEPT` lists the
ones decided by hand and why; the porter's report lists them for each port. For the plain game nine of 362 do.

## Checked how

- **`tests/test_ff5_ai.py`**: every script reads to its end, every ability a script can cast is a row of the port's, the
  status bits are those the ROM's own spells set, and a port without the SNES rules never touches a monster.
- **The judge** makes random battles in the ROM's memory and compares a turn's or a reaction's set, step, variables, flags,
  attacks and targets: `python -m romjudge.ai_ff5 ROM` (from `tools/`). It ends with what isn't alike. In the plain game
  and in three Career Day seeds nothing isn't; in a fourth (777) one battle of 496, the second limit below.
- **In the game**: `ff5_ai_batch.py batch PORT DLL OUT.json` picks the fewest battles in which every command and condition
  is used, plays them under both rules, and `read LOG` compares what the scripts chose with what the monsters did.
  `own DLL OUT.json PORT ...` forces nothing: each port plays by the rules its own `combat.json` asks for.
  `ends PORT DLL OUT.json` plays the battles whose monsters stand at their last point until their script ends the fight, to
  that end, by a strong party's own blows.
- A monster that speaks needs the stand-in script's `ExecMsg` row: without it the game's `SyncAI` never waits after an act
  that has lines, and the game stands still (Gilgamesh, battle 473, 2026-12-28).
- The remaster keeps eighteen boss rows at 1 HP (monster flag 18; `held` in `snes_ai.json`), and their own scripts read "1 HP
  or less" as felled. So does the dialect: a held monster at its last point takes its "fallen" reactions, and the ordinary
  ones when it has none that fits. With only 0 HP as a fall, Gilgamesh in battle 465 (Career Day's event 1626) never left
  (2026-12-28). `ends` had missed it, because the harness itself brought the monsters down; it doesn't any more.
- **A jump that never lands.** The SNES's Jump (E8) has three rows in the PR's table. 485, the one of its name, shows the way up
  alone and no PR monster uses it: Gilgamesh stayed out of the picture for the rest of his fight. 909, with the same damage,
  is the whole jump. No other attack goes to a row whose animation the PR's own monsters never use.
- The game loads the first monsters' scripts inside `InstantiateManager.Create`, so the host reads the rules before it. Read
  after it, the first battle after a start had the remaster's scripts, and Gilgamesh there could never be beaten. The host
  now logs `[snesai] error: ... runs the remaster's script` if that ever comes back, and the batches fail on it.

Known limits:

- When several monsters fall to one attack, the ROM takes their last reactions in the order of its own list and the
  remaster in the order they fall, so a script that counts the fallen can count them in another order.
- Career Day's website writes its description text over the end of Omega's script (253). On some seeds (777) a leftover
  letter of it reads as a condition, and the SNES's Omega answers hits with an attack nobody wrote. The port's doesn't.
