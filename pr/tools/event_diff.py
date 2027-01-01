"""SNES event scenes a mod changed: vanilla's and the mod's field scripts, map entry by map entry.

Both ROMs are decoded with tools/snes_events.py (every script reachable from each map's entrance event,
event tiles and NPCs, following calls, branches and choices). Each entry's script is rendered canonically
(instruction names and arguments, addresses as labels in visit order) once with its dialogue numbers and
once without, so a mod that moved code around or only changed text compares equal:

    same       nothing changed
    text       only dialogue numbers changed (the PR shows the mod's text through its own dialogue map)
    changed    commands changed (summary: the commands added and removed, the dialogues around them)
    new        an entry only the mod has (a new NPC, tile or map event)
    removed    an entry only vanilla has

Entries are matched by map and kind: the entrance; a tile by its x, y; an NPC by its x, y and sprite (then
by its index on the map). A mod's event code outside vanilla's area is decoded when its ROM ranges are
given (for example event addresses 0x230000-0x260000, its code in bank ED).

    .venv/Scripts/python tools/event_diff.py <mod.sfc> [--ranges 230000-260000] [--json out.json]
    .venv/Scripts/python tools/event_diff.py <mod.sfc> --effects [--port pr/mods/<Mod>]   every gift, price, counter, fight,
                          level and party the mod's events change, one line each, and the gifts the port lacks
"""
import argparse
import collections
import difflib
import glob
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import snes_events as E  # noqa: E402

# commands that change game state (listed whole in a changed scene's state_added / state_removed)
STATE_COMMANDS = ("bit_set", "bit_clear", "battle_bit_set", "battle_bit_clear", "item_add", "item_remove")

ADDRESS_ARGS = ("event",)
GIL = 1                 # the content that is money (GetItem [1, amount])


def rom_for(path, extra_ranges=(), name=None, data=None):
    tables = E.Tables(code_ranges=[(0, 0x2E600)] + list(extra_ranges))
    rom = E.Rom(path, E.US_DIALECT, tables=tables, name=name or os.path.basename(path), data=data)
    rom.dialog_choices = E._choices_us(rom)
    from event_layout import grow_commands
    grow_commands(rom)                      # (a script is only read up to a command nobody knows)
    return rom


def _render(ins, lab, mask):
    parts = [ins.name]
    for k in sorted(ins.args):
        v = ins.args[k]
        if k in ADDRESS_ARGS:
            continue
        if k == "cases":
            v = [(c, lab(a)) for c, a in v]
        if mask and k in ("dlg", "dialog"):
            v = "D"
        parts.append(f"{k}={v}")
    if ins.targets:
        parts.append("->" + ",".join(lab(t) for _, t in ins.targets))
    return " ".join(parts)


def canon(prog, start, m, mode, mask, *, decoded_only=False):
    """(lines, dialogue numbers, instruction count, callees) of one script unit from `start`: its
    branches, gotos and choices followed, its calls not (each "call C<k>"; callees = [(address, mode)]
    in order), so a changed subroutine is one unit, not a change in every script that calls it."""
    labels, callees = {}, []

    def lab(a):
        if a not in labels:
            labels[a] = len(labels)
        return f"L{labels[a]}"
    lab(start)
    out, dlgs, seen, todo, n = [], [], set(), collections.deque([(start, mode)]), 0
    queued = {(start, mode)}
    while todo:
        off, md = todo.popleft()
        out.append(f"{lab(off)}:")
        last = None
        while True:
            if (off, md) in seen:
                out.append(f"goto {lab(off)}")
                break
            seen.add((off, md))
            ins = prog.code.get((off, md))
            if ins is None and not decoded_only:
                ins = E.decode(prog.rom, off, {"map": m}, last, md)
            if ins is None:
                out.append("?")
                break
            n += 1
            if ins.cls == "dialog" and "dlg" in ins.args:
                dlgs.append(ins.args["dlg"])
                last = E.dialog_key(ins)
            if ins.flow == "call":
                t = (ins.targets[0][1], md)
                if t not in callees:
                    callees.append(t)
                out.append(f"{ins.name} " + " ".join(f"{k}={v}" for k, v in sorted(ins.args.items()) if k not in ADDRESS_ARGS)
                           + f" ->C{callees.index(t)}")
            else:
                out.append(_render(ins, lab, mask))
                for _, tg in ins.targets:
                    lab(tg)
                    if (tg, md) not in seen and (tg, md) not in queued:
                        queued.add((tg, md))
                        todo.append((tg, md))
            if ins.flow in ("end", "choice") or off in prog.dead or ins.off in prog.map_ends:
                break
            off += ins.size
            md = prog._next_mode(ins, off, m, last)
            if md is None:
                break
    return out, dlgs, n, callees


