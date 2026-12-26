"""The shared builder behind a game's SNES id -> PR row map (data/<game>_idmap.json).

A game's id map module is a spec: its PATH, the keys its --check compares, the extra id tables its IdMap
reads, and a build(rom_path, gd, verbose) that matches the ROM's records to PR rows through snes_pr_map and
the helpers here. This module holds what every game shares:

    IdMap                  the loaded map: item / spell / monster / content / item_content, plus the
                           game's extra tables (TABLES: attribute -> doc key, read as {int: value})
    load(path, cls)        read a saved map
    pr_names(gd)           {(table, id): English name} and {"table:id": content id} through content.csv
    Builder                the output doc and take(), which records each pair, its score and the weak ones
    match_shops(gd, want)  SNES shops -> PR product groups by the items they share
    main(argv, ...)        the CLI: rebuild the map, or --check it against a fresh build
"""
import json
import sys

CONTENT_TYPE = {"item": 1, "weapon": 2, "armor": 3, "ability": 4}


class IdMap:
    TABLES = {}     # attribute -> doc key, each read as {int(k): v}

    def __init__(self, doc):
        self.doc = doc
        self.items = {int(k): tuple(v) for k, v in doc["items"].items()}
        self.spells = {int(k): v for k, v in doc["spells"].items()}
        self.monsters = {int(k): v for k, v in doc["monsters"].items()}
        for attr, key in self.TABLES.items():
            setattr(self, attr, {int(k): v for k, v in doc.get(key, {}).items()})
        self.contents = {(k.split(":")[0], int(k.split(":")[1])): v for k, v in doc["content"].items()}

    def item(self, snes_id):
        return self.items.get(snes_id)

    def spell(self, snes_id):
        return self.spells.get(snes_id)

    PARTY_OF = {}          # {SNES battle: the PR party that holds it} where the PR's order differs

    def party(self, formation):
        """The PR monster_party row of a SNES battle: battle i is party i + 1, but for the game's PARTY_OF."""
        return self.PARTY_OF.get(formation, formation + 1)

    def monster(self, snes_id):
        return self.monsters.get(snes_id)

    def content(self, row):
        return self.contents.get(tuple(row))

    def item_content(self, snes_id):
        r = self.item(snes_id)
        return self.content(r) if r else None


def load(path, cls=IdMap):
    with open(path, encoding="utf-8") as f:
        return cls(json.load(f))


def pr_names(gd):
    """{(table, id): English name} through content.csv."""
    from prkit import data
    msg = gd.messages("system")
    out, content = {}, {}
    inv = {v: k for k, v in CONTENT_TYPE.items()}
    for r in gd.table("content"):
        t = inv.get(int(r["type_id"]))
        if t:
            out[(t, int(r["type_value"]))] = data.strip_tags(msg.get(r["mes_id_name"], ""))
            content.setdefault(f"{t}:{r['type_value']}", int(r["id"]))
    return out, content


class Builder:
    """The doc a build fills: one dict per key, the content ids, scores and the weak pairs."""

    def __init__(self, gd, keys):
        self.names, self.content = pr_names(gd)
        self.out = {k: {} for k in keys}
        self.out.update({"content": self.content, "weak": [], "score": {}})

    def pn(self, table):
        return lambda r: self.names.get((table, int(r["id"])), "")

    def take(self, pairs, table, key="items", threshold=4.0, label=None):
        """Record (snes, pr row, score) pairs under key; items keep [table, id], the rest the PR id."""
        out = self.out
        for s, r, sc in pairs:
            out["score"][f"{key}:{s.id}"] = round(sc, 2)
            out[key][str(s.id)] = [table, int(r["id"])] if key == "items" else int(r["id"])
            if sc < threshold:
                pr = label(r) if label else self.names.get((table, int(r["id"])), "")
                out["weak"].append(f"{key} {s.id} {s.name} -> {table} {r['id']} {pr} ({sc:.1f})")


def match_shops(gd, wants):
    """[(shop index, {content id})] -> {str(shop): product group}: the group sharing most content, each once."""
    prod = {}
    for r in gd.table("product"):
        prod.setdefault(int(r["group_id"]), set()).add(int(r["content_id"]))
    scored = []
    for k, want in wants:
        for gid, have in prod.items():
            j = len(want & have) / max(1, len(want | have))
            if j >= 0.5:
                scored.append((j, k, gid))
    shops, used = {}, set()
    for j, k, gid in sorted(scored, reverse=True):
        if str(k) in shops or gid in used:
            continue
        shops[str(k)] = gid
        used.add(gid)
    return shops


def main(argv, build, path, keys, doc=None):
    """The id map CLI: rebuild and write the map, or --check it against a fresh build."""
    import argparse
    ap = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--rom")
    a = ap.parse_args(argv)
    built = build(a.rom)
    if a.check:
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
        diff = [k for k in keys if saved.get(k) != built.get(k)]
        print("saved map matches a fresh build" if not diff else f"differs from a fresh build in: {', '.join(diff)}")
        return 1 if diff else 0
    for w in built["weak"]:
        print("  weak:", w)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(built, f, indent=1, sort_keys=True)
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit("snes_idmap is the shared builder; run a game's id map module (ff4_idmap, ff5_idmap)")
