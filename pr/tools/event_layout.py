"""Find FF6 field event tables and write a reviewable ROM loader.

    python tools/event_layout.py MyMod.sfc --json layout.json --scaffold my_mod_events.py
    python tools/event_layout.py <mod> --module <its events module> --json layout.json
"""
import argparse
from collections import defaultdict
from copy import copy
import hashlib
import json
from math import gcd
import os
from pathlib import Path
import re
import struct
import sys

import event_port as EP
import snes_events as E


RECORDS = {
    "entrance": ("entrance",),
    "tile": ("tile_ptrs", "tile_data"),
    "npc": ("npc_ptrs", "npc_data"),
}
WIDTHS = {"entrance": 3, "tile": 5, "npc": 9}
FIELDS = tuple(field for fields in RECORDS.values() for field in fields)

# Match the field loader instructions around long indexed LDA operands. This
# allows the routines and their operands to move, including into ExHiROM.
_SPAN_READ = rb"\xC2\x20\xA5\x82\x0A\xAA\xBF(...)\x85\x1E\xBF(...)"
_READS = (
    (("entrance",) * 3, (0, 1, 2),
     rb"\xBF(...)\x8D\x25\x06\x85\x2A\xBF(...)\x8D\x26\x06\x85\x2B\xBF(...)\x8D\x27\x06"),
    (("tile_ptrs",) * 2, (2, 0), _SPAN_READ + rb"\xC5\x1E\xF0.\xAA"),
    (("tile_data",), (0,), rb"\xBF(...)\xC5\xAF\xF0.\x8A\x18\x69(.)\x00\xAA\xE4\x1E\xD0"),
    (("npc_ptrs",) * 2, (2, 0), _SPAN_READ + rb"\xAA\x7B\xE2\x20"),
    (("npc_data",) * 3, (0, 1, 2),
     rb"\xBF(...)\x99\x89\x08\xBF(...)\x99\x8A\x08\xBF(...)\x29\x03\x99\x8B\x08"),
)


def engine_reads(rom):
    """Return table-base references consistent across all operands of a read pattern."""
    out = {field: defaultdict(list) for field in FIELDS}
    for fields, displacements, pattern in _READS:
        for match in re.finditer(pattern, rom.data, re.DOTALL):
            operands = [int.from_bytes(match[i], "little") for i in range(1, len(fields) + 1)]
            bases = {address - delta for address, delta in zip(operands, displacements)}
            if len(bases) != 1:
                continue
            base = bases.pop()
            bank, address = base >> 16, base & 0xFFFF
            if bank < 0 or bank in (0x7E, 0x7F) or (bank & 0x40 == 0 and address < 0x8000):
                continue
            offset = E.file_offset(bank, address, rom.size)
            if offset >= rom.size:
                continue
            evidence = {"instructions": [match.start(i) - 1 for i in range(1, len(fields) + 1)]}
            if match.lastindex > len(fields):
                evidence["record_size"] = match[match.lastindex][0]
            out[fields[0]][offset].append(evidence)
    return out


def packed_offsets(data, count, width):
    """Find co-located 16-bit pointer tables whose records start after the sentinel."""
    # Very short spans with no engine references make weak ROM-wide signatures.
    if count < 16:
        return
    start = struct.pack("<H", 2 * (count + 1))
    offset = data.find(start)
    while 0 <= offset <= len(data) - 2 * (count + 1):
        sample = struct.unpack_from("<8H", data, offset)
        if all(right >= left and (right - left) % width == 0 for left, right in zip(sample, sample[1:])):
            yield offset
        offset = data.find(start, offset + 1)


