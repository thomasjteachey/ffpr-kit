"""The SNES art's map for Battle Options' "SNES Graphics" row: which PR art group is drawn from which SNES sheet,
palette and pose (kit tool, FF6). Numbers only: ROM offsets, palette numbers, pose numbers, the PR's frame names and
addresses. No pixels, no colors. The pixels come from the player's own ROM at run time
(plugin/BattleOptionsPlugin/snes_art.json, embedded in the DLL; SnesArt*.cs draws the PNGs and serves them through the kit's ArtSwap as a layer).

    python tools/snes_art.py build            # plugin/BattleOptionsPlugin/snes_art.json (dev PC: the US 1.0 ROM + the game)
    python tools/snes_art.py render OUT        # the same art as the plugin makes, from Python (a check)
    python tools/snes_art.py sheet OUT.png     # a contact sheet: PR art beside the SNES art

What it covers (2026-11-29; field/world tiles, battle backgrounds, effects and menus are later work):
- the cast and the other SNES character slots (0-21): battle frames (the PR's battle texture keys, one 32x32 texture each) and field
  atlases (mo_ff6_pNNN), palette variants included (the green soldiers): tools/snes_charsprites.py's pose map;
- townsfolk and objects (mo_ff6_nNNN_cMM and the other mapobject groups): each PR group's SNES sprite number and
  palette, voted from the NPCs standing on the same spot of paired rooms (snes_maps.to_pr + the PR's entity files);
  frames whose pose the sheet doesn't hold whole keep the PR's (whole());
- portraits (fa_ff6_pNNN): the SNES portrait and its palette (ED/1D00, ED/5860);
- monsters (MN_FF6_<group>_<asset>): the SNES sprite of the monster whose own PR image it is (the PR's image is the
  SNES sprite's opaque box redrawn, so the SNES crop fits it 1:1; sizes checked here).
"""
import collections
import json
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import kitpath  # noqa: E402,F401  (a mod repository's: the kit on the path; the kit has none)
except ImportError:
    pass
import prdata as P  # noqa: E402

OUT = os.path.join(P.ROOT, "plugin", "BattleOptionsPlugin", "snes_art.json")   # embedded in the DLL
VERSION = 1

# SNES US 1.0 tables (file offsets, no copier header)
SHEET_OFFS, SHEET_BANKS, SHEETS = 0x00D0F2, 0x00D23C, 165     # field sprite sheets: offset words, bank words
CHAR_PALETTES = 0x268000                                        # 32 bytes each
PORTRAIT_PTRS, PORTRAIT_GFX, PORTRAIT_PALS = 0x036F1B, 0x2D1D00, 0x2D5860
FULL_SHEET = 0x16A0

# Ifrit and Shiva's magicite NPCs (map $108, events CC/79CD and CC/79DD) use
# sprite $5B, palette 2. Its split sprite uses tiles 1-4 around a blank tile 0.
FIELD_PROPS = {"mo_ff6_b005_c00": (0x5B, 2, (1, 2, 3, 4), -1)}


def field_pal(p):
    """File offset of field sprite palette p (0-7): the 6th is the table's 9th (snes_charsprites.vanilla_palettes)."""
    return CHAR_PALETTES + 0x20 * (8 if p == 6 else p)


def rom():
    import ff6snes as S
    return S.rom_bytes(P.VANILLA_ROM)


def game_dir():
    from prkit import games
    return games.get("ff6").install


def sheet_at(r, n):
    """(file offset, bytes) of field sprite sheet n: its tiles up to the next sheet's start (at most a full sheet)."""
    starts = sorted({_sheet_start(r, k) for k in range(SHEETS)})
    at = _sheet_start(r, n)
    nxt = next((s for s in starts if s > at), at + FULL_SHEET)
    return at, min(FULL_SHEET, nxt - at)


def _sheet_start(r, n):
    off = r[SHEET_OFFS + 2 * n] | r[SHEET_OFFS + 2 * n + 1] << 8
    bank = r[SHEET_BANKS + 2 * n]
    return (bank - 0xC0) << 16 | off


def _bundle(group):
    import pr_images
    try:
        return pr_images.bundle_for(game_dir(), group)
    except FileNotFoundError:
        return None


def _sprite_rects(path):
    """{sprite name: (w, h, pivot)} of every Sprite (213) in a bundle (m_Rect and m_Pivot)."""
    import pr_bundle
    out = {}
    b = pr_bundle.Bundle(path)
    for node in b.serialized_files():
        sf = pr_bundle.SerializedFile(b.file(node))
        d = sf.data
        for pid, (cid, st, size) in sf.objects.items():
            if cid != 213:
                continue
            (n,) = struct.unpack_from("<i", d, st)
            name = d[st + 4:st + 4 + n].decode("utf-8", "replace")
            i = st + 4 + ((n + 3) & ~3)
            x, y, w, h = struct.unpack_from("<4f", d, i)
            i += 16 + 8 + 16 + 4
            px, py = struct.unpack_from("<2f", d, i)
            out[name] = (int(w), int(h), [round(px, 4), round(py, 4)])
    return out


# --- poses --------------------------------------------------------------------------------------------------------

class Specs:
    """The pose-map entries the groups use, numbered: each frame names an index."""

    def __init__(self):
        self.list, self.index = [], {}

    def add(self, spec):
        k = json.dumps(spec, sort_keys=True)
        if k not in self.index:
            self.index[k] = len(self.list)
            self.list.append(spec)
        return self.index[k]