def entries(prog):
    """{key: (address, map, mode)}: key = (map, kind, place)."""
    out, idx = {}, collections.Counter()
    for off, kind, m, det in prog.entries:
        if kind == "npc_object":
            continue
        mode = "vehicle" if m in E.WORLD_MAPS and kind != "npc" else "field"
        if kind == "entrance":
            key = (m, "entrance", None)
        elif kind == "tile":
            key = (m, "tile", det)
        else:
            key = (m, "npc", (det["x"], det["y"], det["sprite"]))
            if key in out:
                idx[key] += 1
                key = (m, "npc", (det["x"], det["y"], det["sprite"], idx[key]))
        out[key] = (off, m, mode, det)
    return out


def matched_entries(pv, pm):
    """Return both trigger tables with moved NPCs paired by their index on the same map."""
    ev, em = entries(pv), entries(pm)
    # an NPC moved or re-sprited: match the leftovers on a map by index
    lv = {k: v for k, v in ev.items() if k not in em}
    lm = {k: v for k, v in em.items() if k not in ev}
    for kv, (off, m, mode, det) in list(lv.items()):
        if kv[1] != "npc":
            continue
        for km, (off2, m2, mode2, det2) in list(lm.items()):
            if km[0] == m and km[1] == "npc" and det2["npc"] == det["npc"]:
                em[kv] = em.pop(km)
                lm.pop(km)
                break
    return ev, em


