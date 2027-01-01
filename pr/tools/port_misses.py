"""What a port could not carry over, as a list: port_misses.json beside port_report.txt in the port's folder.

    .venv/Scripts/python tools/port_misses.py show  <port folder | port_misses.json>
    .venv/Scripts/python tools/port_misses.py check <port folder | port_misses.json> --accepted <accepted.json>
    .venv/Scripts/python tools/port_misses.py accept <port folder | port_misses.json> --accepted <accepted.json> [--why TEXT]

The porter converts a mod's values with tables learned from vanilla (tools/learn.py) and builds each spell on a
vanilla template row. When a mod's value has no translation, the template's value stays, and nothing said so: a mod's
RegenX kept one target, its 101/255 hit rates kept 150 and 75-120, nine two-element spells kept one element, and
Flurry's extra hits kept vanilla's power (2026-12-18/19; each found in play). This module lists every such place at
the end of a port, so a port that drops more than the last one is seen before a player sees it.

The list, by section (each entry has a stable "key"):

  kept     a spell whose SNES field differs from its template's while every PR column that field decides still holds
           the template's value. Fields with columns of their own (FIELD_COLUMNS: accuracy, elements, targets, mp,
           power); any other field (flags, effect, status) counts when none of the battle columns moved at all.
  twins    a PR row no SNES record reaches (outside idmap's image: a monster's variant of a spell, a Coliseum copy of
           a monster) that shares its name with a row the port changed, and still holds vanilla's value in a column
           where vanilla had the two equal. port_spells.sync_ability_copies and port.sync_monster_copies follow the
           close copies; this lists what they leave.
  unknown  the porters' own "not portable as data" counters (port_effects, port_resist, the command list), and a
           step the port skipped after an error and went on without (stage "steps": the room overlays, the events);
           an item, money or an esper the mod's events give and no script of the port does (stage "gifts": event_diff.py --effects).
  lookups  (not gated) every learned lookup that had no entry: column, SNES field, value, how often, which rows. A
           lookup may be answered another way afterwards (a spell's element set gets a group of its own): `kept`
           says whether the row ended up with the template's value.

`check` exits 1 when the list holds an entry the accepted list doesn't (a mod repository keeps its accepted list,
each with a reason: pr/data/port_misses_accepted.json), and names accepted entries that no longer occur. With no
accepted list it passes and says how many entries nobody reviewed. Chests, Coliseum wagers and monster places are
not in the list: their own porter steps and port-check's oracle rules cover them.
"""
import json
import os
import sys
from collections import Counter

FILE = "port_misses.json"
ACCEPTED = "port_misses_accepted.json"   # in a mod repository's pr/data
VERSION = 1
GATED = ("kept", "twins", "unknown")
FOREIGN = 40            # people and doors whose event isn't code; the original game has 1, a mod of its layout a few

# a spell record's field -> the ability columns it decides
FIELD_COLUMNS = {
    "accuracy": ("accuracy_rate",),
    "elements": ("attribute_id", "attribute_group_id"),
    "targets": ("renge_id", "battle_renge_id", "menu_renge_id"),
    "mp": ("use_value",),
    "power": ("standard_value", "data_a", "data_b", "data_c", "battle_function_group_id"),
}
# the columns that hold what an ability does in battle: a field outside FIELD_COLUMNS counts as kept when none moved
BATTLE_COLUMNS = ("attribute_id", "attribute_group_id", "use_value", "standard_value", "adding_hit_rate",
                  "valid_hit_rate", "weak_hit_rate", "attack_count", "accuracy_rate", "Impact_status",
                  "condition_group_id", "renge_id", "menu_renge_id", "battle_renge_id", "content_flag_group_id",
                  "invalid_reflection", "invalid_boss", "resistance_attribute", "reaction_type",
                  "menu_function_group_id", "battle_function_group_id", "process_prog", "data_a", "data_b", "data_c")
OWN_COLUMNS = ("id", "sort_id", "battle_effect_asset_id")   # a row's own: never compared


