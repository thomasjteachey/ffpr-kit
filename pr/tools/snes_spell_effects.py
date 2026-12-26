"""What an FF VI spell does, in the same words whether read from its SNES record or from the PR's ability row.

A spell's 14-byte record says what it does (damage or healing, fractions of HP, MP, statuses, targets), and its special
effect byte names a routine of the battle code (C2/42C9 per attacker, C2/3DB5 per target) that changes the rest. A mod may
rewrite those routines: then the byte means what the mod's code does, not what vanilla's does. So:

  ROUTINES                 what vanilla's routines do, as data;
  profile.effect_routines  the mod's own, over them ({effect: description}; {} when it kept vanilla's);
  rom_facts(spell)         what the SNES does with the record;
  row_facts(row)           what the PR does with an ability row (its functions, its process_prog, and the kit's rules for
                           the ability, PrKit.Ff6.SpellEffects);
  plugin_rules             those rules, for the mod's plugin data;
  Porter                   the row for a mod's spell: the template's functions where they already say it, new ones where
                           they don't, with the rules for what the PR has no function for;
  Porter.expected          what a row should say, also for the offline audit of a finished port (tests, column audits).

A routine's description, any of:
  hits      (number, "random") that many attacks, each on one random target of the side; (number, "again") each aimed
            anew: at one random target, or at the whole side by a spell that takes a side (C2/587E); (number, "same",
            thresholds) on the same targets, one more for each threshold a 0-255 roll is under
  status    "one": one of the record's statuses, at random, for each target; ("draws", n): n times one of them on one
            random target (either may name the same target again)
  kill      n: one time in n it also kills (Death resistance and undead as for any Death), "banish" the same and gone
  banish    its Death takes the target out of the battle
  keep      n: each target stays a target one time in n
  only      a status bit: hits only targets that have it
  humans    n: times n against humans
  part      n: 1/n of the damage or healing
  own_hp    "level" or "stamina": times stat x (HP / 256 + 1) / (max HP / 256 + 1) / 64 of the caster (Atma Weapon's;
            stamina counts twice, up to 254)
  equal     n: times n on a target of the caster's level
  by        "missing" (the caster's lost HP), "steps" (steps / power), "level" (a random target's level x power; "split":
            True when the targets share it), "both" (the power from HP and a quarter of it from MP, drained), or
            ("fixed", amount)
  ground    misses floating targets
  weak      gives the target a random weakness
  steal     n: one time in n it also steals
  drain     the caster gets what it does, whatever the record says
  anchor    the target dies once it has acted (Air Anchor's)
  esper     calls one of the game's espers at random (Magicite)
A routine that isn't described at all is the PR's own business: vanilla's spell with that routine shows how the PR does it
(its functions, process_prog and conditions), and the mod's spell with it is built the same way.
"""
import dataclasses
from collections import defaultdict

import idmap as M
import port_spells as PS

ROUTINES = {
    0x00: {}, 0x24: {}, 0x30: {}, 0x35: {}, 0x3F: {},
    0x01: {"steal": 2}, 0x02: {"own_hp": "level"}, 0x03: {"kill": 4}, 0x04: {"humans": 2}, 0x05: {"drain": True},
    0x0D: {"kill": 4, "banish": True},
    0x1A: {"by": ("fixed", 1000)}, 0x1C: {"only": 23}, 0x1D: {"levels": "gil"}, 0x1E: {"by": "steps"}, 0x22: {"equal": 8},
    0x23: {"banish": True}, 0x25: {"ground": True}, 0x28: {"status": ("draws", 4)}, 0x29: {"keep": 2},
    0x2A: {"by": "level", "split": True}, 0x2C: {"hits": (8, "random")}, 0x32: {"hits": (4, "again")}, 0x36: {"by": "both"},
    0x3B: {"status": "one"}, 0x3D: {"by": "missing"}, 0x41: {"part": 2}, 0x42: {"part": 4}, 0x49: {"esper": True},
    0x56: {"weak": True},
}

