"""Review field event inventory, text, PR references, and known engine routines.

    python tools/event_coverage.py MyMod.sfc --dialogue-layout us --json build/coverage.json
    python tools/event_coverage.py loader --module my_mod_events --profile bindings.json --json build/coverage.json
"""
import argparse
from collections import defaultdict
from dataclasses import dataclass
import difflib
import hashlib
import json
from pathlib import Path
import sys
from typing import Callable

import event_diff as D
import event_port as P
import event_translate as T
import snes_disasm as S
import snes_events as E


@dataclass(frozen=True)
class DialogueReader:
    """A comparable representation and a reader returning {source ID: text or tokens}."""

    format: str
    read: Callable
    evidence: str


def us_dialogue(rom):
    import snes_dialog
    return dict(enumerate(snes_dialog.dialogs(rom)))


def jp_dialogue(rom):
    import dialog_map
    return dict(enumerate(dialog_map.jp_dialogs(rom.data)[:dialog_map.COUNT]))


DIALOGUE_READERS = {
    "us": DialogueReader("en-display", us_dialogue, "SNES dialogue pointers at CC/E602"),
    "jp": DialogueReader("jp-glyphs", jp_dialogue, "SNES dialogue pointers at CC/E602"),
}

# US v1.0 entry addresses and routine names also used by the battle audit.
US_ROUTINES = [
    {"id": "mul8x8", "base": "C2/4781", "size": 0x11},
    {"id": "div16by8", "base": "C2/4792", "size": 0x25},
    {"id": "rand256", "base": "C2/4B5A", "size": 0x0B},
]
DIRECT_REFERENCES = ("pack", "song", "sound", "item", "esper", "shop")
REFERENCE_KINDS = ("dialogue", "flag", "map", "arrival", *DIRECT_REFERENCES)
LOCAL_BITS = frozenset(T.SCRATCH) | frozenset(T.CHAR_BITS) | frozenset(T.ENGINE_BITS)


def source_key(value):
    """Spell source IDs in profile maps and stable report IDs."""
    return ":".join(map(str, value)) if isinstance(value, tuple) else str(value)


def references(ins):
    args = ins.args
    if "dlg" in args:
        yield "dialogue", E.dialog_key(ins)
    for key in DIRECT_REFERENCES:
        if key in args:
            yield key, args[key] & 0x7F if key == "song" and ins.name == "song" else args[key]
    bits = args.get("bits", ())
    if isinstance(args.get("bit"), tuple):
        bits = (*bits, args["bit"])
    for bit, _ in bits:
        if bit not in LOCAL_BITS:
            yield "flag", bit
    if "map" in args and args["map"] != E.PARENT_MAP:
        yield "map", args["map"]
        if ins.name in ("map", "map_fade", "v_map", "v_map2", "parent_map"):
            yield "arrival", (args["map"], args["x"], args["y"])


def digest(data):
    return hashlib.sha256(data).hexdigest()


def dialogue_comparison(vanilla, rom, base_reader, source_reader):
    result = {"status": "unassessed", "changes": []}
    if base_reader is None or source_reader is None:
        missing = [side for side, reader in (("base", base_reader), ("source", source_reader)) if reader is None]
        return dict(result, reason=f"No dialogue reader for: {', '.join(missing)}")
    result["readers"] = {
        "base": {"format": base_reader.format, "evidence": base_reader.evidence},
        "source": {"format": source_reader.format, "evidence": source_reader.evidence},
    }
    if base_reader.format != source_reader.format:
        return dict(result, reason="The dialogue readers use different comparison formats")
    try:
        before, after = base_reader.read(vanilla), source_reader.read(rom)
    except (IndexError, ValueError) as err:
        return dict(result, reason=f"Dialogue reader could not decode its configured layout: {err}")
    common = before.keys() & after.keys()
    if not common:
        return dict(result, reason="The dialogue readers supplied no shared source IDs")
    result.update(status="assessed", compared=len(common), base_only=len(before.keys() - common),
                  source_only=len(after.keys() - common))
    for key in sorted(common, key=source_key):
        if before[key] != after[key]:
            result["changes"].append({
                "id": f"dialogue/{source_key(key)}", "dialogue_id": key,
                "base_sha256": digest(json.dumps(before[key], ensure_ascii=False).encode("utf-8")),
                "source_sha256": digest(json.dumps(after[key], ensure_ascii=False).encode("utf-8")),
            })
    return result


