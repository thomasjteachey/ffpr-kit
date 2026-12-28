"""What an FF IV mod's spells, attacks, casts and items deal, as the SNES counts it: "ff4_battle"."spells" of combat.json.

The remaster counts most of it as the SNES does, but not all: the extra damage of a strong spell isn't held at 255, damage by
somebody's HP is shared out among the targets and has no luck in it, what a weapon casts is one big hit instead of several
that always land, a potion heals a set number, a monster that calls a creature deals as much as a caller. So the port says of
every row what its record on the SNES says, and the kit (PrKit/Ff4/SnesRecords.cs) counts by that. Both are held against the
ROM's own code: this file by the ROM judge (romjudge/attacks_ff4.py), the kit's by what the ROM made of the same acts
(ff4_spell_vectors.py).

    rule(record, slot=0x1D)   # {"does": "damage", "power": 4, "hit": 100}
    amount(rule, by, on, targets, level, hits, die, limit)

  does     damage, heal, drain, drain_mp, mp (gives it), own_hp (the caster's HP by `power`), max_hp (the target's), life, all_hp (all the
           caster has, and no luck in it), rest (what the target lacks), tenth (of its HP), third (of what it has),
           strike (twice the caster's attack)
  power, hit   the record's; the caster's wisdom, or with "will" its will, adds half of itself to the hit
  tries    1: one hit, evaded once; none: a quarter of that stat and one more
  hits     so many hits, and they always land: 8 of an item, a weapon's own number
  boss     it misses every boss
  least    a target that evaded all, or a boss it would miss, is still hit once
  whole    it isn't shared out among the targets
  called   a creature: a character's call counts its power eight times, not four
  fills    one target alone gets all its HP back
  full     it raises with all HP
  spares   [species ..]: its ailment never takes these kinds of monster (what kills outright)
  harmed   its ailment comes with the harm: not to who absorbs it
"""
DAMAGE, HEAL, DRAIN, DRAIN_MP, MP, OWN_HP, MAX_HP, LIFE = "damage", "heal", "drain", "drain_mp", "mp", "own_hp", "max_hp", "life"
ALL_HP, REST, TENTH, THIRD, STRIKE = "all_hp", "rest", "tenth", "third", "strike"
DOES = {0x00: DAMAGE, 0x01: DAMAGE, 0x02: HEAL, 0x04: DRAIN, 0x05: DRAIN_MP, 0x0A: LIFE, 0x14: OWN_HP, 0x15: MP, 0x17: DAMAGE, 0x18: DAMAGE,
        0x19: DAMAGE, 0x1A: DAMAGE, 0x1E: MAX_HP, 0x24: REST, 0x25: ALL_HP, 0x27: TENTH, 0x28: DAMAGE, 0x2B: STRIKE,
        0x2C: THIRD}
WILL = 0x19                                         # attacks below it go by the caster's will
CALLED = range(0x4D, 0x5E)                          # the creatures
ITEM_HITS = 8
GIVES = (REST, TENTH, THIRD)
WHOLE = (2, 6)                                      # target numbers of attacks that always take all
STRONGEST_ROLL = 255                                # the most luck adds
UNHURT = 255                                        # the magic defence of a monster that evades everything
WITH_HARM = (0x18, 0x19)                            # the effects whose routine leaves out the ailment when the damage heals
HALVED = 10                                         # what a target that takes half loses of its HP to max_hp, whatever the power


def rule(record, slot=None, hits=None, sure=False, exceptions=None, does=None, spares=((), ())):
    """The rule of an attack's record (slot: its number) or an item's (None). hits: a weapon's cast has so many. does: {effect: what}
    of the mod's own routines. spares: (the entries of the table of elements and ailments that kill, the species they don't)."""
    odd = lambda name: slot is not None and slot in (exceptions or {}).get(name, (set(), set()))[0]      # noqa: E731
    effect = record["effect"]
    out = {"does": {**DOES, **(does or {})}.get(effect), "power": record["power"], "hit": record["hit"]}
    if slot is None or hits:
        out["hits"] = hits or ITEM_HITS
    if record["splitDamage"]:                       # the effect byte's highest bit
        out["tries"] = 1
    for name, on in (("will", slot is not None and slot < WILL), ("least", sure and slot is not None),
                     ("boss", record["boss"]), ("whole", record["target"] in WHOLE),
                     ("called", slot in CALLED), ("fills", effect == 0x02 and odd("fills_one_target")), ("full", effect == 0x0A and odd("raises_to_full"))):
        if on:
            out[name] = True
    if effect in WITH_HARM:
        out["harmed"] = True
    if record["element"] in spares[0]:
        out["spares"] = list(spares[1])
    return out


