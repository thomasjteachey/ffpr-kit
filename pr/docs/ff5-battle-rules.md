# FF V: the SNES's battle rules

FF V's Pixel Remaster works out most blows and spells as the SNES game does, but not all. Under the SNES combat rules
(`CombatRules`) an FF V port's battles use the SNES game's own arithmetic; under the Pixel Remaster's rules nothing here does
anything. The monsters' scripts are the other half of the option: `ff5-monster-ai.md`.

| Part | Where |
|---|---|
| The arithmetic: every attack type of the battle code, in C# | `plugin/PrKit/Ff5/SnesBlowFf5.cs` |
| Its place in the game | `plugin/PrKit/Ff5/SnesRulesFf5.cs` |
| The records it reads: spells, commands, weapons, armor, items, monsters | `snes_battle.json` in the port, by `tools/ff5_battle.py` |
| The judge of the arithmetic: the same strikes in the ROM's own code | `tools/romjudge/blow_ff5.py` |
| The judge of the game: what the remaster answers beside what the ROM does | `tools/romjudge/calc_ff5.py`, harness `calc` |

## How it works

The remaster asks one place for every hit of a battle, `CalcControllerProvider.GetUniqueStatus`. The remaster answers first.
Then, under the SNES rules, the two fighters are written as the ROM's 128-byte records, with the remaster's numbers for
Strength, Defense and so on, their states, elements and gear; the attack's own record is played on them; and what that says
takes the place of the remaster's answer: hit or miss, the number, a critical, a parry, what a weapon leaves behind.

An attack without a record, or one that isn't about a hit or a number, keeps the remaster's answer. The harness command
`snesrules` counts what was answered and names the abilities without a record.

`python -m romjudge.blow_ff5` (from `tools/`) strikes thousands of random blows in the ROM's code and in C# and wants every
byte of both fighters alike: 13,532 of 13,532 on the plain ROM, 8,020 of 8,020 on a Career Day seed's (2026-12-28).

## What the Pixel Remaster changed

Measured on 2026-12-28: the game answered 1,265 questions 48 times each (226 spells and 22 weapons on five kinds of
monster and on each other, eight states), and the ROM's code was asked the same. 1,049 answers were alike. The rest:

| | SNES | Pixel Remaster | For example |
|---|---|---|---|
| **Attacks on a group** | the power is halved, then Defense is taken off | the damage is halved, after Defense | Fire on three: 12-18, not 30-33 |
| **States, drains and quarters on a group** | the chance to hit is halved | it isn't | Drain on three: 42%, not 83% |
| **Attacks nobody evades**: Almagest, Mustard Bomb, Stomach Acid, Quicksand, Blaze, Delta Attack, Exploder | always hit | Magic Evade avoids them | Almagest at 95% Magic Evade: always, not 6% |
| **Magic that strikes as a blow**: Chocobo Kick, Fat Chocobo, Gungnir, Reaper's Sword, Jump | Defense counts | Magic Defense, or none | Chocobo Kick on a heavy monster: 0, not 180-198 |
| **Staves and swords that hold a spell** in a Fight | count as aimed at a group: half power, half the chance | full | Light Staff: 150-168, not 330-372; Drain Sword hits 17%, not 42% |
| **Kick** | the fists' sum, so next to nothing without Barehanded | the weapon's | 0-12 on each, not 1460 |
| **Bells** | a die from half their power up | nearly a fixed number | Giyaman's Bell: 119-323, not 323-374 |
| **Artemis's Bow** and the others strong against one kind | by the ROM's kind of monster | by the remaster's | |
| **Dragoon Spear in a Jump** | doubled | not | 4104-4608, not 2052-2304 |
| **Mug** with a staff or sword that holds a spell | strikes | never hits | |
| **Mineuchi** | leaves nothing behind | paralyzes | |
| **Earthquakes** | a little weaker | | 630-708, not 660-738 |
| **States on somebody proof against them** | miss | "hit" and leave nothing, or the state | |
| **A mix**: ability 301 | power 227 | power 6, its element's number | |

What players had noticed (`ff5-career-day-scope.md`, "Players' notes on PR combat"), and what the SNES rules do about it:

| Note | Under the SNES rules |
|---|---|
| Magic Evade gear dodges Almagest | it doesn't |
| Aegis no longer blocks White Hole | the ROM's blocks: a shield, a cape, the Aegis, in its order |
| Berserker's underflow is gone; Thor's Hammer hits the tree hard | the ROM's sums, with their overflows |
| Killer Bow can't kill in a Rapid Fire | it can: every shot has the bow's own state |
| Dance, bells, releases and Apollo's Harp count as magic | what a monster answers to is the ROM's record of the attack (`ff5-monster-ai.md`) |
| Broken rods are strong | the ROM's sums of the spell they cast |
| Turn order varies | the seed option "SNES ATB" |
| Chemist's mixes are lost by stone and death; songs build up slowly | **not changed**: how long states last is the remaster's |
| No dummy targets beside NED | **not changed**: the formation is the port's |

## The ROM's own faults are in it

They are part of how the SNES game plays, and the judge wants them:

- A Fight never says how many it is aimed at, and any number but one halves a spell's power. So weapons that hold a spell
  are always weak in a Fight, not in a Mug or a Rapid Fire.
- For somebody who is Mini or a Toad, Protect and Berserk are read from the first member of the party.
- A knife adds 0 or 1 for Agility.
- Strength and the others count as 99 at most.

## What stays the remaster's

- Attacks that cure states, bring back the fallen, end a battle, show a monster's numbers, change rows, give a random state
  or a song's (types 03-05, 19, 1A, 1C-23, 26, 27, 2C, 2F, 40, 43, 44, 48, 4F, 55, 57, 59-5E, 60-63, 65-6B, 70, 71, 74).
- What a spell's state does, how long it lasts and how it is shown.
- A weapon's own spell after a blow and its special in place of one (`battle_extra_data`), with the mod's numbers.
- Steal, Catch, Release, Control, Mix's recipes, Terrain's choice.
- Turns (the seed option "SNES ATB") and rewards.

## Checking it

    python -m romjudge.blow_ff5 [--rom ROM] [--each N] [--types 06,3A]                    the arithmetic, offline, a minute
    python -m romjudge.calc_ff5 batch PORT OUT.json --rom ROM --dll DLL --rules snes      a run for the workshop's runner
    python -m romjudge.calc_ff5 read LOG --rom ROM                                        ... and its log against the ROM

With the Pixel Remaster's rules nothing changes: a Career Day seed (web-12345) ported with and without all this has the same
552 files, byte for byte, and four more that only the SNES rules read (`snes_battle.json`, `snes_ai.json`, the monsters'
stand-in script and its key), 2026-12-28.
