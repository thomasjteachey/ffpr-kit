"""Per-mod settings for the shared SNES -> Pixel Remaster porter (tools/port.py).

Everything in the porter works by diffing a modded FF6 ROM (US v1.0 layout)
against vanilla. A profile only says where the ROM is, where the Magicite mod
goes, and how to read the mod's own text and extras.
"""
import os

import prdata as P

PROJECT = os.path.normpath(os.path.join(P.ROOT, ".."))


class Profile:
    name = "generic"
    mod_name = "Generic"
    rom = None
    rage_odds = (50, 50)  # vanilla: each Rage attack half the time
    rename_all = False    # True: use the mod's names everywhere; False: only names/text the mod changed
    spell_bank_only = False  # True: espers teach nothing in battle (learn rate 0); spells come from
                             # the plugin's SP bank instead (a mod's c2.asm "Remove learning spells")
    fixed_spell_heals = {}  # SNES effect id -> HP per point of spell power, for spells with the healing flag
    # the porter takes the ROM's battle bits the templates used to decide: spells' MP, effect programs, fractions,
    # Reflect and menu (port_spells); monsters' human, can't-run and can't-sketch bits, sketch pairs, the specials the PR
    # lacks and their unblockable bit (port, port_encounters, port_skills, port_specials). On for a mod whose bytes mean
    # vanilla's (BNW, checked cell by cell); off keeps the templates' (T-Edition's didn't: its Level ? Death lost LEVEL5,
    # Siren took Mind Blast's program, ability 218 filled its sketches; WC and BC seeds weren't checked)
    rom_battle_bits = False
    # or {"specials"}: the monsters' special-attack bytes alone, for a mod that re-rolls them within vanilla's meanings
    # a mod's "Scan Status" patch (BNW): Scan ignores can't-scan and hides HP for byte 18 bit 6 (port.scan_status)
    scan_status = False
    esper_learning = "snes"  # "snes": an esper's 5 (rate, spell) pairs, the PR's learn rate = the SNES
                             # rate (Ramuh Bolt x10 = 10); "bnw": a mod's 3 (SP cost, spell) pairs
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
    dialog_reviewed = {}  # tools/dialog_lint.py findings on the mod's dialogue looked at and kept ({PR key: why});
                          # an open error (a page count that can soft-lock a scene) stops the port
    file_tag = None       # the tag in the mod's own generated file names (sc_ai_<tag>_NNN, <tag>_chests.json ...;
                          # prdata.file_tag): set it to what the mod's released folders use. None: PRKIT_FILE_TAG,
                          # else "bnw"

    @property
    def out(self):
        return os.path.join(P.ROOT, "mods", self.mod_name)

    def descriptions(self):
        """{"items": [...], "spells": [...], ...} in the mod's ROM, or None to keep the PR's text."""
        import bnw_text
        try:
            secs = bnw_text.sections(self.rom, only=("items", "spells", "lores"), counts={"lores": 24})
        except Exception:
            return None
        return secs

    def vanilla_descriptions(self):
        import bnw_text
        return bnw_text.sections(P.VANILLA_ROM,
                                 only=("items", "spells", "lores"), counts={"lores": 24})

    def esper_descriptions(self):
        return None

    def extra_data(self, rom):
        """Mod-specific data exported for a plugin (bnw_data.json etc.), or None."""
        return None

    def extra_messages(self, rom):
        """Extra text keys the mod's plugin uses ({key: text}), or None."""
        return None


class BeyondChaos(Profile):
    name = "beyond-chaos"
    mod_name = "BeyondChaos"
    rom_dialogue = False

    @property
    def rom(self):
        import glob
        seeds = sorted(glob.glob(os.path.join(PROJECT, "build", "beyond-chaos", "*.sfc")))
        return seeds[-1] if seeds else None


class WorldsCollide(Profile):
    name = "worlds-collide"
    mod_name = "WorldsCollide"
    rom_dialogue = False
    rage_second_attack = True   # a mod's own Rage menu: each rage's second attack in its description

    @property
    def rom(self):
        import glob
        seeds = sorted(glob.glob(os.path.join(PROJECT, "build", "worlds-collide", "*.sfc")))
        return seeds[-1] if seeds else None


class _Profiles(dict):
    """name -> profile. A mod repository's own profile (profile_<name>.py beside its tools, e.g.
    A mod's profile_bnw.py) is imported the first time it's asked for, so the kit
    itself knows no mod's settings."""

    def __missing__(self, name):
        import importlib
        try:
            module = importlib.import_module("profile_" + name.replace("-", "_"))
        except ImportError:
            raise KeyError(name) from None
        self[name] = module.PROFILE
        return self[name]


PROFILES = _Profiles({p.name: p for p in (BeyondChaos(), WorldsCollide())})
