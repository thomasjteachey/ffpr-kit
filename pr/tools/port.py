"""Shared porter: turn a modded FF6 SNES ROM (US v1.0 layout) into a Magicite mod
for the Pixel Remaster.

Diffs the mod's ROM against vanilla, converts every changed record to the PR's
tables/text/scripts and writes pr/mods/<ModName>/. Per-mod settings (ROM path,
text source, extras) live in tools/profiles.py.

  .venv/Scripts/python tools/port.py <profile>      # a mod's profile
  .venv/Scripts/python tools/port.py <mod>          # latest seed
  .venv/Scripts/python tools/port.py --rom X.sfc --name MyMod
"""
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(__file__))
import ff6snes as S  # noqa: E402
import idmap as M  # noqa: E402
import port_misses  # noqa: E402
import port_spells as PS  # noqa: E402
import prdata as P  # noqa: E402
import profiles  # noqa: E402
import seed_rules  # noqa: E402

PROJECT = os.path.normpath(os.path.join(P.ROOT, ".."))
VANILLA_ROM = P.VANILLA_ROM
OUT = None      # set by main() from the profile
PROFILE = None
MASTER_PATH = "Assets/GameAssets/Serial/Data/Master"

GROWTH_HP, GROWTH_MP = 0x26F4A0, 0x26F502  # 98 bytes each, levels 2..99

report = []


def log(msg):
    report.append(msg)
    print(msg)


def setv(row, col, value, changed):
    value = str(value)
    if row[col] != value:
        row[col] = value
        changed.add(int(row["id"]))


# --- equip permissions -----------------------------------------------------
class JobGroups:
    """Find or create job_group rows for a set of PR jobs."""

    def __init__(self):
        self.t = P.Table("job_group")
        self.by_set = {}
        for i, r in self.t.rows.items():
            self.by_set.setdefault(self.jobs(i), i)
        self.new = set()

    def jobs(self, gid):
        r = self.t[gid]
        return frozenset(j for j in range(1, 23) if r[f"job{j}_accept"] == "1")

    def for_snes_mask(self, mask, keep_extra=frozenset()):
        js = {b + 1 for b in range(14) if mask >> b & 1}
        if js:
            js |= {15, 16, 17, 18}          # Banon, Leo, Ghost, Soldier (PR convention)
        if 1 in js:
            js.add(19)                      # Terra's opening job
        js |= set(keep_extra)
        js = frozenset(js)
        if js not in self.by_set:
            gid = max(self.t.rows) + 1
            row = {"id": str(gid)}
            for j in range(1, 23):
                row[f"job{j}_accept"] = "1" if j in js else "0"
            self.t.rows[gid] = row
            self.by_set[js] = gid
            self.new.add(gid)
        return self.by_set[js]


# SNES battle command id -> PR command id (matched by name; Morph uses the id Terra's PR row uses)
SNES_CMD = {0: 1, 1: 3, 2: 7, 3: 9, 4: 9, 5: 10, 6: 11, 7: 12, 8: 13, 9: 14, 10: 15, 11: 16, 12: 17, 13: 18,
            14: 19, 15: 20, 16: 23, 17: 24, 18: 25, 19: 22, 20: 5, 21: 2, 22: 30, 23: 31, 24: 21, 26: 27,
            27: 28, 28: 29, 29: 26}


def port_starting_gear(cv, cb, row, changed, armor):
    """The slots of a character's starting equipment the mod changed. `armor`: the armor rows as ported."""
    # SNES order rhand, lhand, head, body, relic, relic; the PR's content_id1-6 is rhand, lhand,
    # body, head, relic, relic, and an empty slot is its own "empty" item (93 hands, 198 body,
    # 199 head, 200 relics), not 0
    for k, (iv, ib) in enumerate(zip(cv.equip, cb.equip)):
        if iv != ib:
            # (something the slot doesn't take: nothing. The SNES wears whatever byte is there, so mods have guests with
            # a Potion in a hand, or a randomizer's with a sword for a hat; the remaster leaves such a character
            # without the slot, and its own lookups throw)
            slot, (table, i) = PR_EQUIP_SLOT[k], M.item(ib) or ("", 0)
            part = "1" if table == "weapon" else armor.rows[i]["parts_group_id"] if table == "armor" else None
            fits = part in PR_SLOT_PARTS[slot]
            if ib != 0xff and not fits:
                log(f"  character {cb.id} starts with item {ib} in slot {slot}, which doesn't take it: left empty")
            setv(row, f"content_id{slot}", M.item_content(ib) if fits else PR_EMPTY_SLOT[slot], changed)


def pr_commands(snes, vanilla_pr, unknown):
    """SNES command list -> PR command_id1..6, keeping the PR's shape: Attack, the
    hidden Magitek slot (if the character had it), specials, Magic (if the PR gave
    it up front), Items."""
    out = [1] if 0 in snes else []
    if 26 in vanilla_pr and 29 not in snes:   # MagiTek dealt as a command (the seed flag -com): that slot only
        out.append(26)
    for c in snes:
        if c in (0, 1, 2, 0xFF):
            continue
        if c in SNES_CMD:
            out.append(SNES_CMD[c])
        else:
            unknown[c] += 1
    if 7 in vanilla_pr and 2 in snes:
        out.append(7)
    if 1 in snes:
        out.append(3)
    return (out + [0] * 6)[:6]


def natural_commands(mod, tables, naturals):
    """Magic in the command list of whoever learns it by level. The SNES gives everybody the command and hides it from
    who knows no spell; the remaster's rows have it for Terra and Celes only, and anyone else gets it with an esper. So a
    character a mod teaches natural magic had spells and nothing to cast them with. -> the changed rows."""
    cs, commands, changed = tables["character_status"], {c.id: c.commands for c in S.characters(mod)}, set()
    for who in sorted(naturals):
        row = cs.rows.get(M.character(who))
        if row is None or 2 not in commands.get(who, ()):
            continue
        cmds = [int(row[f"command_id{k}"]) for k in range(1, 7)]
        used = [c for c in cmds if c]
        if 7 in used or len(used) == 6:
            continue
        used.insert(used.index(3) if 3 in used else len(used), 7)       # before Items
        for k, cid in enumerate((used + [0] * 6)[:6], 1):
            setv(row, f"command_id{k}", cid, changed)
        log(f"  character {who} learns magic by level: Magic in the command list {used}")
    return changed


# The guests of the ROM's list the remaster has as well: two Ghosts, ten Moogles, Wedge and Biggs
GUESTS = (*range(16, 28), 32, 33)


def guest_changed(was, now):
    """Whether a mod changed a guest's numbers or gear (a new name or command is no reason to write the rest)."""
    return any(getattr(was, k) != getattr(now, k) for k in
               ("hp", "mp", "vigor", "speed", "stamina", "magic", "attack", "defense", "mdef", "evade", "mblock", "equip"))


def port_characters(van, mod, tables, messages=None):
    cs, armor = tables["character_status"], tables.get("armor") or P.Table("armor")
    changed = set()
    hp_v, mp_v = van.b(GROWTH_HP, 98), van.b(GROWTH_MP, 98)
    hp_b, mp_b = mod.b(GROWTH_HP, 98), mod.b(GROWTH_MP, 98)
    # A seed may start every character at one level (C0/9FC6, the immediate of its level init) with no
    # variation (it zeroes the level factors); the PR's start them at 1-3
    seed = seed_rules.now()
    start_level = seed.first_level or (mod.data[0x9FC6] if seed.start_level and 1 <= mod.data[0x9FC6] <= 99 else None)
    exp_at = {int(r["lv"]): int(r["total_exp"]) for r in P.Table("exp_table") if r["group_id"] == "1"}
    # The guests too, where the mod changed them (vanilla's rows hold the SNES's values, but for the second Ghost's): the
    # Ghosts and Moogles, the opening's two soldiers. Their commands: below
    for cv, cb in zip(S.characters(van), S.characters(mod)):
        if cb.id >= 16 and (cb.id not in GUESTS or not guest_changed(cv, cb)):
            continue
        row = cs[M.character(cb.id)]
        if start_level and cb.id < 14 and int(row["lv"]) != start_level:
            setv(row, "lv", start_level, changed)
            setv(row, "exp", exp_at.get(start_level, 0), changed)
        lv = int(row["lv"])
        setv(row, "strength", cb.vigor, changed)
        setv(row, "agility", cb.speed, changed)
        setv(row, "vitality", cb.stamina, changed)
        setv(row, "magic", cb.magic, changed)
        setv(row, "attack", cb.attack, changed)
        setv(row, "defense", cb.defense, changed)
        setv(row, "ability_defense", cb.mdef, changed)
        setv(row, "evasion_rate", cb.evade, changed)
        setv(row, "magic_evasion_rate", cb.mblock, changed)
        setv(row, "hp", cb.hp + sum(hp_b[:lv - 1]), changed)
        setv(row, "mp", cb.mp + sum(mp_b[:lv - 1]), changed)
        port_starting_gear(cv, cb, row, changed, armor)
        if cb.id >= 16:
            continue   # their commands: below
        if cv.commands != cb.commands:
            unknown = Counter()
            vpr = [int(row[f"command_id{k}"]) for k in range(1, 7)]
            for k, cid in enumerate(pr_commands(cb.commands, vpr, unknown), 1):
                setv(row, f"command_id{k}", cid, changed)
            for c in unknown:
                log(f"  {cb.name}: command {c} has no PR equivalent (dropped)")
            port_misses.REC.add_unknown("commands", {f"character {cb.id} command {c:#x}": n for c, n in unknown.items()})
        if messages is not None and cb.name and cb.name.lower() != cv.name.lower():
            messages[f"MSG_CHAR_NAME_{cb.id + 1:02d}"] = cb.name
    for cv, cb in zip(S.characters(van), S.characters(mod)):
        row = cs.rows.get(M.character(cb.id))
        if row is None or cb.id not in GUESTS or cv.commands == cb.commands:
            continue
        unknown = Counter()
        vpr = [int(row[f"command_id{k}"]) for k in range(1, 7)]
        for k, cid in enumerate(pr_commands(cb.commands, vpr, unknown), 1):
            setv(row, f"command_id{k}", cid, changed)
        for c in unknown:
            log(f"  guest {cb.id}: command {c} has no PR equivalent (dropped)")
        port_misses.REC.add_unknown("commands", {f"guest {cb.id} command {c:#x}": n for c, n in unknown.items()})
    log(f"characters: {len(changed)} changed")

    g = tables["growth_curve"]
    gch = set()
    if hp_v == hp_b and mp_v == mp_b:
        log("growth curve: unchanged by the mod")
        return {"character_status": changed, "growth_curve": gch}
    for r in g:
        lv = int(r["lv"])
        if 2 <= lv <= 99:
            setv(r, "hp_value1", hp_b[lv - 2], gch)
            setv(r, "mp_value1", mp_b[lv - 2], gch)
    log(f"growth curve: {len(gch)} levels changed (HP {sum(a != b for a, b in zip(hp_v, hp_b))}, "
        f"MP {sum(a != b for a, b in zip(mp_v, mp_b))} differ from SNES vanilla)")
    return {"character_status": changed, "growth_curve": gch}


