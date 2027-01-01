"""What a mod's events do that its port may lack, read off the two ROMs: three lists to look through after the first port.

    .venv/Scripts/python tools/event_gaps.py <mod.sfc> --lines pr/mods/<Mod>   changed messages the mod's events show whose
                          words stand nowhere in the port's files, turn by turn
    .venv/Scripts/python tools/event_gaps.py <mod.sfc> --conditions            story bits the mod's events ask for in more
                          places than the original's (a door, a lesson or a person it makes wait), with the messages near by
    .venv/Scripts/python tools/event_gaps.py --pairs                           people of the original whose message no line of
                          the remaster is paired with, beside the remaster's people with an unpaired line: lines too short to
                          be known by their words ("...", "Kupo!"). A right pair goes into data/dialog_map_corrections.json

--lines and --conditions are empty for a mod that changes no event."""
import argparse
import collections
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_diff  # noqa: E402
import event_layout  # noqa: E402
import prdata as P  # noqa: E402
import snes_events as E  # noqa: E402

MASK = 0x1FFF           # a dialog command's number, without its window bits
NOTICE = re.compile(r"\W*(Got|Received|Found|Obtained)\b[^.!?]*[\[\"\d]")
NEAR = 2                # cells between a person's place on the SNES map and in the remaster's room


def program(data):
    rom = event_diff.rom_for("rom", data=bytes(data))
    event_layout.grow_code_ranges(rom)
    prog = E.Program(rom)
    prog.walk_all()
    return prog


def bare(text):
    """A turn's letters and digits alone: no speaker, names, control codes or stage directions of either side's text."""
    text = text.replace("_", " ").split("<C>")[0]
    text = re.sub(r"<[^>]*>|\\n|\([A-Z0-9_]+\)", " ", text)
    text = re.sub(r"^\s*[\w ']*:", "", text, flags=re.M)
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        if value and all(isinstance(v, str) for v in value):
            yield " ".join(value)
        for v in value:
            yield from _strings(v)


def port_text(folder):
    """Every text of the port's JSON files beside its scripts, letters alone."""
    out = []
    for path in glob.glob(os.path.join(folder, "*.json")):
        with open(path, encoding="utf-8-sig") as f:
            out += [bare(t) for t in _strings(json.load(f))]
    return " ".join(t for t in out if t)


def unsaid(mod, van, folder):
    """[(dialogue, is it a number the original never shows, the turns not in the port)] of the messages the mod's events show,
    but for an item's notice ("Got [Elixir]"), which is the remaster's own with the mod's name."""
    import dialog_boxes
    import dialog_place
    import snes_dialog
    shown, before = dialog_boxes.heard(mod), dialog_boxes.heard(van)
    now, was = snes_dialog.captions(mod), snes_dialog.captions(van)
    text, out = port_text(folder), []
    for d in sorted(shown):
        said = now.get(d, "")
        if d in before and bare(said) == bare(was.get(d, "")):
            continue
        gone = [t for t in dialog_place.turns(said) if len(bare(t)) > 3 and bare(t) not in text and not NOTICE.match(t)]
        if gone:
            out.append((d, d not in before, gone))
    return out


def asked(code):
    """{story bit: [offset of the command that asks for it]}"""
    out = collections.defaultdict(list)
    for (off, _), ins in code.items():
        if ins.name.startswith("if"):
            for bit in ins.args.get("bits") or []:
                out[bit[0]].append(off)
    return out


def conditions(mod, van):
    """[(bit, [(offset, the command, its SNES maps, the dialogues after it)])] the mod's events ask for more often."""
    a, b = program(van), program(mod)
    was, now, out = asked(a.code), asked(b.code), []
    says = sorted((off, ins.args["dlg"] & MASK) for (off, _), ins in b.code.items() if "dlg" in ins.args)
    at = {off: ins for (off, _), ins in b.code.items()}
    for bit in sorted(now, key=str):
        if len(now[bit]) > len(was.get(bit, ())):
            places = [(off, str(at[off]), sorted(b.maps_of[off]), [d for o, d in says if off <= o < off + 40][:2])
                      for off in sorted(set(now[bit]) - set(was.get(bit, ())))]
            out.append((bit, places))
    return out