def routine_window(rom, address, size):
    end = address + size - 1
    first_offset, last_offset = rom.offset(address), rom.offset(end)
    if first_offset is None or last_offset != first_offset + size - 1:
        raise ValueError(f"{S.snes_str(address)} through {S.snes_str(end)} is not a contiguous ROM window")
    return rom.read(address, size)


def routine_listing(rom, address, size, m8, x8):
    end = address + size
    lines, stack = [], []
    while address < end:
        ins = S.decode(rom, address, m8, x8)
        address += ins.size
        if address > end:
            raise ValueError(f"an instruction crosses the window ending at {S.snes_str(end - 1)}")
        lines.append(str(ins))
        if ins.mn == "PHP":
            stack.append((m8, x8))
        elif ins.mn == "PLP" and stack:
            m8, x8 = stack.pop()
        else:
            m8, x8 = S.apply_flags(ins, m8, x8)
    return lines


def engine_comparison(vanilla, rom, routines):
    if not routines:
        return {"status": "unassessed", "reason": "No known routine windows configured", "routines": []}
    base, source = S.Rom(vanilla.data), S.Rom(rom.data)
    rows = []
    for routine in sorted(routines, key=lambda row: row["id"]):
        start = S.parse_addr(routine["base"])
        target = S.parse_addr(routine.get("source", routine["base"]))
        size = routine["size"]
        row = {"id": f"routine/{routine['id']}", "base_address": S.snes_str(start),
               "source_address": S.snes_str(target), "size": size}
        if "evidence" in routine:
            row["evidence"] = routine["evidence"]
        rows.append(row)
        try:
            before, after = routine_window(base, start, size), routine_window(source, target, size)
        except ValueError as err:
            row.update(status="unassessed", reason=str(err))
            continue
        row.update(base_sha256=digest(before), source_sha256=digest(after))
        if before == after:
            row["status"] = "unchanged"
            continue
        row.update(status="changed", changed_bytes=sum(a != b for a, b in zip(before, after)))
        widths = routine.get("m8", True), routine.get("x8", True)
        try:
            lines = routine_listing(base, start, size, *widths)
            patched_lines = routine_listing(source, target, size, *widths)
        except ValueError as err:
            row["disassembly"] = {"status": "unassessed", "reason": str(err)}
        else:
            row["disassembly"] = {"status": "assessed", "diff": list(difflib.unified_diff(
                lines, patched_lines, fromfile="base", tofile="source", n=2, lineterm=""))}
    assessed = sum(row["status"] != "unassessed" for row in rows)
    status = "assessed" if assessed == len(rows) else "partial" if assessed else "unassessed"
    return {"status": status, "routines": rows}


def trigger_id(key):
    map_id, kind, selector = key
    stem = f"trigger/{map_id}/{kind}"
    return stem if selector is None else f"{stem}/{source_key(selector)}"


def sites_reached(prog, start, map_id, mode):
    todo, seen = [(start, mode, None)], set()
    while todo:
        off, mode, last = todo.pop()
        if (off, mode) in seen:
            continue
        seen.add((off, mode))
        yield off, mode
        ins = prog.code.get((off, mode))
        if ins is None:
            continue
        if "dlg" in ins.args:
            last = E.dialog_key(ins)
        todo.extend((target, mode, last) for _, target in ins.targets)
        if ins.flow not in ("choice", "end") and off not in prog.dead and off not in prog.map_ends:
            next_off = off + ins.size
            next_mode = prog._next_mode(ins, next_off, map_id, last)
            if next_mode is not None:
                todo.append((next_off, next_mode, last))


