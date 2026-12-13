"""Weapon spell procs in a Pixel Remaster's battle_extra_data (any game: FF IV, V and VI share the format).

battle_extra_data.json `add_ability_weapon` ({weapon_id, ability_id, ability_per}): the weapon casts ability
ability_id ability_per % of the time. That ability is a *proc copy* of a spell: the spell's ability row with a few
columns of its own (each game's: FF VI gives it type 629 and no reflect or wait, FF V no group, MP or price) and a
content row (FF V names it after the spell; FF VI leaves it blank). A porter reads its own game's weapon records
(which spell each weapon casts) and calls these; the columns a copy owns are the game's data, passed in.

Tables are the porters' master tables (prdata.Table, prkit TableEdit): rows {id: {column: str}}. A table that
records what a mod writes (a `changed` set) gets the new rows added to it.
"""
import json
import os

GROUP = "battleextradata"
ASSET = "Assets/GameAssets/Serial/Data/BattleExtraData/battle_extra_data"   # .json under GROUP


def path(root):
    """battle_extra_data.json under a game's extracted data (or a port's output) folder."""
    return os.path.join(root, GROUP, *ASSET.split("/")) + ".json"


def load(root):
    with open(path(root), encoding="utf-8") as f:
        return json.load(f)


def vanilla_copies(entries, weapon_spell):
    """The proc copy the game already has for each spell its weapons cast.

    entries: the game's own add_ability_weapon; weapon_spell: {PR weapon: PR spell} read off the vanilla ROM's
    weapon records (first weapon wins when two cast one spell). Returns ({PR spell: copy}, weapons the ROM
    says proc but the data doesn't list, weapons the data lists but the ROM doesn't)."""
    listed = {e["weapon_id"]: e["ability_id"] for e in entries}
    copies, rom_only = {}, []
    for wid, spell in weapon_spell.items():
        if wid in listed:
            copies.setdefault(spell, listed[wid])
        else:
            rom_only.append(wid)
    return copies, rom_only, sorted(set(listed) - set(weapon_spell))


def _wrote(table, i):
    if isinstance(getattr(table, "changed", None), set):
        table.changed.add(i)


def new_copy(abilities, contents, spell, own, name_from=None):
    """A new proc copy of ability `spell` (its row as the mod has it, with the game's `own` columns; id and sort_id
    the new id) and its content row: a copy of content row name_from with type_value the copy (the battle shows
    the spell's name), or a blank one (no name). Returns (ability id, content id)."""
    k = max(abilities.rows) + 1
    row = dict(abilities.rows[spell])
    row.update({c: str(v) for c, v in own.items()})
    row.update(id=str(k), sort_id=str(k))
    abilities.rows[k] = row
    _wrote(abilities, k)
    cid = max(contents.rows) + 1
    if name_from is not None:
        crow = dict(contents.rows[name_from], id=str(cid), type_value=str(k))
    else:
        crow = {"id": str(cid), "mes_id_name": "None", "mes_id_battle": "None", "mes_id_description": "None",
                "icon_id": "0", "type_id": "4", "type_value": str(k)}
    contents.rows[cid] = crow
    _wrote(contents, cid)
    return k, cid


def synced(copy_row, vanilla_spell, mod_spell, own):
    """An existing proc copy carrying a mod's changes to its spell: every column the mod changed in the spell's
    row, except the ones the copy owns (own, id, sort_id). Equal to copy_row when the mod left the spell alone."""
    new = dict(copy_row)
    for col in copy_row:
        if col not in ("id", "sort_id") and col not in own and mod_spell.get(col) != vanilla_spell.get(col):
            new[col] = mod_spell[col]
    return new


def sync_copies(abilities, vanilla_abilities, copies, own):
    """synced() over {spell: copy}; returns the copies whose rows changed."""
    done = []
    for spell, cp in copies.items():
        if cp not in abilities.rows or spell not in vanilla_abilities.rows:
            continue
        new = synced(abilities.rows[cp], vanilla_abilities.rows[spell], abilities.rows[spell], own)
        if new != abilities.rows[cp]:
            abilities.rows[cp] = new
            _wrote(abilities, cp)
            done.append(cp)
    return done


def set_proc(entries, wid, ability, percent):
    """entries with weapon wid casting ability percent % of the time (1-100), in weapon order."""
    out = [e for e in entries if e["weapon_id"] != wid]
    out.append({"weapon_id": wid, "ability_id": ability, "ability_per": max(1, min(100, int(percent)))})
    out.sort(key=lambda e: e["weapon_id"])
    return out


def same(a, b):
    """Two entry lists the game reads alike (their order doesn't matter to it)."""
    key = lambda e: json.dumps(e, sort_keys=True)
    return sorted(map(key, a)) == sorted(map(key, b))


def compare(old, new):
    """(weapons that gained a proc, lost theirs, cast another ability) from one add_ability_weapon to another."""
    o = {e["weapon_id"]: e["ability_id"] for e in old}
    n = {e["weapon_id"]: e["ability_id"] for e in new}
    return sorted(set(n) - set(o)), sorted(set(o) - set(n)), sorted(w for w in set(n) & set(o) if n[w] != o[w])
