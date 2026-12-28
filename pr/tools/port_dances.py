"""Dances: the mod's step table (SNES CF/FE80, 8 dances x 4 steps) onto the PR's step groups.

The PR keeps each dance's steps in ability_random_group (invocation_rate in percent):
  group 1..8    on the dance's own background: the 4 steps, 37/37/19/7
  group 37..44  elsewhere: ability 262 (stumble) 50, then the steps 18/18/10/4
and picks the group by background itself (ActSelectDance). Vanilla's SNES odds were
7/6/2/1 of 16 for steps 1-4.

The mod (3.0 choreography.asm): the 4 bytes are Shift / Repeat / Uncommon / Rare; a dance is
Repeat (10/16) on its own background, Shift (10/16) elsewhere, then Uncommon 5/16 and Rare
1/16, and never stumbles (profile.dance_rules names these rules). Other mods: the steps change, the
PR's odds stay.
"""
import os

import ff6snes as S
import idmap as M
import port_misses
import prdata as P
import seed_rules

TABLE = 0x0FFE80
NATIVE, ELSEWHERE, STUMBLE = 1, 37, 262


def steps(rom):
    d = rom.data
    out = []
    for k in range(8):
        ids = [M.spell(d[TABLE + 4 * k + j]) for j in range(4)]
        out.append(ids)
    return out


def port(van, mod, tables, log, profile=None, messages=None):
    arg = tables.setdefault("ability_random_group", P.Table("ability_random_group"))
    rows = {}
    for r in arg:
        rows.setdefault(int(r["group_id"]), []).append(int(r["id"]))
    vs, ms = steps(van), steps(mod)
    alternate_rates = getattr(profile, "dance_alternate_rates", None)
    changed, checked = set(), 0
    for k, (v, m) in enumerate(zip(vs, ms)):
        native, elsewhere = rows.get(NATIVE + k, []), rows.get(ELSEWHERE + k, [])
        # the PR's groups must hold vanilla's steps in vanilla's order before we touch them
        if [int(arg[i]["ability_id"]) for i in native] != v:
            log(f"dances: group {NATIVE + k} isn't vanilla's dance {k} {v}; left alone")
            continue
        lost = [TABLE + 4 * k + j for j, a in enumerate(m) if a is None]
        if lost:
            # an attack the PR has no ability for (idmap.spell): "None" in a row makes the game stop reading the table there,
            # so that step stays vanilla's
            port_misses.REC.add_unknown("dances", {f"dance {k}: attack {mod.data[at]:#04x} has no ability": 1 for at in lost})
            log(f"dances: dance {k} keeps {len(lost)} of vanilla's steps (attacks without an ability: {[hex(mod.data[at]) for at in lost]})")
            m = [v[j] if a is None else a for j, a in enumerate(m)]
        steps_else = [i for i in elsewhere if int(arg[i]["ability_id"]) != STUMBLE]
        stumble = [i for i in elsewhere if int(arg[i]["ability_id"]) == STUMBLE]
        checked += 1
        if alternate_rates:
            shift, repeat, uncommon, rare = m
            plan = [(native, [repeat, uncommon, rare, shift], [*alternate_rates, 0]),
                    (steps_else, [shift, uncommon, rare, repeat], [*alternate_rates, 0]),
                    (stumble, [STUMBLE], [0])]
        elif seed_rules.now().dances_never_stumble:
            # elsewhere as on the dance's own background
            plan = [(native, m, None), (steps_else, m, [int(arg[i]["invocation_rate"]) for i in native]), (stumble, [STUMBLE], [0])]
        else:
            plan = [(native, m, None), (steps_else, m, None)]
        for ids, abilities, rates in plan:
            for n, i in enumerate(ids):
                r = dict(arg[i])
                r["ability_id"] = str(abilities[n])
                if rates is not None:
                    r["invocation_rate"] = str(rates[n])
                if r != arg[i]:
                    arg.rows[i] = r
                    changed.add(i)
    log(f"dances: {checked} dances, {len(changed)} step rows changed" + (" (mod odds, no stumble)" if mod else ""))
    return {"ability_random_group": changed}


