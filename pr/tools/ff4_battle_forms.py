"""Monsters that come and go in the middle of a battle: the "forms" of the port's "ff4_battle" (PrKit/Ff4/SnesForms.cs).

A formation of the ROM names up to three kinds of monsters and may hide some at first. Attack effects bring them: a
reinforcement for an empty seat, or one form of a boss for the other. The PR's party rows say who stands there, not who comes
later: seats() tells the kit, and gives each hidden monster a free slot of its party with its place and no monster in it.
Which attacks do such things is read from their records (the routine's number).
"""
from ff4_battle import LATER, attack_records, attack_rows, party

ROUTINES = {"call": 0x29, "guard": 0x2E, "unguard": 0x2F, "change": 0x31, "end": 0x32, "aim": 0x33}
# the PR's rows of these do something of their own (wake the fallen, strike at once): what happens here stands in for it
OWN = ("call", "aim")
NOTHING = (19,)
# conditions some monsters of the PR start with for its own scripted fights: nothing hits them, everything does, nothing they
# do misses. The SNES game has no such state: a guard comes and goes with the attacks above
SCRIPTED = {"431", "443", "444"}


def unmark(port):
    """Takes the PR's scripted marks off the monsters' start conditions."""
    types = {i: r["condition_type"] for i, r in port.mm.table("condition").rows.items()}
    marked = {r["group_id"] for r in port.mm.table("condition_group").rows.values() if types.get(int(r["condition_id"] or 0)) in SCRIPTED}
    monsters = port.mm.table("monster")
    for i in [i for i, r in monsters.rows.items() if r["initial_condition"] in marked - {"0"}]:
        monsters.set(i, "initial_condition", 0)


def forms(port, rows, rules):
    """rules: {"guarded": [battle..]: nothing touches the monsters from the start, "through": {"items": [item..], "attacks": [..]}: but these}."""
    records, attacks = attack_records(port.mod.data, port.mod.rip), attack_rows(port, rows.copies)
    does = {name: sorted(row for row, slot in attacks.items() if records[slot][3] & 0x7F == n) for name, n in ROUTINES.items()}
    ability = port.mm.table("ability")
    for row in (r for name in OWN for r in does[name]):
        ability.set(row, "battle_function_group_id", rows.function_group(NOTHING))
        ability.set(row, "process_prog", "None")
    unmark(port)
    where, counts = seats(port)
    left, widths = ranks(port)
    through = rules.get("through", {})
    return {**{k: v for k, v in does.items() if v}, "seats": where, "counts": counts, "left": left, "widths": widths,
            "guarded": [party(b) for b in rules.get("guarded", ())],
            "ghosts": sorted(pid for pid, b in port.battles.items() if b.get("transparent")),
            "through": {"items": rows.contents(*through.get("items", ())),
                        "abilities": sorted(row for slot in through.get("attacks", ()) for row in rows.rows_of(slot))}}


WHITE, BLACK, CALL = 0x19, 0x31, 0x40       # the first spell slots past a school's
FUSED = 0x10                                 # the twins' command: for this list's fighters the attack `twin`


