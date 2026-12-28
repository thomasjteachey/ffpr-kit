"""What a FINAL FANTASY IV SNES attack or item record does, in the Pixel Remaster's terms.

The SNES gives a spell, an enemy's attack and a consumable the same six bytes: casting time and target, power, hit rate,
one of 53 effect routines, an element/status mask, MP and four flags. The remaster says the same with a group of up to three
functions (function_group), a power, target ranges, element and condition groups. use() is that translation, learned from
vanilla's own pairs (tests/test_ff4_effects.py compiles vanilla's records and compares them with the remaster's rows), so a
mod's record is written whole instead of being guessed from the row it used to be.

    u = use(record, es, slot=14, exceptions=layout.exceptions())
    u.functions          # ((1, 2, 2, 0),): up to three (function, value1, value2, value3)
    u.columns()          # {"accuracy_rate": 100, "ability_wait": 1, ...}: the columns ability and item rows share

A function's value that names a condition group is a frozenset of condition ids here; ff4_rows.py finds or makes the group.
An effect routine the mod wrote (a number vanilla doesn't use, or one it gave another meaning) is told by the mod: `extra`
{(effect, power or None): Own(...)}. Without it use() raises Unknown, so nothing is written for it by accident.
"""
from dataclasses import dataclass

# --- the masks ------------------------------------------------------------------------------------
# status byte 1 and 2 (bit: condition). Mini, toad and pig are two conditions each on the PR: the ailment and its form.
CONDITIONS = {0x0001: 10, 0x0002: 9, 0x0004: 6, 0x0008: 15, 0x0010: 13, 0x0020: 14, 0x0040: 11, 0x0080: 5, 0x0100: 17,
              0x0200: 17, 0x0400: 22, 0x0800: 12, 0x1000: 7, 0x2000: 8, 0x4000: 21, 0x8000: 18}
FORMS = {13: 57, 14: 58, 15: 59}
KO, STONE, POISON, PARALYZE, SLOW_STONE, SAP = 5, 11, 10, 8, 17, 19
DOOM, BLINK, HASTE, SHELL, PROTECT, REFLECT, SLOW, BARRIER = 16, 23, 25, 26, 27, 28, 29, 35
STOPS = (30, 42, 43, 44)                              # the PR's Stop, by how long it lasts (condition.until_value)
VANILLA_STOPS = {10: 30, 50: 42, 100: 43, 200: 44}    # the SNES's power of each: until_value is STOP_TIME times that
STOP_TIME = 3
CURES_ALL = 76                                        # the condition group of Esuna and Remedy

ELEMENTS = {0x01: 1, 0x02: 2, 0x04: 3, 0x08: 4, 0x10: 5, 0x20: 6}   # fire, ice, lightning, dark, holy, air
EARTH = 7                                             # the PR's element that floating targets nullify
DRAINS = 0x40                                         # an element mask's "drains" (attack) or "absorbs" (gear, monster)
VERY = 0x80                                           # its "very weak" or "immune"
SPECIES = {0x01: 6, 0x02: 8, 0x04: 2, 0x08: 3, 0x10: 5, 0x20: 7, 0x40: 1, 0x80: 4}  # creature type bits

HEAL, BUFF, HARM, ESCAPE, AILMENT = 1, 2, 3, 4, 5     # ability/item system_id
LEAVES = (22,)                                        # the spell that also leaves a dungeon (Exit)
# whom the routine takes, whatever the record says: the party or the monsters' side as a whole, or itself
RENGE = {19: 2, 38: 2, 41: 2, 48: 2, 52: 5}
NOTHING = ((19, 0, 0, 0),)
POTION = 50                                           # an item's healing: its power times this


class Unknown(ValueError):
    """An effect no rule is known for."""


@dataclass
class Own:
    """A mod's own effect routine: functions as in Use; power: the row's standard_value (None: the record's)."""
    functions: tuple
    system: int
    power: object = 0
    prog: str = ""
    data: int = 0


@dataclass
class Use:
    functions: tuple
    system: int
    power: int                      # standard_value
    hit: int
    elements: frozenset             # PR attribute ids
    target: int                     # the SNES target number
    reflect: bool                   # can be reflected
    boss: bool                      # misses bosses
    wait: int
    mp: int
    item: bool = False
    prog: str = "None"
    data: int = 0
    effect: int = 0

    def renge(self, enemy=False):
        """renge_id: whom it can be aimed at. enemy: a monster's own attack (the PR picks its one target)."""
        if self.effect in RENGE:
            return RENGE[self.effect]
        one = 3 if enemy else 7
        return {0: 5, 1: 1 if enemy else 7, 2: 2, 3: 6, 4: 3, 5: one, 6: 4, 7: 6}[self.target]

    def columns(self, enemy=False):
        r = self.renge(enemy)
        return {"system_id": self.system, "standard_value": self.power, "accuracy_rate": self.hit, "renge_id": r,
                "menu_renge_id": r, "battle_renge_id": r, "invalid_reflection": int(not self.reflect)}