HEAL, DRAIN, LIFT, TOGGLE, SURE, LEVEL, FRACTION = 0x01, 0x02, 0x04, 0x08, 0x20, 0x40, 0x80   # flags3
PHYSICAL, NO_SPLIT = 0x01, 0x40                                                                # flags1
MP = 0x80                                                                                      # flags2
MANY = 0x04 | 0x08 | 0x20        # targeting bits that let a spell hit more than one unit
SIDE = 0x04 | 0x08               # ... that make every attack of it take a side
DEAD, HIDDEN, REFLECT = 7, 29, 23                                                              # status bits
WEAKNESS, BANISH, ANCHOR = 44, 68, 50   # conditions: Debilitator's random weakness, X-Zone's, Air Anchor's
RANDOM_ESPER = (46, 13, 0, 1)    # Magicite Shard's function: ability_random_group 13, the espers
REFLECT_ONLY = 63                # Reflect???'s function: its statuses, on targets with Reflect
STEPS_UNIT, LEVEL_UNIT = 32, 80  # WALK_COUNT deals steps / 32, FLARE_STAR a level x 80 shared by the targets
RANDOM_SIDE = 0x6A               # targeting byte of a whole side at once, for attacks that pick their own targets
NATIVE_STRIKES = {127: 4, 130: 4}   # abilities the PR's code repeats on random targets (SpecialSwordActFunction: Flurry, Tempest)
# process_progs that only count for a monster's native script (the cranes' charges, Mind Blast's caster): they change nothing
# the spell does, and stay on their own slot's row
COUNTERS = {"CRANE_BATTLE_VARIABLE_CALC", "ADD_VARIABLE_CALC"}
COND_TO_STATUS = {c: b for b, c in PS.STATUS_TO_COND.items()}
TWIN_TO_STATUS = {t: COND_TO_STATUS[c] for c, t in PS.COND_TWIN.items() if c in COND_TO_STATUS}


@dataclasses.dataclass(frozen=True)
class Facts:
    does: str = ""               # "damage", "heal", "revive" or nothing
    by: tuple = ()               # ("power", n, "magic" | "physical"), ("share", sixteenths, "current" | "max"),
                                 # ("missing",), ("caster hp",), ("steps", n), ("level", n, split), ("fixed", n)
    pool: str = "hp"             # "hp", "mp", "both"
    drain: bool = False          # the caster gets it
    hits: tuple = (1,)
    times: frozenset = frozenset()   # ("own_hp", stat), ("humans", n), ("part", n), ("equal", n)
    add: frozenset = frozenset()     # status bits
    lift: frozenset = frozenset()
    pick: object = "all"         # which of `add`: "all", "one", ("draws", n), ("chance", n)
    banish: bool = False
    levels: object = 0           # only targets whose level divides by this; "gil": by the gil's last digit
    only: object = None          # only targets with this status
    keep: int = 1                # each target stays one time in this many
    also: frozenset = frozenset()    # "ground", "weak", "esper", "anchor", ("steal", n)
    own: object = None           # the PR's own implementation of this special effect (vanilla's number)

    def shape(self):
        """The facts without their numbers."""
        return dataclasses.replace(self, by=self.by and (self.by[0],) + tuple(x for x in self.by[1:] if not _number(x)))


def _number(x):
    return isinstance(x, int) and not isinstance(x, bool)


def status_set(spell):
    return frozenset(b for b in PS.status_bits(spell) if b in PS.STATUS_TO_COND)


def sixteenths(mode, value):
    """The PR's fraction (function 33 / 34, value1 2) in sixteenths, and of which HP."""
    share = round(16 * value / 100) if mode in (2, 4) else round(16 / value) if value else 0
    return share, "current" if mode in (2, 3) else "max"


def fraction_values(share, of):
    """(value2, value3) for `share` sixteenths: 1/n where 16 divides by it, else a percentage."""
    if share and 16 % share == 0 and share < 16:
        return (3 if of == "current" else 5), 16 // share
    return (2 if of == "current" else 4), min(100, int(share * 100 / 16 + 0.5))


