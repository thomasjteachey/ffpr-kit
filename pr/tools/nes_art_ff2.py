"""The NES sprites of Final Fantasy II for the Extra Options art pack (tools/nes_art.py imports this
module and calls build(pack)):

    python tools/nes_art.py 2 --out build/nes/art/ff2 --check build/nes/reference/ff2

Every picture comes from the ROM through tools/nes_ff2.py. What goes where:

Party. The remaster's characters 1-9 are the NES's nine in the same order by name (character_status
-> MSG_CHAR_NAME_nn -> Firion ... Leon); their assets come from character_asset and
field_character_asset, which is where Gordon (character 6) gets P007 and Leila (7) P006. P010 is Scott,
who never fights: no battle pictures. The poses follow the NES battle code (0B/A43A draw character):
see BATTLE. A shrunk character or a toad is one 8x8 figure per pose, picked by the table at 0B/A3B6
(SMALL); a dead one is drawn with his own dead picture whatever his status (0B/9C04).

Faces. The menu draws a character's own face unless he is dead (the cross) or a toad (0E/8852): a
shrunk character keeps his face.

Monsters. Monster n is NES enemy n - 1: the 128 names run in the same order, 120 of the 128 HP values
are equal (the other 8 are bosses the remaster made stronger) and the NES's picture families (set and
slot) split the 128 exactly as the remaster's asset groups do. Rows 129-142 are second copies of
bosses on assets rows 1-128 already fill.

Map characters. NPCS lists each remaster asset with its NES object graphic and how that was
established: the remaster's entities standing on the cells of NES objects (layouts laid on NES maps
by data/snes_tile_alignment_ff2.json or by five or more entities of one file coinciding with a map's
objects), or the entity's name against the NES npc it is (the npc numbers are the ROM's, their
names everything8215's list). Outline likeness was tried and tells nothing here (it cannot tell the
nine party members apart either), so it decides nothing. An asset's colours are the NES palette,
among the maps where its graphic stands, nearest to the remaster's own colours.
"""

from collections import Counter
from functools import lru_cache

import numpy as np
from PIL import Image

import nes_common as nc
import nes_pr
from nes_art import ASSETS, FIELD, battle_party, field_atlas, monsters, on_black

GAME = 2

# Pixel Remaster battle pose -> NES pose (party_battle's names). The NES has no hit pose (the
# character stands) and holds "cast" for a spell; victory swaps cast and stand (0B/AE0D).
BATTLE = {"Default_00": "stand", "Ready_00": "step",
          "RightAttack_00": "attack0", "RightAttack_01": "attack1",
          "LeftAttack_00": "attack_left", "LeftAttack_01": "attack1",
          "SkillReady_00": "cast", "SkillReady_01": "cast", "SkillActivate_00": "cast",
          "Damage_00": "stand", "Dying_00": "crouch", "Down_00": "dead", "Win_00": "victory"}

# NES pose -> the small figure a shrunk character or a toad shows in it (0B/A3B6: 00 10 C0 C0 20
# 10 30, an offset into the four frames, $C0 the "attack" character kept apart at 09/8840).
SMALL = {"stand": 0, "step": 1, "attack0": "attack", "attack_left": "attack", "cast": 2,
         "victory": 2, "attack1": 1, "crouch": 3}

# Face frame -> portraits() key; None: the character's own.
FACES = {"Default_00": None, "Mini_00": None, "Toad_00": "toad"}

# Poses the NES does not have: it shows the character standing as he faces (same rule as
# nes_art.FIELD's LookDown and RightHandUp). Down_00 (lying) is left to the remaster.
GESTURES = {"LookDownB_00": "up0", "LookDownL_00": "left0", "LookRight_00": "right0",
            "HandsUp_00": "down0", "HandsUp_01": "down1", "Surprise_00": "down0", "Hesitate_00": "down0",
            "Attack_00": "down0", "Attack_01": "down1", "AttackB_00": "up0", "AttackB_01": "up1",
            "AttackL_00": "left0", "AttackL_01": "left1", "Laugh_00": "down0", "Laugh_01": "down1",
            "Crouch_00": "down0", "CrouchB_00": "up0", "CrouchLookDown_00": "down0",
            "RightHandUpB_00": "up0", "RightHandUpB_01": "up1", "RightHandUpL_00": "left0",
            "Snooze_00": "down0", "Snooze_01": "down1"}
PERSON = {**FIELD, **GESTURES}

