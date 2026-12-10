# Replay a field scene on SNES and Pixel Remaster

Run `tools/event_replay.py` against a SNES ROM and a dedicated PR test copy with the port and
its PrKit harness installed. The case describes equivalent story checkpoints, drives each
game through its own inputs, and reports the normalized observations from both games. Follow
the [field event porting workflow](../MODDING.md#porting-a-field-event) for trigger bindings and
the [headless testing guide](testing.md) for preparing the PR fixture.

The [first Narshe guard battle](../tests/fixtures/event_replay/narshe-first-guards.json) is the
example. It uses the local US FFIII ROM and the SNES menu state already recorded at the start
of the Narshe approach by `build/bo_menu_layouts/snes_menu_boot.py ff6`. The PR side starts a
New Game in a Battle Options test copy rebuilt with the kit's `eventstate` command. Run from
the `pr/` directory in PowerShell and substitute the paths to your local fixtures.

```powershell
.venv/Scripts/python.exe tools/event_replay.py tests/fixtures/event_replay/narshe-first-guards.json `
  --snes-rom '../rom/vanilla/Final Fantasy III (USA).sfc' `
  --snes-state build/bo_menu_layouts/snes_states/ff6_menu.state `
  --pr-game build/event-replay-game --pr-port 47897 --path win
```

The ROM, state, and test game are local prerequisites. Set `FF6_LIBRETRO_CORE` if the SNES
harness cannot find the default Snes9x core. For a PR save fixture, supply `--pr-saves DIR`
and start the case with the appropriate `load` command. Replay copies that directory for
each path. With no save fixture it creates an empty save sandbox. The PR test copy must
use PrKit's save-blocking harness and route any save reads to `savesandbox`. The tool takes
the normal `test_batch.py` lock, launches the test copy cold and exits it on completion.
The base kit consumes `prkit_test.request`. A mod with a separate request name can give
its stem in the case's `pr.request` property. `--pr-port` overrides the default port 47811.

## Case format

Use JSON with `version: 1`, a `scene` name, `observations`, a `start` phase, and `paths`. A
path has an ordered list of phases, each with a unique `id`. Each phase can supply SNES steps
in `snes`, test batch steps in `pr`, and observations in `check`. The start and final phases
need checks, and the start needs at least one `expect` to verify its story state. Use the
map, flags that gate the scene, the party, and field control when they matter. A starting
mismatch invalidates a claim of scene parity even when all later values match.

Each name in `observations` pairs a SNES probe with a PR query. A phase's `check` maps the
names it reads to `{}` for equality between games, or `{"expect": value}` to require a
specific value on both sides. `{"delta": true}` compares the change in an integer from that
side's starting reading. This is useful for gil or item rewards. Add `expect` to assert the
amount as well. The report keeps both original checkpoint values. A probe can have a `map`
to translate native IDs to shared names. A mapping must contain the IDs the case observes.

| SNES probe | What it reads |
| --- | --- |
| `{"ram":"0x1f64","size":2,"mask":"0x1ff"}` | Little-endian WRAM. `eq` turns the read into a boolean. Addresses can be WRAM offsets or `$7E`/`$7F` bank addresses written in hex such as `0x7e1f64`. |
| `{"all":[...]}` | All of the listed boolean probes, for conditions such as map, event idle, and field input. |
| `{"flag":"0x128"}` | An FF6 event bit. |
| `{"gil":true}`, `{"item":15}`, `{"party":1}` | Gil, inventory count by SNES item ID, or ordered character IDs in the selected SNES party. |

On PR, each observation gives a read command and a `match` regex for its reply. `format`
can be `text` (default), `int`, or `ints` for space-separated IDs. Each uses one capture
group. Use `matches` with a zero-capture expression for a boolean. The kit's `eventstate`
reports the party's character status IDs and gil. For selected flags and items use a
command such as `eventstate ScenarioFlag1:1 item:42` with the PR content ID. Use `state`
for arrival and field control and `state` or the mod's battle commands for battle evidence.

SNES steps can hold buttons for a fixed number of `frames` or run until a boolean probe
passes within that bound. Use `stable` to require consecutive matching frames. `pulse`
sets the spacing for a repeated button press and `hold` sets how many frames it lasts.
`{"load":true}` returns to the supplied SNES state. The PR side uses the existing runner's
commands and `until` waits. Check observable results after each decision before taking the
next action. For example, give each answer its own path, use literal SNES button inputs
and `answer N` on PR where that mod enables it, and keep automatic message handling from
stepping through a menu. Where the game offers a retry, use separate loss and retry
checkpoints in the same path. For a reload path, load the prepared state or save again
and check which flags, rewards, party, and field state survived. Each named path starts
from fresh fixtures. Omit `--path` to run them all.

`"shot": true` on a phase adds screenshots from both harnesses and enables PR graphics for
the run. Use an output path without spaces for screenshots. By default the report goes
under `build/test_logs/event-replay-*`, with a subdirectory per path. `report.json` includes
both sides, the checkpoint verdicts, the runner's save result, and paths to logs and captures.
Exit status is 0 for a pass, 1 for a mismatch, and 2 for a missing observation, bad case, or
runner error.