def rom_facts(spell, routines=None, of="current"):
    """What the SNES does with a spell record, its special effect byte read by `routines` (over ROUTINES). `of`: which
    HP a fraction takes ("current" in vanilla)."""
    known = {**ROUTINES, **(routines or {})}
    r = {} if spell.effect == PS.NO_EFFECT else known.get(spell.effect)
    own, r = (spell.effect if r is None else None), r or {}
    f1, f2, f3, power = spell.flags1, spell.flags2, spell.flags3, spell.power
    statuses = status_set(spell)
    f = {"own": own}
    heal, by = bool(f3 & HEAL), r.get("by")
    if by == "level":
        f["by"] = ("level", power, bool(r.get("split")))
    elif by == "both":
        f.update(by=("power", power, "both"), pool="both", drain=True)
    elif by == "steps":
        f["by"] = ("steps", power)
    elif by:
        f["by"] = by if isinstance(by, tuple) else (by,)
    elif power and f3 & FRACTION:
        f["by"] = ("share", power, "max" if heal else of)
    elif power:
        f["by"] = ("power", power, "physical" if f1 & PHYSICAL else "magic")
    if "by" in f:
        f["does"] = "revive" if heal and f3 & LIFT and DEAD in statuses else "heal" if heal else "damage"
        if by != "both":
            f.update(pool="mp" if f2 & MP and f["does"] != "revive" else "hp", drain=bool(f3 & DRAIN or r.get("drain")))
    times = {(k, r[k]) for k in ("own_hp", "humans", "part", "equal") if k in r}
    hits = r.get("hits")
    if hits and hits[1] == "again":
        hits = (hits[0], "same", ()) if spell.targets & SIDE else (hits[0], "random")
    many = bool(spell.targets & MANY)
    lift = bool(f3 & LIFT)
    add = frozenset() if lift else statuses
    pick = r.get("status", "all")
    if pick != "all" and (len(add) < 2 and (pick == "one" or not many)):
        pick = "all"
    banish = False
    if r.get("kill"):
        add, pick, banish = frozenset({DEAD}), ("chance", r["kill"]), bool(r.get("banish"))
    elif DEAD in add and (r.get("banish") or HIDDEN in add):
        banish = True
    if banish:
        add = add - {DEAD, HIDDEN}
    also = {k for k in ("ground", "weak", "esper", "anchor") if r.get(k)}
    if r.get("steal"):
        also.add(("steal", r["steal"]))
    f.update(times=frozenset(times), hits=tuple(hits) if hits else (1,), add=add, lift=statuses if lift else frozenset(),
             pick=pick if add or banish else "all", banish=banish, only=r.get("only"), keep=r.get("keep", 1), also=frozenset(also),
             levels=r.get("levels", spell.accuracy) if f3 & LEVEL else 0)
    if f.get("does") == "revive":
        f["lift"] -= {HIDDEN}   # a revived fighter is back either way
    return Facts(**f)


class Tables:
    """The PR tables a row's effect is read from (any mapping id -> row dict)."""

    def __init__(self, function_group, condition_group):
        self.fg = function_group
        self.members = defaultdict(list)
        self._cg, self._seen = condition_group, 0

    def conditions(self, group):
        rows = self._cg.rows if hasattr(self._cg, "rows") else self._cg
        if len(rows) != self._seen:
            self.members.clear()
            for r in rows.values():
                self.members[int(r["group_id"])].append(int(r["condition_id"]))
            self._seen = len(rows)
        return self.members.get(int(group), [])

    def functions(self, group):
        return PS.fsig(self.fg, int(group or 0))


