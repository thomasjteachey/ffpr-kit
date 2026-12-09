"""Find field walking cycles lost when Battle Options replaces PR atlases.

Compare every bundled FF4/5/6 field atlas with the game's own frame names and
pixels. A walking cycle present in the game must stay complete and distinct in
the SNES art pack. This catches accidental still-pose copies such as Maduin's.

A walk's two strides must also step with different legs where the game's do: the
same leg twice reads as a limp (FF6's SNES poses 0/2 and 3/5 share their feet;
Sabin, 2026-12-02). The flying dragons (FLAPPING) flap their wings instead and keep
the SNES's strides (tools/snes_art.py stride_overrides).

A stride is never another one mirrored above the leg row: a face is not its own
mirror, and Sabin's brow swapped sides at every other step (2026-12-03).

    python tools/audit_bo_motion.py [ff6=FOLDER ...]     (a pack folder other than build/<PACKS>)
"""
import hashlib
import json
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image

import pr_atlas
from prkit import games


ROOT = Path(__file__).resolve().parents[1]
PACKS = {"ff4": "snes_art_bundle_ff4", "ff5": "snes_art_bundle_ff5", "ff6": "snes_art_bundle"}
FACINGS = ("Default", "WalkB", "WalkL", "WalkR")


def digest(raw):
    return hashlib.sha256(raw).digest()


FLAPPING = ("MO_FF6_N054_",)   # dragons: the SNES strides differ in the wings, not the tail
STAND = {"Default": "Default_01", "WalkB": "WalkB_00", "WalkL": "WalkL_01", "WalkR": "WalkR_01"}


def _frame32(rgba, w, h):
    """bottom-centred in 32x32, as the pivot (0.5, 0) places it."""
    a = np.frombuffer(bytes(rgba), np.uint8).reshape(h, w, 4)[:32, :32]
    out = np.zeros((32, 32, 4), np.uint8)
    x0 = (32 - a.shape[1]) // 2
    out[32 - a.shape[0]:, x0:x0 + a.shape[1]] = a
    return out


def _legs_differ(a, b):
    """share of the figure's bottom 8 rows (an SNES sprite's feet tiles) that differs between two frames."""
    m = (a[..., 3] > 0) | (b[..., 3] > 0)
    ys = np.where(m.any(1))[0]
    if not len(ys):
        return 0.0
    cut = ys[-1] - 7
    a, b, m = a[cut:], b[cut:], m[cut:]
    ma, mb = a[..., 3] > 0, b[..., 3] > 0
    d = (ma != mb) | (ma & mb & (np.abs(a[..., :3].astype(int) - b[..., :3]).sum(-1) > 24))
    return d.sum() / max(m.sum(), 1)


SECOND = {"Default_02": 2, "WalkB_02": 5}    # FF6: a walk's second stride and the SNES pose it is


def face_flips(rom, source, group, entries, image):
    """FF6: the frames of a walker's second strides that are not the SNES's own pose above the leg row
    (the lowest 8 rows, which stride_overrides may mirror)."""
    import snes_art
    import snes_charsprites as C
    spec = source["field"][group]
    if spec.get("objects"):
        return []
    at, size = spec["sheet"]
    tiles = C.tiles(rom[at:at + size])
    palette = C.palette(rom[spec["pal"]:spec["pal"] + 0x20])
    wrong = []
    for name, pose in SECOND.items():
        if name not in entries or name not in spec["frames"]:
            continue
        if max(source["poses"][str(pose)]["tiles"]) >= len(tiles):
            continue
        _, w, h = spec["frames"][name]
        want = np.frombuffer(bytes(C.rgba(snes_art.frame(tiles, {"pose": pose}, source["poses"], w, h), palette)),
                             np.uint8).reshape(h, w, 4)
        x, y, wide, high = entries[name]["rect"]
        have = np.asarray(image(entries[name]["png"]).crop((x, y, x + wide, y + high)))
        if have.shape != want.shape or not np.array_equal(have[:h - 8], want[:h - 8]):
            wrong.append(name)
    return wrong


