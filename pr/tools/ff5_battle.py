"""FF V's battle records for the kit's SNES rules (PrKit/Ff5/SnesRulesFf5.cs): snes_battle.json beside a port's data.

The remaster works a blow out from its own tables; the SNES rules (kit CombatRules, combat.json) work it out from the ROM's
records with the ROM's arithmetic (PrKit/Ff5/SnesBlowFf5.cs). This packs the mod's records by the numbers the game asks with:

    abilities   PR ability: an attack record (8 bytes, F5.MAGIC_INFO). The spells, the animals', the lands' and the mixes' own
                attacks, and the remaster's many copies of them (what a weapon casts, a monster's version with another look)
    commands    PR ability of a battle command: its record (8 bytes: byte 2 the command's state, 3 what it does to the blow);
                1 is Fight
    blows       PR abilities that are a monster's plain blow (the ROM's attack 80)
    named       ... that are its own named blow (attack 81)
    weapons     PR content: a weapon's record (12 bytes, F5.ATTACK_INFO); 0: bare hands
    armor       PR content: a piece of armor's record (12 bytes)
    items       PR content: a usable item's record (8 bytes)
    monsters    PR monster: what it cannot evade, its named blow's byte, its multiplier, its creature types
    jobs        PR job: the skills it has by itself (2 bytes of bits: Barehanded, Shirahadori ...)
    skills      PR content of a skill somebody equips: the same bits

All bytes in hex. docs/ff5-battle-rules.md says what they are for.
"""
import json
import os

import ff5snes as F5

COMMAND_RECORDS = (0x1159E0, 0x50, 8)      # the battle commands' records (the battle code's BattleCmdProp)
FIGHT, FIGHT_ABILITY = 5, 1                # the ROM's Fight, and the PR's ability of it; the others' abilities have the ROM's numbers
COMMANDS = range(6, 0x2C)                  # Guard to Mimic
WAITS = {8: 0x4E, 13: 0x4F}                # Focus and Jump strike a while later, as commands of their own
# the remaster's other abilities that strike with a weapon -> the ROM's command: Rapid Fire by a bow, a Fight nobody chose, striking
# back, and what Focus and Jump do when their wait is over
BY_WEAPON = {1089: 23, 1090: FIGHT, 556: FIGHT, 821: WAITS[8], 607: WAITS[13]}
SPECIALS = (0x116AB1, 0x61, 8)             # attacks that aren't spells (SpecialAbilityAttackProp): animals, lands, mixes
SPECIAL_RUNS = ((214, 10, 7), (222, 17, 7), (229, 25, 7), (237, 35, 36), (274, 1, 8), (282, 73, 24))    # (PR ability, SNES, how many)
PHOENIX = {194: 0x6B, 189: 0x70}           # its fire and its new life, which the ports' table of spells has the other way
MONSTER_FIGHT, NAMED_BLOW = 0x80, 0x81
BLOWS = {"blows": "MONSTER1", "named": "MONSTER2"}                    # the remaster's own names of the two (process_prog)
SAME = ("process_prog", "data_a", "data_b", "data_c", "attribute_id", "attribute_group_id", "accuracy_rate")       # a copy of a spell, by its row
KINDS = {"weapon": ("weapons", F5.ATTACK_INFO), "armor": ("armor", F5.ATTACK_INFO), "item": ("items", F5.MAGIC_INFO)}
BARE_HANDS = 1                             # the weapon record of an empty hand
SKILLS = (0x11638C, 33, 2)                 # what an equipped skill gives (PassiveAbilityProp), the ROM's skills 80 and up
FIRST_SKILL = 317                          # ... and the PR's content of skill 80


def _hex(b):
    return bytes(b).hex()


def commands(game):
    at, n, size = COMMAND_RECORDS
    rec = lambda i: _hex(game.data[at + i * size:at + (i + 1) * size])  # noqa: E731
    return {str(FIGHT_ABILITY): rec(FIGHT), **{str(i): rec(WAITS.get(i, i)) for i in COMMANDS}, **{str(k): rec(i) for k, i in BY_WEAPON.items()}}


def specials(game):
    """{PR ability: record} of the attacks that aren't spells"""
    at, _n, size = SPECIALS
    return {pid + k: _hex(game.data[at + (i + k) * size:at + (i + k + 1) * size]) for pid, i, n in SPECIAL_RUNS for k in range(n)}