def row_facts(row, tables, rule=None, cores=None, group="battle_function_group_id"):
    """What the PR does with an ability row, with the kit's rule for the ability (`rule`, the plugin data's entry). `cores`:
    {the functions and conditions with no SNES words: vanilla's special effect}, from vanilla_cores."""
    rule = rule or {}
    ability, sv = int(row["id"]), int(row["standard_value"] or 0)
    prog = row["process_prog"] if group == "battle_function_group_id" else "None"
    f = {"times": set(), "also": set(), "add": set(), "lift": set()}
    core = []

    def conditions(ids, where):
        for c in ids:
            if c in COND_TO_STATUS:
                f[where].add(COND_TO_STATUS[c])
            elif c in TWIN_TO_STATUS:
                if where == "add":
                    core.append(("condition", c))
            elif c == BANISH:
                f["banish"] = True
            elif c == WEAKNESS:
                f["also"].add("weak")
            elif c == ANCHOR:
                f["also"].add("anchor")
            else:
                core.append(("condition", c))

    funcs = tables.functions(row[group])
    ids = [x[0] for x in funcs]
    for fid, a, b, c in funcs:
        if fid == 1 and a == 1:
            f.update(does="heal", by=("fixed", sv), pool="hp" if b == 2 else "mp")
        elif fid == 1:
            f.update(does="heal", by=("power", sv, "magic"), pool="mp" if b == 3 else "hp")
        elif fid == 2:
            f.update(does="damage", by=("power", sv, "physical"))
            if a == 2 and ability not in NATIVE_STRIKES:
                core.append(("strikes", b))   # the values alone repeat nothing: the PR's code asks for the ability
        elif fid in (3, 69, 77):
            f.update(does="damage", by=("power", sv, "physical" if fid == 77 else "magic"), pool="mp" if a == 2 else "hp",
                     drain=13 in ids)
        elif fid == 13:
            pass
        elif fid == 33 and a == 2:
            f.update(does="damage", by=("share",) + sixteenths(b, c))
        elif fid == 33 and (a, b) == (1, 6):
            f.update(does="damage", by=("missing",))
        elif fid == 34 and a == 2:
            f.update(does="revive", by=("share",) + sixteenths(b, c))
        elif fid == 9:
            conditions([a], "add")
        elif fid == 10:
            conditions(tables.conditions(a), "add")
        elif fid == 12:
            conditions(tables.conditions(a), "lift")
        elif fid == REFLECT_ONLY:
            conditions(tables.conditions(a), "add")
            f["only"] = REFLECT
        elif (fid, a, b, c) == RANDOM_ESPER:
            f["also"].add("esper")
        elif fid == 52:
            f["also"].add(("steal", rule.get("steal", 1)))
        elif fid == PS.UNIQUE_FUNC:
            pass
        else:
            core.append((fid, a, b, c))
    if ability in NATIVE_STRIKES and not rule.get("single"):
        f["hits"] = (NATIVE_STRIKES[ability], "random")
    if prog == "None" or prog in COUNTERS:
        pass
    elif prog == "LEVEL_RANDOM_HOLY":
        f["levels"] = "gil"
    elif prog.startswith("LEVEL") and prog[5:].isdigit():
        f["levels"] = int(prog[5:])
    elif prog == "STONE":
        f["times"].add(("equal", 8))
    elif prog == "FLARE_STAR":
        f.update(does="damage", by=("level", LEVEL_UNIT, True))
    elif prog == "WALK_COUNT":
        f.update(does="damage", by=("steps", STEPS_UNIT))
    elif prog == PS.FIXED_DAMAGE_PROG:
        f.update(does="damage", by=("fixed", sv * PS.FIXED_DAMAGE_UNIT))
    elif prog == "DRAGON" and int(row["data_b"]) == int(row["data_a"]) >> 2:
        f.update(does="damage", by=("power", int(row["data_a"]), "both"), pool="both", drain=True)
    else:
        core.append((prog,) + tuple(row[c] for c in ("data_a", "data_b", "data_c")))
    if rule and group == "battle_function_group_id":
        _read_rule(f, rule)
    if core:
        key = core_key(core)
        f["own"] = (cores or {}).get(key, key)
    if f.get("banish"):
        f["add"] -= {DEAD, HIDDEN}
    for k in ("times", "also", "add", "lift"):
        f[k] = frozenset(f[k])
    return Facts(**f)


def core_key(core):
    return tuple(sorted(map(str, core)))


def _read_rule(f, rule):
    if "hits" in rule:
        h = rule["hits"]
        f["hits"] = (h["base"], "random") if h.get("random") else (h["base"], "same", tuple(h.get("extra", ())))
    if "status" in rule:
        s = rule["status"]
        f["pick"] = "one" if s == "one" else tuple(next(iter(s.items())))
    if "amount" in rule:
        a = rule["amount"]
        if "steps" in a:
            f["by"] = ("steps", a["steps"])
        elif "level" in a:
            f["by"] = ("level", a["level"], False)
        elif "mp" in a:
            f["by"] = ("share", a["mp"], a["of"])
        elif "fixed" in a:
            f["by"] = ("fixed", a["fixed"])
    f["times"] |= {(k, v) for k, v in rule.get("times", {}).items()}
    if "only" in rule:
        f["only"] = COND_TO_STATUS[rule["only"]]
    f["keep"] = rule.get("keep", 1)
    if rule.get("ground"):
        f["also"].add("ground")


def vanilla_cores(spells, rows, tables, routines=ROUTINES):
    """{core_key: special effect} of vanilla's abilities whose routine ROUTINES leaves to the PR."""
    seen = defaultdict(set)
    for s in spells:
        row = rows.get(M.spell(s.id)) if s.id != 255 else None
        if row is None or s.effect == PS.NO_EFFECT or s.effect in routines:
            continue
        own = row_facts(row, tables).own
        if own is not None:
            seen[own].add(s.effect)
    return {k: next(iter(v)) for k, v in seen.items() if len(v) == 1}


