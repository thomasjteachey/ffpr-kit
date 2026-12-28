"""Every attack of an FF IV mod's ROM against the port's rows, judged by the ROM: no game started, some seconds.

    python -m romjudge.attacks_ff4 <the port's folder> --rom <the mod's ROM> [--all] [--only gear:31 character:1D]
    python -m romjudge.attacks_ff4 --game [--all]           # the plain game against its remaster

Each attack is made by the ROM's own battle code (ff4.py) and, from the port's ability or item row, by the remaster's
arithmetic with the kit's rules on top (remaster_ff4.py), at the same points: a weak and a strong caster, against magic
defence and evasion, on three, on a boss, on targets the elements work differently on, on the undead. Compared are the
numbers, how much of them lands on average, and the ailments left.

Who does what: the spells of the magic lists, and those a command, a song or a weapon has as they are in the ROM, by a
character; every attack in a monster's script by a monster; what gear casts and what an item does by a character with the Item
command; Salve by its command. The port's snes_ids.json says which row is which. Not compared: helps and cures, whose status
isn't an ailment; an attack a weapon has with a power of its own; blows (Fight, Jump, Aim, Kick ..), whose arithmetic
ff4_fight_vectors.py holds against the ROM.

  differs    not what the ROM does: how far off, and where
  unknown    the row runs a function nobody has written down (remaster_ff4.py) and the ROM's attack does something
  remaster   it differs, but so does the plain game's remaster from the plain game, at the same points and as much
  none       it does nothing that is compared, on either side
"""
import argparse
import csv
import json
import os
import sys
from collections import namedtuple
from functools import lru_cache

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))
import ff4_effects as FX  # noqa: E402
import ff4_ai  # noqa: E402
import ff4_idmap  # noqa: E402
import ff4snes as S  # noqa: E402
from romjudge.ff4 import ITEM, MAGIC, ODDS, UNDEAD, Act, Game, Unit  # noqa: E402
from romjudge.remaster_ff4 import Remaster, Rolls, lands  # noqa: E402

SLACK, CHANCE = 0.02, 0.03                                  # how far two numbers, and two chances, may be apart
ITSELF, ONE_ALLY, ALLIES, ALLY_OR_FOE = 0, 1, 2, 3          # whom a record is aimed at first (its target number): one's own side
SEVERAL = (2, 3, 5, 6, 7)                                   # the target numbers that can take more than one
EVERY = 0x3F                                                # the six elements
FROM_GEAR, GEAR = 0x10, 0x32DA                              # $2050: the item is a piece of gear; where its data stands ($2055)
SALVE, BAG = 0x0A, 0x321A                                   # the command, and the items it looks through: flags, item, how many
OTHERS = 4                                                  # .. it is aimed at everyone: the rest of the party beside its user
SONGS = 0x49                                                # attacks below it are on a character's lists in the plain game

WEAK, STRONG = (dict(wisdom=n, will=n, level=v, attack=(1, 99, n)) for n, v in ((40, 50), (99, 90)))
# what: (caster, target, how many)
POINTS = {"": (WEAK, {}, 1),
          "by a strong caster": (STRONG, {}, 1),
          "against magic defence": (STRONG, dict(mdef=(0, 0, 20)), 1),
          "on three": (STRONG, {}, 3),
          "on a boss": (WEAK, dict(boss=True), 1),
          "on the weak to it": (WEAK, dict(weak=EVERY), 1),
          "on the very weak to it": (WEAK, dict(weak=EVERY | 0x80), 1),
          "on who takes half of it": (WEAK, dict(strong=EVERY), 1),
          "on who absorbs it": (WEAK, dict(strong=EVERY | 0x40), 1),
          "on who is immune to it": (WEAK, dict(immune=EVERY | 0x80), 1),
          "on the undead": (WEAK, dict(kinds=UNDEAD), 1),
          "on the other kinds": (WEAK, dict(kinds=UNDEAD - 1), 1)}          # a dragon, a machine, a spirit .. in one
EVASIVE = "against evasion"
EVADES = (WEAK, dict(mdef=(3, 40, 0)), 1)                    # only for how much lands
NO_ROLLS = Rolls((ODDS, 1), (0, 0), 0, None)
STATES = 0xFFFF                                             # the status bytes whose bits the port has as conditions (ff4_effects)

FORMS = {v: k for k, v in FX.FORMS.items()}                 # the port's groups may name the form an ailment takes
RAISES = (0x0A, 0x30)                                       # the effects that work on the dead
DEAD = dict(hp=0, states=(7,))
HP = dict(hp=3000, max_hp=9999)                             # of all targets

Case = namedtuple("Case", "key slot row name record act")   # act: {"command", "attack", "ram", "more"} of the ROM's
Verdict = namedtuple("Verdict", "key slot name what text ratio at", defaults=(None, ()))
MASTER = ("Assets", "GameAssets", "Serial", "Data", "Master")


