# The ROM judge

A port's damage used to be checked against what somebody had read in the original's code and written down: a table of
effects, a formula in a probe. Where that reading was wrong or missing, port and check agreed with each other and a player
found it. The judge asks the original instead. `tools/romjudge` runs the ROM's own battle code on the kit's 65816 core
(`PrKit/Engine/Cpu65816.cs`) and gives back the numbers it deals. Nobody has to know the formula.

What it found on its first day, in ports whose audits all passed: two attacks of a set 10000 and 500 that dealt a spell's
damage, two bosses' attacks that dealt none, a doubling that was missing and two that should not be there, a rocket attack
that fired once in place of eight times, and a heal twice too strong.

## Every attack, offline: FF VI

    python -m romjudge.attacks <port folder> --rom <the mod's ROM> [--plugin-data data.json] [--all]     (from tools/)

About ten seconds for all 256 attacks. The port's ability row, with the plugin's rule for it, is read as what it does
(`snes_spell_effects.row_facts`) and written back as a SNES spell record into a scratch copy of the mod's ROM. Then the
same two units fight with the ROM's record and with the port's, both on the mod's battle code: a weak and a strong caster,
Defense, Magic Defense, three targets, a human and a beast. What the mod changed for all attacks is on both sides, so only
what the port made of this one attack is left.

| Verdict | Means |
|---|---|
| `same` | within 2% on every die |
| `differs` | it isn't, with the worst case and how far off |
| `unknown` | the row runs code of the PR's that has no SNES words, and nobody compared it: go and look |
| `remaster` | it differs, but record and row are the plain game's, and the plain remaster differs from the plain game the same way |
| `none` | no numbers on either side |

As a gate it is the audit `damage`:

    "damage": ff6.damage(rom, data=lambda port: <the plugin's data file, loaded>)

A randomizer has a ROM for every seed. Its audit marks a few seeds to be made from the ROM with
`put = ff6.keep_rom(dest, env)`, and `"damage": ff6.seed_damage()` judges each of those against its own.

An attack the mod's plugin computes itself is always a finding, because the port's data can't show it. Put it in the
baseline with where it is computed and what the ROM and a game gave for it.

## Every attack, offline: FF V

    python -m romjudge.attacks_ff5 <port folder> --rom <the mod's ROM> [--all]     (from tools/)

About fifteen seconds for some 900 weapons, pieces of armor, monsters, spells, items and job commands. Here the port's data
goes into the *plain game's* ROM: its rows are read back as the SNES records they stand for (`rows_ff5`: which column
stands for which byte is learned from the plain game's own pairs, not taken from the porter's tables). Then the same fights
run on both ROMs, and any number, strike count, hit chance, status or stat that isn't equal is a finding. So it also finds
what the mod's own code does and the port has no rule for. The verdicts are the ones above, except that `unknown` is a field the mod changed
that the port's rows have no words for, or that no fight here shows.

What is particular to FF V:

- **A fighter is made by the ROM** (its start of a battle), so a weapon's bonus or a monster's element is what the ROM's
  code makes of it. Armor is judged by that alone.
- **What the remaster does by an item's number** isn't in any row: the blocks of the Guardian, the Hardened Dagger and the
  Defender, Double Lance's second blow, the Masamune's first turn, the Wonder Rod, the escapes that the Chicken Knife and the
  Brave Blade count. Where a mod has it otherwise, the port says so in `combat.json` (`weapon_rules`), the kit's
  `Ff5/WeaponRules.cs` does it, and the judge applies the same rule to the port's side. The harness command `weaponrules`
  tells what it did in a game.
- **The plain game's own faults are in it**: a knife adds 0 or 1 for agility, not Level x Agility / 128.
- **A weapon used as an item is the one in the hand.** The menu sets the action to "an item" and "worn" and names the hand;
  the spell's number, the way a potion is told, casts another weapon's.
- **Gear the port gave a row of its own** (what the game never hands out and a mod does) is found by its name's key,
  `MSG_ITEM_NAME_PRKIT_<SNES id>`. What has no row at all is listed by `--all` as such.

The same ROM code judges the SNES side of the combat rules: the arithmetic of a hit (`romjudge.blow_ff5`), what the game
itself answers (`romjudge.calc_ff5`; both in `ff5-battle-rules.md`) and the monsters' scripts (`romjudge.ai_ff5`,
`ff5-monster-ai.md`).

