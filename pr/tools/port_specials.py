"""Monster special attacks (SNES enemy byte 31 + the special-attack name table).

The PR has one ability per distinct special (type 3, named MSG_MON_ATK_nn), in its own order
and shared by every monster whose special is the same: 390 "Hit" serves some 40 bosses. It
is NOT 377 + monster index (that held for 25 monsters; using it rewrote other monsters'
specials and the PR's event abilities 696 "do nothing" and 735 "everyone vanishes", which
broke the Whelk - 2026-11-07). pr_specials() reads each monster's special from its own data,
plan() decides which ability carries the mod's special for each monster: the shared one rebuilt
in place when every monster sharing it gets the same mod byte, else a copy of it for the
monsters the mod changed (COPY_BASE + n; their compiled AI, Rage and Sketch use it). The PR's
own versions are hand-made and don't follow the SNES byte, so where the mod changed a monster's
byte the ability is rebuilt from the SNES meaning (vanilla handler C2/3302, the mod keeps every
bit; c2.asm:2256 SpecialAttStam):
  bit 7      unblockable           -> content_flag_group_id 1 (can't be dodged)
  bit 6      no damage (status only) -> no damage functions, system 5
  0x00-0x1F  inflict status n       -> function 9 (value1 = PR condition id)
  0x20-0x2F  damage x(1 + (n-0x1F)/2) -> damage; the multiplier is exported for the plugin
  0x30/0x31  drain HP / MP          -> function 13 (+77 for MP), as the PR's drains
  0x32-0x3F  remove Reflect         -> left as the PR has it
Damage = functions 2 (physical) + 23 (special attack), system 3. Monsters whose byte the mod
kept keep the PR's version. Names follow the profile's text policy. Abilities with different
SNES names can get separate text keys even when the PR shares one key between them.
Rebuilt specials also get separate abilities when their SNES names differ, even if their
effects are identical.
"""
from collections import Counter

import ff6snes as S
import port_resist as R
import prdata as P

SPECIAL_NAMES = 0x0FD0D0, 10, 384  # CF/D0D0
COPY_BASE = 7700   # copies of a shared special for monsters the mod gave a different one
NAME_COPY_BASE = 7900   # keep name splits clear of existing specials and monster item abilities
# specials of monsters the PR gives none (their special is other abilities, or it has none), below the AI markers
# (port_ai MARK_TURN 7680) and above ai_compile's scaled copies (7600-7635), so no other copy's id moves
LACKING_BASE, LACKING_END = 7640, 7680
DAMAGE = {(2, 0, 0, 0), (23, 0, 0, 0)}
DRAIN_HP = {(13, 1, 100, 1)}
DRAIN_MP = {(13, 2, 100, 1), (77, 2, 0, 0)}  # the PR's own MP-drain special
UNBLOCKABLE_FLAG = "1"
LAST = {}  # {"multipliers": {ability id: the mod multiplier / vanilla's}} for the plugin
# the profile runs the mod's own AI scripts (port.py sets it): their Special (0xEF) needs an ability even where the mod
# kept the byte of a monster the PR gives no special
SNES_AI = False
# profiles.rom_bits, the parts a profile's rom_battle_bits takes from the ROM (port.py sets it). Here "specials": the mod's
# bytes mean vanilla's. The specials the PR lacks, a copy's unblockable bit from its byte, and the bytes no vanilla monster
# has (the two tables below, Reflect taken off)
ROM_BITS = frozenset()
# SNES statuses a special can set that status_condition's tables give as something else (what a monster's immunity
# to Image or its initial statuses became) or not at all, as the PR's own attacks set them: Image (Fenrir), Frozen
# (Northern Cross), Life 3 (its spell), Float (its spell)
SPECIAL_STATUS = {0x0A: 19, 0x19: 32, 0x1A: 31, 0x1F: 17}
# statuses an enemy's hit can't give in the PR: the attack keeps its damage and loses the status. Near Fatal follows
# HP on both, Chanting is only a pose; Magitek, Dance, Rage and Morph are read from the target's own command, dance,
# monster or gauge, which someone hit by one doesn't have; Hidden is no status there, and Interceptor's is his owner's
NO_STATUS = {0x03: "Magitek", 0x09: "Near Fatal", 0x10: "Dance", 0x18: "Rage", 0x1B: "Morph", 0x1C: "Chanting",
             0x1D: "Hidden", 0x1E: "Interceptor"}