def limping(facing, names, native, art):
    """the two strides plant the same leg where the game's own strides don't"""
    if len(names) == 3:
        if STAND[facing] not in names:
            return False
        a, b = [n for n in names if n != STAND[facing]]
    elif len(names) == 2:
        a, b = names
    else:
        return False
    game = _legs_differ(_frame32(*native[a][2:3], *native[a][:2]), _frame32(*native[b][2:3], *native[b][:2]))
    return game > 0.15 and _legs_differ(art[a], art[b]) < 0.05


def audit(game, folder):
    atlases = json.loads((folder / "art.json").read_text(encoding="utf-8"))["atlases"]
    base = Path(games.get(game).bundles)
    problems = []
    source_limited = []
    checked = 0
    source = None
    rom = None
    if game == "ff6":
        import snes_art
        from prdata import VANILLA_ROM
        path = Path(os.environ.get("FF6_VANILLA_ROM", VANILLA_ROM))
        if path.exists():
            rom = snes_art.rom() if not os.environ.get("FF6_VANILLA_ROM") else path.read_bytes()
            source_path = folder / "source_map.json"
            if not source_path.is_file():
                source_path = ROOT / "plugin/BattleOptionsPlugin/snes_art.json"
            source = json.loads(source_path.read_text(encoding="utf-8"))
    for group, entries in sorted(atlases.items()):
        native_bundle = list(base.glob(f"{group.lower()}_assets_all_*.bundle"))
        if len(native_bundle) != 1:
            problems.append(f"{group}: expected one native atlas, found {len(native_bundle)}")
            continue
        native = pr_atlas.frames(str(native_bundle[0]))
        pngs = {}

        def image(file):
            if file not in pngs:
                with (folder / file).open("rb") as stream:
                    pngs[file] = Image.open(stream).convert("RGBA")
            return pngs[file]

        if source is not None and group in source["field"]:
            for name in face_flips(rom, source, group, entries, image):
                problems.append(f"{group}/{name}: not the SNES's own second stride above the leg row (a mirrored face swaps sides)")
        for facing in FACINGS:
            names = sorted(
                n for n, (_, _, rgba) in native.items()
                if n.startswith(facing + "_") and n[-2:].isdigit() and any(rgba[3::4])
            )
            if len(names) < 2 or len({digest(native[n][2]) for n in names}) < 2:
                continue
            missing = [n for n in names if n not in entries]
            if missing:
                problems.append(f"{group}/{facing}: missing {','.join(missing)}")
                continue
            art = []
            crops = {}
            for name in names:
                entry = entries[name]
                file = entry["png"]
                if file not in pngs:
                    with (folder / file).open("rb") as stream:
                        pngs[file] = Image.open(stream).convert("RGBA")
                x, y, w, h = entry["rect"]
                crop = pngs[file].crop((x, y, x + w, y + h))
                art.append(digest(crop.tobytes()))
                crops[name] = _frame32(crop.tobytes(), w, h)
            if not group.startswith(FLAPPING) and limping(facing, names, native, crops):
                problems.append(f"{group}/{facing}: both strides step with the same leg")
            art_count = len(set(art))
            native_count = len(set(digest(native[n][2]) for n in names))
            if art_count < native_count:
                note = f"{group}/{facing}: {art_count} distinct SNES frames for {native_count} native frames"
                if source is not None and group in source["field"]:
                    spec = source["field"][group]
                    raw = snes_art._frames(rom, spec["frames"], spec["sheet"], spec["pal"],
                                           source["poses"], source["specs"], False)
                    raw_count = len({digest(raw[n][2]) for n in names if n in raw})
                    if art_count == raw_count:
                        source_limited.append(note)
                    else:
                        problems.append(note + f"; raw SNES sheet has {raw_count}")
                else:
                    problems.append(note)
            checked += 1
    print(f"{game}: checked {checked} moving cycles in {len(atlases)} atlases; "
          f"{len(problems)} lost cycles, {len(source_limited)} source-limited cycles")
    for problem in problems[:40]:
        print("  " + problem)
    if len(problems) > 40:
        print(f"  ... and {len(problems) - 40} more")
    if "--details" in sys.argv:
        for note in source_limited:
            print("  source-limited: " + note)
    return len(problems)


if __name__ == "__main__":
    folders = dict(arg.split("=", 1) for arg in sys.argv[1:] if "=" in arg)
    results = [audit(g, Path(folders[g]) if g in folders else ROOT / "build" / pack) for g, pack in PACKS.items()]
    raise SystemExit(int(any(results)))
