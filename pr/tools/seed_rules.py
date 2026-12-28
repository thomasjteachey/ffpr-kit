"""What a randomized seed asks of the porter beyond its ROM's tables: settings by what they do. The seed's own tool reads
its flags and hands them over (profile.seed = SeedRules(...)); the porter knows no flag and no randomizer.

A seed changes some rules in code the porter doesn't read (Scan costs nothing, dances never stumble), and its own plugin
does others in the game (its rewards, its Veldt). A mod that isn't a seed leaves every one off."""
import dataclasses
import os
from typing import Callable, Optional


@dataclasses.dataclass
class SeedRules:
    # --- how the seed reaches the game
    live: bool = False                   # the running game takes the seed in: no new files (Magicite serves only those
                                         # that were there when it started)
    gift: Optional[Callable] = None      # (content id, amount) -> script ops: the seed's plugin gives a scripted chest's
                                         # item (content 1: gil) and shows its line. None: the game's own ops do
    own_veldt: bool = False              # the seed's plugin decides the Veldt: the port leaves the PR's table
    # --- characters
    start_level: bool = False            # everyone starts at the level the ROM's level init writes (C0/9FC6), no spread
    first_level: int = 0                 # everyone starts at this level: the seed's plugin gives each his own when he joins
                                         # (the engine's calls raise a level and never lower it)
    random_magic: bool = False           # natural magic is random: a level 1 spell needs its row too (the PR gives
                                         # Terra's up front)
    skills_follow_commands: bool = False    # Bushido and Blitz are learned by whoever has the command, not by Cyan and Sabin
    everyone_learns: tuple = ()          # ... and by everyone, for these vanilla learners' jobs (3 Bushido, 6 Blitz)
    sprites: dict = dataclasses.field(default_factory=dict)     # {PR character: the PR character whose field and battle
                                                                # art it shows}
    portraits: dict = dataclasses.field(default_factory=dict)   # the same for portraits
    original_names: Optional[Callable] = None    # ({PR character: original name}) -> the characters whose job title in the
                                                 # menus becomes that name
    # --- battle and shops
    event_formations: bool = False       # story fights changed in place: their PR parties take the new monsters
    sell_divisor: int = 2                # an item sells for its price / this (0: nothing)
    bushido_charge_divisor: int = 1      # Bushido's charge times / this
    control_always_hits: bool = False    # Control never misses a target it can control
    level_lores: bool = False            # the level lores' levels are the ROM's (Lv. 5 Doom ...)
    free_scan: bool = False              # Scan costs no MP
    dances_never_stumble: bool = False
    spell_tiers: Optional[dict] = None   # monsters' spells scale with the party: {"tiers": {category: [[spell, ...], ...]},
                                         # "factor", "random"} (ai_compile.scaled_tiers)


_ported = SeedRules()


def use(rules):
    """port.py: the rules of the seed being ported (None: not a seed), for the tools it calls"""
    global _ported
    _ported = rules or SeedRules()


def now():
    """the rules of the seed being ported, or ported last"""
    return _ported


def live():
    """a seed the game takes in while it runs (PR_SEED_LIVE=1 says so too, for a seed tool that sets nothing else)"""
    return _ported.live or os.environ.get("PR_SEED_LIVE") == "1"