def tries(r, by):
    """(chance of 99, count) of the hits"""
    if "hits" in r:
        return 99, r["hits"]
    stat = by.will if r.get("will") else by.wisdom
    rate = min(255, r["hit"] + stat // 2)
    if by.blind:
        rate //= 2
    if by.first:
        rate = rate * 5 // 4 & 0xFF
    return rate, r.get("tries") or stat // 4 + 1


def evades(r, by, on):
    """(chance, count) of the hits the target evades: never between characters"""
    if by.actor is not None and on.actor is not None:
        return 0, 0
    times, rate, defense = on.mdef
    if on.actor is None and defense == UNHURT:
        return 99, 99
    if on.blind:
        rate //= 2
    if by.first:                                    # the caster's place, not the target's
        rate = rate * 5 // 4 & 0xFF
    return rate, 0 if on.small else min(times, r.get("tries") or times)


def left(r, on, landed, evaded):
    """How many of the hits count."""
    n = 0 if r.get("boss") and on.boss else landed - evaded
    return n if n > 0 else int(r.get("least", False))


def amount(r, by, on, targets, level, hits, die, limit):
    """What so many hits do to a target, below zero: it gets so much (HP or MP); None: nothing. level: (halves the elements make of
    it, absorbed). die: 0-255, how lucky."""
    does, friends = r["does"], by.actor is not None and on.actor is not None
    if hits <= 0 or does is None:
        return None
    if does == LIFE:
        return None if on.undead else -(on.max_hp if r.get("full") else on.vitality * 5)
    if does in GIVES:
        return -{REST: on.max_hp - on.hp, TENTH: on.max_hp // 10, THIRD: on.hp // 3}[does]
    if does == ALL_HP:
        return min(by.hp, limit)
    halves, absorbed = level if does in (DAMAGE, OWN_HP, MAX_HP) else (2, False)
    power, base = r["power"], r["power"] * (8 if r.get("called") and by.actor is not None else 4)
    if does == MAX_HP and not absorbed:
        return on.max_hp // max(1, HALVED if halves < 2 else power // 2 if halves > 2 else power)
    turned = on.undead and does in (HEAL, DRAIN, DRAIN_MP)
    if does == HEAL and r.get("fills") and (targets == 1 or r.get("whole")) and not turned:
        return -(on.max_hp - on.hp)
    defense = 0 if friends else on.mdef[2]
    if does == STRIKE:
        base = by.attack[2] * 2
    if does == OWN_HP and not absorbed:
        base, defense, hits = by.hp // max(1, power), 0, 1
    n = base + (min(base // 2, STRONGEST_ROLL) * die + 127) // 255
    n = max(0, n * halves // 2 - defense)
    n = min(n * hits, 0xFFFF) // (1 if r.get("whole") else targets)
    n = max(1, min(n, limit))
    if does == DRAIN_MP:
        n = min(n, (by if turned else on).mp)
    return -n if (absorbed or does in (HEAL, MP)) != turned else n


def table(slots, records, casts=None, items=None, sure=(), exceptions=None, does=None, spares=((), ())):
    """The port's "spells": {"abilities": {row: rule}, "items": {row: rule}}. slots: {ability row: attack}; casts: {ability row:
    (attack, hits)}; items: {item row: record}; sure: ranges of the attacks that hit once at least; spares: as rule()'s."""
    lands = lambda slot: any(slot in r for r in sure)      # noqa: E731
    out = {row: rule(records[slot], slot, None, lands(slot), exceptions, does, spares) for row, slot in slots.items()}
    out.update({row: rule(records[slot], slot, hits or 1, lands(slot), exceptions, does, spares) for row, (slot, hits) in (casts or {}).items()})
    return {"abilities": {str(k): v for k, v in sorted(out.items())},
            "items": {str(k): rule(r, does=does, spares=spares) for k, r in sorted((items or {}).items())}}
