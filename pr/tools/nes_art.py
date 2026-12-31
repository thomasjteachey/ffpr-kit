"""The NES sprites of FF I-III as Extra Options art packs (NES Party Sprites / NES Enemy Sprites).

    python tools/nes_art.py 1 --out build/nes/art/ff1 [--check <a reference pack folder>]

Every picture is drawn from the NES ROM on this machine (tools/nes_ff<N>.py) and shipped as PNGs:
players never need a ROM. The pack is what plugin/BattleOptionsPlugin/NesArtPack.cs reads from
BepInEx/BattleOptions/nes_art_ff<N>: art.json {"game", "sprites": {address: {png, rect, pivot}},
"atlases": {atlas: {frame: {png, rect, pivot}}}} beside the PNGs. Frame sizes, pivots and which
assets exist come from the Pixel Remaster's own bundles (tools/nes_pr.py); a frame the NES game has
no picture for is left out, so the remaster's own stays.

--check compares each picture's outline with a reference pack's (same asset, same frame): a low
score points at a wrong pose or a monster in the wrong place without looking at every one.
"""

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

import nes_pr

ASSETS = nes_pr.ASSETS

# Pixel Remaster battle pose -> NES pose (party_battle's names), per game.
BATTLE = {
    1: {"Default_00": "stand", "Ready_00": "walk", "SkillReady_00": "cheer", "SkillReady_01": "stand",
        "LeftAttack_00": "attack0", "LeftAttack_01": "attack1", "RightAttack_00": "attack0", "RightAttack_01": "attack1",
        "Damage_00": "stand", "Dying_00": "crouch", "Down_00": "dead", "Win_00": "cheer"},
}
# Pixel Remaster field frame -> NES facing frame (player_frames / object_frames names).
FIELD = {"Default_00": "down0", "Default_01": "down1", "WalkB_00": "up0", "WalkB_01": "up1",
         "WalkL_00": "left0", "WalkL_01": "left1", "LookDown_00": "down0", "LookLeft_00": "left0", "StandB_00": "up0",
         "RightHandUp_00": "down0", "RightHandUp_01": "down1", "HandUp_00": "down0", "HandUp_01": "down1"}