def same(x, y, slack=SLACK):
    return abs(x - y) <= max(2, slack * max(abs(x), abs(y)))


class Judge:
    """rom: the mod's ROM; table(name): the port's rows {id: row}; combat: its combat.json (None: the plain game)."""

    def __init__(self, rom, table, combat=None):
        self.game, self.pr, self.snes = Game(rom), Remaster(table, combat), S.Game.load(rom)
        self.records, self.items = {s.id: s for s in self.snes.spells()}, {i.id: i for i in self.snes.items()}

    # --- who does what --------------------------------------------------------------------------------
    def spell(self, slot, ability, by, **more):
        """An attack from a magic list (by: "character") or a monster's own."""
        r = self.records[slot]
        return by, Case(f"{by}:{slot:02X}", slot, self.pr.ability(ability), (r.name or "").strip() or "no name", r.props, dict(more, attack=slot))

    def gear(self, item, ability):
        """What a piece of gear casts when it is used as an item."""
        it = self.items[item]
        r = self.records[it.equip["spellCast"]]
        return "character", Case(f"gear:{item:02X}", r.id, self.pr.ability(ability, "gear"), f"{it.name}: {(r.name or '').strip()}",
                                 r.props, dict(command=ITEM, attack=item, more=((0x50, FROM_GEAR), (0x55, GEAR & 0xFF), (0x56, GEAR >> 8)),
                                                         ram=((GEAR, bytes([0, 0, 0, r.id])),)))

    def cases(self, ids):
        """[(who, Case)] of all a port has. ids: its snes_ids.json."""
        used, out, seen = self.used(), [], set()

        def add(by, case):
            if (case.key, case.row) not in seen:
                seen.add((case.key, case.row))
                out.append((by, case))
        learned = [(int(s), e["ability"]) for spells in ids["learned"].values() for s, e in spells.items()]
        slot_of = {row: int(slot) for slot, row in ids["attacks"].items()}
        for slot, row in learned:
            drawn = [d for d in self.pr.draws(row) if d in slot_of]       # a call that brings one of several attacks: each of them
            for s, r in [(slot_of[d], d) for d in drawn] or [(slot, row)]:
                add(*self.spell(s, r, "character", **({"first": (0,)} if drawn and s == slot else {})))      # the ROM draws here: the first
        for row, slot in ids.get("copies", {}).items():
            r, props = self.pr.ability(int(row)), self.records[slot].props
            if r.power == props["power"] and r.hit == props["hit"]:
                add(*self.spell(slot, int(row), "character"))
        for slot, row in ids["attacks"].items():
            if int(slot) in used:
                add(*self.spell(int(slot), row, "monster"))
        for item, row in ids.get("casts", {}).items():
            add(*self.gear(int(item), row))
        for item, e in ids["items"].items():
            if e["table"] == "item" and self.items[int(item)].use:
                add(*self.item(int(item), e["row"], e["content"]))
                row = self.pr.salve(e["content"])
                if row:
                    like = next(int(i) for i, x in ids["items"].items() if x["content"] == row.item)
                    add("character", Case(f"command:{SALVE:02X}", None, row, f"Salve: {self.items[int(item)].name}", self.items[like].use,
                                          dict(command=SALVE, attack=0, targets=OTHERS, ram=((BAG, bytes([0, int(item), 9, 0])),))))
        return out

    def item(self, item, row, content=None):
        it = self.items[item]
        return "character", Case(f"item:{item:02X}", None, self.pr.item(row, content), it.name, it.use, dict(command=ITEM, attack=item))

    # --- the comparison -------------------------------------------------------------------------------
    @staticmethod
    def acts(by, case):
        """{point: Act}"""
        ours, out, whom = by == "character", {}, case.record["target"]
        more, ram = case.act.get("more", ()), case.act.get("ram", ())
        dead = DEAD if case.record["effect"] & 0x7F in RAISES else {}
        for what, (caster, target, n) in {**POINTS, EVASIVE: EVADES}.items():
            if n > 1 and whom not in SEVERAL or target.get("boss") and (whom == ITSELF or ours and whom <= ALLY_OR_FOE):      # no character is a boss
                continue
            if whom == ITSELF:
                by_ = on = Unit(actor=1 if ours else None, more=more, **{**HP, **caster, **target})
            else:
                by_ = Unit(actor=1 if ours else None, more=more, **caster)
                on = Unit(actor=2 if ours == (whom <= ALLY_OR_FOE) else None, **{**HP, **target, **dead})
            if on.actor is not None and on.kinds:                     # a character is of no kind
                continue
            out[what] = Act(case.act["attack"], by_, on, case.act.get("targets", n), case.act.get("command", MAGIC), whom == ITSELF, ram, case.act.get("first", ()))
        return out

    def used(self):
        """The attacks the monsters' scripts have, counters and the moon's too."""
        t, out = ff4_ai.tables(self.snes.data, self.snes.data), set()
        for m in self.snes.monsters():
            for k in ("script", "counter"):
                for moon in (False, True):
                    out |= ff4_ai.attacks_of(t, m.props[k], moon)
        return {a for a in out if a < 0xC0}

    def compare(self, cases):
        """[Verdict] for (by, Case) pairs."""
        todo = [(by, c, self.acts(by, c)) for by, c in cases]
        flat = [a for _, _, acts in todo for a in acts.values()]
        did = iter(self.game.acts(flat))
        floors = iter(self.game.acts([acts[EVASIVE] for *_, acts in todo], dice=(128,), lucky=False))
        return [self.verdict(c, acts, {w: next(did) for w in acts}, next(floors)) for _, c, acts in todo]

    def verdict(self, case, acts, rom, floor):
        def says(what, text="", ratio=None, at=()):
            return Verdict(case.key, case.slot, case.name, what, text, ratio, tuple(at))
        broken = next((o.error for o in rom.values() if o.error), None)
        if broken:
            return says("unknown", f"the ROM's routine doesn't end: {broken}")
        port = {w: [self.pr.act(case.row, a, die) for die in (0, 128, 255)] for w, a in acts.items()}
        base = rom[""]
        told = lambda o: FX.conditions(o.target.gained & STATES) if o.target else frozenset()      # noqa: E731
        does = any(n is not None for o in rom.values() for n in o.numbers) or any(map(told, rom.values()))
        if port[""][1].unknown:
            return says("unknown" if does else "none", port[""][1].unknown)
        off, worst, numbers = [], None, False
        shares = {}
        for what, a in acts.items():
            o, p = rom[what], port[what]
            friends = a.by.actor is not None and a.on.actor is not None              # characters don't evade each other
            evades = (0, 0) if friends or not o.evades else o.evades
            # none landed and still something came: a sure attack; what an item or gear does always lands, so there it's told by all being evaded
            sure = self.any(rom[EVASIVE]) and evades[1] >= floor.base if floor.base else self.any(floor)
            snes = o.hits and Rolls((ODDS, floor.base) if floor.base else o.hits, evades, int(sure), None)
            shares[what] = [lands(snes), lands(p[1].rolls)]
            if what == EVASIVE:
                continue
            room = a.on.max_hp - a.on.hp                      # healing shows what the power gives, some routines what fits
            got, want = ([x if o.mp or not x or -x < room else -room for x in v] for v in ([x.number for x in p], o.numbers))
            numbers = numbers or any(x is not None for x in got + want)
            if any(not same(x or 0, y or 0) for x, y in zip(got, want)):
                ratio = got[1] / want[1] if got[1] is not None and want[1] else None
                off.append((what, ratio, f"{self.told(want)} is {self.told(got)}"))
        return says("differs", "; ".join(f"{w or 'a plain target'}: {t}" for w, _, t in off[:3]) + (f" and {len(off) - 3} more" if len(off) > 3 else ""),
                    next((r for _, r, _ in off if r is not None), None), [w for w, *_ in off]) if off else \
            self.chances(case, says, shares, numbers, told, rom, port, does)

    def chances(self, case, says, shares, numbers, told, rom, port, does):
        """With the numbers right: how much lands, and what is left behind."""
        known = set(FX.CONDITIONS.values())
        if port[""][1].one_of is not None:
            want, got = ({frozenset(c) for c in v} for v in ([FX.conditions(g & STATES) & known for g in rom[""].gains], [{c} for c in port[""][1].one_of]))
            return says("same") if want == got else says("differs", f"leaves one of {self.sets(want)}, in the port {self.sets(got)}", None, ["conditions"])
        off = []
        for what in [w for w in rom if w != EVASIVE]:
            killed = {FX.KO} if any(n and n >= HP["hp"] for n in rom[what].numbers) else set()
            a, b = told(rom[what]) - killed, (frozenset(FORMS.get(c, c) for c in port[what][1].conditions) & known) - killed
            if not what:
                want = a
            if a != b:
                off.append((what, f"{what or 'a plain target'}: leaves conditions {sorted(a)}, in the port {sorted(b)}"))
        if off:
            return says("differs", "; ".join(t for _, t in off[:2]) + (f" and {len(off) - 2} more" if len(off) > 2 else ""), None, ["conditions"] + [w for w, _ in off])
        # a number that comes once, however many hits land, or one for each of them
        one = [rom[""].numbers[1] == rom[EVASIVE].numbers[1], port[""][1].number == port[EVASIVE][1].number]
        for what in ("", "by a strong caster", EVASIVE):
            full = rom[what if what != EVASIVE else ""].base or 1, (port[what if what != EVASIVE else ""][1].rolls or NO_ROLLS).hits[1]
            if numbers:
                x, y = (shares[what][k][1] if one[k] else shares[what][k][0] / full[k] for k in (0, 1))
                if abs(x - y) > CHANCE:
                    return says("differs", f"{what or 'a plain target'}: {x:.0%} of it lands, in the port {y:.0%}", y / x if x else None, [what])
            if want:
                x, y = shares[what][0][1], port[what][1].chance
                if abs(x - y) > CHANCE:
                    return says("differs", f"{what or 'a plain target'}: the ailment takes {x:.0%} of the time, in the port {y:.0%}", y / x if x else None, [what])
        return says("same" if does else "none")

    @staticmethod
    def sets(v):
        return " / ".join(sorted("+".join(map(str, sorted(x))) or "nothing" for x in v))

    @staticmethod
    def any(o):
        return any(n is not None for n in o.numbers) or bool(o.target and o.target.gained)

    @staticmethod
    def told(numbers):
        if all(n is None for n in numbers):
            return "nothing"
        lo, hi = numbers[0], numbers[-1]
        return ("heals " if (lo or hi or 0) < 0 else "") + (f"{abs(lo)}" if lo == hi else f"{'-' if lo is None else abs(lo)}..{'-' if hi is None else abs(hi)}")


