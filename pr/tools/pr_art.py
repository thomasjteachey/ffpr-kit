"""Art for the Pixel Remaster from a mod's own sources, made on the player's machine and served live by the
kit's ArtSwap (plugin/PrKit/ArtSwap.cs): character sprites and portraits, monster images under keys of their
own, bestiary thumbnails, UI sprites. Kit tool (FF6 addresses; any mod: a randomizer's seeds, a mod's
costumes and new monsters, custom sprites). MODDING.md "SNES sprites -> PR art".

    import pr_art, snes_charsprites as C
    game = pr_art.GameArt()                          # the player's game: its textures, read once, cached
    out = pr_art.ArtWriter(folder)                   # folder/art.json + PNG sheets (merged with what's there)
    frames = C.group_frames(sheet, palette, C.frame_names("<battle key>"))
    out.character("<battle key>", frames, field="mo_ff6_p001")   # battle addresses + the field atlas
    out.face("fa_ff6_p001", C.portrait(raw, pal))
    m = out.monster(0, w, h, rgba, pivot=pr_art.pivot(box, w, h, 0, 0))   # monster 0 on its own image key
    out.save()                                       # art.json for ArtSwap.Load(folder)
    pr_art.write_monster_tables(master_dir, out.monster_rows)   # monster.csv / monster_asset.csv rows

What the PR draws (2026-11-20): characters SNES-sized in 32x32 frames (snes_charsprites.py); portraits 40x40;
monsters as images the size of the SNES sprite's opaque box, pivot bottom-centre, 1 px per unit, a bestiary
thumbnail 226x226 per image (group mt_<group>_<asset>, key Thumbnail); UI sprites 100 px per unit, 9-sliced.
A new monster image is a monster_asset row 2000+monster in the group of the monster's own image (its shadow
and bestiary place) with key {GROUP}_B{monster:03} (tools/port_sprites.py's convention), the key added to the
game's asset list by ArtSwap. Nothing here ships game data: the game's own art is read from the player's game.
"""
import csv
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from art_folder import (ADDR_BATTLE, ADDR_FACE, ADDR_MONSTER, ADDR_THUMB, ADDR_UI, ASSET_BASE, SHEET, THUMB,  # noqa: E402,F401
                        ArtFolder, pack_shelves, thumbnail)

MASTER = "master/Assets/GameAssets/Serial/Data/Master"


def game_dir():
    """The player's FINAL FANTASY VI folder: FF6_GAME_DIR, else a parent of this script (a generator living under
    the game's BepInEx), else the kit's game registry (the dev PC)."""
    d = os.environ.get("FF6_GAME_DIR")
    if d and os.path.isdir(d):
        return d
    p = HERE
    for _ in range(8):
        if os.path.isdir(os.path.join(p, "FINAL FANTASY VI_Data")):
            return p
        p = os.path.dirname(p)
    from prkit import games
    return games.get("ff6").install


class GameArt:
    """The player's game's art: textures per asset group (tools/pr_images.py, standard library only), the
    bundle folder listed once, every group read once."""

    def __init__(self, root=None):
        self.root = root or game_dir()
        self.cache = {}
        self.index = None

    def bundle(self, group):
        if self.index is None:
            import pr_images
            folder = pr_images.bundle_folder(self.root)
            if folder is None:
                raise FileNotFoundError(f"no bundles in {self.root}")
            self.index = {fn.split("_assets_all_")[0]: os.path.join(folder, fn)
                          for fn in os.listdir(folder) if "_assets_all_" in fn and fn.endswith(".bundle")}
        return self.index.get(group)

    def textures(self, group):
        """{name: (w, h, rgba top-down)} of a group's RGBA32/RGB24 textures ({} when the game has no such group)."""
        if group not in self.cache:
            import pr_images
            path = self.bundle(group)
            self.cache[group] = pr_images.textures(path) if path else {}
        return self.cache[group]

    def textures_named(self, group, names):
        """Only the named textures (a 10 MB group like `common` reads in ~0.3 s this way; all of it ~25 s)."""
        import struct
        import pr_bundle
        import pr_images
        path = self.bundle(group)
        out = {}
        if not path:
            return out
        b = pr_bundle.Bundle(path)
        for node in b.serialized_files():
            sf = pr_bundle.SerializedFile(b.file(node))
            for _, (cid, start, size) in sf.objects.items():
                if cid != 28:
                    continue
                (n,) = struct.unpack_from("<i", sf.data, start)
                name = bytes(sf.data[start + 4:start + 4 + n]).decode("utf-8", "replace")
                if name in names:
                    t = pr_images.texture(sf, b, start, start + size)
                    if t:
                        out[t[0]] = t[1:]
        return out

    def frames(self, group):
        """A character group's 32x32 frames {name: rgba} (field mo_ and battle bc_ groups are the same pixels)."""
        g = group.replace("mo_ff6_", "bc_ff6_")
        key = "frames:" + g
        if key not in self.cache:
            self.cache[key] = {n: rgba for n, (w, h, rgba) in self.textures(g).items() if (w, h) == (32, 32)}
        return self.cache[key]

    def maps(self, group):
        """The group's colors on their SNES palette slots (snes_charsprites.ColorMaps), from these frames."""
        import snes_charsprites as C
        g = group.replace("mo_ff6_", "bc_ff6_")
        key = "maps:" + g
        if key not in self.cache:
            fr = self.frames(g)
            self.cache[key] = C.ColorMaps(g, [fr[n] for n in C.data()["groups"].get(g, fr) if n in fr])
        return self.cache[key]

    def face(self, group):
        """A portrait (40x40 rgba), from its fa_ group."""
        return self.textures(group)["Default_00"][2]


