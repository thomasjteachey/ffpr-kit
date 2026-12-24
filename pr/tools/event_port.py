"""Inventory a patched FF6 ROM and build room scripts from reviewed bindings.

    python tools/event_port.py mod.sfc --json event-inventory.json
    python tools/event_port.py <mod> --module <its events module> --base jp --json event-inventory.json
"""
import argparse
import collections
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sys

import event_diff as D
import event_translate as T
import pr_script as S
import snes_events as E


def layout_problems(rom):
    """Check that the configured offsets describe the decoder's fixed-width map tables."""
    tables = rom.tables
    problems = []
    if not 0 <= tables.entrance <= len(rom.data) - 3 * (tables.maps + 1):
        problems.append("map entrances extend beyond the ROM")
    for name, offset, data_offset, stride in (
        ("event tile", tables.tile_ptrs, tables.tile_data, 5),
        ("NPC", tables.npc_ptrs, tables.npc_data, 9),
    ):
        size = 2 * (tables.maps + 2)
        raw = rom.data[offset:offset + size]
        if offset < 0 or len(raw) != size:
            problems.append(f"{name} pointer table at 0x{offset:06X} extends beyond the ROM")
            continue
        pointers = [int.from_bytes(raw[i:i + 2], "little") for i in range(0, size, 2)]
        bad = sum((right - left) % stride != 0 for left, right in zip(pointers, pointers[1:]))
        if bad:
            problems.append(f"{name} pointer table at 0x{offset:06X}: {bad} map spans misaligned for {stride}-byte records")
        if data_offset + min(pointers) < 0 or data_offset + max(pointers) > len(rom.data):
            problems.append(f"{name} records at base 0x{data_offset:06X} extend beyond the ROM")
    return problems


def inventory(vanilla, rom, *, programs=None):
    """List the source triggers and changed script units before making any PR assets."""
    problems = [f"{source.name}: {problem}" for source in (vanilla, rom) for problem in layout_problems(source)]
    report = {
        "schema": 1,
        "rom_sha256": hashlib.sha256(rom.data).hexdigest(),
        "base_sha256": hashlib.sha256(vanilla.data).hexdigest(),
        "layout_problems": problems,
    }
    if problems:
        return report
    base, patched = programs or tuple(E.Program(source).walk_all() for source in (vanilla, rom))
    changed = D.diff(vanilla, rom, programs=(base, patched), decoded_only=True)
    before, after = D.matched_entries(base, patched)
    for key in sorted(before.keys() & after.keys(), key=str):
        if before[key][3] != after[key][3]:
            changed.append({"key": key, "status": "binding", "before": before[key][3], "after": after[key][3]})
    triggers = collections.defaultdict(list)
    for index, row in enumerate(changed):
        for key in row["entries"] if "entries" in row else (row["key"],):
            triggers[key].append(index)
    def address(entry):
        return E.fmt(entry[0]) if entry is not None else None

    report.update({
        "coverage": patched.coverage(),
        "triggers": [
            {"map": key[0], "kind": key[1], "selector": key[2],
             "vanilla_entry": address(before.get(key)),
             "source_entry": address(after.get(key)),
             "source_detail": after[key][3] if key in after else None,
             "mode": after[key][2] if key in after else None,
             "changes": row_keys}
            for key, row_keys in sorted(triggers.items(), key=lambda item: str(item[0]))
        ],
        "changes": changed,
    })
    return report


@dataclass
class SceneDraft:
    scripts: list
    blockers: list
    review: list


def compile_scene(translator, entry, *, kind, object_type=None, mode="field", preamble=()):
    """Compile a bound trigger and all of its continuations. Keep diagnostics with the draft."""
    if not translator.pr_map:
        raise ValueError("Bind the trigger to a PR room before translating it")
    if kind not in ("entrance", "npc", "tile") or (kind == "tile" and object_type is None):
        raise ValueError("Bind the trigger to an entrance, NPC, or tile with a known object type")
    translator.pressed_a = T.trigger_uses_action(kind, object_type)
    if translator.battle_continuations is None:
        translator.battle_continuations = T.BattleContinuations(f"{translator.name}_after_battle")
    main = translator.translate(entry, mode, preamble=preamble)
    scripts = [(translator.pr_map, translator.name, main)]
    scripts.extend((room or translator.pr_map, name, script) for name, script, room in translator.after)
    blockers = [f"formation {f} has no PR party" for f in sorted(translator.needs_formations)]
    review = []
    if translator.pressed_a is False and T.action_facings(translator.prog, entry, mode) is not None:
        blockers.append("the event only answers the action button: bind an object to examine (type 5 or 10)")
    for (command_class, how), count in sorted(translator.report.items()):
        message = f"{command_class}: {how} ({count})"
        if how.startswith("stub:"):
            blockers.append(message)
        elif how in ("engine bit (as on a walk-in)", "learned arrival", "nearest point", "no-op", "repeat"):
            review.append(message)
    for room, name, script in scripts:
        blockers.extend(f"{room}/{name}: {error}" for error in T.check(script))
        # not_code and stubs in grafts are visible here even when they have no stub counter.
        for op in script["Mnemonics"]:
            if op["mnemonic"] == "SysCall":
                values = op["operands"].get("sValues") or ()
                if values and values[0].startswith("SNES:"):
                    blockers.append(f"{room}/{name}: {values[0]} at {op.get('comment') or 'unknown address'}")
    return SceneDraft(scripts, blockers, review)