class Recorder:
    """What the porters report while they run: the row being ported, lookups with no entry, unknown counters."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.where = None
        self.lookups = {}
        self.unknown = Counter()

    def at(self, table, row):
        """The row the porter is on: a lookup miss after this is listed under it."""
        self.where = (table, int(row))

    def lookup(self, fm, value):
        key = (fm.pr_col, fm.snes_field, value)
        e = self.lookups.setdefault(key, {"count": 0, "rows": set()})
        e["count"] += 1
        if self.where:
            e["rows"].add(self.where)

    def add_unknown(self, stage, counter):
        for what, n in counter.items():
            self.unknown[(stage, str(what))] += n


REC = Recorder()


def start():
    """A port begins: an empty recorder, and learn.FieldMap.convert reporting its misses to it."""
    import learn
    REC.reset()
    learn.on_miss = REC.lookup


def _byte(v):
    return f"0x{v:02X}" if isinstance(v, int) else str(v)


def spell_kept(sp, M):
    """`kept` entries for the spell porter's rows (sp: port_spells.SpellPorter after every stage; M: idmap)."""
    import port_spells as PS
    out = []
    mod = {s.id: s for s in sp.bsp}
    slot = {M.spell(i): i for i in sorted(mod) if i != 255 and M.spell(i) is not None}
    for k in sorted(sp.templates):
        row = sp.ab.rows.get(k)
        snes = slot.get(k)
        tmpl = sp.vsp[sp.templates[k]]
        trow = sp.vab.rows.get(M.spell(tmpl.id))
        if row is None or trow is None or snes is None:
            continue
        b, t = PS.spell_record(mod[snes]), PS.spell_record(tmpl)
        battle = [c for c in BATTLE_COLUMNS if c in row and c in trow]
        moved = [c for c in battle if row[c] != trow[c]]
        for field in sorted(b):
            if b[field] == t[field]:
                continue
            cols = [c for c in FIELD_COLUMNS.get(field, battle) if c in row and c in trow]
            if not cols or any(row[c] != trow[c] for c in cols):
                continue
            if field not in FIELD_COLUMNS and moved:
                continue
            out.append({"key": f"ability:{k}:{field}", "table": "ability", "row": k, "snes_spell": snes,
                        "name": (mod[snes].name or "").strip(), "template": (tmpl.name or "").strip(),
                        "template_spell": tmpl.id, "field": field, "snes_template": _byte(t[field]),
                        "snes_mod": _byte(b[field]), "kept": {c: row[c] for c in cols[:6]}})
    return out


def twins(table, vanilla, ported, names, reached):
    """`twins` entries for one table. vanilla / ported: prdata.Table; names: {row id: name key}; reached: the row ids
    an SNES record maps to (idmap's image: the mod decides those itself)."""
    by_name = {}
    for rid, key in names.items():
        if key and key != "None" and rid in vanilla.rows and rid in ported.rows:
            by_name.setdefault(key, []).append(rid)
    cols = [c for c in vanilla.columns if c not in OWN_COLUMNS]
    out = []
    for key, rids in sorted(by_name.items()):
        sources = [s for s in rids if s in reached and ported.rows[s] != vanilla.rows[s]]
        for u in sorted(rids):
            if u in reached:
                continue
            best = None
            for s in sources:
                vs, ps, vu, pu = vanilla.rows[s], ported.rows[s], vanilla.rows[u], ported.rows[u]
                stale = [c for c in cols if c in ps and c in pu and vu[c] == vs[c] and ps[c] != vs[c] and pu[c] == vu[c]]
                if stale and (best is None or len(stale) > len(best[1])):
                    best = (s, stale)
            if best:
                s, stale = best
                out.append({"key": f"{table}:{u}", "table": table, "row": u, "source": s, "name": key,
                            "columns": {c: {"kept": ported.rows[u][c], "source": ported.rows[s][c]} for c in stale[:12]},
                            "column_count": len(stale)})
    return out


