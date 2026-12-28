"""FF IV SNES songs and sounds -> the PR's bgm and SE ids (FF IV's front end of tools/snes_song_map.py).

    .venv/Scripts/python tools/ff4_song_map.py build    # data/ff4_song_map.json from the vanilla ROM + the PR's data

    import ff4_song_map as SM
    songs, sounds = SM.load()          # {SNES song: PR bgm}, {SNES sound: PR SE}

The SNES side: each map's song (byte 7 of its map properties), and each event's EA / FA songs and FB sounds in order.
Scenes are paired through data/ff4_line_map.json, and each trigger or NPC with the PR object at its place.

SONGS and SOUNDS below are the checked ids. A song's PR track is the one the PR's own script plays at the same place of
the same scene, and the maps agree. A sound's is what the remaster plays at the same moment of the same scene; where no
scene decides, what it plays for the same spell (the SNES's table of spell sounds, 0F:A350, against the ability's
effect), or for the same thing outside events (the ROM's own code: a chest, a door, a battle's start).
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ff4_events as E  # noqa: E402
import ff4_line_map as LM  # noqa: E402
import ff4snes as F4  # noqa: E402
import snes_line_map as S  # noqa: E402
import snes_song_map as SM  # noqa: E402

PR = os.path.dirname(HERE)
PATH = os.path.join(PR, "data", "ff4_song_map.json")
MASTER = os.path.join(E.GAME_DIR, "master", "Assets", "GameAssets", "Serial", "Data", "Master")
SILENCE = 0             # the PR id of a song that is none (the host stops the music)

SONGS = {               # SNES song: PR bgm id
    0x00: SILENCE,
    0x01: 4,            # Prologue
    0x02: 25,           # A Long Way to Go
    0x03: 49,           # a short jingle no scene of the remaster's plays (by its length, among the unlisted ones)
    0x04: 10, 0x05: 30, 0x06: 33, 0x07: 42,             # Chocobo, Samba de Chocobo, Land of Dwarves, The Final Battle
    0x08: 8, 0x09: 5, 0x0A: 14, 0x0B: 27,               # Fanfare, Town Theme, Rydia, The Dreadful Fight
    0x0C: 18, 0x0D: 6, 0x0E: 38, 0x0F: 16,              # Mt. Ordeals, Main Theme, The Lunar Whale, Sorrow and Loss
    0x10: 47,           # a night at the inn
    0x11: 22, 0x12: 17, 0x13: 3, 0x14: 2,               # Golbez, Edward's Harp, Theme of Love, Kingdom of Baron
    0x15: 69,           # The Prelude
    0x16: 32, 0x17: 31, 0x18: 28, 0x19: 36,             # Somewhere in the World, Babil, The Airship, Zot
    0x1A: 12, 0x1B: 41, 0x1C: 37, 0x1D: 13,             # Battle 2, The Giant, Land of Summons, Bomb Ring
    0x1E: 40, 0x1F: 53, 0x20: 34, 0x21: 26,             # The Lunarians, a sting, King Giott, Palom and Porom
    0x22: 35, 0x23: 20, 0x24: 23, 0x25: 11,             # The Calcabrena, Run!, Hey Cid, Into the Darkness
    0x26: 52,           # the dancers' song
    0x27: 7, 0x28: 15,  # Battle 1, Damcyan
    0x29: 48,           # an item received
    0x2A: 46,           # Anna
    0x2B: 51,           # the crystal rooms
    0x2C: 1, 0x2D: 21, 0x2E: 19,                        # The Red Wings, Suspicion, Fabul
    0x2F: 50,           # the whale rises
    0x30: 9, 0x31: 39, 0x32: 29, 0x33: 24,              # Fat Chocobo, Another Moon, Troia, Mysidia
    0x34: 54,           # the moon's core
    0x35: 43, 0x36: 44, 0x37: 45,                       # the epilogues
    0x38: SILENCE, 0x39: SILENCE, 0x3A: SILENCE, 0x3B: SILENCE, 0x3C: SILENCE, 0x3D: SILENCE,   # empty in the ROM
    0x3F: SILENCE, 0x42: SILENCE, 0x43: SILENCE, 0x44: SILENCE,         # AMBIENCE
    0x45: SILENCE,
}

# A song that is the sound of a place: silence for the music, and the PR's sound for its ambient channel. The remaster
# plays these sounds at the same places: the ship that sails, the collapsing tower, the waterfall.
AMBIENCE = {0x3F: 135, 0x42: 125, 0x43: 125, 0x44: 117}

SOUNDS = {              # SNES sound: PR SE id. "scene": the PR's script at the same place; "spell": the spell's effect;
                        # "code": what the ROM's own code plays it for; "ear": nobody heard it yet, the nearest by use
    0x00: 112,          # scene: four blows of the airship's repair
    0x01: 101,          # scene: Zeromus appears
    0x02: 359,          # spell: Titan
    0x03: 361,          # spell: Sylph
    0x05: 102,          # scene: the Giant blows up
    0x06: 123,          # scene: Yang throws the others out
    0x08: 123,          # scene: a slap
    0x09: 202,          # scene and spell: black magic gathers
    0x0C: 233,          # scene: Exit
    0x0D: 104,          # scene and spell: fire
    0x0E: 223,          # scene and spell: Golbez's lightning
    0x0F: 148,          # scene: turned to stone
    0x10: 37,           # scene and code: an enemy dies
    0x11: 560,          # spell: Ice-1
    0x12: 113,          # scene: Rubicant leaves
    0x14: 262,          # scene: shrunk
    0x15: 229,          # spell: Hold
    0x17: 348,          # scene: white magic gathers
    0x19: 146,          # scene: Palom's ice
    0x1A: 203,          # scene and spell: Cure
    0x1B: 108,          # ear: the bridge of Babil breaks
    0x20: 142,          # scene: the antlion comes
    0x21: 17,           # code: the party runs from a battle
    0x22: 206,          # scene: HP restored
    0x23: 109,          # code: a shell hits
    0x24: 110,          # scene: a crystal's sparkle
    0x25: 145,          # scene: Edward falls
    0x26: 420,          # spell: Asura
    0x2A: 103,          # scene: a blow
    0x2C: 136,          # ear: something lands
    0x2D: 438,          # spell: Beam
    0x2F: 38,           # scene: the ship sails
    0x30: 909,          # code: a chest or a lock opens
    0x31: 10,           # scene: a door
    0x32: 913,          # scene: an airship's propeller
    0x37: 910,          # scene and code: an item received
    0x38: 918,          # scene: a fall
    0x39: 102,          # scene: the airship's repair
    0x3A: 350,          # code: the harp
    0x3B: 236,          # spell: Stone
    0x3C: 140,          # scene: the alarm
    0x3D: 144,          # scene and code: a jump
    0x3E: 223,          # spell: Lit-3
    0x3F: 13,           # code: a battle starts
    0x42: 113,          # scene: the light changes
    0x44: 115,          # scene: into the water
    0x45: 11,           # scene and code: a door
    0x46: 116,          # scene: the clock
    0x47: 117,          # scene: the whirlpool
    0x49: 118,          # scene: Hummingway
    0x4A: 470,          # ear: a sword that holds a demon
    0x4B: 120,          # scene: the bomb ring
    0x51: 122,          # scene: the fire on Mt. Ordeals
    0x54: 125,          # scene: the tower shakes
    0x55: 138,          # scene
    0x56: 109,          # scene
    0x57: 131,          # scene: the blade over Rosa
    0x58: 934,          # code: the menu's cure
    0x5C: 128,          # scene: the Devil's Road opens
    0x5D: 350,          # ear: Edward's harp
    0x5E: 139,          # scene: the walls close in
    0x60: 153,          # scene: through the Devil's Road
    0x62: 941,          # ear: the hovercraft
    0x63: 373,          # spell: Glare
    0x64: 131,          # scene: the antlion's jaws
    0x6A: 289,          # spell: Meteo
    0x6B: 183,          # scene: Warp
    0x6F: 234,          # spell: Quake
    0x75: 113,          # ear: a boss shows itself
    0x76: 132,          # scene: the frying pan
    0x7A: 912,          # code: poison on the way
    0x7B: 5,            # code: a floor that hurts
    0x7C: 521,          # code: a thrown weapon
    0x7D: 133,          # scene: a drop of water
    0x7E: 134,          # scene: a flash
    0x7F: 149,          # scene: the desert light
}


def map_songs(rom):
    """{SNES map: song} from the map properties."""
    return {m: p[7] for m, p in enumerate(rom.map_props())}


def event_audio(rom, e):
    """{"songs", "sounds"} event e plays, in order."""
    out = {"songs": [], "sounds": []}
    for pos, op, _n in E.walk(rom.code, rom.events[e], rom.dl):
        if op in (0xEA, 0xFA):
            out["songs"].append(rom.code[pos + 1])
        elif op == 0xFB:
            out["sounds"].append(rom.code[pos + 1])
    return out


class Source(LM.Source):
    """FF IV's line map source with its audio."""

    def map_songs(self):
        return map_songs(self.rom)

    def event_audio(self, e):
        return event_audio(self.rom, e)

    def cases(self):
        return self.rom.triggers_scripts()


def build(van_path=None, verbose=True):
    with open(van_path or F4.vanilla_rom_path(), "rb") as f:
        data = f.read()
    return SM.build_game(Source(data), MASTER, LM.PATH, {"songs": SONGS, "sounds": SOUNDS}, "ff4 song map", verbose)


def load(path=PATH):
    return SM.load(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["build"])
    ap.parse_args(argv)
    S.write(build(), PATH)
    print("[ff4 song map] wrote", os.path.relpath(PATH, PR))


if __name__ == "__main__":
    main()