def describe_steps(mod, messages, tables=None):
    """The seed mod's -dda (dance abilities displayed): each dance's description lists its four steps
    (PR dance abilities 164-171; step names as the mod's text has them, else the PR's, without the icon a name
    starts with: a description shows its code as text)."""
    import re
    names = dict(P.messages())
    names.update(messages)
    content = (tables or {}).get("content") or P.Table("content")   # with the attacks the porter made rows for
    key = {(r["type_id"], int(r["type_value"])): r for r in content}
    n = 0
    for k, ids in enumerate(steps(mod)):
        dance = key.get(("4", 164 + k))
        if not dance:
            continue
        step_names = [re.sub(r"<[^>]*>", "", names.get(key[("4", a)]["mes_id_name"], "")).strip() for a in ids if a and ("4", a) in key]
        step_names = [name for name in step_names if name]
        if step_names:
            messages[dance["mes_id_description"]] = " / ".join(step_names)
            n += 1
    return n


RAGE_ABILITY_TYPE = 625   # the PR's Rage abilities (800 + SNES monster id; data_a = the PR monster id)
RAGES = 0x0F4600          # SNES: 256 monsters x 2 attack bytes (0xEE Battle, 0xEF the monster's special)
SPECIAL_BYTE = 0x1F       # in a monster's 32-byte record (S.ENEMIES): what its special does


def special_words(b, names, tables=None):
    """What a SNES special byte does, in the PR's words: the status it gives (the PR's own name
    for it, port_specials.status_condition), "2.5x dmg" for a stronger hit, "Drain HP" /
    "Drain MP" / "Remove Reflect"; "" where nothing shows (Death without its second bit, Near
    Fatal, Hide; a no-damage multiplier)."""
    import re
    import port_specials
    n, no_damage = b & 0x3F, b >> 6 & 1
    if n < 0x20:
        if n in (7, 9, 29):
            return ""
        cond = port_specials.status_condition(n)
        conds = (tables or {}).get("condition") or P.Table("condition")
        try:
            key = conds[cond]["mes_id_name"] if cond is not None else ""
        except KeyError:
            key = ""
        return re.sub(r"<[^>]*>", "", names.get(key, "")).strip()
    if n < 0x30:
        return "" if no_damage else f"{1 + (n - 0x1F) / 2:.1f}x dmg"
    return {0x30: "Drain HP", 0x31: "Drain MP", 0x32: "Remove Reflect"}.get(n, "")


def second_attack_texts(van, mod, tables, messages):
    """Each Rage's second attack as one line, for a mod whose Rage menu shows only that (its first
    is always Battle: the seed mod's menus/rage.py): a spell by the PR's name for it, the
    monster's special as "<its PR name>: <special_words>". van / mod: the ROMs (ff6snes images).
    Returns {SNES monster id: text} for describe_rages (rages it can't name are left out)."""
    import re
    import port_specials
    content = tables.get("content") or P.Table("content")
    by4 = {int(r["type_value"]): r for r in content if r["type_id"] == "4"}
    names = dict(P.messages())
    names.update(messages)
    mo = tables.get("monster") or P.Table("monster")
    groups = {}
    for r in tables.get("ability_random_group") or P.Table("ability_random_group"):
        if int(r["invocation_rate"]) > 0:
            groups.setdefault(int(r["group_id"]), []).append(r)
    base, size, _ = S.ENEMIES
    out = {}
    for e in range(256):
        x = mod.data[RAGES + 2 * e + 1]
        if x == 0xFF:
            continue
        aid = 1 if x == 0xEE else port_specials.special_of(van, mod, e) if x == 0xEF else M.spell(x)
        row = by4.get(aid) if aid is not None else None
        name = re.sub(r"<[^>]*>", "", names.get(row["mes_id_name"], "")).strip() if row else ""
        if not name and x != 0xEE:
            # a spell the PR gives the Rage under another id (SNES 0x82 Shock): the rage's own rows' attack
            try:
                g = int(mo[e + 1]["rage_ability_random_group_id"])
            except (KeyError, ValueError):
                g = None
            for r in groups.get(g, []):
                a = int(r["ability_id"])
                key = by4[a]["mes_id_name"] if a != 1 and a in by4 else ""
                name = re.sub(r"<[^>]*>", "", names.get(key, "")).strip()
                if name:
                    break
        if not name:
            continue
        if x == 0xEF:
            words = special_words(mod.data[base + size * e + SPECIAL_BYTE], names, tables)
            name = f"{name}: {words}" if words else name
        out[e] = name
    return out


