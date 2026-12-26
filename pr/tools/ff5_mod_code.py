"""What an FF V mod's own code does, read from its bytes: no source needed (kit tool for FF V ports).

A mod that adds event commands or a reward system leaves its facts in the ROM: the event command table points
a code at the mod's handler, and the handler's instructions say what kind of command it is. This reads them
with the kit's 65816 decoder (snes_disasm), so a hack without source, or another FF V hack built the same way,
ports like one with source (whose asm is only a cross-check in tests/test_ff5.py).

  * own_commands(mod, van): {code: {"kind", "size", "handler", ...}} for each command whose handler the mod
    changed. Kinds by shape:
      - "reward": reads its operand ($DF), doubles it (ASL, TAX) and loads a 2-byte (type, id) pair from one
        table (two LDA long,X a byte apart), then compares the type (CMP #t / BEQ): a reward slot command.
        Extra: "table" (the slots' first address), "type_ram" (where it keeps the type), "branches" ({type:
        the routine its branch calls (JSL)}).
      - "reward_line": rewrites itself as the dialogue command (LDA #$C8, STA $DE) and picks the line from the
        type a reward command kept: the reward's "obtained" line.
      - "vehicle_if": rewrites itself as the vehicle command (D2) after its own test (a D2 with a condition):
        "when" = [[vehicle byte, address, mask]], the RAM bit each vehicle byte needs set.
      - "destination": stores its operand in RAM ("ram"), then steps the event pointer by 2; "read": whether any code of
        the mod's loads that RAM again.
      - "name_check": compares a character's name ("ram", its letters' address) with text of the ROM's ("text", "letters")
        and sets RAM bits when they are the same ("bits": [[address, mask]]); its first use keeps the name aside.
      - "starting_jobs": sets job bits from fixed seed-table entries, then builds the opening party.
      - "size<n>": any other handler that ends by stepping the event pointer by n (IncEventPtrN).
  * reward_slots(mod, van, cmds): the reward table's slots the mod's events use, each with the vanilla reward
    the mod's command took the place of (the same event's vanilla reward commands, in order; a run of one reward
    as one with its count).
  * key_items(mod, van, cmd): the key item reward's dispatcher (a CMP #id / BNE / JSL routine chain), each
    routine's RAM writes and the key item's own bit, and the names (reward_names).
  * reward_names(mod, van): {type: (address, record size)} from the mod's hook on the game's name lookup (a
    type compare that adds an offset to the item name table's index).

    .venv/Scripts/python tools/ff5_mod_code.py <mod.sfc|patch> [--base base.sfc]   # prints what it read
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import snes_disasm as D  # noqa: E402
from snes_basedata import fact  # noqa: E402

# FF V's field code (bank $C0): the event command table ($70-$7F, then $A0-$FF), IncEventPtrN (C0/A628 + 8 (N - 1)),
# the event's direct-page bytes (the command at $DE, its operands from $DF, the event pointer at $D6)
DISPATCH_TBL = 0xC0A508
CODES = list(range(0x70, 0x80)) + list(range(0xA0, 0x100))
INC_PTR = 0xC0A628
EV_CMD, EV_ARG, EV_PTR = 0xDE, 0xDF, 0xD6
DIALOGUE, VEHICLE = 0xC8, 0xD2
WORLD = 0x0A2D            # the world the party is on (0-2)


def _rom(data):
    return D.Rom(bytes(data), "hirom" if len(data) <= 0x400000 else "exhirom")


def _walk(rom, addr, limit=200, m8=True, x8=False, stop_at_return=True, stop_at_inc=False):
    """Straight-line decoding from addr (widths followed; not stopping at jumps, which a handler's branches sit
    between), up to a return or limit instructions; stops before bytes that don't decode. stop_at_inc: also after a
    jump into IncEventPtrN (an event command handler's end)."""
    out = []
    for _ in range(limit):
        try:
            i = D.decode(rom, addr, m8, x8)
        except (ValueError, IndexError):
            break
        out.append(i)
        m8, x8 = D.apply_flags(i, m8, x8)
        if stop_at_return and i.mn in ("RTL", "RTS", "RTI"):
            break
        if stop_at_inc and _inc_size(_jump_target(i)):
            break
        addr = i.next
    return out


def _handler(mod, code):
    k = CODES.index(code)
    return 0xC00000 | mod[(DISPATCH_TBL & 0xFFFF) + 2 * k] | mod[(DISPATCH_TBL & 0xFFFF) + 2 * k + 1] << 8


def _inc_size(target):
    """IncEventPtrN's N for a jump target in bank $C0, or None."""
    if target is not None and INC_PTR <= target < INC_PTR + 56 and (target - INC_PTR) % 8 == 0:
        return (target - INC_PTR) // 8 + 1
    return None


def _jump_target(i):
    """A JMP/JML's 24-bit target (a JMP stays in its bank), or None."""
    if i.mn == "JML" and i.mode == D.LONG:
        return i.target
    if i.mn == "JMP" and i.mode == D.ABS:
        return (i.addr & 0xFF0000) | i.value
    return None


def _follow(rom, insns, limit=4):
    """The handler's own code: a first JMP/JML is followed (a hook into free space)."""
    for _ in range(limit):
        if insns and insns[0].mn in ("JMP", "JML") and insns[0].target is not None and _inc_size(insns[0].target) is None:
            insns = _walk(rom, insns[0].target, stop_at_return=False, stop_at_inc=True, limit=300)
        else:
            break
    return insns


def _reward_shape(ins):
    """{"table", "type_ram", "types": {t: branch target}} when the code reads a (type, id) pair by operand, else None."""
    for k, i in enumerate(ins):
        if not (i.mn == "LDA" and i.mode == D.DP and i.value == EV_ARG):
            continue
        rest = ins[k + 1:k + 12]
        if not any(j.mn == "ASL" for j in rest) or not any(j.mn == "TAX" for j in rest):
            continue
        loads = [j for j in ins[k + 1:k + 24] if j.mn == "LDA" and j.mode == D.LONGX]
        if len(loads) < 2 or abs(loads[0].value - loads[1].value) != 1:
            continue
        table = min(loads[0].value, loads[1].value)
        typ = next(j for j in loads[:2] if j.value == table)
        after = ins[ins.index(typ) + 1:]
        store = next((j for j in after[:3] if j.mn == "STA" and j.mode in (D.DP, D.ABS, D.LONG)), None)
        types = {}
        for a, b in zip(after, after[1:]):
            if a.mn in ("JMP", "JML", "BRA", "RTL", "RTS"):
                break
            if a.mn == "CMP" and a.mode == D.IMM_M and b.mn == "BEQ":
                types[a.value] = b.target
        if types:
            return {"table": table, "type_ram": store.value if store else None, "types": types}
    return None


def _first_call(rom, at, limit=8):
    """The first JSL a branch's code makes (its routine), or None."""
    for i in _walk(rom, at, limit=limit, stop_at_return=False):
        if i.mn == "JSL":
            return i.target
        if i.mn in ("JMP", "JML", "RTL", "RTS"):
            return None
    return None


def _alias(ins):
    """(command it rewrites itself as, how many bytes it steps the pointer back) for LDA #c / STA $DE, else None."""
    back = sum(1 for i in ins if i.mn == "DEC" and i.mode == D.DP and i.value == EV_PTR)
    for a, b in zip(ins, ins[1:]):
        if a.mn == "LDA" and a.mode == D.IMM_M and b.mn == "STA" and b.mode == D.DP and b.value == EV_CMD:
            return a.value, back
    return None


def _name_shape(ins):
    """{"ram", "text", "letters", "bits"} of a handler that compares consecutive RAM bytes with consecutive ROM bytes
    (LDA abs / CMP long / BNE, two or more) and then sets bits (LDA #mask / TSB abs), else None."""
    pairs = [(a.value, b.value) for a, b, c in zip(ins, ins[1:], ins[2:])
             if a.mn == "LDA" and a.mode == D.ABS and b.mn == "CMP" and b.mode == D.LONG and c.mn == "BNE"]
    bits = [[b.value, a.value] for a, b in zip(ins, ins[1:])
            if a.mn == "LDA" and a.mode == D.IMM_M and b.mn == "TSB" and b.mode == D.ABS]
    if len(pairs) < 2 or not bits or any(p != (pairs[0][0] + k, pairs[0][1] + k) for k, p in enumerate(pairs)):
        return None
    return {"ram": pairs[0][0], "text": pairs[0][1], "letters": len(pairs), "bits": bits}


def _vehicle_tests(ins):
    """[[operand byte, address, mask]] of a chain LDA [$D6],Y / CMP #v ... LDA flag / AND #mask: the bit that must be set
    for a command with that byte."""
    out, byte, ram = [], None, None
    for k, i in enumerate(ins):
        if i.mn == "CMP" and i.mode == D.IMM_M and k and ins[k - 1].mn == "LDA" and ins[k - 1].value == EV_PTR:
            byte = i.value
        elif i.mn == "LDA" and i.mode in (D.ABS, D.LONG):
            ram = i.value & 0xFFFF
        elif i.mn == "AND" and i.mode == D.IMM_M and byte is not None and ram is not None:
            out.append([byte, ram, i.value])
            byte = ram = None
    return out


def _skip_size(ins):
    """n of `LDA $D6; (CLC); ADC #n; STA $D6` (a handler that steps over its own n bytes), or None."""
    for k, i in enumerate(ins):
        if i.mn == "ADC" and i.mode == D.IMM_M and k and any(
                j.mn == "LDA" and j.mode == D.DP and j.value == EV_PTR for j in ins[max(0, k - 3):k]):
            return i.value
    return None


@fact
def own_commands(mod, van, sizes=None):
    """{code: {"kind", "size", "handler", ...}} for the commands whose handler the mod changed (see the module doc).
    sizes: {code: size} of the vanilla commands (an alias steps back from its target's size)."""
    rom = _rom(mod)
    out = {}
    reward = None
    for code in CODES:
        h = _handler(mod, code)
        if h == _handler(van, code):
            continue
        ins = _follow(rom, _walk(rom, h, stop_at_return=False, stop_at_inc=True, limit=300))
        d = {"handler": h}
        first = ins[:3]
        if (len(first) == 3 and first[0].mn == "LDA" and first[0].mode == D.DP and first[0].value == EV_ARG
                and first[1].mn == "STA" and _inc_size(_jump_target(first[2])) == 2):
            ram = first[1].value
            d.update(kind="destination", size=2, ram=ram,
                     read=mod.find(bytes((0xAF, ram & 0xFF, ram >> 8 & 0xFF, ram >> 16))) >= 0)
            out[code] = d
            continue
        name = _name_shape(ins)
        if name:
            out[code] = dict(d, kind="name_check", size=1, **name)
            continue
        shape = _reward_shape(ins)
        if shape:
            d.update(kind="reward", size=2, table=shape["table"], type_ram=shape["type_ram"],
                     branches={t: _first_call(rom, at) for t, at in shape["types"].items()})
            reward = d
            out[code] = d
            continue
        # A seed table's job id is masked to pick its bit, then ORed into the learned job field.
        # A multi-job mode repeats the same sequence with other table entries.
        jobs = [i.value for k, i in enumerate(ins[:-1])
                if i.mn == "LDA" and i.mode == D.LONG
                and (and_ := ins[k + 1]).mn == "AND" and and_.mode == D.IMM_M and and_.value == 7
                and any(j.mn == "ORA" and j.mode == D.ABSX and j.value == 0x0840 for j in ins[k + 2:k + 13])]
        if jobs and _inc_size(_jump_target(ins[-1])) == 1:
            out[code] = dict(d, kind="starting_jobs", size=1, jobs=list(dict.fromkeys(jobs)))
            continue
        out[code] = d
        al = _alias(ins[:40])
        if al:
            d["alias"], back = al
            target = (sizes or {}).get(al[0])
            d["size"] = _skip_size(ins) or (target - back if target else None)
            d["reads"] = sorted({i.value for i in ins[:40] if i.mn == "LDA" and i.mode == D.DP and i.value != EV_PTR})
            continue
        n = _inc_size(_jump_target(ins[-1])) if ins else None
        if n:
            d["size"] = n
    # aliases: the dialogue command picked by the reward's kept type is the reward's line; the vehicle command
    # behind a test is a conditional vehicle
    for code, d in out.items():
        if "alias" not in d or d.get("kind"):
            continue
        if d["alias"] == DIALOGUE and reward and reward.get("type_ram") in d["reads"]:
            d["kind"] = "reward_line"
            d["size"] = d["size"] or 1
        elif d["alias"] == VEHICLE:
            d["kind"] = "vehicle_if"
            d["when"] = _vehicle_tests(_follow(rom, _walk(rom, d["handler"], stop_at_return=False, stop_at_inc=True)))
    for d in out.values():
        if not d.get("kind") and d.get("size"):
            d["kind"] = f"size{d['size']}"
    return out


def reward_command(cmds):
    """(code, its facts) of the mod's reward slot command, or (None, None)."""
    return next(((c, d) for c, d in cmds.items() if d.get("kind") == "reward"), (None, None))


# --- reward slots -----------------------------------------------------------------------------------------------------

# vanilla FF V's reward commands: AA item, AC spell, AF gil, C6 job (its operand a bit of the job field)
VANILLA_REWARDS = {0xAA: "item", 0xAC: "spell", 0xAF: "gil", 0xC6: "job"}


def vanilla_rewards(vrom, e):
    """[(kind, id, count)] of a vanilla event's reward commands in order, a run of the same reward as one (five AA E0
    in a row, or an AA inside a CE loop: count 5 / the loop's)."""
    import ff5_events as EV
    _, vb = vrom.event_body(e)
    loops, out = [], []
    for p, op, n in EV.walk(vb, 0, vrom.dl):
        if op == 0xCE and p + 2 < len(vb):
            loops.append((p + 3, p + 3 + vb[p + 2], vb[p + 1]))
        if op not in VANILLA_REWARDS or p + 1 >= len(vb):
            continue
        r = (VANILLA_REWARDS[op], EV.job_of_bit(vb[p + 1]) if op == 0xC6 else vb[p + 1])
        times = 1
        for a, b, t in loops:
            if a <= p < b:
                times *= t
        if out and out[-1][:2] == r and out[-1][3] == p:
            out[-1] = (r[0], r[1], out[-1][2] + times, p + n)
        else:
            out.append((r[0], r[1], times, p + n))
    return [x[:3] for x in out]


def reward_slots(mod, van, cmds=None, rom=None, vrom=None):
    """[{"n", "address", "events", "original"}] for each slot number a reward command in the mod's events reads
    (n: its operand; address: table + 2n). original: the vanilla reward command the mod's took the place of (the
    vanilla event's reward commands in the same order: {"kind", "id"}), None where the vanilla event has none
    there (the mod's own reward). Slots whose events share a vanilla event are a place's companions ("events")."""
    import ff5_events as EV
    cmds = cmds if cmds is not None else own_commands(mod, van, sizes=vanilla_sizes())
    code, d = reward_command(cmds)
    if code is None:
        return []
    rom = rom or EV.Rom(mod, van)
    vrom = vrom or EV.Rom(van)
    slots = {}
    for e in range(len(rom.events)):
        _, body = rom.event_body(e)
        mine = [body[p + 1] for p, op, n in EV.walk(body, 0, rom.dl) if op == code and n >= 2 and p + 1 < len(body)]
        if not mine:
            continue
        theirs = vanilla_rewards(vrom, e) if e < len(vrom.events) else []
        for k, n in enumerate(mine):
            s = slots.setdefault(n, {"n": n, "address": d["table"] + 2 * n, "events": [], "original": None})
            s["events"].append(e)
            if k < len(theirs) and s["original"] is None:
                kind, v, count = theirs[k]
                s["original"] = {"kind": kind, "id": v, **({"count": count} if count > 1 else {})}
    return [slots[n] for n in sorted(slots)]


# --- key items --------------------------------------------------------------------------------------------------------

def _setter(rom, at):
    """("set" | "clear", base) for a routine `ORA base,X / STA base,X / RTL` (or AND: clears), else None."""
    ins = _walk(rom, at, limit=4)
    if len(ins) >= 3 and ins[0].mode == D.ABSX and ins[1].mn == "STA" and ins[1].mode == D.ABSX and ins[2].mn == "RTL" \
            and ins[0].value == ins[1].value and ins[0].mn in ("ORA", "AND"):
        return ("set" if ins[0].mn == "ORA" else "clear"), ins[0].value
    return None


def _effects(rom, at):
    """A key item routine's RAM writes: {"ram": [[op, address, mask]], "world_writes": [...]} (straight code, a world
    test's branch around its writes)."""
    out = {"ram": []}
    a = x = None
    world, pending, until = None, False, None
    for i in _walk(rom, at, limit=120):
        if until is not None and i.addr >= until:
            world, until = None, None
        if i.mn == "RTL":
            break
        if i.mn == "LDA" and i.mode == D.IMM_M:
            a = i.value
        elif i.mn == "LDX" and i.mode == D.IMM_X:
            x = i.value
        elif i.mn == "LDA" and i.mode in (D.ABS, D.LONG) and i.value & 0xFFFF == WORLD:
            pending = True
        elif i.mn == "CMP" and i.mode == D.IMM_M and pending:
            world, pending = {"world": i.value, "writes": []}, False
            out.setdefault("world_writes", []).append(world)
        elif i.mn in ("BNE", "BEQ") and world is not None:
            until = i.target
        elif i.mn == "STA" and i.mode in (D.ABS, D.LONG) and world is not None:
            world["writes"].append([i.value & 0xFFFF, a])
        elif i.mn == "JSL":
            s = _setter(rom, i.target)
            if s and x is not None and a is not None:
                out["ram"].append([s[0], s[1] + x, a if s[0] == "set" else 0xFF & ~a])
        elif i.mn in ("TRB", "TSB") and i.mode == D.ABS and a is not None:
            out["ram"].append(["clear" if i.mn == "TRB" else "set", i.value, a])
    return out


def key_item_dispatch(mod, routine):
    """({key item id: routine}, (flags base, mask table)) from a dispatcher `CMP #id / BNE / JSL routine` ... ending
    with the key item's own bit (`LDA base,Y / ORA masks,X / STA base,Y`)."""
    rom = _rom(mod)
    ins = _walk(rom, routine, limit=600, stop_at_return=False)
    out, cmp, bit = {}, None, None
    for k, i in enumerate(ins):
        if i.mn == "CMP" and i.mode == D.IMM_M:
            cmp = i.value
        elif i.mn == "JSL" and cmp is not None:
            out.setdefault(cmp, i.target)
            cmp = None
        elif i.mn == "LDA" and i.mode == D.ABSY and k + 2 < len(ins) and ins[k + 1].mn == "ORA" \
                and ins[k + 1].mode == D.LONGX and ins[k + 2].mn == "STA" and ins[k + 2].value == i.value:
            bit = (i.value, ins[k + 1].value)
            break
        elif i.mn in ("RTL", "JML") and out:
            break
    return out, bit


def reward_names(mod, van):
    """{reward type: (name table address, record size)} from the mod's hook on the game's item name lookup (where the
    game reads a 24-byte name by index: `LDA names,X`): a JML the vanilla code lacks into code that compares the
    reward type and adds an offset (LDA #offset / ADC $0F) to the index."""
    import ff5snes as F5
    g = F5.Game(van)
    base, end = g.span("item_name_long")
    size = 24
    want = bytes([0xBF, base & 0xFF, base >> 8 & 0xFF, 0xC0 | base >> 16])
    rom = _rom(mod)
    out = {}
    at = van.find(want, 0, 0x10000)
    while at >= 0:
        for k in range(at - 16, at):
            if mod[k] == 0x5C and van[k] != 0x5C:
                hook = int.from_bytes(mod[k + 1:k + 4], "little")
                ins = _walk(rom, hook, limit=80, m8=False, stop_at_return=False)
                by = {i.addr: n for n, i in enumerate(ins)}
                for a, b in zip(ins, ins[1:]):
                    if a.mn == "CMP" and a.mode == D.IMM_M and a.m8 and b.mn == "BEQ" and b.target in by:
                        for j in ins[by[b.target]:by[b.target] + 8]:
                            if j.mn == "LDA" and j.mode == D.IMM_M and not j.m8:
                                out[a.value] = ((0xC00000 | base) + j.value, size)
                                break
                break
        if out:
            break
        at = van.find(want, at + 1, 0x10000)
    return out


def decode_name(mod, van, addr, size=24):
    import ff5snes as F5
    ct = F5.Game(van).rl.char_table("text_en")
    raw = mod[addr & 0x3FFFFF:(addr & 0x3FFFFF) + size]
    s = []
    for b in raw:
        if b == 0xFF:
            if s and s[-1] != " ":
                s.append(" ")
            continue
        c = ct.get(bytes([b]))
        s.append(c if isinstance(c, str) else " " if b == 0x96 else "?")
    return "".join(s).strip()


def key_item_type(mod, van, cmds=None):
    """The reward type key_items reads (the first branch that calls a key item dispatcher), or None."""
    cmds = cmds if cmds is not None else own_commands(mod, van, sizes=vanilla_sizes())
    _, d = reward_command(cmds)
    for t, routine in (d or {}).get("branches", {}).items():
        if routine is None:
            continue
        disp, bit = key_item_dispatch(mod, routine)
        if disp and bit:
            return t
    return None


def key_items(mod, van, cmds=None, slot_rewards=()):
    """{key item id: {"name", "bit": [address, mask], "ram": [...], "world_writes"?}}: the reward type whose branch
    calls a dispatcher (CMP #id / BNE / JSL routine, then the key item's own bit) is the key item type; its ids are
    the dispatcher's and those the slots give (slot_rewards: [(type, id)])."""
    cmds = cmds if cmds is not None else own_commands(mod, van, sizes=vanilla_sizes())
    _, d = reward_command(cmds)
    if not d:
        return {}
    rom = _rom(mod)
    names = reward_names(mod, van)
    out = {}
    for t, routine in d["branches"].items():
        if routine is None:
            continue
        disp, bit = key_item_dispatch(mod, routine)
        if not disp or not bit:
            continue
        masks = [mod[(bit[1] & 0x3FFFFF) + k] for k in range(8)]
        ids = sorted(set(disp) | {v for k, v in slot_rewards if k == t})
        for k in ids:
            e = {"bit": [bit[0] + (k >> 3), masks[k & 7]]}
            if t in names:
                e["name"] = decode_name(mod, van, names[t][0] + names[t][1] * k, names[t][1])
            if k in disp:
                e.update(_effects(rom, disp[k]))
            else:
                e["ram"] = []
            out[k] = e
        return out
    return {}


# FF V's menu item use: the field runs a trigger list for an item used in the menu ($0139: Tent $F0 -> list $11,
# Cabin $F1 -> $12, the Warp spell $3E -> $19; field-main "check if an item was used in the menu", C0/011F), and the
# menu's item use starts at C2/BB02 (LDA $7A00,X: the item). A mod that adds a usable item hooks both.
FIELD_ITEM_EVENT, MENU_ITEM_USE = 0xC0011F, 0xC2BB02
MENU_ITEM = 0x0139              # the item the menu used (the field's $0139; the menu's dp $39)
MAP_RAM = 0x0AD5                # a 16-bit read here: low byte = map index high byte, high byte = map index low byte


def _long_hook(rom, at):
    """A JML's target when the mod put one at `at`, else None (nor in a ROM too short to have code there)."""
    try:
        i = D.decode(rom, at)
    except ValueError:
        return None
    return i.target if i.mn == "JML" and i.mode == D.LONG else None


@fact
def item_events(mod, van):
    """[{"item", "trigger", "deny_maps", "keep", "hooks"}]: the items a mod made usable in the field menu whose use
    runs a trigger list, read from its hooks on the game's own item use. The field side (C0/011F hooked): each
    CMP #item / BEQ to LDX #n (n = the trigger list * 2) that vanilla's chain lacks. The menu side (C2/BB02
    hooked): the maps where the item is refused (a 16-bit LDA $0AD5 then CMP #map / BEQ), and keep = the item's
    branch leaves the menu (JML) without the game's own use, which takes the item. Nothing without the hooks."""
    rom, vrom = _rom(mod), _rom(van)
    field = _long_hook(rom, FIELD_ITEM_EVENT)
    if field is None:
        return []
    # vanilla's own: LDA $0139; CMP #i; BNE; LDX #n ...
    own = set()
    for i in D.linear(vrom, FIELD_ITEM_EVENT, count=16, m8=True, x8=False):
        if i.mn == "CMP" and i.mode == D.IMM_M:
            own.add(i.value)
    found = {}
    ins = _walk(rom, field, limit=60, m8=True, x8=False, stop_at_return=False)
    for a, b in zip(ins, ins[1:]):
        if a.mn == "CMP" and a.mode == D.IMM_M and b.mn == "BEQ" and a.value not in own:
            t = D.decode(rom, b.target, True, False)
            if t.mn == "LDX" and t.mode == D.IMM_X:
                found[a.value] = t.value // 2
    if not found:
        return []
    hooks = [f"{FIELD_ITEM_EVENT:06X}"]
    deny, keep = [], False
    menu = _long_hook(rom, MENU_ITEM_USE)
    if menu is not None:
        hooks.append(f"{MENU_ITEM_USE:06X}")
        ins = _walk(rom, menu, limit=400, m8=True, x8=False, stop_at_return=False)
        reading = False
        for k, i in enumerate(ins):
            if i.mn == "LDA" and i.mode == D.ABS:
                reading = i.value == MAP_RAM and not i.m8
            elif reading and i.mn == "CMP" and i.mode == D.IMM_M and not i.m8 and k + 1 < len(ins) and ins[k + 1].mn == "BEQ":
                deny.append((i.value >> 8) | (i.value & 0xFF) << 8)
            # the item's way out: its own value to the menu's item byte, then straight out of the menu
            if (i.mn == "LDA" and i.mode == D.IMM_M and i.value in found and k + 2 < len(ins)
                    and ins[k + 1].mn == "STA" and ins[k + 1].value == (MENU_ITEM & 0xFF) and ins[k + 2].mn == "JML"):
                keep = True
    return [{"item": it, "trigger": n, "deny_maps": sorted(set(deny)), "keep": keep, "hooks": hooks}
            for it, n in sorted(found.items())]


TRIGGER_CONDS = 0xC0046C       # the field's event-trigger check loads the trigger's condition list range here
NPC_CONDS = 0xC02F9C           # talking to an NPC loads the range of its script's case list here
XY_RAM = 0x0AD8                 # a 16-bit read here: low byte = the party's x, high byte = y
MAP_ID_RAM = 0x0AD6             # a 16-bit read here: the map index


def _spot_lists(mod, van, site):
    """[{"map", "x", "y", "start", "end", "base"}]: the spots where a mod's hook on the code at `site`, which loads the
    range of a case list, swaps it for a list of its own: each block reads the map index ($0AD6) and the party's cell
    ($0AD8: x low, y high), compares each with an immediate, then stores new range offsets (LDA #start, STA $23; LDA
    #end, STA $26). base = what the offsets count from (the table of the hook's own LDA long,X). Nothing without the
    hook (vanilla loads the trigger's or the NPC's own range there)."""
    rom = _rom(mod)
    if _long_hook(_rom(van), site) is not None:
        return []
    at = _long_hook(rom, site)
    if at is None:
        return []
    out, base, reg, cur, acc = [], None, None, {}, None
    for i in _walk(rom, at, limit=600, m8=False, x8=False, stop_at_return=True):
        if i.mn == "LDA" and i.mode == D.LONGX and base is None:
            base = i.value
        elif i.mn == "LDA" and i.mode == D.ABS:
            reg = i.value
        elif i.mn == "CMP" and i.mode == D.IMM_M and not i.m8 and reg in (MAP_ID_RAM, XY_RAM):
            cur[reg] = i.value
        elif i.mn == "LDA" and i.mode == D.IMM_M:
            acc = i.value
        elif i.mn == "STA" and i.mode == D.DP and i.value in (0x23, 0x26) and acc is not None:
            cur[i.value] = acc
        elif i.mn in ("JMP", "JML", "BRA", "BRL"):
            if {MAP_ID_RAM, XY_RAM, 0x23, 0x26} <= set(cur):
                out.append({"map": cur[MAP_ID_RAM], "x": cur[XY_RAM] & 0xFF, "y": cur[XY_RAM] >> 8,
                            "start": cur[0x23], "end": cur[0x26]})
            cur, reg, acc = {}, None, None
    return [dict(o, base=base) for o in out] if base is not None else []


@fact
def cond_overrides(mod, van):
    """_spot_lists of the event-trigger check (C0/046C): the cells whose trigger gets a condition list of the mod's own."""
    return _spot_lists(mod, van, TRIGGER_CONDS)


@fact
def npc_overrides(mod, van):
    """_spot_lists of the talk to an NPC (C0/2F9C): the cells from which an NPC answers by a case list of the mod's own."""
    return _spot_lists(mod, van, NPC_CONDS)


TRIGGER_SCAN = 0xC00654         # the field's search of a map's event triggers for the party's cell (X = its next row)
START_DP, END_DP = 0x26, 0x23   # where that search keeps its first row's offset, and its end


@fact
def trigger_spots(mod, van):
    """[{"map", "x", "y", "from", "to", "table", "unless", "sets"}]: the cells for which a mod's hook on the event-trigger
    search (C0/0654) makes the game look through rows of the mod's own (table + from .. to: x, y, condition list; from
    None: from the map's own first row on), so a map whose list has no room for another trigger gets one. Blocks as in
    _spot_lists; a block may first test a RAM bit that turns it off (LDA flag / AND #mask / BNE: "unless" [address,
    mask]) and set bits of its own ("sets" [[address, mask]], through a setter routine)."""
    rom = _rom(mod)
    if _long_hook(_rom(van), TRIGGER_SCAN) is not None:
        return []
    at = _long_hook(rom, TRIGGER_SCAN)
    if at is None:
        return []
    out, table, cur, reg, acc, x = [], None, {}, None, None, None
    ins = _walk(rom, at, limit=600, m8=False, x8=False, stop_at_return=True)
    for k, i in enumerate(ins):
        if i.mode == D.LONGX and i.mn in ("CMP", "LDA"):
            table = i.value
            break
        if i.mn == "LDA" and i.mode == D.ABS:
            reg = i.value
            if reg == MAP_ID_RAM:
                cur = {}
        elif i.mn == "CMP" and i.mode == D.IMM_M and reg in (MAP_ID_RAM, XY_RAM):
            cur[reg] = i.value
        elif i.mn == "AND" and i.mode == D.IMM_M and ins[k + 1].mn == "BNE":
            cur["unless"] = [reg, i.value]
        elif i.mn == "LDA" and i.mode == D.IMM_M:
            acc = i.value
        elif i.mn == "LDX" and i.mode == D.IMM_X:
            x = i.value
        elif i.mn == "STA" and i.mode == D.DP and i.value in (START_DP, END_DP):
            cur[i.value] = acc
        elif i.mn == "TAX":
            cur["from"] = acc
        elif i.mn == "JSL":
            s = _setter(rom, i.target)
            if s and s[0] == "set" and x is not None:
                cur.setdefault("sets", []).append([s[1] + x, acc])
        elif i.mn == "JMP" and {MAP_ID_RAM, XY_RAM, END_DP} <= set(cur):
            out.append({"map": cur[MAP_ID_RAM], "x": cur[XY_RAM] & 0xFF, "y": cur[XY_RAM] >> 8, "from": cur.get("from"),
                        "to": cur[END_DP], "unless": cur.get("unless"), "sets": cur.get("sets", [])})
            cur = {}
    return [dict(o, table=table) for o in out] if table is not None else []


STEP_RIDING = 0xC0061E          # the world map's step check reads the vehicle ridden here
RIDING_RAM = 0x0ADC


@fact
def step_riding(mod, van):
    """[{"vehicle", "map", "x", "y", "needs"}]: the world map cells whose triggers answer the party in one more vehicle
    than the game's own rule allows, from a mod's hook on that check (C0/061E): CMP #vehicle / BEQ to a chain of LDA
    address / CMP #value tests (the party's map and cell; "needs" [[address, value]]: the rest)."""
    rom = _rom(mod)
    at = _long_hook(rom, STEP_RIDING)
    if at is None or _long_hook(_rom(van), STEP_RIDING) is not None:
        return []
    ins, out = _walk(rom, at, limit=60, stop_at_return=True), []
    own = {i.value for i in _walk(_rom(van), STEP_RIDING, limit=8) if i.mn == "CMP" and i.mode == D.IMM_M}
    for a, b in zip(ins, ins[1:]):
        if a.mn != "CMP" or a.mode != D.IMM_M or b.mn != "BEQ" or a.value in own:
            continue
        tests, reg = {}, None
        for i in _walk(rom, b.target, limit=16, stop_at_return=True):
            if i.mn == "LDA" and i.mode == D.ABS:
                reg = i.value
                tests[reg] = 0                  # (a BNE right after the load: 0)
            elif i.mn == "CMP" and i.mode == D.IMM_M:
                tests[reg] = i.value
            elif i.mn != "BNE":
                break
        if {MAP_ID_RAM, XY_RAM, XY_RAM + 1} <= set(tests):
            out.append({"vehicle": a.value, "map": tests.pop(MAP_ID_RAM), "x": tests.pop(XY_RAM),
                        "y": tests.pop(XY_RAM + 1), "needs": sorted([k, v] for k, v in tests.items())})
    return out


INN_TEXT, INN_GIL = 0xE02D41, 0xC0BBFD   # the inn command's lines are found, and its price taken, here
INN_ARG, INN_PRICE_RAM, GIL_RAM = 0x0BDF, 0x0B37, 0x0947
TEXT_PTR, TEXT_BANK = 0xB1, 0x19D5


@fact
def inn_offers(mod, van):
    """[{"arg", "price", "ask", "paid", "free"}]: the inn command's operands a mod's hooks give a price and lines of
    their own (E0/2D41, where a line's address is found, and C0/BBFD, where the gil is taken): ask / paid the lines'
    addresses, free: the hook never writes the party's gil (the mod's event charges it itself)."""
    rom, vrom = _rom(mod), _rom(van)
    text, gil = _long_hook(rom, INN_TEXT), _long_hook(rom, INN_GIL)
    if text is None or gil is None or _long_hook(vrom, INN_TEXT) is not None:
        return []

    def block(at, m8):
        """(the operand a hook's first CMP picks, that block's instructions)."""
        ins = _walk(rom, at, limit=60, m8=m8, stop_at_return=False)
        k = next((k for k, i in enumerate(ins) if i.mn == "CMP" and k and ins[k - 1].value == INN_ARG), None)
        if k is None or ins[k + 1].mn != "BNE":
            return None, []
        return ins[k].value, [i for i in ins[k + 2:] if i.addr < ins[k + 1].target]
    arg, ins = block(text, False)
    arg2, pays = block(gil, True)
    if arg is None or arg != arg2:
        return []
    lines, at = [], None
    for a, b in zip(ins, ins[1:]):
        if a.mn == "LDA" and a.mode == D.IMM_M and b.mn == "STA":
            if b.value == TEXT_PTR:
                at = a.value
            elif b.value == TEXT_BANK and at is not None:
                lines.append(a.value << 16 | at)
    price = {b.value - INN_PRICE_RAM: a.value for a, b in zip(pays, pays[1:])
             if a.mn == "LDA" and a.mode == D.IMM_M and b.mn == "STA" and b.value in (INN_PRICE_RAM, INN_PRICE_RAM + 1)}
    if len(lines) != 2 or not price:
        return []
    return [{"arg": arg, "price": price.get(0, 0) | price.get(1, 0) << 8, "ask": lines[0], "paid": lines[1],
             "free": not any(i.mn == "STA" and i.value == GIL_RAM for i in pays)}]


SHOP_KINDS = 0xC0F1EC           # the shop menu's kind byte per shop type ($80 = sells spells)
SHOP_LIST, SHOP_AWARD, SHOP_PRICE = 0xC2F12B, 0xC2F012, 0xC2F2BF   # the shop menu's list, award and price reads
ABILITY_SHOP = 0xC0             # the kind byte of a shop that sells abilities and jobs


def _shop_price_tables(rom):
    """(a magic shop's price table, an ability shop's) as the mod's hook on the shop menu's price read has them: the
    LDA long,X each way of its CMP #$C0C0 / BEQ (the kind byte, read as a word) comes to. (None, None) with no hook."""
    at = _long_hook(rom, SHOP_PRICE)
    if at is None:
        return None, None

    def table(ins):
        return next((i.value for i in ins if i.mn == "LDA" and i.mode == D.LONGX), None)
    ins = _walk(rom, at, limit=40, m8=False, x8=False, stop_at_return=False)
    for k, (a, b) in enumerate(zip(ins, ins[1:])):
        if a.mn == "CMP" and a.mode == D.IMM_M and a.value == ABILITY_SHOP * 0x101 and b.mn == "BEQ":
            return (table([i for i in ins[k + 2:] if i.addr < b.target]),
                    table(_walk(rom, b.target, limit=8, m8=False, x8=False, stop_at_return=False)))
    return None, None


@fact
def spell_prices(mod, van):
    """The address of the mod's own price table for magic shops (two bytes per spell id, FF V's price code), or None:
    its spells cost what vanilla's table says."""
    return _shop_price_tables(_rom(mod))[0]


@fact
def ability_shops(mod, van):
    """{"types", "prices", "jobs_from", "hooks"} when a mod's shops sell abilities and jobs (hooks on the shop menu's
    list, award and price reads): types = the shop types whose kind byte ($C0F1EC + type) the mod set to $C0; prices
    = the price table its price hook reads for them (LDA long,X after its CMP #$C0C0); jobs_from = the first id that
    is a job (its award hook's CMP #n / BCS: ids below are abilities, by the menu's ability list; n and on = job
    id - n). Nothing without the list hook."""
    rom = _rom(mod)
    if _long_hook(rom, SHOP_LIST) is None:
        return {}
    k = SHOP_KINDS & 0xFFFF
    types = [t for t in range(8) if mod[k + t] == ABILITY_SHOP and van[k + t] != ABILITY_SHOP]
    if not types:
        return {}
    prices = _shop_price_tables(rom)[1]
    jobs_from = None
    at = _long_hook(rom, SHOP_AWARD)
    if at is not None:
        seen = set()
        todo = [at]
        while todo and jobs_from is None and len(seen) < 8:
            a0 = todo.pop(0)
            if a0 in seen:
                continue
            seen.add(a0)
            ins = _walk(rom, a0, limit=80, m8=True, x8=False, stop_at_return=False)
            for a, b in zip(ins, ins[1:]):
                if a.mn == "CMP" and a.mode == D.IMM_M and b.mn == "BCS":
                    jobs_from = a.value & 0xFF
                    break
                t = _jump_target(a)
                if t is not None and _inc_size(t) is None:
                    todo.append(t)
    hooks = [f"{h:06X}" for h in (SHOP_LIST, SHOP_AWARD, SHOP_PRICE) if _long_hook(rom, h) is not None]
    return {"types": types, "prices": prices, "jobs_from": jobs_from, "hooks": hooks}


def vanilla_sizes():
    """{code: size} of FF V's own commands (a fixed size; variable ones left out)."""
    import ff5_events as EV
    return {c: r[3] for c, r in EV.OPS.items() if isinstance(r[3], int)}


def read(mod, van):
    """Everything above: {"commands", "reward", "slots", "key_items", "names"}."""
    cmds = own_commands(mod, van, sizes=vanilla_sizes())
    code, d = reward_command(cmds)
    slots = reward_slots(mod, van, cmds) if code is not None else []
    ids = []
    for s in slots:
        a = s["address"] & 0x3FFFFF
        ids.append((mod[a], mod[a + 1]))
    return {"commands": cmds, "reward": code, "slots": slots, "slot_rewards": ids,
            "names": reward_names(mod, van)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mod")
    ap.add_argument("--base", help="the base ROM an .asm/.ips patch applies to")
    a = ap.parse_args(argv)
    import ff5snes as F5
    import snes_patch as SP
    van = open(F5.vanilla_rom_path(), "rb").read()
    mod = SP.load(a.mod, van, base=a.base) if a.base or not a.mod.endswith((".sfc", ".smc")) else open(a.mod, "rb").read()
    r = read(mod, van)
    for c, d in sorted(r["commands"].items()):
        print(f"{c:02X}: {d.get('kind')} size {d.get('size')} handler {d['handler']:06X}"
              + (f" table {d['table']:06X}" if "table" in d else ""))
    print(f"reward slots: {len(r['slots'])}")
    print(json.dumps(key_items(mod, van, r["commands"], r["slot_rewards"]))[:2000])


if __name__ == "__main__":
    main()