def frame_specs(names, specs, sizes=None, overrides=None):
    """{frame: [spec index, w, h]} (w x h: the PR frame's size; the SNES pose sits bottom-centred in it)."""
    import snes_charsprites as C
    # A frame without a matching SNES pose stays in the PR atlas. Mapping it to
    # Idle_00 can turn a story prop or special animation into a standing adult.
    return {n: [specs.add({**spec, **(overrides or {}).get(n, {})})] + list((sizes or {}).get(n, (C.FRAME, C.FRAME)))
            for n in names if (spec := C.spec_for(n, fallback=False)) is not None}


def frame(tl, spec, poses, w, h):
    """snes_charsprites.frame for a w x h PR frame (the PR's tight NPC frames: 16x24, 14x16...): rows of indexes."""
    import snes_charsprites as C
    px = C.pose(tl, poses[str(spec["pose"])])
    if spec.get("mirror"):
        px = [list(reversed(r)) for r in px]
    # the second walk stride: the first one mirrored below the head (stride_overrides)
    if rows := spec.get("mirror_bottom"):
        px[-rows:] = [list(reversed(r)) for r in px[-rows:]]
    ph, pw = len(px), len(px[0])
    out = [[0] * w for _ in range(h)]
    x0 = (w - pw) // 2
    y0 = h - ph - spec.get("dy", 0)
    for y in range(ph):
        for x in range(pw):
            if px[y][x] and 0 <= y0 + y < h and 0 <= x0 + x < w:
                out[y0 + y][x0 + x] = px[y][x]
    if spec.get("shadow") and w == C.FRAME and h == C.FRAME:
        a, b = spec["shadow"]
        for x in range(a, b):
            if not out[h - 1][x]:
                out[h - 1][x] = 1
    return out


# --- NPC votes ----------------------------------------------------------------------------------------------------

def npc_votes(r):
    """{mapobject id: Counter((sprite, palette))}: SNES NPCs standing (a tile off at most) where a PR entity stands
    in the paired room, over every SNES map."""
    import event_translate as T
    import snes_maps as SM
    votes = collections.defaultdict(collections.Counter)
    for m in range(416):
        try:
            ns = SM.npcs(r, m)
        except Exception:
            continue
        for n in ns:
            hit = SM.to_pr(m, n["x"], n["y"])
            if not hit:
                continue
            for layer, objs in T.pr_entities(hit[0]):
                for name, x, y, eid, asset in objs:
                    if eid and asset and name not in T.NOT_NPCS and abs(x - hit[1]) + abs(y - hit[2]) <= 1:
                        votes[int(asset)][(n["sprite"], n["palette"])] += 1
    return votes


PROBE = ("Default_01", "WalkB_01", "WalkL_01", "Default_00", "WalkL_00")
MIN_IOU = 0.8
_sheet_cache = {}


def _sheet_tiles(r, n):
    if n not in _sheet_cache:
        import snes_charsprites as C
        at, sz = sheet_at(r, n)
        _sheet_cache[n] = C.tiles(r[at:at + sz])
    return _sheet_cache[n]


def match_group(r, grp, specs):
    """(SNES sprite, palette, silhouette IoU, note) whose frames look like PR group `grp`'s, or None. The silhouette
    (opaque pixels of a few walk frames, a pixel's shift allowed) picks the sheet; the PR's colours on the SNES
    palette indexes under them pick the palette (0-7)."""
    import numpy as np
    import pr_atlas
    import snes_charsprites as C
    path = _bundle(grp)
    if not path:
        return None
    prf = pr_atlas.frames(path)
    names = [n for n in PROBE if n in prf and 8 <= prf[n][0] <= C.FRAME and 8 <= prf[n][1] <= C.FRAME]
    if not names:
        return None
    pr = {}
    for n in names:
        w, h, px = prf[n]
        a = np.frombuffer(px, np.uint8).reshape(h, w, 4)
        pr[n] = a
    poses = C.data()["poses"]
    cands = []
    for s in range(SHEETS):
        tl = _sheet_tiles(r, s)
        inter = union = 0
        aligned = []
        for n in names:
            a = pr[n]
            h, w = a.shape[:2]
            idx = np.array(frame(tl, C.spec_for(n), poses, w, h))
            m_pr = a[:, :, 3] > 0
            top = None
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    sh = np.roll(np.roll(idx, dy, 0), dx, 1)
                    m = sh > 0
                    i, u = int((m & m_pr).sum()), int((m | m_pr).sum())
                    if top is None or i * (top[1] or 1) > top[0] * (u or 1):
                        top = (i, u, sh)
            inter += top[0]
            union += top[1]
            aligned.append((top[2], a))
        cands.append((inter / union if union else 0, s, aligned))
    cands.sort(key=lambda c: -c[0])
    if cands[0][0] < MIN_IOU:
        return None
    # the right sheet puts one colour on each palette slot (the PR's redraw shades a little): the spread of the PR's
    # colours per slot, over the sheets whose outline is nearly as good, picks it
    best = None
    for iou, s, aligned in cands[:12]:
        if iou < cands[0][0] - 0.08:
            break
        st = _slot_stats(aligned)
        spread = sum(n * var for n, mean, var in st.values()) / max(1, sum(n for n, _, _ in st.values()))
        score = iou - spread ** 0.5 / 400
        if best is None or score > best[0]:
            best = (score, iou, s, st, spread ** 0.5)
    _, iou, s, st, spread = best
    tiny = all(a.shape[0] < 20 or a.shape[1] < 14 for a in pr.values())
    if iou < MIN_IOU or (tiny and iou < 0.95) or (len(names) < 2 and iou < 0.9):
        return None    # a small object or a lone frame needs a near-exact outline to be trusted
    pals = [C.palette(r[field_pal(p):field_pal(p) + 0x20]) for p in range(8)]
    costs = []
    for p in range(8):
        costs.append(sum(n * _lab_dist(mean, pals[p][i]) for i, (n, mean, _) in st.items() if i > 1)
                     / max(1, sum(n for i, (n, _, _) in st.items() if i > 1)))
    p = min(range(8), key=lambda k: costs[k])
    return s, p, round(iou, 3), f"iou {iou:.2f}, spread {spread:.0f}, colour error {costs[p]:.0f}"