def rule_for(facts, ability):
    """The plugin data's entry for what the PR has no function for, or None."""
    r = {}
    native = (NATIVE_STRIKES[ability], "random") if ability in NATIVE_STRIKES else (1,)
    if facts.hits != native and native != (1,):
        r["single"] = True
    if facts.hits not in (native, (1,)):
        r["hits"] = {"base": facts.hits[0]}
        if facts.hits[1] == "random":
            r["hits"]["random"] = True
        elif facts.hits[2]:
            r["hits"]["extra"] = list(facts.hits[2])
    if facts.pick != "all":
        r["status"] = "one" if facts.pick == "one" else {facts.pick[0]: facts.pick[1]}
    kind = facts.by[0] if facts.by else None
    if kind == "steps" and facts.by[1] != STEPS_UNIT:
        r["amount"] = {"steps": facts.by[1]}
    elif kind == "level" and facts.by != ("level", LEVEL_UNIT, True):
        r["amount"] = {"level": facts.by[1]}
    elif kind == "share" and facts.pool == "mp":
        r["amount"] = {"mp": facts.by[1], "of": facts.by[2]}
    elif kind == "fixed" and facts.does == "damage" and facts.pool == "mp":
        r["amount"] = {"fixed": facts.by[1]}
    times = {k: v for k, v in sorted(facts.times) if k != "equal"}
    if times:
        r["times"] = times
    if facts.only is not None:
        r["only"] = PS.STATUS_TO_COND[facts.only]
    if facts.keep != 1:
        r["keep"] = facts.keep
    for a in facts.also:
        if isinstance(a, tuple) and a[0] == "steal":
            r["steal"] = a[1]
    return dict({"ability_id": ability}, **r) if r else None


def spell_facts(spell, profile):
    """rom_facts by a profile's routines and its list of fractions of current HP."""
    current = getattr(profile, "current_hp_fractions", None)
    return rom_facts(spell, getattr(profile, "effect_routines", None), "current" if current is None or spell.id in current else "max")


def plugin_rules(spells, profile, copies=None, ability=M.spell):
    """The plugin data for PrKit.Ff6.SpellEffects: one entry for each of the mod's abilities that does something the PR
    has no function for. `ability`: a spell slot's ability, for attacks a mod adds under other ids. `copies`: {ability: its other rows in the PR} (port_spells.ability_copies), which do the same;
    the acts a repeated ability is made of are each one of its strikes already."""
    rules = [rule_for(spell_facts(s, profile), ability(s.id)) for s in spells if s.id != 255 and ability(s.id) is not None]
    rules = [r for r in rules if r]
    rules += [dict(r, ability_id=c) for r in rules if r["ability_id"] not in NATIVE_STRIKES for c in (copies or {}).get(r["ability_id"], [])]
    return sorted(rules, key=lambda r: r["ability_id"])