def _record_span(data, count, width, pointers, base, evidence):
    pointer_end = pointers + 2 * (count + 1)
    if pointers < 0 or pointer_end > len(data):
        return {}, ["pointer table extends beyond the ROM"]
    offsets = struct.unpack_from(f"<{count + 1}H", data, pointers)
    deltas = [right - left for left, right in zip(offsets, offsets[1:])]
    misaligned = sum(delta % width != 0 for delta in deltas)
    descending = [i for i, delta in enumerate(deltas) if delta < 0]
    first, end = base + min(offsets), base + max(offsets)
    span = {
        "pointer_bytes": [pointers, pointer_end],
        "record_bytes": [first, end],
        "record_count": sum(max(delta, 0) // width for delta in deltas),
        "populated_maps": sum(delta > 0 for delta in deltas),
        "descending_map_ids": descending,
        "misaligned_spans": misaligned,
        "span_gcd": gcd(*deltas),
        "packed": pointers == base and first == pointer_end,
    }
    issues = []
    if misaligned:
        issues.append(f"{misaligned} map spans misaligned for {width}-byte records")
    # The reader treats a descending final span as empty. A few expanded
    # tables also have an unused penultimate span after a repeated pointer.
    unused_tail = descending == [count - 1] or (
        count >= 3 and descending == [count - 2] and deltas[-3] == 0
    )
    if descending and not unused_tail:
        issues.append("pointer sequence descends before its unused tail")
    if base < 0 or first < 0 or end > len(data):
        issues.append("records extend beyond the ROM")
    if first < pointer_end and pointers < end:
        issues.append("record data overlaps the pointer table")
    if not span["record_count"]:
        issues.append("no populated records")
    strides = {ref["record_size"] for ref in evidence if "record_size" in ref}
    if strides and strides != {width}:
        issues.append(f"engine record stride {sorted(strides)} differs from the decoder's {width}")
    return span, issues


def _reference_quality(rom, kind):
    total = in_range = first_command = coherent = decorations = 0
    targets = set()
    for off, tag, map_id, _ in E.entry_points(rom, kind=kind):
        if tag == "npc_object":
            decorations += 1
            continue
        total += 1
        if not rom.tables.is_code(off) or E.event_file(off, rom.size) >= rom.size:
            continue
        in_range += 1
        targets.add(off)
        mode = "vehicle" if kind == "tile" and map_id in E.WORLD_MAPS else "field"
        context = {"map": map_id}
        last_dialog = None
        try:
            for step in range(3):
                cmd = E.decode(rom, off, context, last_dialog, mode)
                if cmd is None or len(cmd.raw) != cmd.size:
                    break
                first_command += step == 0
                if cmd.targets or cmd.flow == "end" or cmd.next_mode != mode or step == 2:
                    coherent += 1
                    break
                if cmd.cls == "dialog" and "dlg" in cmd.args:
                    last_dialog = E.dialog_key(cmd)
                off += cmd.size
                if not rom.tables.is_code(off):
                    break
        except (IndexError, ValueError):
            # Random candidate bytes can truncate a variable-length command.
            continue
    return {"total": total, "in_code_ranges": in_range, "decoded": first_command,
            "coherent": coherent, "distinct_targets": len(targets), "decorations": decorations}


def _candidate(rom, kind, count, offsets, reads):
    width = WIDTHS[kind]
    refs = {field: reads[field].get(offset, []) for field, offset in offsets.items()}
    if kind == "entrance":
        start = offsets["entrance"]
        stop = start + count * width
        span = {"record_bytes": [start, stop]}
        issues = [] if 0 <= start <= stop <= rom.size else ["entrances extend beyond the ROM"]
    else:
        pointers, base = offsets.values()
        span, issues = _record_span(rom.data, count, width, pointers, base, refs[f"{kind}_data"])
    row = {"offsets": offsets, "record_size": width, "engine_reads": refs, "span": span, "issues": issues}
    if issues:
        return row
    trial = copy(rom)
    trial.tables = E.Tables(**(vars(rom.tables) | offsets | {"maps": count - 1}))
    quality = row["references"] = _reference_quality(trial, kind)
    total = quality["total"]
    if total and quality["in_code_ranges"] * 10 < total * 9:
        issues.append("fewer than 90% of references are in the configured code ranges")
    # Recognizable engine reads can corroborate a table with custom event
    # commands. Unreferenced data needs stronger evidence from the scripts.
    threshold = 65 if any(refs.values()) else 80
    if not total or quality["coherent"] * 100 < total * threshold:
        issues.append(f"fewer than {threshold}% of references decode coherently")
    if not any(refs.values()) and quality["distinct_targets"] < min(4, total):
        issues.append("too few distinct targets without an engine reference")
    return row


def _score(row):
    quality = row.get("references", {})
    return (sum(bool(hits) for hits in row["engine_reads"].values()),
            20 * quality.get("coherent", 0) // (quality.get("total") or 1))


def _table_report(rom, kind, count, reads, selected):
    fields = RECORDS[kind]
    locations = {field: {getattr(rom.tables, field), *reads[field]} for field in fields}
    if kind != "entrance":
        ptrs, data = fields
        locations[ptrs].update(packed_offsets(rom.data, count, WIDTHS[kind]))
        if ptrs in selected:
            locations[ptrs].add(selected[ptrs])
        if data in selected:
            locations[data].add(selected[data])
        pairs = ({ptrs: pointer, data: base}
                 for pointer in sorted(locations[ptrs])
                 for base in sorted(locations[data] | {pointer}))
    else:
        pairs = ({"entrance": start} for start in sorted(locations["entrance"] | set(selected.values())))
    rows = [_candidate(rom, kind, count, offsets, reads) for offsets in pairs]
    rows.sort(key=lambda row: (not row["issues"], _score(row)), reverse=True)
    eligible = []
    for row in rows:
        offsets = row["offsets"]
        conflicts = [field for field in fields if reads[field] and offsets[field] not in reads[field]]
        row["conflicting_engine_reads"] = conflicts
        if row["issues"] or any(offsets[field] != value for field, value in selected.items()):
            continue
        if any(field not in selected for field in conflicts):
            continue
        eligible.append(row)
    winners = [row for row in eligible if _score(row) == _score(eligible[0])]
    status = "unknown" if not winners else "resolved" if len(winners) == 1 else "ambiguous"
    return {"status": status, "selected": winners[0]["offsets"] if status == "resolved" else None,
            "candidates": rows}


def _review_count(rom, count, reads, selected):
    reports = {kind: _table_report(rom, kind, count, reads,
                                  {field: selected[field] for field in RECORDS[kind] if field in selected})
               for kind in RECORDS}
    choices = [report["selected"] for report in reports.values() if report["selected"]]
    packed = sum(row["offsets"] == report["selected"] and row["span"].get("packed", False)
                 for report in reports.values() for row in report["candidates"])
    return {"map_count": count, "tables": reports, "resolved_tables": len(choices), "packed_tables": packed}


EVENT_SPACE = 0x360000     # event addresses CA/0000-FF/FFFF (commands store 24-bit offsets from CA/0000)


COMMANDS = 0x98C4          # the engine's table of command handlers (C0/98C4: a word per command from 35)
NO_COMMAND = 0xB91A        # what vanilla's unused commands point at


def _handler_length(data, at, steps=400):
    """A handler's command length: it ends in LDA #n : JMP 9B5C (or 9B70, one frame later). None when it isn't read."""
    menu, zeroed = False, False
    for _ in range(steps):
        op = data[at:at + 5]
        if op[0] == 0xA9 and op[2] == 0x4C and op[3:5] in (b"\x5C\x9B", b"\x70\x9B"):
            return op[1], menu and zeroed
        if op[:3] == b"\x9C\x00\x02":              # STZ $0200: the menu to open is the party's own
            zeroed = True
        if op[:3] == b"\x20\xCA\xC6":              # JSR C6CA: opens a menu
            menu = True
        if op[0] in (0x60, 0x6B, 0x40):            # RTS, RTL, RTI
            return None
        at = op[1] | op[2] << 8 if op[0] == 0x4C else at + 1
    return None


def grow_commands(rom):
    """Commands a mod gave the event engine (vanilla's unused numbers with handlers of their own) join the ROM's
    dialect, with the length the handler itself steps by, so its scripts are read past them: "main_menu" for one that
    opens the party's menu, "mod_XX" for the rest. -> {number: name} added."""
    added, rows = {}, []
    for number in range(0x35, 0x100):
        at = COMMANDS + (number - 0x35) * 2
        handler = int.from_bytes(rom.data[at:at + 2], "little")
        if number in rom.dialect.ops or handler == NO_COMMAND:
            continue
        found = _handler_length(rom.data, handler)
        if found and 1 <= found[0] <= 5:
            size, menu = found
            added[number] = "main_menu" if menu else f"mod_{number:02X}"
            fields = " ".join(f"{field}:b" for field in "abcd"[:size - 1])
            rows.append((number, added[number], size, fields, "next", "menu" if menu else "misc"))
    if rows:
        rom.dialect = copy(rom.dialect)
        rom.dialect.ops = dict(rom.dialect.ops)
        for row in rows:
            rom.dialect.ops[row[0]] = E.Op(*row)
    return added


def grow_code_ranges(rom, rounds=8):
    """Event code a mod keeps outside its code ranges (more banks of scripts its calls and jumps lead to): each bank a
    decoded instruction's target lies in, when the target decodes as code, joins rom.tables.code_ranges, until no walk
    finds another. The mod's own commands come first (grow_commands): a script is only read up to one it does not know.
    -> the banks added (event addresses of their first byte)."""
    grow_commands(rom)
    added = []
    for _ in range(rounds):
        prog = E.Program(rom).walk_all()
        wide = copy(rom)
        wide.tables = copy(rom.tables)
        wide.tables.code_ranges = [(0, EVENT_SPACE)]
        probe = E.Program(wide)
        new = set()
        for (mode, _), offs in prog.unknown_at.items():
            for off in offs:
                ins = E.decode(wide, off, {"map": None}, None, mode)
                if ins is None:
                    continue
                for _, target in ins.targets:
                    bank = target & ~0xFFFF
                    if (not rom.tables.is_code(target) and bank not in new
                            and probe._falls_into_code(target, None, None, ins.next_mode
                                                       if ins.next_mode in ("field", "vehicle") else mode, strict=True)):
                        new.add(bank)
        if not new:
            break
        ranges = sorted(list(rom.tables.code_ranges) + [(b, min(b + 0x10000, EVENT_SPACE)) for b in new])
        merged = [list(ranges[0])]
        for lo, hi in ranges[1:]:
            if lo <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], hi)
            else:
                merged.append([lo, hi])
        rom.tables.code_ranges = [tuple(r) for r in merged]
        added += sorted(new)
    return added


