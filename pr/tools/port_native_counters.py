"""Carry SNES counting rules into the remaster's own scripts for the same scenes (data/snes_native_counters.json).

A counting rule compares an event word with a threshold and either resets the count or keeps it after a partial
attempt; the remaster plays the scene in its own map script, with the count in a ScenarioVariable. A port whose ROM
changes the threshold or keeps partial counts gets that native script changed to match, and its triggers need no
event binding. Anything else the ROM changed (another routine, moved triggers, a native script that no longer has
the rule's shape) is logged and left to the regular event binder. FF6's Ebot's Rock hungry chest is one such rule:
the coral it takes, and whether coral fed in installments counts.
"""
import json
from collections import defaultdict
from pathlib import Path

import port_chests
import pr_script as Sc
import snes_events as E

DATA = Path(__file__).resolve().parents[1] / "data" / "snes_native_counters.json"
# the event code the reader follows a tail call (B2 ... FE) into: the vanilla banks and a mod's expanded bank
CODE_END = 0x360000


def rules(game="ff6", path=DATA):
    """The game's rules (none for a game the file has none for; KitDataMissing without the file)."""
    from kit_data import kit_data
    path = Path(kit_data(str(path), "SNES counting rules carried into the remaster's scripts"))
    with open(path, encoding="utf-8") as f:
        return json.load(f).get(game, [])


def _int(v):
    return int(v, 16) if isinstance(v, str) else int(v)


def rule(rom, spec):
    """(required, cumulative) from the ROM's comparison routine for the rule, or None when it isn't the stock shape:
    the routine (after tail calls and an optional guard) compares the word, switches on the rule's cases, and
    returns, with or without resetting the word to 0 first."""
    at = _int(spec["feed"])
    seen = set()
    while at not in seen:
        seen.add(at)
        raw = rom.ev(at, 5)
        if len(raw) != 5 or raw[0] != 0xB2 or raw[4] != 0xFE:
            break
        at = int.from_bytes(raw[1:4], "little")
        if at >= CODE_END:
            return None
    for guard in spec.get("guards", ()):
        g = bytes.fromhex(guard)
        if rom.ev(at, len(g)) == g:
            at += len(g)
            break
    word = spec["word"]
    compare = E.decode(rom, at)
    if compare is None or compare.name != "word_cmp" or compare.args["word"] != word:
        return None
    switch = E.decode(rom, at + compare.size)
    if switch is None or switch.name != "switch" or switch.args["cases"] != [(c, _int(t)) for c, t in spec["cases"]]:
        return None
    after = E.decode(rom, switch.off + switch.size)
    if after is None:
        return None
    reset = after.name == "word_set" and after.args == {"word": word, "value": 0}
    if reset:
        after = E.decode(rom, after.off + after.size)
    if after is None or after.name != "return":
        return None
    return compare.args["value"] + 1, not reset


def _is_clear(op, variable):
    o = op["operands"]
    return (op["mnemonic"] == "Calc" and o["iValues"][:2] == [variable, 0]
            and o["sValues"][:3] == ["ScenarioVariable", "←", "imm"])


def apply(script, variable, required, cumulative, log=print):
    """The native script with the rule's threshold and carry-over, or None (logged) when it lacks the rule's shape: a
    branch on ScenarioVariable `variable` < n, and on the path it takes (not enough yet) a reset of the variable to
    0 before the path ends. Keeping partial counts drops that reset."""
    ops = script["Mnemonics"]
    check = next((i for i, op in enumerate(ops) if op["mnemonic"] == "Branch"
                  and op["operands"]["sValues"][:3] == ["ScenarioVariable", "＜", "imm"]
                  and op["operands"]["iValues"][:1] == [variable]), None)
    if check is None:
        log(f"events: native script has no ScenarioVariable {variable} threshold check")
        return None
    target = ops[check]["operands"]["iValues"][2]
    clear = None
    for i in range(target, len(ops)) if 0 <= target < len(ops) else ():
        if _is_clear(ops[i], variable):
            clear = i
            break
        if ops[i]["mnemonic"] in ("Jump", "Exit"):
            break
    if clear is None:
        log(f"events: native script has no ScenarioVariable {variable} reset after a partial count")
        return None
    ops[check]["operands"]["iValues"][1] = required
    if cumulative:
        ops[clear] = Sc.op("Nop", label=ops[clear]["label"], kind=ops[clear]["type"])
    return script


def port(rom_path, out, log=print, game="ff6"):
    """Stage the native scripts of the game's rules the ROM changed; return the SNES triggers they handle
    [(SNES map, entry)] (the event binder leaves those alone)."""
    specs = rules(game)
    if not specs:
        return ()
    rom = E.Rom(rom_path, E.US_DIALECT, E.Tables(code_ranges=[(0, CODE_END)]))
    points = None
    handled, keys = [], defaultdict(lambda: ([], []))
    out = Path(out)
    for spec in specs:
        name = spec["name"]
        setting = rule(rom, spec)
        if setting is None:
            log(f"events: {name}: a changed routine goes through event binding")
            continue
        if list(setting) == list(spec["vanilla"]):
            continue
        entry, snes_map = _int(spec["entry"]), spec["snes_map"]
        if points is None:
            points = list(E.entry_points(rom))
        found = {(kind, (d["x"], d["y"]) if kind == "npc" else d)
                 for address, kind, map_id, d in points
                 if address == entry and map_id == snes_map and kind in ("npc", "tile")}
        if found != {(kind, (x, y)) for kind, x, y in spec["triggers"]}:
            log(f"events: {name}: moved triggers go through event binding")
            continue
        original = Sc.path(spec["pr_script"])
        dest = out / Sc.rel(spec["pr_script"])
        script = Sc.load_path(dest if dest.is_file() else original)
        required, cumulative = setting
        changed = apply(script, spec["pr_variable"], required, cumulative,
                        log=lambda m, n=name: log(f"{m} ({n}): it goes through event binding"))
        if changed is None:
            continue
        rel = Sc.save_path(changed, out, original)
        group, value = rel.removesuffix(".json").split("/", 1)
        keys[group][0].append(port_chests.asset_keys()[group, value])
        keys[group][1].append(value)
        handled.append((snes_map, E.fmt(entry)))
        log(f"events: {name}: {required} {'across attempts' if cumulative else 'at once'}")
    for group, (k, v) in keys.items():
        path = out / group / "keys" / "port_native_counters.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"keys": k, "values": v}, indent=1), encoding="utf-8")
    return tuple(handled)
