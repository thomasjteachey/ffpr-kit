"""FF VI's Status page, item by item: what each piece of gear makes of a character by the ROM's own code (C2/0006: "update
equipment", which every hack of the game still answers at), beside what the port shows (the harness's `picture sheet`).

    steps(ids)                  the batch steps that ask the port: each character wears everything it can, one after the other
    read(log)                   what the port showed
    differences(ids, rows)      [(character, item, what, SNES, port)]: the ROM is given the very gear the port had on

The attack isn't compared: the remaster adds the character's own to it and half more for a two-handed grip, the SNES game does
that in its damage, which is the ROM judge's. What an item does in a battle beside its numbers (an element, a status, an effect) is the port's tables' business (the audits
`columns` and `damage`); this is what the numbers come to once the game has added them up, plugins included."""
import json
import re

import ff6snes as S
import idmap as M
from romjudge.run import Job, Rom

ENTRY = 0xC20006                          # JMP to it: C2/0E77 in the plain game. A: the character
RECORD, SIZE = 0x1600, 37
OUT = 0x11A0                              # its answer, to $11DF
WEAPON, ARMOR, SHIELD, HELMET, RELIC = 1, 2, 3, 4, 5                      # an item's type
SLOT = {WEAPON: 0, SHIELD: 1, HELMET: 2, ARMOR: 3, RELIC: 4}              # its place in the character's record
PR_SLOT = {WEAPON: 1, SHIELD: 2, ARMOR: 3, HELMET: 4, RELIC: 5}           # and the remaster's equip slot
HALF_MORE = 0x1C, 0x10                    # the bit for "vigor and a half", which the SNES game reckons when a battle starts
SHARE = ("evade", "magic evade")          # of 256 on the SNES, of 100 on the remaster
FIELDS = {"vigor": 6, "speed": 4, "stamina": 2, "magic": 0, "defense": 0x1A, "magic defense": 0x1B, "evade": 8, "magic evade": 10}
WIDE = ("vigor", "evade", "magic evade")
SHOWN = {"vigor": ("shown", 0), "speed": ("shown", 1), "stamina": ("shown", 2), "magic": ("shown", 3), "defense": ("defense",),
         "magic defense": ("magic_defense",), "evade": ("evasion",), "magic evade": ("magic_evasion",)}
LINE = re.compile(r"\[sheet\] (\{.*\})\s*$")


PEOPLE = range(14)


def wearable(rom, actor):
    """[(SNES item, type)] of what a character can wear, relics last (the port's relic place stays filled)."""
    out = [(it.id, it.raw[0] & 7) for it in S.items(rom)
           if it.raw[0] & 7 in SLOT and it.equip_chars >> actor & 1 and it.name and M.item(it.id)]
    return sorted(out, key=lambda x: (x[1] == RELIC, x[1], x[0]))


def steps(ids):
    """Each character joins, wears everything, and goes."""
    rom, out = S.Rom(ids.rom_path), []
    for i in PEOPLE:
        todo = [f"{M.item_content(item)}:{PR_SLOT[kind]}" for item, kind in wearable(rom, i)]
        out.append(f"fixture join {M.character(i)}")
        out += [f"picture sheet {M.character(i)} " + " ".join(todo[k:k + 40]) for k in range(0, len(todo), 40)]
        if i:
            out.append(f"fixture leave {M.character(i)}")
    return out


def rom_sheets(ids, asked):
    """What the ROM makes of {key: (actor, [six SNES items])}, with the stats the actor starts with."""
    people = S.characters(S.Rom(ids.rom_path))
    jobs = []
    for actor, gear in asked.values():
        c, who = bytearray(SIZE), people[actor]
        c[0], c[8], c[30] = actor, 10, 0xFF
        for k, name in enumerate(("vigor", "speed", "stamina", "magic")):
            c[26 + k] = getattr(who, name)
        c[31:37] = bytes(gear)
        # A: the character; the routine keeps the caller's bank and registers and returns far
        jobs.append(Job(ENTRY, {RECORD: bytes(c)}, [(OUT, 0x40)], a=0, far=True))
    out = {}
    for key, a in zip(asked, Rom(ids.rom_path, "exhirom" if len(ids.rom) > 0x400000 else "hirom").run(jobs)):
        if a.error:
            raise RuntimeError(f"{key}: {a.error}")
        b = a.read[0]
        row = {k: b[at] | (b[at + 1] << 8 if k in WIDE else 0) for k, at in FIELDS.items()}
        row.update({k: min(row[k] * 100 // 256, 100) for k in SHARE})
        if b[HALF_MORE[0]] & HALF_MORE[1]:
            row["vigor"] = row["vigor"] * 3 // 2
        out[key] = row
    return out


def read(path):
    """{(character, content): the port's row}"""
    out = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = LINE.search(line)
            if m:
                row = json.loads(m.group(1))
                out[row["who"], row["content"]] = row
    return out


def differences(ids, rows):
    """[(character, SNES item, what, SNES, port)] of the port's rows (read); an item it didn't put on is one too."""
    item_of = {M.item_content(i): i for i in reversed(range(255)) if M.item(i)}
    asked, out = {}, []
    for (who, content), row in rows.items():
        if not row["worn"]:
            out.append((who, item_of[content], "can be worn", True, False))
            continue
        gear = [0xFF] * 6
        for slot, c in row["gear"]:
            if c in item_of:                                    # (a bare hand is an item of the remaster's)
                gear[slot - 1] = item_of[c]
        asked[who, content] = who - 1, gear
    for key, mine in rom_sheets(ids, asked).items():
        row = rows[key]
        theirs = {what: row[path[0]] if len(path) == 1 else row[path[0]][path[1]] for what, path in SHOWN.items()}
        out += [(key[0], item_of[key[1]], what, mine[what], theirs[what]) for what in theirs
                if abs(theirs[what] - mine[what]) > (what in SHARE)]              # (a share of 256 is rounded on the way)
    return out
