"""The rest of the NES sprites of Final Fantasy I for the Extra Options art pack: build(pack, reader),
called at the end of nes_art.ff1(pack), which has made the party and the monsters by then.

    python tools/nes_art.py 1 --out build/nes/art/ff1 --check build/nes/reference/ff1

Every picture comes from the ROM through tools/nes_ff1.py. What is added here:

Bestiary thumbnails. One for every monster picture the pack has, drawn as FF II's are (the same
226x226 frame): the NES picture on black, three times its size, in the middle.

Map characters. The remaster laid its towns and dungeons out anew, so nobody stands on his NES cell
and outlines tell nothing (one 16x16 figure is much like another). PEOPLE pairs each asset with an
NES object graphic by who stands where:
  * which remaster map is which NES map: the world map's entrances (reader.exits(WORLD) against the
    remaster world's GotoMap objects at NES cell - (7, 7)) name 21 of them; the others follow from
    the remaster's numbering (Map_2016x Lufenia, Map_3005x Mount Gulg, Map_3006x the Ice Cavern,
    Map_3010x the Mirage Tower, Map_3011x the Flying Fortress, Map_3012x the Chaos Shrine of the
    past) and are borne out by who lives there;
  * who stands on a map: the remaster's entities (entity_default.json and the ev_e_*.json event
    layers, asset_id -> the mapobject table) against reader.objects(map), by the entity's name
    and by how many there are. "5 = 5" in a row means the asset's entities and the graphic's
    objects number the same on that pair of maps.
The remaster has one asset for a figure the NES colours anew on every map, so an asset takes the
palette most of its NES objects have (on the maps its row lists); when two are as common, the one
nearest the remaster's own colours (FF II's rule, nes_art_ff2._nearest_palette).

Vehicles. The transportation table names them (VEHICLES).

LEFT_OUT lists what is not made and why; the remaster's own pictures stay for those. The
third-party pack in build/nes/reference/ff1 has only the party and the monsters, so nothing here
could be checked against it.
"""

from collections import Counter

import numpy as np
from PIL import Image

import nes_pr
from nes_art import ASSETS, FIELD, field_atlas, on_black
from nes_art_ff2 import PERSON as PERSON_FF2, _nearest_palette

GAME = 1

# A person's frames: the facing frames (nes_art.FIELD) and FF II's rule for poses the NES does not
# have (it shows the figure standing as it faces), with the two such poses only FF I has: Sarah
# with her lute and Bahamut spreading his wings. Down_00 (lying) is left to the remaster.
PERSON = {**PERSON_FF2, "Instrument_00": "down0", "Action_00": "down0", "Action_01": "down1"}

# The bats. The NES gives objects 3A-3E and 57 (every bat) the sideways pictures whichever way they
# go (0F/E576-E5F7: up and down branch to the layout at $E7BB) and flaps them by the frame counter
# (0F/E749); only those two pictures differ, the "down" pair is the spread wings twice.
FLIER = {"Default_00": "left0", "Default_01": "left1", "WalkB_00": "left0", "WalkB_01": "left1",
         "WalkL_00": "left0", "WalkL_01": "left1"}

# An unlabelled loop of a thing the NES draws as one picture (an orb's gleam): every frame is it.
STILL = None

# The brooms: two sweeping frames and one standing upright, which the NES never shows (a broom
# that stays in its place sweeps on, facing down).
BROOM = {"Default_00": "down0", "Default_01": "down1", "Default_02": "down0"}