def conditions(status, forms=False):
    """The PR conditions of a status mask. forms: with the form conditions of mini, toad and pig (what protects or cures
    names both). Stone brings the SNES's gradual stone bits along: they are one ailment on the PR."""
    got = {c for bit, c in CONDITIONS.items() if status & bit}
    if STONE in got and not forms:
        got.discard(SLOW_STONE)
    return frozenset(got | {FORMS[c] for c in got if c in FORMS} if forms else got)


def elements(mask):
    return frozenset(a for bit, a in ELEMENTS.items() if mask & bit)


def _inflict(found, helpful):
    if not found:
        return NOTHING
    if len(found) == 1:
        return ((9, next(iter(found)), int(helpful), 0),)
    return ((10, frozenset(FORMS.get(c, c) if len(found) > 1 else c for c in found), int(helpful), 0),)


def share(power):
    """A power that divides (a third of the HP): the PR's percentage."""
    return round(100 / power) if power else 0


def stops(powers):
    """{power: PR condition} for the Stop powers a game uses, shortest first; the port writes STOP_TIME * power as the
    condition's until_value. The PR has four."""
    powers = sorted(set(powers))
    if len(powers) > len(STOPS):
        raise Unknown(f"Stop with {len(powers)} lengths ({powers}): the PR has {len(STOPS)}")
    return dict(zip(powers, STOPS))