def link_sites(prog, entries, sites, unwalked):
    if not sites:
        return
    roots = defaultdict(list)
    for key, (off, map_id, mode, _) in entries.items():
        if key not in unwalked:
            roots[off, map_id, mode].append(trigger_id(key))
    for (off, map_id, mode), ids in roots.items():
        for at in sites_reached(prog, off, map_id, mode):
            if at in sites:
                sites[at]["triggers"].extend(ids)
    for site in sites.values():
        site["triggers"].sort()


def event_findings(program, entries, dialogue, mappings):
    sites, occurrences = {}, defaultdict(set)
    gaps = defaultdict(set)
    names = {}
    for at, ins in program.code.items():
        names[at] = ins.name
        for kind, key in references(ins):
            occurrences[kind, source_key(key)].add(at)
        for action, _ in ins.args.get("actions", ()):
            if action.startswith("?"):
                gaps["object-action", ins.mode, action[1:]].add(at)
    for (mode, opcode), addresses in program.unknown_at.items():
        gaps["command", mode, f"{opcode:02X}" if opcode is not None else "unreadable"].update(
            (off, mode) for off in addresses)

    def evidence(addresses):
        return [
            sites.setdefault((off, mode), {"address": E.fmt(off), "mode": mode,
                                          "command": names.get((off, mode)), "triggers": []})
            for off, mode in sorted(addresses)
        ]

    for row in dialogue["changes"]:
        row["sites"] = evidence(occurrences.get(("dialogue", source_key(row["dialogue_id"])), ()))
    summaries = {kind: {"status": "assessed", "seen": 0, "unresolved": 0, "ambiguous": 0}
                 if kind in mappings else {"status": "unassessed", "seen": 0, "reason": "No PR mapping supplied"}
                 for kind in REFERENCE_KINDS}
    findings = []
    for (kind, key), addresses in sorted(occurrences.items()):
        counts = summaries[kind]
        counts["seen"] += 1
        if kind not in mappings:
            continue
        candidates = sorted(set(mappings[kind].get(key, ())))
        if len(candidates) != 1:
            state = "ambiguous" if candidates else "unresolved"
            counts[state] += 1
            findings.append({"id": f"reference/{kind}/{key}", "kind": kind, "source_id": key,
                             "status": state, "candidates": candidates, "sites": evidence(addresses)})
    undecoded = [
        {"id": f"undecoded/{kind}/{mode}/{opcode}", "kind": kind, "mode": mode, "opcode": opcode,
         "sites": evidence(addresses)}
        for (kind, mode, opcode), addresses in sorted(gaps.items())
    ]
    bad = {(off, kind, map_id, json.dumps(detail)) for off, kind, map_id, detail in program.bad_entries}
    unwalked = {key for key, (off, map_id, _, detail) in entries.items()
                if (off, key[1], map_id, json.dumps(detail)) in bad}
    link_sites(program, entries, sites, unwalked)
    for key in sorted(unwalked, key=trigger_id):
        off, _, mode, _ = entries[key]
        identity = trigger_id(key)
        undecoded.append({"id": f"undecoded/entry/{identity}", "kind": "unwalked-entry",
                          "sites": [{"address": E.fmt(off), "mode": mode, "triggers": [identity]}]})
    reference_status = "assessed" if len(mappings) == len(REFERENCE_KINDS) else "partial" if mappings else "unassessed"
    return ({"status": reference_status, "kinds": summaries, "findings": findings},
            {"status": "assessed", "findings": undecoded})


