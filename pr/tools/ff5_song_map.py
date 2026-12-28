"""FF V SNES songs and sounds -> the PR's bgm and SE ids (FF V's front end of tools/snes_song_map.py).

    .venv/Scripts/python tools/ff5_song_map.py build [--assets TABLE]    # data/ff5_song_map.json from RPGe + the PR's
                                                                         # data (TABLE: a mod's asset table, snes_rip)

    import ff5_song_map as SM
    songs, sounds = SM.load()          # {SNES song: PR bgm}, {SNES sound: PR SE}

The SNES side: each map's song (byte 25 of its 26-byte map properties, MapProp), and each event's B4 / D4 songs, B5 / D5
sounds and D0 driver sounds in order (the events it calls with CD in place). Scenes are paired through
data/ff5_line_map.json, and each trigger or NPC with the PR object at its place.

SONGS and SOUNDS below are the checked ids. The soundtrack is the same one: a song's PR track is the one of its name in
the PR's music player, and the scenes agree. A sound's is the one the remaster's own script plays at the same place of
the same scene (between the same lines and songs); where no scene decides, the one closest in the recorded sound
(spectrogram of the SNES sound in the emulator against the PR's).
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
DRIVER_SOUND = 0x100    # "D0 nn xx" with nn below 80 plays the driver's own sound nn: SNES sound 100 + nn here
SILENCE = 0             # the PR id of a song that is none (the host stops the music)

SONGS = {               # SNES song: PR bgm id
    0x00: 56,           # Main Theme of Final Fantasy V
    0x01: 18,           # Battle 2
    0x02: 1,            # Opening Theme
    0x03: 44, 0x04: 9, 0x05: 10, 0x06: 5, 0x07: 39,     # Boko, Pirates Ahoy, Town Theme, Dungeon, Moogles
    0x08: 69, 0x09: 51, 0x0A: 8,                        # The Prelude, The Final Battle, Requiem
    0x0B: 26,           # Reminiscence (scene)
    0x0C: 13, 0x0D: 4, 0x0E: 7, 0x0F: 14,               # Cursed Lands, Reina, Victory Fanfare, Deception
    0x10: 24,           # Sorrows of Parting (scenes)
    0x11: SILENCE,      # the emulator records nothing at all
    0x12: 35, 0x13: 31, # Exdeath's Castle, Home Sweet Home
    0x14: 43,           # Tycoon Waltz
    0x15: 12, 0x16: 36, 0x17: 17, 0x18: 21,             # Sealed Away, Dawn Warriors, Close Call, Fire Ship
    0x19: 42,           # Legend of the Deep Forest (the Great Forest's maps)
    0x1A: 30, 0x1B: 32, 0x1C: 47,                       # Mambo de Chocobo, Music Box, Slumber of Ancient Earth
    0x1D: 19,           # Spreading Grand Wings
    0x1E: 41, 0x1F: 48, 0x20: 49, 0x21: 15,             # Deep Blue Sea, Prelude to the Void, Search of Light, Harvest
    0x22: 37,           # Battle at the Big Bridge
    0x23: 2,            # Four Hearts
    0x24: 46,           # Sealed Book
    0x25: 29, 0x26: 3, 0x27: 38, 0x28: 33,              # What?, Hurry! Hurry!, Unknown Lands, The Airship
    0x29: 57, 0x2A: 58, # the two short fanfares, which the music player doesn't list
    0x2B: 6, 0x2C: 16, 0x2D: 34, 0x2E: 40,              # Battle 1, North Mountain, Exdeath, Castle of Dawn
    0x2F: 59,           # the dancers' song (unlisted)
    0x30: 28,           # The Day Will Come (scenes)
    0x31: 22,           # Run! (23, "23b", is a second version no script plays)
    0x32: 25, 0x33: 20, 0x34: 11,                       # Library of Ancients, Royal Palace, Good Night
    **{0x35 + i: 60 + i for i in range(8)},             # the eight piano lessons (unlisted; one scene plays them in order)
    0x3D: 27,           # Musica Machina
    0x3F: 45,           # A New World (the third world's: C0/45E4)
    0x40: 50, 0x41: 52, 0x42: 53, 0x43: 54, 0x44: 55,   # Decisive Battle, Silent Beyond, Dear Friends, FF, Ending Theme
    0x45: SILENCE, 0x46: SILENCE,      # AMBIENCE
}
# no PR bgm: 3E (the falling meteorite's roar; the remaster's scenes play no song in its place)

# A song that is the sound of a place: silence for the music, and the PR's sound for its ambient channel. 45 is a night's
# birds and insects: the PR stops the music in the same room (Map_30211) and its scene there plays this one.
# 46 is the shore before bit 7F. The second world's load script plays the surf on the ambient channel.
AMBIENCE = {0x45: 916, 0x46: 110}

SOUNDS = {              # SNES sound: PR SE id. "scene": the PR's script at the same place; "ear": the recordings alone
    1: 475,             # scene
    2: 120,             # scene: a crystal's sparkle
    6: 9,               # scene: the pub's door
    7: 148, 8: 142,     # scene
    10: 108,            # scene: the six thuds of the frog scene
    11: 152, 12: 214,   # scene (12: 14 scenes)
    14: 217,            # scene: thunder
    21: 151, 24: 180,   # scene
    45: 143,            # scene
    54: 140,            # scene: Twintania's end
    58: 12,             # scene: a switch
    59: 133,            # scene
    60: 163,            # scene: the canal's gate
    64: 227,            # scene: Teleport
    69: 554,            # scene: Odin's time is up
    66: 113, 67: 11,    # scene
    74: 183,            # scene and ear
    81: 117,            # scene
    86: 217,            # scene and ear: thunder
    88: 115, 89: 158,   # scene
    92: 293,            # scene: a castle blows up
    93: 915, 94: 155,   # scene: the wind drake's cries
    95: 131,            # scene
    96: 118, 98: 119,   # scene: Syldra
    102: 10,            # scene and ear: a door
    104: 910,           # scene: an item received
    105: 148,           # scene
    106: 909,           # scene and ear
    111: 153,           # ear: no scene of the remaster's plays it
    122: 151,           # scene
    126: 11,            # scene
    127: 136,           # ear, and the same room's scripts
    128: 168,           # ear
    129: 121,           # scene and ear
    131: 114,           # scene
    132: 133, 133: 134, # scene and ear: rumbling, a fall
    136: 11,            # scene
    139: 130,           # ear
    142: 9, 143: 125,   # scene and ear
    147: 126,           # scene
    150: 131, 174: 153, # scene
    DRIVER_SOUND + 0x1A: 157,       # scene: the string of explosions
}


def map_songs(data):
    """{SNES map: song} from the map properties."""
    g = F5.Game(data)
    return {m: r[PROP_SONG] for m, r in enumerate(g.records("map_prop", PROP_SIZE))}


# C0/45CC: LDA #bit, JSR (test it), CMP #0, BEQ, LDA #5, CLC, ADC the world, TAX, LDA C0/45E4,x: a song per world, five
# without the event bit and five with it
WORLD_RULE, WORLD_SONGS, WORLD_KINDS = 0x45CC, 0x45E4, 5


def world_songs(data, worlds=3):
    """{world map: [event bit, the song without it, the song with it]}: the songs of the world maps (not those of the
    vehicles, nor of the sea's floor); {} for a ROM with other code there."""
    at = data[WORLD_RULE:WORLD_RULE + 20]
    if at[:1] != b"\xa9" or at[2:3] != b"\x20" or at[16:] != b"\xbf" + (0xC00000 + WORLD_SONGS).to_bytes(3, "little"):
        return {}
    return {w: [at[1], data[WORLD_SONGS + w] & SONG_MASK, data[WORLD_SONGS + WORLD_KINDS + w] & SONG_MASK] for w in range(worlds)}


def event_audio(rom, e, seen=None, out=None):
    """{"songs", "sounds"} event e plays, in order (CD calls in place)."""
    seen = set() if seen is None else seen
    out = {"songs": [], "sounds": []} if out is None else out
    if e in seen or not 0 < e < len(rom.events):
        return out
    seen.add(e)
    body = E._body_bytes(rom, rom.events[e])
    for pos, op, n in E.walk(body, 0, rom.dl):
        if op in (0xB4, 0xD4) and n >= 2:
            out["songs"].append(body[pos + 1] & SONG_MASK)
        elif op in (0xB5, 0xD5) and n >= 2:
            out["sounds"].append(body[pos + 1])
        elif op == 0xD0 and body[pos + 1] < 0x80:
            out["sounds"].append(DRIVER_SOUND + body[pos + 1])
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
    return SM.build_game(Source(data), MASTER, LM.PATH, {"songs": SONGS, "sounds": SOUNDS}, "ff5 song map", verbose)


def load(path=PATH):
    return SM.load(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["build"])
    ap.add_argument("--assets", help="read FF V's tables from this asset table instead of the disassembly's")
    a = ap.parse_args(argv)
    if a.assets:
        import snes_rip
        snes_rip.set_assets("ff5", a.assets)
    S.write(build(), PATH)
    print("[ff5 song map] wrote", os.path.relpath(PATH, PR))


if __name__ == "__main__":
    main()
