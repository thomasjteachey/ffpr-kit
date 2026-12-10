"""The NES sprites of Final Fantasy III for the Extra Options art pack: build(pack), called by
tools/nes_art.py (python tools/nes_art.py 3 --out build/nes/art/ff3 [--check build/nes/reference/ff3]).

Every picture comes from the NES ROM on this machine through tools/nes_ff3.py; which picture goes with
which Pixel Remaster asset comes from the remaster's master tables and the tables below. How each table
was established is written above it. The third-party pack in build/nes/reference/ff3 was used only as
an oracle while writing the tables (outlines, never pixels) and is not read here.

What is made:
  party in battle   BC_FF3_P001..P021 (the 21 jobs), BC_FF3_P022_C00..C03 (the four Onion Knights) and
                    their _M (mini) and _T (toad) forms
  party on the map  MO_FF3_P001..P021_C00, MO_FF3_P022_C00..C03
  monsters          every monster row's asset, its drop shadow blanked, and its bestiary thumbnail
  people            the MO_FF3_N* atlases in PEOPLE
  vehicles          the MO_FF3_V* atlases in VEHICLES
A frame the NES has no picture for is left out, so the remaster's own stays.

Left out (not established; see PEOPLE's note for the people):
  MO_FF3_B*   objects and buildings. The world maps' castles and towns are the tile option's. The crystals
              (B002, B004) stand where the NES has object graphic $3F, but theirs are 16x32 frames of six
              and the NES object is 16x16: no one-to-one picture.
  MO_FF3_E*   the speech balloon (E001) and two event pictures (E102, E103): no NES object found for them.
  MO_FF3_V005 sixteen frames of a ship turning into a small boat: the NES has no such set.
  Toad's Ex_00 / Ex_01 battle frames; the map characters' Down_00; vehicles' shadows and the
  Nautilus's Dive frames.
"""

from PIL import Image

import nes_art
import nes_ff3
import nes_pr
from nes_art import ASSETS, FIELD, on_black, place

# The remaster's job names are numbered in its own menu order (job.csv mes_id_name MSG_JOB_NAME_nn):
# 1 Onion Knight, 2 Warrior, 3 Monk, 4 White Mage, 5 Black Mage, 6 Red Mage, 7 Ranger, 8 Knight, 9 Thief,
# 10 Scholar, 11 Geomancer, 12 Dragoon, 13 Viking, 14 Dark Knight, 15 Evoker, 16 Bard, 17 Black Belt,
# 18 Devout, 19 Magus, 20 Summoner, 21 Sage, 22 Ninja. The NES numbers its jobs 0 Onion Kid ... 12 Viking,
# 13 Master (Black Belt), 14 M.Knight (Dark Knight), 15 Conjurer (Evoker), 16 Bard, 17 Warlock (Magus),
# 18 Shaman (Devout), 19 Summoner, 20 Sage, 21 Ninja. So: name number -> NES job.
# Checked: character_asset.csv gives each job's battle group and map group, and the reference pack's
# outlines pick the same NES job for all 22 battle groups and for 24 of the 25 map groups (it has the
# Viking in MO_FF3_P002, the Thief's by the master table: followed the master table).
NES_JOB = {**{number: number - 1 for number in range(1, 14)},
           14: 14, 15: 15, 16: 16, 17: 13, 18: 18, 19: 17, 20: 19, 21: 20, 22: 21}