def use(rec, es, slot=None, item=None, exceptions=None, extra=None, stops=None):
    """The Use of an attack record (slot: its number) or a consumable's (item: its id). es: attackElementStatus."""
    effect, power, target = rec["effect"], rec["power"], rec["target"]
    masks = es[rec["element"]] if rec["element"] < len(es) else {}
    status, elem = masks.get("status", 0), masks.get("element", 0)
    exc = exceptions or {}
    odd = lambda name: (slot if item is None else item) in exc.get(name, (set(), set()))[item is not None]  # noqa: E731
    is_item = item is not None
    ally = target in (0, 1, 2, 3)
    keep = 1 if is_item else 0                        # an item's functions carry 1 for ailments too
    damage = (3, 1, 30, 0) if is_item else (3, 1, 0, 0)
    u = Use((), HARM, 0, 100, elements(elem), target, not rec["noReflect"], rec["boss"], rec["castingTime"], rec["mpCost"], is_item,
            effect=effect)
    own = (extra or {}).get((effect, power)) or (extra or {}).get((effect, None))

    def done(functions, system, power=0, prog=None, data=0):
        u.functions, u.system, u.power = tuple(functions), system, power
        if prog:
            u.prog, u.data = prog, data
        return u

    if own:
        done(own.functions, own.system, power if own.power is None else own.power, own.prog, own.data)
    elif effect == 0:
        done([damage], HARM, power)
    elif effect == 1:
        done([damage] + ([] if odd("saps_undead_only") else [(9, SAP, keep, 0)]), HARM, power)
    elif effect == 2:
        if is_item:
            done([(1, 1, 2, 0)], HEAL, power * POTION)
        else:
            done([(49, 94, 9, 0)] if odd("fills_one_target") else [(1, 2, 2, 0)], HEAL, power)
    elif effect == 3:
        done([(36, 0, 0, 0)], HARM)
    elif effect == 4:
        done([(3, 1, 0, 0), (13, 1, 100, 2)], HARM, power)
    elif effect == 5:
        done([(3, 2, 0, 0), (13, 2, 100, 2)], HARM, power)
    elif effect in (6, 7):
        if effect == 7:
            status &= 0x3000                          # sleep and paralysis: the routine keeps their timer
        found = conditions(status)
        if target == 0 and found == {KO}:
            done([(16, 2, 0, 0)], HARM)               # a monster that takes itself out runs away
        else:
            done(_inflict(found, ally or is_item), BUFF if ally else HARM if found & {KO, STONE} else AILMENT)
    elif effect == 8:
        done([(9, BLINK, 1, 0)], BUFF)
    elif effect == 9:
        done([(9, c, 1, 0) for bit, c in ((0x2000, REFLECT), (0x1000, BARRIER)) if status & bit] or NOTHING, BUFF)
    elif effect == 10:
        done([(11, KO, 0, 0), (34, 2, 4, 100 if odd("raises_to_full") else 10)], HEAL)
    elif effect == 11:
        gone = conditions(~status & 0xFFFF, forms=True) - {KO}
        if odd("cures_all"):
            done([(12, CURES_ALL, 0, 0)], HEAL)
        elif len(gone) == 1:
            done([(11, next(iter(gone)), 0, 0)], HEAL)
        else:
            done([(12, gone, 0, 0)] if gone else NOTHING, HEAL)
    elif effect == 12:
        done(_inflict(conditions(status & 0x38), False), AILMENT)
    elif effect == 13:
        done([(9, PROTECT, 1, 0)], BUFF)
    elif effect == 14:
        done([(9, SHELL, 1, 0)], BUFF)
    elif effect == 15:
        done([(9, HASTE, 1, 0)] if power & 0x80 else [(9, SLOW, keep, 0)], BUFF if power & 0x80 else AILMENT)
    elif effect == 17:
        done([(9, (stops or VANILLA_STOPS)[power], keep, 0)], AILMENT)
    elif effect == 18:
        done([(50, keep, 0, 0)], AILMENT)
    elif effect == 19:
        done([(16, 2, 0, 0)], ESCAPE if slot in LEAVES else BUFF)
    elif effect == 20:
        done([(33, 1, 1, 0) if power == 1 else (33, 1, 2, share(power))], HARM)
    elif effect == 21:
        done([(1, 1, 3, 0)], HEAL, power * POTION)
    elif effect == 22:
        done([(1, 1, 2, 0), (1, 1, 3, 0)], HEAL, 9999)
    elif effect == 23:
        done([damage] * bool(power) + [(9, POISON, keep, 0)], HARM if power else AILMENT, power)
    elif effect == 24:
        done([damage, *_inflict(conditions(status), is_item)], HARM, power)
    elif effect == 25:
        done([damage, (10, frozenset({PARALYZE, SAP}), keep, 0)], HARM, power)
    elif effect == 26:
        done([(3, 1, 0, 0), (13, 7, 100, 3)], HARM, power)
    elif effect == 27:
        done([(9, KO, keep, 0)], HARM)
    elif effect == 29:
        done([(9, DOOM, 1, 0)], AILMENT)
    elif effect == 30:
        done([(33, 2, 4, share(power))], HARM)
    elif effect == 31:
        done([(9, SLOW_STONE, keep, 0)], AILMENT)
    elif effect in (32, 33, 34):
        done([(23, 0, 0, 0)], AILMENT, 0, "RAND_CONDITION", {32: 98, 33: 88, 34: 78}[effect])
    elif effect == 35:
        done([(10, frozenset({PARALYZE, SAP}), keep, 0)], AILMENT)
    elif effect == 36:
        done([(34, 2, 4, 100), (9, STONE, 0, 0)], AILMENT)
    elif effect == 37:
        done([(33, 1, 1, 0), (38, KO, 0, 0)], HARM)
    elif effect == 38:
        done([(26, 137, 0, 0), (9, KO, 0, 0)], HARM)
    elif effect == 39:
        done([(34, 2, 4, 10)], HEAL)
    elif effect in (41, 48):
        done([(23, 0, 0, 0)], HEAL, 0, "ENEMY_ARISE")
    elif effect == 42:
        done([(23, 0, 0, 0)], AILMENT, 0, "BLACK_HOLE", 87)
    elif effect == 43:
        done([(42, 10, 2, 0)], HARM)
    elif effect == 44:
        done([(34, 1, 5, 3)], HEAL)
    elif effect == 51:
        done([(41, 129, 0, 0)], HARM)
    elif effect == 52:
        done([(40, 0, 0, 0)], BUFF)                   # out of the egg
    elif effect in (45, 46, 47, 49, 50, 53, 126, 127):
        done(NOTHING, HARM)                           # the routine only shows something, or there is none
    else:
        raise Unknown(f"magic effect {effect:02X} (power {power}) is the mod's own: its rule isn't told")
    if odd("misses_floating"):
        u.elements = u.elements | {EARTH}
    if not ally and system_hits(u.system):
        u.hit = rec["hit"]
    return u


def system_hits(system):
    """Whether the PR rolls a hit for this kind of row (helpful ones always land)."""
    return system in (HARM, AILMENT)