def _slot_stats(aligned):
    """{SNES palette slot: (pixels, the PR's mean colour on it, its variance)} over aligned frames."""
    import numpy as np
    idx_all, rgb_all = [], []
    for idx, a in aligned:
        m = (idx > 0) & (a[:, :, 3] > 0)
        idx_all.append(idx[m])
        rgb_all.append(a[:, :, :3][m].astype(np.float64))
    idx_all = np.concatenate(idx_all) if idx_all else np.zeros(0, int)
    rgb_all = np.concatenate(rgb_all) if rgb_all else np.zeros((0, 3))
    out = {}
    for i in np.unique(idx_all):
        c = rgb_all[idx_all == i]
        out[int(i)] = (len(c), tuple(c.mean(0)), float(((c - c.mean(0)) ** 2).sum(1).mean()))
    return out


def _lab_dist(a, b):
    import snes_charsprites as C
    la, lb = C.lab(tuple(int(round(v)) for v in a)), C.lab(tuple(b))
    return sum((la[k] - lb[k]) ** 2 for k in range(3)) ** 0.5


# --- build --------------------------------------------------------------------------------------------------------

def build(log=print):
    import snes_charsprites as C
    import snes_sprites as SS
    r = rom()
    d = C.data()
    specs = Specs()
    poses = dict(d["poses"])
    battle, field, faces, monsters = {}, {}, {}, []
    skipped = collections.Counter()

    def field_group(grp, sheet, pal, size=None, objects=False, why="", prop=None):
        path = _bundle(grp)
        if not path:
            skipped["field: no bundle"] += 1
            return False
        rects = _sprite_rects(path)
        names = sorted(n for n, (w, h, _) in rects.items() if 8 <= w <= C.FRAME and 8 <= h <= C.FRAME)
        names = [n for n in names if C.spec_for(n, fallback=False) is not None]
        # Some native atlas frames are deliberately blank. Replacing one would
        # make a hidden entity appear (MO_FF6_N025_C00/Idle_00 is one case).
        import pr_atlas
        native = pr_atlas.frames(path)
        names = [n for n in names if n in native and any(native[n][2][3::4])]
        if not names:
            skipped["field: frames bigger than a character's"] += 1
            return False
        at, sz = sheet if isinstance(sheet, tuple) else (sheet, size)
        overrides = stride_overrides(at, sz)
        if prop is not None:
            tiles, dy = prop
            pose = max(map(int, poses)) + 1
            poses[str(pose)] = {"tiles": list(tiles), "w": 2}
            overrides = {name: {"pose": pose, "dy": dy} for name in names}
        field[grp.upper()] = {"sheet": [at, sz], "pal": field_pal(pal),
                              "frames": frame_specs(names, specs, {n: rects[n][:2] for n in names},
                                                    overrides),
                              "pivots": {n: rects[n][2] for n in names}, "objects": objects, "from": why}
        return True

    # The SNES walks down 1,2,1,0 and up 4,5,4,3 (C0/581D), and poses 0/2 and 3/5 share their
    # bottom tile row (C0/CE3A): both strides plant the same foot. With the PR's slower walk that
    # reads as a limp (Sabin's raised knee, the user 2026-12-02), and some sheets (Relm, Mog's up
    # walk) have identical strides. Such a sheet's second stride is the SNES's own second stride
    # with its leg row (the bottom 8 of 24 rows) mirrored: the legs alternate, and the head and
    # arms are the ones the SNES drew for that stride. (0.4.44 mirrored the first stride below row
    # 8 instead; a face reaches row 12 or so, and Sabin's brow and Terra's fringe swapped sides at
    # every other step: the user 2026-12-03. Never mirror above the leg row.) A sheet whose legs
    # are their own mirror (the dragons, N054) keeps the SNES pose.
    # tools/audit_bo_motion.py fails a release whose strides repeat again or whose faces flip.
    stride_cache = {}

    def stride_overrides(at, sz):
        if (at, sz) not in stride_cache:
            tl = C.tiles(r[at:at + sz])
            poses = C.data()["poses"]
            out = {}
            for name, first, second in (("Default_02", 0, 2), ("WalkB_02", 3, 5)):
                if max(poses[str(first)]["tiles"] + poses[str(second)]["tiles"]) >= len(tl):
                    continue
                a, b = C.pose(tl, poses[str(first)]), C.pose(tl, poses[str(second)])
                if a[-8:] != b[-8:]:
                    continue                     # the sheet's strides already plant different feet
                if [row[::-1] for row in a[-8:]] != a[-8:]:
                    out[name] = {"pose": second, "mirror_bottom": 8}
            stride_cache[(at, sz)] = out
        return stride_cache[(at, sz)]

    # the cast and the other character slots: battle groups (+ variants) and their field atlases
    cast_groups = set()
    for slot, g in d["slots"].items():
        s = int(slot)
        at, sz = sheet_at(r, s)
        for grp in [g["battle"]] + g.get("also", []):
            if grp not in d["groups"]:
                continue
            pal = d["palettes"].get(grp, g["palette"])
            battle[grp.upper()] = {"sheet": [at, sz], "pal": field_pal(pal),
                                   "frames": frame_specs(d["groups"][grp], specs,
                                                         overrides=stride_overrides(at, sz))}
            fg = grp.replace("bc_", "mo_")
            if fg.endswith("_tr"):
                continue
            if field_group(fg, (at, sz), pal, why=f"slot {s}"):
                cast_groups.add(fg)
    # townsfolk and objects: matched by their pixels (the PR's art is the SNES pose redrawn in place)
    rows = P.Table("mapobject").rows
    votes = npc_votes(r)
    npcs = 0
    for aid, row in sorted(rows.items()):
        grp = row["asset_name"]
        if not grp.startswith("mo_ff6_") or grp in cast_groups or grp.upper() in field:
            continue
        if grp in FIELD_PROPS:
            sp, pal, tiles, dy = FIELD_PROPS[grp]
            if field_group(grp, sheet_at(r, sp), pal, objects=True,
                           why=f"sprite {sp} palette {pal} (magicite NPC records)", prop=(tiles, dy)):
                npcs += 1
            continue
        hit = match_group(r, grp, specs)
        if not hit:
            skipped["npc: no SNES sheet looks like it"] += 1
            continue
        sp, pal, iou, why = hit
        # the palette the SNES maps show this sheet in where the PR places this group (the PR made more colour
        # variants than the SNES had: those keep the colour pick)
        seen = collections.Counter({p: n for (s2, p), n in votes.get(aid, {}).items() if s2 == sp})
        if seen:
            pal = seen.most_common(1)[0][0]
            why += f", palette {pal} as on the SNES maps ({seen[pal]} of {sum(seen.values())})"
        at, sz = sheet_at(r, sp)
        # The 6-tile sheets are props; 11 tiles already hold distinct NPC poses, and 40+
        # hold walking cycles. Maduin's 46-tile sheet used to be flattened to one pose.
        if field_group(grp, (at, sz), pal, objects=sz <= 6 * 32,
                       why=f"sprite {sp} palette {pal} ({why})"):
            npcs += 1
    # portraits
    for pid, face in d["portraits"].items():
        p = int(pid)
        faces[face.upper()] = {"gfx": PORTRAIT_GFX + p * C.PORTRAIT_SIZE, "pal": PORTRAIT_PALS + 0x20 * p}
    # monsters: each PR image from the monster whose own image it is (the first)
    vmon, vasset = P.Table("monster"), P.Table("monster_asset")
    spr = SS.Sprites(r)
    seen = {}
    sizes = {}
    for m in range(SS.N):
        row = vmon.rows.get(m + 1)
        a = vasset.rows.get(int(row["monster_asset_id"])) if row else None
        if not a:
            continue
        grp = a["group_name"].upper()
        key = f"{grp}_{a['asset_name'].upper()}"
        if key in seen:
            continue
        seen[key] = m
        if grp not in sizes:
            path = _bundle(a["group_name"])
            sizes[grp] = _sprite_rects(path) if path else {}
        pr = sizes[grp].get(key)
        crop = SS.cropped(spr.sprite(m))
        if not pr or not crop:
            skipped["monster: no PR sprite or empty"] += 1
            continue
        w, h, _, x0, y0 = crop
        if abs(w - pr[0]) > 2 or abs(h - pr[1]) > 2:
            # The PR redrew this picture at another size; replacing only the texture can leave the
            # battle's layout or renderers incomplete (the Cranes' event battle is one example).
            skipped["monster: PR redrew it bigger or smaller"] += 1
            continue
        monsters.append({"m": m, "address": f"Assets/GameAssets/Serial/Res/Battle/Monster/{grp}/{key}",
                         "pivot": pr[2], "pr_size": [pr[0], pr[1]], "size": [w, h]})
    out = {"_doc": "tools/snes_art.py: PR art groups -> SNES sheets/palettes/poses (ROM offsets; no game data)",
           "version": VERSION, "poses": poses, "specs": specs.list,
           "battle": battle, "field": field, "faces": faces, "monsters": monsters}
    out["fingerprint"] = fingerprint(art(r, json.loads(json.dumps(out, sort_keys=True))))
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, separators=(",", ":"), sort_keys=True)
    log(f"{len(battle)} battle groups, {len(field)} field atlases ({npcs} NPC groups), {len(faces)} portraits, "
        f"{len(monsters)} monster images -> {OUT} ({os.path.getsize(OUT) // 1024} KB); skipped {dict(skipped)}")
    return out