# A vehicle's frames: the NES animates its two pictures a facing whether it moves or not.
VEHICLE = {"Default_00": "down0", "Default_01": "down1", "Idle_00": "down0", "Idle_01": "down1",
           "IdleB_00": "up0", "IdleB_01": "up1", "IdleL_00": "left0", "IdleL_01": "left1",
           "WalkB_00": "up0", "WalkB_01": "up1", "WalkL_00": "left0", "WalkL_01": "left1"}

# Remaster vehicle asset -> vehicles() key, and why.
VEHICLES = (
    ("mo_ff2_v002_c00", "ship", VEHICLE, "transportation 4 (type ship); its entity is the pirate ship"),
    ("mo_ff2_v007_c00", "ferry", VEHICLE, "its entities are the ferry (teiki-sen) of Paloom and Poft"),
    ("mo_ff2_v005_c00", "airship", VEHICLE, "transportation 3 (type airship); its entity is Cid's airship"),
    ("mo_ff2_v102_c00", "canoe", VEHICLE, "transportation 2 (no landing); the one flat picture (16x11 beside the NES canoe's 15x9)"),
    ("mo_ff2_v003_c00", "snowcraft", VEHICLE, "transportation 5, the vehicle left once the canoe is placed"),
    ("mo_ff2_n116_c00", "chocobo", PERSON, "transportation 6 (type chocobo); its entities are the forest's chocobos"),
)

# Remaster map asset -> (NES object graphic, the maps whose palettes it may take (None: every map
# the graphic stands on), still, why). still: the remaster's frames are an unlabelled loop of a
# figure the NES draws as one standing picture, so every frame is that picture.
NPCS = (
    ("n001_c00", 0x0B, None, False, "Cid: npcs 07, 26, 27; on npc 27's cell in the Dreadnought"),
    ("n002_c00", 0x0D, None, False, "Borghen: npcs 23, 24; on npc 23's cell in Bafsk"),
    ("n003_c00", 0x0E, None, False, "the Emperor: npcs 28, 29; on npc 29's cell in the Cyclone"),
    ("n004_c00", 0x12, None, False, "the Dark Knight: npcs 1A, 1B, 1D; on their cells in Bafsk, its sewer and Palamecia"),
    ("n005_c00", 0x09, None, False, "Hilda: npcs 01-05; 4 cells (Altair, Fynn, the ending)"),
    ("n006_c00", 0x0A, None, False, "Paul: npcs 10-12; 2 cells (Semitt Falls, the ending)"),
    ("n008_c01", 0x0C, (0x2B,), False, "the innkeeper: the NES inn (map 2B) has one keeper, this graphic"),
    ("n009_c00", 0x24, None, True, "the King of Fynn: npc 20, in bed; on its cell in the king's room, his only place"),
    ("n010_c00", 0x1A, None, False, "rebel soldier: 9 cells (Altair's throne room, Fynn Castle)"),
    ("n010_c01", 0x1A, (0x1F, 0x20, 0x21), False, "Fynn's shopkeepers: the keepers of the NES's three Fynn shop maps are the soldier"),
    ("n010_c02", 0x1A, (0x1F, 0x20, 0x21), False, "as n010_c01"),
    ("n010_c03", 0x1A, (0x1F, 0x20, 0x21), False, "as n010_c01"),
    ("n011_c00", 0x13, None, False, "girl: 2 cells (Altair's hideout)"),
    ("n012_c00", 0x0C, None, False, "Nelly: npcs 21, 22; 2 cells (Semitt Falls, the ending)"),
    ("n013_c00", 0x10, None, False, "sailor: 2 cells (Paloom)"),
    ("n014_c00", 0x10, (0x18,), False, "airship crew: 5 cells (Poft's pub, map 18)"),
    ("n015_c00", 0x15, (0x5F,), False, "islander: the village's 12 npcs (map 5F) are all this graphic; the remaster's village has 12 of this asset"),
    ("n015_c01", 0x15, (0x5F,), False, "islander shopkeepers: as n015_c00"),
    ("n016_c00", 0x11, None, False, "imperial soldier: 29 cells (Bafsk, Fynn, the Dreadnought)"),
    ("n017_c00", 0x11, (0xBB,), False, "the Sergeant: npc 48 (Semitt Falls)"),
    ("n018_c00", 0x11, (0x49,), False, "Gottos: npc 3F; on its cell in Fynn's throne room"),
    ("n019_c00", 0x1F, None, False, "shopkeeper: every counter of the NES's shop maps has this graphic"),
    ("n019_c01", 0x1F, None, False, "as n019_c00"),
    ("n019_c02", 0x1F, None, False, "as n019_c00"),
    ("n020_c00", 0x1F, None, False, "as n019_c00"),
    ("n020_c01", 0x1F, None, False, "as n019_c00"),
    ("n022_c00", 0x1E, (0x0F, 0x10, 0x11), False, "Tobul: npc 34 (Altair's shops)"),
    ("n023_c00", 0x25, None, True, "the Red Soul: npc 4A; on its cell in Kashuan Keep"),
    ("n025_c00", 0x0F, None, True, "the Emperor come back: npcs FA (Palamecia's throne) and 2A (Pandaemonium)"),
    ("n027_c00", 0x18, (0x5B,), True, "the wyvern of Deist: npc 25; on its cell in Deist Castle"),
    ("n029_c00", 0x2C, None, True, "the Adamantoise: npc 49; beside its cell in the Snow Cave"),
    ("n030_c00", 0x14, (0x8E, 0x8F, 0x90), True, "the Chimera: npc 06; beside its cell in Deist Cave"),
    ("n033_c00", 0x2E, None, True, "Big Horn: npc 4B; on its cell on the Tropical Island"),
    ("n034_c00", 0x2E, None, True, "Big Horn (the second asset of the same entity name)"),
    ("n102_c01", 0x1B, None, False, "man: 14 cells (Altair, Bafsk, Salamand, Semitt Falls)"),
    ("n103_c00", 0x1C, None, False, "woman: 4 cells (Altair, Salamand)"),
    ("n104_c00", 0x1E, None, False, "old man: 2 cells (Altair)"),
    ("n106_c00", 0x1D, None, False, "child: 3 cells (Altair)"),
    ("n106_c01", 0x1D, None, False, "child in other colours (the opening): as n106_c00"),
    ("n111_c00", 0x10, None, False, "pirate: 6 cells (Paloom)"),
    ("n115_c00", 0x16, None, False, "giant beaver: npcs 5D, 5E; beside their cells in the Snow Cave"),
    ("n118_c00", 0x17, None, False, "black mage in blue: as n118_c01 (the NES's own magic shops have the common shopkeeper)"),
    ("n118_c01", 0x17, None, False, "black mage: 12 cells (Mysidia)"),
    ("n118_c02", 0x17, None, False, "black mage in green: as n118_c01"),
    ("p010_c00", 0x1A, (0x23,), False, "Scott: npc 31; beside its cell in Fynn's hidden room"),
)

