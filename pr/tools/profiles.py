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
    fixed_spell_heals = {}  # SNES effect id -> HP per point of spell power, for spells with the healing flag
    monster_names = False  # True: the mod's monster names onto the PR's (tools/port_names.py; with
                           # rename_all every monster's, else only those the mod renamed)
    character_names = False  # True: the mod's names for the 14 characters onto MSG_CHAR_NAME_01..14, for those
                             # it renamed (tools/port_names.port_character_names; Beyond Chaos's c, makeover)
    stat_cap = None  # e.g. 255: raise the PR's 128 caps on Vigor/Stamina/Speed/Magic/magic power
                     # (game_constant_int.csv). Caps are raised anyway where a monster needs it.

    @property
    def out(self):
        return os.path.join(P.ROOT, "mods", self.mod_name)

    def descriptions(self):
        """{"items": [...], "spells": [...], ...} in the mod's ROM, or None to keep the PR's text."""
        import snes_descriptions
        try:
            secs = snes_descriptions.sections(self.rom, only=("items", "spells", "lores"))
        except Exception:
            return None
        return secs

    def vanilla_descriptions(self):
        import snes_descriptions
        return snes_descriptions.sections(P.VANILLA_ROM,
                                 only=("items", "spells", "lores"))

    def esper_descriptions(self):
        return None

    def esper_spell_rates(self, raw):
        """Yield (spell slot, PR learn rate) pairs from one Esper record."""
        for rate, spell in zip(raw[0:10:2], raw[1:10:2]):
            if rate and spell != 0xff:
                yield spell, rate

    def extra_data(self, rom):
        """Mod-specific data exported for a plugin (mod_data.json etc.), or None."""
        return None

    def extra_messages(self, rom):
        """Extra text keys the mod's plugin uses ({key: text}), or None."""
        return None

    def story_lines(self, messages):
        """Additional story messages supplied by a mod, if any."""
        return {}

    def boss_event_port(self, out_dir, tables, log, rom_data):
        """Additional scripted boss events supplied by a mod, if any."""
        return {}


class BeyondChaos(Profile):
    name = "beyond-chaos"
    mod_name = "BeyondChaos"

    @property
    def rom(self):
        import glob
        seeds = sorted(glob.glob(os.path.join(PROJECT, "build", "beyond-chaos", "*.sfc")))
        return seeds[-1] if seeds else None


class WorldsCollide(Profile):
    name = "worlds-collide"
    mod_name = "WorldsCollide"
    rage_second_attack = True   # WC's Rage menu (menus/rage.py): each rage's second attack in its description

    @property
    def rom(self):
        import glob
        seeds = sorted(glob.glob(os.path.join(PROJECT, "build", "worlds-collide", "*.sfc")))
        return seeds[-1] if seeds else None


class _Profiles(dict):
    """Load a mod repository's profile_<name>.py on demand."""

    def __missing__(self, name):
        import importlib
        try:
            module = importlib.import_module("profile_" + name.replace("-", "_"))
        except ImportError:
            raise KeyError(name) from None
        self[name] = module.PROFILE
        return self[name]


PROFILES = _Profiles({p.name: p for p in (BeyondChaos(), WorldsCollide())})
