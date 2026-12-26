"""FF V for the column audit: a ROM's monster records by the PR row each stands for (columns.Rows of the `monster` table).

A monster's record here: its stats, its picture, its four items, each a word, in the order of WORDS, so that a finding's
"word 6" is WORDS[3] (field_name)."""
import re

from . import columns

STATS = ("attack", "attack_mult", "creature_type", "defense", "element_absorb", "element_immune", "element_weak", "evade",
         "exp", "gil", "hp", "level", "magic", "mdefense", "mevade", "mp", "speed", "status1", "status2", "status3",
         "status4", "status_immune1", "status_immune2", "status_immune3")
WORDS = STATS + ("picture",)
# a column of the battle's cursor, which a pattern in 30 of 364 rows ties to anything
SKIP = ("cursor_x_position", "cursor_y_position", "battle_effect_asset_id")


def monsters(game, ids):
    """{PR row: bytes} of a ROM's monsters (an ff5snes.Game, its id map)."""
    out = {}
    for m in game.monsters():
        if ids.monster(m.id) is not None:
            words = [m.props[k] & 0xFFFF for k in STATS] + [int.from_bytes(m.gfx[:2], "little")]
            out.setdefault(ids.monster(m.id), b"".join(w.to_bytes(2, "little") for w in words))
    return out


def field_name(finding):
    """The record's name for the field a finding is about: "hp" for "word 20", "status3 bit 3" for "byte 38 bit 3"."""
    m = re.match(r"(?:byte|word) (\d+)(.*)", finding["detail"]["field"])
    return WORDS[int(m.group(1)) // 2] + m.group(2) if m else finding["detail"]["field"]


def audit(vanilla, mod, ids):
    """The column audit of a port's monsters. vanilla: the game's ROM (ff5snes.Game); mod: port -> its seed's."""
    def rows(port):
        return [columns.Rows("monster", monsters(vanilla, ids), monsters(mod(port), ids), skip=SKIP)]
    return columns.audit(rows)