As a gate it is the audit `damage`: `"damage": ff5.damage(rom, plain)`, both given as functions, of the seed and of nothing.

## Real play

    python -m romjudge.log <ledger.csv> --rom <the mod's ROM>

A plugin on the kit's `FeatureHost`, or one that calls `BattleLedger.Start` and `Update`, keeps a battle ledger
(`MODDING.md`): each hit with both units' stats. It is in every bug report, and in `BepInEx/battle_ledger.csv` with
`BattleLedgerCsv` on. The judge has the ROM deal each hit again. What the ledger doesn't say (an
Earring, an element at half) is tried, and what nothing explains is listed by attack. An attack whose numbers are all off by
one factor is a rule the port has wrong. This covers what plugins compute, which the offline check can't.

It also lists the hits whose number isn't what the target's HP lost. The game shows a copy of a hit's result
(`ICalcResultDic`) and takes another from HP (the `calcResult` of `functionBases[unit]`'s functions; their `GetCalcResult()`
is only a copy), so a rule can change one and miss the other. Only a game shows that: give the target HP the attack doesn't use up.

`--moved 131:6131,138:` names the attacks the port gives an ability of their own (its profile's `spell_relocations`).

## One question

    from romjudge.ff6 import Attack, Game, Unit
    Game(rom).attacks([Attack(0x82, Unit(level=30, stamina=50, hp=4000, actor=6), Unit(mdef=90))])

gives the damage a formula in a plugin has to match, before it is written.

## What it can't tell

- Whether an attack hits: every one does here. FF V's judge compares the chance each strike would have hit with; FF VI's
  hit rates, statuses and targets are the other audits' business.
- What the remaster's own program makes of a row. `remaster` lists the rows the remaster itself has otherwise; a formula it
  has otherwise shows only in a game.
- What a mod's plugin does at run time, except from a ledger.
- A hack that rewrote the places the judge starts from: `locate` looks for them by their code and refuses, by name, what it
  can't find. It has run vanilla, hacks of the US ROM and hacks of the Japanese one, also past 4 MB.

## FF IV

    python -m romjudge.attacks_ff4 <port folder> --rom <the mod's ROM> [--all] [--only gear:31 character:1D]
    python -m romjudge.attacks_ff4 --game          the plain game against its remaster

Ten seconds for some 400 attacks. FF IV's remaster counts by its own formula, not by the SNES record, so the row can't be
written back into the ROM. Three files stand side by side instead:

- `ff4.py` runs the ROM: the whole action, from the target it was aimed at to the damage applied.
- `remaster_ff4.py` is the remaster's arithmetic, read from its code, with what the kit's hooks make of it.
- `attacks_ff4.py` has both do every spell, monster's attack, cast of a piece of gear and item, and Salve, on a dozen kinds of
  target. It compares the numbers, how much of them lands, and the ailments left. The verdicts are the ones above.
  A call that brings one of several attacks (Asura's) is judged as each of them.

A port with `"spells"` in its battle rules (`ff4_battle.py`) has each of these counted by its SNES record in the game
(`PrKit/Ff4/SnesRecords.cs`). `ff4_spells.py` is the same arithmetic for the judge. Both are held against the ROM: the one by
`PrKit.Tests` with `ff4-spell-vectors.txt`, the other as `ff4_spell_vectors.py` makes that file. Run it with another
`--seed` and a large `--count` after a change to either.

The audit is `"damage": ff4.damage(rom)`.

Not judged: how often a help or a cure takes, an ailment on somebody who has another one already (the ROM lets a greater one
keep a lesser one out), a spell a weapon casts with a power of its own, and blows (Fight, Jump, Aim, Kick).
`ff4_fight_vectors.py` holds the blows' arithmetic against the ROM.

The remaster's side is a model of the hooks, not the game: it can't see a hook that never runs or a field the game leaves empty.
So play one attack of each kind once, with `ff4calc on low` (the log has every number and the rule it came from). That is how
two such faults were found: FF IV never fills the calculator's `targetCharaData`, and a status whose function's second value is 1
comes from `GetFixedStatus`, not from `GetAddConditionStatus`.

## Another game

`run.py` and the runner know no game. A game needs a module like `ff6.py` or `ff4.py`: where its battle code takes an action,
how a battle is set up in memory, where the numbers are when a strike is done, and which calls wait for pictures or sound.
