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
evasion and magic defense; consumables and key items by a written list (CONSUMABLES), checked by use and price; spells by MP, power, hit%, element and name (the US names'
real spells: US_SPELLS); enemy attacks by the monsters that use them (the SNES scripts beside the PR's own AI scripts,
ff4_ai.users), then name and power; characters by level, HP, MP and stats. Monsters keep their order (PR monster =
SNES + 1), checked by level. Every pair is scored; --check lists the weak ones.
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
# the US version's names of spells the remaster calls something else
US_SPELLS = {"Charm": "Confuse", "Mute": "Silence", "Armor": "Protect", "Fast": "Haste", "Bersk": "Berserk", "Wall": "Reflect",
             "White": "Holy", "Peep": "Scan", "Cure2": "Cura", "Cure3": "Curaga", "Cure4": "Curaja", "Heal": "Esuna", "Life1": "Life",
             "Life2": "Full-Life", "Size": "Mini", "Exit": "Teleport", "Piggy": "Pig", "Venom": "Poison", "Fire2": "Fira",
             "Fire3": "Firaga", "Ice-1": "Blizzard", "Ice-2": "Blizzara", "Ice-3": "Blizzaga", "Lit-1": "Thunder", "Lit-2": "Thundara",
             "Lit-3": "Thundaga", "Virus": "Bio", "Weak": "Tornado", "Stone": "Break", "Fatal": "Death", "Psych": "Osmose",
             "Meteo": "Meteor", "Nuke": "Flare", "Imp": "Goblin", "Dummy": "Cockatrice", "Mage": "Mind Flayer", "Chocb": "Chocobo",
             "Indra": "Ramuh", "Jinn": "Ifrit", "Mist": "Mist Dragon", "Levia": "Leviathan", "Leviatan": "Leviathan", "Baham": "Bahamut", "Flare": "Pyro"}
# enemy attacks few vanilla monsters use, so nothing but the name ties them
US_ATTACKS = {"Count": "Doom", "Tongue": "Lick", "Hug": "Embrace", "Blk.Hole": "Black Hole"}
# consumables and key items: SNES item -> PR item row
CONSUMABLES = {176: 35, 177: 36, 178: 37, 179: 38, 180: 39, 181: 40, 182: 41, 183: 44, 184: 45, 185: 53, 186: 54, 187: 50, 188: 51, 189: 52,
               190: 46, 191: 55, 192: 32, 193: 33, 194: 34, 195: 56, 196: 42, 197: 57, 198: 47, 199: 43, 200: 58, 201: 48, 202: 126,
               203: 49, 204: 18, 205: 19, 206: 1, 207: 2, 208: 3, 209: 4, 210: 5, 211: 6, 212: 8, 213: 9, 214: 10, 215: 11, 216: 12,
               217: 13, 218: 14, 219: 15, 220: 16, 221: 17, 222: 29, 223: 26, 224: 27, 225: 28, 226: 20, 227: 21, 229: 22, 230: 23,
               231: 75, 232: 76, 233: 77, 234: 78, 235: 24, 236: 59, 237: 25, 238: 70, 239: 67, 240: 63, 241: 65, 242: 71, 243: 73,
               244: 68, 245: 72, 246: 66, 247: 62, 248: 61, 249: 69, 250: 74}
