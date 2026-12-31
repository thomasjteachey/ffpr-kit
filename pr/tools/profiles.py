"""Per-mod settings for the shared SNES -> Pixel Remaster porter (tools/port.py).

Everything in the porter works by diffing a modded FF6 ROM (US v1.0 layout)
against vanilla. A profile only says where the ROM is, where the Magicite mod
goes, and how to read the mod's own text and extras.
"""
import os

import prdata as P

PROJECT = os.path.normpath(os.path.join(P.ROOT, ".."))

# The tag in the porter's own text keys and shop calls (MSG_<tag>_MAGIC_NAME_n, MSG_<tag>_MON_NAME_n, SysCall
# "<tag>:shop n"): the first mod's, in every mod ported so far, and their plugins look for it.
KEY_TAG = "BNW"


# what a profile's rom_battle_bits can take from the ROM:
#   kind           monsters' human and undead bits (port)
#   run            a monster that can't be run from (port_encounters)
#   sketch         can't-sketch and the sketch pairs (port_skills)
#   specials       the specials the PR lacks, and their unblockable bit (port_specials)
#   spell_effects  spells' MP, effect programs and fractions (port_spells)
#   spell_flags    Reflect and the menu (port_spells)
ROM_BATTLE_BITS = frozenset({"kind", "run", "sketch", "specials", "spell_effects", "spell_flags"})


def rom_bits(profile):
    """The parts of ROM_BATTLE_BITS a profile takes: all for True, none for False, else the ones it names."""
    want = getattr(profile, "rom_battle_bits", False)
    parts = ROM_BATTLE_BITS if want is True else frozenset(want or ())
    if parts - ROM_BATTLE_BITS:
        raise ValueError(f"unknown rom_battle_bits: {sorted(parts - ROM_BATTLE_BITS)}")
    return parts