LIFT_REFLECT = {(12, 2002, 0, 0)}   # the PR's Eraser and Devil Claw: 0x32 and up


_SPECIALS = None
_PLANS = {}
LACKING = set()  # the last plan's ids of specials the PR lacks (their name copies too)


def pr_specials():
    """{SNES monster e: the vanilla PR ability of its special attack}, for monsters that have one.

    A special is a type-3 ability named MSG_MON_ATK_nn. The monster's AI script and its Control
    (Relm) group name it: the one such ability they use, or the Control group's one when the AI
    uses others too (Siegfried's two). Rage groups often hold a second skill instead, so they
    don't count. Monsters with none (their special is made of other abilities: Inviz) are left
    out."""
    global _SPECIALS
    if _SPECIALS is not None:
        return _SPECIALS
    import ai_corpus
    ab, mo = P.Table("ability"), P.Table("monster")
    groups = {}
    for r in P.Table("ability_random_group"):
        groups.setdefault(int(r["group_id"]), []).append(int(r["ability_id"]))
    scripts = P.Table("monster_ai_script")
    keys = {int(r["type_value"]): r["mes_id_name"] for r in P.Table("content") if r["type_id"] == "4"}

    def special(a):
        return a in ab.rows and ab[a]["type_id"] == "3" and keys.get(a, "").startswith("MSG_MON_ATK_")

    out = {}
    for e in range(384):
        m = mo.rows.get(e + 1)
        if m is None:
            continue
        name = scripts.rows.get(int(m["script_id"]), {}).get("script_name")
        doc = ai_corpus.load_pr(name) if name else None
        ai = {a for x in (doc or {}).get("Mnemonics", []) if x["mnemonic"].endswith("Act") or x["mnemonic"] == "ActForTarget"
              for a in x["operands"]["iValues"] if special(a)}
        control = {a for a in groups.get(int(m["release_ability_random_group_id"]), []) if special(a)}
        found = ai | control
        if len(found) == 1:
            out[e] = found.pop()
        elif len(control) == 1:
            out[e] = next(iter(control))
    _SPECIALS = out
    return out


SPECIAL = 0xEF    # an AI script's "the monster's special attack"


def moved_bosses(van, mod):
    """The vanilla bosses a mod put at a new number past the vanilla table, by their AI script to the letter, when it uses
    their special: they keep the PR's own routine (port_monster_ext), whose script names the special of the old number."""
    if not S.extended(mod, "monsters"):
        return set()
    import port_monster_ext
    import snes_ai
    rows = P.Table("monster")
    theirs = [script for script in (snes_ai.script(mod, e) for e in port_monster_ext.new_monsters(mod))
              if any(SPECIAL in args for part in script for name, args in part if name in ("attack", "random"))]
    return {j for j in range(384) if rows.rows.get(j + 1, {}).get("boss") == "1" and snes_ai.script(van, j) in theirs}


