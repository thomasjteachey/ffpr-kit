"""FF IV SNES dialogue -> the PR story lines that tell the same thing (the FF IV counterpart of dialog_map), and the
placement of a mod's dialogue on them (the FF IV counterpart of rom_dialog.py).

    .venv/Scripts/python tools/ff4_line_map.py build        # data/ff4_line_map.json from the vanilla ROM + PR data
    .venv/Scripts/python tools/ff4_line_map.py check        # how much of each side is matched

    import ff4_line_map as LM
    m = LM.load()                       # {SNES dialogue id: [PR story keys]} (ids: ff4_events.dialog_id)
    LM.place(mod_rom, van_rom, m, owned)  -> {PR key: SNES text} for the mod's lines on vanilla scenes

How the map is built: a line's SNES map (the events its triggers and NPCs run, its NPCs' own texts) gives the PR rooms
it plays in (data/snes_tile_alignment_ff4.json); the PR keys those rooms' scripts show (their files' sValues) are the
candidates. Each PR key goes to the SNES line of the same rooms whose words it shares most (the US SNES and the PR
English are two translations of one script: names, places and many words agree). Lines that play in rooms with no
PR counterpart, or share too few words, stay unmapped.

Placement (the porter's dialogue step): a mod's line goes on the PR keys of its vanilla line when the scene still
plays through the PR's own scripts (its SNES map is not one the event VM owns: ff4_events.owned_maps) and the mod
changed the text. A line split over several PR keys is split by its pages (an even share of pages per key).
Nothing of the ROM is stored: the map holds ids and keys only.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ff4_events as E  # noqa: E402
import ff4snes as F4  # noqa: E402
import snes_line_map as S  # noqa: E402

PR = os.path.dirname(HERE)
PATH = os.path.join(PR, "data", "ff4_line_map.json")
MSG = os.path.join(E.GAME_DIR, "message", "Assets", "GameAssets", "Serial", "Data", "Message")
MIN_SCORE, PLACE_SCORE, PLACE_MAX_KEYS = S.MIN_SCORE, S.PLACE_SCORE, S.PLACE_MAX_KEYS


NAMES = ["cecil", "kain", "rydia", "tellah", "edward", "rosa", "yang", "palom", "porom", "cid", "edge", "fusoya", "golbez"]


def _names(text):
    """The SNES's name codes (\\char0N) as the names they print."""
    return re.sub(r"\\char([0-9a-fA-F]{2})",
                  lambda m: " " + (NAMES[int(m.group(1), 16)] if int(m.group(1), 16) < len(NAMES) else "") + " ", text)


def words(text):
    return S.words(text, _names)


score = S.score
align = S.align
pages = S.pages
place = S.place


def story_lines(lang="en"):
    return S.story_lines(MSG, lang)


def room_keys(name, story):
    return S.room_keys(E.room_dir, name, story)


def room_scripts(name, story):
    return S.room_scripts(E.room_dir, name, story)


def event_lines(rom, e, m):
    """The dialogue ids event e shows when it runs on SNES map m, in order (NPC-list lines left out: they need the
    talking NPC)."""
    out = []
    code = rom.code
    for pos, op, n in E.walk(code, rom.events[e], rom.dl):
        if n < 2:
            continue
        b = code[pos + 1]
        if op == 0xF0:
            out.append(b)
        elif op in (0xF1, 0xF8):
            out.append(256 + b)
        elif op == 0xF6:
            out.append(E.DLG_EVENT2 + b)
        elif op == 0xEF:
            out.append(E.DLG_MAP + (m << 8) + b)
    return out


class Source(S.RomSource):
    """FF IV's side of the shared line map."""
    events = E
    msg_dir = MSG
    game_dir = E.GAME_DIR

    def texts(self):
        return {E.dialog_id(k): v for k, v in self.rom.dialogue().items()}

    def lines_of(self, e, m):
        return event_lines(self.rom, e, m)

    def npc_script_lines(self, m, script):
        return [E.DLG_MAP + (m << 8) + t for t in script[1]]

    def words(self, text):
        return words(text)


def build(van_path=None, verbose=True):
    return S.build_game(Source, van_path or F4.vanilla_rom_path(), verbose)


def load(path=PATH, min_score=PLACE_SCORE, max_keys=PLACE_MAX_KEYS):
    """{SNES dialogue id: [PR keys]}: the pairs sure enough to place a mod's text on."""
    return S.load(path, min_score, max_keys)


def owned_lines(mod_rom, owned):
    """The dialogue ids the VM-owned SNES maps show (their scenes run on the VM under the port's own keys)."""
    return Source(rom=mod_rom).owned_lines(owned)


def main(argv=None):
    return S.main(Source, PATH, F4.vanilla_rom_path, argv, __doc__)


if __name__ == "__main__":
    main()
