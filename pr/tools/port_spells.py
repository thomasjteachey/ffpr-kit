"""Port a mod spells/skills (SNES slots 0-255) and espers onto PR abilities.

Slot-based: PR ability idmap.spell(i) becomes a mod's spell i, because every mod
reference (espers, weapon procs, AI, Lores) uses a mod slot numbers. Presentation
(animation, menu category, icon) comes from a *template*: the vanilla spell with
the same identity as a mod's spell (by name / alias), so e.g. A mod slot 24 "Drain"
looks and sorts like vanilla Drain even though it sits in vanilla Scan's slot.
"""
import os
import re
from collections import defaultdict

import ff6snes as S
import groups as G
import idmap as M
import learn
import port_misses
import prdata as P
import profiles
import seed_rules

# SNES status bit -> PR condition id (learned from vanilla single-status spells)
STATUS_TO_COND = {0: 9, 1: 15, 2: 10, 4: 33, 5: 13, 6: 11, 7: 5, 8: 14, 9: 4, 10: 19, 11: 6,
                  12: 18, 13: 12, 14: 16, 15: 7, 17: 20, 18: 25, 19: 21, 20: 26, 21: 22,
                  22: 23, 23: 24, 25: 32, 26: 31, 29: 28, 31: 17}
MUTE_CONDITION = STATUS_TO_COND[11]
# Removal groups also list each status's "permanent" twin.
COND_TWIN = {10: 88, 9: 89, 16: 90, 33: 87, 17: 96, 23: 93, 22: 94, 24: 92, 21: 95, 18: 91, 5: 100}
STATUS_FUNCS = {9, 10, 12}
# PR functions that carry one SNES special effect (vanilla: every ability using them has that effect, none has
# $FF): 63 = $1C "Reflect???" (hits only targets with Reflect: removes it, sets its group), 32 = $1B (heal by the
# caster's HP), 78 = $25 (Quake's ground effect) ... A template's copy is wrong once the mod's spell has no
# effect: a mod's Reflect+Image spell built on Reflect??? kept 63 and missed every target without Reflect.
EFFECT_FUNCS = {11, 16, 17, 32, 41, 50, 56, 63, 64, 66, 78}
MAGIC_DAMAGE_FUNC, PHYSICAL_DAMAGE_FUNC = (3, 1, 0, 0), (2, 0, 0, 0)
GROUND_DAMAGE = 78   # the damage function of vanilla's ground attacks
FIXED_ROW = 9999     # a standard_value that means "all of it" (vanilla's full heals)
NO_EFFECT = 0xFF  # spell special effect byte: none
HUMANS_EFFECT, STEPS_EFFECT, RANDOM_HITS_EFFECT = 0x04, 0x1E, 0x2C   # double damage to humans; the party's steps / power; Launcher's
RANDOM_HITS = 8        # rockets, each at one random target of the side
IGNORES_DEFENSE_FLAG = 0x20   # flags1 bit
LIFT_FLAG = 0x04  # flags3 bit: spell removes its statuses instead of adding them
FRACTION_FLAG = 0x80  # flags3 bit: damage is a fraction of the target's HP (Demi); the PR's function 33 with value1 2
# ability.type_id: Mog's dances; Lores (the game teaches the Lore holder any enemy act of this type:
# FF6's BattleActExectionSerial.CheckAndSetLearningAbility reads only the type); other enemy skills (Shimsham, Mind Blast)
DANCE_TYPE, LORE_TYPE, ENEMY_SKILL_TYPE = "637", "504", "13"
VANILLA_LORE_SLOTS = range(139, 163)  # FF6's 24 Lores (SNES spell slots); a profile's lore_slots replaces them
DESPERATION_TYPES = {"620", "621"}  # ability.type_id: desperation attacks (228-240), Interceptor's (226-227)
# ability.ability_group_id of a command's own list: Bushido (3), Blitz (4), Magitek (6), 218-225 (7); Lores (5) follow
# the profile's lore_slots
COMMAND_GROUPS = {"3", "4", "6", "7"}
MAGITEK_DESCRIPTIONS = {
    218: "Deals fire damage to one enemy.",
    219: "Deals lightning damage to one enemy.",
    220: "Deals ice damage to one enemy.",
    221: "Deals poison-elemental damage to all enemies and may inflict Poison.",
    222: "Restores one ally's HP.",
    223: "Confuses enemies.",
    224: "Attempts to banish one enemy.",
    225: "Deals non-elemental damage to one enemy and may inflict Sap.",
}
MENU_FLAG = 0x01        # flags2 bit: usable in the menu (vanilla: menu_function_group_id is set exactly on these)
NO_REFLECT_FLAG = 0x02  # flags2 bit: Reflect can't bounce it (vanilla: invalid_reflection on all 249 spells)
MP_FLAG = 0x80          # flags2 bit: the spell hits / heals / drains MP instead of HP (Rasp, Osmose)
LEVEL_FLAG = 0x40       # flags3 bit: the hit rate is a level divisor (L.5 Doom...: process LEVEL5/4/3, LEVEL_RANDOM_HOLY)
UNIQUE_FUNC = 23        # the PR's function that runs the ability's process_prog
XZONE_EFFECT, XZONE_DEATH, DEATH = 0x23, 68, 5   # effect $23 banishes (X-Zone): the Death status as condition 68
STEPS_PROG, STEPS_UNIT = "WALK_COUNT", 32   # vanilla Step Mine: the PR divides the steps by 32 whatever the row's power
FIXED_DAMAGE_PROG, FIXED_DAMAGE_UNIT = "FixedDamage", 1000   # vanilla Blow Fish: standard_value 1 = 1000 damage
# targeting bits ($04 all, $08 a whole side, $20 spreadable) that let a spell hit more than one unit. The PR's FixedDamage
# runs on one target only: vanilla's one user, Blow Fish, hits one, and a mod's ability 160 (SNES spell 159) on the party threw
# KeyNotFoundException in BattleFunction23's SetUpFunctions (a release gate, party 8410, 2026-12-19). Such a spell keeps a
# plain magic function, and the plugin sets its amount (effect_rules)
MULTI_TARGET_BITS = 0x04 | 0x08 | 0x20
HEAL_FLAG = 0x01  # flags3 bit: the spell heals (Cure, Cura...)
HEAL_FUNC = (1, 2, 2, 0)  # the PR's recovery by Magic (every vanilla Cure-type ability's function 1)
FIXED_HP_HEAL_FUNC = (1, 1, 2, 0)  # recover the ability's standard_value HP
GROUND_EFFECT = 0x25  # spell special effect: Quake's (C2/432B), floating targets are taken off the target list
# the last port's abilities that miss a floating target (a mod's plugin data, PrKit.Ff6.FloatMiss): "on" the mod's
# abilities with effect $25, "off" vanilla's that lost it (the PR keeps a fixed list of vanilla's ability ids)
float_miss = {"on": [], "off": []}
# what the last port's abilities do that no row can hold ({ability: the plugin's rule, PrKit.Ff6.SpellEffectRule}): a set
# amount on more than one target or not in whole thousands, steps by another divisor than the PR's, double against humans.
# A mod's plugin data takes them (plugin_rules). A mod that names its effect routines gets the same from
# snes_spell_effects.plugin_rules and has none here
effect_rules = {}


def plugin_rules(copies=None):
    """effect_rules as the plugin's list, the PR's own `copies` of each ability included."""
    copies = copies_by_spell() if copies is None else copies
    return [dict({"ability_id": a}, **r) for a, r in sorted((a, r) for k, r in effect_rules.items() for a in [k] + copies.get(k, []))]


# A mod name -> vanilla SNES name of the spell whose PR look to borrow.
ALIASES = {
    "holy": "pearl", "rerise": "life 3", "restore": "remedy", "hastex": "haste2",
    "slowx": "slow 2", "sleepx": "sleep", "regenx": "regen", "sap": "poison",
    "dark": "bio", "storm": "aero", "muddle": "muddle", "ninja fire": "fire skean",
    "ninja wave": "water edge", "ninja bolt": "bolt edge", "razor leaf": "rage",
    "moonlight": "specter", "bedevil": "specter", "avalanche": "land slide",
    "mirage": "sonic boom", "meerkat": "kitty", "jackrabbit": "whump", "raccoon": "wild bear",
    "toxic frog": "pois. frog", "snowbird": "ice rabbit", "trifecta": "chocobop",
    "blackjack": "h-bomb", "solitaire": "7-flush", "aqualung": "aqua rake",
    "bad breath": "sour mouth", "black omen": "l.4 flare", "blow fish": "blow fish",
    "discord": "dischord", "holy wind": "pearl wind", "leech": "raid", "raze": "fire wall",
    "refract": "reflect???", "safeguard": "big guard", "tsunami": "cleansweep",
    "head bonk": "megahit", "boil": "fire wall", "starlight": "pearl wind", "repair": "pep up",
    "fireball": "fire ball", "volt array": "diffuser", "discharge": "wavecannon",
    "magnitude": "magnitude8", "barrier": "tekbarrier", "g-force": "50 gs", "n.cross": "n. cross",
    "grab": "seize", "polarity": "r.polarity", "s.cross": "s. cross", "hyperdrive": "hyperdrive",
    "pale omen": "dread", "thriller": "disaster", "condemn": "condemned", "soul eater": "soul out",
    "purge": "revenger", "glare": "dread", "aero": "aero", "step mine": "step mine",
    "air blast": "aero", "blight": "scar beam", "snot rocket": "sneeze", "brown note": "lullaby",
    "landslide": "slide", "riot blast": "riot blade", "dark heart": "back blade",
    "ninja flip": "shadowfang", "last ditch": "royalshock", "hadouken": "tigerbreak",
    "tornado": "spin edge", "soul reaver": "sabresoul", "full house": "red card",
    "mig rush": "moogle rush", "reprisal": "takedown", "good boy": "wild fang",
    "go fish": "lagomorph", "loki": "raiden", "seraph": "sraphim", "zoneseek": "zoneseek",
    "aqua slash": "aqua rake", "meltdown": "merton", "exploder": "exploder", "rock": "land slide",
    "tentacle": "tentacle", "shrapnel": "shrapnel", "defib": "life",
    # A mod's Rage-only Blink (slot 136, Hornet: Image + Haste, no damage) was "clear": vanilla's monster Clear (164),
    # a slot the PR dropped, so no template matched and it fell back to Fire Ball's look and damage function, a
    # fireball doing 0 (the user, 2026-11-28). Then "vanish" (0.26.21): its animation fades the caster out, so Blink
    # looked like it turned you invisible (the user). Haste's look: a buff on the caster, no damage function
    "blink": "haste",
}


