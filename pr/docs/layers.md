# The three levels: shared, game, mod

Everything in this project sits at one of three levels, and uses only the levels before it: **shared → game → mod**.

| Level | Where | What it may hold | What it may not |
|---|---|---|---|
| Shared | this kit: `pr/plugin/PrKit` outside `Ff4`, `Ff5`, `Ff6`; the Python tools listed as `shared` in `pr/data/layers.json` | what works for every FF I-VI Pixel Remaster; in C#, `Last.*` types only | a game's ids, formats or `Serial.FF<n>` types; a mod's name |
| Game | this kit: `PrKit/Ff4`, `Ff5`, `Ff6`; the tools and data of one game (`ff4_*`, `ff5_*`, and FF VI's `ff6*`, `snes_*`, `port_*`) | that game's types, ids, tables and rules, with every number a mod might change as a setting | a mod's ids, odds, texts, modules or name; another game's code |
| Mod | that mod's own repository | its ids, numbers, texts, art and rules, handed down to the kit as data or a setting | another mod's code or files; a copy of the kit's |

Comments count: a kit file says what a rule does, not which mod needed it first. Documents (`*.md`) may name mods, as
examples and history.

## Which level does it belong to?

1. Would FF IV or FF V want the same thing? Shared, with the game's part supplied by the game's folder.
2. Would another mod of the same game want it, with other numbers? Game, with the numbers as a setting or a data file.
3. Is it only true of one mod? That mod's repository.

When a second mod needs what a first one has, move it into the kit and let both use it. Don't copy it, and don't import it
from the other mod.

How the kit gets a mod's part without knowing the mod:

- **Porter (Python)**: the mod's profile (`profile_<name>.py` in its repository, `profiles.py` in the kit) sets named options,
  tables and functions. The kit reads the option (`profile.follow_up_power`), never the mod's name or flag string.
- **Plugin (C#)**: the mod sets a field, a delegate or a record on the kit's class when it loads (`SnesColiseum.Accepts = ...`).
- **A game's part of a shared feature**: the game's folder registers it with the shared class.

## The check

`pr/tools/layer_check.py` finds breaches: wrong imports (also inside a `try`), a shared part that uses a game's, a game's types
outside its folder, a mod's name in the kit, a mod that names another, and a copy of the kit's file or function in a mod. Run
it before you open a pull request:

```powershell
python pr/tools/layer_check.py --base origin/main                      # in the kit
python kit/pr/tools/layer_check.py --repo . --base origin/main         # in a mod's repository
```

`--list` prints every finding with its file and line. The check also runs in the CI of the kit and of each mod
(`.github/workflows/layers.yml`), and the test train drops a pull request that fails it.

**Known breaches** are in each repository's `layer_baseline.json`, each group with the reason it is still there. That list may
only shrink: a new breach fails even if you add it to the list. When you fix one, run the check with `--update`.

**A new mod** gets an entry in `pr/data/layers.json` (its names and its modules' names) and a baseline of its own:
`{"mod": "<id>", "known": []}`. In it, `upstream_modules` names the Python modules of the original mod's own source, and
`generated` the folders a tool writes.