def diff(van_rom, mod_rom, *, programs=None, decoded_only=False):
    """One row per pair of changed script units, with the triggers that reach the pair."""
    pv, pm = programs or (E.Program(van_rom).walk_all(), E.Program(mod_rom).walk_all())
    ev, em = matched_entries(pv, pm)
    from functools import lru_cache

    @lru_cache(maxsize=1024)
    def unit(prog, off, map_id, mode, mask=False):
        return canon(prog, off, map_id, mode, mask, decoded_only=decoded_only)

    rows, units, calls = [], {}, {}
    todo = collections.deque()
    for key in sorted(set(ev) | set(em), key=lambda k: (k[0], k[1], str(k[2]))):
        if key not in em:
            off, m, mode, det = ev[key]
            rows.append({"key": key, "status": "removed", "van": E.fmt(off), "dlgs": unit(pv, off, m, mode)[1]})
        elif key not in ev:
            off, m, mode, det = em[key]
            _, dl, n, _ = unit(pm, off, m, mode)
            rows.append({"key": key, "status": "new", "mod": E.fmt(off), "dlgs": dl, "size": n})
        else:
            (o1, m1, md1, _), (o2, m2, md2, _) = ev[key], em[key]
            todo.append(((o1, md1), (o2, md2), m1, key))
    while todo:
        (o1, md1), (o2, md2), m, key = todo.popleft()
        pair = ((o1, md1), (o2, md2), m in E.WORLD_MAPS)
        u = units.get(pair)
        if u is not None:
            if key not in u["entries"]:
                u["entries"].add(key)
                todo.extend((a, b, m, key) for a, b in calls[pair])
            continue
        f1, d1, n1, c1 = unit(pv, o1, m, md1)
        f2, d2, n2, c2 = unit(pm, o2, m, md2)
        k1, k2 = (f1, f2) if f1 == f2 else (unit(pv, o1, m, md1, True)[0], unit(pm, o2, m, md2, True)[0])
        u = units[pair] = {"van": E.fmt(o1), "mod": E.fmt(o2), "map": m, "entries": {key}, "dlgs": d1, "mod_dlgs": d2,
                         "size": (n1, n2)}
        u["status"] = "same" if f1 == f2 else "text" if k1 == k2 else "changed"
        if k1 == k2:
            related = calls[pair] = list(zip(c1, c2))
            todo.extend((a, b, m, key) for a, b in related)
            continue
        sm = difflib.SequenceMatcher(None, k1, k2, autojunk=max(len(k1), len(k2)) > 4096)
        if u["status"] == "changed":
            added, removed = collections.Counter(), collections.Counter()
            state_added, state_removed = [], []
            for op, a1, a2, b1, b2 in sm.get_opcodes():
                if op in ("replace", "delete"):
                    for x in k1[a1:a2]:
                        removed[x.split(" ")[0]] += 1
                        if x.split(" ")[0] in STATE_COMMANDS:
                            state_removed.append(x)
                if op in ("replace", "insert"):
                    for x in k2[b1:b2]:
                        added[x.split(" ")[0]] += 1
                        if x.split(" ")[0] in STATE_COMMANDS:
                            state_added.append(x)
            u.update(ratio=round(sm.ratio(), 2), added=dict(added.most_common(8)), removed=dict(removed.most_common(8)),
                     new_callees=max(0, len(c2) - len(c1)))
            # the game state the change touches, whole (tools/port_native_bits.py ports the bits the remaster keeps
            # natively: data/snes_native_bits.json)
            if state_added or state_removed:
                u.update(state_added=state_added[:16], state_removed=state_removed[:16])
        # callees: paired where the two scripts line up (the same call lines in matching spans)
        call = lambda line: line.split("->C")[-1] if "->C" in line and not line.endswith(":") else None
        # A common destination is still the same body when its call moved out
        # of a matching span (for example, a rewritten branch dispatch).
        common = set(c1).intersection(c2)
        related = calls[pair] = [(entry, entry) for entry in c1 if entry in common]
        for op, a1, a2, b1, b2 in sm.get_opcodes():
            if op not in ("equal", "replace"):
                continue
            x = [c1[int(call(l))] for l in k1[a1:a2] if call(l) is not None and c1[int(call(l))] not in common]
            y = [c2[int(call(l))] for l in k2[b1:b2] if call(l) is not None and c2[int(call(l))] not in common]
            if op == "replace" and len(x) != len(y):
                continue
            related.extend(zip(x, y))
        paired = {target for _, target in related}
        unpaired = [target for target in c2 if target not in paired]
        if unpaired:
            u["added_callees"] = []
            for target, mode in unpaired:
                commands, _, count, nested = unit(pm, target, m, mode)
                u["added_callees"].append({"entry": E.fmt(target), "size": count, "commands": commands[:16],
                                           "calls": [E.fmt(address) for address, _ in nested]})
        todo.extend((a, b, m, key) for a, b in related)
    for u in units.values():
        if u["status"] != "same":
            u["entries"] = sorted(u["entries"], key=str)
            rows.append(u)
    return rows


# what a command does to the game for good, or to a counter the story asks: a mod that changes one of these in the
# middle of a scene has changed the game, however much the scene around it looks like a change of pace only
EFFECTS = ("item_", "gil_", "esper_", "word_", "timer_", "battle", "char_unequip", "char_props", "char_level", "mod_", "optimize",
           "party_set", "party_menu", "shop", "status_", "hp_", "mp_")


def effects(prog):
    """{(command, its operands): [addresses]} of every effect an event of the ROM has."""
    out = collections.defaultdict(list)
    for (off, _), ins in prog.code.items():
        if ins.name.startswith(EFFECTS):
            out[ins.name, tuple(sorted((k, v) for k, v in ins.args.items() if k not in ADDRESS_ARGS and not isinstance(v, (list, dict))))].append(off)
    return out


def effect_changes(van, mod):
    """[(command, operands, where only the original has it, where only the mod has it, how many more the mod has)]: short
    enough to go through one by one, which a list of changed scenes never is."""
    a, b = effects(van), effects(mod)
    return [(*k, sorted(set(a.get(k, ())) - set(b.get(k, ()))), sorted(set(b.get(k, ())) - set(a.get(k, ()))), len(b.get(k, ())) - len(a.get(k, ())))
            for k in sorted({*a, *b}, key=str) if len(a.get(k, ())) != len(b.get(k, ()))]


def _gives(path):
    """[(content, how many)] of a script's GetItems."""
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    for m in doc.get("Mnemonics", ()) if isinstance(doc, dict) else ():
        if m["mnemonic"] == "GetItem":
            what, n = m["operands"]["iValues"][:2]
            yield (what, n) if what == GIL else (what,)