# Left out, with the reason (nothing is drawn for these: the remaster's own stay).
LEFT_OUT = {
    "bc_ff2_p010*": "Scott never fights on the NES",
    "mo_ff2_n002_c01": "Borghen as a zombie: the NES has him only as an enemy",
    "mo_ff2_n021_c00": "a woman of Salamand: no entity of hers lands on an NES object",
    "mo_ff2_n024_c00, n024_c01": "the masks: no NES object found for them",
    "mo_ff2_n026_c00": "the flying wyvern: a flight animation the NES has no frames for",
    "mo_ff2_n028_c00": "the wyvern egg: the NES draws none",
    "mo_ff2_n031_c00, n032_c00, n035_c0x": "Lamia Queen, Behemoth, the Gigases: no NES object established "
                                            "(the NES seems to stand a mage or the Chimera's picture in their place)",
    "mo_ff2_e*": "effects (flames, lights, smoke, the Dreadnought's engine): no correspondence established",
    "mo_ff2_v006_c00, v006_c01": "the Dreadnought: nes_ff2.vehicles() has no picture of it",
    "mo_ff2_v005 Shadow_nn": "the airship's shadow: not in nes_ff2.vehicles()",
}


# ---- the remaster's side ------------------------------------------------------------------------

@lru_cache(maxsize=None)
def _messages():
    """The remaster's English system messages: id -> text."""
    out = {}
    for path in nes_pr.bundles(GAME).glob("message_assets_all_*.bundle"):
        for name, raw in nes_pr.pr_bundle.text_assets(path):
            if name.split("/")[-1].lower() == "system_en.txt":
                for line in raw.decode("utf-8-sig").splitlines():
                    key, _, text = line.partition("\t")
                    out[key] = text
    return out