PARTS = ("shield", "helmet", "body", "arms")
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
    items, lay = g.items(), g.layout

    from collections import Counter

    def usual(pairs, table, col, get):
        """{get(SNES item): the PR value of col its rows have}, from the pairs the names agree on: the value with most
        votes, of equal ones the value that has none better."""
        votes = Counter((get(s), r[col]) for s, r, _ in pairs
                        if SM.name_score(s.name, names.get((table, int(r["id"])), "")) >= 0.6)
        most = {}
        for (_, v), n in votes.items():
            most[v] = max(n, most.get(v, 0))
        out = {}
        for (k, v), n in sorted(votes.items(), key=lambda t: (t[1], t[1] - most[t[0][1]])):
            out[k] = v
        return out

    W = [r for r in gd.table("weapon") if int(r["id"]) > 1]
    weps = [it for it in items if it.kind == "weapon" and it.id and it.name]
    feats = [(lambda s: s.equip["attack"], "attack", 3), (lambda s: s.equip["attackPct"], "accuracy_rate", 2),
             (lambda s: s.price, "buy", 1)]
    first = SM.match(weps, W, feats, snes_name=lambda s: s.name, pr_name=pn("weapon"), name_weight=4)
    sort = usual(first, "weapon", "category_type", lambda s: s.symbol)     # the name's symbol -> the PR's sort of weapon
    feats.append((lambda s: sort.get(s.symbol), "category_type", 4))
    take(SM.match_ordered(weps, W, feats, snes_name=lambda s: s.name, pr_name=pn("weapon"), name_weight=4), "weapon")
    A = [r for r in gd.table("armor") if int(r["id"]) > 4]
    arms = [it for it in items if it.part in PARTS and it.name]
    feats = [(lambda s: s.equip["attack"], "defense", 3), (lambda s: s.equip["attackPct"], "evasion_rate", 2),
             (lambda s: s.equip["magicDefense"], "ability_defense", 2),
             (lambda s: s.equip["magicDefensePct"], "ability_evasion_rate", 1), (lambda s: s.price, "buy", 1)]
    first = SM.match(arms, A, feats, snes_name=lambda s: s.name, pr_name=pn("armor"), name_weight=4)
    part_type = usual(first, "armor", "type_id", lambda s: s.part)         # shield, helmet, body, arms
    feats.append((lambda s: part_type.get(s.part), "type_id", 4))
    take(SM.match_ordered(arms, A, feats, snes_name=lambda s: s.name, pr_name=pn("armor"), name_weight=4), "armor")
    # consumables: the US names are unreliable (a dozen real items are called "Dummy"), the PR re-priced some and gave
    # others new powers, so the pairs are written down (CONSUMABLES) and only checked here: what the item does
    # (ff4_effects) or its price must be the PR row's too
    import ff4_effects as FX
    I = gd.table("item")
    es, fg = g.img.read("attackElementStatus"), gd.table("function_group")
    for s, pid in CONSUMABLES.items():
        it, r = items[s], I.rows[pid]
        does = False
        if it.use and int(r["battle_function_group_id"]) in fg.rows:
            f = fg[int(r["battle_function_group_id"])]
            u = FX.use(it.use, es, item=s, exceptions=lay.exceptions())
            does = [int(f[f"function{k}_id"]) for k in (1, 2, 3) if int(f[f"function{k}_id"])] == [x[0] for x in u.functions]
        out["items"][str(s)] = ["item", pid]
        out["score"][f"items:{s}"] = float(4 * does + 2 * (it.price == int(r["buy"])) + 4 * SM.name_score(it.name, names.get(("item", pid), "")))
        if not does and it.price != int(r["buy"]):
            out["weak"].append(f"items {s} {it.name} -> item {pid} {names.get(('item', pid), '')}: neither its use nor its price")

    # spells: SNES attack ids (0-71 player magic, 72+ enemy attacks) -> PR ability rows
    spells = g.spells()
    Ab = [r for r in gd.table("ability") if int(r["type_id"]) not in (4, 5, 6, 7, 8)]

    es_table = g.img.read("attackElementStatus")

    def elem(s):
        return es_table[s.props["element"]]["element"] if s.props["element"] < len(es_table) else None
    sname, ab_name = (lambda s: s.name), pn("ability")
    base_feats = [(lambda s: s.props["mpCost"], "use_value", 3), (lambda s: s.props["power"], "standard_value", 1),
                  (lambda s: s.props["hit"], "accuracy_rate", 1)]
    player = [s for s in spells if 1 <= s.id < 72 and s.name and (s.name != "Dummy" or s.id == 51)]
    pname = lambda s: US_SPELLS.get(s.name, s.name)  # noqa: E731
    pool = [r for r in Ab if int(r["type_id"]) not in (9, 13) or int(r["type_id"]) == 9 and int(r["use_value"])]
    first = SM.match(player, pool, base_feats, snes_name=pname, pr_name=ab_name, name_weight=4, min_score=3.0)
    # categorical fields learned from the pairs the names agree on: element bits, effect, target
    el = SM.learn_map(first, elem, "attribute_id", (pname, ab_name))
    ef = SM.learn_map(first, lambda s: s.props["effect"], "battle_function_group_id", (pname, ab_name))
    tg = SM.learn_map(first, lambda s: s.props["target"], "battle_renge_id", (pname, ab_name))
    feats = base_feats + [(lambda s: el.get(elem(s)), "attribute_id", 2), (lambda s: ef.get(s.props["effect"]),
                          "battle_function_group_id", 2), (lambda s: tg.get(s.props["target"]), "battle_renge_id", 1)]
    take(SM.match_ordered(player, pool, feats, snes_name=pname, pr_name=ab_name, name_weight=8, min_score=3.0),
         "ability", "spells", threshold=6.0)

    # monsters: same order (PR row = SNES id + 1), checked by level
    M = gd.table("monster")
    for m in g.monsters():
        r = M.rows.get(m.id + 1)
        if r is None:
            continue
        out["monsters"][str(m.id)] = m.id + 1
        if int(r["lv"]) != m.props["level"] and m.name not in ("Dummy", ""):
            out["weak"].append(f"monsters {m.id} {m.name} -> {m.id + 1} level {r['lv']} != {m.props['level']}")

    # the summons' own attacks (what the call turns into): the PR's rows that cost nothing
    taken = set(out["spells"].values())
    summons = [s for s in spells if 77 <= s.id < 94 and s.name]
    take(SM.match(summons, [r for r in Ab if int(r["type_id"]) == 9 and not int(r["use_value"])],
                  feats[1:], snes_name=pname, pr_name=ab_name, name_weight=6, min_score=6.0), "ability", "spells", threshold=6.0)
    # enemy attacks: who uses them says more than a name the remaster changed
    import ff4_ai
    share = ff4_ai.users(g, {int(k): v for k, v in out["monsters"].items()})

    def used(s, r):
        both, score = share.get((s.id, int(r["id"])), (0, 0.0))
        return (12 if both > 1 else 4) * score
    enemy = [s for s in spells if 94 <= s.id < 192 and s.name and s.name != "Dummy"]
    named = [r for r in Ab if int(r["type_id"]) == 13 and int(r["id"]) not in taken and ab_name(r)]
    take(SM.match(enemy, named, feats[1:], snes_name=lambda s: US_ATTACKS.get(s.name, s.name), pr_name=ab_name, name_weight=5,
                  min_score=6.6, pair_score=used),
         "ability", "spells", threshold=6.0)

    out["spells"]["131"] = 214                        # Hatch, which only the PR's own scripts for the eggs name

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

    # an actor's level table -> the growth_curve / exp_table group of the PR character the actor's record is
    by_actor = dict(zip(g.actor_ids(), range(F4.CHAR_COUNT)))
    lt = {str(a): int(gd.table("character_status")[out["characters"][str(slot)]]["growth_curve_group_id"])
          for a, slot in by_actor.items() if str(slot) in out["characters"]}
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