def collect(sp, tables, M, P):
    """The whole list as a dict (finish writes it). sp: the port's SpellPorter; tables: the port's tables."""
    kept = spell_kept(sp, M)
    spell_rows = {M.spell(s) for s in range(256)} - {None}
    content = P.Table("content")
    ability_names = {int(r["type_value"]): r["mes_id_name"] for r in content if r["type_id"] == "4"}
    tw = twins("ability", sp.vab, sp.ab, ability_names, spell_rows)
    mo = tables.get("monster")
    if mo is not None:
        van = P.Table("monster")
        reached = {M.monster(e) for e in range(384)} | set(getattr(M, "MONSTER_EXT", {}).values())
        tw += twins("monster", van, mo, {rid: r["mes_id_name"] for rid, r in van.rows.items()}, reached)
    unknown = [{"key": f"{stage}:{what}", "stage": stage, "what": what, "count": n}
               for (stage, what), n in sorted(REC.unknown.items())]
    lookups = [{"column": col, "field": field, "value": _byte(value), "count": e["count"],
                "rows": [f"{t}:{r}" for t, r in sorted(e["rows"])][:40]}
               for (col, field, value), e in sorted(REC.lookups.items(), key=lambda kv: (kv[0][0], kv[0][1], str(kv[0][2])))]
    return {"version": VERSION, "counts": {"kept": len(kept), "twins": len(tw), "unknown": len(unknown),
                                           "lookups": len(lookups)},
            "kept": kept, "twins": tw, "unknown": unknown, "lookups": lookups}


