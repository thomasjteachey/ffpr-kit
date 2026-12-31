"""The item effects FF6 keys on ids in its code, as a mod's items have them.

The game keeps some equipment effects in static members (CalcExecuteCorrection.NormalAttackHeal = the Heal Rod's row) or
constants. A mod that gives an effect to other items, or puts another item into one of those slots, needs each list
rewritten: left alone, its new item in the Heal Rod's slot heals what it hits. `tables` makes the list the kit's
PrKit.Ff6.ItemTableData reads, from the SNES item data of the original game and of the mod.
"""
import idmap as M
from item_tables import select

UTIL = "Serial.FF6.Management.SerialBattleUtility"
EQUIP = "Serial.FF6.Management.EquipmentAbilityData"
FLAGS = "Serial.FF6.Management.SpcialFlagData"
CORRECTION = "Last.Battle.CalcExecuteCorrection"
PASSIVE = "Serial.FF6.Management.PassiveContentProvider"

# (name, class, member, kind, key, accessories only, the effect in the original SNES game's item data). An effect is
# ("bit", byte, bit) of the 30-byte record or ("special", n, ...): byte 27's high nibble, weapons only; ("any", ...) of
# several (item_tables.select). Two effects of item_tables.py are not here, better Steal and better Sketch: the mod that
# uses this list (T-Edition) has its own rules for them.
TABLES = (
    ("encounters_down", FLAGS, "EncountDownItemId", "id", None, False, ("bit", 5, 0)),
    ("no_encounters", FLAGS, "NonEncountItemId", "id", None, False, ("bit", 5, 1)),
    ("walk_heal", FLAGS, "HealingItemId", "id", None, False, ("bit", 5, 7)),
    ("walk_heal", "Last.Map.Tamanosuzu", "HealingItemId", "id", None, False, ("bit", 5, 7)),
    ("dash", FLAGS, "DashItemId", "id", None, False, ("bit", 5, 5)),
    ("multi_jump", UTIL, "ArmorIdHornOfDragon", "id", None, False, ("bit", 10, 7)),
    ("undead", "Serial.FF6.Management.ParameterProvider", "RingsOfTheDeadId", "id", None, False, ("bit", 13, 7)),
    ("preemptive", PASSIVE, "ContentIdGaleHairpin", "id", None, False, ("bit", 10, 0)),
    ("back_guard", PASSIVE, "ContentIdAlarmPiercing", "id", None, False, ("bit", 10, 1)),
    # GetAccessoryPhysicalCorrectionValue(type) reads accessory slots only: 0 the Offering's x0.5, 1 the Genji Glove's
    # x0.75, 2 +25% (Atlas Armlet, Hero Ring), 3 the Gauntlet; GetAccessoryMagicCorrectionValue 0: +25% (Earrings, Hero Ring)
    ("four_hits", CORRECTION, "PhysicalCorrectionAccessoryIds", "dict", 0, True, ("bit", 12, 0)),
    ("two_weapons", CORRECTION, "PhysicalCorrectionAccessoryIds", "dict", 1, True, ("bit", 12, 4)),
    # whether a fighter strikes at all with the second weapon, or four times: the game asks for the Genji Glove and the
    # Offering themselves in a relic slot, while its equipment menu goes by what the gear can do. A mod's weapon with the
    # effect could be held in both hands and struck once (T-Edition's Kunai).
    ("two_weapons", UTIL, "IsSecondlyAttack", "id", None, False, ("bit", 12, 4)),
    ("four_hits", UTIL, "IsDisorderlyShootAttack", "id", None, False, ("bit", 12, 0)),
    ("four_hits", EQUIP, "ProofOfEveryoneBiographyContentId", "id", None, False, ("bit", 12, 0)),
    # the relics after which the equipment menu picks the hands again
    ("optimize", EQUIP, "SettingStrongestEquipContentId", "array", None, False,
     ("any", ("bit", 12, 3), ("bit", 12, 4), ("bit", 12, 5))),
    ("half_mp", PASSIVE, "GetMPDiameter.Half", "id", None, False, ("bit", 11, 5)),
    ("one_mp", PASSIVE, "GetMPDiameter.One", "id", None, False, ("bit", 11, 6)),
    ("better_control", "Serial.FF6.Battle.UserAddConditionFunctionSerial", "CheckHittable", "id", None, False, ("bit", 11, 3)),
    ("physical_up", CORRECTION, "PhysicalCorrectionAccessoryIds", "dict", 2, True, ("bit", 9, 0)),
    ("two_hands", CORRECTION, "PhysicalCorrectionAccessoryIds", "dict", 3, True, ("bit", 12, 3)),
    ("magic_up", CORRECTION, "MagicCorrectionAccessoryIds", "dict", 0, True, ("bit", 9, 1)),
    ("mp_critical", CORRECTION, "UseMpCriticalWeaponIds", "array", None, False, ("special", 7, 14)),
    ("heals", CORRECTION, "NormalAttackHeal", "array", None, False, ("special", 12)),
    ("hp_drain_cap", CORRECTION, "bloodSwordId", "id", None, False, ("special", 5)),
    ("breaks", "Serial.FF6.Battle.BattleActExectionSerial", "UseBrokenWeaponIds", "array", None, False, ("special", 14)),
)
NAMES = frozenset(t[0] for t in TABLES)


def tables(game_equipment, mod_equipment, rules=None, game_content=None, mod_content=None):
    """[{type, member, kind, key, game, mod}] for the plugin's data.

    game_equipment, mod_equipment: (SNES item, "weapon" | "armor", PR row) as idmap.equipment gives them; the contents:
    {(kind, row): content id}. rules: {name: effect} where the mod keeps an effect elsewhere in its item data than the
    original game, or None where it has none."""
    rules = rules or {}
    if set(rules) - NAMES:
        raise ValueError(f"unknown item tables {sorted(set(rules) - NAMES)}")
    game_content = M.equipment_content_ids() if game_content is None else game_content
    mod_content = game_content if mod_content is None else mod_content
    out = []
    for name, cls, member, kind, key, accessories, effect in TABLES:
        def pick(equipment, content, rule):
            if rule is None:
                return []
            return [e for _, _, e in select([e for e in equipment if not accessories or e[1] == "armor"], rule, content)]
        entry = {"type": cls, "member": member, "kind": kind,
                 "game": pick(game_equipment, game_content, effect),
                 "mod": pick(mod_equipment, mod_content, rules.get(name, effect))}
        if not entry["game"]:
            raise ValueError(f"{member}: no item of the original game has {effect}")
        if key is not None:
            entry["key"] = key
        out.append(entry)
    return out