# Pixel Remaster battle frame -> NES pose (nes_ff3.party_battle's names).
# Default, Damage, Dying, Down, Win and the four attack frames are the poses the reference pack uses for
# nearly every job (outline 0.86-0.95; two or three jobs differ in one frame each): the right hand's
# swing is the raised arm then the step, the left hand's is the other two swing pictures. Its Ready and
# SkillReady frames differ from job to job and match no NES pose well (0.75-0.9), so those are chosen
# by what the frame is for, the same for every job: Ready is the step forward, chanting alternates the
# raised arms with standing (as FF I's pack does), and the spell goes off with arms raised.
POSES = {"Default_00": "stand", "Ready_00": "step", "SkillReady_00": "cast", "SkillReady_01": "stand",
         "SkillActivate_00": "cast", "RightAttack_00": "cheer", "RightAttack_01": "step",
         "LeftAttack_00": "attack1", "LeftAttack_01": "attack0", "Damage_00": "hit", "Dying_00": "crouch",
         "Down_00": "dead", "Win_00": "cast"}
# Mini and toad have seven 8x8 pictures and no swing pictures: an attack is "alt" then the step, as in
# the reference pack's toad (its mini is too small to tell). Ex_00 / Ex_01 (toad only) are left out.
SMALL_POSES = {**POSES, "RightAttack_00": "alt", "RightAttack_01": "step", "LeftAttack_00": "alt",
               "LeftAttack_01": "step"}

# Monster row (monster.csv id, which is also the number in its name id MSG_MON_NAME_n) -> NES monster
# number, as runs (first row, first NES number, how many). The remaster keeps the NES order in blocks
# and moves the blocks about; rows 226 up are second copies of earlier monsters.
# Established for all 225 names from three things that agree: (1) outline: the NES monster's picture is
# among the best outline matches of the row's asset in the reference pack for 225 of 225 (the pool is
# the 1-4 NES monsters that share that picture); (2) within a pool, the name (Goblin / Knocker / RedCap
# ...) and the order: inside a run the NES numbers go up one by one with the rows; (3) hit points from
# the ROM (30/8000, 16 bytes a monster: level, hit points ...) equal the row's for 46 and are close for
# most others (the remaster rebalanced them).
# One NES monster stands for two rows: $72 Nepto, the Nepto Dragon (row 198) that the NES also sends as
# a sea encounter where the remaster has its own Sea Dragon (row 112, same place in the order).
# NES monsters with no row: $63 Captain, $66 Phoenix, $8D Hobgoblin, $BE Spriggan, $BF Terror D. (no NES
# formation uses them either).
MONSTER_RUNS = (
    (1, 0x00, 23), (24, 0x18, 75), (99, 0x64, 2), (101, 0x67, 14), (115, 0x82, 6), (121, 0x7D, 5),
    (126, 0x75, 8), (134, 0x88, 5), (139, 0x9F, 9), (148, 0x8E, 14), (162, 0x9D, 2), (164, 0xA8, 2),
    (166, 0x17, 1),     # Unei's Clone
    (167, 0xAA, 3), (170, 0xAF, 5), (175, 0xB5, 2),
    (177, 0xAD, 1),     # Doga's Clone
    (178, 0xB7, 7),
    (185, 0xC8, 1), (186, 0xAE, 1), (187, 0xDF, 1),     # Yellow, Green and Red Dragon
    (188, 0xC0, 8), (196, 0xCC, 2),
    (198, 0x72, 1),     # Nepto Dragon
    (199, 0xCE, 8), (207, 0xCA, 2),
    (209, 0xD6, 1),     # Bahamut the boss (level 50 in both games)
    (210, 0xD7, 3), (213, 0xDA, 1),
    (214, 0xB4, 1),     # Amon
    (215, 0xDB, 2), (217, 0xDE, 1), (218, 0xDD, 1), (219, 0xE0, 1),
    (220, 0x9C, 1),     # Xande's Clone
    (221, 0xE1, 4),
    (225, 0xE5, 1),     # Cloud of Darkness, the first meeting: the green one the NES is known for
    (226, 0xE6, 1),     # Cloud of Darkness, the last battle (same asset as 225, which comes first)
    (227, 0xC9, 1),     # Bahamut at the nest (60000 hit points in both games; same picture as $D6)
)
# Rows 228-238 repeat an earlier monster under its own name id (Silenus ... Shinobi): they take that
# monster's NES number.

