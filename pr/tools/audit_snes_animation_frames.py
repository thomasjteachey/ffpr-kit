"""Audit Battle Options' field and battle animation replacements against Pixel Remaster.

Reads the original game bundles and either installed art packs or built release
ZIPs. Definite mapping, transparency and walking errors fail the release check.
Silhouette differences are reported for visual review.
"""

import argparse
import json
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

import audit_bo_motion
import pr_atlas
import pr_images
import snes_art_45
import snes_charsprites
from prkit.games import get

GAMES = (4, 5, 6)


def art_folder(game):
    return "snes_art" if game == 6 else f"snes_art_ff{game}"


def release_paths(dist, version):
    return {
        game: Path(dist) / f"BattleOptions-{f'FF{game}-' if game != 6 else ''}PR-{version}.zip"
        for game in GAMES
    }


def overlap(original, replacement, radius=4):
    """Best alpha-mask IoU after a small translation, plus replacement area ratio."""
    ao, bo = original.getchannel("A"), replacement.getchannel("A")
    if ao.getbbox() is None or bo.getbbox() is None:
        return 0.0, 0.0
    # PR atlases trim transparent margins; the replacement stores a full frame.
    # Compare their opaque bounds, then keep the raw area ratio as a separate cue.
    area_ratio = np.count_nonzero(np.asarray(bo)) / np.count_nonzero(np.asarray(ao))
    a = np.asarray(ao.crop(ao.getbbox()).resize((32, 32), Image.Resampling.NEAREST)) > 0
    b = np.asarray(bo.crop(bo.getbbox()).resize((32, 32), Image.Resampling.NEAREST)) > 0
    h, w = a.shape
    best = 0.0
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            aa = a[max(0, dy):min(h, h + dy), max(0, dx):min(w, w + dx)]
            bb = b[max(0, -dy):min(h, h - dy), max(0, -dx):min(w, w - dx)]
            inter = np.count_nonzero(aa & bb)
            union = np.count_nonzero(a) + np.count_nonzero(b) - inter
            best = max(best, inter / union)
    return best, area_ratio


def audit(game, folder=None):
    pr_game = get(f"ff{game}")
    if folder is None:
        folder = Path(pr_game.install) / "BepInEx" / "BattleOptions" / art_folder(game)
    art = json.loads((folder / "art.json").read_text(encoding="utf-8"))
    base = Path(pr_game.bundles)
    if not base.is_dir():
        raise ValueError(f"Pixel Remaster bundles are unavailable at {base}")
    pngs = {}
    field, battle, problems = [], [], []
    sprites, atlases = art["sprites"], art["atlases"]

    def score(group, name, original, entry, frames):
        key = f"{group}/{name}"
        if original is None:
            problems.append(f"missing native frame: {key}")
            return
        w, h, rgba = original
        original = Image.frombytes("RGBA", (w, h), rgba)
        png = entry["png"]
        if png not in pngs:
            with (folder / png).open("rb") as stream:
                pngs[png] = Image.open(stream).convert("RGBA")
        image = pngs[png]
        x, y, w, h = entry["rect"]
        if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > image.width or y + h > image.height:
            problems.append(f"frame outside replacement PNG: {key}")
            return
        replacement = image.crop((x, y, x + w, y + h))
        if original.getchannel("A").getbbox() is None:
            problems.append(f"override of transparent native frame: {key}")
        if replacement.getchannel("A").getbbox() is None:
            problems.append(f"transparent replacement frame: {key}")
        iou, ratio = overlap(original, replacement)
        frames.append((iou, ratio, group, name))

    if game == 4:
        sources = json.loads((folder / "source_map.json").read_text(encoding="utf-8"))
        # Independent visual ground truth for the fourteen PR party slots.
        expected = (0, 1, 5, 2, 10, 3, 4, 6, 7, 8, 12, 13, 9, 11)
        for group, frames in atlases.items():
            if not group.startswith("MO_FF4_P"):
                continue
            character = expected[int(group[8:11]) - 1]
            for name in frames:
                actual = sources["atlases"].get(f"{group}/{name}", {}).get("snes_character")
                if actual != character:
                    problems.append(f"wrong character: {group}/{name}: {actual} != {character}")
        for address in sprites:
            group = address.rsplit("/", 2)[1]
            if not group.startswith(("BC_FF4_P", "FA_FF4_P")):
                continue
            character = expected[int(group.split("_P")[-1][:3]) - 1]
            if sources["sprites"].get(address, {}).get("snes_character") != character:
                problems.append(f"wrong character: {address}")
    for group, frames in atlases.items():
        path = next(base.glob(f"{group.lower()}_assets_all_*.bundle"), None)
        if not path:
            problems.append(f"missing native atlas: {group}")
            continue
        if not frames:
            problems.append(f"empty replacement atlas: {group}")
        native = pr_atlas.frames(str(path))
        for name, entry in frames.items():
            supported = (snes_charsprites.spec_for(name, fallback=False) is not None if game == 6
                         else name in snes_art_45.FIELD_FRAMES)
            if not supported:
                problems.append(f"unsupported field pose: {group}/{name}")
            score(group, name, native.get(name), entry, field)
    native_battle = {}
    for address, entry in sprites.items():
        if "/Chara/Battle/" not in address:
            continue
        group, name = address.rsplit("/", 2)[1:]
        if group not in native_battle:
            path = next(base.glob(f"{group.lower()}_assets_all_*.bundle"), None)
            native_battle[group] = pr_images.textures(str(path)) if path else {}
        if game != 6 and name not in snes_art_45.BATTLE_FRAMES:
            problems.append(f"unsupported battle pose: {group}/{name}")
        score(group, name, native_battle[group].get(name), entry, battle)
    return sorted(field), sorted(battle), problems


