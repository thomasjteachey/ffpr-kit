"""What the FF IV Pixel Remaster makes of an ability or item row: its own battle arithmetic, for the ROM judge to compare.

    r = Remaster(table, combat)                # the port's tables, and its combat.json (None: the plain game)
    r.act(r.ability(33), Act(..), die=128)     # -> Said(number, own, mp, rolls, conditions, unknown)

Written from the game's code (GameAssembly.dll): Last.Battle.ClacExecuteFF4.MagicExecution, which healing uses too,
Last.Systems.CalcControllerProvider, and the functions of a row in Last.Battle.Function. The units and dice are the
judge's (ff4.py): every hit lands, and what a hit's chance was is said beside the numbers.

The kit's hooks (PrKit/Ff4) come on top when the port names them in "ff4_battle": SnesHitLimit, SnesMonsters (monsters
evade), SnesActs (own_hp, by_stat), SnesFight (fixed_items), SnesSalve and SnesRecords (the SNES's arithmetic where the
game's is another: ff4_spells.py).
"""
from collections import namedtuple
from math import comb

import ff4_effects as FX
import ff4_spells as SP

from .ff4 import ODDS

LIMIT = 9999
WHITE, CREATURE = 1, 9                       # ability type_id: goes by the spirit; its power counts eight times, not four
ALL_ALLIES, ALL_FOES = 2, 4                  # ranges whose damage isn't shared out
ITEM_HITS = 8
BLIND = 1                                    # its bit in the SNES's status bytes
NOTHING = (19, 0)                            # functions that do nothing
CERTAIN = 100                                # an ability's rate: no roll
DRAWS = 46                                   # brings another ability: one of a random group's
RECOVERY, MAGIC, STATUS, STATUSES, CURE, CURES, ABSORB, ESCAPE, UNIQUE = 1, 3, 9, 10, 11, 12, 13, 16, 23
OF_BASE, FILLS, ONE_DIGIT, OWN_STATUS, BY_NUMBER, OF_STAT = 33, 34, 36, 38, 49, 42
QUIET = {4, 5, 6, 7, 15, 18, 19, 21, 22, 25, 26, 27, 28, 29, 35, 40, 41, 43, 50, 60, 72, 73}     # no number, no status told here
HALF, TWICE, FOUR_TIMES, NONE, ABSORBS = 2, 1, 0x191, 0x192, 4     # what a target does with an element

RANDOM_AILMENT, GETS_UP = "RAND_CONDITION", "ENEMY_ARISE"      # of a UNIQUE one's programs (ClacExecuteFF4.UniqueExection)

Rolls = namedtuple("Rolls", "hits evades least most")
# rolls: None when nothing is rolled; conditions: the ailments and helps it leaves (condition ids), at a chance; one_of: it leaves
# one of these instead, each as often
Said = namedtuple("Said", "number own mp rolls conditions chance unknown one_of", defaults=(None, None, False, None, frozenset(), 1.0, None, None))
Row = namedtuple("Row", "id kind power hit elements range functions school boss item program")


