"""FF V SNES ids -> FF V PR rows (the FF V counterpart of idmap.py and ff4_idmap.py), built from the
RPGe ROM (build/ff5/ffv_rpge.sfc, dev only) and the vanilla PR data, kept in data/ff5_idmap.json.

    python tools/ff5_idmap.py            # rebuild data/ff5_idmap.json and print the check
    python tools/ff5_idmap.py --check    # only check the saved map against a fresh build

    import ff5_idmap as M5
    m = M5.load()
    m.item(2)            # ("weapon", <PR id>)  SNES Knife
    m.spell(0x12)        # PR ability id of SNES spell $12 (Cure)
    m.monster(0)         # PR monster id of SNES monster 0 (Goblin)
    m.job(0)             # PR job id of SNES job 0 (Knight)
    m.content(("weapon", 3))

How rows are linked (snes_pr_map.match): weapons by attack, price and name; armor by defense,
evasion, magic defense, magic evasion and price; items by price and name; spells by MP and name;
monsters by level, HP, MP, EXP, gil, attack and speed (the PR adds rows among the bosses, so the
order only holds in stretches); jobs by name; shops by the PR product group sharing most items.
Every pair is scored; the build lists the weak ones.

The map is built once on the dev PC; players never need a ROM (it ships as data).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ff5snes as F5  # noqa: E402
import snes_idmap as IM  # noqa: E402
import snes_pr_map as SM  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.normpath(os.path.join(HERE, "..", "data", "ff5_idmap.json"))
CONTENT_TYPE = IM.CONTENT_TYPE
SONGS = range(87, 95)                   # the bard's songs
SONG_ANCHOR = ("Requiem", "Requiem")    # the one song with the same name in both games (RPGe's, the PR's)
SONG_SCORE = 6.0                        # placed by order inside the block (port_ff5.SPELL_TRUST takes it)
KEYS = ("items", "spells", "monsters", "jobs", "shops", "pictures")


class IdMap(IM.IdMap):
    TABLES = {"jobs": "jobs", "shops": "shops"}
    # The PR put three of Exdeath's fights in another order: the castle's (SNES monster 311, 32768 HP), the last one
    # (275, 49001 HP: only party 504 has the script that brings Neo Exdeath) and Galuf's (333, 50000 HP).
    PARTY_OF = {473: 496, 495: 504, 503: 474}

    def job(self, snes_id):
        return self.jobs.get(snes_id)

    def drawn_as(self, gfx):
        """The PR monster with the picture of an SNES monster_gfx record, in its colors if one has them; or None."""
        same = {k: v for k, v in self.doc["pictures"].items() if k.startswith(gfx[:2].hex())}
        return self.monster(same.get(gfx.hex(), min(same.values()))) if same else None


def load(path=PATH):
    return IM.load(path, IdMap)


pr_names = IM.pr_names


# --- building ---------------------------------------------------------------------------------


def _real(name):
    """Not one of RPGe's placeholder names for unused slots."""
    return bool(name) and not name.startswith(("Item0000", "ItemMagic")) and name not in ("Empty", "by RPGe", "Item")


