"""FF V SNES dialogue -> the PR story keys that tell the same thing (FF V's front end of tools/snes_line_map.py), and
FF V's SNES text as PR message text.

    .venv/Scripts/python tools/ff5_line_map.py build        # data/ff5_line_map.json from RPGe + the PR's data
    .venv/Scripts/python tools/ff5_line_map.py check        # how much of each side is matched

    import ff5_line_map as LM
    LM.load()                       -> {SNES line id: [PR story keys]} (ids: the C8 / F0 / NPC-list word & 0x7FFF)
    LM.texts(data)                  -> {line id: PR message text} of a ROM (RPGe or a mod on it)
    snes_line_map.rows(mod, van, LM.load())   -> the event VM's dialogue rows

The SNES side: an event's lines in the order it shows them (C8 lines, F0 yes/no lines, the lines of the events it calls
with CD, in place), and each NPC's own lines (the A0 list). The base is RPGe's English, which isn't shipped: a line a
mod left as it was shows the PR's own translation through this map, and only the mod's own lines carry text.
"""
import os
import re
import sys
from functools import cached_property

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ff5_events as E  # noqa: E402
import ff5snes as F5  # noqa: E402
import snes_event_common as C  # noqa: E402
import snes_line_map as S  # noqa: E402

PR = os.path.dirname(HERE)
PATH = os.path.join(PR, "data", "ff5_line_map.json")
MSG = os.path.join(E.GAME_DIR, "message", "Assets", "GameAssets", "Serial", "Data", "Message")
LINE_MASK = 0x7FFF          # bit 15 of a line id puts the window at the bottom (GetDlgPtr)
HERO = "(BARTZ)"            # the PR's variable for the hero's name ({char} on the SNES)
SPEAKER = re.compile(r"(^|\{page\}|\{n\})\s*[A-Z][A-Za-z]+:\s+")


def _plain(text):
    """RPGe / mod markup with spaces made plain (0x96 is a space in text the mod assembled)."""
    return text.replace("\\x96", " ")


def words(text):
    t = SPEAKER.sub(r"\1 ", _plain(text)).replace("{char}", " bartz ")
    return S.words(t)


def pr_text(text):
    """SNES dialogue -> PR message text: pages <P>, a page's SNES rows joined by spaces (the PR's window wraps lines
    itself: its message files hold a sentence on one line, and the SNES's ~28-character rows read cut short in it),
    the SNES's indents and padding dropped, the hero's name the PR's variable."""
    t = _plain(text).replace("{char}", HERO)
    t = re.sub(r"\{wait\}|\\x[0-9A-Fa-f]{2}", "", t)
    t = t.replace("{gp}", "(NUM)").replace("{item}", "(ITEM_N)").replace("{spell}", "(ITEM_N)")
    t = t.replace("``", '"').replace("''", '"').replace("`", "'")      # the SNES font's quote marks
    pages = []
    for page in t.split("{page}"):
        rows = [re.sub(r" {2,}", " ", r).strip() for r in page.split("{n}")]
        rows = [r for r in rows if r]
        if rows:
            pages.append(" ".join(rows))
    return "<P>\\n".join(pages)


def texts(data, raw=False):
    """{line id: text} of a ROM (PR message text; raw: the SNES markup)."""
    g = F5.Game(data)
    return {i: (t if raw else pr_text(t)) for i, t in enumerate(g.texts("dlg_en"))}


def event_lines(rom, e, seen=None):
    """The line ids event e shows, in order (CD calls in place; A0's NPC-list lines need the talking NPC: left out)."""
    seen = set() if seen is None else seen
    if e in seen or not 0 < e < len(rom.events):
        return []
    seen.add(e)
    body = E._body_bytes(rom, rom.events[e])
    out = []
    for pos, op, n in E.walk(body, 0, rom.dl):
        if op in (0xC8, 0xF0) and n == 3:
            out.append((body[pos + 1] | body[pos + 2] << 8) & LINE_MASK)
        elif op == 0xCD and n == 3:
            out += event_lines(rom, body[pos + 1] | body[pos + 2] << 8, seen)
    return out


class Source(S.RomSource):
    """FF V's side of the shared line map."""
    events = E
    msg_dir = MSG
    game_dir = E.GAME_DIR
    tag = "ff5 line map"

    def texts(self):
        return texts(self.data, raw=True)

    def shown_texts(self):
        return texts(self.data)

    def lines_of(self, e, m):
        return event_lines(self.rom, e)

    def npc_script_lines(self, m, script):
        return [t & LINE_MASK for t in script[2]]

    @cached_property
    def npc_alignment(self):
        return C.read_alignment(os.path.join(PR, "data", "snes_tile_alignment_ff5.json"),
                                include_same_layout=True)

    def npc_place_keys(self, m):
        npc_type = C.NPC_TYPE
        out = {}
        for _pid, rname, dx, dy, _aligned in self.alignment().get(m, []):
            objs = [(x, y, p.get("message_key")) for _fn, t, x, y, p in E.room_objects(rname)
                    if t == npc_type and p.get("message_key")]
            for _slot, sc, x, y in self.rom.npcs().get(m, []):
                if sc >= len(self.scripts):
                    continue
                keys = sorted({k for ox, oy, k in objs if abs(ox - x - dx) + abs(oy - y - dy) <= 2})
                for t in self.scripts[sc][2]:
                    have = out.setdefault(t & LINE_MASK, [])
                    have += [k for k in keys if k not in have]
        return out

    def words(self, text):
        return words(text)


def build(van_path=None, verbose=True):
    return S.build_game(Source, van_path or F5.vanilla_rom_path(), verbose)


def load(path=PATH, min_score=S.PLACE_SCORE, max_keys=S.PLACE_MAX_KEYS):
    return S.load(path, min_score, max_keys)


def main(argv=None):
    return S.main(Source, PATH, F5.vanilla_rom_path, argv, __doc__)


if __name__ == "__main__":
    main()
