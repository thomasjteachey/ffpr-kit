"""Sketch abilities: the mod's per-monster table onto the PR's ability groups.

SNES: rages at F4600 (2 bytes per rage = monster 0-254), sketches at F4300 (2 bytes per monster):
spell ids, EE = Fight, EF = the monster's special. PR: monster.rage_ability_random_group_id /
release_ability_random_group_id -> ability_random_group rows (ability_id, invocation_rate); the
rage groups add a Fight row of their own (25%). A monster whose table the mod changed gets its
group's rows rewritten in place (same rows, same odds): each vanilla entry is matched to the
row that holds it (Fight = ability 1, the special = the row no spell explains), then takes the
mod's entry. Monsters whose rows don't match vanilla's entries are left alone (logged).
Control (F3D00) isn't here: the PR keeps it elsewhere.
"""
from collections import Counter, defaultdict

import ff6snes as S
import idmap as M
import port_specials
import prdata as P

# Rages are port_effects.port_rages' (its own odds per profile), not here.
TABLES = (("sketch", "release_ability_random_group_id", 0xF4300, 384, False),)
FIGHT, EE, EF, NONE = 1, 0xEE, 0xEF, 0xFF


def entries(rom, at, e):
    return list(rom.data[at + 2 * e:at + 2 * e + 2])


def weighted_sketch_members(sketch, weights, special, valid_abilities):
    """Resolve a ROM's weighted Sketch entries to a PR random-ability group."""
    abilities = Counter()
    for opcode, weight in zip(sketch, weights, strict=True):
        ability = FIGHT if opcode == EE else special if opcode == EF else M.spell(opcode)
        if not ability or ability not in valid_abilities:
            raise ValueError(f"no PR ability for Sketch opcode {opcode:02X}")
        abilities[ability] += weight
    return {(ability, str(weight), "0") for ability, weight in abilities.items()}


def port(van, mod, tables, log):
    mon = tables.setdefault("monster", P.Table("monster"))
    abilities = P.Table("ability")
    ported = tables.get("ability") or abilities   # with the specials' copies (port_specials runs first)
    arg = tables.setdefault("ability_random_group", P.Table("ability_random_group"))
    rows = defaultdict(list)
    for r in arg:
        rows[int(r["group_id"])].append(int(r["id"]))
    changed, notes = set(), []
    own, unsketchable = {}, []   # monster -> its own new sketch group; monsters the mod made unsketchable
    for kind, col, at, count, strict in TABLES:
        done, skipped = 0, 0
        for e in range(count):
            # can't be sketched (byte 19 bit 5) where vanilla could be: no sketch group, as vanilla's 11 such rows
            # (a mod's Whelk, Vargas, Number 024, the Tentacles, Ultros, Kefka could be sketched, audit 2026-12-18)
            if ("sketch" in port_specials.ROM_BITS and e + 1 in mon.rows and e < 384 and not S.blank_enemy(mod, e)
                    and mod.data[0x0F0000 + 32 * e + 19] & NO_SKETCH and not van.data[0x0F0000 + 32 * e + 19] & NO_SKETCH
                    and mon[e + 1][col] != "0"):
                unsketchable.append(e)
        for e in range(count):
            vs, ms = entries(van, at, e), entries(mod, at, e)
            if vs == ms or e + 1 not in mon.rows:
                continue
            group = int(mon[e + 1][col])
            ids = sorted(rows.get(group, []))
            spells = {M.spell(x) for x in vs if x not in (EE, EF, NONE)}
            special = [i for i in ids if int(arg[i]["ability_id"]) not in spells | {FIGHT}]

            def pr_of(x):
                if x == EE:
                    return FIGHT
                if x == EF:
                    # the monster's special: the one its mod special uses (port_specials: the
                    # PR's own, or a copy where the mod changed a shared one), else the group's row
                    own = port_specials.special_of(van, mod, e)
                    if own is not None:
                        return own
                    return int(arg[special[0]]["ability_id"]) if special else None
                if x == NONE:
                    return None
                return M.spell(x)

            used, slots = set(), []
            for v in vs:
                want = pr_of(v)
                row = next((i for i in ids if i not in used and want is not None and int(arg[i]["ability_id"]) == want), None)
                if row is None:
                    break
                used.add(row)
                slots.append(row)
            if len(slots) != len(vs) or (strict and len(slots) != len(ids)):
                # rows unlike vanilla's (a group the PR shares or made its own way): a group of the mod's entries,
                # the PR's 50/50, so the mod's sketch is drawn and the shared group stays (a mod's Sea Flower, Slurm,
                # the Stooges, Kaiser, Ultima kept vanilla's sketches, audit 2026-12-18)
                want = [pr_of(m) for m in ms]
                if ("sketch" not in port_specials.ROM_BITS or None in want or any(a not in ported.rows for a in want)
                        or S.blank_enemy(mod, e)):   # left alone, as before (profiles.rom_battle_bits)
                    skipped += 1
                    continue
                gid = own_group(arg, {(a, "50") for a in want} if want[0] != want[1] else {(want[0], "100")}, changed)
                own[e + 1] = gid
                continue
            for row, v, m in zip(slots, vs, ms):
                new = pr_of(m)
                if new is None or v == m or str(new) == arg[row]["ability_id"]:
                    continue
                r = dict(arg[row])
                r["ability_id"] = str(new)
                arg.rows[row] = r
                changed.add(row)
            done += 1
        notes.append(f"{kind} {done} monsters" + (f" ({len(own)} given a group of their own: rows unlike vanilla's)" if own else "")
                     + (f" ({skipped} left alone)" if skipped else ""))
        monsters = set()
        for m, gid in own.items():
            mon.rows[m] = dict(mon[m], **{col: str(gid)})
            monsters.add(m)
        for e in unsketchable:
            mon.rows[e + 1] = dict(mon[e + 1], **{col: "0"})
            monsters.add(e + 1)
        if unsketchable:
            notes.append(f"can't be sketched: {unsketchable}")
    log(f"rages/sketches: {', '.join(notes)}; {len(changed)} ability group rows changed")
    return {"ability_random_group": changed, "monster": monsters}


NO_SKETCH = 0x20   # enemy byte 19 bit 5: Sketch fails on it


def own_group(arg, members, changed):
    """A new ability_random_group group of (ability, rate) members; its id."""
    gid = max(int(r["group_id"]) for r in arg) + 1
    rid = max(arg.rows) + 1
    for a, rate in sorted(members):
        arg.rows[rid] = {"id": str(rid), "group_id": str(gid), "ability_id": str(a), "invocation_rate": rate,
                         "condition_group_id": "0"}
        changed.add(rid)
        rid += 1
    return gid
