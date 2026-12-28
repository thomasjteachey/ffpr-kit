"""FF IV: the pictures of a fighter a SNES mod lets into the party and the remaster never did (kit; Golbez and the like).

    port_ff4's option party_art = {PR job: {"battle": 0x3A8000,       # the class's battle sheet, 64 tiles (4bpp)
                                            "colors": 0x1CFEC0,       # its 16 colors
                                            "face": 0x3A8C00,         # its portrait, 4x4 tiles (3bpp)
                                            "face_colors": 0x0D87C0,  # its 8 colors
                                            "walks": "mo_ff4_n001_c00",   # the remaster's walking sprite for it
                                            "changed_like": "p001"}}      # whose pig, toad and mini it takes
    ff4_party_art.port(port), ff4_party_art.write(port, faces)        # port_ff4's stages: the tables, then <port>/art

The remaster has a battle group for such a job when one of its own scenes shows it (bc_ff4_n001 is Golbez with the seven
frames of his scene), and nothing else: no frames for walking, being hit or kneeling, no portrait, no pig, toad or mini,
and a walking sprite column that points at a vehicle. So the job gets
    battle frames    all thirteen, drawn from the mod's own sheet (no game art is read or written), so that they are one figure
    portrait         a face group of its own, and the character_asset rows that name it
    changed forms    the names of its _p, _t and _m groups and of its changed faces, with another fighter's pictures behind
                     them: the asset list says which file a frame is, so nothing is copied
    walking sprite   the remaster's own, by its field_character_asset row
"""
import os

import snes_disasm as D
from art_folder import ADDR_BATTLE, ArtFolder
from ff4_art import PictureError, rgb, tile_pixels
from snes_art_45 import BATTLE_FRAMES, FF4_POSES

FRAMES = {**BATTLE_FRAMES, "SkillReady_01": 11}         # a spell being cast flashes between two poses
FALLEN = 9                                              # three tiles wide and two high, the others two by three
CANVAS = 32
ADDR_FACES = "Assets/GameAssets/Serial/Res/Chara/Face/{G}/{f}"
CHANGED = {"p": "Pig_00", "t": "Toad_00", "m": "Mini_00"}
BATTLE_KIND, FACE_KIND = "1", "2"                       # character_asset.asset_type


class Sheet:
    """Pixels of a ROM's tiles in one palette."""

    def __init__(self, rom, tiles, bpp, colors):
        self.rom, self.at, self.bpp = rom, self._offset(rom, tiles), bpp
        o = self._offset(rom, colors)
        words = [int.from_bytes(rom.data[o + 2 * k:o + 2 * k + 2], "little") for k in range(1 << bpp)]
        self.colors = [rgb(w) for w in words]

    @staticmethod
    def _offset(rom, address):
        o = rom.offset(address)
        if o is None or o >= len(rom.data):
            raise PictureError(f"{address:06X} is not in the ROM")
        return o

    def draw(self, numbers, wide, left, top, size=CANVAS):
        """The tiles in rows of `wide` at (left, top) of a size x size picture; color 0 is clear."""
        out = bytearray(size * size * 4)
        for k, n in enumerate(numbers):
            at = self.at + n * 8 * self.bpp
            for p, v in enumerate(tile_pixels(self.rom.data[at:at + 8 * self.bpp], self.bpp)):
                if v:
                    x, y = left + k % wide * 8 + p % 8, top + k // wide * 8 + p // 8
                    out[4 * (y * size + x):4 * (y * size + x) + 4] = bytes(self.colors[v]) + b"\xff"
        return bytes(out)


def battle_frames(sheet):
    """{the remaster's frame name: its picture}, the figure standing where the remaster's own stand."""
    return {name: sheet.draw(FF4_POSES[pose], *((3, 4, 16) if pose == FALLEN else (2, 8, 8))) for name, pose in FRAMES.items()}


def face_group(battle_group):
    return battle_group.replace("bc_", "fa_", 1)


def port(port, fighters):
    """The stage: the rows that name a fighter's portrait and walking sprite. Returns {battle group: its entry} for write()."""
    if not fighters:
        return {}
    assets, walks = port.mm.table("character_asset"), port.mm.table("field_character_asset").rows
    out, faces = {}, 0
    for job, art in fighters.items():
        mine = [r for r in list(assets.rows.values()) if int(r["job_id"]) == job]
        battle = [r for r in mine if r["asset_type"] == BATTLE_KIND]
        if not battle:
            raise PictureError(f"job {job}: no battle picture in character_asset")
        walk = next((i for i, r in walks.items() if r["asset_name"] == art["walks"]), None)
        if walk is None:
            raise PictureError(f"job {job}: no field_character_asset {art['walks']}")
        has = {r["character_id"] for r in mine if r["asset_type"] == FACE_KIND}
        for r in battle:
            assets.set(int(r["id"]), "field_character_asset_id", walk)
            if r["character_id"] not in has:
                assets.add({"asset_type": FACE_KIND, "asset_name": face_group(r["asset_name"])}, copy_of=int(r["id"]))
                faces += 1
            out[r["asset_name"]] = art
    port.report["party_art"] = {"fighters": len(fighters), "face rows": faces}
    port.log(f"party pictures: {len(fighters)} fighters of the mod's own, {faces} portrait rows")
    return out


def write(port, fighters):
    if not fighters:
        return
    import pr_images
    rom = D.Rom(port.mod.img.data, "lorom")
    out = ArtFolder(os.path.join(port.out, "art"), standalone_battle=True)

    def picture(name, address, rgba, pivot):
        out.png(name, pr_images.png(CANVAS, CANVAS, rgba))
        out.sprite(address, name, [0, 0, CANVAS, CANVAS], pivot=pivot, preload=True)
    for group, art in fighters.items():
        frames = battle_frames(Sheet(rom, art["battle"], 4, art["colors"]))
        for name, rgba in frames.items():
            address = ADDR_BATTLE.format(G=group.upper(), f=name)
            picture(f"{group}_{name}.png".lower(), address, rgba, (0.5, 0.0))
            out.key(group, name, address)
        face, like = face_group(group), art["changed_like"]
        address = ADDR_FACES.format(G=face.upper(), f="Default_00")
        picture(f"{face}.png", address, Sheet(rom, art["face"], 3, art["face_colors"]).draw(range(16), 4, 0, 0), (0.5, 0.5))
        out.key(face, "Default_00", address)
        for form, name in CHANGED.items():
            out.key(face, name, ADDR_FACES.format(G=f"FA_FF4_{like.upper()}", f=name))
            for frame in FRAMES:
                out.key(f"{group}_{form}", frame, ADDR_BATTLE.format(G=f"BC_FF4_{like.upper()}_{form.upper()}", f=frame))
    out.save()