# Remaster map asset -> (NES object graphic, the NES maps where its objects stand, frames, why).
PEOPLE = (
    ("n010_c00", 0x0F, (24,), PERSON, "the King of Cornelia: object 01 on Coneria Castle 2F; the remaster's king, Sarah "
     "and two soldiers stand about the throne as the NES king, princess and two guards do (Sarah one cell down-left of him in both)"),
    ("n011_c00", 0x00, (8,), PERSON, "the Queen: castle 1F has two royal women in both games; she is the one who stays put (object 29)"),
    ("n012_c00", 0x00, (24, 12), PERSON, "Princess Sarah: object 12 beside the king, object 03 beside Garland in the Temple of Fiends"),
    ("n013_c00", 0x00, (8,), PERSON, "Sarah's sister: the royal woman of castle 1F who walks about (object 2A)"),
    ("n015_c00", 0x05, (5, 6), PERSON, "witch: 1 = 1 in Gaia and in Onrac"),
    ("n016_c00", 0x05, (20,), PERSON, "Matoya: object 0A, the one person of her cave"),
    ("n017_c00", 0x13, (1,), PERSON, "Bikke: object 04 in Pravoka"),
    ("n018_c00", 0x1A, (9,), PERSON, "the Elf Prince: object 06 in the Elf Castle, the only one of his graphic"),
    ("n019_c00", 0x18, (9,), PERSON, "the elf in white beside the prince: object 05, one cell from him"),
    ("n020_c00", 0x18, (2,), PERSON, "elf in a blue robe: 2 = 2 in Elfland beside 6 = 6 of the other elf"),
    ("n021_c00", 0x19, (2, 9), PERSON, "elf: 6 = 6 in Elfland; 6 beside 5 (and one of graphic 18) in the castle"),
    ("n022_c00", 0x0C, (19,), PERSON, "Nerrick: object 08; every dwarf of the Dwarf Cave is the one graphic"),
    ("n023_c00", 0x0C, (19,), PERSON, "Smyth: object 09; as Nerrick"),
    ("n024_c00", 0x16, (16, 39, 6), PERSON, "dragon: 9 = 9 on Cardia, 2 = 2 before Bahamut, 1 = 1 in Onrac"),
    ("n025_c00", 0x0B, (4,), PERSON, "Lukahn: one of Crescent Lake's circle of sages, twelve of one graphic"),
    ("n026_c00", 0x08, (3,), PERSON, "Dr. Unne: object 0B in Melmond"),
    ("n027_c00", 0x0D, (46,), PERSON, "mermaid: 10 = 10 on the Sea Shrine's top floor"),
    ("n030_c00", 0x0B, (21,), PERSON, "Sarda: object 0D, alone in his cave"),
    ("n031_c00", 0x0E, (7,), PERSON, "Lufenian: 13 (15 with the event layers) beside 14 in Lefein, nobody else lives there"),
    ("n032_c00", 0x15, (18, 23, 40, 41, 49), PERSON, "robot: one each on the Mirage Tower's three floors, Sky Palace 3F and in the Waterfall, in both games"),
    ("n033_c00", 0x1C, (60,), PERSON, "the Titan: object 14 in his tunnel"),
    ("n034_c00", 0x0F, (10,), PERSON, "Astos as the king of the Northwest Castle: object 07, the king's graphic in green"),
    ("n036_c00", 0x11, (10, 12, 18, 22, 27, 28, 29, 30, 31, 32), FLIER, "bat: Northwest Castle 6 = 6, Temple of Fiends 5 = 5, "
     "Marsh Cave 4/14/15 beside 5/14/15, Earth Cave B2-B5 13/13/14/10 beside 13/13/15/10, Waterfall 9 beside 10"),
    ("n037_c00", 0x1D, (30,), PERSON, "the Vampire: object 0C on Earth Cave B3"),
    ("n038_c00", 0x12, (12, 59), PERSON, "Garland: object 02 in the Temple of Fiends, objects 18-1A in its last room 2000 years back"),
    ("n045_c00", 0x17, (39,), PERSON, "Bahamut: object 0E"),
    ("n101_c00", 0x07, (0, 8, 24, 6), PERSON, "soldier: Coneria 2 = 2, castle 1F 3 = 3, castle 2F 2 = 2, Onrac 1 = 1"),
    ("n102_c00", 0x0A, (0, 1, 3, 4, 5, 6), PERSON, "man: Coneria 1 = 1, Pravoka 4 = 4 (three come with Bikke's defeat in both), "
     "Melmond 8 = 8, Crescent Lake 1 = 1, Gaia 4 = 4, Onrac 2 = 2"),
    ("n103_c00", 0x01, (0, 1, 3, 4, 5, 6, 8), PERSON, "woman: Coneria 2 = 2, Pravoka 1 = 1, Melmond 2 = 2, Crescent Lake 1 = 1; "
     "Gaia 2 beside 1, Onrac 2 beside 3, castle 1F 1 beside 2"),
    ("n104_c00", 0x0B, (0, 1, 3, 4, 6, 8, 11), PERSON, "old man: Coneria 1 = 1, Pravoka 1 = 1, Melmond 2 = 2, Onrac 2 = 2, castle 1F 2 = 2, "
     "Castle of Ordeals 1 = 1; Crescent Lake's sages"),
    ("n105_c00", 0x02, (0,), PERSON, "old woman: 1 = 1 in Coneria"),
    ("n108_c00", 0x09, (1, 6), PERSON, "man with a mohawk: Pravoka 1 = 1, Onrac 2 = 2, nowhere else in either game"),
    ("n109_c00", 0x03, (0, 5, 6), PERSON, "dancer: 1 = 1 in Coneria, Gaia and Onrac"),
    ("n110_c00", 0x08, (8, 5, 6), PERSON, "scholar: castle 1F 1 = 1, Gaia 3 = 3, Onrac 1 = 1"),
    ("n111_c00", 0x13, (5, 6), PERSON, "pirate: 1 = 1 in Gaia and in Onrac (Bikke's graphic)"),
    ("n112_c00", 0x0C, (19, 3), PERSON, "dwarf: Dwarf Cave 10 beside 11 (and Nerrick and Smyth), Melmond 1 = 1"),
    ("n113_c00", 0x14, (5,), PERSON, "the fairy: object 13, who comes to Gaia's spring once freed, in both games"),
    ("b001_c00", 0x10, (20, 5), BROOM, "broom: Matoya's Cave 4 = 4, Gaia 1 = 1"),
    ("b003_c00", 0x04, (12,), STILL, "the black orb of the Temple of Fiends: object CA"),
    ("b003_c01", 0x04, (32,), STILL, "the Earth orb before Lich: object 1B, Earth Cave B5"),
    ("b003_c03", 0x04, (36,), STILL, "the Fire orb before Marilith: object 1C, Gurgu Volcano B5"),
    ("b003_c05", 0x04, (51,), STILL, "the Wind orb before Tiamat: object 1E, Sky Palace 5F"),
    ("b003_c07", 0x04, (42,), STILL, "the Water orb before the Kraken: object 1D, Sea Shrine B5"),
    ("b019_c00", 0x1B, (30, 54), STILL, "the stone plate: object 16 on Earth Cave B3, object 17 on the Temple of Fiends 3F of the past, "
     "the remaster's two places for it"),
)