def characters(reader):
    """[(NES character, battle group, face group, map group)] from the master tables: who a
    character is by name, his assets by character_asset and field_character_asset."""
    assets = nes_pr.master(GAME, "character_asset")
    fields = {row["id"]: row["asset_name"] for row in nes_pr.master(GAME, "field_character_asset")}
    names = [name.lower() for name in reader.PLAYERS]
    found = {}
    for row in nes_pr.master(GAME, "character_status"):
        name = _messages().get(row["mes_id_name"], "").lower()
        if name not in names:
            raise ValueError(f"character {row['id']} ({name!r}) is not an NES character")
        mine = {a["asset_type"]: a for a in assets if a["job_id"] == row["job_id"]}
        entry = (names.index(name), mine["1"]["asset_name"], mine["2"]["asset_name"],
                 fields[mine["1"]["field_character_asset_id"]])
        if found.setdefault(entry[0], entry) != entry:
            raise ValueError(f"two sets of assets for {name}")
    return [found[who] for who in sorted(found)]


def _frames(group):
    """{frame name: RGBA array} of a map asset's atlas."""
    import pr_atlas
    path = nes_pr.bundle(GAME, group)
    if path is None:
        return {}
    return {name: np.frombuffer(raw, np.uint8).reshape(h, w, 4)
            for name, (w, h, raw) in pr_atlas.frames(str(path)).items()}