class Remaster:
    def __init__(self, table, combat=None):
        self.abilities, self.items, self.table = table("ability"), table("item"), table
        self.groups, self.sets = {}, {}
        for r in table("attribute_group").values():
            self.groups.setdefault(int(r["group_id"]), set()).add(int(r["attribute_id"]))
        for r in table("condition_group").values():
            self.sets.setdefault(int(r["group_id"]), set()).add(int(r["condition_id"]))
        self.functions = table("function_group")
        self.drawn = table("ability_random_group")
        self.battle = (combat or {}).get("ff4_battle") or {}
        self.limit = self.battle.get("hit_limit") or LIMIT
        self.once, self.sure, self.boss_once = (set(self.battle.get(k) or ()) for k in ("one_try", "sure_spells", "boss_once"))
        spells = self.battle.get("spells") or {}
        self.rules = {(kind, int(row)): r for kind, rows in (("spell", "abilities"), ("gear", "abilities"), ("item", "items"))
                      for row, r in (spells.get(rows) or {}).items()}
        acts = self.battle.get("acts") or {}
        self.own_hp = {int(k): v for k, v in (acts.get("own_hp") or {}).items()}
        self.by_stat = {int(k): v for k, v in (acts.get("by_stat") or {}).items()}
        self.instead = {int(r["ability"]): int(r["act"]) for r in acts.get("instead") or () if r.get("boss")}
        self.fixed = {int(k): v for k, v in ((self.battle.get("fight") or {}).get("fixed_items") or {}).items()}

    # --- rows -------------------------------------------------------------------------------------
    def group(self, k):
        g = self.functions.get(int(k or 0)) or {}
        out = []
        for i in (1, 2, 3):
            f = tuple(int(g.get(f"function{i}_{c}") or 0) for c in ("id", "value1", "value2", "value3"))
            if f[0]:
                out.append(f)
        return tuple(out)

    def _row(self, i, r, kind, content=None):
        n = lambda c: int(r.get(c) or 0)      # noqa: E731
        element = n("attribute_group_id") if "attribute_group_id" in r else 0
        return Row(i, kind, n("standard_value"), n("accuracy_rate"), frozenset(self.groups.get(element) or ({n("attribute_id")} if n("attribute_id") else ())),
                   n("battle_renge_id"), self.group(r["battle_function_group_id"]), n("type_id"), bool(n("invalid_boss")), content,
                   (r.get("process_prog"), n("data_a")))

    def ability(self, i, kind="spell"):
        """kind: "spell", or "gear" for what a piece of gear casts when it is used as an item."""
        return self._row(i, self.abilities[i], kind)

    def draws(self, i):
        """The abilities a row brings one of, by chance."""
        groups = {f[1] for f in self.ability(i).functions if f[0] == DRAWS}
        return [int(r["ability_id"]) for r in self.drawn.values() if int(r["group_id"]) in groups]

    def item(self, i, content):
        return self._row(i, self.items[i], "item", content)

    def salve(self, used):
        """Salve with this content used up: it works like the item its rule names, on everyone; None without such a rule."""
        r = self.battle.get("salve") or {}
        like = (r.get("heals") or {}).get(str(used))
        if like is None:
            return None
        i = int(self.table("content")[like]["type_value"])
        if ("item", i) in self.rules and r.get("hits"):
            self.rules["salve", i] = {**self.rules["item", i], "hits": r["hits"], "among": r.get("among")}
        return self._row(i, self.items[i], "salve", like)

    # --- the arithmetic ---------------------------------------------------------------------------
    @staticmethod
    def level(row, on):
        """How many halves an element makes of the damage (2: as it is) and whether it heals."""
        has = set()
        for bit, e in FX.ELEMENTS.items():
            if e not in row.elements:
                continue
            if on.immune & bit:
                has.add(ABSORBS if on.immune & 0x40 else NONE)
            elif on.strong & bit:
                has.add(ABSORBS if on.strong & 0x40 else HALF)
            elif on.weak & bit:
                has.add(FOUR_TIMES if on.weak & 0x80 else TWICE)
        if NONE in has:
            return 0, False
        if HALF in has:
            return 1, False
        if ABSORBS in has:
            return 2, True
        return (8 if FOUR_TIMES in has else 4 if TWICE in has else 2), False

    def rolls(self, row, a):
        """Rolls: ((chance, count) of the hits, (chance, count) of those evaded, least, most): what is left of the hits is `least`
        at least, and `most` at most (None: no such rule)."""
        by, on = a.by, a.on
        r = self.rules.get((row.kind, row.id))
        if r:
            once = r.get("boss") and on.boss
            least = int(r.get("least", False))
            return Rolls(SP.tries(r, by), SP.evades(r, by, on), least, least if once else None)
        own = self.by_stat.get(row.id) if row.kind == "spell" and by.actor is not None else None
        will = own == "Spirit" if own else by.actor is not None and row.school == WHITE
        stat = by.will if will else by.wisdom
        rate = min(255, row.hit + stat // 2)
        if not own:
            if BLIND in by.states:
                rate //= 2
            if by.first:
                rate = min(255, rate * 5 // 4)
        count = 1 if row.kind == "gear" else ITEM_HITS if row.kind == "item" else stat // 4 + 1
        evades, least, most = (0, 0), 0, None
        if (by.actor is None) != (on.actor is None):
            times, chance, _ = on.mdef
            if on.actor is not None:                          # the game's own rule
                if BLIND in on.states:
                    chance //= 2
                if on.first:
                    chance = min(255, chance * 5 // 4)
                evades = (chance, times)
            elif self.battle.get("monsters"):                 # SnesMonsters.Left
                if BLIND in on.states:
                    chance //= 2
                if by.first:
                    chance = chance * 5 // 4 & 0xFF
                once = row.kind != "item"
                if times and once and row.id in self.once:
                    times = 1
                evades = (chance, times)
                least = int(once and row.id in self.sure)
                if on.boss and once and row.id in self.boss_once:
                    evades, least, most = (0, 0), 1, 1
        return Rolls((rate, count), evades, least, most)

    def left(self, row, a, one=False):
        """How many hits are left when all of them land and all that can be evaded are. one: a number that comes only once."""
        (rate, count), (chance, times), least, most = self.rolls(row, a)
        evaded = times if chance else 0
        if one and a.on.actor is not None:
            return min(1, max(count - evaded, least))
        n = (1 if one else count) - evaded                    # SnesMonsters.Left counts from the hits the game says it had
        return min(max(n, least), n if most is None else most)

    def ailment(self, row, a, f):
        """How often an ailment takes (AddConditionExection): one try, and one of a character's to evade it. A single one always
        goes by the intellect and forgets who stands first."""
        rule, on = self.rules.get((row.kind, row.id)), a.on
        if rule and (rule.get("boss") and on.boss and not rule.get("least") or rule.get("harmed") and self.level(row, on)[1]
                     or on.actor is None and any(on.kinds & b for b, s in FX.SPECIES.items() if s in rule.get("spares", ()))):
            return 0.0
        if f[2] == 1 and (row.kind == "item" or row.hit >= CERTAIN):
            return 1.0                          # nothing is rolled for it (SnesSpells.Fixed_Postfix rolls for the others)
        if rule:
            return lands(self.rolls(row, a))[1]
        by, on, several = a.by, a.on, f[0] == STATUSES
        stat = by.will if several and by.actor is not None and row.school == WHITE else by.wisdom
        rate = min(255, row.hit + stat // 2) // (2 if BLIND in by.states else 1)
        if several and by.first:
            rate = min(255, rate * 5 // 4)
        takes = 1 - (1 - odds(rate)) ** (ITEM_HITS if several and row.kind == "item" else 1)
        times, chance, _ = on.mdef
        if BLIND in on.states:
            chance //= 2
        if on.actor is not None:
            return takes * (1 - odds(min(255, chance * 5 // 4) if several and on.first else chance)) if by.actor is None else takes
        if not self.battle.get("monsters") or not times:
            return takes
        once, item = row.id in self.once, row.kind == "item"  # SnesMonsters.Status_Postfix: the hits are rolled again, one at least
        stat = by.will if by.actor is not None and row.school == WHITE else by.wisdom
        tries = ITEM_HITS if item else 1 if once else stat // 4 + 1
        hits = [p for p in spread(ODDS if item or once else min(255, row.hit + stat // 2), tries)]
        hits[1:2] = [hits[0] + hits[1]]
        if on.boss and row.id in self.boss_once or row.id in self.sure and not item:
            return takes
        chance = chance * 5 // 4 & 0xFF if by.first else chance
        evaded = spread(chance, 1 if row.id in self.once else times)
        return takes * sum(p * q for n, p in enumerate(hits) if n for k, q in enumerate(evaded) if n > k)

    def _amount(self, row, a, die, base, fixed):
        """The game's MagicExecution, every hit landing: below zero when it heals, None when all of it is evaded."""
        on, one_side = a.on, (a.by.actor is None) == (a.on.actor is None)
        n = base
        if not fixed:
            n *= 8 if row.school == CREATURE else 4
            most = n // 2
            if row.kind == "spell" and row.id in self.by_stat and a.by.actor is not None:
                most = min(255, most)
            n += most * die // 255
        halves, heals = self.level(row, on)
        n = n * halves // 2
        if not fixed and not one_side:
            n = max(0, n - on.mdef[2])
        left = self.left(row, a, fixed)
        if left <= 0:
            return None
        n = min(n * left, 0xFFFF)
        if a.targets > 1 and row.range not in (ALL_ALLIES, ALL_FOES):
            n //= a.targets
        n = min(max(1, n), self.limit)
        return -n if heals else n

    def _based(self, f, a):
        """BaseValueFixedHPFunction: whose HP (1 the actor's), what of them, and a number."""
        u = a.by if f[1] == 1 else a.on
        return {1: u.hp, 2: u.hp * f[3] // 100, 3: u.hp // (f[3] or 1), 4: u.max_hp * f[3] // 100, 5: u.max_hp // (f[3] or 1),
                6: u.max_hp - u.hp}.get(f[2])

    def act(self, row, a, die):
        if row.kind == "spell" and a.on.boss and row.id in self.instead:
            row = self.ability(self.instead[row.id])
        number = own = one_of = None
        mp, conditions, unknown, rolls, takes = False, set(), None, False, 1.0
        functions = row.functions
        if functions and functions[0][0] == BY_NUMBER:            # one row for one target, another for several
            functions = self.group(functions[0][1 if a.targets == 1 else 2])
        undead, rule = a.on.undead, self.rules.get((row.kind, row.id))
        for f in functions:
            what = f[0]
            if rule and rule["does"] and what in (MAGIC, RECOVERY, OF_BASE, FILLS, OF_STAT) and not (row.kind == "item" and row.item in self.fixed
                                                                                          or row.kind == "spell" and row.id in self.own_hp):
                rolls = what != FILLS or rule["does"] == SP.LIFE
                level = self.level(row, a.on)
                number = SP.amount(rule, a.by, a.on, rule.get("among") or a.targets, level, self.left(row, a), die, self.limit)
                mp = rule["does"] in (SP.DRAIN_MP, SP.MP)
            elif what == MAGIC:
                rolls = True
                if row.kind == "item" and row.item in self.fixed:
                    number = self.fixed[row.item]
                elif row.kind == "spell" and row.id in self.own_hp:
                    number = min(self.limit, max(1, a.by.hp // max(1, self.own_hp[row.id].get("divide", 1))))
                else:
                    number = self._amount(row, a, die, row.power, False)
                mp = f[1] == 2
            elif what == RECOVERY:
                if f[1] == 1:
                    number = -row.power
                else:
                    rolls = True
                    number = self._amount(row, a, die, row.power, False)
                    number = number and -abs(number)
                mp = f[2] == 3
                number = -number if number and undead and not mp else number
            elif what == OF_BASE:
                rolls = True
                number = self._amount(row, a, die, self._based(f, a), True)
            elif what == FILLS:
                number = -self._based(f, a)
                number = -number if undead else number
            elif what == ONE_DIGIT:
                number = a.on.hp - (1 + 8 * die // 255)
                rolls = True
            elif what == ABSORB:
                own = number and -(number * f[2] // 100)
                if number and undead and not rule:            # of the undead: the other way round
                    number, own = -number, -own
            elif what in (STATUS, STATUSES):
                takes = self.ailment(row, a, f)
                if takes:
                    conditions |= {f[1]} if what == STATUS else self.sets.get(f[1], set())
            elif what == UNIQUE and row.program[0] == RANDOM_AILMENT:
                one_of = frozenset(self.sets[row.program[1]])
            elif what == UNIQUE and row.program[0] == GETS_UP:
                number = -(a.on.max_hp - a.on.hp)
            elif what == ESCAPE:
                conditions |= {FX.KO} if a.itself and a.by.actor is None else set()      # a monster gone: the ROM has it dead
            elif what in (CURE, CURES, OWN_STATUS) or what in QUIET:
                pass
            else:
                unknown = f"function {what}{f[1:]}"
        if a.on.boss and row.boss:
            return Said()
        return Said(number, own, mp, self.rolls(row, a) if rolls else None, frozenset(conditions), takes, unknown, one_of)


def lands(rolls):
    """(how many hits are left on average, how often any is)"""
    if rolls is None:
        return 1.0, 1.0
    mean = some = 0.0
    evaded = spread(*rolls.evades)
    for n, p in enumerate(spread(*rolls.hits)):
        for k, q in enumerate(evaded):
            left = max(rolls.least, n - k)
            left = left if rolls.most is None else min(left, rolls.most)
            mean += p * q * left
            some += p * q * (left > 0)
    return mean, some


def odds(rate):
    return min(ODDS, rate) / ODDS


def spread(rate, tries):
    """[how often so many of the tries come up]"""
    p = odds(rate)
    return [comb(tries, k) * p ** k * (1 - p) ** (tries - k) for k in range(tries + 1)]