# The bestiary's thumbnail: a 226x226 picture, 100 pixels per unit, the monster in the middle three
# times its size (PrKit MonsterThumb's convention); a monster too large for that at twice or once.
THUMBNAIL = 226

# Map people: asset -> (NES object graphic, (top, bottom) palette or None = the pair the NES most often
# shows the graphic with). Established per asset, the comment says how:
#   "same place xN"       the remaster's map entities with this asset (entity_default.json, through the
#                         mapobject table) stand in N places on the cell where the NES map (the tile
#                         alignment in data/snes_tile_alignment_ff3.json) has an object with this graphic
#   "reference outline"   the best-matching NES graphic for the reference pack's atlas of this asset
#                         (mean outline score over its frames; "pixel-exact" = identical outlines)
#   "palette there xN"    the palette pair those NES objects have, the most frequent one
# Colour variants (_C0n) whose graphic is known but which stand nowhere by default are left out, since
# nothing says which NES palette they are; so are assets where the two sources disagree or score low.
# NES graphic $0E standing where seven different assets stand is taken as a stray and not counted.
PEOPLE = {
    "mo_ff3_n001_c00": (0x18, None),  # reference: 6 of 6 frames pixel-exact; no place: the graphic's usual palette (6 of 14 uses)
    "mo_ff3_n002_c00": (0x19, None),  # reference: 6 of 6 frames pixel-exact; no place: the graphic's usual palette (14 of 15 uses)
    "mo_ff3_n003_c00": (0x1A, None),  # reference: 5 of 6 frames pixel-exact; no place: the graphic's usual palette (5 of 10 uses)
    "mo_ff3_n004_c00": (0x1B, None),  # reference: 6 of 8 frames pixel-exact; no place: the graphic's usual palette (2 of 3 uses)
    "mo_ff3_n005_c00": (0x1C, (0x79, 0x79)),  # same place x1, reference outline 1.00; palette there x1
    "mo_ff3_n006_c00": (0x1D, None),  # reference: 4 of 7 frames pixel-exact; no place: the graphic's usual palette (7 of 14 uses)
    "mo_ff3_n008_c00": (0x2C, (0x78, 0x7D)),  # same place x1, reference outline 1.00; palette there x1
    "mo_ff3_n008_c01": (0x2C, (0x78, 0x81)),  # same place x1, reference outline 1.00; palette there x1
    "mo_ff3_n008_c02": (0x2C, (0x78, 0x7E)),  # same place x4 of 5; palette there x4
    "mo_ff3_n008_c03": (0x2C, (0x84, 0x79)),  # same place x3, reference outline 1.00; palette there x2
    "mo_ff3_n010_c00": (0x35, (0x8A, 0x79)),  # same place x1, reference outline 0.90; palette there x1
    "mo_ff3_n023_c00": (0x32, (0x81, 0x8D)),  # same place x12, reference outline 1.00; palette there x10
    "mo_ff3_n027_c00": (0x45, (0x8E, 0x8E)),  # same place x5, reference outline 1.00; palette there x5
    "mo_ff3_n029_c00": (0x0A, (0x8A, 0x8A)),  # same place x2, reference outline 0.95; palette there x2
    "mo_ff3_n101_c00": (0x2E, (0x8A, 0x8A)),  # same place x1, reference outline 0.89; palette there x1
    "mo_ff3_n101_c01": (0x2E, (0x8A, 0x8A)),  # same place x4, reference outline 0.88; palette there x3
    "mo_ff3_n101_c03": (0x2E, (0x79, 0x79)),  # same place x8, reference outline 0.91; palette there x4
    "mo_ff3_n102_c00": (0x1F, (0x84, 0x79)),  # same place x2, reference outline 1.00; palette there x1
    "mo_ff3_n102_c02": (0x1F, (0x81, 0x7D)),  # same place x3, reference outline 1.00; palette there x3
    "mo_ff3_n102_c03": (0x1F, (0x7D, 0x82)),  # same place x1, reference outline 1.00; palette there x1
    "mo_ff3_n103_c00": (0x20, (0x7D, 0x81)),  # same place x2, reference outline 0.99; palette there x1
    "mo_ff3_n103_c01": (0x20, (0x81, 0x8A)),  # same place x2, reference outline 0.87; palette there x1
    "mo_ff3_n103_c02": (0x20, (0x7E, 0x78)),  # reference: 6 of 6 frames pixel-exact; palette there x1
    "mo_ff3_n103_c03": (0x20, (0x78, 0x7D)),  # same place x2, reference outline 1.00; palette there x1
    "mo_ff3_n104_c00": (0x22, (0xA4, 0x81)),  # same place x3, reference outline 0.94; palette there x2
    "mo_ff3_n104_c01": (0x22, (0x8A, 0x81)),  # same place x4, reference outline 0.91; palette there x2
    "mo_ff3_n104_c03": (0x22, (0x7D, 0x81)),  # same place x1, reference outline 0.94; palette there x1
    "mo_ff3_n105_c00": (0x23, (0x81, 0x8A)),  # same place x1, reference outline 0.93; palette there x1
    "mo_ff3_n108_c02": (0x27, (0x81, 0x7D)),  # same place x1, reference outline 0.95; palette there x1
    "mo_ff3_n109_c00": (0x21, (0x81, 0x7D)),  # same place x1, reference outline 0.85; palette there x1
    "mo_ff3_n109_c01": (0x21, (0x81, 0x7D)),  # same place x1, reference outline 0.88; palette there x1
    "mo_ff3_n111_c00": (0x31, (0x7B, 0x81)),  # same place x1, reference outline 0.89; palette there x1
    "mo_ff3_n112_c00": (0x33, (0x8B, 0x85)),  # same place x1, reference outline 0.89; palette there x1
    "mo_ff3_n112_c01": (0x33, (0x85, 0x8B)),  # same place x5, reference outline 0.86; palette there x4
    "mo_ff3_n114_c01": (0x26, (0x81, 0x7B)),  # same place x3, reference outline 1.00; palette there x2
    "mo_ff3_n114_c02": (0x26, (0x81, 0x7B)),  # same place x2, reference outline 1.00; palette there x2
    "mo_ff3_n114_c03": (0x26, (0x81, 0x7B)),  # same place x6, reference outline 1.00; palette there x5
    "mo_ff3_n116_c00": (0x28, (0x78, 0x78)),  # same place x27 of 27; palette there x27
    "mo_ff3_n118_c00": (0x04, (0x78, 0x9E)),  # same place x3, reference outline 1.00; palette there x3
    "mo_ff3_n118_c01": (0x04, (0x80, 0x7D)),  # same place x2, reference outline 1.00; palette there x1
    "mo_ff3_n118_c02": (0x04, (0x80, 0x7D)),  # same place x2, reference outline 1.00; palette there x2
    "mo_ff3_n118_c03": (0x04, (0x80, 0x7D)),  # same place x6, reference outline 1.00; palette there x4
    "mo_ff3_n119_c00": (0x2A, (0x7A, 0x7A)),  # same place x3, reference outline 0.95; palette there x3
    "mo_ff3_n120_c00": (0x16, (0x7F, 0x7F)),  # same place x2 of 2; palette there x2
    "mo_ff3_n121_c00": (0x29, (0x82, 0x82)),  # same place x5, reference outline 1.00; palette there x5
    "mo_ff3_n122_c00": (0x17, (0x7C, 0x80)),  # same place x4 of 6; palette there x2
    "mo_ff3_n123_c00": (0x05, None),  # reference: 6 of 6 frames pixel-exact; no place: the graphic's usual palette (2 of 3 uses)
    "mo_ff3_n124_c00": (0x10, (0x79, 0x7F)),  # same place x2 of 2; palette there x2
    "mo_ff3_n124_c01": (0x10, (0x81, 0x8A)),  # same place x6 of 6; palette there x6
}

