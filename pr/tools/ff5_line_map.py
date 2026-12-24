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
import snes_line_map_ja as JA  # noqa: E402

PR = os.path.dirname(HERE)
PATH = os.path.join(PR, "data", "ff5_line_map.json")
MSG = os.path.join(E.GAME_DIR, "message", "Assets", "GameAssets", "Serial", "Data", "Message")
LINE_MASK = 0x7FFF          # bit 15 of a line id puts the window at the bottom (GetDlgPtr)
HERO = "(BARTZ)"            # the PR's variable for the hero's name ({char} on the SNES)
SPEAKER = re.compile(r"(^|\{page\}|\{n\})\s*[A-Z][A-Za-z]+:\s+")


def _plain(text):
    """RPGe / mod markup with spaces made plain (0x96 is a space in text the mod assembled)."""
    return text.replace("\\x96", " ")


# The Japanese ROM's dialogue: 2,160 lines, numbered as RPGe's (a translation keeps the events, so the ids), by
# 2-byte pointers at C8/2220 into bank CA. 00 ends a line, 01 breaks a row, 1E and 1F take one more byte (kanji), 17 is
# a wait and its length; 0F waits for a key, 10 to 12 write a number, an item and a spell, FF is a space.
JA_POINTERS, JA_BANK, JA_COUNT = 0x082220, 0x0A0000, 2160


def ja_rom_path():
    for p in (os.environ.get("FF5_JP_ROM"), os.path.join(os.path.dirname(F5.vanilla_rom_path()), "Final Fantasy V (Japan).sfc")):
        if p and os.path.exists(p):
            return p
    return None


def ja_codes(rom):
    """{line id: [glyph code]} of the Japanese ROM, for tools/snes_line_map_ja.py."""
    rom = rom[0x200:] if len(rom) % 0x8000 == 0x200 else rom
    out = {}
    for i in range(JA_COUNT):
        at = JA_BANK + int.from_bytes(rom[JA_POINTERS + 2 * i:JA_POINTERS + 2 * i + 2], "little")
        line = []
        while rom[at]:
            n = 2 if rom[at] in (0x17, 0x1E, 0x1F) else 1
            if rom[at] == 1:
                line.append(JA.NEWLINE)
            elif rom[at] not in (0x0F, 0x10, 0x11, 0x12, 0x17, 0xFF):
                line.append(rom[at:at + n].hex())
            at += n
        out[i] = line
    return out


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


OVERRUN = 0x400             # how far a line is read past the next one's start


def _lines(data):
    """([each line in SNES markup], {ids another line ran over}) of a ROM's dialogue as the game shows it: from a
    line's pointer to its terminator, past the next line's start when a mod wrote more than the old line had room for."""
    rl = F5.Game(data).rl
    rom = data[0x200:] if len(data) % 0x8000 == 0x200 else data
    stem = rl._name("dlg_en", rl.text)
    codec, spans, top = rl.codec(stem), rl.spans(rom, stem), rl.span(stem)[1]
    out, over = [], set()
    for i, (s, e) in enumerate(spans):
        if s is None:
            out.append("")
            continue
        raw = bytes(rom[s:e])
        if raw and 0 not in raw:
            more = bytes(rom[e:min(top, e + OVERRUN)])
            end = e + max(more.find(0), 0)
            raw += more
            over |= {j for j, (a, _b) in enumerate(spans) if a is not None and s < a <= end}
        out.append(codec.decode(raw))
    return out, over


def text_at(data, addr):
    """The message (PR text) a mod's own code shows from an address of its own, outside the dialogue's table."""
    rl = F5.Game(data).rl
    rom = data[0x200:] if len(data) % 0x8000 == 0x200 else data
    at = addr & 0x3FFFFF
    raw = bytes(rom[at:at + OVERRUN])
    return pr_text(rl.codec(rl._name("dlg_en", rl.text)).decode(raw[:raw.find(0) + 1]))


def texts(data, raw=False):
    """{line id: text} of a ROM (PR message text; raw: the SNES markup)."""
    return {i: (t if raw else pr_text(t)) for i, t in enumerate(_lines(data)[0])}


def mod_texts(data, van_texts):
    """texts() of a mod, with the vanilla text (van_texts) for the lines that aren't its own: those it only reworded
    (snes_line_map.reworded), and those another of its lines ran over (they'd show that line's tail)."""
    lines, over = _lines(data)
    out = {}
    for i, t in enumerate(lines):
        t, van = pr_text(t), van_texts.get(i)
        out[i] = van if van is not None and (i in over or S.reworded(t, van)) else t
    return out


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
    hero = HERO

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

    choices = os.path.join(PR, "data", "ff5_line_choices.json")
    ja_fixed = {"02": JA.HERO, **{f"{0x53 + n:02x}": str(n) for n in range(10)}}

    def ja_codes(self):
        path = ja_rom_path()
        if not path:
            print("[ff5 line map] no Japanese ROM (FF5_JP_ROM): the lines are matched by their English alone")
            return None
        with open(path, "rb") as f:
            return ja_codes(f.read())


def build(van_path=None, verbose=True):
    return S.build_game(Source, van_path or F5.vanilla_rom_path(), verbose)


def load(path=PATH, min_score=S.PLACE_SCORE, max_keys=S.PLACE_MAX_KEYS):
    return S.load(path, min_score, max_keys)


def load_also(path=PATH):
    return S.load_also(path)


def load_own(path=PATH):
    return S.load_own(path)


def wording(rom_path=None):
    """RPGe's wording as hashes (snes_wording.py): what no port may ship."""
    import snes_wording as W
    with open(rom_path or F5.vanilla_rom_path(), "rb") as f:
        return W.build(texts(f.read()).values())


def copied(data):
    """[(line id, share)] of a ROM image's lines that are RPGe's wording (a ROM-free base file must hold none)"""
    import snes_wording as W
    return W.copied({i: t for i, t in texts(data).items() if t}, W.load(W.path(F5.GAME)))


def main(argv=None):
    import snes_wording as W
    argv = sys.argv[1:] if argv is None else argv
    S.main(Source, PATH, F5.vanilla_rom_path, argv, __doc__)
    if argv and argv[0] == "build":
        W.write(wording(), W.path(F5.GAME))


if __name__ == "__main__":
    main()