class Profile:
    name = "generic"
    mod_name = "Generic"
    rom = None
    rage_odds = (50, 50)  # vanilla: each Rage attack half the time
    rages_from_battles = False   # its Gau learns Rages from any battle he wins, not only on the Veldt (port_effects.add_rages)
    rename_all = False    # True: use the mod's names everywhere; False: only names/text the mod changed
    spell_bank_only = False  # True: espers teach nothing in battle (learn rate 0); spells come from
                             # the plugin's SP bank instead (a mod's c2.asm "Remove learning spells")
    fixed_spell_heals = {}  # SNES effect id -> HP per point of spell power, for spells with the healing flag
    # the porter takes the ROM's battle bits the templates used to decide: True for a mod whose bytes all mean vanilla's
    # (check them cell by cell), or only the parts that do (ROM_BATTLE_BITS); off keeps the templates'. A mod that rewrote
    # the effects names its own for "spell_effects" (effect_routines) and keeps the templates' for "sketch": taken from
    # one's ROM as vanilla's, its Siren got Mind Blast's program, and one ability filled its sketches. "specials" stand
    # apart from both (byte 31, C2/3302): without them a monster whose slot has no special in the PR only Fights
    rom_battle_bits = False
    # the hits of its monsters' special attacks look as the mod's own numbers (CF/37C0) and records (EC/E6E8) say:
    # port_special_looks.Specials' arguments, {} for both where the original game has them. None: an ability's own
    special_looks = None
    # what the mod's own battle code does for a spell's special effect byte where it rewrote vanilla's routine: {effect:
    # description} in snes_spell_effects' words ({} when it only moved or kept them all). With "spell_effects" in
    # rom_battle_bits every spell's functions, amounts, statuses, hits and targets then come from its record read this
    # way, and snes_spell_effects.plugin_rules has what the PR has no function for (the plugin's PrKit.Ff6.SpellEffects).
    # None: the vanilla meaning of the bytes, taken piece by piece from the templates (port_spells.effect_fields)
    effect_routines = None
    # True: the mod's plugin data has port_spells.plugin_rules() under "spell_effects" and its plugin applies them
    # (PrKit.Ff6.SpellEffects): what a spell does that no row can hold. Without it such a spell is a miss of the port's
    spell_effect_rules = False
    # the spell slots whose fractions of HP take the target's current HP, when the mod's code has a list and the rest
    # take its max HP; None: all current, as vanilla (read with effect_routines)
    current_hp_fractions = None
    # {the mod's spell name: vanilla's name (SNES or PR) of the spell whose row it is built on}, both in lower case: a
    # renamed or moved spell otherwise keeps its slot's old look and effect (port_spells.template). A spell slot as the
    # key goes before the names: for a name another vanilla spell also has
    spell_aliases = {}
    # a mod's "Scan Status" patch: Scan ignores can't-scan and hides HP for byte 18 bit 6 (port.scan_status)
    scan_status = False
    esper_learning = "snes"  # "snes": an esper's 5 (rate, spell) pairs, the PR's learn rate = the SNES
                             # rate (Ramuh Bolt x10 = 10); "sp": a mod's 3 (SP cost, spell) pairs
    drill_saps = False       # True: the Drill also sets Sap
    marked_boss_death = None  # with snes_ai_rules other than vanilla's, say which: True when HP loss doesn't kill the
                              # monsters marked by byte $12 bit 6 (their own script ends the fight), else False
    monster_names = False  # True: the mod's monster names onto the PR's (tools/port_names.py; with
                           # rename_all every monster's, else only those the mod renamed)
    character_names = False  # True: the mod's names for the 14 characters onto MSG_CHAR_NAME_01..14, for those
                             # it renamed (tools/port_names.port_character_names; a mod's c, makeover)
    stat_cap = None  # e.g. 255: raise the PR's 128 caps on Vigor/Stamina/Speed/Magic/magic power
                     # (game_constant_int.csv). Caps are raised anyway where a monster needs it.
    table_check = True   # find tables the mod moved (tools/snes_tables.py) and read them where they are;
                         # False for a profile that hands the porter its own US-layout image
    ignore_moved = False  # True (or port.py --ignore-moved): port even when a moved table can't be followed
    mod_media = False     # True (port.py --rom sets it): the mod's own songs (tools/snes_music.py -> <port>/music) and
                          # character sprites and portraits (tools/snes_mod_art.py -> <port>/art), with
                          # sprite_images = "snes" for its monsters (tools/port_sprites.py)
    port_maps = False    # True: the mod's new and changed maps too (tools/mod_maps.py); on for a --rom port.
                         # Off for the released mods (their maps are their own tools')
    rom_dialogue = True   # the mod's dialogue from its ROM (tools/rom_dialog.py); False: the mod brings its own
                          # (its own scripts or dialog tool) or keeps the PR's
    native_bits = True    # changes to event bits the PR keeps in its own scripts and items (tools/port_native_bits.py);
                          # False: the mod brings its own
    scene_checks = True   # a check of the story the mod took out of a scene goes from the remaster's scene too (same tool);
                          # False: the mod's own tools and plugin run its scenes (a randomizer's)
    dialog_reviewed = {}  # tools/dialog_lint.py findings on the mod's dialogue looked at and kept ({PR key: why});
                          # an open error (a page count that can soft-lock a scene) stops the port
    seed = None           # a randomized seed's own rules (seed_rules.SeedRules), set by its seed tool
    file_tag = None       # the tag in the mod's own generated file names (sc_ai_<tag>_NNN, <tag>_chests.json ...;
                          # prdata.file_tag): set it to what the mod's released folders use. None: PRKIT_FILE_TAG,
                          # else the first mod's

    @property
    def out(self):
        return os.path.join(P.ROOT, "mods", self.mod_name)

    def descriptions(self):
        """{"items": [...], "spells": [...], ...} in the mod's ROM, or None to keep the PR's text."""
        import ff6_text
        try:
            secs = ff6_text.sections(self.rom, only=("items", "spells", "lores"), counts={"lores": 24})
        except Exception:
            return None
        return secs

    def vanilla_descriptions(self):
        import ff6_text
        return ff6_text.sections(P.VANILLA_ROM,
                                 only=("items", "spells", "lores"), counts={"lores": 24})

    def esper_descriptions(self):
        return None

    def extra_data(self, rom):
        """Mod-specific data exported for a plugin (<mod>_data.json), or None."""
        return None

    def extra_messages(self, rom):
        """Extra text keys the mod's plugin uses ({key: text}), or None."""
        return None

    def boss_event_port(self, out_dir, tables, log, rom_data):
        """Start the mod's story fights that the PR has no event for, from its map scripts -> {table: changed ids}."""
        return {}

    def story_lines(self, messages):
        """{PR story key: text} of lines the mod's own scenes show (messages: the port's own keys so far)."""
        return {}


# what a port made from a ROM alone (port.py --rom) takes from it too. A mod's profile switches each on once somebody has looked
# at its cells; an unknown mod has nobody who would notice what stayed the remaster's
FROM_ROM = {"port_exp_table": True, "event_fights": True, "sync_monster_copies": True, "monster_names": True, "character_names": True,
            "hit_flags": "mod", "defense_flags": "mod", "runic_flags": "mod", "split_flags": "mod"}


RENAMED = {"tool_rules": "drill_saps"}   # a setting of an older kit -> its name now


def check(profile):
    """Stop a port whose profile was written for an older kit: a setting nothing reads any more would be lost in silence."""
    for old, new in RENAMED.items():
        if hasattr(profile, old):
            raise ValueError(f"the profile sets {old}, which is {new} in this kit (tools/profiles.py)")
    learning = getattr(profile, "esper_learning", "snes")
    if learning not in ("snes", "sp"):
        raise ValueError(f'the profile\'s esper_learning is "{learning}": "snes" or "sp" (tools/profiles.py)')
    if getattr(profile, "snes_ai_rules", "vanilla") != "vanilla" and getattr(profile, "marked_boss_death", None) is None:
        raise ValueError("the profile sets snes_ai_rules: it must set marked_boss_death too (tools/profiles.py)")


class _Profiles(dict):
    """name -> profile. A mod's profile is its repository's profile_<name>.py (PROFILE), beside its tools: imported the
    first time it's asked for, so the kit itself knows no mod's settings."""

    def __missing__(self, name):
        import importlib
        try:
            module = importlib.import_module("profile_" + name.replace("-", "_"))
        except ImportError:
            raise KeyError(name) from None
        self[name] = module.PROFILE
        return self[name]


PROFILES = _Profiles()