# Vehicles: asset -> nes_ff3.vehicles() name.
#   V102 canoe        the reference pack's atlas is pixel-exact the NES canoe; it is also the map
#                     character asset of "character 100" (field_character_asset.csv), the party afloat
#   V002 Cid's airship (the one with wreckage frames): the reference pack's atlas is pixel-exact the
#                     pictures at 0B/8F80, which nes_ff3 calls "nautilus"
#   V006 Nautilus     (the one with Dive frames): the remaster's own outlines match the pictures at
#                     0B/8E00 best by far (0.75, next 0.66), which nes_ff3 calls "cid_airship"
#                     -> nes_ff3's two names are the wrong way round; the keys below are its names
#   V007 Invincible   the only large one (outline 0.70, next 0.29)
#   V003 ship         the remaster's own outlines match the NES ship best (0.79, next 0.67)
#   V004 Enterprise in the air: the airship left over, and it starts on the surface world (Map_10040)
VEHICLES = {"mo_ff3_v102_c00": "canoe", "mo_ff3_v002_c00": "nautilus", "mo_ff3_v006_c00": "cid_airship",
            "mo_ff3_v007_c00": "invincible", "mo_ff3_v003_c00": "ship", "mo_ff3_v004_c00": "enterprise"}
# The NES stands still on a walking frame, so a vehicle's idle frames are its first frame of that facing.
VEHICLE_FRAMES = {**FIELD, "Idle_00": "down0", "Idle_01": "down0", "IdleB_00": "up0", "IdleB_01": "up0",
                  "IdleL_00": "left0", "IdleL_01": "left0"}