# --- images ---------------------------------------------------------------------------------------------

def apply_table(rgba, table):
    """{rgb: rgb} on RGBA bytes (opaque pixels; alpha kept): tools/port_sprites.apply_table's result, ~10x
    faster (whole pixels looked up as 32-bit words)."""
    import array
    px = array.array("I", rgba)
    little = sys.byteorder == "little"

    def word(c, a=255):
        return (a << 24 | c[2] << 16 | c[1] << 8 | c[0]) if little else (c[0] << 24 | c[1] << 16 | c[2] << 8 | a)
    tw = {word(c): word(n) for c, n in table.items()}
    get = tw.get
    return array.array("I", (get(p, p) for p in px)).tobytes()


def pivot(box, w, h, x0, y0):
    """A monster picture's pivot so the PR draws it where the SNES draws it: the SNES draws a sprite's tiles
    from the formation position's top-left, the PR draws the monster's old image by its bottom-centre at the
    bottom-centre of the old SNES box. box: the monster's vanilla opaque box (x0, y0, x1, y1) in its tile grid;
    (x0, y0): the picture's place in the grid; w x h its size."""
    if not box:
        return [0.5, 0.0]
    bx0, _, bx1, by1 = box
    return [round(((bx0 + bx1) / 2 - x0) / w, 4), round((y0 + h - by1) / h, 4)]


# --- the folder ArtSwap serves ------------------------------------------------------------------------------

class ArtWriter(ArtFolder):
    """ArtFolder with the cast: a character's 32x32 frames and a portrait, as FF VI has them."""

    def character(self, group, frames, field=None):
        """A character group's frames ({name: 32x32 rgba}) as one sheet: its battle addresses and, given its field
        group (mo_ff6_...), that SpriteAtlas's frames."""
        import pr_images
        import snes_charsprites as C
        png, rects = C.pack(frames)
        fn = group + ".png"
        self.png(fn, png)
        G = group.upper()
        for n, r in rects.items():
            if self.standalone_battle:
                # PR's battle renderer expects a frame's UVs to span its whole
                # texture. A Sprite subrect from the field sheet looks scattered.
                battle_fn = f"{group}_battle_{n.lower()}.png"
                self.png(battle_fn, pr_images.png(32, 32, frames[n]))
                self.sprite(ADDR_BATTLE.format(G=G, f=n), battle_fn, [0, 0, 32, 32])
            else:
                self.sprite(ADDR_BATTLE.format(G=G, f=n), fn, r)
        if field:
            self.art["atlases"][field.upper()] = {n: {"png": fn, "rect": r, "pivot": [0.5, 0]} for n, r in rects.items()}

    def face(self, group, rgba):
        """A 40x40 portrait for a face group (fa_ff6_...)."""
        import snes_charsprites as C
        fn = group + ".png"
        self.png(fn, C.pack({"Default_00": rgba}, size=C.FACE, cols=1)[0])
        # The party menu reads the face directly from the game's loaded assets,
        # bypassing the lazy CheckCompleteAsset hook.
        self.sprite(ADDR_FACE.format(G=group.upper()), fn, [0, 0, C.FACE, C.FACE], pivot=(0.5, 0.5), preload=True)


# --- monster tables ----------------------------------------------------------------------------------------

def monster_asset(m, vmon=None, vasset=None):
    """SNES monster m's own PR image: (group, its monster_asset row), or (None, None)."""
    import prdata as P
    vmon = vmon or P.Table("monster")
    vasset = vasset or P.Table("monster_asset")
    r = vmon.rows.get(m + 1)
    a = vasset.rows.get(int(r["monster_asset_id"])) if r else None
    return (a["group_name"], a) if a else (None, None)


def _read_csv(path):
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
    return rows[0], rows[1:]


def _write_csv(path, head, rows):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(head)
    w.writerows(rows)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(buf.getvalue())


def write_monster_tables(master_dir, rows):
    """Each monster in `rows` ({PR monster id: (monster_asset id, row)}, ArtWriter.monster_rows) on its own image:
    the folder's full monster table (or the game's) with those rows' monster_asset_id, and the full monster_asset
    table with the new rows."""
    import prdata as P
    vmon, vasset = P.Table("monster"), P.Table("monster_asset")
    os.makedirs(master_dir, exist_ok=True)
    mpath = os.path.join(master_dir, "monster.csv")
    head, mrows = _read_csv(mpath) if os.path.exists(mpath) else (list(vmon.columns), [[r[c] for c in vmon.columns] for r in vmon])
    col = head.index("monster_asset_id")
    for r in mrows:
        if int(r[0]) in rows:
            r[col] = str(rows[int(r[0])][0])
    _write_csv(mpath, head, mrows)
    ahead = list(vasset.columns)
    arows = [[r[c] for c in ahead] for r in vasset] + [[row[c] for c in ahead] for _, row in sorted(rows.values())]
    _write_csv(os.path.join(master_dir, "monster_asset.csv"), ahead, arows)