def reach(code, start, most=80):
    """The dialogues a script shows, its branches and calls followed."""
    seen, todo = set(), [(start, "field")]
    while todo and len(seen) < most:
        off, mode = todo.pop()
        ins = code.get((off, mode)) or code.get((off, "field"))
        if ins is None or off in seen:
            continue
        seen.add(off)
        if "dlg" in ins.args:
            yield ins.args["dlg"] & MASK
        if ins.flow != "end":
            todo.append((off + ins.size, ins.next_mode))
        todo += [(t, "field") for _, t in ins.targets]
        if ins.name == "call":
            todo.append((ins.args["event"], "field"))


def _objects(layers):
    for lay in layers:
        yield from _objects(lay.get("layers", []))
        for o in lay.get("objects") or []:
            yield o["x"] // 16, o["y"] // 16 - ("gid" in o), {q["name"]: q["value"] for q in o.get("properties", [])}


def _speakers(folder):
    """[(x, y, the lines they say)] of a room of the remaster's."""
    import port_chests
    for path in sorted(glob.glob(os.path.join(folder, "*.json"))):
        if not os.path.basename(path).startswith(("entity_default", "ev_")):
            continue
        with open(path, encoding="utf-8") as f:
            people = list(_objects(json.load(f)["layers"]))
        for x, y, p in people:
            if p.get("object_type") != 6:
                continue
            keys = [p["message_key"]] if p.get("message_key") else []
            script = os.path.join(folder, f"{port_chests.script_name(p['script_id'])}.json") if p.get("script_id") else ""
            if os.path.exists(script):
                with open(script, encoding="utf-8") as f:
                    keys += [m["operands"]["sValues"][0] for m in json.load(f)["Mnemonics"] if m["mnemonic"] == "Msg"]
            if keys:
                yield x, y, keys


def pairs(van):
    """[(SNES map, npc, the remaster's map, [dialogue], [line])] of two people at one place, neither's words paired."""
    import dialog_place
    import snes_dialog
    import snes_maps
    lines = dialog_place.Placement().dmap
    placed, caps = {v[0] for v in lines.values()}, snes_dialog.captions(van)
    prog, folders, rooms, out = program(van), snes_maps.pr_map_dirs(), {}, []
    for start, kind, m, who in E.entry_points(prog.rom):
        if kind != "npc":
            continue
        open_ = sorted({d for d in reach(prog.code, start) if d not in placed and re.search("[A-Za-z.]", caps.get(d, ""))})
        for match in snes_maps.pr_maps(m) if open_ else ():
            spot = snes_maps.to_pr(m, who["x"], who["y"], match.pr)
            if match.pr not in rooms:
                rooms[match.pr] = list(_speakers(folders[match.pr])) if match.pr in folders else []
            for x, y, keys in rooms[match.pr] if spot else ():
                free = [k for k in keys if k not in lines]
                if free and abs(x - spot[1]) + abs(y - spot[2]) <= NEAR:
                    row = (m, who["npc"], match.pr, open_, free)
                    if row not in out:
                        out.append(row)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom", nargs="?")
    ap.add_argument("--lines", metavar="PORT")
    ap.add_argument("--conditions", action="store_true")
    ap.add_argument("--pairs", action="store_true")
    a = ap.parse_args()
    import snes_dialog
    with open(P.VANILLA_ROM, "rb") as f:
        van = f.read()
    van = van[len(van) % 1024:]
    if a.pairs:
        caps, text = snes_dialog.captions(van), P.messages("story_mes")
        for m, npc, pr, dialogues, keys in pairs(van):
            print(f"SNES map {m} npc {npc}, map {pr}:", "; ".join(f"{d} {caps[d][:50]!r}" for d in dialogues[:3]), "<>",
                  "; ".join(f"{k} {text.get(k, '')[:50]!r}" for k in keys[:3]))
    if not a.rom:
        return
    with open(a.rom, "rb") as f:
        mod = f.read()
    mod = mod[len(mod) % 1024:]
    caps = snes_dialog.captions(mod)
    if a.lines:
        rows = unsaid(mod, van, a.lines)
        for d, new, gone in rows:
            print(d, "(new)" if new else "", repr(gone[0][:150]), f"and {len(gone) - 1} more" if len(gone) > 1 else "")
        print(len(rows), "messages")
    if a.conditions:
        for bit, places in conditions(mod, van):
            print(f"bit {bit:#x}" if isinstance(bit, int) else bit)
            for off, ins, maps, says in places:
                print("   ", ins[:100], maps[:4], [caps.get(d, "")[:50] for d in says])


if __name__ == "__main__":
    main()