def discover(rom, *, map_count=None, selected=None):
    """Rank layouts supported by the decoder and retain evidence for manual review."""
    selected = selected or {}
    reads = engine_reads(rom)
    counts = (map_count,) if map_count is not None else (416, 512)
    reviews = [_review_count(rom, count, reads, selected) for count in counts]

    def count_score(review):
        return (sum(table["status"] != "unknown" for table in review["tables"].values()),
                review["packed_tables"], review["resolved_tables"])

    reviews.sort(key=count_score, reverse=True)
    problems = []
    report = {
        "schema": 1,
        "rom_sha256": hashlib.sha256(rom.data).hexdigest(),
        "initial_layout_problems": EP.layout_problems(rom),
        "map_count": None,
        "selected": None,
        "problems": problems,
        "map_count_candidates": reviews,
    }
    review = reviews[0]
    if not count_score(review)[0]:
        report["status"] = "unknown"
        problems.append("no table layout has sufficient evidence")
        return report
    if len(reviews) > 1 and count_score(reviews[1]) == count_score(review):
        report["status"] = "ambiguous"
        problems.append("map count is ambiguous; review the candidates or supply --map-count")
        return report
    report["map_count"] = review["map_count"]
    tables = review["tables"]
    for kind, table in tables.items():
        if table["status"] != "resolved":
            problems.append(f"{kind} layout is {table['status']}")
    if problems:
        report["status"] = "unknown" if any(table["status"] == "unknown" for table in tables.values()) else "ambiguous"
        return report
    offsets = {field: value for table in tables.values() for field, value in table["selected"].items()}
    chosen = vars(rom.tables) | offsets | {"maps": report["map_count"] - 1}
    trial = copy(rom)
    trial.tables = E.Tables(**chosen)
    problems.extend(EP.layout_problems(trial))
    spans = []
    for kind, table in tables.items():
        span = next(row["span"] for row in table["candidates"] if row["offsets"] == table["selected"])
        for label in ("pointer_bytes", "record_bytes"):
            if label in span:
                start, stop = span[label]
                spans.append((start, stop, f"{kind} {label}"))
    spans.sort()
    for (_, stop, first), (start, _, second) in zip(spans, spans[1:]):
        if stop > start:
            problems.append(f"{first} overlaps {second}")
    if problems:
        report["status"] = "unknown"
        return report
    vanilla = E.Tables()
    report["status"] = ("vanilla" if chosen["maps"] == vanilla.maps
                        and all(value == getattr(vanilla, field) for field, value in offsets.items())
                        else "resolved")
    report["selected"] = chosen
    return report