def corrected_reader():
    """nes_ff3.Game reading a copy of the ROM in memory with two tables changed, so that its monsters'
    colours come out as the console shows them. Both were found by comparing colour layouts with the
    reference pack and reading the game's code (2F/A6FB, 2F/A78D, 2F/A86C); drop this when nes_ff3.enemy
    is corrected.

    1. 2E/8F00, the bit by monster that nes_ff3 takes as "swap this monster's two palettes" (set for
       monsters $80 up): with the swap, 70 of the 90 monsters from $80 up get their two palettes the
       wrong way round (Cloud of Darkness orange, not green); without it all agree. Cleared.
    2. 2E/8F20, palette bits of the smallest monsters (4x4 characters): the game draws them in a slot
       of 4x6 and reads six bits, top row first, so the monster's four blocks are bits 5-2 of the byte
       and not bits 7-4 (the Red Marshmallow came out half green). Each byte moved up two bits.
    """
    prg = bytearray(nes_ff3.load_prg(3))
    at = nes_ff3._at(0x2E, 0x8F00)
    prg[at:at + 0x20] = bytes(0x20)
    at = nes_ff3._at(0x2E, 0x8F20)
    prg[at:at + 0x10] = bytes(value << 2 & 0xFF for value in prg[at:at + 0x10])
    return nes_ff3.Game(bytes(prg))


def battle(pack, group, pictures, poses, source):
    """A battle group's frames from a set of NES poses (nes_art.battle_party with the pictures given)."""
    import snes_art
    path = nes_pr.bundle(pack.game, group)
    if path is None:
        return
    for name, (width, height, pivot) in sorted(snes_art._sprite_rects(str(path)).items()):
        pose = poses.get(name)
        if pose is None or pose not in pictures:
            continue
        image, pivot = place(on_black(pictures[pose]), width, height, pivot)
        pack.sprite(f"{ASSETS}Chara/Battle/{group.upper()}/{name}", f"b_{group}_{name}.png".lower(), image, pivot,
                    {**source, "pose": pose})


