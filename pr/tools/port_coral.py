"""Carry the SNES hungry chest's coral rule into FFVI's native Ebot's Rock event."""
import json
from pathlib import Path

import port_chests
import pr_script as Sc
import prdata as P
import snes_events as E


# The vanilla FFVI trigger and the feeding branch it calls after Yes. Both the
# talk and step-on triggers use the same script. PR splits these into room events.
MAP = 405
ENTRY = 0x170C7
FEED = 0x17107
PR_SCRIPT = "sc_e_0943"


def rule(rom):
    """Read (required coral, cumulative) for the native chest's feeding branch.

    Follow a tail call to an expanded bank before reading the comparison. Limit
    this recognition to the stock less/equal/greater continuations so a custom
    rewrite still goes through the regular event binder.
    """
    at = FEED
    seen = set()
    while at not in seen:
        seen.add(at)
        # B2 can call an event anywhere in ROM. Check that its caller returns.
        raw = rom.ev(at, 5)
        if len(raw) != 5 or raw[0] != 0xB2 or raw[4] != 0xFE:
            break
        at = int.from_bytes(raw[1:4], "little")
        if at >= 0x360000:
            return None

    # Optional SNES rare-item guard: if no coral was picked up since the last
    # feed, use the original empty-inventory response.
    if rom.ev(at, 6) == bytes.fromhex("C0 D8 01 1B 71 01"):
        at += 6
    compare = E.decode(rom, at)
    if compare is None or compare.name != "word_cmp" or compare.args["word"] != 7:
        return None
    switch = E.decode(rom, at + compare.size)
    if (switch is None or switch.name != "switch"
            or switch.args["cases"] != [(2, 0x17127), (0, 0x17127), (1, 0x17141)]):
        return None
    after = E.decode(rom, switch.off + switch.size)
    if after is None:
        return None
    reset = after.name == "word_set" and after.args == {"word": 7, "value": 0}
    if reset:
        after = E.decode(rom, after.off + after.size)
    if after is None or after.name != "return":
        return None
    return compare.args["value"] + 1, not reset


def apply(script, required, cumulative):
    ops = script["Mnemonics"]
    check, clear = ops[11], ops[39]
    if (check["mnemonic"], check["operands"]["iValues"][:3], check["operands"]["sValues"][:3]) != (
            "Branch", [7, 22, 36], ["ScenarioVariable", "＜", "imm"]):
        raise ValueError("The native Ebot's Rock coral check changed")
    if (clear["mnemonic"], clear["operands"]["iValues"][:2], clear["operands"]["sValues"][:3]) != (
            "Calc", [7, 0], ["ScenarioVariable", "←", "imm"]):
        raise ValueError("The native Ebot's Rock partial feeding changed")
    check["operands"]["iValues"][1] = required
    if cumulative:
        ops[39] = Sc.op("Nop", label=clear["label"], kind=clear["type"])
    return script


def port(rom_path, out, log=print):
    """Stage the native script and return the source triggers already handled."""
    # Only this reader's recognized routine can use the relocated code. Keep
    # normal map entry discovery restricted to its usual event ranges.
    rom = E.Rom(rom_path, E.US_DIALECT, E.Tables(code_ranges=[(0, 0x360000)]))
    setting = rule(rom)
    if setting is None:
        log("events: custom Ebot's Rock coral routine requires event binding")
        return ()
    if setting == (22, False):
        return ()
    entries = {(kind, (detail["x"], detail["y"]) if kind == "npc" else detail)
               for address, kind, map_id, detail in E.entry_points(rom)
               if address == ENTRY and map_id == MAP and kind in ("npc", "tile")}
    if entries != {("npc", (23, 17)), ("tile", (23, 19))}:
        log("events: moved Ebot's Rock chest requires event binding")
        return ()
    original = Sc.path(PR_SCRIPT)
    out = Path(out)
    dest = out / Sc.rel(PR_SCRIPT)
    script = Sc.load_path(dest if dest.is_file() else original)
    rel = Sc.save_path(apply(script, *setting), out, original)
    group, value = rel.removesuffix(".json").split("/", 1)
    key = port_chests.asset_keys()[group, value]
    keys = out / group / "keys/port_coral.json"
    keys.parent.mkdir(parents=True, exist_ok=True)
    keys.write_text(json.dumps({"keys": [key], "values": [value]}, indent=1), encoding="utf-8")
    required, cumulative = setting
    log(f"events: Ebot's Rock chest takes {required} coral {'across feedings' if cumulative else 'at once'}")
    return ((MAP, E.fmt(ENTRY)),)
