"""A fixed port's data rows: a column that still holds another row's value where the mod's own data says otherwise.

A porter builds a mod's row from a row of the game's (a spell's from the vanilla spell it looks like, a monster's from
the monster in its slot) and writes over it what it knows how to read from the ROM. Whatever it doesn't write stays
the template's: a mod's RegenX hit one ally like the Regen it was built on, hit rates stayed 150, two-element spells
kept one element, a re-made monster kept the vanilla one's steal, drop and EXP (2026-12-18..23), each found by a
player.

This audit needs no list of what a porter should write. It learns from the vanilla game which column follows which
part of the SNES record: for every column and every byte, word, nibble and bit of the record, whether the column is
the same number, or always the same value for the same field value, across the game's own rows (the vanilla ROM's
records beside the game's own table). Then for each of the mod's rows:

  kept      the mod's record differs from its template's in a field, a column follows that field in the vanilla
            game, the ported row still has the template's value, and that isn't what the vanilla game has for the
            mod's field value. high when the column is the field's own number (HP, a price, a stat), medium when
            the vanilla game has another value for that field value (a learned pattern: it can be a coincidence),
            low (listed, not gated) when the mod's field value is one the vanilla game never uses.

A finding is a candidate: a porter may leave a column alone for a reason (a mod's rule the plugin applies). Those go
in the baseline with the reason; a new one stops the gate.

    columns.audit([columns.Rows("ability", vanilla_records, mod_records, templates), ...])   -> audit(port)

records: {PR row id: the SNES record's bytes}; templates: {PR row id: the PR row its row was built on} (its own
where it isn't named).
"""
from collections import Counter, defaultdict

from .model import finding

AUDIT = "columns"
SKIP = ("id", "sort_id", "mes_id_name", "mes_id_description", "script_id", "asset_id")


class Rows:
    def __init__(self, table, vanilla, mod, templates=None, skip=(), label=None):
        self.table, self.vanilla, self.mod = table, vanilla, mod
        self.templates = {int(k): int(v) for k, v in (templates or {}).items()}
        self.skip = set(SKIP) | set(skip)
        self.label = label or (lambda row: row.get("mes_id_name", ""))


def fields(rec):
    """{field: value} of a record: its bytes, words, nibbles and bits."""
    out = {}
    for i, b in enumerate(rec):
        out[f"byte {i}"] = b
        out[f"byte {i} low nibble"], out[f"byte {i} high nibble"] = b & 15, b >> 4
        for k in range(8):
            out[f"byte {i} bit {k}"] = b >> k & 1
        if i + 1 < len(rec):
            out[f"word {i}"] = b | rec[i + 1] << 8
    return out


def _int(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def learn(rows, records, skip=()):
    """The columns that follow a field in the game's own rows -> {column: (kind, field, {field value: column value},
    share)}: the best field for each column. kind "same": the column is the field's number; "follows": the same
    field value always has the same column value. `rows`: {id: row} of the game's table; `records`: {id: bytes}."""
    ids = [i for i in records if i in rows]
    if len(ids) < 12:
        return {}
    fs = {i: fields(records[i]) for i in ids}
    names = sorted({n for f in fs.values() for n in f})
    best = {}
    for col in sorted({c for i in ids for c in rows[i]} - set(skip)):
        vals = {i: rows[i].get(col, "") for i in ids}
        if len(set(vals.values())) < 2:
            continue
        nums = {i: _int(v) for i, v in vals.items()}
        for name in names:
            have = [i for i in ids if name in fs[i]]
            if len(have) < 0.9 * len(ids):
                continue
            fv = {i: fs[i][name] for i in have}
            if len(set(fv.values())) < 2:
                continue
            # the column is the field's own number
            same = sum(1 for i in have if nums[i] == fv[i])
            if "bit" not in name and same >= 0.97 * len(have) and len({fv[i] for i in have if nums[i] == fv[i]}) >= 4:
                cand = ("same", name, None, same / len(have) + 1)        # +1: a number beats a pattern
            else:
                # the same field value always has the same column value (each value backed by two rows or more)
                by = defaultdict(Counter)
                for i in have:
                    by[fv[i]][vals[i]] += 1
                solid = {v: c for v, c in by.items() if sum(c.values()) >= 2}
                n = sum(sum(c.values()) for c in solid.values())
                if n < 0.6 * len(have) or len(solid) > len(have) / 3:
                    continue
                table = {v: c.most_common(1)[0][0] for v, c in solid.items()}
                hit = sum(c.most_common(1)[0][1] for c in solid.values())
                if hit < 0.98 * n or len(set(table.values())) < 2:
                    continue
                cand = ("follows", name, table, hit / n)
            if col not in best or cand[3] > best[col][3]:
                best[col] = cand
    return best


def check(spec, van_rows, port_rows, names=None):
    """The findings of one table. van_rows: {id: row} of the game's table; port_rows: the port's rows over them."""
    deps = learn(van_rows, spec.vanilla, spec.skip)
    out = []
    for rid in sorted(spec.mod):
        t = spec.templates.get(rid, rid)
        if rid not in port_rows or t not in van_rows or t not in spec.vanilla:
            continue
        row, tmpl = port_rows[rid], van_rows[t]
        mf, tf = fields(spec.mod[rid]), fields(spec.vanilla[t])
        who = (names or {}).get(spec.label(row)) or spec.label(row) or ""
        twho = (names or {}).get(spec.label(tmpl)) or spec.label(tmpl) or ""
        for col, (kind, name, table, _share) in sorted(deps.items()):
            if name not in mf or name not in tf or mf[name] == tf[name]:
                continue                                    # the mod's record is its template's there
            if row.get(col) != tmpl.get(col):
                continue                                    # the porter wrote the column
            want = str(mf[name]) if kind == "same" else table.get(mf[name])
            if want == row.get(col):
                continue
            src = "its own vanilla row" if t == rid else f"its template, row {t} ({twho})"
            if want is None:        # nothing says what it should be: listed, not gated
                sev, tail = "low", f"the vanilla game never has {name} = {mf[name]}"
            elif kind == "same":
                sev, tail = "high", f"in the vanilla game {col} is {name}"
            else:
                sev, tail = "medium", f"in the vanilla game {name} = {mf[name]} goes with {col} = {want}"
            out.append(finding(AUDIT, "kept", f"{spec.table}:{rid}:{col}", sev,
                               f"{spec.table} {rid} ({who}): {col} is still {row.get(col)!r}, the value of {src}, but the "
                               f"mod's {name} is {mf[name]} where the template's is {tf[name]}; {tail}",
                               table=spec.table, row=rid, column=col, field=name, template=t, expected=want))
    return out


def audit(specs):
    """specs: [Rows], or a function port -> [Rows] (a port whose records are read when it is opened)."""
    def run(port):
        names = port.text("system_en")
        out = []
        for spec in (specs(port) if callable(specs) else specs):
            out += check(spec, port.vanilla_table(spec.table), port.table(spec.table), names)
        return out
    return run