def plan(van, mod):
    """{SNES monster e: PR ability carrying its mod special}, plus what to write:
    (owner, {ability: (template ability, the mod byte, [monsters])}). An ability shared by monsters
    the mod treats alike is rebuilt in place, unless a boss moved to another number still uses it (moved_bosses);
    otherwise each mod byte that changed gets its own copy (COPY_BASE + n, in a fixed order) and the shared one
    stays the PR's. When a rebuilt ability
    has multiple SNES names, each name after the first gets a further copy of the same effect."""
    key = (id(van), id(mod))
    if key in _PLANS:
        owner, writes, lacking_ids = _PLANS[key]
        LACKING.clear()
        LACKING.update(lacking_ids)
        return owner, writes
    specials = pr_specials()
    ve, be = S.enemies(van), S.enemies(mod)
    sharers = {}
    for e, a in specials.items():
        sharers.setdefault(a, []).append(e)
    owner, writes, n = dict(specials), {}, 0
    kept = {specials[j] for j in moved_bosses(van, mod) if j in specials}
    for a in sorted(sharers, key=lambda a: (a in kept, a)):
        es = sorted(sharers[a])
        changed = {}
        for e in es:
            if ve[e].raw[31] == be[e].raw[31] or (S.blank_enemy(mod, e) and not S.blank_enemy(van, e)):
                continue                   # The mod kept it (or emptied the slot: the PR's monster stays)
            if build(be[e].raw[31]) is None:
                continue                   # a byte the rebuild doesn't cover: the PR's stays
            # grouped by vanilla's multiplier too: the plugin's correction is per ability
            changed.setdefault((be[e].raw[31], multiplier(ve[e].raw[31])), []).append(e)
        if not changed:
            continue
        if a not in kept and len(changed) == 1 and sum(map(len, changed.values())) == len(es):
            ((byte, _), who), = changed.items()
            writes[a] = (a, byte, who)     # every monster sharing it: rebuilt in place
            continue
        for (byte, _), who in sorted(changed.items()):
            cid = COPY_BASE + n
            n += 1
            writes[cid] = (a, byte, who)
            for e in who:
                owner[e] = cid

    # a monster the PR gives no special (pr_specials leaves it out) still has the mod's byte: its own ability, built
    # from the PR's commonest special (the plain-hit one most bosses share), one per distinct byte. The AI's Special
    # (0xEF), Rage and Sketch fell back to Fight: a mod's Ninja lost Vanish, Spirit Sleep, Maiden Imp, Magic Pot x4,
    # Gold/Red Dragon x1.5 (audit 2026-12-18). Not for a mod that kept the byte (the PR made those its own way).
    lacking_ids = set()
    if sharers and "specials" in ROM_BITS:
        base = max(sharers, key=lambda a: (len(sharers[a]), -a))
        lacking = {}
        for e in range(min(len(ve), len(be), 384)):
            if e in specials or S.blank_enemy(mod, e) or ve[e].raw[31] == be[e].raw[31] and not SNES_AI:
                continue
            if build(be[e].raw[31]) is None:
                continue
            lacking.setdefault(be[e].raw[31], []).append(e)
        for i, (byte, who) in enumerate(sorted(lacking.items())):
            cid = LACKING_BASE + i
            if cid >= LACKING_END:
                raise ValueError(f"more than {LACKING_END - LACKING_BASE} specials the PR lacks")
            writes[cid] = (base, byte, who)
            lacking_ids.add(cid)
            for e in who:
                owner[e] = cid

    names = [S.decode_name(raw).strip() for raw in mod.table(*S.layout(mod, "special_names", SPECIAL_NAMES))]
    next_name_copy = NAME_COPY_BASE
    next_lacking = LACKING_BASE + len(lacking_ids)   # theirs stay in their own range: the 7900s keep their ids
    for aid, (template, byte, who) in sorted(writes.items()):
        by_name = {}
        for e in who:
            by_name.setdefault(names[e], []).append(e)
        if len(by_name) < 2 or "" in by_name:
            continue
        first, *others = by_name.values()
        writes[aid] = (template, byte, first)
        for group in others:
            if aid in lacking_ids:
                cid = next_lacking
                next_lacking += 1
                if cid >= LACKING_END:
                    raise ValueError(f"more than {LACKING_END - LACKING_BASE} specials the PR lacks")
                lacking_ids.add(cid)
            else:
                cid = next_name_copy
                next_name_copy += 1
            writes[cid] = (template, byte, group)
            for e in group:
                owner[e] = cid
    _PLANS[key] = (owner, writes, lacking_ids)
    LACKING.clear()
    LACKING.update(lacking_ids)
    return owner, writes


def special_of(van, mod, e, default=None):
    """The PR ability monster e's mod special uses (default when the PR gives it none)."""
    return plan(van, mod)[0].get(e, default)