def party(pack, reader):
    """Battle and map groups by job and character, from character_asset.csv and job.csv."""
    jobs = {row["id"]: NES_JOB[int(row["mes_id_name"].rsplit("_", 1)[1])] for row in nes_pr.master(3, "job")}
    fields = {row["id"]: row["asset_name"] for row in nes_pr.master(3, "field_character_asset")}
    done = set()
    for row in nes_pr.master(3, "character_asset"):
        job, slot = jobs[row["job_id"]], int(row["character_id"]) - 1
        group, field = row["asset_name"], fields.get(row["field_character_asset_id"])
        if group not in done:
            done.add(group)
            battle(pack, group, reader.party_battle(job, slot), POSES, {"kind": "party_battle", "nes": job, "slot": slot})
            # the small forms exist once for each character (beside the Onion Knight's group) and take
            # the character's colours on the NES whatever the job
            for suffix, small in (("_m", nes_ff3.MINI), ("_t", nes_ff3.TOAD)):
                battle(pack, group + suffix, reader.party_battle(small, slot), SMALL_POSES,
                       {"kind": "party_battle_small", "nes": small, "slot": slot})
        if field and field not in done:
            done.add(field)
            nes_art.field_atlas(pack, field, reader.player_frames(job, slot), {"kind": "party_field", "nes": job, "slot": slot})


def monster_numbers():
    """{monster row id: NES monster number}."""
    by_name = {first + n: nes + n for first, nes, count in MONSTER_RUNS for n in range(count)}
    out = {}
    for row in nes_pr.master(3, "monster"):
        number = by_name.get(int(row["id"]))
        if number is None:      # a second copy: the monster whose name it has
            number = by_name.get(int(row["mes_id_name"].rsplit("_", 1)[1]))
        if number is not None:
            out[row["id"]] = number
    return out


def thumbnails(pack):
    """A bestiary thumbnail for every monster picture made."""
    for address, entry in list(pack.sprites.items()):
        source = pack.sources[address]
        if source["kind"] != "enemy":
            continue
        name = address.rsplit("/", 1)[1]                      # MN_FF3_001_C00
        picture = Image.open(pack.out / entry["png"]).convert("RGBA")
        box = picture.getbbox()
        if box is None:
            continue
        picture = picture.crop(box)
        scale = max(1, min(3, THUMBNAIL // max(picture.size)))
        picture = picture.resize((picture.width * scale, picture.height * scale), Image.NEAREST)
        canvas = Image.new("RGBA", (THUMBNAIL, THUMBNAIL))
        canvas.alpha_composite(picture, ((THUMBNAIL - picture.width) // 2, (THUMBNAIL - picture.height) // 2))
        thumb = f"{ASSETS}UI/Common/Library/Thumbnail/MT{name[2:]}/Thumbnail"
        pack.sprite(thumb, f"t_{name.lower()}.png", canvas, [0.5, 0.5],
                    {"kind": "enemy_thumbnail", "nes": source["nes"], "scale": scale})
        pack.sprites[thumb]["ppu"] = 100
        del pack.sprites[thumb]["preload"]                    # one is on screen at a time


def people(pack, reader):
    for asset, (graphic, palette) in PEOPLE.items():
        nes_art.field_atlas(pack, asset, reader.object_frames(graphic, palette),
                            {"kind": "npc", "nes": graphic, "palette": list(palette) if palette else None})


def vehicles(pack, reader):
    pictures = reader.vehicles()
    for asset, name in VEHICLES.items():
        nes_art.field_atlas(pack, asset, pictures[name], {"kind": "vehicle", "nes": name}, VEHICLE_FRAMES)


def build(pack):
    reader = nes_ff3.Game()
    party(pack, reader)
    numbers = monster_numbers()
    nes_art.monsters(pack, corrected_reader(), lambda row: numbers.get(row["id"]))
    thumbnails(pack)
    people(pack, reader)
    vehicles(pack, reader)
    return reader