def build(rom_path=None, gd=None, verbose=True):
    from prkit import data
    gd = gd or data.GameData("ff5")
    g = F5.Game.load(rom_path)
    b = IM.Builder(gd, ("items", "spells", "monsters", "jobs", "shops"))
    names, content, out, take, pn = b.names, b.content, b.out, b.take, b.pn
    msg = gd.messages("system")
    items = g.items()

    W = [r for r in gd.table("weapon") if int(r["id"]) > 1]
    weps = [it for it in items if it.kind == "weapon" and it.id >= 2 and _real(it.name)]
    take(SM.match_ordered(weps, W, [(lambda s: s.props["power"], "attack", 3), (lambda s: s.price, "buy", 2)],
                          snes_name=lambda s: s.name, pr_name=pn("weapon"), name_weight=4), "weapon")
    A = list(gd.table("armor"))
    arms = [it for it in items if it.kind == "armor" and _real(it.name)]
    take(SM.match_ordered(arms, A, [(lambda s: s.props["defense"], "defense", 3), (lambda s: s.props["evade"], "evasion_rate", 1),
                                    (lambda s: s.props["mdefense"], "ability_defense", 2),
                                    (lambda s: s.props["mevade"], "ability_evasion_rate", 1), (lambda s: s.price, "buy", 2)],
                          snes_name=lambda s: s.name, pr_name=pn("armor"), name_weight=4), "armor")
    I = list(gd.table("item"))
    its = [it for it in items if it.kind == "item" and _real(it.name)]
    take(SM.match_ordered(its, I, [(lambda s: s.price, "buy", 2)], snes_name=lambda s: s.name, pr_name=pn("item"),
                          name_weight=4, min_score=2.5), "item")

    # spells: 0-86 magic and summons, 87-254 songs, blue magic, monster attacks and effects
    spells = [s for s in g.spells() if _real(s.name)]
    Ab = list(gd.table("ability"))
    sname, ab_name = (lambda s: s.name), pn("ability")
    # RPGe's names often differ from the PR's (Ice/Blizzard, Bolt/Thunder), but the PR keeps the SNES
    # order inside each group (spellblade, white, black, time, summons, ...), so the order prior
    # learned from the confident pairs outweighs a name
    feats = [(lambda s: s.props["mp_cost"], "use_value", 2)]
    player = [s for s in spells if s.id < F5.SPELL_NAMES]
    # the shift that lines up the most MP costs and names over the whole run (PR 90 + SNES id in 1.0)
    rows = {int(r["id"]): r for r in Ab}

    def agree(off):
        n = 0.0
        for s in player:
            r = rows.get(s.id + off)
            if r is not None:
                n += (int(r["use_value"]) == s.props["mp_cost"]) + SM.name_score(s.name, ab_name(r))
        return n
    off = max(range(0, max(rows) + 1), key=agree)
    mp_ok = sum(1 for s in player if s.id + off in rows and int(rows[s.id + off]["use_value"]) == s.props["mp_cost"])
    if mp_ok >= 0.9 * len(player):
        for s in player:
            r = rows.get(s.id + off)
            if r is not None:
                out["spells"][str(s.id)] = int(r["id"])
                out["score"][f"spells:{s.id}"] = round(2 * (int(r["use_value"]) == s.props["mp_cost"])
                                                       + 3 * SM.name_score(s.name, ab_name(r)), 2)
        out["spell_offset"] = off
    else:
        take(SM.match_ordered(player, Ab, feats, snes_name=sname, pr_name=ab_name, name_weight=3, min_score=3.0,
                              strong=6.0, prior_weight=6.0), "ability", "spells", threshold=6.0)
    # 87 and up (songs, summon effects, dances, blue magic, monster attacks) move in blocks, each with
    # its own shift (summon effects + 82, blue magic and monster attacks + 253), and the PR keeps
    # extra copies of many names: the run vote places them
    # the bard's songs: RPGe names them after what they do (Power Song), the PR's English gives them titles (Sinewy
    # Etude), so no name links them; both games keep them in one block in the same order, the Requiem's name the anchor
    song = {ab_name(r): int(r["id"]) for r in Ab if ab_name(r) == SONG_ANCHOR[1]}
    anchor = next((s.id for s in spells if s.name == SONG_ANCHOR[0] and s.id in SONGS), None)
    if song and anchor is not None:
        for s in spells:
            if s.id in SONGS:
                out["spells"][str(s.id)] = song[SONG_ANCHOR[1]] + s.id - anchor
                out["score"][f"spells:{s.id}"] = SONG_SCORE
    taken = set(out["spells"].values())
    rest = [s for s in spells if s.id >= F5.SPELL_NAMES and str(s.id) not in out["spells"]]
    pool = [r for r in Ab if int(r["id"]) not in taken]

    def mp_agrees(s, r):
        return s.props["mp_cost"] == 0 or int(r["use_value"]) in (0, s.props["mp_cost"])
    runs = SM.match_runs(rest, pool, sname, ab_name, agree=mp_agrees,
                         confirm=lambda s, r: s.props["mp_cost"] > 0 and int(r["use_value"]) == s.props["mp_cost"])
    take(runs, "ability", "spells", threshold=6.0)
    # placed by the run vote (their score is the vote count, not a name score): the porter trusts these
    out["spell_runs"] = sorted(s.id for s, r, votes in runs)
    taken = set(out["spells"].values())
    left = [s for s in rest if str(s.id) not in out["spells"]]
    take(SM.match(left, [r for r in pool if int(r["id"]) not in taken and ab_name(r)], feats,
                  snes_name=sname, pr_name=ab_name, name_weight=5, min_score=5.7),   # a real name match
         "ability", "spells", threshold=6.0)

    # monsters: PR id = SNES id + 1 through the regular monsters; the boss half shifts in stretches
    M = list(gd.table("monster"))     # row 1 is Goblin (FF IV and VI keep a blank row 1)

    def mname(r):
        return data.strip_tags(msg.get(r["mes_id_name"], ""))
    mons = [m for m in g.monsters() if m.name or m.props["hp"] > 100]
    take(SM.match_ordered(mons, M, [(lambda s: s.props["level"], "lv", 2), (lambda s: s.props["hp"], "hp", 3),
                                    (lambda s: s.props["mp"], "mp", 1), (lambda s: s.props["exp"], "exp", 1),
                                    (lambda s: s.props["gil"], "gill", 1), (lambda s: s.props["attack"], "attack", 1),
                                    (lambda s: s.props["speed"], "agility", 1), (lambda s: s.props["defense"], "defense", 1),
                                    (lambda s: s.props["mdefense"], "ability_defense", 1)],
                          snes_name=lambda s: s.name, pr_name=mname, name_weight=3, min_score=5.0),
         "monster", "monsters", threshold=8.0, label=mname)
    # 309, a second Melusine no battle has, isn't in the PR: its nearest row is one of the PR's copies of Necrophobe,
    # which goes with Necrophobe (snes_port.carry_to_copies)
    out["monsters"].pop("309", None)
    # each picture (its monster_gfx record) -> the first monster drawn with it
    out["pictures"] = {}
    for m in mons:
        if str(m.id) in out["monsters"]:
            out["pictures"].setdefault(m.gfx.hex(), m.id)

    # jobs: by name
    J = list(gd.table("job"))

    class Job:
        def __init__(self, d):
            self.id, self.name, self.stats = d["id"], d["name"], d["stats"]   # strength, agility, vitality, magic
    jobs = [Job(j) for j in g.jobs() if j["name"]]
    jname = (lambda r: data.strip_tags(msg.get(r["mes_id_name"], "")))
    take(SM.match(jobs, J, [(lambda s: s.stats[0], "strength", 2), (lambda s: s.stats[1], "agility", 2),
                            (lambda s: s.stats[2], "vitality", 2), (lambda s: s.stats[3], "magic", 2)],
                  snes_name=lambda s: s.name, pr_name=jname, name_weight=4, min_score=5.0),
         "job", "jobs", threshold=8.0, label=jname)

    # shops -> product groups: the group sharing most mapped items (magic shops sell spells)
    wants = []
    for k, (typ, ids) in enumerate(g.shops()):
        if (typ & 7) == 0:      # a magic shop
            want = {content.get(f"ability:{out['spells'].get(str(x))}") for x in ids}
        else:
            want = {content.get(f"{t}:{i}") for t, i in (out["items"].get(str(x), (None, None)) for x in ids)}
        wants.append((k, want - {None}))
    out["shops"] = IM.match_shops(gd, wants)

    if verbose:
        print(f"items {len(out['items'])} of {len(weps) + len(arms) + len(its)}, spells {len(out['spells'])} of "
              f"{len(spells)}, monsters {len(out['monsters'])} of {len(mons)}, jobs {len(out['jobs'])}, "
              f"shops {len(out['shops'])} of {len(g.shops())}; {len(out['weak'])} weak")
    return out


def main(argv=None):
    return IM.main(argv, build, PATH, KEYS, __doc__)


if __name__ == "__main__":
    sys.exit(main())