# --- battle backgrounds (SnesArtBuild.Background draws them from the player's ROM) --------------------------------
# The SNES's table (6 bytes an entry at 0x270000: graphics sets x3, layouts x2, palette & 0x7F), graphics pointers at
# 0x271650 (3 bytes, set & 0x7F; LZSS in banks E7+, raw
# below: 8 KB with bit 7, else 4 KB), layout offsets at 0x271848 (2 bytes from 0x270000, LZSS ->
# a 32x32 tilemap), palettes at 0x270150 (48 colours). VRAM as the battle loads it: set 1 at chars 0-127 (an 8 KB set: 0-255),
# set 2 at 128-255, set 3 at 896-1023; tile palettes 5-7 are the 48 colours' rows. The picture is the top 152 lines (the
# menu covers the rest). The PR's background for SNES entry b is the sprite bg_ff6_<b + 1> (512x256, pivot centre,
# 1 px a unit): the SNES picture at 2x, its bottom line at the PR painting's bottom edge (y 244), rows 30-151 shown.
BG_TABLE, BG_GFX, BG_LAYOUTS, BG_PALS = 0x270000, 0x271650, 0x271848, 0x270150
BG_LINES, BG_TOP = 152, 30
BG_ADDRESS = "Assets/GameAssets/Serial/Res/Battle/Background/{0}/{0}"


