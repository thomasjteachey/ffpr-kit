"""The battle rules of a FINAL FANTASY IV SNES mod for the kit's FF IV battle hosts (PrKit/Ff4/Snes*.cs): the "ff4_battle"
block of the port's combat.json, in the PR's ids.

What stands in a table of the ROM is read here. What a mod wrote into its code is told by the mod: a dictionary of rules in
SNES ids, each with the bytes that prove it at its address, so another version of the ROM is noticed (port_ff4.Port(battle=...)):

    {"proof": {"21/908D": "a2 97 3a", ...},     bank/address (US 1.1) -> the bytes the rules were read from
     "hit_limit": 14999,
     "fight": {"critical_bonus": "strength", "critical_two_weapons": True, "critical_doublers": [item..],
               "fixed_items": {item: damage}, "pierce": [{"weapon": [item..], "type": creature bit, "shift": n}],
               "sure": {ability: {...}}},
     "sweeps": {ability: {"strong_from": n, "strong_jobs": [PR job..], "defense": bool, "undead_quarter": bool,
                          "spares": [creature bit..]}},
     "swings": [n..],                           a hand shows one more swing from each of these attack multipliers
     "steal": {"base", "margin", "hurt", "slots": {"held": gear, "odds": [[of 256, slot]..]},
               "mug": {"held": gear, "chance": of 256, "after": [ability..]}},
     "rewards": {"drops": {"rates": {rate in the monster's record: of 99}, "weights": [..], "twice": {"held": gear}},
                 "gil": {"held": gear}, "experience": {"held": gear}},
     "evasion": True,                           monsters evade blows and spells as their records say (the PR's never do)
     "spells": {"does": {effect: what}},        what spells, monsters' attacks, weapons' casts and items do is counted by their records on
                                                the SNES (ff4_spells.py); does: the effects of the mod's own code, as that file calls them
     "growth": {item: {"stats": ["Power"..], "add", "most"}},       an item that raises these for good, beside what its record says
     "map_grounds": True,                       every fight has the background of the map it is on, not of its party
     "magnetic_while": switch,                  the maps the ROM calls magnetic stop who wears metal while this event switch is on
     "blows": True,                             a monster's plain blow has the elements and statuses of its record
     "mixed": {battle: {"monsters": [SNES monster..], "carries": n, "strong": (of, from, index)}},
                                                a battle whose monsters take the script and the counters of any of these, carry one of
                                                the first n rows of the item table, and `of` times in `from` have one of their three
                                                triples from the attack/defence table's row `index`
     "late": {battle: ticks},                   the monsters begin, the party's first turns come so many timer ticks later
     "opening": [{"attack": slot, "who": PR character, "job": PR job, "chance": of 256, "when": switch, "off": [PR condition type..]}],
     "tally": {"word", "won", "ran", "least", "most", "attack": {item: 1 or -1}},      weapons as strong as the count of fights won
     "scan_entries": {"never": [monster..], "says": battle message},      a scan puts the monster into the bestiary and says so
     "pass_turn": {"command", "ability"},       X in the command window: the turn goes by with this ability, one that does nothing
     "any_gear": {"worn": [item..], "who": [{"character", "when"}], "users": {item: [PR character..]}},      who may equip and use
                                                anything, and an item the PR gives to some alone, for these too
     "forms": {"guarded": [battle..], "through": {"items": [item..], "attacks": [slot..]}},     monsters that hide at first, come, change or can't be touched, as the
                                                ROM's formations and attacks have it; the battles that begin so and what works all the same
     "rows": function(BattleRows) -> {..}}      the mod's own rows (ff4_battle_rows.py); what it gives back is laid over the
                                                settings, in the PR's ids

Items are SNES item ids, battles the ROM's numbers, creature bits the SNES's (0x80 = the undead); abilities are the PR's (the commands' own rows). gear:
[item..], or {PR equip slot: [item..]} for a piece that counts in that place alone.
"""
import re
from collections import Counter