def port_sell(tables):
    """A seed's sell fraction for every item, weapon and armor (port_items sets the changed ones)."""
    d = seed_rules.now().sell_divisor
    if d == 2:
        return {}
    changed = {}
    for name in ("item", "weapon", "armor"):
        t = tables.setdefault(name, P.Table(name))
        ch = changed.setdefault(name, set())
        for row in t:
            if int(row["buy"]) > 0:
                setv(row, "sell", int(row["buy"]) // d if d else 0, ch)
    log(f"sell prices: buy / {d or 'none'} ({sum(len(v) for v in changed.values())} rows)")
    return changed


def is_dice(item):
    """A dice weapon (special effect 9): its hit-rate byte holds the number of dice."""
    return item.type == "weapon" and item.raw[27] >> 4 == 9


def port_items(van, mod, tables, jobs):
    changed = {"weapon": set(), "armor": set(), "item": set()}
    skipped, inert = [], []
    for iv, ib in zip(S.items(van), S.items(mod)):
        m = M.item(ib.id)
        if not m:
            continue
        table, pid = m
        row = tables[table][pid]
        ch = changed[table]
        # The PR baseline gives every weapon 100 accuracy, while the SNES weapons use
        # their 0..255 hit-rate byte (normally 120..255). This is baseline parity, not
        # only a mod delta, so copy it even when a mod left the rest of a weapon unchanged.
        # Without it, physical attacks miss far more often than they do in the SNES mod.
        # Not for dice (special effect 9, Dice and Fixed Dice): their byte is the number of
        # dice (vanilla and a mod's c2.asm DiceHelp: "hitrate (contains # of dice)"), 2 and 3, so
        # they keep the PR's own accuracy.
        if table == "weapon" and not is_dice(ib):
            setv(row, "accuracy_rate", ib.hit_or_mdef, ch)
        if iv.raw == ib.raw:
            continue
        if iv.type != ib.type:
            if table == "armor" and ib.type == "item" and not ib.raw[0] & (ITEM_BATTLE | ITEM_MENU):
                # a relic the mod made a plain, unusable item (a mod's Gum Pod, 189: the 1-GP "stop
                # stealing from animals" junk non-humans hold; the PR row was still the Angel Ring,
                # auto-Regen, Discord 2026-11-27): nobody equips it, no effect or stat, the mod's price
                setv(row, "equip_job_group_id", jobs.for_snes_mask(0), ch)
                for col in ("wear_function_group_id", "wear_condition_group_id", "trigger_ability_id",
                            "resistance_attribute", "resistance_condition", "resistance_species",
                            "defense", "ability_defense", "evasion_rate", "ability_evasion_rate", "strength",
                            "vitality", "agility", "intelligence", "spirit", "magic", "max_hp_up", "max_mp_up"):
                    setv(row, col, 0, ch)
                setv(row, "buy", ib.price if ib.price > 2 else 0, ch)
                setv(row, "sell", max(1, ib.price // 2) if ib.price else 0, ch)
                inert.append(f"{ib.id} {iv.name}->{ib.name}")
                continue
            skipped.append(f"{ib.id} {iv.name}->{ib.name} type {iv.type}->{ib.type}")
            continue
        price = ib.price if ib.price > 2 else 0
        setv(row, "buy", price, ch)
        divisor = seed_rules.now().sell_divisor
        setv(row, "sell", price // divisor if divisor else 0, ch)
        if table == "item":
            continue
        if table == "weapon":
            setv(row, "attack", ib.power, ch)
        else:
            setv(row, "defense", ib.power, ch)
            setv(row, "ability_defense", ib.hit_or_mdef, ch)
            setv(row, "ability_evasion_rate", ib.mblock, ch)
        setv(row, "evasion_rate", ib.evade, ch)
        setv(row, "strength", ib.vigor, ch)
        setv(row, "agility", ib.speed, ch)
        setv(row, "vitality", ib.stamina, ch)
        setv(row, "magic", ib.magic, ch)
        if iv.equip_chars != ib.equip_chars:
            setv(row, "equip_job_group_id", jobs.for_snes_mask(ib.equip_chars), ch)
    for t, ch in changed.items():
        log(f"{t}: {len(ch)} changed")
    for s in skipped:
        log(f"  skipped (type changed): {s}")
    for s in inert:
        log(f"  relic made an unusable item (inert: no one equips it): {s}")
    return changed


# SNES consumable bytes (vanilla's own items): byte 0 bit 5 = usable in battle, bit 6 = in the menu (Megalixir,
# Smoke Bomb, Super Ball are battle only, and their PR rows have no menu function); byte 19 0x08 heals HP, 0x10 MP,
# 0x80 heals power/16 of the max (X-Potion, Elixir), 0x20 lifts the statuses in bytes 21-24 (without it the item
# adds them); byte 20 is the power
ITEM_BATTLE, ITEM_MENU = 0x20, 0x40
ITEM_HP, ITEM_MP, ITEM_LIFT, ITEM_FRACTION = 0x08, 0x10, 0x20, 0x80
STAND_IN_MAX = 1000   # the max a fractional heal's stand-in amount is taken from (port_item_cures)
ITEM_KEEP = ("id", "sort_id", "buy", "sell", "sales_not_possible")   # what a rebuilt consumable row keeps of its own


def fixed_heal(it):
    """(heals HP, heals MP) for a consumable that heals a fixed amount (its power), maybe adding statuses; else None."""
    f = it.raw[19]
    if it.type != "item" or not f & (ITEM_HP | ITEM_MP) or f & (ITEM_FRACTION | ITEM_LIFT):
        return None
    return bool(f & ITEM_HP), bool(f & ITEM_MP)


def item_status_bits(it):
    """A consumable's SNES status bits 0-31 (bytes 21-24 = status bytes 1-4, numbered as port_spells' STATUS_TO_COND)."""
    v = int.from_bytes(it.raw[21:25], "little")
    return [b for b in range(32) if v >> b & 1]


def item_function_group(sp, funcs):
    """The vanilla function group with exactly these functions (Tonic's 1, Ether's 3), else a new one."""
    want = [list(f) for f in funcs] + [[0, 0, 0, 0]] * (3 - len(funcs))
    for gid, r in P.Table("function_group").rows.items():
        have = [[int(r[f"function{k}_{c}"]) for c in ("id", "value1", "value2", "value3")] for k in (1, 2, 3)]
        if have == want and sp.fg.rows.get(gid) == r:
            return gid
    return sp.function_group([list(f) for f in funcs])


def port_item_cures(rom, tables, sp, slots):
    """Port selected SNES consumables that lift statuses with the remaster's native multi-condition cure. One that also
    heals (byte 19: HP, MP, maybe a fraction of the max) heals first, as the remaster never heals after a cure in
    battle. A row can only hold a fixed amount: a fraction gets that fraction of STAND_IN_MAX as a stand-in, and the
    mod's plugin sets the real one (as for the plain fractional heals)."""
    changed = set()
    if not slots:
        return changed
    # Dance and Rage do not use ordinary spell status rows.
    special = {16: 51, 24: 97}
    items = S.items(rom)
    for slot in slots:
        item = items[slot]
        mapping = M.item(slot)
        bits = item_status_bits(item)
        does = item.raw[19]
        heals = [2] * bool(does & ITEM_HP) + [3] * bool(does & ITEM_MP)
        if (not mapping or mapping[0] != "item" or not bits or item.raw[27] or not does & ITEM_LIFT or
                does & ~(ITEM_LIFT | ITEM_HP | ITEM_MP | ITEM_FRACTION) or (does & ITEM_FRACTION and not heals)):
            raise ValueError(f"{item.name} (${slot:02X}) is not a mapped item that lifts statuses")
        conditions = []
        for bit in bits:
            condition = special.get(bit, PS.STATUS_TO_COND.get(bit))
            if condition is None:
                raise ValueError(f"{item.name} (${slot:02X}) has unmapped cure status bit {bit}")
            conditions.append(condition)
            if condition in PS.COND_TWIN:
                conditions.append(PS.COND_TWIN[condition])
        group = item_function_group(sp, [(1, 1, what, 0) for what in heals] +
                                    [(12, sp.new_condition_group(conditions), 0, 0)])
        row = tables["item"][mapping[1]]
        if heals:
            setv(row, "standard_value", max(1, STAND_IN_MAX * item.power // 16) if does & ITEM_FRACTION else item.power, changed)
        for kind, flag in (("battle", ITEM_BATTLE), ("menu", ITEM_MENU)):
            setv(row, f"{kind}_function_group_id", group if item.raw[0] & flag else 0, changed)
        healed = " and ".join({2: "HP", 3: "MP"}[what] for what in heals)
        amount = f"{item.power}/16 of max {healed}" if does & ITEM_FRACTION else f"{item.power} {healed}"
        log(f"item {mapping[1]} ({item.name}): {f'heals {amount}, ' if heals else ''}cures conditions {conditions}")
    return changed


def port_item_effects(van, mod, tables, sp):
    """What a mod's fixed-amount heals do. port_items copies only a consumable's price, and the PR heals by the row's
    standard_value through its recovery function (1, 1, 2 = HP / 3 = MP, 0), so a mod's Dried Meat healed vanilla's 150,
    not a mod's 100 (the user, 2026-11-25). For each mod consumable that heals a fixed amount (fixed_heal) and differs
    from the slot's baseline item:
      * the same item but for its power: the mod's power, where the row's standard_value is the baseline's power
        (a mod's Dried Meat 150 -> 100);
      * another item: the row rebuilt from the vanilla consumable that works the same way (byte 19 equal, else the
        same heal, then the closest power), with the mod's power, its battle / menu use (byte 0) and the statuses it
        adds in battle (port_spells' map; none in the menu, where they wouldn't last). A mod's Red Bull on Echo
        Screen's row cured Mute instead of 200 HP + Float, Slim Jim on Smoke Bomb's ran from the battle instead of
        100 HP + Regen + Haste.
    Fractional heals (the mod's heal rules), revives and status cures are left to their own rules."""
    vitems = S.items(S.Rom(P.VANILLA_ROM))
    vrows = P.Table("item")
    templates = [v for v in vitems if fixed_heal(v) and (M.default_item(v.id) or ("",))[0] == "item"]
    ch = set()
    for iv, ib in zip(S.items(van), S.items(mod)):
        heal, m = fixed_heal(ib), M.item(ib.id)
        if not heal or not m or m[0] != "item" or iv.raw == ib.raw:
            continue
        row = tables["item"][m[1]]
        use = ITEM_BATTLE | ITEM_MENU
        if iv.raw[0] & use == ib.raw[0] & use and iv.raw[19] == ib.raw[19] and iv.raw[21:25] == ib.raw[21:25]:
            if iv.power == ib.power:
                continue
            if row["standard_value"] != str(iv.power):
                log(f"item {m[1]} ({ib.name}): power {iv.power} -> {ib.power} not ported (the row heals "
                    f"{row['standard_value']}, not its power)")
                continue
            setv(row, "standard_value", ib.power, ch)
            log(f"item {m[1]} ({ib.name}): heals {ib.power} (was {iv.power})")
            continue
        t = min(templates, key=lambda v: (v.raw[19] != ib.raw[19], fixed_heal(v) != heal, abs(v.power - ib.power), v.id))
        trow = vrows[M.default_item(t.id)[1]]
        new = {c: row[c] if c in ITEM_KEEP else trow[c] for c in row}
        new["standard_value"] = str(ib.power)
        funcs = [(1, 1, 2, 0)] * heal[0] + [(1, 1, 3, 0)] * heal[1]
        conds = [PS.STATUS_TO_COND[b] for b in item_status_bits(ib) if b in PS.STATUS_TO_COND]
        battle = funcs + ([(9, conds[0], 0, 0)] if len(conds) == 1 else
                          [(10, sp.new_condition_group(conds), 0, 0)] if conds else [])
        for kind, flag, fs in (("battle", ITEM_BATTLE, battle), ("menu", ITEM_MENU, funcs)):
            new[f"{kind}_function_group_id"] = str(item_function_group(sp, fs[:3])) if ib.raw[0] & flag else "0"
            if not ib.raw[0] & flag:
                new[f"{kind}_renge_id"] = "0"
        for c, v in new.items():
            setv(row, c, v, ch)
        where = " + ".join(k for k, f in (("battle", ITEM_BATTLE), ("menu", ITEM_MENU)) if ib.raw[0] & f) or "nowhere"
        log(f"item {m[1]} ({ib.name}): heals {ib.power} {'HP' if heal[0] else 'MP'}"
            f"{' + conditions ' + str(conds) if conds else ''} in {where} (was {iv.name.strip()}'s row; "
            f"look of {t.name.strip()})")
    return {"item": ch} if ch else {}


ITEM_TARGETS = 0x0E   # a consumable record's targeting byte, as a spell's byte 0


class _Targets:
    def __init__(self, targets):
        self.targets = targets


def port_item_targets(van, mod, tables, sp):
    """Who a mod's consumable can be used on, from its targeting byte (byte 14) where the mod changed it. The rows
    kept the PR's own range: a mod that makes every consumable but Dried Meat one-side-only ($03, the readme:
    items "hard-coded not to work on enemies") still let a Potion or Phoenix Down aim at a monster
    (range 7, as vanilla's $01). The byte goes through the spells' learned byte -> range table (vanilla's Antdot,
    Remedy and Regen are $03: one ally); the menu range follows the battle one where the row is usable there."""
    ch = set()
    for iv, ib in zip(S.items(van), S.items(mod)):
        if (ib.id < 0xE8 or ib.type != "item" or iv.raw[ITEM_TARGETS] == ib.raw[ITEM_TARGETS]
                or not (ib.raw[0] & (ITEM_BATTLE | ITEM_MENU))):   # unusable (a mod's Scrap): its row stays
            continue
        m = M.item(ib.id)
        if not m or m[0] != "item" or m[1] not in tables["item"].rows:
            continue
        row, t = tables["item"][m[1]], _Targets(ib.raw[ITEM_TARGETS])
        was = (row["renge_id"], row["battle_renge_id"], row["menu_renge_id"])
        for col in ("renge_id", "battle_renge_id"):
            if row[col] != "0":
                setv(row, col, sp.range_for(col, t, row[col]), ch)
        if row["menu_renge_id"] != "0" and row["battle_renge_id"] != "0":
            setv(row, "menu_renge_id", row["battle_renge_id"], ch)
        now = (row["renge_id"], row["battle_renge_id"], row["menu_renge_id"])
        if now != was:
            log(f"item {m[1]} ({ib.name.strip()}): targets ${iv.raw[ITEM_TARGETS]:02X} -> ${ib.raw[ITEM_TARGETS]:02X}, "
                f"ranges {'/'.join(was)} -> {'/'.join(now)}")
    return {"item": ch} if ch else {}


def port_item_use(van, mod, tables):
    """Where a mod's consumable can be used, from byte 0 (bit 5 battle, bit 6 menu) where the mod took a use away.
    port_item_effects sets it only on the fixed heals it rebuilds, so the rest kept the PR row's functions: a mod
    that makes X-Potion, X-Ether and Elixir battle only and Scrap (a Sleeping Bag's slot) usable nowhere still
    let them heal from the menu (Scrap restored the whole party in the field). The row loses that side's
    function group and range, as vanilla's battle-only Megalixir has none (its renge_id is the side left). A use the
    mod adds is only logged: it needs a function the row lacks."""
    ch = set()
    for iv, ib in zip(S.items(van), S.items(mod)):
        if ib.id < 0xE8 or ib.type != "item":
            continue
        m = M.item(ib.id)
        if not m or m[0] != "item" or m[1] not in tables["item"].rows:
            continue
        row = tables["item"][m[1]]
        for kind, flag in (("battle", ITEM_BATTLE), ("menu", ITEM_MENU)):
            if ib.raw[0] & flag or row[f"{kind}_function_group_id"] == "0":
                if ib.raw[0] & flag and not iv.raw[0] & flag and row[f"{kind}_function_group_id"] == "0":
                    log(f"item {m[1]} ({ib.name.strip()}): usable in {kind} in the mod, not ported (the row has "
                        f"no {kind} function)")
                continue
            setv(row, f"{kind}_function_group_id", 0, ch)
            setv(row, f"{kind}_renge_id", 0, ch)
            other = "menu" if kind == "battle" else "battle"   # renge_id is the side left (Megalixir's, a Tent's)
            setv(row, "renge_id", row[f"{other}_renge_id"] if row[f"{other}_function_group_id"] != "0" else 0, ch)
            log(f"item {m[1]} ({ib.name.strip()}): not usable in {kind} (byte 0 ${ib.raw[0]:02X})")
    return {"item": ch} if ch else {}

def drop_fields(items):
    rs, cs, rd, cd = items

    def ci(x):
        return 0 if x == 0xff else M.item_content(x)
    if cd != 0xff:
        drop = (100, ci(cd), ci(rd) if rd != 0xff else ci(cd))
    elif rd != 0xff:
        drop = (12, ci(rd), ci(rd))
    else:
        drop = (0, 0, 0)
    return drop, (ci(cs), ci(rs))


def set_drop_slots(row, items, ch):
    """A mod's drop slots (SNES item ids, 0xFF empty; profile.monster_drop_slots) onto the PR's
    drop_content_id1..8: the PR picks a slot by the game-wide odds MONSTER_DROP_RATE_1..8 (the
    profile's game_constants). Not checked yet: what the PR does when the slot it picks is empty."""
    ids = [0 if x == 0xFF else M.item_content(x) for x in items][:8]
    ids += [0] * (8 - len(ids))
    setv(row, "drop_rate", 100 if any(ids) else 0, ch)
    for k, cid in enumerate(ids, 1):
        setv(row, f"drop_content_id{k}", cid, ch)
        setv(row, f"drop_content_id{k}_value", 1 if cid else 0, ch)


PR_EQUIP_SLOT = (1, 2, 4, 3, 5, 6)             # SNES equip index -> character_status content_idN
PR_EMPTY_SLOT = {1: 93, 2: 93, 3: 198, 4: 199, 5: 200, 6: 200}
PR_SLOT_PARTS = {1: ("1", "2"), 2: ("1", "2"), 3: ("3",), 4: ("4",), 5: ("5",), 6: ("5",)}  # parts_group_id: 1 weapon, 2 shield

UNDEAD_FLAG = 2   # MonsterFragType.Undead (monster_flag_group's monster_flag_id)
LIBRA_FLAG, LIBRA_HIDE_HP_FLAG = 1, 14   # MonsterFragType.ResistLibra (Scan fails), ResistLibraHideHp (no HP line)
HUMAN_SPECIES = 2   # monster.species bit: human (SNES byte 18 bit 4), as vanilla's rows have it


def flag_group_with(groups, gid, flag, on, new_rows):
    """The monster flag group with group gid's flags plus (on) or minus `flag`: an existing group
    with exactly those flags (0: none), else a new one (its rows added to `groups`, their ids to
    `new_rows`). The vanilla groups pair up for the undead flag: 2 <-> none, 8 <-> 4."""
    sets = {}
    for r in groups:
        sets.setdefault(int(r["group_id"]), set()).add(int(r["monster_flag_id"]))
    have = sets.get(gid, set())
    want = have | {flag} if on else have - {flag}
    if want == have:
        return gid
    if not want:
        return 0
    for g, s in sorted(sets.items()):
        if s == want:
            return g
    g, rid = max(sets) + 1, max(groups.rows) + 1
    for f in sorted(want):
        groups.rows[rid] = dict(zip(groups.columns, (str(rid), str(g), str(f))))
        new_rows.add(rid)
        rid += 1
    return g


def port_enemies(van, mod, tables):
    """The monster table's changes, and the monster_flag_group rows made for them."""
    import port_specials   # its ROM_BITS: profiles.rom_battle_bits
    mo = tables["monster"]
    groups = tables.setdefault("monster_flag_group", P.Table("monster_flag_group"))
    ch, new_groups = set(), set()
    blanks, kept_hp = [], []
    drop_slots = getattr(PROFILE, "monster_drop_slots", None)   # a mod with more drop slots (e.g. 4)
    for ev, eb in zip(S.enemies(van), S.enemies(mod)):
        if drop_slots and not S.blank_enemy(mod, ev.id):
            set_drop_slots(mo[ev.id + 1], drop_slots(ev.id), ch)
        if ev.raw == eb.raw and ev.items == eb.items:
            continue
        if S.blank_enemy(mod, ev.id) and not S.blank_enemy(van, ev.id):
            blanks.append(ev.id)          # the PR's battles still fight the vanilla monster there
            continue
        row = mo[ev.id + 1]
        # a 0/1 HP placeholder (a mod's protected parts and event monsters: the Whelk's and the
        # Chesticle's shells, the Guardian...): the PR's fights for them end or misbehave when it
        # dies (the Whelk's shell ends the battle: FinalAttackAct 735), so it keeps its HP; one the
        # plugin runs on its own SNES script gets the mod's HP back (port_ai.own_low_hp)
        hp = eb.hp
        if hp <= 1 < ev.hp:
            hp = ev.hp
            kept_hp.append(ev.id)
        for col, val in (("hp", hp), ("mp", eb.mp), ("exp", eb.exp), ("gill", eb.gold), ("lv", eb.level),
                         ("agility", eb.speed), ("attack", eb.vigor), ("ability_attack", eb.magic),
                         ("defense", eb.defense), ("ability_defense", eb.mdef), ("evasion_rate", eb.evade),
                         ("magic_evasion_rate", eb.mblock), ("accuracy_rate", eb.accuracy)):
            setv(row, col, val, ch)
        # undead (SNES byte 18 bit 7; the seed flag -bnu clears it on bosses): the PR's species bit 0 (the
        # species list killer weapons read) and the Undead flag in the monster's flag group, which is
        # what a battle reads (EnemyCharacterParameter's constructor sets CharacterParameterBase.undead
        # from the flags: tools/decomp/undead). With species alone, -bnu's bosses stayed undead in
        # battle: the Assassin's Dagger healed the second Behemoth King to full on every hit (the
        # user's seed gaadl68ix7j4, 2026-11-12), and revive items still killed the Phantom Train
        # with profiles.rom_battle_bits, against the PR's row, not vanilla's byte: the PR's one undead the SNES has
        # that it doesn't (L.10 Magic, a mod's Lv.1 Mage: species 2, flags {4}) takes the mod's (audit 2026-12-18)
        pr_undead = bool(int(row["species"]) & 1)
        if (ev.raw[18] ^ eb.raw[18]) & 0x80 or "kind" in port_specials.ROM_BITS and bool(eb.raw[18] & 0x80) != pr_undead:
            undead = bool(eb.raw[18] & 0x80)
            sp = int(row["species"])
            setv(row, "species", sp | 1 if undead else sp & ~1, ch)
            gid = flag_group_with(groups, int(row["monster_flag_group_id"]), UNDEAD_FLAG, undead, new_groups)
            setv(row, "monster_flag_group_id", gid, ch)
        # human (byte 18 bit 4): species bit 1, which the man-killers' effective_species 2 reads (Butterfly, Man Eater,
        # Morning Star, Kusarigama x2). A mod made Lich, Banshee, Wight, Dullahan, Ziegfried... human and Bonelord, Fiend,
        # Yeti, Heresy... not (audit 2026-12-18)
        if (ev.raw[18] ^ eb.raw[18]) & 0x10 and "kind" in port_specials.ROM_BITS:
            sp = int(row["species"])
            setv(row, "species", sp | HUMAN_SPECIES if eb.raw[18] & 0x10 else sp & ~HUMAN_SPECIES, ch)
        if ev.items != eb.items:
            (rate, d1, d2), (s1, s2) = drop_fields(eb.items)
            if not drop_slots:
                setv(row, "drop_rate", rate, ch)
                setv(row, "drop_content_id1", d1, ch)
                setv(row, "drop_content_id1_value", 1 if d1 else 0, ch)
                setv(row, "drop_content_id2", d2, ch)
                setv(row, "drop_content_id2_value", 1 if d2 else 0, ch)
            setv(row, "steal_content_id1", s1, ch)
            setv(row, "steal_content_id2", s2, ch)
    if getattr(PROFILE, "scan_status", False):
        scan_status(van, mod, mo, groups, ch, new_groups)
    log(f"monster: {len(ch)} changed; {len(blanks)} slots BNW emptied keep the PR's monster "
        f"(SNES {', '.join(map(str, blanks))}); {len(kept_hp)} placeholders keep their HP (SNES {', '.join(map(str, kept_hp))})"
        + (f"; {len(new_groups)} monster_flag_group rows made" if new_groups else ""))
    return ch, new_groups


# a Coliseum copy's own columns (no drops, EXP or gil in the Coliseum, its own script, Rage and exit)
COPY_OWN_COLUMNS = {"id", "exp", "gill", "drop_rate", "drop_content_id1", "drop_content_id1_value",
                    "drop_content_id2", "drop_content_id2_value", "steal_content_id1", "steal_content_id2",
                    "script_id", "rage_ability_random_group_id", "disappear_type_id"}
# ...but a copy an SNES formation's party fights (party 1-576: formation + 1) is a story fight's monster, not a
# Coliseum one: the PR's Fanatics' Tower White-D (party 482) is copy 611. It shares its regular's loot (vanilla gives
# both the same), so it takes the port's: a mod's White-D kept vanilla's steals (rare Longinus), no drop and 0 EXP
# (the user, 2026-12-23; the mod on the SNES: steal Black Heart, drop Longinus, 5000 EXP)
STORY_COPY_SHARED = {"exp", "gill", "drop_rate", "drop_content_id1", "drop_content_id1_value", "drop_content_id2",
                     "drop_content_id2_value", "steal_content_id1", "steal_content_id2"}
SNES_FORMATIONS = 576


def scan_status(van, mod, mo, groups, ch, new_groups):
    """A mod's "Scan Status" patch (profile.scan_status): Scan ignores can't-scan (byte 19 bit 4) and hides only
    HP for a monster with byte 18 bit 6. So no ResistLibra (the PR's 24 can't-scan bosses failed Scan: Atma, the final
    tiers...) and ResistLibraHideHp from bit 6 (ScanBattleFunction.DefaultAddMessage skips the HP line; it still shows MP,
    weaknesses and statuses). For the Coliseum copies too."""
    def setflags(row, hide):
        gid = flag_group_with(groups, int(row["monster_flag_group_id"]), LIBRA_FLAG, False, new_groups)
        gid = flag_group_with(groups, gid, LIBRA_HIDE_HP_FLAG, hide, new_groups)
        setv(row, "monster_flag_group_id", gid, ch)
    hide = {}
    for eb in S.enemies(mod):
        if eb.id + 1 in mo.rows and not S.blank_enemy(mod, eb.id):
            hide[eb.id + 1] = bool(eb.raw[18] & 0x40)
            setflags(mo[eb.id + 1], hide[eb.id + 1])
    for copy, regular in monster_copies().items():
        if copy in mo.rows and regular in hide:
            setflags(mo[copy], hide[regular])


def monster_copies(van=None):
    """{copy: regular}: the PR's Coliseum copies of monsters (ids 500+) and the regular each copies
    (vanilla monster.csv: the regular below 500 with the same name key, HP, level, attack and
    defense). Also for a mod's per-monster lists (a mod's can't-be-suplexed list covers the copies)."""
    van = van or P.Table("monster")
    match = ("mes_id_name", "hp", "lv", "attack", "defense")
    regular = {}
    for i, r in van.rows.items():
        if i < 500:
            regular.setdefault(tuple(r[c] for c in match), i)
    out = {}
    for c, vc in van.rows.items():
        if c >= 500:
            j = regular.get(tuple(vc[k] for k in match))
            if j is not None:
                out[c] = j
    return out


def story_copies(copies, parties=None):
    """The copies (of monster_copies) an SNES formation's party fights (vanilla monster_party 1-576), e.g. the
    Fanatics' Tower White-D (611, party 482): story fights, so their loot is the regular's (STORY_COPY_SHARED)."""
    parties = parties or P.Table("monster_party")
    out = set()
    for pid, r in parties.rows.items():
        if 1 <= pid <= SNES_FORMATIONS:
            for k in range(1, 10):
                m = int(r.get(f"monster{k}") or 0)
                if m in copies:
                    out.add(m)
    return out


def sync_monster_copies(tables, log):
    """The PR's Coliseum fights copies of monsters (ids 500+; in vanilla each has its regular's
    name key and stats, and differs only in COPY_OWN_COLUMNS). The port writes only the regulars
    (SNES enemy + 1), so a copy kept vanilla's stats: each copy takes its regular's ported value in
    every column vanilla had equal. Opt-in per mod (profile.sync_monster_copies, 2026-11-20).
    A story fight's copy (story_copies) takes the regular's loot, EXP and gil too (STORY_COPY_SHARED)."""
    mo = tables.get("monster")
    if mo is None:
        return {}
    van = P.Table("monster")
    copies = monster_copies(van)
    story = story_copies(copies)
    ch, pairs = set(), 0
    for c, j in copies.items():
        if c not in mo.rows or j not in mo.rows:
            continue
        vc = van.rows[c]
        pairs += 1
        vj, pj, pc = van.rows[j], mo.rows[j], mo.rows[c]
        own = COPY_OWN_COLUMNS - STORY_COPY_SHARED if c in story else COPY_OWN_COLUMNS
        for col in mo.columns:
            if col in own or col not in vj or col not in vc:
                continue
            if vc[col] == vj[col] and pj[col] != vj[col]:
                setv(pc, col, pj[col], ch)
    log(f"monster copies: {pairs} Coliseum copies matched to their regulars ({len(story)} story fights': "
        f"{sorted(story)}); {len(ch)} took the port's changes")
    return {"monster": ch}


MESSAGE_PATH = "Assets/GameAssets/Serial/Data/Message"
AP_TABLE = 0x1FB400  # magic points per formation (512 bytes) -> monster_party.get_value
SHOPS = 0x047AC0     # 128 shops x 9 bytes: type, 8 items


def port_ap(van, mod, tables):
    mp = tables.setdefault("monster_party", P.Table("monster_party"))
    ch = set()
    for pid, f in M.party_formation().items():
        if f >= 512:
            continue
        a, b = van.data[AP_TABLE + f], mod.data[AP_TABLE + f]
        if a != b and pid in mp.rows:
            setv(mp[pid], "get_value", b, ch)
    log(f"monster_party AP: {len(ch)} formations changed")
    return ch


def port_escape(van, mod, tables):
    """Escapable battles: a SNES enemy's "can't run" (byte 19 bit 3; the seed flag -escr randomizes it)
    makes its formation's PR party not_escape 2 (0 = can run; 3, the PR's special ones, stays).
    Only parties whose answer changed from vanilla's are touched."""
    mp = tables.setdefault("monster_party", P.Table("monster_party"))
    ev, eb = S.enemies(van), S.enemies(mod)
    ch = set()

    def norun(enemies, mons):
        return any(enemies[m - 1].raw[19] & 0x08 for m in mons if 0 < m <= len(enemies))

    for pid, r in mp.rows.items():
        if pid > 576:
            continue   # the PR's own parties (Coliseum copies and later)
        mons = [int(r[f"monster{i}"]) for i in range(1, 10) if int(r[f"monster{i}"])]
        if not mons or r["not_escape"] == "3":
            continue
        a, b = norun(ev, mons), norun(eb, mons)
        if a != b:
            setv(mp[pid], "not_escape", 2 if b else 0, ch)
    log(f"monster_party escape: {len(ch)} parties changed")
    return ch


def port_event_formations(van, mod, tables):
    """Event formations a seed changes in place (the Marshal's Lobos: formation 4, unless
    -bmkl): its PR party and the PR's copies of it (the same line-up: 5 and 596) take the new
    monsters slot for slot (positions kept). Seeds only (SeedRules.event_formations): a mod's formation
    edits stay as they are."""
    if not seed_rules.now().event_formations:
        return set()
    import port_encounters as E
    mp = tables.setdefault("monster_party", P.Table("monster_party"))
    ch = set()
    done = []
    for f in range(576):
        a = [e for e, _, _ in E.formation(van, f)]
        b = [e for e, _, _ in E.formation(mod, f)]
        pid = M.party(f)
        if a == b or len(a) != len(b) or pid not in mp.rows:
            continue
        base = E.party_members(mp[pid])
        for p in [q for q in mp.rows if q < 1000 and E.party_members(mp[q]) == base]:
            row, used = mp[p], set()
            for old, new in zip(a, b):
                if old == new:
                    continue
                for k in range(1, 10):
                    if k not in used and row[f"monster{k}"] == str(old + 1):
                        setv(row, f"monster{k}", new + 1, ch)
                        used.add(k)
                        break
            done.append(p)
    log(f"event formations: parties {done} take the seed's monsters" if done else "event formations: none changed")
    return ch


def port_character_art(tables):
    """Characters that show another's art (SeedRules.sprites, .portraits)."""
    seed = seed_rules.now()
    ca = tables.setdefault("character_asset", P.Table("character_asset"))
    vca = P.Table("character_asset")   # the art to copy: vanilla's (swaps read before they write)
    cs = P.Table("character_status")
    ch = set()

    def own_rows(char, kind, table=ca):
        job = cs[char]["job_id"]
        return [r for r in table if r["character_id"] == str(char) and r["job_id"] == job and r["asset_type"] == kind]

    for what, kind, art in (("sprites", "1", seed.sprites), ("portraits", "2", seed.portraits)):
        if not art:
            continue
        done = []
        for char, donor in sorted(art.items()):
            src = own_rows(donor, kind, vca) if donor != char else None
            if not src:
                continue
            for r in own_rows(char, kind):
                for col in ("asset_name", "size_type", "field_character_asset_id") if kind == "1" else ("asset_name",):
                    setv(ca.rows[int(r["id"])], col, src[0][col], ch)
            done.append(f"{char}<-{donor}")
        log(f"character {what}: {' '.join(done) or 'no PR art changes'}")
    return {"character_asset": ch} if ch else {}


def port_shops(van, mod, tables):
    pr = tables.setdefault("product", P.Table("product"))
    # Groups 83-92 are the PR's half-price shop copies (Edgar at Figaro and the other
    # character/shop discounts).  Their coefficient is a fixed negative gil amount, tied to
    # the product that originally occupied that row.  Randomizing only content_id can therefore
    # make a cheap replacement negative (the user's seed: 129-gil Dried Meat plus the old
    # product's -500 = -371).  Remember which groups are discounted; recalculate every row after
    # stock and seed prices have both been applied.
    discount_groups = {int(r["group_id"]) for r in pr if int(r["coefficient"]) < 0}
    groups = {}
    for r in pr:
        groups.setdefault(int(r["group_id"]), []).append(int(r["id"]))

    def items(rom, s):
        raw = rom.data[SHOPS + 9 * s:SHOPS + 9 * s + 9]
        return [M.item_content(x) for x in raw[1:] if x != 0xff]

    # match vanilla SNES shops to PR groups by stock overlap
    scored = []
    for s in range(128):
        want = set(items(van, s))
        if want:
            for g, ids in groups.items():
                have = {int(pr[i]["content_id"]) for i in ids}
                scored.append((len(want & have) / len(want | have), s, g))
    # ties (stock several shops share, e.g. Albrook's and Vector's weapons): a town's shops are
    # neighbours in both games, so the PR group next to where the SNES shop's neighbours went wins
    cands = {}
    for score, s, g in scored:
        if score >= 0.75:
            cands.setdefault(s, []).append(g)
    anchor = {s: gs[0] for s, gs in cands.items() if len(gs) == 1 and sum(g == gs[0] for v in cands.values() for g in v) == 1}

    def near(s, g):
        d = [abs(g - (anchor[s + k] - k)) for k in (-1, 1, -2, 2, -3, 3) if s + k in anchor]
        return min(d) if d else 99

    scored = [(score, -near(s, g), s, g) for score, s, g in scored]
    scored.sort(reverse=True)
    scored = [(score, s, g) for score, _, s, g in scored]
    match, used, best = {}, set(), {}
    copies = []
    for score, s, g in scored:
        if score >= 0.75 and s not in match and g not in used:
            match[s], _ = g, used.add(g)
            best[s] = score
        elif s in match and g not in used and score >= 0.75 and score == best[s]:
            # another PR group with this shop's very stock (a town's WoB / WoR copies): it is this
            # shop's copy, before a weaker match elsewhere claims it (South Figaro WoR's item
            # shop, PR 67 and 92: SNES shop 71 took 92 at 0.78 and 92 kept vanilla stock)
            copies.append((s, g))
            used.add(g)
    # the PR's second copies of a shop (a town's two versions, WoB / WoR, as separate groups):
    # a group left over that still matches a SNES shop takes that shop's stock too
    pairs = list(match.items()) + copies
    for score, s, g in scored:
        if score >= 0.75 and g not in used:
            pairs.append((s, g))
            used.add(g)
    port_shops.pairs = pairs
    ch = set()
    next_id = max(pr.rows) + 1
    template = next(iter(pr))
    for s, g in pairs:
        new = items(mod, s)
        if new == items(van, s) and s not in getattr(van, "lost_stock", ()):   # (item_identity.baseline_image)
            continue
        ids = sorted(groups[g])
        for n, cid in enumerate(new):
            if n < len(ids):
                setv(pr[ids[n]], "content_id", cid, ch)
            else:
                pr.rows[next_id] = dict(template, id=str(next_id), content_id=str(cid), group_id=str(g),
                                        coefficient="0", purchase_limit="0")
                ch.add(next_id)
                next_id += 1
        for rid in ids[len(new):]:
            setv(pr[rid], "group_id", 9999, ch)  # partials can't delete: park extra rows in an unused shop

    content = tables.setdefault("content", P.Table("content"))
    sale_tables = {1: tables.setdefault("item", P.Table("item")),
                   2: tables.setdefault("weapon", P.Table("weapon")),
                   3: tables.setdefault("armor", P.Table("armor"))}
    for row in pr:
        if int(row["group_id"]) not in discount_groups:
            continue
        c = content[int(row["content_id"])]
        price = int(sale_tables[int(c["type_id"])][int(c["type_value"])]["buy"])
        setv(row, "coefficient", price // 2 - price, ch)  # final cost = floor(seed price / 2)
    log(f"shops: {len(match)} SNES shops matched to PR shops (+{len(pairs) - len(match)} PR copies); {len(ch)} product rows changed")
    return ch


def stale_item_text(name, van_name, pr_name, desc, van_desc, same=False):
    """Whether the PR's description of an item is about something the mod's isn't: the mod's own text is blank, and
    the item is another one (a new name, not a new spelling of the PR's: a Codpiece on the Marvel Shoes) or
    lost the effect its SNES text told of (Cat Hood). An item the SNES never described and the mod kept (Buckler, or
    one it only marked, a letter shorter where the name was full: "Mithril Mail?") keeps the PR's words, as does one
    whose record is the `same` but for its price (Tent)."""
    marked = name.endswith("?") and len(name) > 1 and van_name.startswith(name[:-1])
    kept = marked or name in (van_name, pr_name)
    return not desc and not (kept and (same or not van_desc))


def port_item_text(van, mod, messages):
    """The mod's item names and descriptions onto the PR item/weapon/armor text keys
    (only items whose name or description the mod changed)."""
    import re
    vmsg = P.messages()
    content = P.Table("content")
    secs = PROFILE.descriptions() or {}
    descs = secs.get("items", [])
    was = (PROFILE.vanilla_descriptions() or {}).get("items", []) if descs else []
    vdescs = [] if PROFILE.rename_all else was
    names = S.items(mod)
    vnames = S.items(van)
    # a changed name in the PR's words (pr_names: an SNES name of the same item, or of another one)
    import pr_names

    def pr_name(snes_id):
        m = M.item(snes_id)
        if not m:
            return ""
        key = content[M.content_id(*m)]["mes_id_name"]
        return re.sub(r"^<IC_[A-Z]+>", "", vmsg.get(key, ""))
    pairs = [(v.name, pr_name(v.id)) for v in vnames if v.name]
    n = 0
    for it, vit in zip(names, vnames):
        m = M.item(it.id)
        if not m or not it.name or content[M.content_id(*m)]["mes_id_name"] not in vmsg:
            continue   # a row the port made (item_identity) was named when it was made
        desc_changed = it.id < len(descs) and (it.id >= len(vdescs) or descs[it.id] != vdescs[it.id])
        if it.name == vit.name and not desc_changed and not PROFILE.rename_all:
            continue
        row = content[M.content_id(*m)]
        if row["mes_id_name"] in ("None", ""):
            continue
        old = vmsg.get(row["mes_id_name"], "")
        icon = re.match(r"(<IC_[A-Z]+>)", old)
        if PROFILE.rename_all:
            messages[row["mes_id_name"]] = (icon.group(1) if icon else "") + it.name
        elif it.name != vit.name:
            shown = pr_names.in_pr_words(it.name, vit.name, re.sub(r"^<IC_[A-Z]+>", "", old), pairs)
            if (icon.group(1) if icon else "") + shown != old:
                messages[row["mes_id_name"]] = (icon.group(1) if icon else "") + shown
        desc = descs[it.id] if desc_changed else ""
        if desc and row["mes_id_description"] not in ("None", ""):
            messages[row["mes_id_description"]] = " ".join(desc.split("\n"))
        elif desc_changed and it.type != vit.type and row["mes_id_description"] not in ("None", ""):
            # an item the mod emptied (a mod's Gum Pod, no text of its own): not the Angel Ring's "Casts Regen"
            messages[row["mes_id_description"]] = "Worthless."
        elif it.id < len(descs) and row["mes_id_description"] not in ("None", "") and stale_item_text(
                it.name, vit.name, re.sub(r"^<IC_[A-Z]+>", "", old), descs[it.id],
                was[it.id] if it.id < len(was) else "", bytes(it.raw[:28]) == bytes(vit.raw[:28])):
            messages[row["mes_id_description"]] = ""   # blank, as the mod shows it (the user's Deck 2026-12-27)
        n += 1
    log(f"item text: {n} names/descriptions")


def write_messages(messages, name="system_en", extra=None):
    """messages -> message/<name>.txt; extra {file name: {key: text}} -> more text files
    (battle lines: story_mes_en / story_cha_en), all listed in keys/mod_message.json."""
    group_dir = os.path.join(OUT, "message")
    files = {name: messages}
    files.update({k: v for k, v in (extra or {}).items() if v})
    for fname, lines in files.items():
        path = os.path.join(group_dir, *MESSAGE_PATH.split("/"), fname + ".txt")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            for k in sorted(lines):
                f.write(f"{k}\t{lines[k]}\r\n")
        log(f"wrote {len(lines)} text lines to message/{fname}.txt")
    os.makedirs(os.path.join(group_dir, "keys"), exist_ok=True)
    with open(os.path.join(group_dir, "keys", "mod_message.json"), "w", encoding="utf-8") as f:
        json.dump({"keys": list(files), "values": [f"{MESSAGE_PATH}/{n}" for n in files]}, f, indent=2)


def story_lines(mod, van, profile, story, cha):
    """The mod's dialogue from its ROM (tools/rom_dialog.py): changed lines of the PR's scenes, and the
    mod's own dialogues under <mod>_D<number>_<turn> keys for the event translator, indexed in
    build/port_checks/<mod>_dialogue.json."""
    import rom_dialog
    res = rom_dialog.build(mod.data, van.data, profile.mod_name, reviewed=getattr(profile, "dialog_reviewed", None))
    clash = set(res.story) & set(story)
    story.update({k: v for k, v in res.story.items() if k not in clash})
    cha.update({k: v for k, v in res.speakers.items() if k not in clash})
    path = os.path.join(P.ROOT, "build", "port_checks", f"{profile.mod_name}_dialogue.json")
    rom_dialog.write_index(res, path)
    errors = [f for f in res.lint if f.level == "error" and not f.reviewed]
    if errors:
        raise SystemExit("port: the dialogue check (tools/dialog_lint.py) found lines that can soft-lock a scene:\n" +
                         "\n".join(f"  {f.key}: {f.detail}" for f in errors) +
                         f"\nFix the placement (pr/data/dialog_map_corrections.json), or list a key checked in "
                         f"game in the profile's dialog_reviewed. Findings: {path}")
    log("dialogue: " + ", ".join(f"{k} {v}" for k, v in res.stats.items()) + f" ({path})")
    if clash:
        log(f"  {len(clash)} dialogue keys left to the battle/reward lines: {sorted(clash)[:5]}")
    return res


def scenes_as_the_mods(profile, said):
    """What a port from the ROM alone changes in the remaster's own scenes, after every other step that writes scripts (a mod
    with a build of its own calls these from there): the gear of whoever leaves goes back to the bag, the mod's extra
    message boxes are in and the remaster's extra ones out. The mod's plugin: FieldEquip.Enable, StoryBoxes.Apply and Load."""
    import dialog_boxes
    import port_unequip
    import snes_events
    port_unequip.port(OUT, snes_events.Rom(profile.rom, snes_events.US_DIALECT, name=profile.mod_name), log)
    dialog_boxes.name_answers(OUT, {k: v if isinstance(v, list) else [v] for k, v in said.story.items()}, log)
    hide = dialog_boxes.port(OUT, said.boxes, said.hide, log, said.story, said.only, said.parted)
    with open(os.path.join(OUT, dialog_boxes.FILE), "w", encoding="utf-8") as f:
        json.dump({"boxes": sorted({dialog_boxes.key(*b[2:]) for b in said.boxes}), "hide": hide}, f, indent=1)


def write_mod(tables, changed):
    group_dir = os.path.join(OUT, "master")
    keys, values = [], []
    for name, ids in changed.items():
        if not ids:
            continue
        path = os.path.join(group_dir, *MASTER_PATH.split("/"), name + ".csv")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(tables[name].to_csv(ids))
        keys.append(name)
        values.append(f"{MASTER_PATH}/{name}")
    os.makedirs(os.path.join(group_dir, "keys"), exist_ok=True)
    with open(os.path.join(group_dir, "keys", "mod_master.json"), "w", encoding="utf-8") as f:
        json.dump({"keys": keys, "values": values}, f, indent=2)
    log(f"wrote {len(keys)} tables to {group_dir}")


# The PR stops these stats at 128 (game_constant_int.csv); the SNES engine at 255. Monster
# column that can go past the cap (the PR keeps monster Speed in agility and magic power in
# ability_attack; vanilla PR monsters stay at 99 and 55).
STAT_CAPS = {"MAX_STRNGTH": None, "MAX_VITALITY": None, "MAX_AGILITY": "agility", "MAX_MAGIC": None,
             "MAX_ABILITY_ATTACK": "ability_attack"}


EXP_TABLE = 0x2D8220   # ED/8220: 16-bit EXP per level up (level L -> L+1), x8 in battle (C2)


def imp_gear_rows(van, mod, log):
    """Says which PR rows are Imp gear in the mod where they aren't the remaster's (its lists are fixed in the game's
    code): the mod's plugin hands them to PrKit's ImpGear, or gear in the old rows is worth 1 on everybody."""
    marked = {name: S.imp_gear(rom) for name, rom in (("vanilla", van), ("mod", mod))}
    if marked["mod"] is None:
        log("Imp gear: the mod's equipment load isn't one this reads; check ParameterProvider's lists by hand")
        return None
    rows = {name: {kind: sorted(M.item(i)[1] for i in ids or () if M.item(i) and M.item(i)[0] == kind) for kind in ("weapon", "armor")}
            for name, ids in marked.items()}
    if rows["mod"] != rows["vanilla"]:
        log(f"Imp gear: weapons {rows['mod']['weapon']}, armor {rows['mod']['armor']} (the game's own: "
            f"{rows['vanilla']['weapon']}, {rows['vanilla']['armor']}): the plugin must call PrKit.Ff6.ImpGear.Apply")
    return rows["mod"]


def port_exp_table(van, mod, tables, log):
    """The mod's character EXP curve (SNES ED/8220, 99 words, EXP to the next level / 8) onto the PR's
    exp_table (group 1: total_exp per level): total(L) = 8 x the sum of the first L-1 entries. Levels past
    the mod's last non-zero entry keep the PR's rows (a mod's level cap is game_constant_int MAX_LV).
    Opt-in (profile.port_exp_table, 2026-11-21: its curve differs from vanilla's in 98 of 99 levels)."""
    def words(rom):
        return [rom.data[EXP_TABLE + 2 * i] | rom.data[EXP_TABLE + 2 * i + 1] << 8 for i in range(99)]
    if words(van) == words(mod):
        return {}
    tab = tables.setdefault("exp_table", P.Table("exp_table"))
    by_lv = {int(r["lv"]): r for r in tab if r["group_id"] == "1"}
    ch, total = set(), 0
    for i, w in enumerate(words(mod)):
        if w == 0:
            break
        total += 8 * w
        lv = i + 2
        if lv in by_lv and by_lv[lv]["total_exp"] != str(total):
            by_lv[lv]["total_exp"] = str(total)
            ch.add(int(by_lv[lv]["id"]))
    for later in sorted(k for k in by_lv if k > lv):   # past the mod's curve (beyond its cap): never below it
        if int(by_lv[later]["total_exp"]) < total:
            by_lv[later]["total_exp"] = str(total)
            ch.add(int(by_lv[later]["id"]))
    log(f"exp table: {len(ch)} levels set to the mod's curve (level 2 at {8 * words(mod)[0]}, last {lv} at {total})")
    # whoever starts above level 1 starts with that level's EXP: the game reads the level from it
    start = set()
    for row in tables.get("character_status") or ():
        if int(row["lv"]) > 1 and int(row["lv"]) in by_lv:
            setv(row, "exp", by_lv[int(row["lv"])]["total_exp"], start)
    return {"exp_table": ch, "character_status": start}


def battle_constants(tables, profile, log):
    """profile.game_constants: {key_name: (value1, value2)} written over game_constant_int.csv
    (encounter-type odds, starting ATB ranges...)."""
    want = getattr(profile, "game_constants", None) or {}
    if not want:
        return {}
    consts = tables.setdefault("game_constant_int", P.Table("game_constant_int"))
    key_id = {r["key_name"]: int(r["id"]) for r in consts}
    changed = set()
    for key, (v1, v2) in want.items():
        row = consts[key_id[key]]
        if (row["value1"], row["value2"]) != (str(v1), str(v2)):
            row["value1"], row["value2"] = str(v1), str(v2)
            changed.add(key_id[key])
    log(f"battle constants: {len(changed)} changed")
    return {"game_constant_int": changed} if changed else {}


def stat_caps(tables, profile, log):
    """Raise the PR's stat caps to the profile's stat_cap, or to 255 where a monster needs it."""
    consts = tables.setdefault("game_constant_int", P.Table("game_constant_int"))
    key_id = {r["key_name"]: int(r["id"]) for r in consts}
    monsters = tables.get("monster") or P.Table("monster")
    changed, raised = set(), []
    for key, col in STAT_CAPS.items():
        row = consts[key_id[key]]
        cap = int(row["value1"])
        want = getattr(profile, "stat_cap", None) or 0
        if col and any(int(m[col]) > cap for m in monsters):
            want = max(want, 255)
        if want > cap:
            row["value1"] = str(want)
            changed.add(key_id[key])
            raised.append(f"{key} {cap}->{want}")
    log(f"stat caps: {', '.join(raised) if raised else 'unchanged (128)'}")
    return {"game_constant_int": changed} if changed else {}


# One port per output folder, and nobody reads a half-written one (kit lead, 2026-11-20: two mod ports
# started in the same second corrupted each other, and test_mod / installs read half-written folders).
# <out>.porting is the lock: an atomic mkdir with owner.txt (pid, start, command) held for the whole
# port; a second port of the same folder waits for it (PORT_LOCK_WAIT seconds, default 900, then stops
# with the holder named), and a lock whose process is gone is taken over. The port writes <out>.new,
# which replaces <out> by rename at the end; until then <out> is the last complete port.
LOCK_SUFFIX, STAGE_SUFFIX = ".porting", ".new"


def _pid_alive(pid):
    if pid <= 0:
        return False
    if os.name == "nt":   # never os.kill on Windows: it terminates the process
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        h = k.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5   # access denied: it exists
        try:
            code = ctypes.c_ulong()
            return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _pid_started(pid):
    """When a live process started (epoch seconds), or None where that can't be told (not Windows, no access)."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    h = k.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        t = [wintypes.FILETIME() for _ in range(4)]   # creation, exit, kernel, user
        if not k.GetProcessTimes(h, *[ctypes.byref(x) for x in t]):
            return None
        return (t[0].dwHighDateTime << 32 | t[0].dwLowDateTime) / 1e7 - 11644473600
    finally:
        k.CloseHandle(h)


def _holds(pid, lock):
    """The lock's holder is still at it: its process is alive, isn't this one, and didn't start after the lock was
    taken. A lock left by a port that was killed (the game closed mid-seed) can name a pid that is now another
    process's, ours included: Proton restarts its process ids with each session."""
    if pid is None or pid == os.getpid() or not _pid_alive(pid):
        return False
    started = _pid_started(pid)
    if started is None:
        # Windows: a holder is this user's python.exe, which can always be opened; a process we may not open (a
        # system process that got the pid) isn't one. Elsewhere there's no start time: alive counts.
        return os.name != "nt"
    try:
        taken = os.path.getmtime(os.path.join(lock, "owner.txt"))
    except OSError:
        return True
    return started <= taken + 5


def _lock_owner(lock):
    """(pid or None, one-line description) of a lock folder's owner.txt."""
    try:
        with open(os.path.join(lock, "owner.txt"), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None, "a port (no owner.txt yet)"
    m = re.search(r"^pid (\d+)", text, re.M)
    return (int(m.group(1)) if m else None), " ".join(text.split())


def lock_out(out, say=print):
    """Take <out>.porting (waiting for another port of the same folder); returns the lock's path."""
    import shutil
    import time
    lock = out + LOCK_SUFFIX
    os.makedirs(os.path.dirname(lock) or ".", exist_ok=True)
    wait = float(os.environ.get("PORT_LOCK_WAIT", "900"))
    t0, said = time.time(), False
    while True:
        try:
            os.mkdir(lock)
            break
        except FileExistsError:
            pid, who = _lock_owner(lock)
            try:
                age = time.time() - os.path.getmtime(lock)
            except OSError:
                continue   # released meanwhile
            if (pid is not None and not _holds(pid, lock)) or (pid is None and age > 120):
                # the holder is gone: take its lock over (renamed away first, so two takers can't both win)
                tomb = f"{lock}.stale{os.getpid()}"
                try:
                    os.rename(lock, tomb)
                except OSError:
                    continue
                if _lock_owner(tomb)[0] != pid:   # renamed a fresh lock (a race): put it back
                    try:
                        os.rename(tomb, lock)
                    except OSError:
                        pass
                    continue
                say(f"port lock: taking over {lock}: its holder is gone ({who})")
                shutil.rmtree(tomb, ignore_errors=True)
                continue
            if time.time() - t0 > wait:
                raise SystemExit(f"port: {out} is being ported by another process ({who}); waited {wait:.0f} s "
                                 f"(PORT_LOCK_WAIT). Its lock: {lock}")
            if not said:
                say(f"port lock: waiting for {lock} ({who})")
                said = True
            time.sleep(2)
    with open(os.path.join(lock, "owner.txt"), "w", encoding="utf-8") as f:
        f.write(f"pid {os.getpid()}\nstart {time.strftime('%Y-%m-%d %H:%M:%S')}\ncmd {' '.join(sys.argv)[:300]}\n")
    return lock


def unlock_out(lock):
    import shutil
    shutil.rmtree(lock, ignore_errors=True)


def _swap_in(stage, out):
    """<out> becomes <stage> (renames; retried while something holds a file in <out> open). If the stage can't
    go in, the last port goes back to <out>."""
    import glob
    import shutil
    import time
    for left in glob.glob(glob.escape(out) + ".old*"):   # earlier swaps' leftovers a reader held open
        shutil.rmtree(left, ignore_errors=True)
    old = f"{out}.old{os.getpid()}"
    for attempt in range(60):
        try:
            if os.path.isdir(out):
                os.rename(out, old)
            break
        except OSError:
            if attempt == 59:
                raise
            time.sleep(0.5)
    try:
        for attempt in range(60):
            try:
                os.rename(stage, out)
                break
            except PermissionError:
                if attempt == 59:
                    raise
                time.sleep(0.5)
    except OSError:
        if os.path.isdir(old) and not os.path.exists(out):
            os.rename(old, out)
        raise
    shutil.rmtree(old, ignore_errors=True)


def main(profile):
    """Port profile.rom into profile.out (one port per folder at a time; built aside and swapped in)."""
    import shutil
    global OUT
    profiles.check(profile)
    seed_rules.use(getattr(profile, "seed", None))
    final = profile.out
    lock = lock_out(final, lambda m: print(m, flush=True))   # not log(): the report stays the port's own
    stage = final + STAGE_SUFFIX
    cls = profile.__class__
    ok = False
    try:
        shutil.rmtree(stage, ignore_errors=True)   # a crashed port's leftovers (ours now: we hold the lock)
        # every step writes through profile.out / OUT: point them at the stage for this port
        profile.__class__ = type(cls.__name__, (cls,), {"out": property(lambda self: stage)})
        try:
            _main(profile)
        finally:
            profile.__class__ = cls
        _swap_in(stage, final)
        ok = True
    finally:
        OUT = final
        if not ok:
            shutil.rmtree(stage, ignore_errors=True)
        unlock_out(lock)


class MovedTables(SystemExit):
    pass


def follow_moved_tables(profile):
    """Find the tables the mod moved (tools/snes_tables.py: from the game's own code that reads them)
    and make every porter read them where the mod keeps them: a moved table copied back to its US
    offset in an image of the ROM (ff6snes.MEMORY), lengthened names and pointer-reached tables
    through ff6snes.LAYOUT. Stops, naming each one, on a move it can't follow, so a port never
    silently reads what's left at the old place (unless the profile or --ignore-moved says go on).
    The report: build/port_checks/<mod>_tables.json."""
    if not getattr(profile, "table_check", True):
        log("moved tables: not checked (the profile lays out its own image)")
        return
    import snes_tables as T
    key = os.path.abspath(profile.rom)
    mod, van = S.rom_bytes(profile.rom), S.rom_bytes(VANILLA_ROM)
    rep = T.detect(mod, van)
    image, copied, problems = T.follow(mod, van, rep)
    layout = {}
    for v in rep.values():
        if v.state == "moved" and (v.stride or v.kind == "var"):
            layout[v.name] = (v.new, v.stride or v.rec, v.count)
    followed = set(copied) | set(layout)
    problems = [(t, why) for t, why in problems if t not in followed]
    lines = T.summary(rep)
    log("moved tables: " + lines[0])
    for line in lines[1:]:
        log(line)
    for v in rep.values():
        if v.name in followed:
            how = f"read at {v.new:#x}" + (f" as {v.stride}-byte records" if v.stride else "")
            log(f"  followed {v.name}: {how}")
    os.makedirs(os.path.join(P.ROOT, "build", "port_checks"), exist_ok=True)
    path = os.path.join(P.ROOT, "build", "port_checks", f"{profile.mod_name}_tables.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"rom": profile.rom, "tables": [v.row() for v in rep.values()], "followed": sorted(followed),
                   "problems": problems}, f, indent=1)
    if problems and not getattr(profile, "ignore_moved", False):
        lines = [f"  {t}: {why}" for t, why in problems]
        raise MovedTables("\n".join(
            [f"stopped: the mod moved tables the porter can't follow yet ({path}):"] + lines +
            ["Teach the reader the new place (ff6snes.LAYOUT, tools/snes_tables.py), set it in the mod's profile, "
             "or port anyway with --ignore-moved (those tables are then read where vanilla keeps them)."]))
    for t, why in problems:
        log(f"  NOT FOLLOWED {t}: {why}")
    if copied or layout:
        if id(mod) in S.EXTENDED and S.EXTENDED[id(mod)].get("_image") is mod:   # what the profile said of its image
            S.extend(image, **{k: v for k, v in S.EXTENDED[id(mod)].items() if k != "_image"})
        S.MEMORY[key] = image
        layout["_image"] = image
        S.LAYOUT[id(image)] = layout


def port_maps(profile):
    """The mod's new and changed maps (tools/mod_maps.py; profile.port_maps, on for a --rom port): where
    it keeps its map tables, what it changed on vanilla's maps, its new rooms and its redrawn vanilla
    rooms as PR maps, written into the port's folder (report: mod_maps.json there). The last build's
    PR map, script and arrival ids are kept (the finished folder's mod_maps.json)."""
    if not getattr(profile, "port_maps", False):
        return
    import mod_maps
    final = OUT[:-len(STAGE_SUFFIX)] if OUT.endswith(STAGE_SUFFIX) else OUT
    mod_maps.port(profile.rom, OUT, log, vanilla_path=VANILLA_ROM, name=profile.mod_name,
                  prev_path=os.path.join(final, "mod_maps.json"))


def port_room_overlays(profile):
    """The SNES BG3 layers the mod gave rooms vanilla's lack (tools/snes_bg3_overlay.py): pictures the SNES draws
    of them, for PrKit's RoomOverlays to draw over the PR rooms (room_overlays.json and room_overlays/ in the port's
    folder). On with the map step (profile.port_maps, a --rom port) unless profile.room_overlays says otherwise; a
    seed generator's port (on the player's PC) has neither the map step nor the Snes9x core
    (tools/snes_harness.py). The pictures are extra: a failure is logged, and the port goes on without them."""
    if not getattr(profile, "room_overlays", getattr(profile, "port_maps", False)):
        return
    try:
        import snes_bg3_overlay
        snes_bg3_overlay.port(profile.rom, OUT, log, vanilla_path=VANILLA_ROM)
    except Exception as e:   # noqa: BLE001  (no emulator core here, or a ROM the step can't read)
        log(f"room overlays: skipped ({type(e).__name__}: {e})")
        # a step that fell out is a miss too: on 2026-12-23 a port on a PC out of memory left the overlays out
        # (MemoryError) and went on, and only a file count showed it
        port_misses.REC.add_unknown("steps", {f"room overlays skipped ({type(e).__name__})": 1})


def bind_events(profile, native_events=()):
    """The mod's field events bound to the triggers of its ported rooms (tools/event_autobind.py; profile.bind_events,
    on for a --rom port), after its maps and dialogue: confident matches only, the rest reported in
    event_bindings.json there. The last build's script ids and flags are kept (the finished folder's)."""
    if not getattr(profile, "bind_events", False):
        return
    import event_autobind
    final = OUT[:-len(STAGE_SUFFIX)] if OUT.endswith(STAGE_SUFFIX) else OUT
    dialogue = os.path.join(P.ROOT, "build", "port_checks", f"{profile.mod_name}_dialogue.json")
    try:
        event_autobind.bind(profile.rom, OUT, profile.mod_name, log=log,
                            dialogue=dialogue if getattr(profile, "rom_dialogue", False) else None,
                            songs=os.path.join(OUT, "music"), prev_dir=final if os.path.isdir(final) else OUT,
                            native_events=native_events)
    except ValueError as error:      # tables the event decoder can't find: the port goes on without events
        log(f"events: not bound ({error})")
        port_misses.REC.add_unknown("steps", {"events not bound": 1})


def _main(profile):
    global OUT, PROFILE
    PROFILE, OUT = profile, profile.out
    import shutil
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    port_misses.start()   # what this port can't carry over: port_misses.json, written last
    P.FILE_TAG = getattr(profile, "file_tag", None)   # the mod's own generated file names (prdata.file_tag)
    log(f"porting {profile.rom} -> {OUT[:-len(STAGE_SUFFIX)] if OUT.endswith(STAGE_SUFFIX) else OUT}")
    follow_moved_tables(profile)
    van, mod = S.Rom(VANILLA_ROM), S.Rom(profile.rom)
    M.SPELL_OVERRIDES.clear()
    M.SPELL_OVERRIDES.update(getattr(profile, "spell_relocations", None) or {})
    import port_specials
    import profiles
    port_specials.SNES_AI = bool(getattr(profile, "snes_ai", False))   # before anything plans the specials
    port_specials.ROM_BITS = profiles.rom_bits(profile)
    import port_special_looks
    port_special_looks.use(profile, mod)
    port_specials._PLANS.clear()
    if M.SPELL_OVERRIDES:
        log(f"spells relocated to abilities of their own: {M.SPELL_OVERRIDES}")
    names = ["character_status", "growth_curve", "weapon", "armor", "item", "monster"]
    tables = {n: P.Table(n) for n in names}
    jobs = JobGroups()
    changed = {}
    messages = {}
    # A mod that rebuilt FF6's item list: each slot's PR row and look, and a vanilla baseline
    # in the mod's item numbering for the diffs below (tools/item_identity.py; off unless the profile asks)
    import item_identity
    van, item_rows, item_slots = item_identity.prepare(profile, van, mod, tables, messages, log)
    changed.update(port_characters(van, mod, tables, messages))
    changed.update(port_items(van, mod, tables, jobs))
    for k, v in list(port_sell(tables).items()) + list(item_rows.items()):
        changed.setdefault(k, set()).update(v)
    changed["monster"], flag_rows = port_enemies(van, mod, tables)
    if flag_rows:
        changed["monster_flag_group"] = flag_rows
    tables["job_group"] = jobs.t
    changed["job_group"] = jobs.new
    log(f"job_group: {len(jobs.new)} new equip groups")

    sp = PS.SpellPorter(van, mod, tables, messages, log, profile)
    sp.port()
    learning = PS.LearningPorter(van, mod, sp, log)
    learning.port()
    changed["character_status"] |= natural_commands(mod, tables, learning.naturals)
    port_item_text(van, mod, messages)
    if getattr(PROFILE, "character_names", False):   # opt-in: the mod's character names (port_names.py)
        import port_names
        port_names.port_character_names(van, mod, messages, log)
    if getattr(PROFILE, "monster_names", False):   # opt-in: the mod's monster names (port_names.py)
        import port_names
        for name, ids in port_names.port_monster_names(van, mod, tables, messages, PROFILE.rename_all, log).items():
            changed.setdefault(name, set()).update(ids)
    changed["monster_party"] =port_ap(van, mod, tables) | port_escape(van, mod, tables) | port_event_formations(van, mod, tables)
    changed["product"] = port_shops(van, mod, tables)
    import port_chests
    # chests the mod forgot on a map the SNES keeps twice: profile.leftover_chests {chest: the one whose contents it takes}
    port_chests.LEFTOVER = getattr(profile, "leftover_chests", None) or {}
    # chests the mod deleted: opt-in, profile.deleted_chest_gifts {(map, x, y): (content id, num)} (the mod's
    # own pick-up there; {} = just remove them)
    for name, ids in port_chests.port(van, mod, OUT, log, tables, getattr(profile, "deleted_chest_gifts", None)).items():
        changed.setdefault(name, set()).update(ids)
    import port_merchants   # after port_chests: it adds NPCs to the entity files that wrote
    for name, ids in port_merchants.port(van, mod, tables, OUT, log, profile).items():
        changed.setdefault(name, set()).update(ids)
    import port_effects
    effects = port_effects.EffectPorter(van, mod, tables, log, profile)
    for name, ids in effects.port().items():
        changed.setdefault(name, set()).update(ids)
    # command swaps the mod forces while a story bit is set (its relic-effect hook), on the bit's PR flag: the
    # plugin's PrKit.Ff6.FlagCommands (a mod's plugin data)
    import event_translate
    alloc = getattr(profile, "snes_event_alloc", None)
    if not alloc and getattr(profile, "bind_events", False):   # no FlagAlloc file of the profile's (a one-button port): the port's own, the event binder's
        import event_autobind
        final = OUT[:-len(STAGE_SUFFIX)] if OUT.endswith(STAGE_SUFFIX) else OUT
        alloc = event_autobind.flags_file(OUT, final if os.path.isdir(final) else None)
    port_effects.flag_commands = effects.flag_commands(lambda bit: event_translate.story_flag(bit, alloc))
    if getattr(profile, "rages_from_battles", False):
        for name, ids in port_effects.add_rages(van, mod, tables, log).items():
            changed.setdefault(name, set()).update(ids)
    for name, ids in port_effects.port_rages(van, mod, tables, log, profile.rage_odds).items():
        changed.setdefault(name, set()).update(ids)
    tuning = getattr(profile, "condition_tuning", None) or {}
    if tuning:
        cond = tables.setdefault("condition", P.Table("condition"))
        for cid, cols in tuning.items():
            for col, val in cols.items():
                if cond[cid][col] != val:
                    cond[cid][col] = val
                    changed.setdefault("condition", set()).add(cid)
        log(f"status tuning: {len(changed.get('condition', ()))} conditions changed")
    import port_specials
    for name, ids in port_specials.port(van, mod, tables, messages, log, profile).items():
        changed.setdefault(name, set()).update(ids)
    import port_flags
    for name, ids in port_flags.port(van, mod, tables, log, profile, sp.templates if sp.effects else None,
                                         sp.own_effects).items():
        changed.setdefault(name, set()).update(ids)
    import port_skills
    for name, ids in port_skills.port(van, mod, tables, log).items():
        changed.setdefault(name, set()).update(ids)
    import port_dances
    if getattr(profile, "dance_descriptions", False):
        log(f"dances: {port_dances.describe_steps(mod, messages, tables)} dance descriptions list their steps")
    if hasattr(profile, "rage_descriptions") or getattr(profile, "rage_second_attack", False):
        # each Rage's two attacks in its description (after port_rages: the fallback reads its rows);
        # rage_second_attack: only the second, a special with what it does (a mod's Rage menu)
        texts = profile.rage_descriptions() if hasattr(profile, "rage_descriptions") else {}
        if getattr(profile, "rage_second_attack", False):
            texts = dict(port_dances.second_attack_texts(van, mod, tables, messages), **texts)
        ch, own, made = port_dances.describe_rages(texts, tables, messages)
        for name, ids in ch.items():
            changed.setdefault(name, set()).update(ids)
        log(f"rages: {own} descriptions in the mod's words, {made} from their two attacks")
    for name, ids in port_dances.port(van, mod, tables, log, profile, messages).items():
        changed.setdefault(name, set()).update(ids)
    import port_procs
    for name, ids in port_procs.ProcPorter(van, mod, tables, sp, log, profile).port(OUT).items():
        changed.setdefault(name, set()).update(ids)
    import port_tools
    for name, ids in port_tools.port(van, mod, tables, sp, log, profile).items():
        changed.setdefault(name, set()).update(ids)
    import port_slots
    for name, ids in port_slots.port(van, mod, tables, sp, log, profile).items():
        changed.setdefault(name, set()).update(ids)
    for aid, cols in (getattr(profile, "ability_overrides", None) or {}).items():
        row = sp.ab.rows[aid]
        for col, val in cols.items():
            if row[col] != str(val):
                row[col] = str(val)
                changed.setdefault("ability", set()).add(aid)
        log(f"ability {aid}: {cols}")
    # single values a mod sets in its event code, not in data tables: {table: {row id: {column: value}}}
    for tname, rows_ in (getattr(profile, "table_overrides", None) or {}).items():
        tab = tables.setdefault(tname, P.Table(tname))
        for rid, cols in rows_.items():
            for col, val in cols.items():
                if tab[rid][col] != str(val):
                    tab[rid][col] = str(val)
                    changed.setdefault(tname, set()).add(rid)
            log(f"{tname} {rid}: {cols}")
    # whole effects a mod gives a row in its code, not its data (e.g. Remedy and Regen also heal, Elixir and
    # Megalixir lift statuses): {table: {row id: {"battle" / "menu": [(function, v1, v2, v3), ...]}}} -> that
    # function group, found or made by the spell porter's allocator (past the table's highest id)
    for tname, rows_ in (getattr(profile, "function_overrides", None) or {}).items():
        tab = sp.ab if tname == "ability" else tables.setdefault(tname, P.Table(tname))
        for rid, which in rows_.items():
            for kind, funcs in which.items():
                gid = sp.function_group([list(f) for f in funcs])
                col = f"{kind}_function_group_id"
                if tab[rid][col] != str(gid):
                    tab[rid][col] = str(gid)
                    changed.setdefault(tname, set()).add(rid)
            log(f"{tname} {rid}: functions {which}")
    seed = seed_rules.now()
    # a faster SwdTech gauge: the PR's Bushido charges for its technique's ability_wait (Fang 3 .. Oblivion 17)
    if seed.bushido_charge_divisor != 1:
        for aid in range(124, 132):
            row = sp.ab.rows[aid]
            want = str(max(1, round(int(row["ability_wait"]) / seed.bushido_charge_divisor)))
            if row["ability_wait"] != want:
                row["ability_wait"] = want
                changed.setdefault("ability", set()).add(aid)
        log(f"Bushido charge times / {seed.bushido_charge_divisor}")
    # Sketch and Control always accurate: Control (ability 13) is an add-condition
    # ability whose hit roll runs only below accuracy 255 (CalcExecuteFF6.AddConditionExection,
    # decompiled tools/decomp/battle: rate = min(accuracy, 255); the roll only if rate < 255).
    # Immunity, bosses and the can't-be-controlled list still decide first, as in a mod. Sketch's
    # roll is the plugin's (its resistance-sketch check)
    if seed.control_always_hits:
        row = sp.ab.rows[13]
        if row["accuracy_rate"] != "255":
            row["accuracy_rate"] = "255"
            changed.setdefault("ability", set()).add(13)
        log("Control always hits a target it can control (accuracy 255)")
    # The level lores' levels, when random: the Lv. N divisor (lore ability data, 0x04725A + 14 x
    # lore, byte 8; 0 = "?") onto the PR's level programs: "LEVEL" + N (the game reads the number:
    # its code holds only the strings "LEVEL", "LEVEL5" and "LEVEL_RANDOM_HOLY", yet LEVEL3/4 work)
    # or LEVEL_RANDOM_HOLY for "?"; the name shows the new level
    if seed.level_lores:
        progs = {1: "LEVEL1", 2: "LEVEL2", 3: "LEVEL3", 4: "LEVEL4", 5: "LEVEL5", 0: "LEVEL_RANDOM_HOLY"}
        names_now = P.messages()
        content4 = {int(r["type_value"]): r for r in P.Table("content") if r["type_id"] == "4"}
        done = []
        for lore in (9, 10, 11, 13):   # Lv.5 Doom, Lv.4 Flare, Lv.3 Muddle, Lv.? Pearl
            at = 0x04725A + 14 * lore + 8
            v, b = van.data[at], mod.data[at]
            aid = 140 + lore
            if v == b:
                continue
            if b not in progs:
                done.append(f"{aid}: Lv.{b} (no PR program, kept)")
                continue
            row = sp.ab.rows[aid]
            if row["process_prog"] != progs[b]:
                row["process_prog"] = progs[b]
                changed.setdefault("ability", set()).add(aid)
            key = content4[aid]["mes_id_name"]
            text = messages.get(key, names_now.get(key, ""))
            messages[key] = re.sub(r"Lv\. ?[0-9?]", f"Lv. {b if b else '?'}", text, count=1)
            done.append(f"{aid}: Lv.{b if b else '?'}")
        log(f"level lores: {', '.join(done) or 'unchanged'}")
    # Scan (the PR's Libra, ability 64) costs no MP (the seed's plugin makes every enemy scannable and teaches
    # it at the start)
    if seed.free_scan and sp.ab.rows[64]["use_value"] != "0":
        sp.ab.rows[64]["use_value"] = "0"
        changed.setdefault("ability", set()).add(64)
        log("Libra costs 0 MP")
    # The party menus show a character's original name where the PR shows a job title, for telling who is who
    # once the seed renamed or re-dressed them
    if seed.original_names:
        names = P.messages("system", "en")    # vanilla's: the seed's name keys carry its new ones
        originals = {cid: names.get(f"MSG_CHAR_NAME_{cid:02d}", "") for cid in range(1, 15)}
        cs, jobs = P.Table("character_status"), P.Table("job")
        shown = []
        for cid in sorted(seed.original_names(originals)):
            job = jobs.rows.get(int(cs[cid]["job_id"]))
            if job and originals[cid]:
                messages[job["mes_id_name"]] = originals[cid]
                shown.append(originals[cid])
        log(f"original names in place of {len(shown)} job titles ({', '.join(shown)})")
    for name, ids in port_character_art(tables).items():
        changed.setdefault(name, set()).update(ids)
    import port_sprites
    for name, ids in port_sprites.port(van, mod, tables, log, profile).items():
        changed.setdefault(name, set()).update(ids)
    if getattr(profile, "mod_media", False):
        # the mod's own songs and character art (a blind port: port.py --rom), read from its ROM here: <port>/music
        # (tools/snes_music.py) and <port>/art beside port_sprites' monsters (tools/snes_mod_art.py); the kit's
        # PrKit/Snes/SnesModMedia.cs plays and serves them
        import snes_mod_art
        import snes_music
        vdata = S.rom_bytes(VANILLA_ROM)
        snes_music.port(os.path.join(OUT, "music"), mod.data, vdata, log)
        snes_mod_art.port(os.path.join(OUT, "art"), mod.data, vdata, log)
    import port_weapon_looks   # each weapon's sprite, hit and throw, for a profile that registers the mod's table; else nothing
    for name, ids in port_weapon_looks.port(mod, item_slots, tables, OUT, log).items():
        changed.setdefault(name, set()).update(ids)
    import port_attack_looks   # each attack's effect, for a profile that registers the mod's; else nothing
    for name, ids in port_attack_looks.port(mod, tables, OUT, log).items():
        changed.setdefault(name, set()).update(ids)
    import port_special_looks   # the hits of monsters' special attacks, for a profile that registers the mod's; else nothing
    for name, ids in port_special_looks.port(mod, tables, OUT, log).items():
        changed.setdefault(name, set()).update(ids)
    import port_backdrops   # the battle backgrounds of a profile that registers the mod's table; else nothing
    for name, ids in port_backdrops.port(van, mod, tables, OUT, log).items():
        changed.setdefault(name, set()).update(ids)
    imp_gear_rows(van, mod, log)
    import port_encounters
    encounters = port_encounters.EncounterPorter(van, mod, tables, log)
    for name, ids in encounters.port().items():
        changed.setdefault(name, set()).update(ids)
    if encounters.map_rows:   # rooms where the mod adds random battles: their map.csv rows hold the set given them
        import snes_rooms
        snes_rooms.add_rows(OUT, "map", list(encounters.map_rows.values()))
    # opt-in, after the chests' and merchants' entity files and the encounters' map rows: exits and event
    # tiles the mod deleted or rewired, its Warp maps (profile dropped_exits / dropped_triggers /
    # retargeted_exits / warp_flags; tools/port_exits.py)
    import port_exits
    port_exits.port(OUT, log, profile)
    import port_monster_ext   # monsters/formations past the US tables (a profile's grown ones: a mod); else nothing
    for name, ids in port_monster_ext.port(van, mod, tables, encounters, messages, OUT, log, profile).items():
        changed.setdefault(name, set()).update(ids)
    if getattr(profile, "bind_events", False):
        import event_autobind   # parties for the mod's own event battles, which the bound scenes fight
        for name, ids in event_autobind.event_parties(profile.rom, profile.mod_name, encounters, log).items():
            changed.setdefault(name, set()).update(ids)
    import port_veldt   # the Veldt's formations: after the encounters, whose parties it fights
    for name, ids in port_veldt.port(van, mod, tables, encounters, OUT, log,
                                     all_formations=getattr(profile, "veldt_all_formations", False),
                                     rage_first=getattr(profile, "veldt_rage_first", False),
                                     required_formations=getattr(profile, "veldt_required_formations", ())).items():
        changed.setdefault(name, set()).update(ids)
    port_weapon_looks.thrown(mod, item_slots, OUT, log)
    if getattr(profile, "event_fights", False):
        import port_events   # A mod's own story fights (its packs' formations), after the chests' boxes
        for name, ids in port_events.port(van, mod, tables, encounters, OUT, log,
                                         bindings=getattr(profile, "event_pack_bindings", None)).items():
            changed.setdefault(name, set()).update(ids)
    # the monsters drawn with another shape stand where the SNES puts them, in every party (after the party makers)
    for name, ids in encounters.refit_changed_art(tables).items():
        changed.setdefault(name, set()).update(ids)
    import port_ai
    # A mod whose plugin runs its monsters' own SNES scripts (the kit's SnesAiHost): a mod since 2026-11-19
    if getattr(profile, "snes_ai", False):
        port_ai.SNES_AI = True
        port_ai.SNES_AI_RULES = getattr(profile, "snes_ai_rules", "vanilla")
        port_ai.SNES_AI_STATUS = getattr(profile, "snes_ai_status", False)
        port_ai.PROFILE = profile   # its per-fight AI settings (snes_ai_events, snes_ai_formations...)
    for name, ids in port_ai.port(van, mod, tables, OUT, log, getattr(profile, "battle_messages", False)).items():
        changed.setdefault(name, set()).update(ids)
    for name, ids in battle_constants(tables, profile, log).items():
        changed.setdefault(name, set()).update(ids)
    if getattr(profile, "port_exp_table", False):   # opt-in: the mod's EXP curve
        for name, ids in port_exp_table(van, mod, tables, log).items():
            changed.setdefault(name, set()).update(ids)
    for name, ids in stat_caps(tables, profile, log).items():
        changed.setdefault(name, set()).update(ids)
    for name, ids in sp.changed.items():
        changed.setdefault(name, set()).update(ids)
    import port_resist
    for name, ids in port_resist.ResistPorter(van, mod, tables, log,
                                              stop_block=getattr(profile, "equip_stop_block", False)).port().items():
        changed.setdefault(name, set()).update(ids)
    if getattr(profile, "sync_monster_copies", False):   # opt-in: after every monster stage
        for name, ids in sync_monster_copies(tables, log).items():
            changed.setdefault(name, set()).update(ids)
    # last of the groups' allocators: the function / condition groups it adds take the highest ids, so no other
    # porter's ids move (a mod's Red Bull and Slim Jim, 2026-11-25)
    cures = port_item_cures(mod, tables, sp, getattr(profile, "item_status_cures", ()))
    changed.setdefault("item", set()).update(cures)
    for name, ids in (list(port_item_effects(van, mod, tables, sp).items())
                      + list(port_item_targets(van, mod, tables, sp).items()) + list(sp.changed.items())):
        changed.setdefault(name, set()).update(ids)
    for name, ids in port_item_use(van, mod, tables).items():
        changed.setdefault(name, set()).update(ids)
    # spells' element sets no vanilla spell has: after every other attribute group, so those keep their ids
    for name, ids in sp.add_element_groups().items():
        changed.setdefault(name, set()).update(ids)
    # the PR's copies of spell rows (Flurry's extra hits, monsters' range variants) follow their spell's final row
    for name, ids in PS.sync_ability_copies(tables["ability"], log).items():
        changed.setdefault(name, set()).update(ids)
    # the ROM's linked statuses (Regen/Sap, Haste/Slow) on the final wear groups and protections
    for name, ids in port_resist.apply_links(mod, tables, log, getattr(profile, "status_links", None), van).items():
        changed.setdefault(name, set()).update(ids)
    # the monsters' item abilities from those final item rows (a mod's Slim Jim was Smoke Bomb's: Dadaluma ran away)
    for name, ids in port_ai.refresh_item_abilities(tables, log).items():
        changed.setdefault(name, set()).update(ids)
    os.makedirs(OUT, exist_ok=True)
    chanting = tables.get("chanting") or P.Table("chanting")
    port_ai.port.snes_ai["ability_ai_types"] = PS.battle_ai_types(
        tables["ability"], tables["function_group"], chanting, changed["ability"])
    for fname, data in (profile.extra_data(mod) or {}).items():
        with open(os.path.join(OUT, fname), "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
    messages.update(profile.extra_messages(mod) or {})

    write_mod(tables, changed)
    port_maps(profile)
    port_room_overlays(profile)
    battle = getattr(port_ai.port, "battle_texts", None) or {}
    story = dict(battle)
    story.update(profile.story_lines(messages))
    gil_gift = port_chests.gil_gift_texts(messages.get("MSG_SYSTEM_143", "gil"))
    story.update(gil_gift)
    cha = {k: "" for k in list(battle) + list(gil_gift)}
    if getattr(profile, "rom_dialogue", False):
        said = story_lines(mod, van, profile, story, cha)
    write_messages(messages, extra={"story_mes_en": story, "story_cha_en": cha})
    import port_native_counters
    import port_native_bits
    # the game's counting rules the ROM changed (data/snes_native_counters.json)
    native = tuple(port_native_counters.port(profile.rom, OUT, log))
    # SNES bits the remaster keeps natively (a battle rule, an important item): data/snes_native_bits.json
    if getattr(profile, "native_bits", True):
        native += tuple(port_native_bits.port(profile.rom, OUT, log, scene_checks=getattr(profile, "scene_checks", True)))
    bind_events(profile, native)
    if getattr(profile, "native_bits", True):
        port_misses.gifts(profile.rom, OUT, M)
    if getattr(profile, "rom_dialogue", False):
        scenes_as_the_mods(profile, said)
    # what the port kept from its templates or left behind (tools/port_misses.py): the list a gate compares
    port_misses.finish(OUT, profile.mod_name, sp, tables, log, M, P)
    with open(os.path.join(OUT, "port_report.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(report) + "\n")
    # the made parties' monsters' SNES feet (add-ons drawing SNES battle backgrounds read them)
    party_feet = {pid: s for pid, s in port_encounters.PARTY_FEET.items()
                  if s and pid in tables["monster_party"].rows
                  and all(tables["monster_party"].rows[pid][f"monster{k}"] == str(m) for k, m, _, _ in s)}
    if party_feet:
        port_encounters.write_party_feet(os.path.join(OUT, port_encounters.PARTY_FEET_FILE), party_feet)


if __name__ == "__main__":
    import argparse
    import profiles
    # The log names PR events in Japanese: a redirected log is UTF-8, and a console that can't show
    # a character escapes it instead of stopping the port (Windows consoles default to cp1252).
    if sys.stdout.isatty():
        sys.stdout.reconfigure(errors="backslashreplace")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("profile", nargs="?", help="a mod's profile: its repository's profile_<name>.py, by <name>")
    ap.add_argument("--rom", help="modded ROM (overrides the profile's)")
    ap.add_argument("--name", help="Magicite mod folder name (with --rom)")
    ap.add_argument("--ignore-moved", action="store_true",
                    help="port even if the mod moved tables the porter can't follow (read at vanilla's place)")
    ap.add_argument("--no-maps", action="store_true",
                    help="with --rom: leave the mod's new and changed maps out (tools/mod_maps.py)")
    ap.add_argument("--no-events", action="store_true",
                    help="with --rom: leave the mod's field events unbound (tools/event_autobind.py)")
    a = ap.parse_args()
    if not a.profile and not a.rom:
        ap.error("name a profile or pass --rom")
    try:
        prof = profiles.PROFILES[a.profile] if a.profile else profiles.Profile()
    except KeyError:
        ap.error(f"no profile {a.profile!r} (it is the mod's own profile_<name>.py)")
    if a.rom:
        prof = profiles.Profile()
        prof.rom, prof.mod_name = a.rom, a.name or "CustomMod"
        # an unknown mod: its own songs, character art and monster pictures from its ROM (no profile names them)
        prof.mod_media, prof.sprite_images = True, "snes"
        prof.port_maps = not a.no_maps
        prof.bind_events = prof.port_maps and not a.no_events
        for name, value in profiles.FROM_ROM.items():
            setattr(prof, name, value)
    if not prof.rom or not os.path.exists(prof.rom):
        sys.exit(f"ROM not found for profile {a.profile}: {prof.rom}")
    if a.ignore_moved:
        prof.ignore_moved = True
    main(prof)