def skills(game):
    """{PR content: bits} of the skills that give something in a battle"""
    at, n, size = SKILLS
    each = ((FIRST_SKILL + i, game.data[at + i * size:at + (i + 1) * size]) for i in range(n))
    return {str(c): _hex(b) for c, b in each if any(b)}


def likenesses(rows, known):
    """{PR ability: the one of `known` its row reads like}: the remaster's copies of an attack, the vanilla game's rows. It
    keeps some twice, the second with half the strength, for more than one target: what the SNES does by itself"""
    kin, look = {}, lambda r, **other: tuple({**r, **other}[c] for c in SAME)  # noqa: E731
    for pid in sorted(known):
        if pid in rows and rows[pid]["process_prog"] not in ("None", "", *BLOWS.values()):
            kin.setdefault(look(rows[pid]), pid)
    halves = {look(rows[pid], data_b=str(int(rows[pid]["data_b"]) // 2)): pid for pid in kin.values() if int(rows[pid]["data_b"])}
    kin = {**halves, **kin}
    return {pid: kin[look(r)] for pid, r in rows.items() if pid not in known and look(r) in kin}


def copies(van, idm, gd, extra):
    """{PR ability: SNES spell} of the game's own copies of a spell: what a weapon casts on a hit, and when it is used"""
    out, listed, rows = {}, {e["weapon_id"]: e["ability_id"] for e in extra["add_ability_weapon"]}, gd.table("weapon").rows
    for it in van.items():
        row = idm.item(it.id)
        if it.kind != "weapon" or not row or row[0] != "weapon" or row[1] not in rows:
            continue
        f, use = F5.weapon_fields(it.props), int(rows[row[1]]["trigger_ability_id"])
        if row[1] in listed and f.get("chance") and f.get("spell") is not None:
            out.setdefault(listed[row[1]], f["spell"])
        if use and f["use"] != F5.NO_USE:
            out.setdefault(use, f["use"] & ~F5.BREAKS)
    return out


def package(mod, van, idm, gd, extra, made=None, contents=None, special=()):
    """snes_battle.json. made: {PR ability: the PR spell it is a copy of}, the port's own; contents: {SNES item: PR content} where
    the port gave an item a row of its own; special: the PR abilities that are a monster's named blow"""
    raw = {s.id: _hex(r) for s, r in zip(mod.spells(), mod.records("attack_prop", 8))}
    abilities = {**specials(mod), **{pid: raw[s] for pid, s in PHOENIX.items()}}
    for s in raw:
        pid = idm.spell(s)
        if pid is not None:
            abilities.setdefault(pid, raw[s])
    for pid, s in copies(van, idm, gd, extra).items():
        abilities.setdefault(pid, raw[s])
    rows = gd.table("ability").rows
    for pid, like in {**(made or {}), **likenesses(rows, set(abilities))}.items():
        if like in abilities:
            abilities.setdefault(pid, abilities[like])
    blows = {k: {pid for pid, r in rows.items() if r["process_prog"] == prog} for k, prog in BLOWS.items()}
    content = lambda i: (contents or {}).get(i) or idm.item_content(i)  # noqa: E731
    out = {"weapons": {}, "armor": {}, "items": {}}
    for it in mod.items():
        c = content(it.id) if it.id != BARE_HANDS else 0
        if it.kind and c is not None and (c or it.id == BARE_HANDS):
            table, fields = KINDS[it.kind]
            out[table][str(c)] = _hex(it.props[k] for k in fields)
    monsters = {}
    for m in mod.monsters():
        pid = idm.monster(m.id)
        if pid is not None:
            monsters.setdefault(str(pid), [m.props["cant_evade"], m.special[0], m.props["attack_mult"], m.props["creature_type"]])
    return {"_doc": "tools/ff5_battle.py: the mod's battle records, for the SNES rules", "commands": commands(mod),
            "abilities": {str(k): v for k, v in sorted(abilities.items())}, "monster fight": raw[MONSTER_FIGHT], "named blow": raw[NAMED_BLOW],
            "blows": sorted(blows["blows"]), "named": sorted(blows["named"] | set(special)), **out, "monsters": monsters,
            "jobs": {str(idm.job(j["id"])): _hex(j["passives"]) for j in mod.jobs() if any(j["passives"])}, "skills": skills(mod)}


def write(folder, doc):
    with open(os.path.join(folder, "snes_battle.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, separators=(",", ":"))