def scaffold(rom, report, destination, loader, *, adapter=None, dialect="us"):
    """Render a loader using the proposed offsets and preserve an existing dialect if supplied."""
    destination = Path(destination)
    tables = report["selected"]
    if tables is None:
        raise ValueError("a complete layout is required to generate a scaffold")
    if adapter and adapter[0] == loader:
        raise ValueError("the scaffold loader must have a different name from the source adapter")
    lines = ['"""FF6 field event adapter. Review command and dialogue coverage with event_port.py."""',
             f"# Headerless ROM SHA-256: {report['rom_sha256']}"]
    if adapter is None:
        lines.extend(("from pathlib import Path", "", "import snes_events as E"))
    else:
        source, modules = adapter
        lines.extend(("from copy import copy", "import importlib", "", "import snes_events as E", ""))
        lines.extend(f"importlib.import_module({module!r})" for module in modules)
    lines.extend(("", "", "TABLES = E.Tables(", f"    maps={tables['maps']},"))
    lines.extend(f"    {field}=0x{tables[field]:06X}," for field in (*FIELDS, "code_end"))
    ranges = ", ".join(f"(0x{lo:X}, 0x{hi:X})" for lo, hi in tables["code_ranges"])
    lines.extend((f"    code_ranges=[{ranges}],", ")", "", "", "def load(name):"))
    if adapter is None:
        source_path = Path(rom.path).absolute()
        try:
            source_path = Path(os.path.relpath(source_path, destination.absolute().parent))
        except ValueError:
            pass  # different Windows drive
        lines.extend((f"    path = Path(__file__).resolve().parent / {source_path.as_posix()!r}",
                      f"    rom = E.Rom(path, E.{dialect.upper()}_DIALECT, TABLES, name=name)",
                      f"    rom.dialog_choices = E.dialog_choices(rom{', kanji=(0x1C, 0x1D, 0x1E, 0x1F)' if dialect == 'jp' else ''})"))
    else:
        lines.extend((f"    rom = copy(E.load({source!r}))", "    rom.tables = TABLES", "    rom.name = name"))
    lines.extend(("    return rom", "", "", f"E.LOADERS[{loader!r}] = load", ""))
    return "\n".join(lines)


