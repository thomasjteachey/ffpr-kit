"""The folder of pictures the kit's ArtSwap (plugin/PrKit/ArtSwap.cs) serves in place of the game's: art.json and its PNGs
(kit tool, any Pixel Remaster). The FF VI side, with the cast's frames and portraits, is pr_art.py.

    from art_folder import ArtFolder
    out = ArtFolder(folder)                               # merged with an art.json already there
    out.monster(0, "mn_ff6_001", row, w, h, rgba)         # a monster picture under a key of its own, with its thumbnail
    out.save()
"""
import json
import os

ADDR_BATTLE = "Assets/GameAssets/Serial/Res/Chara/Battle/{G}/{f}"
ADDR_FACE = "Assets/GameAssets/Serial/Res/Chara/Face/{G}/Default_00"
ADDR_MONSTER = "Assets/GameAssets/Serial/Res/Battle/Monster/{G}/{K}"
ADDR_THUMB = "Assets/GameAssets/Serial/Res/UI/Common/Library/Thumbnail/{G}/Thumbnail"
ADDR_UI = "Assets/GameAssets/Common/UI/Common/Sprites/{n}"
ASSET_BASE = 2000          # monster_asset ids of a mod's own images (the PR's go to ~365)
THUMB = 226                # the bestiary's thumbnail
SHEET = 1024               # monster pictures are packed on pages this wide


def thumb_group(key):
    return "mt_" + key.lower()[3:]


def scaled(w, h, rgba, x0, y0, k, size=THUMB):
    """rgba (w x h) at k times its size with its top left at (x0, y0) on a clear size x size image."""
    out = bytearray(size * size * 4)
    for y in range(size):
        sy = (y - y0) // k
        if not 0 <= sy < h or y - y0 < 0:
            continue
        for x in range(size):
            sx = (x - x0) // k
            if 0 <= sx < w and x - x0 >= 0:
                a = 4 * (sy * w + sx)
                out[4 * (y * size + x):4 * (y * size + x) + 4] = rgba[a:a + 4]
    return bytes(out)


def thumbnail(w, h, rgba):
    """A new image's bestiary thumbnail: 3x, centred, or its top-right when too big (the head: monsters face
    right), on a clear 226x226 (tools/port_sprites.py's art_thumb placement)."""
    x = (THUMB - 3 * w) // 2 if 3 * w <= THUMB else THUMB - 10 - 3 * w
    y = (THUMB - 3 * h) // 2 if 3 * h <= THUMB else 10
    return scaled(w, h, rgba, x, y, 3)


def pack_shelves(images, width=SHEET):
    """{key: (w, h, rgba)} -> [(png bytes, {key: [x, y, w, h]})]: shelves on pages `width` wide, tallest first."""
    import pr_images
    pages, placed = [], []
    x = y = shelf = 0
    for k in sorted(images, key=lambda k: -images[k][1]):
        w, h, _ = images[k]
        if x + w > width:
            x, y, shelf = 0, y + shelf, 0
        if y + h > width:
            pages.append(placed)
            placed, x, y, shelf = [], 0, 0, 0
        placed.append((k, x, y))
        x += w + 1
        shelf = max(shelf, h + 1)
    if placed:
        pages.append(placed)
    out = []
    for page in pages:
        H = max(y + images[k][1] for k, _, y in page)
        buf = bytearray(width * H * 4)
        rects = {}
        for k, x, y in page:
            w, h, px = images[k]
            for r in range(h):
                buf[((y + r) * width + x) * 4:((y + r) * width + x + w) * 4] = px[r * w * 4:(r + 1) * w * 4]
            rects[k] = [x, y, w, h]
        out.append((pr_images.png(width, H, bytes(buf)), rects))
    return out