def lore_row(new, own, slot, lore_slots, lore_group):
    """A ported ability's place in the Lore list: `new` the row built on its template, `own` the PR's own row of the slot."""
    own_type = own.get("type_id")
    if slot in lore_slots:
        # a Lore stays one, with a Lore's wait, whatever its look comes from (Strago's list left out a mod's Mind Blast,
        # named like a monster's skill, 2026-12-26)
        new["type_id"], new["ability_group_id"] = own_type, lore_group
        new["ability_wait"] = own["ability_wait"]
    elif new["ability_group_id"] == lore_group:
        new["ability_group_id"] = "0"
    if new["type_id"] == LORE_TYPE and slot not in lore_slots:
        # an ability outside the Lore slots built on a Lore's row (a mod's enemy Air Blast on Aero, a reused
        # vanilla Lore slot): the type alone makes an enemy's use teach it, and the SNES learns only the
        # Lore slots (Strago learned a mod's Air Blast, the user, 2026-12-16)
        new["type_id"] = own_type if own_type not in (None, LORE_TYPE) else ENEMY_SKILL_TYPE


def norm(name):
    return re.sub(r"[^a-z0-9.?]", " ", name.lower()).strip()


def fsig(fg_table, gid):
    if gid not in getattr(fg_table, "rows", fg_table):   # a table, or its rows
        return []
    r = fg_table[gid]
    out = []
    for k in (1, 2, 3):
        f = int(r[f"function{k}_id"])
        if f:
            out.append([f, int(r[f"function{k}_value1"]), int(r[f"function{k}_value2"]), int(r[f"function{k}_value3"])])
    return out


def battle_ai_types(abilities, functions, chanting, ported):
    """PR ability IDs whose final effects differ from their command's physical/magic category."""
    by_type = {}
    for row in chanting:
        by_type.setdefault(row["ability_type_id"], int(row["for_ai_type_id"]))
    physical, magic, other = 1, 2, 4   # chanting.csv classifications
    result = {}
    for aid in sorted(ported):
        row = abilities[aid]
        native = by_type.get(row["type_id"])
        if native not in (physical, magic):
            continue
        kinds = {func[0] for func in fsig(functions, int(row["battle_function_group_id"] or 0))}
        attack = kinds - STATUS_FUNCS
        if kinds == {1} and native == physical:
            result[aid] = other
        elif attack == {2} and native == magic:
            result[aid] = physical
        elif attack == {3} and native == physical:
            result[aid] = magic
    return result


def snes_casting_condition_group(group_id, mp_cost, groups):
    """The SNES skips the Mute execution check for zero-MP abilities (C2/3201)."""
    if mp_cost:
        return group_id
    blocked_by = groups.members(int(group_id))
    remaining = {member for member in blocked_by if member[0] != MUTE_CONDITION}
    return str(groups.find_or_create(remaining)) if len(remaining) != len(blocked_by) else group_id


def status_bits(spell):
    s = spell.status
    v = s[0] | s[1] << 8 | s[2] << 16 | s[3] << 24
    return [b for b in range(32) if v >> b & 1]


def spell_record(s):
    return {"targets": s.targets, "elements": s.elements, "flags1": s.flags1, "flags2": s.flags2,
            "flags3": s.flags3, "mp": s.mp, "power": s.power, "flags4": s.flags4,
            "accuracy": s.accuracy, "effect": s.effect, "status": s.status}


# The FF VI targeting byte (a spell record's byte 0), each bit weighted by how much it changes who a spell can hit:
# the side it starts on and random targeting most, then single-target cursor and all-of-a-side, then whole field
# and one side only, least the spread toggle and auto-accept.
TARGET_BIT_WEIGHTS = {0x40: 16, 0x80: 16, 0x01: 4, 0x08: 4, 0x04: 2, 0x02: 2, 0x20: 1, 0x10: 1}


def target_distance(a, b):
    return sum(w for bit, w in TARGET_BIT_WEIGHTS.items() if (a ^ b) & bit)


def nearest_target_range(table, targets):
    """A learned targeting byte -> range table's range for `targets`: its own entry, else the entry of the nearest
    byte vanilla uses (TARGET_BIT_WEIGHTS; ties to the lower byte). A mod's targeting no vanilla spell has kept the
    template's range before: a mod's RegenX ($2A, the whole party) stayed vanilla Regen's single target (2026-12-18)."""
    if targets in table:
        return table[targets]
    if not table:
        return None
    return table[min(table, key=lambda t: (target_distance(t, targets), t))]


def passes_through(table, low=6):
    """Whether a learned table copies every value from `low` up unchanged (accuracy: vanilla's hit rates are the
    PR's, but for 0-5, the skills that hit by other means, which take 100)."""
    tail = {k: v for k, v in table.items() if k >= low}
    return bool(tail) and all(str(k) == v for k, v in tail.items())


def snes_accuracy(table, value):
    """The PR accuracy_rate for a SNES hit rate: the learned table's, else the rate itself when the table copies
    rates. A mod's 101 (Fire, Aero, the beams) and 255 (Sleep, Stop, Doom, the Blitzes) are no vanilla spell's, and
    kept the template's 150 or 75-120 (2026-12-18): 255 always hits on the SNES (C2/2315 skips evasion), as it
    does in the PR (MagicExecution rolls no MBlock from 255), so the mod's sure hits rolled against MBlock."""
    out = table.get(value)
    if out is None and passes_through(table) and 0 <= value <= 255:
        out = str(value)
    return out