def kit_reference_maps():
    """The learned ties available locally for sources that retain vanilla reference IDs."""
    mappings, evidence = {}, {}
    if Path(T.MAPS_FILE).is_file():
        tables = T.maps()
        for kind, table in (("flag", "flags"), ("map", "maps"), ("arrival", "arrivals"),
                            ("song", "bgm"), ("sound", "se")):
            mappings[kind] = {source_key(key): [source_key(value)] for key, value in tables[table].items()}
            evidence[kind] = [T.MAPS_FILE]
        if Path(T.OVERRIDES_FILE).is_file():
            evidence["flag"].append(T.OVERRIDES_FILE)
    if Path(T.DIALOG_MAP).is_file():
        # A dialogue may have several message and choice keys in one PR binding.
        mappings["dialogue"] = {str(key): [" ".join(values)] for key, values in T.dialog_keys().items()}
        evidence["dialogue"] = [T.DIALOG_MAP]
    return mappings, evidence


def coverage(vanilla, rom, *, base_dialogue=None, source_dialogue=None, mappings=None, routines=None):
    """Return a JSON-ready report. Reference maps use source_key() and lists of PR candidate IDs."""
    dialogue = dialogue_comparison(vanilla, rom, base_dialogue, source_dialogue)
    engine = engine_comparison(vanilla, rom, routines)
    result = {"schema": 1, "base": vanilla.name, "source": rom.name, "dialogue": dialogue, "engine": engine}
    programs = None
    if not (P.layout_problems(vanilla) or P.layout_problems(rom)):
        programs = tuple(E.Program(source).walk_all() for source in (vanilla, rom))
    inventory = result["inventory"] = P.inventory(vanilla, rom, programs=programs)
    if programs is None:
        reason = "Event inventory could not decode the configured map tables"
        result["references"] = {"status": "unassessed", "reason": reason, "findings": []}
        result["undecoded"] = {"status": "unassessed", "reason": reason, "findings": []}
        return result
    _, entries = D.matched_entries(*programs)
    result["event_entries"] = {
        trigger_id(key): {"map": key[0], "kind": key[1], "selector": key[2], "entry": E.fmt(value[0])}
        for key, value in sorted(entries.items(), key=lambda item: trigger_id(item[0]))
    }
    for row in inventory["triggers"]:
        row["id"] = trigger_id((row["map"], row["kind"], row["selector"]))
    result["references"], result["undecoded"] = event_findings(programs[1], entries, dialogue, mappings or {})
    return result


