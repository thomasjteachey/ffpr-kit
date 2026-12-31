"""FF VI's rules side by side, without a story: what gear makes of everybody (ff6_sheet.py), what levels are
worth (ff6_growth.py) and how often each attack takes (ff6_hits.py). The damage of each attack is the ROM judge's (docs/rom-judge.md), offline."""
import idmap as M
from romjudge.ff6 import Game, Unit

from . import ff6_growth as growth
from . import ff6_hits as hits
from . import ff6_sheet as sheet

MANY = 40                                   # so many items with the same number off: told in one line
CASTER = Unit(level=20, magic=40, actor=0)


def requests(ids):
    """[(id, title, steps)] of the batch, from a free field with the New Game's party."""
    fights = hits.monsters(Game(ids.rom_path), ids.parties())
    grown, levels = growth.Growth(ids), []
    for i in sorted(sheet.PEOPLE, key=lambda i: i == 0):        # (who stays is last: some join at the party's level)
        who = M.character(i)
        levels += [f"fixture join {who}", *growth.steps(grown, i), *([f"fixture leave {who}"] if i else [])]
    return [("sheet", "each character in each piece of gear", sheet.steps(ids)),
            ("growth", "each character at a few levels", levels),
            ("hits", "how often each attack takes", [f"fixture level 1 {CASTER.level}", *hits.steps(fights)])]


def first_of_each(lines):
    """{character: (SNES, port)} of the first item each has it with."""
    out = {}
    for _, some in lines:
        for who, mine, theirs in some:
            out.setdefault(who, (mine, theirs))
    return dict(sorted(out.items()))


def compare(ids, logs):
    """(report lines, how many differences)."""
    import ff6snes as S
    rom = S.Rom(ids.rom_path)
    items, spells = {i.id: i.name for i in S.items(rom)}, S.spell_names(rom)
    monsters = {e.id: e.name for e in S.enemies(rom)}
    out, bad, rows, took, grown = [], 0, {}, {}, {}
    for path in logs:
        rows.update(sheet.read(path))
        took.update(hits.read(path))
        grown.update(growth.read(path))
    if rows:
        found = sheet.differences(ids, rows)
        by, often = {}, {}
        head = len(out)
        for who, item, what, mine, theirs in found:             # (one item off for everybody is one line)
            by.setdefault((what, item, mine if isinstance(mine, bool) else theirs - mine), []).append((who, mine, theirs))
        for (what, item, _), some in by.items():
            often.setdefault(what, []).append((item, some))
        for what, lines in often.items():                       # (one thing off in most of the gear isn't the gear's doing)
            if len(lines) > MANY:
                item, some = lines[0]
                out.append(f"    {what}: in {sum(len(s) for _, s in lines)} fittings, so not the items' own numbers. By character, with {items[item]} "
                           + "or the like on: " + ", ".join(f"{w} SNES {x} port {y}" for w, (x, y) in first_of_each(lines).items()))
        out += [f"    {items[item]}: {what} SNES {some[0][1]}, port {some[0][2]}" + f" (characters {', '.join(str(w) for w, _, _ in some)})"
                for (what, item, _), some in by.items() if len(often[what]) <= MANY]
        bad += len(out) - head
        out.insert(head, f"gear: {len(rows)} worn, {len(out) - head} differences")
    if grown:
        found = growth.differences(growth.Growth(ids), grown)
        by = {}
        for who, level, what, mine, theirs in found:            # (the same amount too much from a level on is one)
            by.setdefault((who, what, theirs - mine), []).append((level, mine, theirs))
        bad += len(by)
        out.append(f"growth: {len(grown)} levels of characters, {len(by)} differences")
        out += [f"    character {who}: {what} {off:+d} at level {', '.join(str(x[0]) for x in some)} (SNES {some[0][1]}, port {some[0][2]})"
                for (who, what, off), some in by.items()]
    if took:
        rates = hits.rom_rates(ids.rom_path, hits.monsters(Game(ids.rom_path), ids.parties()), CASTER)
        both = [k for k in rates if (M.spell(k[0]), M.monster(k[1])) in took]
        found = hits.differences(rates, took)
        bad += len(found)
        out.append(f"hit rates: {len(both)} attacks on a monster, {len(found)} differences")
        out += [f"    {spells[a] or f'attack {a}'} on {monsters[m]}: SNES {p:.0%}, port {q:.0%}" for a, m, p, q in found]
    return out, bad