def plain():
    """(Judge, cases) of the plain game and its remaster."""
    from prkit import games
    game, m = Judge(S.vanilla_rom_path(), rows_of(os.path.join(games.get("ff4").vanilla, "master", *MASTER))), ff4_idmap.load()
    lists = {s: {"ability": row} for s, row in m.spells.items() if s < SONGS}
    return game, game.cases({"learned": {"all": lists}, "attacks": m.spells, "items": {i: {"table": k, "row": r, "content": None} for i, (k, r) in m.items.items()}})


def judge(rom, table, combat, ids, only=()):
    """[Verdict] of a port: what is off in the same way in the plain game is the remaster's."""
    j = Judge(rom, table, combat)
    found = j.compare([c for c in j.cases(ids) if not only or c[1].key in only])
    if not any(v.what == "differs" for v in found):
        return found
    game, cases = plain()
    keys = {v.key for v in found if v.what == "differs"}
    own = {v.key: v for v in game.compare([c for c in cases if c[1].key in keys]) if v.what == "differs"}

    def known(v):
        o = own.get(v.key)
        return o and o.at == v.at and (o.ratio is None) == (v.ratio is None) and (o.ratio is None or same(100 * o.ratio, 100 * v.ratio))
    return [v._replace(what="remaster") if v.what == "differs" and known(v) else v for v in found]