def _bg_set(r, i, size):
    import snes_maps as SM
    if i == 0xFF:
        return bytes(size)
    ptr = int.from_bytes(r[BG_GFX + 3 * (i & 0x7F):BG_GFX + 3 * (i & 0x7F) + 3], "little")
    p = ptr - 0xC00000
    # banks E7 and up hold LZSS sets; below, raw graphics (the monsters' and others', reused): 8 KB with bit 7, else 4 KB
    d = SM.lzss(r[p:p + 0x4000]) if ptr >= 0xE70000 else bytes(r[p:p + (0x2000 if i & 0x80 else 0x1000)])
    return d.ljust(size, b"\0")[:size]


def background_colors(r, e):
    """The picture of a battle background's 6-byte entry e in color numbers: BG_LINES rows of 256 (0 = black; else
    16 x sub-palette + color of its 48-color palette). The same numbers = the same drawing, whatever its palette."""
    import snes_maps as SM
    low = bytearray(_bg_set(r, e[0], 0x2000))
    if e[1] != 0xFF and (e[0] == 0xFF or not e[0] & 0x80):
        low[0x1000:0x2000] = _bg_set(r, e[1], 0x1000)
    top = _bg_set(r, e[2], 0x1000)
    a = BG_TABLE + int.from_bytes(r[BG_LAYOUTS + 2 * e[3]:BG_LAYOUTS + 2 * e[3] + 2], "little")
    lay = SM.lzss(r[a:a + 0x2000]).ljust(2048, b"\0")
    rows = [bytearray(256) for _ in range(BG_LINES)]
    for t in range(32 * ((BG_LINES + 7) // 8)):
        w = lay[2 * t] | lay[2 * t + 1] << 8
        ch = w & 0x3FF
        if ch >> 8 == 0:
            src, o = low, 32 * ch
        elif ch >> 7 == 7:
            src, o = top, 32 * (ch & 0x7F)
        else:
            continue
        pb = ((w >> 10 & 7) - 5) % 3 * 16
        for y in range(8):
            Y = (t // 32) * 8 + y
            if Y >= BG_LINES:
                break
            yy = 7 - y if w & 0x8000 else y
            p0, p1, p2, p3 = src[o + 2 * yy], src[o + 2 * yy + 1], src[o + 16 + 2 * yy], src[o + 17 + 2 * yy]
            for x in range(8):
                s = x if w & 0x4000 else 7 - x
                c = (p0 >> s & 1) | (p1 >> s & 1) << 1 | (p2 >> s & 1) << 2 | (p3 >> s & 1) << 3
                if c:
                    rows[Y][(t % 32) * 8 + x] = pb + c
    return rows


def background_palette(r, i, at=None):
    """A battle background palette's 48 colors, (r, g, b) as the SNES's 5 bits x 8 (`at`: a mod's table)."""
    a = (BG_PALS if at is None else at) + 0x60 * i
    return [((c & 31) << 3, (c >> 5 & 31) << 3, (c >> 10 & 31) << 3) for c in
            (r[a + 2 * k] | r[a + 2 * k + 1] << 8 for k in range(48))]


def background(r, b, table=None, palettes=None):
    """SNES battle background b as the PR's 512x256 sprite: RGBA bytes, top-down (SnesArtBuild.Background); a mod's
    own tables of entries and palettes where it moved them."""
    at = (BG_TABLE if table is None else table) + 6 * b
    e = r[at:at + 6]
    pal = [bytes((*c, 255)) for c in background_palette(r, e[5] & 0x7F, palettes)]
    black = bytes((0, 0, 0, 255))
    rows = background_colors(r, e)
    out = bytearray()
    for Y in range(256):
        sy = BG_TOP + (Y >> 1)
        if sy >= BG_LINES:
            out += black * 512
        else:
            out += b"".join((pal[c] if c else black) * 2 for c in rows[sy])
    return bytes(out)


def background_list():
    """Explicit PR sprite -> SNES entry map. None keeps a special PR scene.

    PR 55 is the Imperial Base street scene; SNES map 240 uses background 19.
    The final battle scenes are reordered. SNES 50's static decoder produces
    broken tiles, and PR 60/61 have scripted pits with no static counterpart.
    """
    groups = {r["asset_name"] for r in P.Table("battle_background_asset")}
    mapping = {number: number - 1 for number in range(1, 50)}
    mapping.update({50: None, 54: 55, 55: 19, 56: 53, 57: 53,
                    58: 53, 59: 54, 60: None, 61: None})
    expected = {f"bg_ff6_{number:02d}" for number in mapping}
    if groups != expected:
        raise ValueError(f"FF6 background mapping needs review: missing {sorted(groups - expected)}, stale {sorted(expected - groups)}")
    return [{"b": source, "address": BG_ADDRESS.format(f"BG_FF6_{number:02d}")}
            for number, source in sorted(mapping.items()) if source is not None]


def build_backgrounds(log=print):
    """Adds the battle backgrounds to snes_art.json and fingerprints the whole art again."""
    r = rom()
    with open(OUT, encoding="utf-8") as f:
        out = json.load(f)
    out["backgrounds"] = background_list()
    out.pop("fingerprint", None)
    out["fingerprint"] = fingerprint(art(r, json.loads(json.dumps(out, sort_keys=True))))
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, separators=(",", ":"), sort_keys=True)
    log(f"{len(out['backgrounds'])} battle backgrounds -> {OUT}")
    return out


# --- map tiles (field maps: SnesMapBuild.cs draws them from the player's ROM) ------------------------------------------
# Each PR field map that remakes an SNES map is drawn over by the SNES map's BG1 + BG2 (BG2 shifted by map properties
# bytes 18/19, in tiles), split by the tiles' priority bit into a "low" picture (under the characters: the PR's lower
# tile layers) and a "high" one (over them). The table is numbers only: PR map id -> [SNES map, dx, dy, flags]
# (PR cell = SNES cell + (dx, dy); flags 1: no BG2 (the PR draws the SNES's parallax BG2 as a FarBGLayer of its own)).
MAP_SKIP = {0, 1, 2}           # the world maps (Mode 7) and the Serpent Trench's: not tile maps


def _pr_far_bg(pr):
    import snes_maps as SM
    with open(SM.pr_tilemaps()[pr], encoding="utf-8") as f:
        tm = json.load(f)
    return any(lay.get("type") != "group" and lay.get("name", "").startswith("FarBG") for lay in tm["layers"])


def map_pairs():
    """{PR map id: [SNES map, dx, dy, flags]}: per PR map the pair the map table trusts most (found by chests/exits/
    doors before tiles alone, then the largest share of the layout explained)."""
    import snes_maps as SM
    best = {}
    structural = set(SM.STRUCTURAL)
    for m, ms in SM.table().items():
        if m in MAP_SKIP:
            continue
        for mt in ms:
            if mt.pr.startswith("Map_100"):
                continue
            rank = (mt.how in structural, mt.share)
            if mt.pr not in best or rank > best[mt.pr][0]:
                best[mt.pr] = (rank, m, mt.dx, mt.dy)
    paths = SM.pr_tilemaps()
    out = {}
    for row in P.Table("map").rows.values():
        b = best.get(row["map_name"])
        if b and row["map_name"] in paths:
            out[str(int(row["id"]))] = [b[1], b[2], b[3], 1 if _pr_far_bg(row["map_name"]) else 0]
    return out


def _signed(b):
    return b - 256 if b > 127 else b


def map_inputs(r, m):
    """The ROM bytes SNES map m's picture is drawn from, decoded (SnesMapBuild.Inputs): its 33 property bytes, BG1
    and BG2 layouts, both tilesets (2 KB each), the 4 graphics sets as VRAM holds them (24 KB), its 256-byte palette."""
    import snes_maps as SM
    import snes_rooms as R
    p = SM.properties(r, m)
    lk = R.look(R.graphics(r, m))
    out = bytearray(p["raw"])
    for layer, (w, h) in ((0, p["bg1_size"]), (1, p["bg2_size"])):
        idx = p["layouts"][layer]
        if idx:
            rows = SM.layout_rows(r, idx, w, h, pad=True) or []
            out += bytes(v for row in rows for v in row)
    for ts in (lk["ts1"], lk["ts2"]):
        a = int.from_bytes(r[SM.TILESET_PTRS + 3 * ts:SM.TILESET_PTRS + 3 * ts + 3], "little")
        at = SM._file_offset(SM.TILESET_BASE + a)
        out += SM.lzss(r[at:at + 0x2000]).ljust(2048, b"\0")[:2048]
    out += bytes(R.Look(r, m).vram)
    out += bytes(r[SM.US.palettes + 256 * p["palette"]:SM.US.palettes + 256 * p["palette"] + 256])
    return bytes(out)


def map_fingerprint(r, maps):
    """sha256 over each used SNES map's inputs (SnesMapBuild.Fingerprint): a ROM whose maps differ draws none."""
    import hashlib
    h = hashlib.sha256()
    for m in sorted(set(maps)):
        h.update(f"map/{m}\n".encode())
        h.update(map_inputs(r, m))
    return h.hexdigest()


def map_layers(r, m, W, H, dx, dy, bg2=True):
    """The Python twin of SnesMapBuild.Draw: (low, high) RGBA bytes, W*16 x H*16, top-down: PR cell (x, y) shows
    SNES cell (x - dx, y - dy) wrapped (the SNES's tilemaps wrap). BG2 under BG1 within a priority; colour 0 clear."""
    import snes_maps as SM
    import snes_rooms as R
    p = SM.properties(r, m)
    lk = R.look(R.graphics(r, m))
    look = R.Look(r, m)
    raw = r[SM.US.palettes + 256 * p["palette"]:SM.US.palettes + 256 * p["palette"] + 256]
    pal = [bytes(((c & 31) << 3, (c >> 5 & 31) << 3, (c >> 10 & 31) << 3, 255)) for c in
           (raw[2 * i] | raw[2 * i + 1] << 8 for i in range(128))]
    low, high = bytearray(W * H * 1024), bytearray(W * H * 1024)
    sh = (_signed(p["raw"][18]), _signed(p["raw"][19]))
    layers = []
    for layer, ts, (w, h), (sx, sy) in ((1, lk["ts2"], p["bg2_size"], sh), (0, lk["ts1"], p["bg1_size"], (0, 0))):
        if layer == 1 and not bg2:
            continue
        idx = p["layouts"][layer]
        rows = SM.layout_rows(r, idx, w, h, pad=True) if idx else None
        if rows:
            layers.append((rows, SM.tileset(r, ts), sx, sy))
    for rows, form, sx, sy in layers:
        h, w = len(rows), len(rows[0])
        for y in range(H):
            for x in range(W):
                f = form[rows[(y - dy + sy) % h][(x - dx + sx) % w]]
                for q in range(4):
                    word = f[q] | f[q + 4] << 8
                    px = look._char(word & 0x3FF)
                    dst = high if word & 0x2000 else low
                    pb = (word >> 10 & 7) * 16
                    for yy in range(8):
                        row = px[7 - yy if word & 0x8000 else yy]
                        o = ((y * 16 + 8 * (q // 2) + yy) * W * 16 + x * 16 + 8 * (q % 2)) * 4
                        for xx in range(8):
                            c = row[7 - xx if word & 0x4000 else xx]
                            if c:
                                dst[o + 4 * xx:o + 4 * xx + 4] = pal[pb + c]
    return bytes(low), bytes(high)


def map_pic(pr_id, out_png):
    """PR map pr_id's SNES picture (low under high) as the plugin draws it, sized like the PR map: a check."""
    import snes_maps as SM
    from PIL import Image
    with open(OUT, encoding="utf-8") as f:
        m, dx, dy, flags = json.load(f)["maps"][str(pr_id)]
    name = P.Table("map").rows[pr_id]["map_name"]
    with open(SM.pr_tilemaps()[name], encoding="utf-8") as f:
        tm = json.load(f)
    W, H = tm["width"], tm["height"]
    low, high = map_layers(rom(), m, W, H, dx, dy, not flags & 1)
    im = Image.new("RGBA", (W * 16, H * 16), (0, 0, 0, 255))
    im.alpha_composite(Image.frombytes("RGBA", (W * 16, H * 16), low))
    im.alpha_composite(Image.frombytes("RGBA", (W * 16, H * 16), high))
    im.save(out_png)
    print(f"{name} (id {pr_id}) = SNES map {m} at ({dx:+d}, {dy:+d}){' without BG2' if flags & 1 else ''} -> {out_png}")


def build_maps(log=print):
    """Adds the map table + its fingerprint to snes_art.json (the sprites' part untouched)."""
    r = rom()
    with open(OUT, encoding="utf-8") as f:
        out = json.load(f)
    pairs = map_pairs()
    out["maps"] = pairs
    out["map_fingerprint"] = map_fingerprint(r, [v[0] for v in pairs.values()])
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, separators=(",", ":"), sort_keys=True)
    log(f"{len(pairs)} PR maps over {len({v[0] for v in pairs.values()})} SNES maps -> {OUT}")
    return out


# --- render (Python twin of the plugin's builder) -------------------------------------------------------------------

def whole(tl, spec, poses):
    """Every tile of the frame's pose is in the sheet. A walker's pose its sheet holds only part of is not drawn
    (the frame stays the PR's, like one with no SNES pose): the townsfolk's sheets end before the tiles of raised
    hands, a bowed head or closed eyes, and Narshe's old man bowed as a pair of feet (2026-12-03, 59 frames)."""
    return all(t < len(tl) for t in poses[str(spec["pose"])]["tiles"])


def _frames(r, spec_map, sheet, pal_off, poses, specs, objects):
    import snes_charsprites as C
    at, sz = sheet
    tl = C.tiles(r[at:at + sz])
    pal = C.palette(r[pal_off:pal_off + 0x20])
    out = {}
    for n, (k, w, h) in spec_map.items():
        if not objects and not whole(tl, specs[k], poses):
            continue
        idx = frame(tl, specs[k], poses, w, h)
        out[n] = (idx, (w, h, C.rgba(idx, pal)))
    if objects:   # an object sheet: a thing per facing (a mod's NPC-art rule): each facing's fullest frame
        drawn = {n: sum(1 for row in idx for v in row if v) for n, (idx, _) in out.items()}
        for facing in ("Default", "WalkB", "WalkL", "WalkR"):
            names = [n for n in out if n.startswith(facing + "_")]
            if names:
                best = max(names, key=lambda n: drawn[n])
                for n in names:
                    out[n] = out[best]
    return {n: img for n, (idx, img) in out.items() if any(img[2][3::4])}


def art(r=None, data=None):
    """{"battle": {GROUP: {frame: rgba}}, "field": {...}, "faces": {GROUP: rgba}, "monsters": {address: (w, h, rgba)}}."""
    import snes_charsprites as C
    import snes_sprites as SS
    r = r or rom()
    data = data or json.load(open(OUT, encoding="utf-8"))
    poses, specs = data["poses"], data["specs"]
    out = {"battle": {}, "field": {}, "faces": {}, "monsters": {}}
    for kind in ("battle", "field"):
        for g, e in data[kind].items():
            out[kind][g] = _frames(r, e["frames"], e["sheet"], e["pal"], poses, specs, e.get("objects"))
    for g, e in data["faces"].items():
        out["faces"][g] = C.portrait(r[e["gfx"]:e["gfx"] + C.PORTRAIT_SIZE], r[e["pal"]:e["pal"] + 0x20])
    spr = SS.Sprites(r)
    for e in data["monsters"]:
        w, h, px, _, _ = SS.cropped(spr.sprite(e["m"]))
        out["monsters"][e["address"]] = (w, h, px)
    out["backgrounds"] = {e["address"]: background(r, e["b"]) for e in data.get("backgrounds", [])}
    return out


def fingerprint(a):
    """sha256 over every image (key, size, RGBA) in the plugin's order (SnesArtBuild.Fingerprint): battle and field
    (group, frame) sorted, the faces sorted, the monsters in the data's order."""
    import hashlib
    h = hashlib.sha256()

    def add(key, w, hh, px):
        h.update(f"{key}\n{w}x{hh}\n".encode())
        h.update(px)
    for kind in ("battle", "field"):
        for g in sorted(a[kind]):
            for n in sorted(a[kind][g]):
                add(f"{kind}/{g}/{n}", *a[kind][g][n])
    for g in sorted(a["faces"]):
        add(f"face/{g}", 40, 40, a["faces"][g])
    for addr, (w, hh, px) in a["monsters"].items():
        add(f"monster/{addr}", w, hh, px)
    for addr, px in a.get("backgrounds", {}).items():
        add(f"background/{addr}", 512, 256, px)
    return h.hexdigest()


def render(folder):
    import pr_images
    a = art()
    os.makedirs(folder, exist_ok=True)
    n = 0
    for kind in ("battle", "field"):
        for g, fr in a[kind].items():
            for name, (w, h, px) in fr.items():
                with open(os.path.join(folder, f"{kind}_{g}_{name}.png".lower()), "wb") as f:
                    f.write(pr_images.png(w, h, px))
                n += 1
    for g, px in a["faces"].items():
        with open(os.path.join(folder, f"face_{g}.png".lower()), "wb") as f:
            f.write(pr_images.png(40, 40, px))
        n += 1
    for addr, (w, h, px) in a["monsters"].items():
        with open(os.path.join(folder, f"monster_{addr.rsplit('/', 1)[1]}.png".lower()), "wb") as f:
            f.write(pr_images.png(w, h, px))
        n += 1
    print(f"{n} PNGs -> {folder}")


def sheet(out_png, scale=2):
    """PR art (left) beside the SNES art (right): a few frames per group, every portrait, every monster image."""
    from PIL import Image, ImageDraw
    import pr_atlas
    import pr_images
    a = art()
    data = json.load(open(OUT, encoding="utf-8"))
    tiles = []    # (label, pr image, snes image)
    gd = game_dir()
    for g, fr in sorted(a["field"].items()):
        path = _bundle(g.lower())
        prf = pr_atlas.frames(path) if path else {}
        for name in [n for n in ("Default_01", "WalkL_01", "WalkB_01") if n in fr][:3]:
            p = prf.get(name)
            w, h, px = fr[name]
            tiles.append((f"{g[7:]}:{name[:6]}", Image.frombytes("RGBA", p[:2], p[2]) if p else None,
                          Image.frombytes("RGBA", (w, h), px)))
    for g, px in sorted(a["faces"].items()):
        tex = pr_images.textures(pr_images.bundle_for(gd, g.lower()))
        p = next(iter(tex.values()), None)
        tiles.append((g[3:], Image.frombytes("RGBA", p[:2], p[2]) if p else None, Image.frombytes("RGBA", (40, 40), px)))
    cache = {}
    for e in data["monsters"]:
        grp = e["address"].split("/")[-2].lower()
        if grp not in cache:
            cache[grp] = pr_images.textures(pr_images.bundle_for(gd, grp))
        key = e["address"].rsplit("/", 1)[1]
        p = next((v for k, v in cache[grp].items() if k.upper() == key), None)
        w, h, px = a["monsters"][e["address"]]
        tiles.append((f"m{e['m']}", Image.frombytes("RGBA", p[:2], p[2]) if p else None, Image.frombytes("RGBA", (w, h), px)))
    cell = 0
    for _, p, s in tiles:
        cell = max(cell, s.size[0], s.size[1], *(p.size if p else (0, 0)))
    cell = min(cell, 160)
    cols = 6
    cw, ch = (2 * cell + 12) * scale, (cell + 14) * scale
    rows = (len(tiles) + cols - 1) // cols
    im = Image.new("RGBA", (cols * cw, rows * ch), (40, 40, 70, 255))
    dr = ImageDraw.Draw(im)
    for i, (label, p, s) in enumerate(tiles):
        x, y = (i % cols) * cw, (i // cols) * ch
        for j, img in enumerate((p, s)):
            if img is None:
                continue
            img = img.resize((img.size[0] * scale, img.size[1] * scale), Image.NEAREST)
            im.paste(img, (x + j * (cell + 4) * scale, y), img)
        dr.text((x, y + cell * scale + 1), label, fill=(255, 255, 0, 255))
    im.save(out_png)
    print(f"{len(tiles)} pairs -> {out_png}")


def npc_sheet(out_png, scale=3):
    """The townsfolk and objects only: the PR's standing frame beside the SNES one, labelled with the sheet/palette."""
    from PIL import Image, ImageDraw
    import pr_atlas
    a = art()
    data = json.load(open(OUT, encoding="utf-8"))
    items = []
    for g, fr in sorted(a["field"].items()):
        if g.startswith("MO_FF6_P"):
            continue
        prf = pr_atlas.frames(_bundle(g.lower()))
        n = next((n for n in ("Default_01", "Default_00", "WalkL_01") if n in fr and n in prf), None) or next(iter(fr))
        frm = data["field"][g]["from"].split(" (")[0].replace("sprite ", "s").replace("palette ", "p")
        items.append((f"{g[7:]} {frm}", prf.get(n), fr[n]))
    cw, ch, cols = 80 * scale, 50 * scale, 12
    rows = (len(items) + cols - 1) // cols
    im = Image.new("RGBA", (cols * cw, rows * ch), (70, 70, 100, 255))
    dr = ImageDraw.Draw(im)
    for i, (label, p, s) in enumerate(items):
        x, y = (i % cols) * cw, (i // cols) * ch
        for j, img in enumerate((p, s)):
            if img:
                I = Image.frombytes("RGBA", img[:2], img[2]).resize((img[0] * scale, img[1] * scale), Image.NEAREST)
                im.paste(I, (x + j * 34 * scale, y), I)
        dr.text((x, y + 33 * scale), label, fill=(255, 255, 0, 255))
    im.save(out_png)
    print(f"{len(items)} groups -> {out_png}")


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build")
    sub.add_parser("maps")
    sub.add_parser("backgrounds")
    p = sub.add_parser("mappic")
    p.add_argument("pr_map_id", type=int)
    p.add_argument("out")
    p = sub.add_parser("render")
    p.add_argument("out")
    p = sub.add_parser("sheet")
    p.add_argument("out")
    p = sub.add_parser("npcs")
    p.add_argument("out")
    a = ap.parse_args()
    if a.cmd == "build":
        build()
        build_backgrounds()
        build_maps()
    elif a.cmd == "backgrounds":
        build_backgrounds()
    elif a.cmd == "maps":
        build_maps()
    elif a.cmd == "mappic":
        map_pic(a.pr_map_id, a.out)
    elif a.cmd == "render":
        render(a.out)
    elif a.cmd == "npcs":
        npc_sheet(a.out)
    else:
        sheet(a.out)


if __name__ == "__main__":
    main()