def multiplier(b):
    """Damage multiplier of a SNES special byte (1 if it isn't a 0x20-0x2F damage special)."""
    n = b & 0x3F
    return 1 + (n - 0x1F) / 2 if 0x20 <= n < 0x30 and not b & 0x40 else 1.0


def status_condition(n):
    """SNES status bit (0-31) -> PR condition id, from the porter's learned tables."""
    if "specials" in ROM_BITS and n in SPECIAL_STATUS:
        return SPECIAL_STATUS[n]
    for table in (R.ENEMY_IMMUNE, R.PROTECT, R.ENEMY_INITIAL):
        if n in table and table[n]:
            return table[n][0]
    return None


def build(b):
    """SNES special byte -> (functions, system_id, unblockable, multiplier) or None."""
    n, no_damage, unblockable = b & 0x3F, b >> 6 & 1, b >> 7 & 1
    funcs, mult = set(), 1.0
    if n < 0x20:
        if "specials" in ROM_BITS and n in NO_STATUS:
            cond = None
        else:
            cond = status_condition(n)
            if cond is None:
                return None
            funcs.add((9, cond, 0, 0))
        if not no_damage:
            funcs |= DAMAGE
    elif n < 0x30:
        if no_damage:
            funcs = set()  # no damage and no status: does nothing (the mod 0x60/0x61)
        else:
            funcs = set(DAMAGE)
            mult = 1 + (n - 0x1F) / 2
    elif n == 0x30:
        funcs = DAMAGE | DRAIN_HP
    elif n == 0x31:
        funcs = set(DRAIN_MP)
    elif "specials" in ROM_BITS:
        funcs = set(LIFT_REFLECT) if no_damage else DAMAGE | LIFT_REFLECT   # C2/3332
    else:
        return None
    system = "5" if no_damage or n == 0x31 else "3"
    return funcs, system, unblockable, mult


class FunctionGroups:
    def __init__(self, tables):
        self.fg = tables.setdefault("function_group", P.Table("function_group"))
        self.index = {}
        for r in self.fg:
            self.index.setdefault(self.funcs(r), int(r["id"]))
        self.changed = set()

    @staticmethod
    def funcs(row):
        return frozenset((int(row[f"function{k}_id"]), int(row[f"function{k}_value1"]), int(row[f"function{k}_value2"]),
                          int(row[f"function{k}_value3"])) for k in (1, 2, 3) if row[f"function{k}_id"] != "0")

    def get(self, funcs):
        funcs = frozenset(funcs)
        if not funcs:
            return 0
        if funcs in self.index:
            return self.index[funcs]
        gid = max(self.fg.rows) + 1
        row = {"id": str(gid)}
        for k, f in enumerate(sorted(funcs), 1):
            for c, v in zip(("id", "value1", "value2", "value3"), f):
                row[f"function{k}_{c}"] = str(v)
        for k in range(len(funcs) + 1, 4):
            for c in ("id", "value1", "value2", "value3"):
                row[f"function{k}_{c}"] = "0"
        self.fg.rows[gid] = row
        self.index[funcs] = gid
        self.changed.add(gid)
        return gid