def load_profile(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.keys() - {"references", "routines"}:
        raise ValueError("Profile accepts references and routines")
    mappings = data.get("references", {})
    if not isinstance(mappings, dict) or mappings.keys() - set(REFERENCE_KINDS):
        raise ValueError(f"Reference mapping kinds must be among {', '.join(REFERENCE_KINDS)}")
    for kind, mapping in mappings.items():
        if not isinstance(mapping, dict) or any(not isinstance(candidates, list)
                or any(not isinstance(candidate, str) or not candidate for candidate in candidates)
                for candidates in mapping.values()):
            raise ValueError(f"Reference mappings for {kind} must map source IDs to lists of candidate IDs")
    routines = data.get("routines", [])
    if not isinstance(routines, list):
        raise ValueError("Routine windows must be a list")
    ids = set()
    for row in routines:
        if not isinstance(row, dict) or not {"id", "base", "size"} <= row.keys():
            raise ValueError("Each routine needs id, base, and size")
        name, size = row["id"], row["size"]
        if not isinstance(name, str) or not name or "/" in name or name in ids:
            raise ValueError("Routine IDs must be unique, nonempty strings with no slash")
        ids.add(name)
        if type(size) is not int or size < 1:
            raise ValueError(f"Routine {name} needs a positive integer size")
        for value in (row["base"], row.get("source", row["base"])):
            address = S.parse_addr(value) if isinstance(value, str) else -1
            if not 0 <= address <= 0xFFFFFF or (address & 0xFFFF) + size > 0x10000:
                raise ValueError(f"Routine {name} must fit within one SNES bank")
        if any(type(row.get(width, True)) is not bool for width in ("m8", "x8")):
            raise ValueError(f"Routine {name} widths must be booleans")
    return data


def summary(report):
    inventory, dialogue = report["inventory"], report["dialogue"]
    refs, undecoded, engine = report["references"], report["undecoded"], report["engine"]
    unresolved = sum(row["status"] == "unresolved" for row in refs["findings"])
    ambiguous = sum(row["status"] == "ambiguous" for row in refs["findings"])
    changed_routines = sum(row["status"] == "changed" for row in engine["routines"])
    text = (f"{len(dialogue['changes'])} same-ID text changes in {dialogue['compared']} IDs"
            if dialogue["status"] == "assessed" else "dialogue unassessed")
    gaps = (f"{len(undecoded['findings'])} decode findings"
            if undecoded["status"] == "assessed" else "decoding unassessed")
    triggers = ("inventory unassessed" if inventory["layout_problems"] else
                f"{len(inventory['triggers'])} changed inventory triggers")
    references_text = ("references unassessed" if refs["status"] == "unassessed" else
                       f"{unresolved} unresolved and {ambiguous} ambiguous references ({refs['status']})")
    engine_text = ("engine unassessed" if engine["status"] == "unassessed" else
                   f"{changed_routines}/{len(engine['routines'])} routine windows changed ({engine['status']})")
    return f"{report['source']}: {triggers}, {text}, {references_text}, {gaps}, {engine_text}"


def main(argv=None):
    argv = E.cli_modules(list(sys.argv[1:] if argv is None else argv))
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", help="patched ROM path or registered loader")
    parser.add_argument("--base", default="us", help="base ROM loader (default: us)")
    parser.add_argument("--module", action="append", help="import a module that registers a ROM loader")
    parser.add_argument("--ranges", default="", help="extra event address ranges in hex, start-end")
    parser.add_argument("--dialogue-layout", choices=DIALOGUE_READERS, help="use a known dialogue reader for the source")
    parser.add_argument("--kit-references", action="store_true", help="check a compatible source against the kit's learned PR ties")
    parser.add_argument("--profile", type=Path, help="JSON with PR reference candidates and/or engine routine windows")
    parser.add_argument("--json", type=Path, required=True, help="coverage report destination")
    args = parser.parse_args(argv)
    try:
        profile = load_profile(args.profile) if args.profile else {}
        ranges = [tuple(int(x, 16) for x in interval.split("-")) for interval in args.ranges.split(",") if interval]
        if any(len(bounds) != 2 or bounds[0] >= bounds[1] for bounds in ranges):
            raise ValueError("Event ranges must be increasing hexadecimal start-end pairs")
        vanilla = E.load(args.base)
        registered = args.source in {"us", "jp"} or args.source in E.LOADERS
        rom = E.load(args.source) if registered else D.rom_for(args.source, ranges)
    except (OSError, ValueError) as err:
        parser.error(str(err))
    source_reader = DIALOGUE_READERS[args.dialogue_layout] if args.dialogue_layout else getattr(
        rom, "coverage_dialogue", DIALOGUE_READERS.get(args.source))
    base_reader = getattr(vanilla, "coverage_dialogue", DIALOGUE_READERS.get(args.base))
    default_routines = US_ROUTINES if args.base == "us" and (not registered or args.source == "us") else ()
    mappings, mapping_files = kit_reference_maps() if args.kit_references else ({}, {})
    for kind, mapping in profile.get("references", {}).items():
        mappings[kind] = mapping
        mapping_files[kind] = [str(args.profile)]
    report = coverage(vanilla, rom, base_dialogue=base_reader, source_dialogue=source_reader,
                      mappings=mappings, routines=profile.get("routines", default_routines))
    if "kinds" in report["references"]:
        for kind, files in mapping_files.items():
            report["references"]["kinds"][kind]["evidence"] = files
    if args.profile:
        report["profile_file"] = str(args.profile)
    args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(summary(report))
    for problem in report["inventory"]["layout_problems"]:
        print(problem, file=sys.stderr)
    print(f"Report written to {args.json}")
    return 2 if report["inventory"]["layout_problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