class ArtFolder:
    """A folder of PNG sheets + art.json in ArtSwap's format ({"sprites", "atlases", "keys"}), merged with an
    art.json already there (several steps can write one folder)."""

    def __init__(self, folder, standalone_battle=False):
        self.folder = folder
        self.standalone_battle = standalone_battle
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "art.json")
        self.art = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {"sprites": {}, "atlases": {}}
        self.monster_rows = {}          # PR monster id -> (monster_asset id, row), for write_monster_tables
        self._monsters = {}

    def png(self, name, data):
        with open(os.path.join(self.folder, name), "wb") as f:
            f.write(data)

    def sprite(self, address, png, rect, pivot=(0.5, 0), ppu=None, border=None, preload=False, tile=False):
        e = {"png": png, "rect": list(rect), "pivot": list(pivot)}
        if ppu is not None:
            e["ppu"] = ppu
        if border is not None:
            e["border"] = list(border)
        if preload:
            e["preload"] = True
        if tile:
            e["tile"] = True
        self.art["sprites"][address] = e

    def key(self, group, key, address):
        """A key the game lacks (group + key -> address): ArtSwap adds it to the game's asset list."""
        self.art.setdefault("keys", {}).setdefault(group, {})[key] = address

    def figure(self, group, like, grade=None, frames=None):
        """A field figure as a group of its own (ArtNewGroups) that moves as one of the game's (`like`: its group): that one in
        other colors (grade: color_grade's text), or with pictures of its own ({frame: (width, height, rgba)})."""
        import pr_images
        self.art.setdefault("new_groups", {})[group] = {"like": like, "atlas": group.upper(), **({"grade": grade} if grade else {})}
        for name, (w, h, rgba) in (frames or {}).items():
            fn = f"{group}_{name}.png".lower()
            self.png(fn, pr_images.png(w, h, rgba))
            self.art["atlases"].setdefault(group.upper(), {})[name] = {"png": fn, "rect": [0, 0, w, h], "pivot": [0.5, 0]}

    def sheet(self, texture, w, h, rgba):
        """A scene's own sheet, whole and in the game's size: the plugin's SheetArt overwrites the texture of that name."""
        import pr_images
        fn = f"sheet_{texture}.png"
        self.png(fn, pr_images.png(w, h, rgba))
        self.art.setdefault("sheets", {})[texture] = {"png": fn}

    def ui(self, name, w, h, rgba, border=(0, 0, 0, 0), tile=None):
        """A UI sprite of the `common` group (100 px per unit, pivot centre, 9-slice border l, b, r, t). tile: a window's
        background that repeats, each copy this many of the UI's units wide."""
        import pr_images
        fn = f"ui_{name.lower()}.png"
        self.png(fn, pr_images.png(w, h, rgba))
        self.sprite(ADDR_UI.format(n=name), fn, [0, 0, w, h], pivot=(0.5, 0.5), ppu=100 * w / tile if tile else 100, border=border,
                    preload=True, tile=bool(tile))

    def pieced(self, group, like, frames):
        """A field figure as a group of its own (ArtNewGroups) made of parts of one of the game's (`like`: its group) on the
        player's machine: {frame: ((width, height), [(x, y, width, height, to x, to y)])}, pixels from the top left."""
        self.art.setdefault("new_groups", {})[group] = {"like": like, "atlas": group.upper(), "pieces": {
            name: {"size": list(size), "parts": [list(p) for p in parts]} for name, (size, parts) in frames.items()}}

    def monster(self, m, group, asset_row, w, h, rgba, pivot=(0.5, 0.0), thumb=None, pr_id=None, asset_id=None, key=None):
        """SNES monster m on an image of its own: key {GROUP}_B{m:03} in `group` (an image group whose shadow and
        bestiary place it takes: its own image's, or a stand-in's for a new monster), monster_asset row
        `asset_id` (default 2000+m; a copy of `asset_row` with the new id and asset name b{m:03}) for the PR
        monster row `pr_id` (default m+1; a mod's new monster: its own id, e.g. 1000+e). thumb: its
        bestiary thumbnail (226x226 rgba; None: made from the image, see thumbnail(); False: none). Written at
        save(); the table rows in monster_rows {pr_id: (asset id, row)}. key: another key, for a caller that writes its
        own rows (FF IV's: a group of its own for each picture)."""
        key = key or f"{group.upper()}_B{m:03d}"
        aid = ASSET_BASE + m if asset_id is None else asset_id
        self._monsters[key] = (group, w, h, rgba, list(pivot), thumb)
        self.monster_rows[m + 1 if pr_id is None else pr_id] = (aid, dict(asset_row, id=str(aid), asset_name=f"b{m:03d}"))
        return key

    def _write_monsters(self):
        import pr_images
        images = {k: (w, h, rgba) for k, (g, w, h, rgba, pv, th) in self._monsters.items()}
        if self.standalone_battle:
            for key, (g, w, h, rgba, pv, _) in self._monsters.items():
                fn = f"monster_{key.lower()}.png"
                self.png(fn, pr_images.png(w, h, rgba))
                addr = ADDR_MONSTER.format(G=g.upper(), K=key)
                self.sprite(addr, fn, [0, 0, w, h], pivot=pv, preload=True)
                self.key(g, key, addr)
        else:
            for n, (png, rects) in enumerate(pack_shelves(images)):
                fn = f"monsters_{n}.png"
                self.png(fn, png)
                for key, r in rects.items():
                    g, _, _, _, pv, _ = self._monsters[key]
                    addr = ADDR_MONSTER.format(G=g.upper(), K=key)
                    self.sprite(addr, fn, r, pivot=pv, preload=True)     # in battle: there before the game asks
                    self.key(g, key, addr)
        for key, (g, w, h, rgba, pv, th) in self._monsters.items():
            if th is False:
                continue
            tg = thumb_group(key)
            fn = f"thumb_{key.lower()}.png"
            self.png(fn, pr_images.png(THUMB, THUMB, th if th is not None else thumbnail(w, h, rgba)))
            addr = ADDR_THUMB.format(G=tg.upper())
            self.sprite(addr, fn, [0, 0, THUMB, THUMB], pivot=(0.5, 0.5), ppu=100)
            self.key(tg, "Thumbnail", addr)
        self._monsters = {}

    def save(self):
        if self._monsters:
            self._write_monsters()
        with open(os.path.join(self.folder, "art.json"), "w", encoding="utf-8") as f:
            json.dump(self.art, f, indent=0)