# A vehicle's frames. On the NES the ship and the canoe step with the party's move counter, so
# they stand still on their first frame; the airship's propeller runs off the frame counter and
# never stops (0F/E281: LDA $F0, ASL for vehicle 8, else the move counters $35/$36; AND #$08).
VEHICLE = {**FIELD, "Idle_00": "down0", "Idle_01": "down0", "IdleB_00": "up0", "IdleB_01": "up0",
           "IdleL_00": "left0", "IdleL_01": "left0"}

# Remaster vehicle asset -> reader.vehicles() key, and why (transportation's asset_id is a
# field_character_asset row).
VEHICLES = (
    ("mo_ff1_v008_c00", "ship", "transportation 4 (type 2, ship) -> field_character_asset 15"),
    ("mo_ff1_v102_c00", "canoe", "transportation 2 (type 5, its name the key item Canoe) -> field_character_asset 14"),
    ("mo_ff1_v001_c00", "airship", "transportation 3 (type 3, airship) -> field_character_asset 13"),
)

# Left out, with the reason (nothing is drawn for these: the remaster's own stay).
LEFT_OUT = {
    "mo_ff1_n014_c00": "the Chancellor: the NES throne room has the king, the princess and two guards, all paired",
    "mo_ff1_n029_c00": "the mermaid's ghost in Onrac: no NES object established",
    "mo_ff1_n035_c00": "Astos unmasked: on the NES the king's figure goes straight to the battle",
    "mo_ff1_n037 Bat_nn, Transform_nn": "the Vampire's arrival as a bat: the NES has him standing there",
    "mo_ff1_n041_c00, n042_c00, n043_c00, n114_c0x": "priest, caravan, innkeeper, shopkeepers: the NES's shops and "
                                                      "clinics are menu screens, nobody stands on a map",
    "mo_ff1_n046..n050": "Lich, Marilith, Tiamat, Chaos, the Kraken on the map: the NES shows an orb (and Garland for "
                         "Chaos), its fiends are battle pictures four times this size",
    "mo_ff1_n051_c00": "a figure in a red hood no entity file places",
    "mo_ff1_n108_c01, n108_c02": "the mohawk in other colours: no entity file places them, so nothing says which NES palette",
    "Down_00": "a figure lying down: the NES has no such picture",
    "mo_ff1_b003_c02, c04, c06, c08": "the orbs lit: no entity file places them, and the NES orb goes with its fiend",
    "mo_ff1_b004..b016, b017, b018, b021, b022, b023, b037": "items, crystals, warp lights, sunbeams, the waterfall: no NES object",
    "mo_ff1_b030..b035": "the world map's castles: the tile option's",
    "mo_ff1_b036_c00": "the drawbridge north of Cornelia: a 32x43 gatehouse of two cells where the NES draws a one-cell "
                       "bridge sprite (reader.vehicles()['bridge']); not one picture for one",
    "mo_ff1_e*": "balloons, splashes, lights, the robot's sparks: no NES object",
    "mo_ff1_v005_c00": "the barrel submarine: a map tile on the NES",
    "mo_ff1_v001 Shadow_nn, AirToSea_nn, Sea*": "the airship's shadow in three sizes (the NES has one, blinking, 32 pixels "
                                                "below) and frames of an airship that settles on water, which FF I's never does",
}