def report(game, folder=None, limit=25):
    field, battle, problems = audit(game, folder)
    for kind, scored in (("field", field), ("battle", battle)):
        flagged = [x for x in scored if x[0] < 0.5]
        print(f"FF{game} {kind}: {len(scored)} frames, {len(flagged)} silhouette outliers")
        for iou, ratio, group, name in flagged[:limit]:
            print(f"  {iou:.2f} IoU, {ratio:.2f} area  {group}/{name}")
        problems.extend(f"{kind} silhouette: {group}/{name} ({iou:.2f} IoU)"
                        for iou, ratio, group, name in flagged)
        if not scored:
            problems.append(f"no {kind} frames checked")
    for problem in problems[:limit]:
        print(f"  ERROR: {problem}")
    if len(problems) > limit:
        print(f"  ... and {len(problems) - limit} more errors")
    return len(problems)


def audit_archive(game, path, limit=25):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError("ZIP contains duplicate entries")
        corrupt = archive.testzip()
        if corrupt:
            raise ValueError(f"corrupt ZIP member: {corrupt}")
        folder = zipfile.Path(archive, f"BepInEx/BattleOptions/{art_folder(game)}/")
        art = json.loads((folder / "art.json").read_text(encoding="utf-8"))
        entries = list(art["sprites"].values())
        entries.extend(entry for atlas in art["atlases"].values() for entry in atlas.values())
        required = {"source_map.json", "tile_atlases.bin"} | {entry["png"] for entry in entries}
        absent = sorted(name for name in required if not (folder / name).is_file())
        if absent:
            raise ValueError(f"{len(absent)} missing art pack members: {', '.join(absent[:5])}")
        errors = report(game, folder, limit)
        if not errors:
            errors += audit_bo_motion.audit(f"ff{game}", folder)
        return errors


def audit_release(paths, limit=25):
    failed = False
    for game, path in paths.items():
        try:
            errors = audit_archive(game, path, limit)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
            print(f"FF{game} release audit: FAIL ({exc})")
            failed = True
        else:
            print(f"FF{game} release audit: {'FAIL' if errors else 'PASS'}")
            failed = failed or bool(errors)
    return not failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game", type=int, choices=GAMES, action="append")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--folder", type=Path, help="art-pack folder to audit (one game only)")
    source.add_argument("--release", help="audit release ZIPs for this version")
    parser.add_argument("--dist", type=Path, default=Path(__file__).resolve().parents[1] / "build" / "dist",
                        help="folder containing release ZIPs")
    parser.add_argument("--limit", type=int, default=25)
    args = parser.parse_args()
    games = args.game or GAMES
    if args.folder and len(games) != 1:
        parser.error("--folder requires exactly one --game")
    if args.release:
        paths = release_paths(args.dist, args.release)
        return int(not audit_release({game: paths[game] for game in games}, args.limit))
    errors = [report(game, args.folder, args.limit) for game in games]
    return int(any(errors))


if __name__ == "__main__":
    raise SystemExit(main())