def autos(port, rows, rules):
    """The "auto" of the port (PrKit/Ff4/SnesAuto.cs), from the battles' scripts: pairs of 00 spell, 01 item, C0 + command and
    anything; FF ends a list. A second list is the character's whose class the ROM asks for (rules["own"], a status row), and
    everyone's own agility is rules["agility"] in such a battle. Nobody waits to cast there, nor pays."""
    spells = {}

    def spell(slot):
        if slot not in spells:
            spells[slot] = rows.spell(slot, ability_wait=0, use_value=0)
        return spells[slot]

    def act(code, value, theirs):
        if code == 0:
            command = next((c for last, c in ((WHITE, 0x02), (BLACK, 0x03), (CALL, 0x04)) if value < last), 0x03)
            return {"command": rows.commands[command], "ability": spell(value), "all": True}
        if code == 1:
            return {"command": rows.commands[0x01], "item": rows.contents(value)[0], "all": True}
        code -= 0xC0
        if code == FUSED:
            rows.struck_by[spell(rules["twin"])] = LATER[code]
            return {"command": rows.commands[code], "ability": spell(rules["twin"])}
        command = rows.commands[code]
        if isinstance(command, dict):              # a command that is another one for each who has it
            command = next(c for who, c in command.items() if (who == rules["own"]) == theirs)
        out = {"command": command, "ability": int(port.mm.table("command").rows[command]["ability_id"])}
        return {**out, "all": True} if code == 0x0E else out

    out = {}
    for pid, b in sorted(port.battles.items()):
        if "auto" not in b:
            continue
        raw, lists = bytes.fromhex(b["auto"]), [[]]
        while raw:
            if raw[0] == 0xFF:
                lists.append([])
                raw = raw[1:]
            else:
                lists[-1].append(act(raw[0], raw[1], len(lists) == 2))
                raw = raw[2:]
        out[str(pid)] = {"acts": lists[0], **({"who": rules["own"], "own": lists[1], "agility": rules["agility"]} if lists[1] else {})}
    return out


def seats(port):
    """({party: [[slot, monster row, kind]..]}, {party: [n, n, n, which hide]}) of every battle, in the ROM's order. Two kinds that
    are the same monster count as one, the first."""
    t, formations, where, counts = port.mm.table("monster_party"), port.mod.formations(), {}, {}
    for pid, b in sorted(port.battles.items()):
        raw, who, taken = formations[pid - 1]["raw"], b["monsters"], {m["slot"] for m in b["monsters"]}
        first = {}
        for m in who:
            first.setdefault(m["snes"], m["type"])
        out = []
        for m in who:
            slot = m["slot"]
            if not slot:
                slot = stand(port, t, pid, m["place"], taken)
                taken.add(slot)
            out.append([slot, m["row"], first[m["snes"]]])
        where[str(pid)] = out
        counts[str(pid)] = [raw[f"monster{k}Count"] if raw[f"monster{k}"] != 0xFF else 0 for k in (1, 2, 3)] + [raw["hiddenMonsters"]]
    return where, counts


def ranks(port):
    """({party: [left edge of each member's picture..]}, {monster row: its width}) in tiles, from which the SNES makes the
    monsters' rows (PrKit/Ff4/SnesRanks.cs); one monster alone is always in front."""
    import ff4_art
    import ff4_battle as FB
    pictures, places = ff4_art.Pictures(port.mod.img.data), port.mod.img.read("monsterPosition")
    formations, left = port.mod.formations(), {}
    for pid, b in sorted(port.battles.items()):
        if len(b["monsters"]) > 1:
            left[str(pid)] = [at["x"] for at in places[formations[pid - 1]["raw"]["monsterPosition"]][:len(b["monsters"])]]
    shown = {row: pictures.picture(m.id) for m, row in FB.monsters_of(port)}
    return left, {str(row): p.w // 8 if p else 2 for row, p in sorted(shown.items())}        # 2: drawn as a character


def stand(port, t, pid, place, taken):
    """A free slot of the party for a monster that comes later: the nearest to its place, moved to stand there. The row names
    no monster in it."""
    k, x, y = place
    fx, fy = (at + step * n for at, step, n in zip(port.CELL_FEET[k], port.OFFSET_PX, (x, y)))
    slot = min((c for c in port.CELL_FEET if c not in taken), key=lambda c: (port.CELL_FEET[c][0] - fx) ** 2 + (port.CELL_FEET[c][1] - fy) ** 2)
    cx, cy = port.CELL_FEET[slot]
    t.set(pid, f"monster{slot}_x_position", round((fx - cx) / port.OFFSET_PX[0]))
    t.set(pid, f"monster{slot}_y_position", round((fy - cy) / port.OFFSET_PX[1]))
    return slot
