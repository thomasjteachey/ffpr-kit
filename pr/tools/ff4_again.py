"""New Game+ in an FF IV hack: the FD command whose code tells the story again from the save as it stands (levels, gear, spells and
bag stay). Read from the code itself:

  rules: {"scene": FD's number, "code": "bank/address" of the routine that does it, "talk": "bank/address" of the jump the mod put
         at the end of a talk: its code begins the story when an event switch is on, "stays": "bank/address" where the scene looks
         at the event switch that keeps it on the last picture for good (the story ends there: the port goes to the title)}

  written()   what the routine writes to the RAM where the story is: chests, event and NPC switches, vehicles, a spell list
  rows()      the event package's rows for that command: the remaster's end roll (ff4_cinematics) first, then the same here.
              The chests and the remaster's own story flags are PrKit/Ff4/StoryAgain.cs's
"""
import re

import ff4_events as E

SWITCHES, NPCS, CHESTS, VEHICLES = (0x14E0, 32), (0x16C0, 64), (0x14A0, 64), (0x170C, 32)
MOVE = re.compile(rb"\xA2(..)\xA0(..)(?:\x7B)?\xA9(.)\x54\x7E(.)", re.S)            # LDX #from / LDY #to / LDA #n-1 / MVN
CLEAR = re.compile(rb"\xA2(..)\x9E(..)\xCA\x10\xFA", re.S)                          # LDX #n-1 / STZ to,X / DEX / BPL
TURNS = re.compile(rb"\xAD(..)\x29(.)\xD0\x04\x22(...)", re.S)                      # LDA switches / AND # / BNE over / JSL
BEGINS = re.compile(rb"\xAD(..)\x30\x01\x60\xAD\1\x29\x7F\x8D\1", re.S)            # LDA switches / BMI / RTS / LDA / AND #$7F / STA: their bit 7
END = b"\x28\x7B\x6B"                                                               # PLP / TDC / RTL


def word(b):
    return int.from_bytes(b, "little")


def written(data, address):
    """({RAM address: byte}, (spell list, spells) or None, (event switch, routine) or None: what it calls while the switch is off)."""
    at = E.lorom(int(address.replace("/", ""), 16))
    code = data[at:data.index(END, at, at + 0x200)]
    ram = {}
    for m in MOVE.finditer(code):
        start = E.lorom(m[4][0] << 16 | word(m[1]))
        ram.update({word(m[2]) + k: data[start + k] for k in range(m[3][0] + 1)})
    for m in CLEAR.finditer(code):
        ram.update({word(m[2]) + k: 0 for k in range(word(m[1]) + 1)})
    turns = None
    if m := TURNS.search(code):
        turns = (word(m[1]) - SWITCHES[0]) * 8 + m[2][0].bit_length() - 1, word(m[3])
    return ram, E.list_written(data, code), turns


def begins(data, address):
    """The event switch that has the opening run once more after a talk."""
    at = E.lorom(int(address.replace("/", ""), 16))
    if data[at] != 0x4C:
        raise ValueError(f"New Game+: no jump at {address}")
    to = at & ~0x7FFF | word(data[at + 1:at + 3]) & 0x7FFF
    return (word(BEGINS.search(data, to, to + 0x20)[1]) - SWITCHES[0]) * 8 + 7


def stays(data, address):
    """The event switch with which the scene never ends."""
    at = E.lorom(int(address.replace("/", ""), 16))
    if data[at] != 0xAD or data[at + 3] != 0x30:                                    # LDA switches / BMI: their bit 7
        raise ValueError(f"New Game+: no look at a switch at {address}")
    return (word(data[at + 1:at + 3]) - SWITCHES[0]) * 8 + 7


def block(ram, place):
    first, size = place
    return bytes(ram[first + k] for k in range(size)) if first in ram else None


def story_bits(ram):
    """[[VM bit, 1|0]] for the switches it writes, all of them."""
    out = []
    for place, first in ((SWITCHES, 0), (NPCS, E.NPC_BIT)):
        if (b := block(ram, place)) is not None:
            out += [[first + n, b[n >> 3] >> (n & 7) & 1] for n in range(8 * len(b))]
    return out


def rows(rom, ops, rules, party=None, teach=None, own_bits=(), vehicles=()):
    """Adds to `ops` ({address: row}, the scene's pictures in it already) what the command does. own_bits: story bits only the port has,
    all off in a new game; vehicles: the remaster's, which nobody has yet. Returns how many commands did it."""
    ram, taught, turns = written(rom.data, rules["code"])
    if any(block(ram, CHESTS) or b"\1") or any(block(ram, VEHICLES) or b"\1"):
        raise ValueError(f"New Game+: {rules['code']} leaves a chest open or a vehicle somewhere")
    bits = story_bits(ram) + [[b, 0] for b in own_bits]
    more = [E._op("SysCall", s=["KIT:story_again"], comment="New Game+: every chest shut, the remaster's story untold")]
    more += [E._op("LoseVehicle", [v], comment="nobody has it yet") for v in vehicles]
    learn = {}
    if taught:
        more += teach(*taught, f"New Game+: spell list {taught[0]}") if teach else []
        learn = {"learn": [[taught[0], s] for s in taught[1]]}
    done = 0
    for pos, op, n in E.FE.each_command(rom.code, rom.events, rom.dl):
        if op != 0xFD or n != 2 or rom.code[pos + 1] != rules["scene"]:
            continue
        have = ops.get(str(pos), {})
        row = {**have, "ops": have.get("ops", []) + more, "bits": have.get("bits", []) + bits, **learn}
        if turns:
            if not party:
                raise ValueError("New Game+: its routine changes who Cecil is, and nobody says how")
            change = E._op("SysCall", s=[party.turn()], comment="Cecil begins as he began")
            row = {**row, "when": [[turns[0], 0]], "ops": have.get("ops", []) + [change] + more, "else": row}
        if rules.get("stays"):
            title = E._op("GoToTitle", comment="The End")
            row = {**have, "when": [[stays(rom.data, rules["stays"]), 1]], "ops": have.get("ops", []) + [title], "else": row}
        ops[str(pos)] = row
        done += 1
    return done