def _ranges(text):
    pairs = []
    for span in text.split(","):
        left, right = (int(value, 16) for value in span.split("-"))
        if not 0 <= left < right <= 0x1000000:
            raise ValueError(f"invalid event code range {span}")
        pairs.append((left, right))
    return pairs


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", help="ROM file, us, jp, or a registered ROM loader")
    parser.add_argument("--module", action="append", default=[], help="module registering a source loader")
    parser.add_argument("--dialect", choices=("us", "jp"), default="us", help="command dialect for a ROM file")
    parser.add_argument("--map-count", type=int, help="number of maps, including map 0")
    parser.add_argument("--code-end", type=lambda value: int(value, 16), help="NPC decoration threshold in event hex")
    parser.add_argument("--ranges", help="replace code ranges with comma-separated start-end event hex offsets")
    parser.add_argument("--select", action="append", default=[], metavar="FIELD=OFFSET", help="select a file offset in hex")
    parser.add_argument("--json", type=Path, help="write the ranked evidence")
    parser.add_argument("--scaffold", type=Path, help="write a Python adapter for the selected layout")
    parser.add_argument("--loader", help="loader name for the scaffold (defaults to its file stem)")
    args = parser.parse_args(argv)
    if args.map_count is not None and not 1 <= args.map_count <= 512:
        parser.error("--map-count must be between 1 and 512")
    if args.code_end is not None and not 0 <= args.code_end <= 0x40000:
        parser.error("--code-end must be within the 18-bit NPC event address space")
    if args.loader and not args.scaffold:
        parser.error("--loader requires --scaffold")
    try:
        E.cli_modules([arg for module in args.module for arg in ("--module", module)])
        registered = args.source in ("us", "jp") or args.source in E.LOADERS
        rom = E.load(args.source) if registered else E.Rom(
            args.source, E.JP_DIALECT if args.dialect == "jp" else E.US_DIALECT,
            name=Path(args.source).name)
        rom = copy(rom)
        settings = vars(rom.tables).copy()
        if args.ranges:
            settings["code_ranges"] = _ranges(args.ranges)
        if args.code_end is not None:
            settings["code_end"] = args.code_end
        rom.tables = E.Tables(**settings)
        offsets = {}
        for selection in args.select:
            field, offset = selection.split("=", 1)
            if field not in FIELDS or field in offsets:
                raise ValueError(f"invalid or repeated layout field: {field}")
            offsets[field] = int(offset, 16)
        count = args.map_count
        if registered and count is None:
            count = rom.tables.maps + 1
        report = discover(rom, map_count=count, selected=offsets)
        outputs = [path.resolve() for path in (args.json, args.scaffold) if path is not None]
        if Path(rom.path).resolve() in outputs or len(set(outputs)) != len(outputs):
            raise ValueError("report, scaffold, and source ROM must use distinct paths")
        if args.json:
            args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        if args.scaffold and report["selected"]:
            loader = args.loader or args.scaffold.stem
            if loader in ("us", "jp") or (registered and loader == args.source):
                raise ValueError("choose a scaffold loader name distinct from the source and vanilla loaders")
            source = (args.source, args.module) if registered else None
            args.scaffold.write_text(scaffold(rom, report, args.scaffold, loader,
                                              adapter=source, dialect=args.dialect), encoding="utf-8")
    except (OSError, ValueError, ImportError) as exc:
        parser.error(str(exc))
    print(f"{rom.name}: {report['status']}", end="")
    if report["selected"]:
        print(f", {report['map_count']} maps")
        print(", ".join(f"{field}=0x{report['selected'][field]:06X}" for field in FIELDS))
        return 0
    print()
    for problem in report["problems"]:
        print(problem, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
