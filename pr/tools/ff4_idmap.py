"""FF IV SNES ids -> FF IV PR rows (the FF IV counterpart of idmap.py), built from the vanilla ROM and
the vanilla PR data and kept in data/ff4_idmap.json.

    python tools/ff4_idmap.py            # rebuild data/ff4_idmap.json and print the check
    python tools/ff4_idmap.py --check    # only check the saved map against vanilla

    import ff4_idmap as M4
    m = M4.load()
    m.item(1)            # ("weapon", 36)   SNES FireClaw -> PR weapon 36 (Fire Claw)
    m.spell(14)          # PR ability id of SNES attack 14 (Cure1 -> Cure)
    m.monster(0)         # PR monster id (SNES id + 1)
    m.character(0)       # PR character_status id of SNES character slot 0
    m.content(("weapon", 36))   # its content.csv id

How rows are linked (snes_pr_map.match): weapons by attack, hit% and name; armor by defense,
evasion and magic defense; items by name and price; spells by MP, power, hit%, element and name
(enemy attacks by name and power); characters by level, HP, MP and stats. Monsters keep their
order (PR monster = SNES + 1), checked by level. Every pair is scored; --check lists the weak ones.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ff4snes as F4  # noqa: E402
import snes_idmap as IM  # noqa: E402
import snes_pr_map as SM  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.normpath(os.path.join(HERE, "..", "data", "ff4_idmap.json"))
CONTENT_TYPE = IM.CONTENT_TYPE
ELEMENT_BITS = {0: 1, 1: 2, 2: 3, 3: 8, 4: 5, 5: 4}     # SNES element bit -> PR attribute_id (fire ice lit dark holy air)
KEYS = ("items", "spells", "monsters", "characters", "spell_lists", "level_tables", "shops")


class IdMap(IM.IdMap):
    TABLES = {"characters": "characters", "spell_lists": "spell_lists", "level_tables": "level_tables", "shops": "shops"}

    def character(self, slot):
        return self.characters.get(slot)


def load(path=PATH):
    return IM.load(path, IdMap)


pr_names = IM.pr_names


# --- building ---------------------------------------------------------------------------------


def build(rom_path=None, gd=None, verbose=True):
    from prkit import data
    gd = gd or data.GameData("ff4")
    g = F4.Game.load(rom_path or F4.vanilla_rom_path())
    b = IM.Builder(gd, ("items", "spells", "monsters", "characters"))
    names, content, out, take, pn = b.names, b.content, b.out, b.take, b.pn
    items = g.items()

    W = [r for r in gd.table("weapon") if int(r["id"]) > 1]
    weps = [it for it in items if 1 <= it.id < 96 and it.name]
    take(SM.match_ordered(weps, W, [(lambda s: s.equip["attack"], "attack", 3), (lambda s: s.equip["attackPct"], "accuracy_rate", 2),
                            (lambda s: s.price, "buy", 1)],
                  snes_name=lambda s: s.name, pr_name=pn("weapon"), name_weight=4), "weapon")
    A = [r for r in gd.table("armor") if int(r["id"]) > 4]
    arms = [it for it in items if 97 <= it.id < 176 and it.name]
    feats = [(lambda s: s.equip["attack"], "defense", 3), (lambda s: s.equip["attackPct"], "evasion_rate", 2),
             (lambda s: s.equip["magicDefense"], "ability_defense", 2),
             (lambda s: s.equip["magicDefensePct"], "ability_evasion_rate", 1), (lambda s: s.price, "buy", 1)]
    first = SM.match(arms, A, feats, snes_name=lambda s: s.name, pr_name=pn("armor"), name_weight=4)
    # the PR's armor type per SNES part (shield, helmet, body, arms), from the pairs the names agree on
    from collections import Counter
    votes = {}
    for s_, r, sc in first:
        if SM.name_score(s_.name, names.get(("armor", int(r["id"])), "")) >= 0.6:
            votes.setdefault(F4.armor_part(s_.id), Counter())[r["type_id"]] += 1
    part_type = {p: c.most_common(1)[0][0] for p, c in votes.items()}
    feats.append((lambda s: part_type.get(F4.armor_part(s.id)), "type_id", 4))
    take(SM.match_ordered(arms, A, feats, snes_name=lambda s: s.name, pr_name=pn("armor"), name_weight=4), "armor")
    # consumables: US names are unreliable here (several real items are called "Dummy") and the PR
    # re-priced some, so battle power, hit and the order the tables share decide
    I = list(gd.table("item"))
    its = [it for it in items if it.id >= 176 and (it.price or (it.name and it.name != "Dummy"))
           and not it.name.startswith("-") and it.name != "TrashCan"]   # menu entries, not items

    def use(k):
        return lambda s: s.use.get(k) if s.use else None
    # evidence from the tables that keep their order: monster drops/steals (PR monster = SNES + 1)
    Mt = gd.table("monster")
    sets = []
    for m in g.monsters():
        r = Mt.rows.get(m.id + 1)
        if r is None:
            continue
        sets.append(([d for d in m.drops if d not in (0, 255)],
                     [int(r[f"drop_content_id{k}"]) for k in range(1, 9) if int(r[f"drop_content_id{k}"])]
                     + [int(r[f"steal_content_id{k}"]) for k in range(1, 5) if int(r[f"steal_content_id{k}"])]))
    vote = SM.votes(sets)
    cid = {(t, int(i)): c for t, i, c in ((k.split(":")[0], k.split(":")[1], v) for k, v in content.items())}

    def drop_vote(s, r):
        return 6 * vote.get((s.id, cid.get(("item", int(r["id"])))), 0.0)
    take(SM.match_ordered(its, I, [(lambda s: s.price, "buy", 2), (use("power"), "standard_value", 1),
                                   (use("hit"), "accuracy_rate", 1)],
                          snes_name=lambda s: "" if s.name == "Dummy" else s.name, pr_name=pn("item"),
                          name_weight=4, min_score=2.5, pair_score=drop_vote), "item")

    # spells: SNES attack ids (0-71 player magic, 72+ enemy attacks) -> PR ability rows
    spells = g.spells()
    Ab = [r for r in gd.table("ability") if int(r["type_id"]) not in (4, 5, 6, 7, 8)]

    es_table = g.img.read("attackElementStatus")

    def elem(s):
        return es_table[s.props["element"]]["element"] if s.props["element"] < len(es_table) else None
    sname, ab_name = (lambda s: s.name), pn("ability")
    base_feats = [(lambda s: s.props["mpCost"], "use_value", 3), (lambda s: s.props["power"], "standard_value", 1),
                  (lambda s: s.props["hit"], "accuracy_rate", 1)]
    player = [s for s in spells if 1 <= s.id < 72 and s.name and s.name != "Dummy"]
    pool = [r for r in Ab if int(r["type_id"]) != 13]
    first = SM.match(player, pool, base_feats, snes_name=sname, pr_name=ab_name, name_weight=4, min_score=3.0)
    # categorical fields learned from the pairs the names agree on: element bits, effect, target
    el = SM.learn_map(first, elem, "attribute_id", (sname, ab_name))
    ef = SM.learn_map(first, lambda s: s.props["effect"], "battle_function_group_id", (sname, ab_name))
    tg = SM.learn_map(first, lambda s: s.props["target"], "battle_renge_id", (sname, ab_name))
    feats = base_feats + [(lambda s: el.get(elem(s)), "attribute_id", 2), (lambda s: ef.get(s.props["effect"]),
                          "battle_function_group_id", 2), (lambda s: tg.get(s.props["target"]), "battle_renge_id", 1)]
    take(SM.match_ordered(player, pool, feats, snes_name=sname, pr_name=ab_name, name_weight=4, min_score=3.0),
         "ability", "spells", threshold=6.0)
    enemy = [s for s in spells if 72 <= s.id < 192 and s.name and s.name != "Dummy"]
    taken = set(out["spells"].values())
    take(SM.match(enemy, [r for r in Ab if int(r["type_id"]) == 13 and int(r["id"]) not in taken], feats[1:],
                  snes_name=sname, pr_name=ab_name, name_weight=5, min_score=4.0), "ability", "spells", threshold=6.0)

    # monsters: same order (PR row = SNES id + 1), checked by level
    M = gd.table("monster")
    for m in g.monsters():
        r = M.rows.get(m.id + 1)
        if r is None:
            continue
        out["monsters"][str(m.id)] = m.id + 1
        if int(r["lv"]) != m.props["level"] and m.name not in ("Dummy", ""):
            out["weak"].append(f"monsters {m.id} {m.name} -> {m.id + 1} level {r['lv']} != {m.props['level']}")

    # characters: CharProp slots -> character_status rows
    cs = list(gd.table("character_status"))

    class C:
        def __init__(self, i, p):
            self.id, self.p, self.name = i, p, ""
    chars = [C(i, c["props"]) for i, c in enumerate(g.characters())]
    for s, r, sc in SM.match(chars, cs, [(lambda c: c.p["level"], "lv", 2), (lambda c: c.p["hp"], "hp", 3),
                                         (lambda c: c.p["mp"], "mp", 1), (lambda c: c.p["strength"], "strength", 1),
                                         (lambda c: c.p["agility"], "agility", 1), (lambda c: c.p["stamina"], "vitality", 1),
                                         (lambda c: c.p["intellect"], "intelligence", 1), (lambda c: c.p["spirit"], "spirit", 1)],
                             min_score=6):
        out["characters"][str(s.id)] = int(r["id"])

    # spell lists -> PR jobs (learning rows): the job whose learned spells match the list's
    L = list(gd.table("learning"))
    by_job = {}
    for r in L:
        by_job.setdefault(int(r["job_id"]), set()).add((int(r["value1"]), int(r["content_id"])))
    lists = g.spell_lists()
    sl = {}
    for k, v in lists.items():
        want = set()
        for lvl, sp in v["learned"]:
            pid = out["spells"].get(str(sp))
            c = content.get(f"ability:{pid}") if pid else None
            if c:
                want.add((lvl, c))
        best = max(by_job.items(), key=lambda kv: len(kv[1] & want), default=(None, set()))
        if best[0] is not None and len(best[1] & want) >= max(1, len(want) // 2):
            sl[str(k)] = best[0]
    out["spell_lists"] = sl

    # level tables -> exp_table / growth_curve groups: the character whose start level and HP gains match
    E = gd.table("growth_curve")
    groups = {}
    for r in E:
        groups.setdefault(int(r["group_id"]), {})[int(r["lv"])] = r
    lt = {}
    for k, t in enumerate(g.levels()):
        def agree(gr):
            n = 0
            for j, e in enumerate(t["entries"][:20]):
                row = gr.get(t["start"] + j + 1)
                n += bool(row) and int(row["hp_value1"]) == e["hp"]
            return n
        best = max(groups.items(), key=lambda kv: agree(kv[1]))
        if agree(best[1]) >= 10:
            lt[str(k)] = best[0]
    out["level_tables"] = lt

    # shops -> product groups: the group sharing most mapped items
    shops = IM.match_shops(gd, [(k, {content.get(f"{t}:{i}") for t, i in (out["items"].get(str(x), (None, None))
                                                                           for x in s)} - {None})
                                for k, s in enumerate(g.shops())])
    out["shops"] = shops

    if verbose:
        print(f"items {len(out['items'])}, spells {len(out['spells'])}, monsters {len(out['monsters'])}, "
              f"characters {len(out['characters'])}, spell lists {len(sl)}, level tables {len(lt)}, shops {len(shops)}; "
              f"{len(out['weak'])} weak")
    return out


def main(argv=None):
    return IM.main(argv, build, PATH, KEYS, __doc__)


if __name__ == "__main__":
    sys.exit(main())