def finish(out_dir, mod_name, sp, tables, log, M, P):
    """End of a port: write <out_dir>/port_misses.json and say what it holds in the port's report."""
    doc = collect(sp, tables, M, P)
    doc["mod"] = mod_name
    with open(os.path.join(out_dir, FILE), "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, indent=1)
        f.write("\n")
    c = doc["counts"]
    log(f"misses: {c['kept']} spell fields kept their template's value, {c['twins']} PR-only rows left behind their "
        f"twin, {c['unknown']} kinds not portable as data; {c['lookups']} learned lookups had no entry ({FILE})")
    for e in doc["kept"][:12]:
        log(f"  kept: ability {e['row']} {e['name']}: {e['field']} {e['snes_template']} -> {e['snes_mod']} "
            f"(template {e['template']}), still {e['kept']}")
    if c["kept"] > 12:
        log(f"  ... {c['kept'] - 12} more in {FILE}")
    return doc


FIRST_ESPER = 0x36      # an event names an esper by its spell's number


def gifts(rom_path, out_dir, M):
    """What the mod's events give (items, money, espers) and no script of the port does, as `unknown` entries of stage "gifts".
    A profile whose scenes don't come from the remaster's (native_bits = False) has its own check."""
    import event_diff
    import port_native_bits
    try:
        mod = port_native_bits.program(rom_path)
    except (IndexError, ValueError):
        return          # (no event code: a port from shipped tables)
    if len(mod.bad_entries) > FOREIGN:
        return          # (its maps keep their events in a layout of their own: what was read here isn't code)
    changes = event_diff.effect_changes(port_native_bits.program(None), mod)
    for name, args, at in event_diff.not_ported(changes, out_dir, M.item_content, esper=lambda n: M.esper_content(n - FIRST_ESPER),
                                                given=event_diff.effects(mod)):
        REC.unknown["gifts", f"{name[:-4]} {next(iter(args.values()))} ({', '.join(at[:4])})"] += 1


# --- the list on disk: show, check, accept ------------------------------------------------------------------------

def load(path):
    if os.path.isdir(path):
        path = os.path.join(path, FILE)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def keys(doc):
    """{key: (section, entry)} of the gated sections"""
    return {e["key"]: (sec, e) for sec in GATED for e in doc.get(sec, [])}


def load_accepted(path):
    """{key: why}; a missing file is no list at all (None)"""
    if not path or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    return {e["key"]: e.get("why", "") for e in doc.get("accepted", [])}


def describe(sec, e):
    if sec == "kept":
        return (f"ability {e['row']} {e['name']}: {e['field']} {e['snes_template']} -> {e['snes_mod']} but "
                f"{', '.join(f'{c}={v}' for c, v in e['kept'].items())} (template {e['template']})")
    if sec == "twins":
        cols = ", ".join(f"{c} {v['kept']} (twin {v['source']})" for c, v in list(e["columns"].items())[:4])
        more = e["column_count"] - min(4, len(e["columns"]))
        return f"{e['table']} {e['row']} ({e['name']}) behind {e['source']}: {cols}" + (f", +{more} columns" if more > 0 else "")
    return f"{e['stage']}: {e['what']} x{e['count']}"


def compare(doc, accepted):
    """-> (new [(key, section, entry)], gone [key]): entries not accepted, accepted keys that no longer occur.
    An accepted key may be a pattern (fnmatch: "monster:5*", one reason for a whole class)."""
    import fnmatch
    have = keys(doc)
    acc = list(accepted or {})
    exact = {k for k in acc if not any(ch in k for ch in "*?[")}
    patterns = [k for k in acc if k not in exact]
    covered = lambda k: k in exact or any(fnmatch.fnmatchcase(k, p) for p in patterns)
    new = [(k, sec, e) for k, (sec, e) in sorted(have.items()) if not covered(k)]
    gone = sorted([k for k in exact if k not in have]
                  + [p for p in patterns if not any(fnmatch.fnmatchcase(k, p) for k in have)])
    return new, gone


def cmd_show(a):
    doc = load(a.port)
    print(f"{doc.get('mod', '?')}: " + ", ".join(f"{n} {k}" for k, n in doc["counts"].items()))
    for sec in GATED:
        for e in doc.get(sec, []):
            print(f"  {sec:<7} {e['key']}: {describe(sec, e)}")
    if a.lookups:
        for e in doc.get("lookups", []):
            print(f"  lookup  {e['column']} from {e['field']}={e['value']} x{e['count']}: {', '.join(e['rows'][:8])}")
    return 0


def cmd_check(a):
    doc = load(a.port)
    accepted = load_accepted(a.accepted)
    total = sum(len(doc.get(s, [])) for s in GATED)
    if accepted is None:
        print(f"[misses] {doc.get('mod', '?')}: {total} entries, none reviewed (no accepted list"
              + (f" at {a.accepted}" if a.accepted else "") + "): pass. `port_misses.py accept` starts one.")
        return 0
    new, gone = compare(doc, accepted)
    for k in gone:
        print(f"[misses] no longer occurs (take it off the accepted list): {k}")
    for k, sec, e in new:
        print(f"[misses] NEW {sec} {k}: {describe(sec, e)}")
    print(f"[misses] {doc.get('mod', '?')}: {total} entries, {len(accepted)} accepted, {len(new)} new, {len(gone)} gone: "
          + ("FAIL" if new else "PASS"))
    return 1 if new else 0


def cmd_accept(a):
    doc = load(a.port)
    old = load_accepted(a.accepted) or {}
    have = keys(doc)
    why = a.why or "not reviewed yet"
    new, _ = compare(doc, old)   # (entries a pattern already covers stay covered by it)
    patterns = [{"key": k, "why": w} for k, w in old.items() if any(ch in k for ch in "*?[")]
    rows = patterns + [{"key": k, "why": old.get(k, why), "what": describe(*have[k])} for k in sorted(have)
                       if k in old or k in {n[0] for n in new}]
    os.makedirs(os.path.dirname(os.path.abspath(a.accepted)), exist_ok=True)
    with open(a.accepted, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"_about": "tools/port_misses.py: the port's misses looked at and kept, each with why. "
                             "`check` fails on a miss that isn't here.", "accepted": rows}, f, indent=1)
        f.write("\n")
    print(f"[misses] {a.accepted}: {len(rows)} accepted ({len(new)} added, "
          f"{len([k for k in old if k not in {r['key'] for r in rows}])} dropped)")
    return 0


def main(argv=None):
    import argparse
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("show")
    p.add_argument("port")
    p.add_argument("--lookups", action="store_true", help="the learned lookups with no entry too")
    p.set_defaults(fn=cmd_show)
    p = sub.add_parser("check")
    p.add_argument("port")
    p.add_argument("--accepted", help=f"the mod's accepted list (its pr/data/{ACCEPTED})")
    p.set_defaults(fn=cmd_check)
    p = sub.add_parser("accept")
    p.add_argument("port")
    p.add_argument("--accepted", required=True)
    p.add_argument("--why", help="the reason written on entries the list doesn't hold yet")
    p.set_defaults(fn=cmd_accept)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