def port(van, mod, tables, messages, log, profile=None):
    ab = tables.setdefault("ability", P.Table("ability"))
    content = tables.setdefault("content", P.Table("content"))
    groups = FunctionGroups(tables)
    ability_content = {int(r["type_value"]): r for r in content if r["type_id"] == "4"}
    game_text = P.messages()
    ve, be = S.enemies(van), S.enemies(mod)
    owner, writes = plan(van, mod)
    changed, mults, changed_content = set(), {}, set()
    for aid, (template, byte, who) in sorted(writes.items()):
        funcs, system, unblockable, mult = build(byte)
        if aid != template and aid in ab.rows:
            raise ValueError(f"special copy {aid} would overwrite an ability")
        row = dict(ab[template])
        row["id"] = str(aid)
        row["battle_function_group_id"] = str(groups.get(funcs))
        row["system_id"] = system
        if unblockable:
            row["content_flag_group_id"] = UNBLOCKABLE_FLAG
        elif row["content_flag_group_id"] == UNBLOCKABLE_FLAG and "specials" in ROM_BITS:
            # the template's (a mod's Slurm, Crawler and Asura copies couldn't be dodged; their bytes have no bit 7)
            row["content_flag_group_id"] = "0"
        if aid in LACKING:
            # no vanilla special to keep: the row's own multiplier is the mod's (as port_monster_ext's), not the
            # template's x1.5, and the plugin adds nothing
            row["process_prog"], row["data_a"] = ("multiply", str(round(100 * mult))) if funcs & DAMAGE and mult != 1.0 else ("None", "0")
            ratio = 1.0
        else:
            # the PR applies vanilla's multiplier itself, keyed on the monster (seen: the mod's
            # Phalanx, vanilla x2 / the mod x3, hit for x2); the plugin adds the mod's on top of it
            ratio = multiplier(byte) / multiplier(ve[who[0]].raw[31])
        if abs(ratio - 1.0) > 1e-6:
            mults[aid] = round(ratio, 4)
        if row != ab.rows.get(aid):
            ab.rows[aid] = row
            changed.add(aid)
        if aid != template and aid not in ability_content:
            src = ability_content[template]
            cid = max(content.rows) + 1
            copy = dict(src, id=str(cid), type_value=str(aid))
            content.rows[cid] = ability_content[aid] = copy
            changed_content.add(cid)
    LAST.clear()
    LAST.update(multipliers=mults)
    rename_all = getattr(profile, "rename_all", False)
    vn = [S.decode_name(x).strip() for x in van.table(*SPECIAL_NAMES)]
    bn = [S.decode_name(x).strip() for x in mod.table(*S.layout(mod, "special_names", SPECIAL_NAMES))]
    sharers = {}
    for e, a in owner.items():
        sharers.setdefault(a, []).append(e)
    names_by_key = {}
    for aid, row in ability_content.items():
        key = row["mes_id_name"]
        if key not in game_text:
            continue
        es = sharers.get(aid, ())
        names = {bn[e] for e in es}
        name = None
        if len(names) == 1 and (rename_all or any(vn[e] != bn[e] for e in es)):
            name = names.pop() or None
        names_by_key.setdefault(key, []).append((aid, row, name))

    named = 0
    for key, entries in names_by_key.items():
        if not any(name for _, _, name in entries):
            continue
        base_name = messages.get(key, game_text[key])
        names = {name or base_name for _, _, name in entries}
        if len(names) == 1:
            messages[key] = names.pop()
            named += 1
            continue
        # Keep the shared key for its original text and give renamed abilities their own keys.
        for aid, row, name in entries:
            if name and name != base_name:
                new_key = f"MSG_PORT_MONSTER_ATK_{aid}"
                row["mes_id_name"] = new_key
                messages[new_key] = name
                changed_content.add(int(row["id"]))
                named += 1
    copies = sum(1 for aid, (t, _, _) in writes.items() if aid != t)
    lost = {}
    for _, byte, who in writes.values():
        if "specials" in ROM_BITS and byte & 0x3F in NO_STATUS:
            lost.setdefault(NO_STATUS[byte & 0x3F], []).extend(who)
    if lost:
        log("monster special attacks that land without their status (port_specials.NO_STATUS): "
            + "; ".join(f"{s}: {sorted(w)}" for s, w in sorted(lost.items())))
    log(f"monster special attacks: {len(owner)} monsters assigned specials ({len(sharers)} abilities); "
        f"{len(writes) - copies} rebuilt from the mod's byte in place, {copies} copies for monsters a shared special no "
        f"longer fits ({', '.join(f'{aid}: {sorted(w)}' for aid, (t, _, w) in sorted(writes.items()) if aid != t)}), "
        f"{len(mults)} with a damage multiplier (plugin), {len(groups.changed)} new function groups, {named} names; "
        f"no special in the PR's data: {sorted(set(range(384)) - set(owner))}")
    return {"ability": changed, "function_group": groups.changed, "content": changed_content}