def place(image, width, height, pivot):
    """An NES picture on a frame's canvas: its bottom middle on the frame's pivot. The canvas grows
    (keeping the pivot's place) when the picture is larger than the frame."""
    image = Image.fromarray(np.ascontiguousarray(image), "RGBA")
    px, py = pivot
    left = max(int(round(width * px)), (image.width + 1) // 2)
    right = max(width - int(round(width * px)), image.width // 2)
    below = int(round(height * py))
    above = max(height - below, image.height)
    canvas = Image.new("RGBA", (left + right, above + below))
    canvas.alpha_composite(image, (left - (image.width + 1) // 2, above - image.height))
    return canvas, [left / canvas.width, below / canvas.height]


PINHOLE = 8


def _region(wall, start):
    """The cells reached from start, sideways and up and down, without crossing the wall; from (0, 0) the
    whole edge counts as reached."""
    grown = np.pad(wall, 1) if start == (0, 0) else np.pad(wall, 1, constant_values=True)
    reached = np.zeros_like(grown)
    stack = [(0, 0) if start == (0, 0) else (start[0] + 1, start[1] + 1)]
    while stack:
        y, x = stack.pop()
        if 0 <= y < grown.shape[0] and 0 <= x < grown.shape[1] and not grown[y, x] and not reached[y, x]:
            reached[y, x] = True
            stack += [(y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)]
    return reached[1:-1, 1:-1]


def on_black(image):
    """A battle picture as the NES shows it: on black. Its colour 0 is see-through in the ROM and the
    battle screen behind it is always black, so faces, eyes and the gaps between limbs are black there.
    The pixels that are see-through but touch the picture, and those it encloses, are drawn black, with
    a margin of one pixel so the edge has room; the rest stays see-through for the remaster's backgrounds.
    A gap of up to PINHOLE pixels that only this outline closes (a Black Mage's collar, a cape: 50 of
    FF III's 411 battle poses) is black too; a larger one (a monster's wing or tail) stays open."""
    image = np.ascontiguousarray(image)
    padded = np.zeros((image.shape[0] + 2, image.shape[1] + 2, 4), np.uint8)
    padded[1:-1, 1:-1] = image
    solid = padded[..., 3] > 0
    near = np.zeros_like(solid)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            near |= np.roll(np.roll(solid, dy, 0), dx, 1)
    outside = _region(solid, (0, 0))
    black = ~solid & (near | ~outside)
    closed = solid | black
    rest = ~closed & ~_region(closed, (0, 0))
    while rest.any():
        gap = _region(~rest, tuple(np.argwhere(rest)[0]))
        if gap.sum() <= PINHOLE:
            black |= gap
        rest &= ~gap
    padded[black] = (0, 0, 0, 255)
    return padded


class Pack:
    def __init__(self, game, out):
        self.game, self.out = game, Path(out)
        self.sprites, self.atlases, self.sources = {}, {}, {}
        self.out.mkdir(parents=True, exist_ok=True)

    def sprite(self, address, png, image, pivot, source):
        image.save(self.out / png)
        self.sprites[address] = {"png": png, "rect": [0, 0, image.width, image.height], "pivot": list(pivot), "preload": True}
        self.sources[address] = source

    def atlas(self, name, frames, source):
        """frames: {frame name: (picture, pivot)}, all drawn into one sheet."""
        if not frames:
            return
        items = sorted(frames.items())
        wide = max(picture.width for _, (picture, _) in items)
        high = max(picture.height for _, (picture, _) in items)
        columns = 8
        sheet = Image.new("RGBA", (columns * wide, ((len(items) + columns - 1) // columns) * high))
        png = f"f_{name.lower()}.png"
        entries = {}
        for n, (frame, (picture, pivot)) in enumerate(items):
            x, y = (n % columns) * wide, (n // columns) * high
            sheet.alpha_composite(picture, (x, y))
            entries[frame] = {"png": png, "rect": [x, y, picture.width, picture.height], "pivot": list(pivot)}
        sheet.save(self.out / png)
        self.atlases[name.upper()] = entries
        self.sources[name.upper()] = source

    def save(self):
        art = {"game": f"ff{self.game}", "sprites": self.sprites, "atlases": self.atlases}
        (self.out / "art.json").write_text(json.dumps(art, separators=(",", ":"), sort_keys=True), encoding="utf-8")
        (self.out / "source_map.json").write_text(json.dumps(self.sources, indent=1, sort_keys=True), encoding="utf-8")
        frames = sum(len(entries) for entries in self.atlases.values())
        print(f"{self.out}: {len(self.sprites)} sprites, {len(self.atlases)} field atlases ({frames} frames)")


def battle_party(pack, reader, group, who, poses):
    import snes_art
    path = nes_pr.bundle(pack.game, group)
    if path is None:
        return
    pictures = reader.party_battle(who)
    for name, (width, height, pivot) in sorted(snes_art._sprite_rects(str(path)).items()):
        pose = poses.get(name)
        if pose is None or pose not in pictures:
            continue
        image, pivot = place(on_black(pictures[pose]), width, height, pivot)
        pack.sprite(f"{ASSETS}Chara/Battle/{group.upper()}/{name}", f"b_{group}_{name}.png".lower(), image, pivot,
                    {"kind": "party_battle", "nes": who, "pose": pose})


def field_atlas(pack, group, pictures, source, frames=FIELD):
    """A map character's atlas from an NES set of facing frames."""
    import pr_atlas
    path = nes_pr.bundle(pack.game, group)
    if path is None:
        return
    made = {}
    for name, info in pr_atlas.sprites(str(path)).items():
        pose = frames.get(name)
        if pose is None or pose not in pictures:
            continue
        made[name] = place(pictures[pose], info["rect"][2], info["rect"][3], info["pivot"])
    pack.atlas(group, made, source)


def monsters(pack, reader, nes_id):
    """Every monster asset from the NES enemy its master row names. nes_id(row) -> the NES enemy number or None."""
    import snes_art
    enemies = reader.enemies()
    assets = {row["id"]: row for row in nes_pr.master(pack.game, "monster_asset")}
    rects, clash = {}, []
    for row in nes_pr.master(pack.game, "monster"):
        asset = assets.get(row["monster_asset_id"])
        number = nes_id(row)
        if asset is None or number is None or number not in enemies:
            continue
        group, variant = asset["group_name"].upper(), asset["asset_name"].upper()
        name = f"{group}_{variant}"
        address = f"{ASSETS}Battle/Monster/{group}/{name}"
        if address in pack.sprites:
            if pack.sources[address]["nes"] != number and not np.array_equal(
                    enemies[number].image, enemies[pack.sources[address]["nes"]].image):
                clash.append((name, pack.sources[address]["nes"], number))
            continue
        if group not in rects:
            path = nes_pr.bundle(pack.game, group)
            rects[group] = snes_art._sprite_rects(str(path)) if path else {}
        frame = rects[group].get(name)
        if frame is None:
            continue
        image, pivot = place(on_black(enemies[number].image), frame[0], frame[1], frame[2])
        pack.sprite(address, f"m_{name.lower()}.png", image, pivot,
                    {"kind": "enemy", "nes": number, "name": enemies[number].name})
        shadow = f"{group}_Shadow"
        if shadow in rects[group] and f"{ASSETS}Battle/Monster/{group}/{shadow}" not in pack.sprites:
            # the remaster's drop shadow has its own monster's outline; the NES drew none
            blank = Image.new("RGBA", image.size)
            pack.sprite(f"{ASSETS}Battle/Monster/{group}/{shadow}", f"m_{shadow.lower()}.png", blank, pivot,
                        {"kind": "enemy_shadow", "nes": number})
    if clash:
        print(f"monster assets shared by different NES pictures: {clash}")


def ff1(pack):
    import nes_ff1
    reader = nes_ff1.Game()
    # jobs 1-12 are the NES classes 0-11 in the same order (Fighter ... Black Wizard)
    for job in range(1, 13):
        battle_party(pack, reader, f"bc_ff1_p{job:03d}", job - 1, BATTLE[1])
        field_atlas(pack, f"mo_ff1_p{job:03d}_c00", reader.player_frames(job - 1), {"kind": "party_field", "nes": job - 1})
    # monster ids 1-128 are the NES enemies 0-127 in the ROM's order
    monsters(pack, reader, lambda row: int(row["id"]) - 1 if int(row["id"]) <= 128 else None)
    import nes_art_ff1; nes_art_ff1.build(pack, reader)
    return reader


def outline(path, box=None):
    image = np.array(Image.open(path).convert("RGBA"))
    if box:
        x, y, w, h = box
        image = image[y:y + h, x:x + w]
    return image[..., 3] > 32


def overlap(mine, theirs):
    """The best share of two outlines that coincide (intersection over union), sliding one over the other by a few pixels."""
    best = 0.0
    h = max(mine.shape[0], theirs.shape[0]) + 8
    w = max(mine.shape[1], theirs.shape[1]) + 8
    a = np.zeros((h, w), bool)
    a[h - 4 - mine.shape[0]:h - 4, (w - mine.shape[1]) // 2:(w - mine.shape[1]) // 2 + mine.shape[1]] = mine
    for dy in range(-4, 5):
        for dx in range(-4, 5):
            b = np.zeros((h, w), bool)
            top, left = h - 4 - theirs.shape[0] + dy, (w - theirs.shape[1]) // 2 + dx
            b[top:top + theirs.shape[0], left:left + theirs.shape[1]] = theirs
            union = (a | b).sum()
            if union:
                best = max(best, (a & b).sum() / union)
    return best


def check(pack, reference):
    """Each picture's outline against a reference pack's for the same asset."""
    reference = Path(reference)
    theirs = json.loads((reference / "art.json").read_text(encoding="utf-8"))
    rows = []
    for address, entry in pack.sprites.items():
        other = theirs.get("sprites", {}).get(address)
        if other and pack.sources[address]["kind"] != "enemy_shadow":
            rows.append((overlap(outline(pack.out / entry["png"]), outline(reference / other["png"], other["rect"])),
                         pack.sources[address]["kind"], address.split("/")[-2] + "/" + address.split("/")[-1]))
    for name, frames in pack.atlases.items():
        for frame, entry in frames.items():
            other = theirs.get("atlases", {}).get(name, {}).get(frame)
            if other:
                rows.append((overlap(outline(pack.out / entry["png"], entry["rect"]), outline(reference / other["png"], other["rect"])),
                             pack.sources[name]["kind"], f"{name}/{frame}"))
    kinds = sorted({kind for _, kind, _ in rows})
    for kind in kinds:
        scores = sorted(row for row in rows if row[1] == kind)
        values = [score for score, _, _ in scores]
        print(f"check {kind}: {len(values)} compared, median {np.median(values):.2f}, under 0.5: {sum(v < .5 for v in values)}")
        for score, _, name in scores[:8]:
            if score < .5:
                print(f"   {score:.2f} {name}")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("game", type=int, choices=(1, 2, 3))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--check", type=Path, help="a reference pack folder (art.json + PNGs) to compare outlines with")
    args = parser.parse_args()
    pack = Pack(args.game, args.out)
    if args.game == 1:
        ff1(pack)
    else:
        # FF II and III have a module each: tools/nes_art_ff2.py, tools/nes_art_ff3.py, build(pack)
        import importlib
        importlib.import_module(f"nes_art_ff{args.game}").build(pack)
    pack.save()
    if args.check:
        check(pack, args.check)


if __name__ == "__main__":
    main()