def describe_rages(texts, tables, messages):
    """Each Rage's two attacks in its description, as the mod's Rage menu shows them (its
    ragedance_descriptions.asm). texts: {SNES monster id: (first attack, second attack)}, the
    mod's own words, or {SNES monster id: "one line"} shown as it is (second_attack_texts: a
    menu that shows only the second attack); any other Rage gets its two abilities' names from its ability_random_group
    rows (as ported). The PR's Rage abilities have content rows without a description key: each
    gets its own message key per PR monster id, which the battle's ability list and the Skills menu show.
    Returns {"content": changed row ids}."""
    import re
    content = tables.setdefault("content", P.Table("content"))
    mo = tables.get("monster") or P.Table("monster")
    arg = tables.get("ability_random_group") or P.Table("ability_random_group")
    names = dict(P.messages())
    names.update(messages)
    by4 = {int(r["type_value"]): r for r in content if r["type_id"] == "4"}
    groups = {}
    for r in arg:
        groups.setdefault(int(r["group_id"]), []).append(r)

    def plain(key):
        return re.sub(r"<[^>]*>", "", names.get(key, "")).strip()

    def frac(rate, total):
        share = rate / total if total else 0
        for label, v in (("2/3", 2 / 3), ("1/3", 1 / 3), ("1/2", 1 / 2)):
            if abs(share - v) < 0.03:
                return label
        return f"{round(100 * share)}%"

    changed, own, made = set(), 0, 0
    for r in tables.get("ability") or P.Table("ability"):
        if r["type_id"] != str(RAGE_ABILITY_TYPE):
            continue
        aid, mid = int(r["id"]), int(r["data_a"])
        row = by4.get(aid)
        if row is None or mid < 1:
            continue
        e = mid - 1
        if e in texts:
            if isinstance(texts[e], str):
                text = texts[e]
            else:
                a, b = texts[e]
                text = f"2/3: {a}; 1/3: {b}"
            own += 1
        else:
            try:
                g = int(mo[mid]["rage_ability_random_group_id"])
            except (KeyError, ValueError):
                continue
            rates = {}   # by name: the PR splits a special over two rows (two ability ids, one name)
            for x in groups.get(g, []):
                a = int(x["ability_id"])
                name = plain(by4[a]["mes_id_name"]) if a in by4 else ""
                if name and int(x["invocation_rate"]) > 0:
                    rates[name] = rates.get(name, 0) + int(x["invocation_rate"])
            if not rates:
                continue
            picks = sorted(rates.items(), key=lambda p: -p[1])
            total = sum(rates.values())
            text = "; ".join(f"{frac(rate, total)}: {name}" for name, rate in picks[:2]) if len(picks) > 1 else picks[0][0]
            made += 1
        key = f"MSG_MOD_RAGE_INF_{mid:03d}"
        if row["mes_id_description"] != key:
            row["mes_id_description"] = key
            changed.add(int(row["id"]))
        messages[key] = text
    return {"content": changed}, own, made