def _centred(image, width, height):
    """A picture in the middle of a frame whose pivot is its middle (faces, thumbnails); the
    frame grows evenly when the picture is larger."""
    image = Image.fromarray(np.ascontiguousarray(image), "RGBA")
    width += (width - image.width) % 2          # keep the picture on whole pixels about the pivot
    height += (height - image.height) % 2
    canvas = Image.new("RGBA", (max(width, image.width), max(height, image.height)))
    canvas.alpha_composite(image, ((canvas.width - image.width) // 2, (canvas.height - image.height) // 2))
    return canvas


# ---- party --------------------------------------------------------------------------------------

class _Small:
    """party_battle() of a shrunk character ("mini") or a toad: each pose's one 8x8 figure."""

    def __init__(self, reader, kind):
        self.reader, self.kind = reader, kind

    def party_battle(self, who):
        pictures = self.reader.party_battle(who)
        # The figure of the two attack poses is not in party_battle(): one character each for mini
        # and toad at 09/8840, drawn like the others (mini in the character's battle palette, the
        # same choice as party_battle makes from 0B/925A; the toad in palette $7D).
        mask = int(self.reader._bytes(0x0B, 0x925A, 1)[0]) | int(self.reader._bytes(0x0B, 0x925B, 1)[0]) << 8
        own = self.reader.battle_palette(0x7F if mask >> self.reader._who(who) & 1 else 0x7E)
        attack = self.reader._chars(9, 0x8840, 2)
        extra = {"mini": nc.rgba(attack[0], own, 0), "toad": nc.rgba(attack[1], self.reader.battle_palette(0x7D), 0)}
        out = {pose: extra[self.kind] if frame == "attack" else pictures[f"{self.kind}{frame}"]
               for pose, frame in SMALL.items()}
        out["dead"] = pictures["dead"]          # death comes before mini and toad (0B/9C04)
        return out


def party(pack, reader):
    import snes_art
    portraits = reader.portraits()
    for who, battle, face, field in characters(reader):
        battle_party(pack, reader, battle, who, BATTLE)
        battle_party(pack, _Small(reader, "mini"), f"{battle}_m", who, BATTLE)
        battle_party(pack, _Small(reader, "toad"), f"{battle}_t", who, BATTLE)
        field_atlas(pack, field, reader.player_frames(who), {"kind": "party_field", "nes": who})
        path = nes_pr.bundle(GAME, face)
        for name, (width, height, pivot) in sorted(snes_art._sprite_rects(str(path)).items() if path else ()):
            if name not in FACES:
                continue
            key = FACES[name] or reader.PLAYERS[who]
            image = _centred(on_black(portraits[key]), width, height)
            pack.sprite(f"{ASSETS}Chara/Face/{face.upper()}/{name}", f"p_{face}_{name}.png".lower(), image,
                        (.5, .5), {"kind": "face", "nes": key})


# ---- monsters -----------------------------------------------------------------------------------

THUMBNAIL = 226      # the bestiary's picture: 226x226 at 100 pixels a unit, the monster three times its size


def thumbnails(pack, reader):
    """The bestiary's picture of every monster: the NES picture enlarged three times (whole
    pixels) in the middle of the square; one too large for it is cut at the sides and the bottom,
    as the remaster cuts its own."""
    enemies = reader.enemies()
    assets = {row["id"]: row for row in nes_pr.master(GAME, "monster_asset")}
    for row in nes_pr.master(GAME, "monster"):
        asset, number = assets.get(row["monster_asset_id"]), int(row["id"]) - 1
        if asset is None or number not in enemies or enemies[number].image is None:
            continue
        name = "mt" + asset["group_name"][2:] + "_" + asset["asset_name"]
        address = f"{ASSETS}UI/Common/Library/Thumbnail/{name.upper()}/Thumbnail"
        if address in pack.sprites or nes_pr.bundle(GAME, name) is None:
            continue
        picture = on_black(enemies[number].image)
        picture = Image.fromarray(np.repeat(np.repeat(picture, 3, axis=0), 3, axis=1), "RGBA")
        left = max(0, (picture.width - THUMBNAIL) // 2)
        picture = picture.crop((left, 0, min(picture.width, left + THUMBNAIL), min(picture.height, THUMBNAIL)))
        canvas = Image.new("RGBA", (THUMBNAIL, THUMBNAIL))
        canvas.alpha_composite(picture, ((THUMBNAIL - picture.width) // 2, (THUMBNAIL - picture.height) // 2))
        pack.sprite(address, f"t_{name}.png".lower(), canvas, (.5, .5),
                    {"kind": "enemy_thumbnail", "nes": number, "name": enemies[number].name})
        pack.sprites[address]["ppu"] = 100.0
        del pack.sprites[address]["preload"]     # a menu picture: swapped when the bestiary asks for it


# ---- map characters -----------------------------------------------------------------------------

def _palettes(reader, graphic, maps=None):
    """The palettes (top, bottom) the ROM's maps give an object graphic, commonest first."""
    seen = Counter(o.palette for m in (maps if maps is not None else range(256))
                   for o in reader.objects(m) if o.graphic == graphic)
    return [palette for palette, _ in sorted(seen.items(), key=lambda item: (-item[1], item[0]))]


def _nearest_palette(picture, choices):
    """The palette (top, bottom) whose own colours the remaster's picture comes nearest to. Every
    pixel goes to the nearest NES colour among those the choices use; the colours all choices
    share (black, skin) tell nothing, so the palette that owns most of the other pixels wins (the
    first of equals: `choices` runs commonest first). Also returns the pixels each choice owns."""
    used = sorted({0x0F} | {c for palette in choices for half in palette for c in half})
    shared = {0x0F} | {c for c in used if all(c in palette[0] + palette[1] for palette in choices)}
    pixels = picture[picture[..., 3] > 32][:, :3].astype(float)
    nearest = ((pixels[:, None] - nc.NES_RGB[used].astype(float)[None]) ** 2).sum(axis=2).argmin(axis=1)
    votes = Counter(used[i] for i in nearest.tolist() if used[i] not in shared)
    owned = [sum(votes[c] for c in set(palette[0] + palette[1]) - shared) for palette in choices]
    return choices[owned.index(max(owned))], owned


def npcs(pack, reader):
    for short, graphic, maps, still, why in NPCS:
        group = f"mo_ff2_{short}"
        theirs = _frames(group)
        choices = _palettes(reader, graphic, maps)
        if not theirs or not choices:
            print(f"{group}: not built (no bundle or no NES palette)")
            continue
        sample = theirs.get("Default_00", theirs[sorted(theirs)[0]])
        palette, _ = _nearest_palette(sample, choices)
        frames = {name: "down0" for name in theirs} if still else PERSON
        field_atlas(pack, group, reader.object_frames(graphic, palette),
                    {"kind": "npc", "nes": graphic, "palette": [list(palette[0]), list(palette[1])], "why": why}, frames)


def vehicles(pack, reader):
    pictures = reader.vehicles()
    for group, name, frames, why in VEHICLES:
        field_atlas(pack, group, pictures[name], {"kind": "vehicle", "nes": name, "why": why}, frames)


# ---- the pack -----------------------------------------------------------------------------------

def build(pack):
    import nes_ff2
    reader = nes_ff2.Game()
    party(pack, reader)
    # monster ids 1-128 are the NES enemies 0-127 in the ROM's order (see the module's notes)
    monsters(pack, reader, lambda row: int(row["id"]) - 1 if int(row["id"]) <= 128 else None)
    thumbnails(pack, reader)
    npcs(pack, reader)
    vehicles(pack, reader)
    kinds = Counter(source["kind"] for source in pack.sources.values())
    print("ff2: " + ", ".join(f"{count} {kind}" for kind, count in sorted(kinds.items()))
          + f"; left to the remaster: {len(LEFT_OUT)} kinds of asset (LEFT_OUT)")
    return reader