def fraction_func(fid, power):
    """The PR function for a SNES fraction of HP (power / 16), as vanilla writes it: damage (33) in percent
    (value2 2: Demi 8 -> 50, Quartr 12 -> 75, W Wind 15 -> 94); a revive (34) as 1/n when 16 divides by the
    power (value2 5: Life 2 -> 8, Phoenix 4 -> 4), else in percent (value2 4: Life 2's 16 -> 100)."""
    pct = min(100, round(power * 100 / 16))
    if fid == 34 and 0 < power < 16 and 16 % power == 0:
        return [34, 2, 5, 16 // power]
    return [fid, 2, 4 if fid == 34 else 2, pct]


def effect_programs(vsp, vab):
    """What vanilla runs for each SNES special effect through a process_prog: {effect: {"prog", "data" (data_a/b/c;
    "power" / "power/4" where they follow the spell's power: power_token), "boss" (invalid_boss)}}, for the effects
    every vanilla spell does the same way (Blow Fish's $1A FixedDamage, Empowerer's $36 DRAGON, Ragnarok's $12,
    Dischord's $1F...); and every program a special effect or the level flag brings (those leave with it)."""
    seen, progs = defaultdict(set), set()
    for s in vsp:
        k = M.spell(s.id)
        r = vab.rows.get(k)
        if not r or r["process_prog"] == "None":
            continue
        if s.effect != NO_EFFECT or s.flags3 & LEVEL_FLAG:
            progs.add(r["process_prog"])
        if s.effect == NO_EFFECT or s.flags3 & LEVEL_FLAG:
            continue
        data = tuple(power_token(c, r[c], s.power) for c in ("data_a", "data_b", "data_c"))
        seen[s.effect].add((r["process_prog"], data, r["invalid_boss"]))
    out = {e: {"prog": p, "data": d, "boss": b} for e, v in seen.items() if len(v) == 1 for p, d, b in v}
    return out, progs


def power_token(col, value, power):
    """A vanilla data_a/b/c value as the spell's power: "power" (data_a), "power/4" (data_b: Empowerer's $36 DRAGON
    drains HP at the power, then MP at power / 4, C2/421B: 49 -> 12), else the value itself."""
    if power and col == "data_a" and value == str(power):
        return "power"
    if power >= 4 and col != "data_a" and value == str(power >> 2):
        return "power/4"
    return value


def power_value(token, power):
    return str(power) if token == "power" else str(power >> 2) if token == "power/4" else token


def element_members(table):
    """Each element bit's PR attribute, from a learned element byte -> attribute_id table: its one-bit entries."""
    return {bit: int(v) for bit, v in table.items() if bit and not bit & (bit - 1) and v != "0"}


# The PR's own copies of a spell's ability row, outside the spell slots: Flurry's and Tempest's three extra hits
# (1383-1385, 1386-1388: the game's code casts them after the slot's own hit; their rows say only "multi-hit"),
# monsters' range variants (Fire 1305/1395 ...), enemy-skill types of Lores (1533-1540), Sonic Boom 1443. The port
# writes only the slots, so a copy kept vanilla's numbers: a mod's Flurry (power 3, a multiplier there) hit once at 3
# and three times at vanilla's 72, ~3,500 a hit at Lv 21 (the user's Deck, 2026-12-19). A copy differs from its
# spell's vanilla row only in these columns, and keeps its own value in them:
COPY_VARIANT_COLUMNS = {"renge_id", "battle_renge_id", "menu_renge_id", "type_id", "ability_wait", "accuracy_rate",
                        "content_flag_group_id", "use_value"}
COPY_OWN_COLUMNS = {"id", "sort_id", "battle_effect_asset_id"}   # never compared or copied


def ability_copies(vab=None):
    """{copy: spell ability}: vanilla ability rows outside the spell slots that equal a spell slot's row (idmap.spell)
    but for COPY_OWN_COLUMNS and at most two COPY_VARIANT_COLUMNS. A row equally close to two spells is left out.
    Also for a mod's per-ability lists (a list naming Flurry covers its extra hits)."""
    vab = vab or P.Table("ability")
    slots = {M.spell(s) for s in range(256)} - {None}
    slots &= set(vab.rows)
    cols = [c for c in vab.columns if c not in COPY_OWN_COLUMNS]
    out = {}
    for rid, r in vab.rows.items():
        if rid in slots:
            continue
        best, tie = None, False
        for k in slots:
            p = vab.rows[k]
            if r["standard_value"] != p["standard_value"] or r["battle_function_group_id"] != p["battle_function_group_id"]:
                continue
            diff = [c for c in cols if r[c] != p[c]]
            if len(diff) > 2 or not set(diff) <= COPY_VARIANT_COLUMNS:
                continue
            if best is None or len(diff) < best[1]:
                best, tie = (k, len(diff)), False
            elif len(diff) == best[1]:
                tie = True
        if best is not None and not tie:
            out[rid] = best[0]
    return out


def copies_by_spell(vab=None):
    """{spell ability: [its copies]} (ability_copies)."""
    out = defaultdict(list)
    for c, k in sorted(ability_copies(vab).items()):
        out[k].append(c)
    return dict(out)


def ground_abilities(spells, routines=None):
    """The PR abilities of the spells that miss a floating target, by vanilla's routine or a mod's own (profile.effect_routines)."""
    routines = routines or {}
    effects = {e for e, r in routines.items() if r.get("ground")} | ({GROUND_EFFECT} - set(routines))
    return {M.spell(s.id) for s in spells if s.effect in effects and s.id != 255 and M.spell(s.id) is not None}


def sync_ability_copies(ab, log, vab=None):
    """Each copy (ability_copies) takes its spell's ported value in every column vanilla had equal, unless another
    stage already changed that column of the copy. Returns {"ability": rows changed}."""
    vab = vab or P.Table("ability")
    ch, pairs = set(), 0
    for c, k in sorted(ability_copies(vab).items()):
        if c not in ab.rows or k not in ab.rows:
            continue
        vc, vk, pk, pc = vab.rows[c], vab.rows[k], ab.rows[k], ab.rows[c]
        took = False
        for col in vab.columns:
            if col in COPY_OWN_COLUMNS or col not in pk or col not in pc:
                continue
            if vc[col] == vk[col] and pk[col] != vk[col] and pc[col] == vc[col]:
                pc[col] = pk[col]
                took = True
        pairs += 1
        if took:
            ch.add(c)
    log(f"ability copies: {pairs} PR copies of spell rows matched to their spells; {len(ch)} took the port's changes"
        + (f" ({', '.join(map(str, sorted(ch)))})" if ch else ""))
    return {"ability": ch}


class SpellPorter:
    def __init__(self, van, mod, tables, messages, log, profile=None):
        import profiles
        self.profile = profile or profiles.Profile()
        self.van, self.mod, self.log = van, mod, log
        # the spell bits the template's row used to decide: "spell_effects" (effect_fields), "spell_flags" (Reflect, menu)
        self.rom_bits = profiles.rom_bits(self.profile)
        self.ab = tables.setdefault("ability", P.Table("ability"))
        self.vab = P.Table("ability")  # untouched vanilla rows: templates must never see ported data
        self.fg = tables.setdefault("function_group", P.Table("function_group"))
        self.cg = tables.setdefault("condition_group", P.Table("condition_group"))
        self.casting_groups = G.GroupTable("condition_group", "condition_id", ("type_id", "invocation_rate"), self.cg)
        self.ag = tables.setdefault("attribute_group", P.Table("attribute_group"))
        self.pending_elements = {}   # PR ability -> the element set its group is made for (add_element_groups)
        self.element_copies = defaultdict(set)   # PR ability -> rows copied from it before then (proc copies)
        self.le = tables.setdefault("learning", P.Table("learning"))
        self.mc = tables.setdefault("message_conclusion", P.Table("message_conclusion"))
        self.templates = {}   # PR ability -> SNES spell id of the vanilla spell its row was built on
        self.made_like = {}  # ability made for an attack (own_attacks) -> what it is made like, as content.csv has it: (type, id)
        self.messages = messages
        self.content = P.Table("content")
        self.msg = P.messages()
        self.vsp = S.spells(van)
        self.bsp = S.spells(mod)
        self.changed = defaultdict(set)
        self.next_group = max(int(r["group_id"]) for r in self.cg) + 1
        self.next_cg_row = max(self.cg.rows) + 1
        self.next_fg = max(self.fg.rows) + 1
        self.physical_swaps = 0
        self.heals_added = []
        self.everyone_to_side = set()   # abilities whose whole-field range became one side's (range 9 -> 4)
        self.fg_cache = {}
        pairs = [(spell_record(s), self.vab[M.spell(s.id)]) for s in self.vsp if M.spell(s.id) in self.vab.rows]
        self.maps = learn.learn(pairs, list(pairs[0][0]), ["accuracy_rate", "attribute_id",
                                "attribute_group_id", "renge_id", "battle_renge_id", "menu_renge_id"],
                                min_purity=0.85)
        self.content = tables.setdefault("content", self.content)
        self.content_by_ability = {int(r["type_value"]): r for r in self.content if r["type_id"] == "4"}
        self.effect_impl, self.effect_progs = effect_programs(self.vsp, self.vab)
        self.fixes = defaultdict(list)   # what effect_fields changed, by kind, for the log
        self.own_effects = {}   # ability -> whether it does something else than the spell its row is built on
        self.effects = None   # a mod that rewrote the battle code's effect routines names them (profile.effect_routines)
        if "spell_effects" in self.rom_bits and getattr(self.profile, "effect_routines", None) is not None:
            import snes_spell_effects as E
            self.effects = E.Porter(self.vsp, self.vab.rows, E.Tables(self.fg, self.cg), self.profile)
        self._index_names()

    # --- templates ------------------------------------------------------------
    def _index_names(self):
        self.by_name = {}
        for s in self.vsp:
            if s.name and M.spell(s.id) in self.vab.rows:  # only spells the PR actually has
                self.by_name.setdefault(norm(s.name), s.id)
        inv = {}
        for s in self.vsp:
            k = M.spell(s.id)
            if k is not None:
                inv[k] = s.id
        for k, row in self.content_by_ability.items():
            if k in inv:
                pr = P.strip_tags(self.msg.get(row["mes_id_name"], ""))
                if pr:
                    self.by_name.setdefault(norm(pr), inv[k])

    def template(self, slot, mod_name):
        n = norm(mod_name)
        if M.spell(slot) in self.made_like and n == norm(self.vsp[slot].name):
            return slot, True   # the row made for it, not another attack with a like name (a Magitek move)
        for key in (norm(self.profile.spell_aliases.get(slot, "")), n, norm(self.profile.spell_aliases.get(n, "")), norm(ALIASES.get(n, ""))):
            if key and key in self.by_name:
                return self.by_name[key], True
        if M.spell(slot) not in self.vab.rows:
            return 179, False  # slot the PR dropped and no name match: borrow a generic enemy skill (Fire Ball)
        return slot, False

    # --- status groups ----------------------------------------------------------
    # New group ids come after the table's highest at the time: other porters (port_effects, port_resist) add rows
    # to the same tables between this porter's calls (port_tools / port_slots call in late), and a counter fixed at
    # the start handed out their ids again, overwriting their rows (e.g. four armors' wear effects became the MP
    # heal's and the Jackpot's; the Architecture lead, 2026-11-20). Without a clash the ids are the same as before.
    def new_condition_group(self, conds):
        gid = max(self.next_group, max(int(r["group_id"]) for r in self.cg) + 1)
        self.next_group = gid + 1
        for c in conds:
            rid = max(self.next_cg_row, max(self.cg.rows) + 1)
            self.next_cg_row = rid + 1
            self.cg.rows[rid] = {"id": str(rid), "group_id": str(gid), "condition_id": str(c),
                                 "type_id": "1", "invocation_rate": "0"}
            self.changed["condition_group"].add(rid)
        return gid

    def function_group(self, funcs):
        key = tuple(tuple(f) for f in funcs)
        if key in self.fg_cache:
            return self.fg_cache[key]
        gid = max(self.next_fg, max(self.fg.rows) + 1)
        self.next_fg = gid + 1
        row = {"id": str(gid)}
        for k in (1, 2, 3):
            f = funcs[k - 1] if k <= len(funcs) else [0, 0, 0, 0]
            row[f"function{k}_id"], row[f"function{k}_value1"], row[f"function{k}_value2"], row[f"function{k}_value3"] = map(str, f)
        self.fg.rows[gid] = row
        self.changed["function_group"].add(gid)
        self.fg_cache[key] = gid
        return gid

    def physical(self, tmpl_spell, b):
        """SNES spell byte 2 bit 0 "physical": the Fight formula with the spell power as Battle
        Power (the PR's Physical function 2 does that; its Magic function 3 uses Magic and MDef,
        formula probe 2026-11-05). The PR built some physical spells as Magic (vanilla Bum Rush):
        profile.defense_flags "mod" follows the mod's bit everywhere, else only where it changed."""
        want = bool(b.flags1 & 0x01)
        if getattr(self.profile, "defense_flags", "changed") != "mod" and want == bool(tmpl_spell.flags1 & 0x01):
            return None
        return want

    def fixed_heal_amount(self, spell):
        scale = self.profile.fixed_spell_heals.get(spell.effect)
        return spell.power * scale if scale is not None and spell.flags3 & HEAL_FLAG else None

    def battle_fields(self, tmpl_spell, tmpl_row, b):
        """Function group and base power for the ability's converted battle effects."""
        gid = int(tmpl_row["battle_function_group_id"])
        tb, bb = status_bits(tmpl_spell), status_bits(b)
        tl, bl = bool(tmpl_spell.flags3 & LIFT_FLAG), bool(b.flags3 & LIFT_FLAG)
        phys = self.physical(tmpl_spell, b)
        sig = fsig(self.fg, gid)
        swap = (phys is True and any(f[0] == 3 for f in sig)) or (phys is False and any(f[0] == 2 for f in sig))
        fixed_heal = self.fixed_heal_amount(b)
        standard_value = tmpl_row["standard_value"]
        if fixed_heal is not None:
            standard_value = str(fixed_heal)
        elif standard_value == str(tmpl_spell.power):
            standard_value = str(b.power)
        # the remaster gave the template another power than the SNES game's (the dog's two attacks: 35 and 46 for 55 and 66,
        # function 78 with a factor of its own) and the mod another again: the mod's, by the plain function
        retuned = (b.power not in (0, tmpl_spell.power) and 0 < int(standard_value or 0) < FIXED_ROW
                   and standard_value != str(b.power) and int(standard_value) != tmpl_spell.power and fixed_heal is None
                   and not (b.flags3 | tmpl_spell.flags3) & (FRACTION_FLAG | HEAL_FLAG)
                   and tmpl_row.get("process_prog", "None") == "None" and any(f[0] in (2, 3, GROUND_DAMAGE) for f in sig))
        if retuned:
            standard_value = str(b.power)
        # an HP heal the mod added (flags3 bit 0, as Cure's): the template has no recovery function (a mod's
        # Harvesters: vanilla's dance only cures statuses, a mod's heals HP; the enemy one, statuses gone,
        # kept the dance's status cure alone and showed "Miss" on every target, the user 2026-11-22)
        heal = (bool(b.flags3 & HEAL_FLAG) and not tmpl_spell.flags3 & HEAL_FLAG
                and not any(f[0] == 1 and f[1] == 2 for f in sig))
        # the mod's spell has no special effect but the template had one: its effect functions go (a spell with
        # another effect keeps them: which function that effect needs isn't known here, e.g. two blow-away effects)
        effect_gone = (b.effect == NO_EFFECT and tmpl_spell.effect != NO_EFFECT
                       and any(f[0] in EFFECT_FUNCS for f in sig))
        # the template deals a fraction of HP (Demi's flag) and the mod's spell doesn't: the fraction function goes, so
        # a power-based spell built on a fraction attack does its own damage (a Blitz on a dance step: no damage at all)
        fraction_gone = (tmpl_spell.flags3 & FRACTION_FLAG and not b.flags3 & (FRACTION_FLAG | HEAL_FLAG)
                         and any(f[0] == 33 and f[1] == 2 for f in sig))
        status_only = sig and all(f[0] in STATUS_FUNCS for f in sig)
        gained = status_only and b.power and not b.flags3 & (FRACTION_FLAG | HEAL_FLAG)
        # (with a special effect too, when the mod's spell isn't vanilla's: a mod's Overcast and Evil Toot deal damage beside
        # their statuses, and dealt none here until the ROM's own battle code was asked, 2026-12-27)
        status_to_damage = gained and (b.effect == NO_EFFECT or b.power != tmpl_spell.power and self.leaves_damage(b.effect))
        if (tb == bb and tl == bl and not swap and not heal and fixed_heal is None
                and not effect_gone and not fraction_gone and not status_to_damage
                and not (retuned and any(f[0] == GROUND_DAMAGE for f in sig))):
            return gid, standard_value
        funcs = [f for f in sig if f[0] not in STATUS_FUNCS and not (effect_gone and f[0] in EFFECT_FUNCS)
                 and not (fraction_gone and f[0] == 33 and f[1] == 2)]
        if retuned:
            funcs = [list(MAGIC_DAMAGE_FUNC) if f[0] == GROUND_DAMAGE else f for f in funcs]
        # a damage spell (power, no heal) left without a damage function: the PR's Physical or Magic one, as
        # the physical bit says (a mod's power-60 Blind spell built on Pearl Wind kept only its heal-by-HP)
        if ((effect_gone or fraction_gone or status_to_damage)
                and b.power and not b.flags3 & HEAL_FLAG and fixed_heal is None
                and not any(f[0] in (1, 2, 3) for f in funcs)):
            funcs.insert(0, list(PHYSICAL_DAMAGE_FUNC if b.flags1 & 0x01 else MAGIC_DAMAGE_FUNC))
            standard_value = str(b.power)
        if fixed_heal is not None:
            # The ROM supplies the recovery effect. Only borrow the template's presentation:
            # Pep Up also kills the caster and restores MP, which Repair does neither of.
            funcs = [list(FIXED_HP_HEAL_FUNC)]
        elif heal:
            funcs = [list(HEAL_FUNC)] + [f for f in funcs if f[0] not in (1, 2, 3)]   # no damage beside it
            self.heals_added.append(S.spell_label(self.mod, b.id, b.name) or str(b.id))
        if swap:
            funcs = [[2, 0, 0, 0] if phys and f[0] == 3 else [3, 1, 0, 0] if not phys and f[0] == 2 else list(f) for f in funcs]
            self.physical_swaps += 1
        conds = [STATUS_TO_COND[x] for x in bb if x in STATUS_TO_COND]
        if conds:
            if bl:
                conds = conds + [COND_TWIN[c] for c in conds if c in COND_TWIN]
                funcs.append([12, self.new_condition_group(conds), 0, 0])
            elif len(conds) == 1:
                funcs.append([9, conds[0], 0, 0])
            else:
                funcs.append([10, self.new_condition_group(conds), 0, 0])
        # nothing left (the template's statuses gone, no damage of the mod's): an empty group, not the template's, which
        # still held those statuses (a mod's Bedevil on Specter only Muddled; effect_fields gives it its effect); but the
        # same special effect keeps the template's, whose condition is the effect's own (Overcast's 82, no SNES status)
        if not funcs and (b.effect == tmpl_spell.effect != NO_EFFECT or "spell_effects" not in self.rom_bits):
            return gid, standard_value
        return self.function_group(funcs[:3]), standard_value

    def effect_fields(self, t, trow, b, new, label):
        """What battle_fields leaves to the template but the mod's spell says otherwise (spell audit 2026-12-18):
        * the MP bit (flags2 $80): HP damage / drain / heal <-> MP (Rasp's (3, 2), Osmose's (69, 2), MP heal (1, x, 3));
          a mod's Leech, Bedevil, Purge and Tapir hit HP;
        * the special effect's program: a template's process_prog came with its effect or level flag and leaves with
          them (a mod's Black Omen on L.4 Flare hit only levels divisible by 4, Discord on Dischord halved levels and
          missed bosses, Tapir on vanilla's ran BAKU's full restore, Ragnarok kept Metamorphose); a mod's effect that
          vanilla runs through one program gets it (a mod's $1A Ragnarok / Meltdown / X-Meteo: FixedDamage);
        * fractions (flags3 $80): the template's percentage is the template's power (a mod's Phoenix revived at 1/4, not
          full; Grav Bomb, Cyclonic, Lode Stone), and a fractional spell on a plain template (Air Blast on Aero) dealt
          power-8 magic damage;
        * effect $23 (X-Zone) makes the Death status a banish (condition 68): a mod's spell without it kills (Snare).
        Changes `new` (process_prog, data_a/b/c, invalid_boss, battle_function_group_id, standard_value) in place."""
        funcs = fsig(self.fg, int(new["battle_function_group_id"]))
        before = [list(f) for f in funcs]
        heal = bool(b.flags3 & HEAL_FLAG)
        # MP bit
        tm, bm = bool(t.flags2 & MP_FLAG), bool(b.flags2 & MP_FLAG)
        if tm != bm:
            for f in funcs:
                if f[0] in (3, 69) and f[1] in (1, 2):
                    f[1] = 2 if bm else 1
                elif f[0] == 1 and f[2] in (2, 3):
                    f[2] = 3 if bm else 2
        # the special effect's program
        prog = new["process_prog"]
        by_plugin = False
        # the effect drives a spell that has one: the level flag counts only without (a mod sets it on Golem and Mantra)
        if b.effect != t.effect or b.effect == NO_EFFECT and b.flags3 & LEVEL_FLAG != t.flags3 & LEVEL_FLAG:
            impl = self.effect_impl.get(b.effect) if b.effect != NO_EFFECT and not b.flags3 & LEVEL_FLAG else None
            if impl and impl["prog"] == FIXED_DAMAGE_PROG and getattr(b, "targets", 0) & MULTI_TARGET_BITS and not heal:
                funcs = self.fixed_by_plugin(b, new, funcs, label)
                prog, impl, by_plugin = "None", None, True
            if impl and not heal:
                prog = impl["prog"]
                for c, v in zip(("data_a", "data_b", "data_c"), impl["data"]):
                    new[c] = power_value(v, b.power)
                new["invalid_boss"] = impl["boss"]
                funcs = [[UNIQUE_FUNC, 0, 0, 0]] + [f for f in funcs if f[0] in STATUS_FUNCS]
            elif trow["process_prog"] in self.effect_progs and not by_plugin:
                boss_prog = trow["invalid_boss"] != "0" and any(
                    v["prog"] == trow["process_prog"] and v["boss"] != "0" for v in self.effect_impl.values())
                prog = "None"
                new["data_a"] = new["data_b"] = new["data_c"] = "0"
                if boss_prog:
                    new["invalid_boss"] = "0"
                funcs = [f for f in funcs if f[0] != UNIQUE_FUNC]
                if b.power and not heal and not any(f[0] in (1, 2, 3, 33, 69) for f in funcs):
                    funcs.insert(0, list(PHYSICAL_DAMAGE_FUNC if b.flags1 & 0x01 else MAGIC_DAMAGE_FUNC))
                    if bm:
                        funcs[0][1] = 2
                    new["standard_value"] = str(b.power)
                elif heal and b.power and not any(f[0] in (1, 34) for f in funcs):
                    funcs.insert(0, [1, 2, 3 if bm else 2, 0])
                    new["standard_value"] = str(b.power)
        if prog == FIXED_DAMAGE_PROG and not heal:
            # the PR's fixed damage is standard_value x 1000; a mod's own amount (profile.fixed_spell_heals: a mod's
            # BlowFish is power x 50, c2.asm) where it comes out whole (Ragnarok 200 -> 10000, Blow Fish 20 -> 1000)
            scale = self.profile.fixed_spell_heals.get(b.effect)
            if scale is not None:
                amount = b.power * scale
                if amount % FIXED_DAMAGE_UNIT:
                    funcs = self.fixed_by_plugin(b, new, funcs, label)
                    prog = "None"
                else:
                    new["standard_value"] = str(amount // FIXED_DAMAGE_UNIT)
        if prog == STEPS_PROG and b.effect == STEPS_EFFECT and b.power and b.power != STEPS_UNIT:
            self.rule(b, amount={"steps": b.power})
            self.fixes["steps by the plugin"].append(f"{label} / {b.power}")
        if b.effect == HUMANS_EFFECT and t.effect != HUMANS_EFFECT and not heal:
            self.rule(b, times={"humans": 2})
            self.fixes["double against humans by the plugin"].append(label)
        if b.effect == RANDOM_HITS_EFFECT and not heal:
            self.rule(b, hits={"base": RANDOM_HITS, "random": True})
            self.fixes["attacks on random targets by the plugin"].append(label)
        if heal and b.power and not b.flags1 & IGNORES_DEFENSE_FLAG and not b.flags3 & (FRACTION_FLAG | LIFT_FLAG):
            self.rule(b, times={"defended": True})
            self.fixes["healing cut by defense by the plugin"].append(label)
        # fractions
        if b.flags3 & FRACTION_FLAG:
            fid = 34 if heal else 33
            have = [f for f in funcs if f[0] == fid and f[1] == 2]
            if have and (b.power != t.power or not t.flags3 & FRACTION_FLAG):
                for f in have:
                    f[:] = fraction_func(fid, b.power)
            elif not have and fid == 33 and b.power and prog == "None":
                funcs = [f for f in funcs if f[0] not in (2, 3)]
                funcs.insert(0, fraction_func(33, b.power))
            new["standard_value"] = str(b.power) if fid == 33 or new["standard_value"] == str(t.power) else new["standard_value"]
        # X-Zone's banish
        if t.effect == XZONE_EFFECT and b.effect != XZONE_EFFECT:
            for f in funcs:
                if f[0] == 9 and f[1] == XZONE_DEATH:
                    f[1] = DEATH
        new["process_prog"] = prog
        if funcs != before:
            new["battle_function_group_id"] = str(self.function_group(funcs[:3]) if funcs else 0)
        for kind, did in (("MP bit", tm != bm), ("effect program", prog != trow["process_prog"]),
                          ("fraction", b.flags3 & FRACTION_FLAG and funcs != before)):
            if did:
                self.fixes[kind].append(label)

    def powerless(self, t, b, new):
        """A miss when the mod gave the spell a power and the finished row makes nothing of it: only statuses, no program
        and no rule of the plugin's. Asked once the row is done, since effect_fields may still give it a program (a mod's
        Bedevil) or the plugin its amount (a mod's Mindblow)."""
        if not b.power or b.power == t.power or b.flags3 & (FRACTION_FLAG | HEAL_FLAG) or new.get("process_prog", "None") != "None" \
                or M.spell(b.id) in effect_rules:
            return
        sig = fsig(self.fg, int(new["battle_function_group_id"]))
        if sig and all(f[0] in STATUS_FUNCS for f in sig):
            port_misses.REC.add_unknown("spells", {f"{S.spell_label(self.mod, b.id, b.name) or b.id}: power {b.power} with effect "
                                                   f"${b.effect:02X}, on a row that deals no damage": 1})

    @staticmethod
    def rule(b, **what):
        effect_rules.setdefault(M.spell(b.id), {}).update(what)

    @staticmethod
    def leaves_damage(effect):
        """Whether a spell with this special effect still deals the damage its power says: vanilla's routines that only pick
        targets, statuses or a factor (snes_spell_effects.ROUTINES)."""
        import snes_spell_effects as E
        return effect == NO_EFFECT or effect in E.ROUTINES and "by" not in E.ROUTINES[effect]

    def fixed_by_plugin(self, b, new, funcs, label):
        """A set amount the PR's FixedDamage can't deal: the row's functions become plain magic damage with its statuses,
        and the amount goes to the plugin (effect_rules). A mod whose amount isn't known (no profile.fixed_spell_heals
        entry for the effect) is a miss: its row deals damage by the spell's power, which is wrong."""
        scale = self.profile.fixed_spell_heals.get(b.effect)
        if scale and b.power:
            self.rule(b, amount={"fixed": b.power * scale})
            self.fixes["fixed damage by the plugin"].append(f"{label} {b.power * scale}")
        else:
            port_misses.REC.add_unknown("spells", {f"{label}: a set amount on more than one target": 1})
        new["data_a"] = new["data_b"] = new["data_c"] = "0"
        new["standard_value"] = str(b.power)
        return [list(MAGIC_DAMAGE_FUNC)] + [f for f in funcs if f[0] in STATUS_FUNCS]

    # Functions a whole-field range (9) works with: vanilla's Quake and W Wind have it with 3 and 33; the status
    # functions share 3's class.
    WHOLE_FIELD_FUNCS = {3, 9, 10, 12, 33}
    SIDE_RANGES = {"2", "4", "9", "16"}   # ranges of a whole side or the field

    def routine_fields(self, tmpl_spell, tmpl_row, b, new, label):
        """Everything the mod's spell does by its record and the mod's own effect routines (snes_spell_effects), over
        the template's row: battle_fields and effect_fields for a mod that names its routines."""
        if tmpl_row["standard_value"] == str(tmpl_spell.power):
            new["standard_value"] = str(b.power)
        same = self.effects.as_template(b, tmpl_spell)
        self.own_effects[int(new["id"])] = not same
        if not same and b.targets & 0x0C:   # a whole side, where the PR gave the template's one target for what it does
            for col in ("renge_id", "battle_renge_id"):
                if new[col] not in self.SIDE_RANGES:
                    new[col] = self.range_for(col, b, new[col])
        if b.flags3 & LEVEL_FLAG:
            new["accuracy_rate"] = "100"   # the byte is the level's divisor; vanilla's four have this
        out = self.effects.fields(b, tmpl_spell, new)
        if out is not None:
            funcs, columns = out
            for f in funcs:
                if isinstance(f[1], tuple):
                    f[1] = self.condition_set(f[1])
            new.update(columns, battle_function_group_id=str(self.function_group(funcs)))
            self.fixes["effect"].append(label)
        k = int(new["id"])
        rule = self.effects.rules.get(k)
        if rule and rule.get("hits", {}).get("random"):
            # each hit picks its own target: the row takes the whole side to pick from
            import snes_spell_effects as E
            for col in ("renge_id", "battle_renge_id"):
                fm = self.maps.get(col)
                new[col] = nearest_target_range(fm.table, E.RANDOM_SIDE) if fm and fm.table else new[col]
        ids = {f[0] for f in fsig(self.fg, int(new["battle_function_group_id"]))}
        whole = tmpl_row["battle_renge_id"] == "9" or bool(ids) and ids <= self.WHOLE_FIELD_FUNCS
        for col in ("renge_id", "battle_renge_id"):
            if new[col] == "9" and not whole:
                new[col] = "4"
            elif new[col] == "4" and whole and self.range_for(col, b, new[col]) == "9":
                new[col] = "9"
        self.everyone_to_side.discard(k)
        if not whole and self.range_for("battle_renge_id", b, "0") == "9":
            self.everyone_to_side.add(k)
        self.set_system(tmpl_spell, b, new)
        menu, battle = tmpl_row["menu_function_group_id"], tmpl_row["battle_function_group_id"]
        if menu == "0" and b.flags2 & MENU_FLAG:
            new["menu_function_group_id"], new["menu_renge_id"] = new["battle_function_group_id"], new["battle_renge_id"]
        elif menu != "0" and fsig(self.fg, int(menu)) == fsig(self.fg, int(battle)):   # all of vanilla's but Warp's
            new["menu_function_group_id"] = new["battle_function_group_id"]

    # ability.system_id by what the spell does, as vanilla's rows have it
    HEALS, HELPS, HARMS, HINDERS = "1", "2", "3", "5"
    AILMENTS = {5, 6, 7, 9, 10, 12, 13, 14, 15, 16, 18, 20, 22, 32}   # conditions a caster gives an enemy

    def set_system(self, tmpl_spell, b, new):
        """system_id for a spell that does another kind of thing than its template."""
        f, t = self.effects.rom(b), self.effects.van(tmpl_spell)
        if (f.does, bool(f.add), bool(f.lift)) == (t.does, bool(t.add), bool(t.lift)) or f.own is not None:
            return
        if f.does:
            new["system_id"] = self.HARMS if f.does == "damage" else self.HEALS
        elif f.add:
            harm = {STATUS_TO_COND[x] for x in f.add} & self.AILMENTS
            new["system_id"] = self.HINDERS if harm else self.HELPS

    def condition_set(self, conds):
        """A condition group of exactly these, as vanilla's or this porter's, or a new one."""
        if not hasattr(self, "_cond_sets"):
            sets = defaultdict(list)
            for r in self.cg:
                sets[int(r["group_id"])].append((int(r["condition_id"]), r["type_id"], r["invocation_rate"]))
            self._cond_sets = {frozenset(v): g for g, v in sorted(sets.items(), reverse=True)}
        key = frozenset((c, "1", "0") for c in conds)
        if key not in self._cond_sets:
            self._cond_sets[key] = self.new_condition_group(sorted(set(conds)))
        return self._cond_sets[key]

    # --- main -----------------------------------------------------------------------
    def convert(self, fm, value, fallback):
        out = fm.convert(value) if fm else None
        return out if out is not None else fallback

    def elements_for(self, spell, tmpl_row, k=None, tmpl=None):
        """attribute_id and attribute_group_id for the spell's element byte: the learned tables', else (a set of
        elements no vanilla spell has) one element as attribute_id, several as a group of them (attribute_id 0, the
        way vanilla's Merton and Flash Rain have theirs; add_element_groups makes the group). A mod's Ice+Wind
        Blizzard, Wind+Earth Sand Storm and Poison+Wind Blight kept their templates' elements before: Ice, Wind,
        Holy (2026-12-18)."""
        cols = ("attribute_id", "attribute_group_id")
        out = {c: self.convert(self.maps.get(c), spell.elements, None) for c in cols}
        aid = self.maps.get("attribute_id")
        singles = element_members(aid.table) if aid and aid.snes_field == "elements" else {}
        bits = [1 << i for i in range(8) if spell.elements >> i & 1]
        # a set of elements is the PR's own choice only for its own spell: vanilla's Flash Rain ($82, Ice + Water) is
        # Bolt + Water in the PR, and a mod's Surge ($82) took that (spell audit 2026-12-18); another spell gets its bits
        own = tmpl is None or spell.elements == tmpl.elements
        if None not in out.values() and (own or len(bits) < 2 or any(b not in singles for b in bits)
                                         or self.group_members(out) == {str(singles[b]) for b in bits}):
            return out
        if not bits or any(b not in singles for b in bits):
            return {c: tmpl_row[c] for c in cols}
        if len(bits) == 1:
            return {"attribute_id": str(singles[bits[0]]), "attribute_group_id": "0"}
        self.pending_elements[k] = frozenset((singles[b], "0") for b in bits)
        return {"attribute_id": "0", "attribute_group_id": tmpl_row["attribute_group_id"]}

    def group_members(self, out):
        """The attribute ids of an attribute_group_id / attribute_id pair's group (None for a single element)."""
        if out["attribute_id"] != "0" or out["attribute_group_id"] in ("0", None):
            return None
        return {r["attribute_id"] for r in self.ag if r["group_id"] == out["attribute_group_id"]}

    def follow_elements(self, src, copy):
        """Row `copy` was copied from ability `src`: add_element_groups gives it src's group too (a mod's Storm proc
        276 kept its template's none: the copy was made before the group)."""
        self.element_copies[src].add(copy)

    def add_element_groups(self, first_id=0):
        """The groups for elements_for's element sets, found or made once every other porter has made its attribute
        groups (port.py calls this after them), so the resistance groups keep their ids. `first_id`: the lowest id for new
        ones, for tables that are merged with a port's."""
        groups = G.GroupTable("attribute_group", "attribute_id", ("type_id",), self.ag)
        groups.next_group, groups.next_row = max(groups.next_group, first_id), max(groups.next_row, first_id)
        followers = set()
        for k, members in sorted(self.pending_elements.items()):
            gid = str(groups.find_or_create(members))
            for row in [k] + sorted(self.element_copies.get(k, ())):
                if row in self.ab.rows:
                    self.ab.rows[row] = dict(self.ab.rows[row], attribute_id="0", attribute_group_id=gid)
                    followers.add(row)
        added = {int(self.ag.rows[r]["group_id"]) for r in groups.new_rows}
        if added:
            self.log(f"element groups added: {', '.join(f'{g} {sorted(m[0] for m in groups.groups[g])}' for g in sorted(added))}")
        return {"attribute_group": set(groups.new_rows), "ability": followers}

    def range_for(self, col, spell, fallback):
        """A range column for a mod spell whose targeting differs from its template's: the targeting byte's range
        (nearest_target_range for a byte no vanilla spell has). A column learned from another field keeps the
        template's: menu_renge_id is learned from flags2, which says whether a spell works in the menu but not how
        many it hits, and the targeting byte used to be looked up in that table by mistake (it only ever matched by
        chance, giving the template's value)."""
        fm = self.maps.get(col)
        if not fm or fm.snes_field != "targets":
            return fallback
        out = nearest_target_range(fm.table, spell.targets)
        return out if out is not None else fallback

    def by_record(self, b, tmpl_spell, tmpl_row, k, new, label):
        """The columns of `new` (ability k, a row built on the template's) that the mod's 14-byte record decides: cost,
        accuracy, elements, targets, what it does, Reflect and the menu."""
        new["use_value"] = str(b.mp)
        new["condition_group_id"] = snes_casting_condition_group(new["condition_group_id"], b.mp, self.casting_groups)
        acc = self.maps.get("accuracy_rate")
        new["accuracy_rate"] = ((snes_accuracy(acc.table, b.accuracy) if acc.snes_field == "accuracy"
                                 else acc.convert(b.accuracy)) if acc else None) or tmpl_row["accuracy_rate"]
        new.update(self.elements_for(b, tmpl_row, k, tmpl_spell))
        for col in ("renge_id", "battle_renge_id", "menu_renge_id"):
            # the template's own range unless the mod changed the targeting: the byte -> range map gives the
            # commonest range, and vanilla's own differs for some (Gale Cut's 16, Vargas's group attack, as 4
            # froze the user's battle a long while, 2026-11-22; Tentacle, Bushido, Pummel, Bum Rush)
            new[col] = (tmpl_row[col] if b.targets == tmpl_spell.targets
                        else self.range_for(col, b, tmpl_row[col]))
            # range 9 (the whole field: Quake, W Wind, Merton) only on a template whose function is built for
            # it; any other function, given 9, hits the wrong side: a mod's Exploder (byte $04, templated on the
            # Lore's 163, range 3) blew up the Bomb's fellow monsters instead of the party its script aims at
            # (the user's Veldt Conjurers, 2026-11-28; a QA batch). Range 4 (all of one side,
            # multi-target) takes the script's targets: the whole party, the Conjurers untouched.
            if new[col] == "9" and tmpl_row[col] != "9":
                new[col] = "4"
                self.everyone_to_side.add(k)
        if self.effects:
            self.routine_fields(tmpl_spell, tmpl_row, b, new, label)
        else:
            group, new["standard_value"] = self.battle_fields(tmpl_spell, tmpl_row, b)
            new["battle_function_group_id"] = str(group)
            if "spell_effects" in self.rom_bits:
                self.effect_fields(tmpl_spell, tmpl_row, b, new, label)
            self.powerless(tmpl_spell, b, new)
        if "spell_flags" in self.rom_bits:
            # flags2's own bits, which the template's row carried: Reflect can't bounce it (a mod's HasteX, RegenX,
            # SleepX bounced off a Reflecting ally; its Demi, Drain, Osmose went through the party's Reflect), and
            # the menu (Dispel and !Defib were usable there in the PR only)
            refl = "1" if b.flags2 & NO_REFLECT_FLAG else "0"
            if new["invalid_reflection"] != refl:
                new["invalid_reflection"] = refl
                self.fixes["reflect"].append(label)
            if not b.flags2 & MENU_FLAG and new["menu_function_group_id"] != "0":
                new["menu_function_group_id"] = "0"
                self.fixes["not in the menu"].append(label)
            elif b.flags2 & MENU_FLAG and new["menu_function_group_id"] == "0":
                self.fixes["menu use without a menu effect (template has none)"].append(label)

    def added_attack(self, b, k):
        """An attack of the mod outside the game's 256 (an expansion's, over the slot of one the mod also keeps) as
        ability k, by its record like any other. -> (the SNES slot of the vanilla spell it looks like, matched by name)."""
        tslot, matched = self.template(b.id, b.name)
        self.templates[k] = tslot
        row = dict(self.vab[M.spell(tslot)], id=str(k), sort_id=str(k))
        self.by_record(b, self.vsp[tslot], self.vab[M.spell(tslot)], k, row, b.name or str(b.id))
        self.ab.rows[k] = row
        self.changed["ability"].add(k)
        return tslot, matched

    # a tool's columns that decide its attack; the skeans' items and abilities (25-27, 196-198) carry the same values
    # (not the accuracy: the tools' 255 always hits, while Flash can miss on the SNES)
    TOOL_COLUMNS = ("system_id", "attribute_id", "standard_value", "renge_id", "battle_renge_id",
                    "invalid_reflection", "battle_effect_asset_id", "battle_function_group_id")
    SKEAN = 81   # an item's attack that is also an ability of its own: what a tool's attack is shaped like

    def own_attacks(self):
        """Rows for the attacks only Edgar's tools make (idmap.TOOL_ATTACKS) and those the PR has as another ability
        (idmap.LIKE_ABILITY), where the profile gave them ids: the tool's or that ability's own effect and look, on
        which port() then puts the mod's record like on any vanilla row."""
        import port_flags
        items, flag_groups = P.Table("item"), port_flags.FlagGroups({}).index
        for slot, item in M.TOOL_ATTACKS.items():
            k = M.spell(slot)
            if k is None or k in self.vab.rows:
                continue
            self.vab.rows[k] = dict(self.vab[M.spell(self.SKEAN)], id=str(k), sort_id=str(k),
                                    **{c: items[item][c] for c in self.TOOL_COLUMNS})
            # an item has no content flags: can't miss and the like come from vanilla's record
            flags = frozenset(f for f, attr, mask, _mode in port_flags.FLAG_BITS if getattr(self.vsp[slot], attr) & mask)
            self.vab.rows[k]["content_flag_group_id"] = flag_groups[flags]
            self.made_like[k] = "1", str(item)
        for slot, ability in M.LIKE_ABILITY.items():
            k = M.spell(slot)
            if k not in self.vab.rows:
                self.vab.rows[k] = dict(self.vab[ability], id=str(k), sort_id=str(k))
                self.made_like[k] = "4", str(ability)

    def port(self):
        self.own_attacks()
        unmatched = []
        effect_rules.clear()
        lore_slots = getattr(self.profile, "lore_slots", None) or VANILLA_LORE_SLOTS
        lore_group = self.vab[M.spell(139)]["ability_group_id"]
        for b in self.bsp:
            k = M.spell(b.id)
            if k is None or b.id == 255:
                continue
            added = k not in self.ab.rows
            if added:
                self.add_missing(k)  # the PR dropped this slot (e.g. 164/170); a mod reuses it
            port_misses.REC.at("ability", k)   # a learned lookup with no entry is listed under this row
            v = self.vsp[b.id]
            name = b.name or v.name
            tslot, matched = self.template(b.id, name)
            if not matched:
                unmatched.append(f"{b.id}:{name}")
            self.templates[k] = tslot
            tmpl_spell = self.vsp[tslot]
            tmpl_row = self.vab[M.spell(tslot)]
            row = self.vab.rows.get(k) or self.ab[k]
            new = dict(tmpl_row)
            new["id"], new["sort_id"] = row["id"], row["sort_id"]
            if b.id < 54:
                # Spell slots define their magic school. A name match can instead be an
                # enemy or special attack (Storm matches Umaro's Storm, slot 84).
                new["type_id"] = self.vab[k]["type_id"]
                new["ability_group_id"] = self.vab[k]["ability_group_id"]
            if tmpl_row["type_id"] == DANCE_TYPE and self.vab.rows.get(k, {}).get("type_id") == LORE_TYPE:
                new["type_id"] = LORE_TYPE   # a monster's skill named like a dance (a mod's enemy Harvester) stays one
            own_type = self.vab.rows.get(k, {}).get("type_id")
            if own_type in DESPERATION_TYPES and tmpl_row["type_id"] != own_type:
                # a desperation attack named like a spell (a mod's Tornado, Celes's: the PR's W Wind by name) stays
                # one: the type picks the menu, and the spell's put it in Celes's Magic list at 0 MP with no
                # description (the user's Deck, 2026-11-28); the look stays the spell's
                new["type_id"], new["ability_group_id"] = own_type, self.vab[k]["ability_group_id"]
            own = self.vab.rows.get(k, {})
            if own.get("ability_group_id") in COMMAND_GROUPS and tmpl_row["ability_group_id"] != own["ability_group_id"]:
                # a command's slot named like another kind of skill (a Blitz in vanilla Air Blade's slot whose name
                # matches a dance by alias) stays in its command's list: the type and group pick the list, and the
                # dance's left the Blitz out of the menu while the level-up still said it was learned (2026-12-14)
                for col in ("type_id", "ability_group_id", "ability_wait"):
                    new[col] = own[col]
            lore_row(new, own, b.id, lore_slots, lore_group)
            label = S.spell_label(self.mod, b.id, b.name) or str(b.id)
            self.by_record(b, tmpl_spell, tmpl_row, k, new, label)
            if new != row:
                self.ab.rows[k] = new
                self.changed["ability"].add(k)
            if 85 <= b.id <= 92:
                # Bushido's names are its own table's (a mod also writes them into the skill
                # name table's spare slots, for its skill commands: not a rename)
                renamed = self.profile.rename_all or self.display_name(b.id, name) != self.vanilla_display_name(b.id, v.name)
            else:
                renamed = self.profile.rename_all or (b.name or v.name) != v.name
            # a slot the PR dropped has no text of its own: add_missing named a key, so it always gets one
            renamed = renamed or added
            shown = self.display_name(b.id, name) if renamed else None
            if shown and not self.profile.rename_all:
                shown = self.in_pr_words(b.id, k, shown)
                if added and shown is None:
                    shown = self.pr_name(k)   # the tool's (or that ability's) name, under the new row's own key
            self.set_text(k, M.spell(tslot), shown, self.description(b.id))
        self.describe_unchanged_magitek()
        self.log(f"physical spells: {self.physical_swaps} damage functions switched Magic <-> Physical by the mod's bit")
        self.log(f"heals the mod added (HP recovery function): {', '.join(self.heals_added) or 'none'}")
        self.log(f"whole-field range kept to one side (template not range 9): {sorted(self.everyone_to_side) or 'none'}")
        for kind, labels in sorted(self.fixes.items()):
            self.log(f"  the mod's own {kind}: {', '.join(labels)}")
        self.changed["condition_group"].update(self.casting_groups.new_rows)
        self.log(f"ability: {len(self.changed['ability'])} changed; new function groups "
                 f"{len(self.changed['function_group'])}, new status groups rows {len(self.changed['condition_group'])}")
        self.log(f"  spells using their own slot's look (no name match): {', '.join(unmatched)}")
        if effect_rules and not self.effects and not getattr(self.profile, "spell_effect_rules", False):
            # (a spell the mod left alone does what the remaster made of it, in every mod without the rules)
            same = lambda b, v: all(getattr(b, f) == getattr(v, f) for f in ("effect", "power", "flags1", "flags2", "flags3"))  # noqa: E731
            left = {M.spell(b.id) for b in self.bsp if same(b, self.vsp[b.id])}
            missed = {f"ability {k} needs the plugin's rule {r}, which this mod's plugin data doesn't take": 1
                      for k, r in effect_rules.items() if k not in left}
            if missed:
                port_misses.REC.add_unknown("spells", missed)
        self.float_miss()
        self.hit_messages()
        return self.changed

    def hit_messages(self):
        """The PR's line after an ability hits (message_conclusion BATTLE_HIT_ABILITY_<id>[_ENEMY]) belongs to the
        vanilla spell in that slot: a mod's Reflect+Image spell in L.5 Doom's slot showed "Death cast if level is
        divisible by 5." once it hit. A slot keeps its line only when its row was built on its own vanilla spell and
        the special effect is unchanged; otherwise the line goes (key renamed: the game finds none, like every
        ability without a line). No line is added: a mod may give an effect code its own meaning."""
        hit = re.compile(r"BATTLE_HIT_ABILITY_(\d+)(_ENEMY)?$")
        van = {M.spell(s.id): s for s in self.vsp if s.id != 255 and M.spell(s.id) is not None}
        mod = {M.spell(s.id): s for s in self.bsp if s.id != 255 and M.spell(s.id) is not None}
        gone = []
        for rid, r in self.mc.rows.items():
            m = hit.match(r["key_name"])
            a = int(m.group(1)) if m else None
            if a not in van or a not in mod or a not in self.templates:
                continue
            if self.templates[a] == van[a].id and mod[a].effect == van[a].effect:
                continue
            r["key_name"] += "_UNUSED"
            self.changed["message_conclusion"].add(rid)
            gone.append(a)
        self.log(f"battle lines after a hit dropped (another spell in the slot): abilities {sorted(gone)}")

    def float_miss(self):
        mod, van = ground_abilities(self.bsp, getattr(self.profile, "effect_routines", None)), ground_abilities(self.vsp)
        float_miss["on"], float_miss["off"] = sorted(mod), sorted(van - mod)
        self.log(f"miss a floating target (effect $25): abilities {float_miss['on']}, no longer {float_miss['off']}")

    def add_missing(self, k):
        """New ability row + content row + text keys for a PR id that doesn't exist."""
        self.ab.rows[k] = dict(self.vab.rows.get(k) or next(iter(self.vab)), id=str(k), sort_id=str(k))
        self.changed["ability"].add(k)
        cid = max(self.content.rows) + 1
        self.content.rows[cid] = {"id": str(cid), "mes_id_name": f"MSG_{profiles.KEY_TAG}_MAGIC_NAME_{k}", "mes_id_battle": "None",
                                  "mes_id_description": "None", "icon_id": "0", "type_id": "4",
                                  "type_value": str(k)}
        self.content_by_ability[k] = self.content.rows[cid]
        self.changed["content"].add(cid)

    BUSHIDO_NAMES = 0x0F3C40  # 12 bytes x 8, separate from the skill name table
    LORE_SLOTS = range(139, 163)

    def display_name(self, slot, name):
        if 85 <= slot <= 92:
            return S.spell_label(self.mod, slot)
        return name

    def vanilla_display_name(self, slot, name):
        if 85 <= slot <= 92:
            return S.decode_name(self.van.b(self.BUSHIDO_NAMES + 12 * (slot - 85), 12))
        return name

    def pr_name(self, k):
        if k in self.made_like:
            key = next(r["mes_id_name"] for r in self.content if (r["type_id"], r["type_value"]) == self.made_like[k])
            return P.strip_tags(self.msg.get(key, ""))
        row = self.content_by_ability.get(k)
        if not row or row["mes_id_name"] in ("None", ""):
            return ""
        return re.sub(r"^<IC_[A-Z]+>", "", self.msg.get(row["mes_id_name"], ""))

    def in_pr_words(self, slot, k, shown):
        """A changed skill name in the PR's words (tools/pr_names.py), None where that's the PR's own."""
        import pr_names
        if not hasattr(self, "_name_pairs"):
            self._name_pairs = [(self.vanilla_display_name(s.id, s.name), self.pr_name(M.spell(s.id)))
                                for s in self.vsp if M.spell(s.id) is not None]
        own = self.pr_name(k)
        text = pr_names.in_pr_words(shown, self.vanilla_display_name(slot, self.vsp[slot].name), own, self._name_pairs)
        return None if text == own else text

    def description(self, slot):
        override = getattr(self.profile, "spell_description_overrides", {}).get(slot)
        if override is not None:
            return override
        if not hasattr(self, "_descs"):
            self._descs = self.profile.descriptions() or {}
            self._esper_descs = self.profile.esper_descriptions() or []
            self._vdescs = {} if self.profile.rename_all else self.profile.vanilla_descriptions()
        d = self._descs
        if not self.profile.rename_all:  # only text the mod changed
            for key, slots in (("spells", range(54)), ("lores", self.LORE_SLOTS)):
                if slot in slots:
                    i = slot - slots.start
                    new, old = d.get(key, []), self._vdescs.get(key, [])
                    return new[i] if i < len(new) and (i >= len(old) or new[i] != old[i]) else None
            return None
        if not d:
            return None
        if slot < 54:
            return d["spells"][slot]
        if 54 <= slot <= 80:
            return self._esper_descs[slot - 54] if slot - 54 < len(self._esper_descs) else None
        if 85 <= slot <= 92:
            return d["bushido"][slot - 85]
        if 93 <= slot <= 100:
            return d["blitz"][slot - 93]
        if slot in self.LORE_SLOTS:
            lores = d.get("lores", [])
            i = slot - self.LORE_SLOTS.start
            return lores[i] if i < len(lores) else None
        return None

    def set_text(self, k, tmpl_k, name, desc):
        row = self.content_by_ability.get(k)
        tmpl = self.content_by_ability.get(tmpl_k)
        if not row or row["mes_id_name"].startswith("MSG_ITEM_") or row["mes_id_name"] in ("None", ""):
            return  # some skills share their name with an item (scrolls); items own those keys
        icon = ""
        icon_row = row if 31 <= k <= 84 and k in self.vab.rows else tmpl
        if icon_row:
            m = re.match(r"(<IC_[A-Z]+>)", self.msg.get(icon_row["mes_id_name"], ""))
            icon = m.group(1) if m else ""
        if name:
            self.messages[row["mes_id_name"]] = icon + name
        if desc:
            if row["mes_id_description"] in ("None", ""):
                row["mes_id_description"] = f"MSG_PORT_ABILITY_INF_{k}"
                self.changed["content"].add(int(row["id"]))
            self.messages[row["mes_id_description"]] = " ".join(desc.split("\n"))

    def describe_unchanged_magitek(self):
        """Describe the standard Magitek commands only where the port kept their effects."""
        for ability_id, description in MAGITEK_DESCRIPTIONS.items():
            if ability_id not in self.content_by_ability:
                continue
            content = self.content_by_ability[ability_id]
            key = content["mes_id_description"]
            if self.messages.get(key) or self.msg.get(key):
                continue
            ported, original = self.ab[ability_id], self.vab[ability_id]
            fields = ("ability_group_id", "attribute_id", "attribute_group_id",
                      "battle_renge_id", "battle_function_group_id")
            if all(ported[field] == original[field] for field in fields):
                self.set_text(ability_id, ability_id, None, description)


# --- learning: esper spells, natural magic, Blitz/Bushido levels ------------------
NATURAL = {"terra": (0x2CE3C0, (1, 19)), "celes": (0x2CE3E0, (7,))}
BUSHIDO_LV, BLITZ_LV = 0x26F490, 0x26F498
NATURAL_HOOK = 0x0A182                                  # C0/A182: vanilla's compares, a mod's JSR / JSL
NATURAL_LEARNER = {"terra": 0xA196, "celes": 0xA1B8}    # C0: each list's learner


def natural_pairs(raw):
    """A natural-magic list (16 (spell, level) pairs, FF = none) -> [(spell, level)], each spell once."""
    seen, out = set(), []
    for i in range(0, len(raw) - 1, 2):
        if raw[i] != 0xFF and raw[i] not in seen:
            seen.add(raw[i])
            out.append((raw[i], raw[i + 1]))
    return out


def snes_offset(addr, size):
    """A HiROM / ExHiROM address -> file offset (as snes_events.file_offset), None past the ROM."""
    bank, low = addr >> 16, addr & 0xFFFF
    if size > 0x400000 and 0x40 <= bank < 0x7E:
        off = 0x400000 + ((bank - 0x40) << 16) + low
    else:
        off = ((bank & 0x3F) << 16) + low
    return off if off < size else None


def natural_table(d, off):
    """A natural-magic routine (at file offset `off`) that teaches from a table per character, as
    {character: [(spell, level)]}, or None when it isn't that shape. The shape (a mod's F0/0C00):
    CMP #n / BCS first (n characters), then, in it or a subroutine it JSRs to, LDA long,X of both bytes of
    a pair (spell at A, level at A+1) and LDY #count (pairs per character, else the vanilla lists' 16):
    character c's pairs at A + c * 2 * count. Spells must be magic (0-53) or FF and levels 1-99 (FF FF =
    none), else it isn't one."""
    import re
    code = bytes(d[off:off + 96])
    if len(code) < 4 or code[0] != 0xC9 or code[2] != 0xB0:
        return None
    chars = code[1]
    parts = [code]
    for m in re.finditer(rb"\x20(..)", code, re.S):           # JSR: a subroutine in the routine's bank
        sub = (off & ~0xFFFF) | m.group(1)[0] | m.group(1)[1] << 8
        parts.append(bytes(d[sub:sub + 96]))
    def read(base, count):
        if base is None or base + chars * 2 * count > len(d):
            return None
        table = {}
        for c in range(chars):
            raw = bytes(d[base + c * 2 * count:base + (c + 1) * 2 * count])
            for i in range(0, len(raw), 2):
                if raw[i] != 0xFF and (raw[i] > 53 or not 1 <= raw[i + 1] <= 99):
                    return None
            if natural_pairs(raw):
                table[c] = natural_pairs(raw)
        return table
    for part in parts:         # (a 20 that is an operand gives a bogus "subroutine": its table won't read)
        longs = {part[i + 1] | part[i + 2] << 8 | part[i + 3] << 16 for i in range(len(part) - 3) if part[i] == 0xBF}
        for a in sorted(a for a in longs if a + 1 in longs):
            count = re.search(rb"\xA0([\x01-\x40])", part)
            table = read(snes_offset(a, len(d)), count.group(1)[0] if count else 16)
            if table is not None:
                return table
    return None


class LearningPorter:
    def __init__(self, van, mod, sp, log):
        self.van, self.mod, self.sp, self.log = van, mod, sp, log
        self.le = sp.le
        self.ch = sp.changed["learning"]
        self.naturals = set()       # the SNES characters who learn magic by level (port(); port.natural_commands)

    def content_for_spell(self, slot):
        return int(self.sp.content_by_ability[M.spell(slot)]["id"])

    def set_row(self, rid, **cols):
        row = self.le[rid]
        new = dict(row)
        for k, v in cols.items():
            new[k] = str(v)
        if new != row:
            self.le.rows[rid] = new
            self.ch.add(rid)

    def neutralize(self, rid):
        # Magicite partials can't delete rows: point leftovers at nothing. A parked row gets
        # learning type 0, which no lookup reads (the game's LearningType: 1 level, 2 magicite,
        # 3 battle background, 4 equipment, 5 job level; each lookup filters by it). Rows parked
        # inside a type matched someone: a level row at job 0 / level 0 taught its spell to every
        # character at the first level check, and a magicite row at value1 0 counted as the
        # spells of "no magicite" (MagicStoneData.GetLearnableAbilityList: type 2 and value1 =
        # the equipped magicite, no job check), so after each battle every character without
        # magicite got those spells' entries (Biggs and Wedge: 19 spells after a mod's first battle,
        # the user's report, reproduced 2026-11-07 with the game harness).
        self.set_row(rid, type_id=0, job_id=0, value1=0, value2=0)

    def new_row(self, template):
        """A new learning row (ids after the table's last), a copy of `template`'s columns."""
        rid = max(self.le.rows) + 1
        row = dict(self.le[template])
        row["id"] = str(rid)
        self.le.rows[rid] = row
        self.ch.add(rid)
        return rid

    @staticmethod
    def natural_learners(rom, log=None):
        """Who learns the two natural-magic lists: {"terra": SNES character index or None,
        "celes": ...}. A mod moves them in assembly: the routine the JSR at C0/A182 calls compares
        the character (CMP #n) before each list's learner (JSR $A196 = Terra's list, JSR $A1B8 =
        Celes's); NOPs there = nobody. Vanilla and most mods: Terra 0, Celes 6. A JSL there: see
        natural_jsl (it can add "table": {character: [(spell, level)]})."""
        d = rom.data
        out = {"terra": 0, "celes": 6}
        if d[NATURAL_HOOK] == 0x22:
            return LearningPorter.natural_jsl(d, out, log or (lambda msg: None))
        if d[0x0A182] != 0x20:
            return out
        target = d[0x0A183] | d[0x0A184] << 8          # bank C0
        code = bytes(d[target:target + 64])
        for who, call in (("terra", b"\x20\x96\xA1"), ("celes", b"\x20\xB8\xA1")):
            at = code.find(call)
            if at < 0:
                out[who] = None
                continue
            cmp_at = code.rfind(b"\xC9", 0, at)
            if cmp_at >= 0 and at - cmp_at <= 6:
                out[who] = code[cmp_at + 1]
        return out

    @staticmethod
    def natural_jsl(d, vanilla, log):
        """C0/A182 holds a JSL: its routine is read as the JSR's (CMP #n before a call to a list's
        learner, here JSL $C0A196 / $C0A1B8, or JSR in bank C0), or as a table per character
        (natural_table: a mod's JSL $F00C00, its table at F0/0C6C); the vanilla compares the
        mod left after it (C0/A186 on: CMP #n, BEQ to a learner; NOPs skipped) still teach their list.
        Neither shape: vanilla's learners, logged."""
        target = d[NATURAL_HOOK + 1] | d[NATURAL_HOOK + 2] << 8 | d[NATURAL_HOOK + 3] << 16
        off = snes_offset(target, len(d))
        if off is None:
            log(f"  natural magic: C0/A182 JSLs to {target:06X}, past the ROM: vanilla's learners kept")
            return vanilla
        code = bytes(d[off:off + 96])
        out, found = {"terra": None, "celes": None}, False
        for who, learner in NATURAL_LEARNER.items():
            calls = [bytes([0x22, learner & 0xFF, learner >> 8, 0xC0])]
            if target >> 16 == 0xC0:
                calls.append(bytes([0x20, learner & 0xFF, learner >> 8]))
            for call in calls:
                at = code.find(call)
                if at < 0:
                    continue
                found = True
                cmp_at = code.rfind(b"\xC9", 0, at)
                out[who] = code[cmp_at + 1] if cmp_at >= 0 and at - cmp_at <= 6 else vanilla[who]
                break
        table = natural_table(d, off)
        if not found and table is None:
            log(f"  natural magic: C0/A182 JSLs to {target:06X}, a routine the porter can't read: "
                f"vanilla's learners kept (Terra's list to character 0, Celes's to 6)")
            return vanilla
        pc = NATURAL_HOOK + 4
        while pc < NATURAL_LEARNER["terra"]:
            if d[pc] == 0xEA:
                pc += 1
                continue
            if d[pc] != 0xC9 or d[pc + 2] != 0xF0:
                break
            dest = pc + 4 + (d[pc + 3] ^ 0x80) - 0x80
            for who, learner in NATURAL_LEARNER.items():
                if dest == learner and out[who] is None:
                    out[who] = d[pc + 1]
            pc += 4
        if table is not None:
            out["table"] = table
            log(f"  natural magic: C0/A182 JSLs to {target:06X}, a table per character: "
                f"{', '.join(f'character {c} ({len(p)})' for c, p in sorted(table.items())) or 'nobody'}"
                f"; Terra's list to {out['terra']}, Celes's to {out['celes']}")
        return out

    def teach_natural_table(self, rows, learners, table, sp):
        """Natural magic from a table per character (natural_learners' "table"): each character's list on
        their job (PR job = SNES character + 1; Terra's second job too), a vanilla list added for whoever
        still learns it (its spells the character has skipped), on the two lists' rows (more copied as
        needed, leftovers parked)."""
        lists = {c: list(pairs) for c, pairs in table.items()}
        for who, (off, jobs) in NATURAL.items():
            c = learners.get(who)
            if c is None:
                continue
            have = {s for s, _ in lists.get(c, [])}
            lists.setdefault(c, []).extend(p for p in natural_pairs(self.mod.b(off, 32)) if p[0] not in have)
        also = {jobs[0]: tuple(jobs[1:]) for _, jobs in NATURAL.values()}      # Terra: PR jobs 1 and 19
        want = [(job, lv, spell) for c, pairs in sorted(lists.items()) for job in (c + 1,) + also.get(c + 1, ())
                for spell, lv in pairs]
        pool = sorted(rid for _, jobs in NATURAL.values() for job in jobs for rid in rows[("1", job)])
        while len(pool) < len(want):
            pool.append(self.new_row(pool[0]))
        for rid, (job, lv, spell) in zip(pool, want):
            self.set_row(rid, job_id=job, value1=lv, content_id=self.content_for_spell(spell))
        for rid in pool[len(want):]:
            self.neutralize(rid)
        for c, pairs in sorted(lists.items()):
            self.log(f"  natural magic, character {c} (job {c + 1}): {', '.join(f'{sp[s].name} {lv}' for s, lv in pairs)}")

    def port(self):
        rows = defaultdict(list)
        for r in self.le:
            rows[(r["type_id"], int(r["job_id"]))].append(int(r["id"]))
        # Esper spells (type 2): one pool of row ids, refilled with a mod's lists.
        pool = sorted(i for (t, j), ids in rows.items() if t == "2" for i in ids)
        entries = []
        sp_pairs = getattr(self.sp.profile, "esper_learning", "snes") == "sp"
        for e, raw in enumerate(self.mod.table(*S.ESPERS)):
            esper_content = M.esper_content(e)
            if esper_content is None:
                continue
            for j in ((0, 2, 4) if sp_pairs else (0, 2, 4, 6, 8)):
                first, spell = raw[j], raw[j + 1]
                if spell == 0xff or not first:
                    continue
                if sp_pairs:
                    # A mod: an SP cost; no learning from battles, only the SP bank (rate 0 = no progress)
                    rate = 0 if self.sp.profile.spell_bank_only else max(1, round(100 / first))
                else:
                    rate = first                                  # the SNES learn rate (x1..x20)
                entries.append((esper_content, rate, self.content_for_spell(spell)))
        while len(pool) < len(entries):
            pool.append(self.new_row(pool[0]))                    # A mod's espers can teach 5 spells each
        for rid, (esper, rate, content) in zip(pool, entries):
            self.set_row(rid, type_id=2, job_id=0, value1=esper, value2=rate, content_id=content)
        for rid in pool[len(entries):]:
            self.neutralize(rid)
        # Natural magic (type 1, by level), learned by whoever the mod's assembly picks for each list
        sp = S.spells(self.mod)
        learners = self.natural_learners(self.mod, self.log)
        table = learners.pop("table", None)
        self.naturals = {c for c in learners.values() if c is not None} | {c for c, pairs in (table or {}).items() if pairs}
        if table is not None:
            self.teach_natural_table(rows, learners, table, sp)
        for who, (off, jobs) in (NATURAL.items() if table is None else ()):
            t = self.mod.b(off, 32)
            seen, spells = set(), []
            for i in range(0, 32, 2):
                if t[i] != 0xff and t[i] not in seen:
                    seen.add(t[i])
                    spells.append((t[i], t[i + 1]))
            learner = learners[who]
            ids_by_job = {job: sorted(rows[("1", job)]) for job in jobs}
            if learner != (0 if who == "terra" else 6):
                # the list's rows go to the learner's job (PR job = SNES character + 1), or nowhere
                for job in jobs[1:]:
                    for rid in ids_by_job[job]:
                        self.neutralize(rid)
                moved = ids_by_job[jobs[0]]
                if learner is None:
                    for rid in moved:
                        self.neutralize(rid)
                    self.log(f"  {who}'s natural magic: nobody learns it")
                    continue
                ids_by_job = {learner + 1: moved}
                self.log(f"  {who}'s natural magic -> SNES character {learner} (job {learner + 1})")
            if learner == 0 and not seed_rules.now().random_magic:
                # PR gives Terra her lv1 spell up front. Not in a seed with
                # random lists: a level-1 spell needs its row there, and the
                # plugin drops the PR's built-in Cure/Fire where the seed doesn't teach them
                spells = [x for x in spells if x[1] > 1]
            for job, ids in ids_by_job.items():
                ids = list(ids)
                while len(ids) < len(spells):
                    ids.append(self.new_row(ids[0]))      # e.g. Terra's 15 after the lv1 one: 14 rows
                for rid, (spell, lv) in zip(ids, spells):
                    self.set_row(rid, job_id=job, value1=lv, content_id=self.content_for_spell(spell))
                for rid in ids[len(spells):]:
                    self.neutralize(rid)
            self.log(f"  {who}: {', '.join(f'{sp[s].name} {lv}' for s, lv in spells)}")
        # Bushido (Cyan, job 3) and Blitz (Sabin, job 6) learn levels.
        for job, off, first in ((3, BUSHIDO_LV, 85), (6, BLITZ_LV, 93)):
            levels = self.mod.b(off, 8)
            for n, rid in enumerate(sorted(rows[("1", job)])):
                self.set_row(rid, value1=levels[n], content_id=self.content_for_spell(first + n))
        # A randomized seed that moves commands (SeedRules.skills_follow_commands) learns them the way its ROM does:
        # the learners are the characters the seed gives the command (SwdTech 7 / Blitz 10), each at its own level
        # on joining and after battles, or every character (everyone_learns). So each
        # learner gets the job's rows, and the vanilla job keeps them only while it is a learner (a holder away from
        # Cyan knew nothing until Cyan joined and levelled: Bushido stayed unusable). The PR's party-wide sharing
        # (plugin StartSkills.Sync) hands what any character knows to the command's holders.
        seed = seed_rules.now()
        if seed.skills_follow_commands:
            chars = S.characters(self.mod)[:14]
            for skill, snes_cmd, job in (("Bushido", 7, 3), ("Blitz", 10, 6)):
                learners = [ch.id + 1 for ch in chars if job in seed.everyone_learns or snes_cmd in ch.commands]
                base = sorted(rows[("1", job)])
                for learner in learners:
                    if learner == job:
                        continue
                    for rid in base:
                        new = self.new_row(rid)
                        self.set_row(new, job_id=learner)
                if job not in learners:
                    for rid in base:
                        self.neutralize(rid)
                self.log(f"  {skill} learners (jobs): {learners}{'' if job in learners else f'; job {job} learns none'}")
        # Equipment that teaches a spell while worn (type 4: value1 = item content, value2 = rate,
        # content = the spell; SNES item byte 3 = rate, byte 4 = spell): the mod's (a mod drops some:
        # -pd's Life spells), rows that lost theirs never teach (rate 0)
        item_rows = {int(self.le[rid]["value1"]): rid for rid in rows.get(("4", 0), [])}
        taught = 0
        for iv, ib in zip(S.items(self.van), S.items(self.mod)):
            cid = M.item_content(ib.id)
            if not cid or (iv.raw[3], iv.raw[4]) == (ib.raw[3], ib.raw[4]):
                continue
            rate, spell = ib.raw[3], ib.raw[4]
            teaches = rate and spell != 0xFF and M.spell(spell) is not None and M.spell(spell) in self.sp.content_by_ability
            rid = item_rows.get(cid)
            if rid is None and teaches and item_rows:
                rid = self.new_row(next(iter(item_rows.values())))
            if rid is None:
                continue
            if teaches:
                self.set_row(rid, value1=cid, value2=rate, content_id=self.content_for_spell(spell))
            else:
                self.set_row(rid, value2=0)
            taught += 1
        if taught:
            self.log(f"  equipment spells: {taught} items changed")
        self.log(f"learning: {len(self.ch)} rows changed ({len(entries)} esper spells)")