def rows_of(*folders):
    """table(name) of master CSVs, a later folder's rows over an earlier one's."""
    @lru_cache(maxsize=None)
    def table(name):
        out = {}
        for folder in folders:
            p = os.path.join(folder, name + ".csv")
            if os.path.exists(p):
                with open(p, encoding="utf-8-sig", newline="") as f:
                    out.update((int(r["id"]), r) for r in csv.DictReader(f))
        return out
    return table


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("port", nargs="?")
    ap.add_argument("--rom")
    ap.add_argument("--game", action="store_true")
    ap.add_argument("--all", action="store_true", help="the attacks that are right too")
    ap.add_argument("--only", nargs="+", default=(), help="these alone, by their keys")
    a = ap.parse_args(argv)
    if a.game:
        game, cases = plain()
        found = game.compare([c for c in cases if not a.only or c[1].key in a.only])
    elif not a.port or not a.rom:
        ap.error("a port's folder and its --rom, or --game")
    else:
        from prkit import games

        def doc(name):
            with open(os.path.join(a.port, name), encoding="utf-8") as f:
                return json.load(f)
        found = judge(a.rom, rows_of(*(os.path.join(d, "master", *MASTER) for d in (games.get("ff4").vanilla, a.port))), doc("combat.json"), doc("snes_ids.json"), a.only)
    count = {w: sum(v.what == w for v in found) for w in ("same", "differs", "unknown", "remaster", "none")}
    print(f"{len(found)} attacks: {count['same']} do what the ROM's do, {count['differs']} differ, {count['unknown']} can't be compared, "
          f"{count['remaster']} differ as the remaster does, {count['none']} do nothing that is compared")
    for v in sorted(found, key=lambda v: (v.what, -abs(1 - (v.ratio if v.ratio is not None else 9)), v.key)):
        if v.what not in ("same", "none") or a.all:
            print(f"  {v.what:<8} {v.key:<13} {v.name:<20} {'' if v.ratio is None else f'x{v.ratio:.2f} '}{v.text}")
    return 1 if count["differs"] else 0


if __name__ == "__main__":
    sys.exit(main())