class Porter:
    """The rows of a mod's spells by what its battle code does (port_spells.SpellPorter calls `fields`)."""

    def __init__(self, vanilla_spells, vanilla_rows, tables, profile):
        self.rows, self.tables, self.profile = vanilla_rows, tables, profile
        self.cores = vanilla_cores(vanilla_spells, vanilla_rows, tables)
        self.witness = {}
        for s in vanilla_spells:
            row = vanilla_rows.get(M.spell(s.id)) if s.id != 255 else None
            if row is not None and s.effect != PS.NO_EFFECT and s.effect not in ROUTINES:
                self.witness.setdefault(s.effect, s)
        self.rules = {}

    def rom(self, spell):
        return spell_facts(spell, self.profile)

    def van(self, spell):
        return rom_facts(spell)

    def van_row(self, spell):
        return row_facts(self.rows[M.spell(spell.id)], self.tables, cores=self.cores)

    def template_for(self, spell, template):
        """The vanilla spell whose row shows how the PR does the mod's: the template, or for an effect left to the PR
        a spell that has it."""
        if self.rom(spell).own is not None and template.effect != spell.effect:
            return self.witness.get(spell.effect, template)
        return template

    def expected(self, spell, template):
        """What the mod's row should say. `template`: the vanilla spell its row is built on (template_for). Where the
        mod's spell does what the template's does and the PR runs that through a function of its own (ChokeSmoke, the
        slot result in Megahit's place), the PR's rendering stands, with the mod's numbers."""
        want, v, w = self.rom(spell), self.van(template), self.van_row(template)
        if self.renders(spell, template):
            return dataclasses.replace(w, by=self._amount(want, v, w), also=w.also | want.also & {"ground"})
        if want.own is None or want.own != v.own:
            return want
        # the PR's own routine: what it does and how much as vanilla's spell with it, the statuses the mod's
        out = {"own": w.own, "does": w.does, "pool": w.pool, "drain": w.drain, "by": self._amount(want, v, w)}
        if v.add == want.add and v.lift == want.lift:
            out.update(add=w.add, lift=w.lift, banish=w.banish)
        return dataclasses.replace(want, **out)

    def renders(self, spell, template):
        """Whether the PR's own function for the template's plain spell stands for the mod's."""
        v = self.van(template)
        return v.own is None and self.rom(spell).shape() == v.shape() and self.van_row(template).own is not None

    @staticmethod
    def _amount(want, v, w):
        """The PR's kind of amount with the mod's number, or the PR's own number where the mod kept vanilla's."""
        if not w.by or want.by == v.by or not want.by or want.by[0] != w.by[0]:
            return w.by
        return want.by[:2] + w.by[2:]

    def as_template(self, spell, template):
        """Whether the mod's spell does what the vanilla spell its row is built on does, numbers aside: then what the PR
        chose for that spell's range and flags is a choice about this spell too."""
        return self.rom(spell).shape() == self.van(template).shape()

    def fields(self, spell, template, new):
        """What `new` (a row built on `template`'s, with the spell's power) needs to do what the mod's spell does:
        (functions, columns), or None when it already does it. A status function names its conditions as a tuple, for the
        caller to make their group. Keeps the ability's rule."""
        ability = int(new["id"])
        shown = self.template_for(spell, template)
        want = self.expected(spell, shown)
        plain = dataclasses.replace(want, also=want.also - {"ground"})
        self.rules.pop(ability, None)
        if row_facts(new, self.tables, cores=self.cores) == plain:
            return None
        rule = rule_for(plain, ability)
        if rule:
            self.rules[ability] = rule
        own = shown if want.own is not None or self.renders(spell, shown) else None
        funcs, columns = self.build(plain, spell, own, self.rows[M.spell(shown.id)], ability)
        if (new["process_prog"] in COUNTERS and template.id == spell.id and columns["process_prog"] == "None"
                and len(funcs) < 3):
            funcs.append([PS.UNIQUE_FUNC, 0, 0, 0])
            columns.update({c: new[c] for c in ("process_prog", "data_a", "data_b", "data_c")})
        return funcs, columns

    def build(self, f, spell, own, wrow, ability=None):
        """The functions and columns for facts `f`. `own`: the vanilla spell whose own functions stay (its row `wrow`)."""
        funcs, col = [], {"process_prog": "None", "data_a": "0", "data_b": "0", "data_c": "0", "invalid_boss": "0"}
        value = spell.power
        kind = f.by[0] if f.by else None
        mp = f.pool == "mp"
        place = None   # where vanilla's function has its statuses among the others
        if own is not None:
            for x in self.tables.functions(wrow["battle_function_group_id"]):
                plain = x[0] in PS.STATUS_FUNCS and all(
                    c in COND_TO_STATUS or c in TWIN_TO_STATUS or c == BANISH
                    for c in ([x[1]] if x[0] == 9 else self.tables.conditions(x[1])))
                if not plain:
                    funcs.append(list(x))
                elif place is None:
                    place = len(funcs)
            col.update({c: wrow[c] for c in col})
            value = spell.power if wrow["standard_value"] == str(own.power) else int(wrow["standard_value"])
        if own is not None:
            pass
        elif kind == "power" and f.pool == "both":
            funcs.append([PS.UNIQUE_FUNC, 0, 0, 0])
            col.update(process_prog="DRAGON", data_a=str(f.by[1]), data_b=str(f.by[1] >> 2))
        elif kind == "power" and f.does == "heal":
            funcs.append([1, 2, 3 if mp else 2, 0])
        elif kind == "power" and f.drain:
            funcs += self._drain(f.by[2] == "physical", mp)
        elif kind == "power" and f.by[2] == "physical":
            strikes = f.hits == (NATIVE_STRIKES.get(ability), "random")
            funcs.append([77, 2, 0, 0] if mp else [2, 2, NATIVE_STRIKES[ability], 0] if strikes else [2, 0, 0, 0])
        elif kind == "power":
            funcs.append([3, 2 if mp else 1, 0, 0])
        elif kind == "share" and f.does == "revive":
            funcs.append([34, 2] + list(fraction_values(*f.by[1:])))
        elif kind == "share" and mp:
            funcs += self._drain(False, True) if f.drain else [[3, 2, 0, 0]]
        elif kind == "share":
            funcs.append([33, 2] + list(fraction_values(*f.by[1:])))
        elif kind == "missing":
            funcs.append([33, 1, 6, 0])
        elif kind == "steps":
            funcs.append([PS.UNIQUE_FUNC, 0, 0, 0])
            col["process_prog"] = "WALK_COUNT"
        elif kind in ("level", "fixed") and f.does == "heal":
            funcs.append([1, 1, 3 if mp else 2, 0])
        elif kind == "level":
            funcs.append([PS.UNIQUE_FUNC, 0, 0, 0])
            col["process_prog"] = "FLARE_STAR"
        elif kind == "fixed" and mp:
            funcs.append([3, 2, 0, 0])
        elif kind == "fixed":
            funcs.append([PS.UNIQUE_FUNC, 0, 0, 0])
            col["process_prog"], value = PS.FIXED_DAMAGE_PROG, f.by[1] // PS.FIXED_DAMAGE_UNIT
        if f.levels:
            col["process_prog"] = "LEVEL_RANDOM_HOLY" if f.levels == "gil" else f"LEVEL{f.levels}"
        if ("equal", 8) in f.times:
            col["process_prog"] = "STONE"
        if "esper" in f.also:
            funcs.append(list(RANDOM_ESPER))
        if any(isinstance(a, tuple) and a[0] == "steal" for a in f.also):
            funcs.append([52, 0, 0, 0])
        if "weak" in f.also:
            funcs.append([9, WEAKNESS, 0, 0])
        added = sorted(PS.STATUS_TO_COND[b] for b in f.add) + [BANISH] * f.banish + [ANCHOR] * ("anchor" in f.also)
        status = []
        if len(added) == 1 and f.pick == "all":
            status.append([9, added[0], 0, 0])
        elif added:
            status.append([10, tuple(added), 0, 0])
        if f.lift:
            conds = [PS.STATUS_TO_COND[b] for b in sorted(f.lift)]
            status.append([12, tuple(conds + [PS.COND_TWIN[c] for c in conds if c in PS.COND_TWIN]), 0, 0])
        at = 0 if f.does == "revive" else len(funcs) if place is None else place
        funcs[at:at] = status
        if len(funcs) > 3:
            raise ValueError(f"spell {spell.id}: {len(funcs)} functions {funcs}, an ability has room for 3")
        return funcs, dict(col, standard_value=str(value))

    @staticmethod
    def _drain(physical, mp):
        pool = 2 if mp else 1
        return [[77 if physical else 69, pool, 0, 0], [13, pool, 100, 1 if physical else 2]]

    def misses(self, spell, template, row, ground=(), rules=None):
        """What the finished row says otherwise than the spell, as (what it should say, what it says), or None.
        `ground`: the abilities that miss a floating target."""
        ability = int(row["id"])
        want = self.expected(spell, self.template_for(spell, template))
        rule = self.rules.get(ability) if rules is None else rules.get(ability)
        have = row_facts(row, self.tables, dict(rule or {}, ground=ability in ground), self.cores)
        return None if want == have else (want, have)


def describe(facts):
    """The facts that aren't the usual, in words, for logs and audits."""
    plain, out = Facts(), []
    for field in dataclasses.fields(Facts):
        v = getattr(facts, field.name)
        if v != getattr(plain, field.name):
            if field.name in ("add", "lift"):
                v = sorted(PS.STATUS_TO_COND[b] for b in v)
                out.append(f"{field.name} conditions {','.join(map(str, v))}")
            elif isinstance(v, frozenset):
                out.append(f"{field.name} {', '.join(sorted(map(str, v)))}")
            else:
                out.append(f"{field.name} {v}")
    return "; ".join(out) or "nothing"