def given_by(folder, vanilla=None):
    """Everything some script of the port gives, the remaster's own scripts it leaves alone among them."""
    import prdata as P
    vanilla, out = vanilla or P.VANILLA, set()
    mine = {os.path.relpath(p, folder): p for p in glob.glob(os.path.join(folder, "**", "sc_*.json"), recursive=True)}
    theirs = {os.path.relpath(p, vanilla): p for p in glob.glob(os.path.join(vanilla, "**", "sc_*.json"), recursive=True)}
    for path in {**theirs, **mine}.values():
        out.update(_gives(path))
    return out


def gifts(folder, vanilla=None):
    """{(content, how many, None or the amount of gil): how many more of these GetItems the port's scripts have than the remaster's}."""
    import prdata as P
    vanilla, out = vanilla or P.VANILLA, collections.Counter()
    for path in glob.glob(os.path.join(folder, "**", "sc_*.json"), recursive=True):
        for file, sign in ((path, 1), (os.path.join(vanilla, os.path.relpath(path, folder)), -1)):
            if os.path.exists(file):
                for key in _gives(file):
                    out[key] += sign
    return out


def not_ported(changes, folder, content, vanilla=None, esper=None, given=None):
    """The mod's gifts (items, money, espers) that no script of the port gives: [(command, operands, addresses)].
    content(item), esper(esper) -> the port's id. What the mod took away is not told: the remaster may never have given it.
    given: the mod's effects(). A gift the port took out of the remaster's scripts, and no script of its own gives, while the
    mod's events still give it as often as the original's is told too."""
    have, out, fewer = gifts(folder, vanilla), [], set()

    def key(name, a):
        return ((content(a["item"]),) if name == "item_add" else (GIL, a["gil"]) if name == "gil_add"
                else (esper(a["esper"]),) if esper and name == "esper_add" else None)
    for name, args, _, new, more in changes:
        k = key(name, dict(args))
        if k and more > 0 and have[k] <= 0:
            out.append((name, dict(args), [E.fmt(x) for x in new]))
        elif more < 0:
            fewer.add((name, args))
    told = {key(name, a) for name, a, _ in out}
    lost = [(k, name, args, at) for (name, args), at in (given or {}).items() for k in [key(name, dict(args))]
            if k and have[k] < 0 and (name, args) not in fewer and k not in told]
    left = given_by(folder, vanilla) if lost else ()
    out += [(name, dict(args), [E.fmt(x) for x in sorted(set(at))]) for k, name, args, at in lost if k not in left]
    return out


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("mod")
    ap.add_argument("--ranges", default="", help="extra event-code ranges (event addresses), e.g. 230000-260000")
    ap.add_argument("--json")
    ap.add_argument("--effects", action="store_true", help="what the mod's events give, take, count and fight otherwise than the original's")
    ap.add_argument("--port", help="with --effects: the port's folder; a gift of the mod's that no script there gives is named")
    a = ap.parse_args(argv)
    ranges = [tuple(int(x, 16) for x in r.split("-")) for r in a.ranges.split(",") if r]
    from event_layout import grow_code_ranges

    mod = rom_for(a.mod, ranges)
    grow_code_ranges(mod)
    if a.effects:
        changes = effect_changes(*(E.Program(rom).walk_all() for rom in (E.load("us"), mod)))
        for name, args, gone, new, more in changes:
            print(f"{name} {' '.join(f'{k}={v}' for k, v in args)}: {more:+d}" + "".join(
                f"; {word} {', '.join(map(E.fmt, where[:6]))}" for word, where in (("no longer at", gone), ("now at", new)) if where))
        if a.port:
            import idmap

            missing = not_ported(changes, a.port, idmap.item_content)
            print(*(f"NOT IN THE PORT: {name} {args} ({', '.join(at)})" for name, args, at in missing), sep="\n")
            print(f"{len(missing)} gift(s) of the mod's that the port doesn't give")
            return missing
        return changes
    rows = diff(E.load("us"), mod)
    c = collections.Counter(r["status"] for r in rows)
    print(dict(c))
    if a.json:
        json.dump(rows, open(a.json, "w"), indent=1, default=str)
    return rows


if __name__ == "__main__":
    main(sys.argv[1:])