import ff4_effects as FX
import ff4_spells as SP
from ff4_battle_rows import PAIR, PAIR_GROUP, SURE, BattleRows

def rom_bytes(data, where, n):
    """n bytes at "bank/address" of a LoROM image."""
    bank, addr = (int(x, 16) for x in where.split("/"))
    at = (bank & 0x7F) * 0x8000 + (addr & 0x7FFF)
    return bytes(data[at:at + n])


def proven(data, proof):
    """The addresses whose bytes aren't the ones the rules were read from."""
    wrong = []
    for where, text in proof.items():
        want = bytes.fromhex(text)
        if rom_bytes(data, where, len(want)) != want:
            wrong.append(where)
    return wrong


def species_of_bits(port):
    """{SNES creature bit: PR species id}, learned from vanilla's monsters with one bit and one species."""
    groups = {}
    for row in port.gd.table("species_group").rows.values():
        groups.setdefault(int(row["group_id"]), set()).add(int(row["species_id"]))
    votes = {}
    pr = port.gd.table("monster").rows
    for m in port.van.monsters():
        bits = m.props["creatureType"]
        pid = port.idm.monster(m.id)
        if not bits or bits & (bits - 1) or pid not in pr:
            continue
        kinds = groups.get(int(pr[pid]["species"]), set())
        if len(kinds) == 1:
            votes.setdefault(bits, Counter())[next(iter(kinds))] += 1
    return {bit: c.most_common(1)[0][0] for bit, c in votes.items()}


def critical_rates(port):
    """{PR character_status id: the critical rate of the character's start record}."""
    out = {}
    for i, c in enumerate(port.mod.characters()):
        pid = port.idm.character(i)
        if pid is not None:
            out[str(pid)] = port.mod.data[port.mod.img.offsets("CharProp")[i][0] + 20]
    return out