def stage_scripts(mod, drafts, rooms, *, package_root=None):
    """Stage scripts and register their rooms in a MagiciteMod after checking the full batch.

    rooms maps PR room names to (map group, map folder). The caller supplies the trigger
    edits and script-table rows. package_root can provide rooms from another build stage.
    """
    drafts = list(drafts)
    blockers = [problem for draft in drafts for problem in draft.blockers]
    if blockers:
        raise ValueError("Unresolved event translation:\n" + "\n".join(blockers))
    packages, scripts = {}, {}
    root = Path(package_root) if package_root is not None else None
    for draft in drafts:
        for room, name, script in draft.scripts:
            if room not in rooms:
                raise ValueError(f"{name}: no package path for PR room {room}")
            group, folder = rooms[room]
            directory = f"Assets/GameAssets/Serial/Res/Map/{folder}"
            package = group, f"{directory}/package.json"
            if package not in packages:
                if package in mod.assets:
                    doc = json.loads(mod.assets[package][1])
                else:
                    source = root.joinpath(*package) if root is not None else None
                    if source is None or not source.is_file():
                        source = mod.data.asset_path(*package)
                    doc = json.loads(Path(source).read_text(encoding="utf-8-sig"))
                packages[package] = doc
            entry = next((item for item in packages[package]["map"] if item["name"] == room), None)
            if entry is None:
                raise ValueError(f"{name}: {package[1]} has no room {room}")
            S.register_room_assets(entry, scripts=[name])
            asset = group, f"{directory}/{room}/{name}.json"
            if asset in scripts and scripts[asset] != script:
                raise ValueError(f"{room}/{name}: multiple drafts emit different scripts at the same path")
            if asset in mod.assets and json.loads(mod.assets[asset][1]) != script:
                raise ValueError(f"{room}/{name}: conflicts with an asset already staged by the mod")
            scripts[asset] = script
    for asset, script in scripts.items():
        key = mod.assets[asset][0] if asset in mod.assets else None
        if key is None and not Path(mod.data.asset_path(*asset)).is_file():
            key = "/".join(asset[1].removesuffix(".json").split("/")[-2:])
        mod.asset(*asset, script, key=key)
    for package, doc in packages.items():
        key = mod.assets[package][0] if package in mod.assets else None
        mod.asset(*package, doc, key=key)


def main(argv=None):
    argv = E.cli_modules(list(sys.argv[1:] if argv is None else argv))
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", help="patched ROM or a loader name registered by --module")
    parser.add_argument("--base", default="us", help="vanilla loader name (us or jp)")
    parser.add_argument("--ranges", default="", help="extra event address ranges in hex, start-end")
    parser.add_argument("--module", action="append", help="import a title adapter that registers a ROM loader")
    parser.add_argument("--json", type=Path, required=True, help="inventory report destination")
    parser.add_argument("--songs", help="the ported mod's song table (tools/snes_music.py song_bgm.json, or its music "
                                        "folder): song commands play its songs")
    args = parser.parse_args(argv)
    if args.songs:
        print(f"song table: {T.use_mod_songs(args.songs)} songs from {args.songs}")
    ranges = [tuple(int(x, 16) for x in interval.split("-")) for interval in args.ranges.split(",") if interval]
    rom = E.load(args.source) if args.source in ("us", "jp") or args.source in E.LOADERS else D.rom_for(args.source, ranges)
    if not layout_problems(rom):
        from event_layout import grow_code_ranges

        grow_code_ranges(rom)
    report = inventory(E.load(args.base), rom)
    args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if report["layout_problems"]:
        for problem in report["layout_problems"]:
            print(problem, file=sys.stderr)
        print(f"Configure the ROM's map table offsets and load its adapter using --module. Report: {args.json}", file=sys.stderr)
        return 2
    counts = collections.Counter(row["status"] for row in report["changes"])
    coverage = report["coverage"]
    print(f"{rom.name}: {len(report['triggers'])} trigger candidates, {dict(counts)}")
    print(f"Undecoded instructions: {sum(coverage['unknown'].values())}; "
          f"unwalked entry points: {len(coverage['entries_not_code'])}; report: {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