# ---- the remaster's side ------------------------------------------------------------------------

def _frames(group):
    """{frame name: RGBA array} of a map asset's atlas."""
    import pr_atlas
    path = nes_pr.bundle(GAME, group)
    if path is None:
        return {}
    return {name: np.frombuffer(raw, np.uint8).reshape(h, w, 4)
            for name, (w, h, raw) in pr_atlas.frames(str(path)).items()}


# ---- thumbnails ---------------------------------------------------------------------------------

THUMBNAIL = 226      # the bestiary's picture: 226x226 at 100 pixels a unit, as FF II's


def thumbnails(pack, reader):
    """The bestiary's picture for every monster picture the pack has: the NES picture on black,
    enlarged three times (whole pixels), in the middle of the square; one too large for it
    (Chaos) is cut at the sides and the bottom, as nes_art_ff2.thumbnails does."""
    enemies = reader.enemies()
    for address, source in list(pack.sources.items()):
        if source["kind"] != "enemy":
            continue
        name = "MT" + address.rsplit("/", 1)[1][2:]                 # MN_FF1_001_C00 -> MT_FF1_001_C00
        thumb = f"{ASSETS}UI/Common/Library/Thumbnail/{name}/Thumbnail"
        if thumb in pack.sprites or nes_pr.bundle(GAME, name) is None:
            continue
        picture = on_black(enemies[source["nes"]].image)
        picture = Image.fromarray(np.repeat(np.repeat(picture, 3, axis=0), 3, axis=1), "RGBA")
        left = max(0, (picture.width - THUMBNAIL) // 2)
        picture = picture.crop((left, 0, min(picture.width, left + THUMBNAIL), min(picture.height, THUMBNAIL)))
        canvas = Image.new("RGBA", (THUMBNAIL, THUMBNAIL))
        canvas.alpha_composite(picture, ((THUMBNAIL - picture.width) // 2, (THUMBNAIL - picture.height) // 2))
        pack.sprite(thumb, f"t_{name}.png".lower(), canvas, (.5, .5),
                    {"kind": "enemy_thumbnail", "nes": source["nes"], "name": source["name"]})
        pack.sprites[thumb]["ppu"] = 100.0
        del pack.sprites[thumb]["preload"]       # a menu picture: swapped when the bestiary asks for it


# ---- map characters -----------------------------------------------------------------------------

def palette(reader, graphic, maps, sample):
    """The palette pair (top, bottom) an asset takes: the one most of the graphic's objects on
    `maps` have; among equals the nearest to the remaster's own picture."""
    seen = Counter(o.palette for m in maps for o in reader.objects(m) if o.graphic == graphic)
    if not seen:
        return None
    most = max(seen.values())
    choices = sorted(p for p, count in seen.items() if count == most)
    return choices[0] if len(choices) == 1 else _nearest_palette(sample, choices)[0]


def people(pack, reader):
    for short, graphic, maps, frames, why in PEOPLE:
        group = f"mo_ff1_{short}"
        theirs = _frames(group)
        colours = palette(reader, graphic, maps, theirs.get("Default_00")) if theirs else None
        if colours is None:
            print(f"{group}: not built (no bundle, or no object of graphic {graphic:02X} on maps {maps})")
            continue
        field_atlas(pack, group, reader.object_frames(graphic, colours),
                    {"kind": "npc", "nes": graphic, "palette": [list(colours[0]), list(colours[1])], "why": why},
                    {name: "down0" for name in theirs} if frames is STILL else frames)


def vehicles(pack, reader):
    pictures = reader.vehicles()
    for group, name, why in VEHICLES:
        field_atlas(pack, group, pictures[name], {"kind": "vehicle", "nes": name, "why": why}, VEHICLE)


# ---- the pack -----------------------------------------------------------------------------------

def build(pack, reader):
    before = Counter(source["kind"] for source in pack.sources.values())
    thumbnails(pack, reader)
    people(pack, reader)
    vehicles(pack, reader)
    kinds = Counter(source["kind"] for source in pack.sources.values()) - before
    print("ff1: added " + ", ".join(f"{count} {kind}" for kind, count in sorted(kinds.items()))
          + f"; left to the remaster: {len(LEFT_OUT)} kinds of asset (LEFT_OUT)")
    return reader