def laid_over(base, more):
    """base with more's values, dictionaries joined."""
    out = dict(base)
    for k, v in more.items():
        out[k] = laid_over(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def drop_rate(monster):
    """The two bits of a monster's record that say how often it leaves something, and guard what it carries (3: always)."""
    return monster.drop_rate


ATTACKS, RECORD = 0xC0, 6


def attack_records(data, rip):
    """The six bytes of every attack: time and targets, power, hit rate (80: not on bosses), effect (80: one hit), element, MP."""
    at = rip.span("attackProperties")[0]
    return [bytes(data[at + RECORD * k:at + RECORD * (k + 1)]) for k in range(ATTACKS)]


def attack_rows(port, copies=None):
    """{PR ability: the SNES attack it is}, with the rows made for spell lists, weapons and commands."""
    out = {port.spell_row(slot): slot for slot in range(ATTACKS)}
    out.update({row: slot for (_, slot), row in getattr(port, "learned_ids", {}).items()})
    casts = getattr(port, "cast_ids", {})
    out.update({casts[i.id]: i.equip["spellCast"] for i in port.mod.items() if i.id in casts})
    out.update(copies or {})
    out.pop(None, None)
    return out


def monsters_of(port):
    """[(monster, PR row)]: a monster met in its egg has a second row (ff4_rows.egg_row)."""
    eggs = getattr(port, "eggs", {})
    return [(m, row) for m in port.mod.monsters() for row in (port.monster_row(m.id), eggs.get(m.id)) if row]


def rates_loaded(data):
    """(against blows, against magic): whether the game puts a monster's evasion rate where its calculator reads it. The
    original writes the defence over it (03/90D3), so that its monsters evade nothing until a script gives one another
    defence, and no magic even then. A mod may have mended that."""
    out = []
    for times, rate in ((0x28, 0x29), (0x22, 0x23)):        # $291C.. holds the triple: times, rate, defence
        at = data.find(bytes.fromhex("AD1C299D") + bytes([times, 0x20]) + bytes.fromhex("AD1D299D"))
        if at < 0:
            raise ValueError("the routine that loads a monster's defence isn't the original's")
        out.append(data[at + 10] == rate)
    return tuple(out)


def spared(data):
    """(by blows, by spells): the creature bits of the monsters that nothing kills outright. The original asks for them in two
    places (03/CB4F, 03/D51A): blows spare the undead and the machines, spells the spirits too."""
    out = []
    for asks in (rb"\xad\x08\x39\x10.\xad\x40\x27\x29(.)\xf0.\x9c\x08\x39", rb"\xad\xa3\x28\x10.\xad\x40\x27\x29(.)\xf0"):
        found = {m[1][0] for m in re.finditer(asks, data, re.S)}
        if len(found) != 1:
            raise ValueError("the routine that kills outright isn't the original's")
        out.append(found.pop())
    return tuple(out)


def evasion(port, copies, sure=SURE):
    """How the monsters evade, and which spells ask for it only once or land once whatever they do. "by_wisdom": rows of white
    magic that are another attack on the SNES, one that goes by wisdom, not will."""
    records, rows = attack_records(port.mod.data, port.mod.rip), attack_rows(port, copies)
    blows, magic = rates_loaded(port.mod.data)
    monsters = {row: [m.defense[0], m.defense[1] * blows, m.magic_defense[0], m.magic_defense[1] * magic] for m, row in monsters_of(port)}
    return {"monsters": {str(row): v for row, v in sorted(monsters.items())},
            "by_wisdom": sorted(row for row, slot in rows.items() if slot >= WHITE_END and str(port.mm.table("ability").rows[row]["type_id"]) == "1"),
            "one_try": sorted(row for row, slot in rows.items() if records[slot][3] & 0x80),
            "sure_spells": sorted(row for row, slot in rows.items() if any(slot in r for r in sure)),
            "boss_once": sorted(row for row, slot in rows.items() if any(slot in r for r in sure) and records[slot][2] & 0x80)}


DEALS, TWICE_THE_ATTACK = (3, 1, 0, 0), 42            # functions: a spell's number; the remaster's own for a blow of twice the attack


def spells(port, rows, r, sure, mine, apart=()):
    """What every ability and item of the port does, by its record on the SNES. mine: {ability: rule} of the mod's own rows, apart:
    the items another rule answers for. A copy with a power or a hit rate of its own keeps them. A row that lands on a boss too
    is let at bosses, where its rule says what comes of it."""
    records, items = {s.id: s.props for s in port.mod.spells()}, {i.id: i for i in port.mod.items()}
    slots, t = attack_rows(port, rows.copies), port.mm.table("ability")
    casts = {row: (items[i].equip["spellCast"], items[i].spell_power) for i, row in getattr(port, "cast_ids", {}).items() if i in items}
    uses = {row[1]: items[i].use for i, row in port.idm.items.items() if row and row[0] == "item" and i in items and items[i].use and i not in apart}
    kill = [i for i, e in enumerate(port.mod.img.read("attackElementStatus")) if FX.KO in FX.conditions(e["status"])]
    safe = sorted(FX.SPECIES[b] for b in FX.SPECIES if b & spared(port.mod.data)[1])
    out = SP.table(slots, records, casts, uses, sure, port.mod.layout.exceptions(), r.get("does"), (kill, safe))
    number = lambda row, column: int(t.rows[row][column] or 0)      # noqa: E731
    for row, slot in rows.copies.items():
        base, rule = port.spell_row(slot), out["abilities"][str(row)]
        for column, name in (("standard_value", "power"), ("accuracy_rate", "hit")):
            if number(row, column) != number(base, column):
                rule[name] = number(row, column)
    out["abilities"].update({str(row): rule for row, rule in mine.items()})
    for row, rule in out["abilities"].items():
        if rule.get("least") and rule.get("boss"):
            t.set(int(row), "invalid_boss", 0)
        if rule["does"] == SP.STRIKE:
            group = port.mm.table("function_group").rows[number(int(row), "battle_function_group_id")]
            has = [tuple(int(group[f"function{k}_{c}"] or 0) for c in ("id", "value1", "value2", "value3")) for k in (1, 2, 3)]
            if any(f[0] == TWICE_THE_ATTACK for f in has):
                t.set(int(row), "battle_function_group_id", rows.function_group(*(DEALS if f[0] == TWICE_THE_ATTACK else f for f in has if f[0])))
    return out


WHITE_END = 0x19                                        # the attacks before it go by the caster's will, all others by the wisdom (03/CEB7)


GUARDS = ((0x1D859, 27), (0x1D87D, 26))                # what raises the defence and the magic defence: the PR's Protect and Shell


def unraised(port):
    """{battle: [condition]}: where Protect and Shell take but leave the numbers as they are: both ask for one battle by its low
    byte, with any high byte but 0 (03/D859, 03/D87D)."""
    out = {}
    for at, condition in GUARDS:
        code = port.mod.data[at:at + 11]                # lda $1800, cmp #n, bne add, lda $1801, bne past it
        if code[:4] + code[5:] == bytes.fromhex("AD0018C9D005AD0118D0"):
            out.setdefault(str(party(0x100 | code[4])), []).append(condition)
    return out


def opposites(port):
    """The elements armor plays against each other, as the remaster's attributes: who is kept from one is weak to the other."""
    masks = port.mod.data.find(bytes.fromhex("29124A85AAA5A929090A05AA60"))       # 03/9DA8: 12 a bit down, 09 a bit up
    if masks < 0:
        raise ValueError("the routine that finds the opposite elements isn't the original's")
    return [[min(FX.elements(a)), min(FX.elements(b))] for a, b in ((0x01, 0x02), (0x08, 0x10))]


def arms(port):
    """Who fights with his fists, and what they add to twice the level and a quarter of the strength (03/9B0D, 03/9C9F)."""
    code = port.mod.data
    asks = code[0x19B0B:0x19B0F]                       # and #$0f, cmp #class
    if asks[:3] != bytes.fromhex("290FC9"):
        raise ValueError("the routine that finds the fist fighter isn't the original's")
    sums = code[0x19C9F:0x19CA8]
    if sums[:4] == bytes.fromhex("AD65390A") and sums[7] == 0x69:       # lda level, asl, clc, adc strength/4, adc #n
        bonus = sums[8]
    elif sums[0] == sums[5] == 0x22:                   # jsl twice the level; clc; jsl adc strength/4, bcc, .., adc #n
        at = lambda b: (b[2] & 0x7F) << 15 | (int.from_bytes(b[:2], "little") & 0x7FFF)
        level, more = at(sums[1:4]), at(sums[6:9])
        if code[level:level + 4] != bytes.fromhex("AD65390A") or code[more:more + 2] != bytes.fromhex("65AA") or code[more + 7] != 0x69:
            raise ValueError("the fist fighter's attack isn't twice his level, a quarter of his strength and a number")
        bonus = code[more + 8]
    else:
        raise ValueError("the fist fighter's attack isn't the original's sum")
    return {"fists": [port.job_bits()[asks[3]]], "fist_bonus": bonus}


HELPS = (0x04, 0x05, 0x06, 0x08, 0x09, 0x0A, 0x13, 0x14)    # Blink, Armor, Shell, Fast, Berserk, Wall, both Lifes: a hit rate of 100 in the remaster


def fallible(port):
    """The spells the remaster made certain get the hit rate of the ROM back (Armor, Shell and the Lifes have one try at
    theirs and half the caster's mind). Not the copies that weapons and commands cast."""
    records, table = attack_records(port.mod.data, port.mod.rip), port.mm.table("ability")
    own = [(port.spell_row(slot), slot) for slot in HELPS] + [(row, slot) for (_, slot), row in getattr(port, "learned_ids", {}).items()]
    for row, slot in own:
        if row and slot in HELPS and int(table.rows[row]["accuracy_rate"]) == 100:
            table.set(row, "accuracy_rate", records[slot][2] & 0x7F)


FIGHT, DRAINS = 1, (13, 5, 100, 1)                    # the PR's plain blow; the function of a weapon that drains


def blows(port, rows):
    """({PR monster: {"elements", "conditions"}}: what its plain blow carries, which the PR has no use for in its own columns, and
    "weak", "very_weak": what a blow finds weak though the monster resists it (the row has the answer a spell gets);
    {PR monster: ability}: the blow of one that takes the HP for itself)."""
    carried, fights, drain = {}, {}, None
    for m, row in monsters_of(port):
        elements, conditions = FX.elements(m.props["attackElements"]), FX.conditions(m.props["attackStatus"])
        if elements or conditions:
            carried[str(row)] = {"elements": sorted(elements), "conditions": sorted(conditions)}
        both = sorted(set(FX.elements(m.props["weakElements"])) & set(FX.elements(m.props["strongElements"])))
        if both:
            carried.setdefault(str(row), {})["very_weak" if m.props["weakElements"] & FX.VERY else "weak"] = both
        if m.props["attackElements"] & FX.DRAINS:
            drain = drain or rows.ability(FIGHT, "", battle_function_group_id=rows.function_group((2,), DRAINS))
            fights[str(row)] = drain
    return carried, fights


BLOW, MAGIC, CALL = 0xC0, 0xC2, 0xC4                  # what a monster is told of the act that struck it (+ the command)
LATER = {0x06: 0x1E, 0x0D: 0x1F, PAIR: 0x20}          # commands whose act comes later: the landing, the strike, the pair's spell
CALLED = (range(0x31, 0x40),)                         # the attacks that are told as a call (US game, 03/CD1B)


def struck(port, rows, weapons=(), called=CALLED):
    """The dialect's "struck": {PR ability: [command, elements]}, 0 for what a weapon casts (it belongs to its blow), and
    "struck_items": {PR item row: elements}."""
    masks, records = port.mod.img.read("attackElementStatus"), attack_records(port.mod.data, port.mod.rip)
    slots = attack_rows(port, rows.copies)

    def elements(slot):
        n = records[slot][4] & 0x7F
        return masks[n].get("element", 0) if n < len(masks) else 0

    out = {row: CALL if any(s in r for r in called) else MAGIC for row, s in slots.items()}
    commands = port.mm.table("command").rows
    for code, pr in rows.commands.items():
        if code <= 0x04:                              # Fight, Item and the three lists
            continue
        for command in pr.values() if isinstance(pr, dict) else (pr,):
            own = int(commands[command]["ability_id"] or 0)
            for row, number in [(own, code), *((a, LATER.get(code, code)) for a in rows.brings(own, *([PAIR_GROUP] if code == PAIR else ())))]:
                if out.get(row) != CALL:
                    out[row] = BLOW + number
    out.update({row: BLOW + number for row, number in rows.struck_by.items()})
    out.update(dict.fromkeys(weapons, 0))
    items = [(port.idm.item(i.id), i) for i in port.mod.items() if i.use]
    return {"struck": {str(row): [c, elements(slots[row]) if row in slots else 0] for row, c in sorted(out.items()) if row},
            "struck_items": {str(at[1]): i.element_status.get("element", 0) for at, i in items if at and at[0] == "item"}}


def mixed(port, rules):
    """{PR party: what its monsters are put together from}."""
    monsters, out = port.mod.monsters(), {}
    items = port.mod.img.read("monsterItems")
    triples = port.mod.img.read("monsterAttackDefense")
    for battle, r in rules.items():
        of = [monsters[i].props for i in r["monsters"]]
        carries = [[port.content_of_item(row.get(f"drop{k}", 255)) or 0 for k in (1, 2, 3, 4)] for row in items[:r["carries"]]]
        times, odds, index = r["strong"]
        t = triples[index]
        out[str(party(battle))] = {"scripts": [p["script"] for p in of], "counters": [p["counter"] for p in of if p["counter"]],
                                   "carries": carries, "strong": [times, odds, [t["multiplier"], t["percent"], t["base"]]]}
    return out


def party(battle):
    """The PR's monster_party of a battle of the ROM."""
    return battle + 1


def tally(port, r):
    """combat.json's "battle_tally": the weapons as PR rows."""
    out = {}
    for item, sign in r["attack"].items():
        row = port.idm.item(item)
        if not row or row[0] != "weapon":
            port.skip(f"battle rules: item {item:02X}, as strong as the battles won, is no PR weapon")
        else:
            out[str(row[1])] = sign
    return {**r, "attack": out}


def settings(port, rules):
    """combat.json's part of the battle: {"ff4_battle": ..[, "switch_rows": .., "command_lists": ..]}, {} when the mod names no
    battle rules."""
    if not rules:
        return {}
    wrong = proven(port.mod.data, rules.get("proof", {}))
    if wrong:
        raise ValueError(f"the mod's battle rules were read from another version of its ROM: {', '.join(wrong)} differ")
    species = species_of_bits(port)

    def items(ids):
        found = [port.content_of_item(i) for i in ids]
        for i, c in zip(ids, found):
            if not c:
                port.skip(f"battle rules: item {i:02X} has no PR row")
        return sorted({c for c in found if c})

    def kinds(bits):
        return sorted(species[b] for b in bits if b in species)

    out = {}
    if rules.get("helpers"):
        import ff4_helpers
        out["helpers"] = ff4_helpers.settings(port, rules["helpers"])
    if rules.get("hit_limit"):
        out["hit_limit"] = rules["hit_limit"]
    if rules.get("fight") is not None:
        r = rules["fight"]
        fight = {"critical_rates": critical_rates(port)}
        for key in ("critical_bonus", "critical_two_weapons"):
            if r.get(key):
                fight[key] = r[key]
        if r.get("critical_doublers"):
            fight["critical_doublers"] = items(r["critical_doublers"])
        if r.get("fixed_items"):
            fight["fixed_items"] = {str(c): n for i, n in r["fixed_items"].items() for c in items([i])}
        if r.get("pierce"):
            fight["pierce"] = [{"weapon": items(p["weapon"]), "species": (kinds([p["type"]]) or [0])[0], "shift": p["shift"]}
                               for p in r["pierce"]]
        if r.get("sure"):
            fight["sure"] = {str(k): v for k, v in r["sure"].items()}
        out["fight"] = fight
    if rules.get("sweeps"):
        out["sweeps"] = {str(k): {**v, "spares": kinds(v.get("spares", ()))} for k, v in rules["sweeps"].items()}

    def gear(of):
        return {**of, "held": {str(slot): items(ids) for slot, ids in of["held"].items()} if isinstance(of["held"], dict) else items(of["held"])}

    monsters = [(row, drop_rate(m)) for m, row in monsters_of(port)]
    if rules.get("swings"):
        out["swings"] = rules["swings"]
    if rules.get("steal"):
        r = rules["steal"]
        out["steal"] = {**r, "nothing": sorted({row for row, rate in monsters if rate == 3}),
                        **{k: gear(r[k]) for k in ("slots", "mug") if k in r}}
    if rules.get("rewards"):
        r = rules["rewards"]
        out["rewards"] = {k: gear(r[k]) for k in ("gil", "experience") if k in r}
        if "drops" in r:
            d = r["drops"]
            out["rewards"]["drops"] = {**d, "rates": {str(row): d["rates"][rate] for row, rate in monsters}, "twice": gear(d["twice"])}
    if rules.get("mixed"):
        out["mixed"] = mixed(port, rules["mixed"])
    if rules.get("late"):
        out["late"] = {str(party(battle)): ticks for battle, ticks in rules["late"].items()}
    if rules.get("opening"):
        out["opening"] = [{"ability": port.spell_row(o["attack"]), **{k: v for k, v in o.items() if k != "attack"}} for o in rules["opening"]]
    if rules.get("growth"):
        out["growth"] = {str(c): v for i, v in rules["growth"].items() for c in items([i])}
    if "magnetic_while" in rules:
        out["magnetism"] = {"maps": [m for m, raw in enumerate(port.mod.img.records("mapProperties")) if raw[0] & 0x80], "while": rules["magnetic_while"]}
    if rules.get("map_grounds"):
        grounds = ((m, port.map_background(m)) for m in range(len(port.mod.img.records("mapProperties"))))
        out["grounds"] = {str(m): g for m, g in grounds if g}
    if rules.get("pass_turn"):
        out["pass_turn"] = rules["pass_turn"]
    result = {"ff4_battle": out}
    if rules.get("tally"):
        result["battle_tally"] = tally(port, rules["tally"])
    if rules.get("scan_entries"):
        r = rules["scan_entries"]
        result["scan_entries"] = {"never": sorted(row for m, row in monsters_of(port) if m.id in r.get("never", ())),
                                  "says": port.key("BMSG", r["says"])}
    if rules.get("wide_numbers"):
        result["wide_numbers"] = True
    if rules.get("any_gear"):
        r = rules["any_gear"]
        users = {port.idm.item(i): who for i, who in r.get("users", {}).items()}
        result["any_gear"] = {**r, "worn": items(r["worn"]), "users": {str(row[1]): who for row, who in users.items() if row and row[0] == "item"}}
    if any(b.get("lose_on") for b in getattr(port, "battles", {}).values()):
        result["lost_fights"] = True
    rows = BattleRows(port, rules.get("sure_attacks", SURE))
    if rules.get("hit_limit"):          # the calculator's own limit is the host's (SnesHitLimit), the applied number's this row's
        constants = rows.table("game_constant_int")
        rows.set("game_constant_int", next(i for i, r in constants.rows.items() if r["key_name"] == "MAX_HIT_VALUE"), value1=rules["hit_limit"])
    if rules.get("rows"):
        result["ff4_battle"] = laid_over(out, rows.of(rules["rows"]))
        if rows.switches:
            result["switch_rows"] = rows.switches
        result["command_lists"] = {"by_job": rows.by_job}
    if rules.get("auto"):
        from ff4_battle_forms import autos
        result["ff4_battle"]["auto"] = autos(port, rows, rules["auto"])
    if rules.get("spells") is not None:            # (before the hit rates change: a copy with one of its own is told by it)
        fight, mine = rules.get("fight") or {}, (result["ff4_battle"].pop("spells", None) or {}).get("abilities", {})
        out = spells(port, rows, rules["spells"], rules.get("sure_attacks", SURE), mine, fight.get("fixed_items", ()))
        for row in result["ff4_battle"].get("acts", {}).get("own_hp", {}):      # these have a rule already
            out["abilities"].pop(row, None)
        result["ff4_battle"]["spells"] = out
    if rules.get("evasion"):
        fallible(port)
        result["ff4_battle"]["opposites"] = opposites(port)
        result["ff4_battle"]["arms"] = arms(port)
        result["ff4_battle"]["unraised"] = unraised(port)
        result["ff4_battle"].update(evasion(port, rows.copies, rules.get("sure_attacks", SURE)))
    port.copies = dict(rows.copies)
    if rules.get("blows"):
        result["ff4_battle"]["blows"], own = blows(port, rows)
        if getattr(port, "ai_package", None):
            port.ai_package["dialect"]["fights"] = own
    if rules.get("forms") is not None:
        from ff4_battle_forms import forms
        result["ff4_battle"]["forms"] = forms(port, rows, rules["forms"])
    if rules.get("arrivals"):
        result["ff4_battle"]["arrivals"] = {str(party(b)): {**a, "by": sorted(row for slot in a["by"] for row in rows.rows_of(slot))}
                                            for b, a in rules["arrivals"].items()}
    import ff4_helpers
    result["ff4_battle"]["held"] = {str(party(b)): [ff4_helpers.SHOWS[a] for a in by] for b, by in ff4_helpers.held(port.mod.img.data).items()}
    if getattr(port, "ai_package", None):
        weapons = result["ff4_battle"].get("acts", {}).get("casts", {}).get("weapons", {})
        port.ai_package["dialect"].update(struck(port, rows, {w["ability"] for w in weapons.values()}, rules.get("called", CALLED)))
    return result
