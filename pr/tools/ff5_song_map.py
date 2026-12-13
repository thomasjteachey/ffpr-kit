"""FF V SNES songs and sounds -> the PR's bgm and SE ids (FF V's front end of tools/snes_song_map.py).

    .venv/Scripts/python tools/ff5_song_map.py build        # data/ff5_song_map.json from RPGe + the PR's data

    import ff5_song_map as SM
    songs, sounds = SM.load()          # {SNES song: PR bgm}, {SNES sound: PR SE}

The SNES side: each map's song (byte 25 of its 26-byte map properties, MapProp), and each event's B4 / D4 songs and B5
sounds in order (the events it calls with CD in place). Scenes are paired through data/ff5_line_map.json, and each
trigger or NPC with the PR object at its place.
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ff5_events as E  # noqa: E402
import ff5_line_map as LM  # noqa: E402
import ff5snes as F5  # noqa: E402
import snes_line_map as S  # noqa: E402
import snes_song_map as SM  # noqa: E402

PR = os.path.dirname(HERE)
PATH = os.path.join(PR, "data", "ff5_song_map.json")
MASTER = os.path.join(E.GAME_DIR, "master", "Assets", "GameAssets", "Serial", "Data", "Master")
PROP_SIZE, PROP_SONG = 26, 25
SONG_MASK = 0x7F        # as the host reads B4's operand
SONG_NAMES = os.path.join(PR, "build", "ff5-disasm", "include", "sound", "song_script.inc")


def map_songs(data):
    """{SNES map: song} from the map properties."""
    g = F5.Game(data)
    return {m: r[PROP_SONG] for m, r in enumerate(g.records("map_prop", PROP_SIZE))}


def event_audio(rom, e, seen=None, out=None):
    """{"songs", "sounds"} event e plays, in order (CD calls in place)."""
    seen = set() if seen is None else seen
    out = {"songs": [], "sounds": []} if out is None else out
    if e in seen or not 0 < e < len(rom.events):
        return out
    seen.add(e)
    body = E._body_bytes(rom, rom.events[e])
    for pos, op, n in E.walk(body, 0, rom.dl):
        if op in (0xB4, 0xD4) and n >= 2 and body[pos + 1] & SONG_MASK:
            out["songs"].append(body[pos + 1] & SONG_MASK)
        elif op == 0xB5 and n == 2:
            out["sounds"].append(body[pos + 1])
        elif op == 0xCD and n == 3:
            event_audio(rom, body[pos + 1] | body[pos + 2] << 8, seen, out)
    return out


class Source(LM.Source):
    """FF V's line map source with its audio."""

    def map_songs(self):
        return map_songs(self.data)

    def event_audio(self, e):
        return event_audio(self.rom, e)

    def cases(self):
        return self.rom.cond_lists()


def build(van_path=None, verbose=True):
    with open(van_path or F5.vanilla_rom_path(), "rb") as f:
        data = f.read()
    return SM.build_game(Source(data), MASTER, LM.PATH, SONG_NAMES, "ff5", "ff5 song map", verbose)


def load(path=PATH):
    return SM.load(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["build"])
    ap.parse_args(argv)
    S.write(build(), PATH)
    print("[ff5 song map] wrote", os.path.relpath(PATH, PR))


if __name__ == "__main__":
    main()
