"""The item effects the Pixel Remaster's FF VI decides by an item's id, as data for the kit's ItemTables (Ff6/ItemTables.cs).

The SNES game gives every item its effects as bits of its 30-byte record; the remaster carries most of them as
table columns (port_effects.py), but tests the rest against ids in its code. A mod that moves such an effect to
another item, or puts another item in that slot, needs the test moved with it. EFFECTS names each effect, the item
bit or weapon special that gives it on the SNES, and where the remaster keeps its ids: a field, or the method that
holds them (ItemTables.Relics.cs).

    tables(van, mod)    [{"effect", "type", "member", "kind", "key", "game": [...], "mod": [...]}], where "game" is
                        what the remaster's list holds (the vanilla ROM's items with the effect: the plugin checks
                        it before it writes) and "mod" the mod's items, each {"item_id", "content_id", "name"}.

An item_id of 0 marks an item the game's list can't name: an accessory list holds armor ids and is matched with the
accessory slots only, so a weapon or a helmet with the effect is counted by its content id.

    wearers(mod, effect)    the content ids of the items with one of UNCODED, the effects the remaster has nowhere
                            (the plugin plays them: Ff6/SnesItemEffects.cs).
"""
import idmap as M

SPCIAL = "Serial.FF6.Management.SpcialFlagData"
PASSIVE = "Serial.FF6.Management.PassiveContentProvider"
UTIL = "Serial.FF6.Management.SerialBattleUtility"
EQUIP = "Serial.FF6.Management.EquipmentAbilityData"
CORRECTION = "Last.Battle.CalcExecuteCorrection"


def bit(byte, n):
    return ("bit", byte, n)


# effect: (rule, [(type, member, kind, key)]). A rule is one bit of the item record, a weapon's special action (byte
# 27's high nibble), an item slot the SNES code names itself, or several of these ("any" of them, or "all").
EFFECTS = {
    "half_encounters": (bit(5, 0), [(SPCIAL, "EncountDownItemId", "id", None)]),
    "no_encounters": (bit(5, 1), [(SPCIAL, "NonEncountItemId", "id", None)]),
    "dash": (bit(5, 5), [(SPCIAL, "DashItemId", "id", None)]),
    "step_heal": (bit(5, 7), [(SPCIAL, "HealingItemId", "id", None), ("Last.Map.Tamanosuzu", "HealingItemId", "id", None)]),
    "initiative": (bit(10, 0), [(PASSIVE, "ContentIdGaleHairpin", "id", None)]),
    "no_back_attack": (bit(10, 1), [(PASSIVE, "ContentIdAlarmPiercing", "id", None)]),
    "jump_again": (bit(10, 7), [(UTIL, "ArmorIdHornOfDragon", "id", None)]),
    "better_steal": (bit(11, 0), [("Last.Systems.CalcControllerProvider", "GetStealStatus", "id", None)]),
    "better_sketch": (bit(11, 2), [("Serial.FF6.Calc.UniqueUpdateParameterProvider", "HitCalc", "id", None)]),
    "better_control": (bit(11, 3), [("Serial.FF6.Battle.UserAddConditionFunctionSerial", "CheckHittable", "id", None)]),
    "half_mp": (bit(11, 5), [(PASSIVE, "GetMPDiameter.Half", "id", None)]),
    "one_mp": (bit(11, 6), [(PASSIVE, "GetMPDiameter.One", "id", None)]),
    "more_damage": (bit(9, 0), [(CORRECTION, "PhysicalCorrectionAccessoryIds", "dict", 2)]),
    "more_magic": (bit(9, 1), [(CORRECTION, "MagicCorrectionAccessoryIds", "dict", 0)]),
    "four_shots": (bit(12, 0), [(CORRECTION, "PhysicalCorrectionAccessoryIds", "dict", 0),
                                (UTIL, "IsDisorderlyShootAttack", "id", None),
                                (EQUIP, "ProofOfEveryoneBiographyContentId", "id", None)]),
    "two_hands": (bit(12, 3), [(CORRECTION, "PhysicalCorrectionAccessoryIds", "dict", 3)]),
    "two_weapons": (bit(12, 4), [(CORRECTION, "PhysicalCorrectionAccessoryIds", "dict", 1),
                                 (UTIL, "IsSecondlyAttack", "id", None)]),
    "heavy_gear": (bit(12, 5), [("Serial.FF6.Management.JobInfomationData", "MedalContentId", "id", None)]),
    # the equipment menu picks the hands again after a change of a relic with one of those three
    "optimize": (("any", bit(12, 3), bit(12, 4), bit(12, 5)), [(EQUIP, "SettingStrongestEquipContentId", "array", None)]),
    "double_exp": (bit(13, 3), [(PASSIVE, "GetExp", "id", None)]),
    "double_gil": (bit(13, 4), [(PASSIVE, "GetGil", "id", None)]),
    "undead": (bit(13, 7), [("Serial.FF6.Management.ParameterProvider", "RingsOfTheDeadId", "id", None)]),
    # Umaro's attacks: the SNES battle code compares his relics with these two item ids (C2/1649, C2/1662)
    "umaro_ring": (("slot", 0xC6), [("Last.Battle.ActSelectUmalo", "Init.Ring", "id", None)]),
    "umaro_orb": (("slot", 0xC5), [("Last.Battle.ActSelectUmalo", "Init.Orb", "id", None)]),
    # weapon specials: 7 criticals that spend MP, E the same and may break, F the same for more MP, C hits that heal.
    # E breaks one weapon only: after the roll C2/3F0E compares the item in the hand with $17 (Ogre Nix) and leaves any
    # other where it is (that hand's Battle Power is 0 until the end of the turn). A mod whose code asks for another
    # item, or for none, gives its own rule.
    "mp_critical": (("special", 7, 14, 15), [(CORRECTION, "UseMpCriticalWeaponIds", "array", None)]),
    "healing_hit": (("special", 12), [(CORRECTION, "NormalAttackHeal", "array", None)]),
    "breaks": (("all", ("special", 14), ("slot", 0x17)), [("Serial.FF6.Battle.BattleActExectionSerial", "UseBrokenWeaponIds", "array", None)]),
}


