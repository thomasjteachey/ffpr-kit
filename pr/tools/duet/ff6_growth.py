"""FF VI: what a level is worth. The game adds a level's HP and MP to what the character starts with, and asks the same
experience of everybody (three tables of 98, times 8 for the experience). The port is asked for its own characters at a few
levels (`fixture level`, which gives the experience the game itself says the level takes)."""
import json
import re

import ff6snes as S
import idmap as M

HP, MP, EXP = 0x26F4A0, 0x26F502, 0x2D8220
STEPS = 98
SOME = (5, 10, 15, 20, 25, 30, 40, 50, 65, 80, 99)
LINE = re.compile(r"\[picture\] growth(\d+)\.(\d+) note (\{.*\})\s*$")


class Growth:
    def __init__(self, ids):
        self.people = S.characters(S.Rom(ids.rom_path))
        self.hp, self.mp = ids.rom[HP:HP + STEPS], ids.rom[MP:MP + STEPS]
        self.exp = [int.from_bytes(ids.rom[EXP + 2 * i:EXP + 2 * i + 2], "little") for i in range(STEPS)]
        self.top = next((i for i, x in enumerate(self.exp) if x == 0), STEPS) + 1          # (a hack ends its levels with empty rows)

    @property
    def levels(self):
        # (a hack's own cap can be a level below its rows' end)
        return [x for x in SOME if x < self.top or self.top > STEPS]

    def at(self, actor, level):
        c = self.people[actor]
        return {"max HP": min(c.hp + sum(self.hp[:level - 1]), 9999), "max MP": min(c.mp + sum(self.mp[:level - 1]), 999),
                "experience": 8 * sum(self.exp[:level - 1])}


def steps(growth, actor):
    who = M.character(actor)
    return [s for x in growth.levels for s in (f"fixture level {who} {x}", f"picture note growth{actor}.{x}")]


def read(path):
    """{(actor, level): the character's row of the port's picture}"""
    out = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = LINE.search(line)
            if m:
                actor = int(m.group(1))
                row = json.loads(m.group(3))["characters"].get(str(M.character(actor)))
                if row:
                    out[actor, int(m.group(2))] = row
    return out


def differences(growth, rows):
    """[(actor, level, what, SNES, port)]"""
    out = []
    for (actor, level), row in rows.items():
        if row["level"] > level:
            continue                                            # (who joins at the party's level can't be shown lower)
        theirs = {"level": row["level"], "max HP": row["max_hp"], "max MP": row["max_mp"], "experience": row["exp"]}
        out += [(actor, level, what, x, theirs[what]) for what, x in {"level": level, **growth.at(actor, level)}.items() if theirs[what] != x]
    return out
