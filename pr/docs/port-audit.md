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
| `lint` | any | a script jump past the end, a script handed to that no file holds, a line key with no text, an object whose script id has no row; an event package's line (an event's or a person's) with no text; a text in the base translation's own wording (`lint/wording`, against `data/<game>_wording.bin`, hashes of its word runs) |
| `checks.*` | any | a mod's own tests and tools under the same gate: each failing test, each bad line of a generator's log (a step that failed while the run ended 0), a tool's report read by a parser |
| `columns` | fixed FF VI ports | a spell, monster, item, weapon or armor row that kept its template's value where the mod's ROM record differs; which column follows which byte is learned from the vanilla game |
| `native` | event-VM ports | a scene, reward or trigger of the remaster's that still runs beside the mod's events |
| `rewards` | event-VM ports | a reward slot nothing gives, or that two things give |
| `compare` (`snes`) | FF V event-VM ports | every event a player can start, run on the SNES and on the port's VM: flags, map, fights, gil and rewards that differ |

`columns` and `native` report candidates: a porter or a mod may leave something on purpose. `compare` reports facts
about the SNES game (it found that FF V's `gil_add` gives ten times its operand).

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

## Known gaps

- T-Edition's port only runs in the workshop: the kit's `rom_dialog.py` imports the workshop's `bnw_dialog.py`, which
  neither the kit nor T-Edition's repository holds. Its audit reads a port made there (`TED_PORT_DIR`), without
  `columns`, and has no train step.
- Beyond Chaos's `tests/test_bc_events.py` runs its scripts in Worlds Collide's `tests/test_wc.py` script machine, so
  it only runs in the workshop; its audit leaves it out.
- `compare` is FF V only. An FF IV or FF VI event-VM port needs its own recorder (`snes_ff5.py` is the pattern: a
  scratch start that runs one event, and the RAM it changed).
- Nothing here plays the game: `native` and `columns` list candidates, and a choice is answered one way.