# in the SNES item record, but in no table or id of the remaster's
UNCODED = {"random_evade": bit(12, 2), "low_hp_reflect": bit(13, 2), "dear_criticals": ("special", 15)}


def select(equip, rule, content):
    """The equipment (idmap.equipment) a rule gives the effect: [(kind, item type, entry)]."""
    if rule[0] == "all":
        first, *others = (select(equip, one, content) for one in rule[1:])
        return [e for e in first if all(e in other for other in others)]
    picked, seen = [], set()
    for one in rule[1:] if rule[0] == "any" else [rule]:
        for it, kind, pid in equip:
            hit = it.id in one[1:] if one[0] == "slot" else M.select_equipment([(it, kind, pid)], one, content)
            if (kind, pid) in seen or not hit:
                continue
            seen.add((kind, pid))
            picked.append((kind, it.raw[0] & 7, {"item_id": pid, "content_id": content.get((kind, pid), 0), "name": it.name.strip()}))
    return picked


def tables(van, mod, rules=None, every=False, extra=None):
    """The tables a mod changes (or every one). van, mod: ff6snes.Rom; rules: {effect: rule} where the mod's ROM reads
    the effect from another bit; extra: {effect: [entry]} for items that have it without a bit."""
    content = M.equipment_content_ids()
    ve, me = M.equipment(van), M.equipment(mod)
    unknown = set(rules or {}) - set(EFFECTS) | set(extra or {}) - set(EFFECTS)
    if unknown:
        raise ValueError(f"item_tables: no such effect: {sorted(unknown)}")
    out = []
    for effect, (rule, places) in EFFECTS.items():
        game = select(ve, rule, content)
        now = select(me, (rules or {}).get(effect, rule), content)
        listed = {(kind, part) for kind, part, _ in game}       # what the game's list can name
        has = [dict(e, item_id=e["item_id"] if (kind, part) in listed else 0) for kind, part, e in now]
        has += [e for e in (extra or {}).get(effect, []) if e["content_id"] not in {x["content_id"] for x in has}]
        entries = [e for _, _, e in game]
        if not every and {e["content_id"] for e in entries} == {e["content_id"] for e in has}:
            continue
        for type_, member, kind, key in places:
            row = {"effect": effect, "type": type_, "member": member, "kind": kind, "game": entries, "mod": has}
            if key is not None:
                row["key"] = key
            out.append(row)
    return out


def wearers(mod, effect):
    """The content ids of a mod's items with an effect of UNCODED."""
    content = M.equipment_content_ids()
    return [e["content_id"] for _, _, e in select(M.equipment(mod), UNCODED[effect], content)]
