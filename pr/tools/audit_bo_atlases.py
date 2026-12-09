"""Check every bundled Battle Options field atlas for readable, in-bounds frames.

Run after building the three SNES art bundles. FF6's ROM source includes blank poses
that are intentionally absent from the drawn bundle; report those partial atlases.
"""
import json
from pathlib import Path

import pr_atlas
from prkit import games


ROOT = Path(__file__).resolve().parents[1]
PACKS = {"ff4": "snes_art_bundle_ff4", "ff5": "snes_art_bundle_ff5", "ff6": "snes_art_bundle"}


def png_size(path):
    head = path.read_bytes()[:24]
    if len(head) != 24 or head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        raise ValueError(f"{path}: invalid PNG header")
    return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")


def audit(game, folder):
    data = json.loads((folder / "art.json").read_text(encoding="utf-8"))
    atlases = data["atlases"]
    sizes = {}
    frames = 0
    for atlas, entries in atlases.items():
        if not entries:
            raise ValueError(f"{game} {atlas}: empty atlas")
        for name, entry in entries.items():
            file = folder / entry["png"]
            if file not in sizes:
                sizes[file] = png_size(file)
            width, height = sizes[file]
            x, y, w, h = entry["rect"]
            if min(x, y) < 0 or min(w, h) <= 0 or x + w > width or y + h > height:
                raise ValueError(f"{game} {atlas}/{name}: {entry['rect']} outside {file.name} {width}x{height}")
            frames += 1
    partial = 0
    native_base = Path(games.get(game).bundles)
    native_partial = 0
    for atlas, entries in atlases.items():
        bundles = list(native_base.glob(f"{atlas.lower()}_assets_all_*.bundle"))
        if len(bundles) != 1:
            raise ValueError(f"{game} {atlas}: expected one native bundle, got {len(bundles)}")
        native = set(pr_atlas.sprites(str(bundles[0])))
        replacement = set(entries)
        if not replacement <= native:
            raise ValueError(f"{game} {atlas}: frames absent from native atlas {sorted(replacement - native)}")
        if replacement != native:
            native_partial += 1
    if game == "ff6":
        source = json.loads((ROOT / "plugin/BattleOptionsPlugin/snes_art.json").read_text(encoding="utf-8"))["field"]
        for atlas, spec in source.items():
            actual = set(atlases.get(atlas, {}))
            expected = set(spec["frames"])
            if not actual <= expected:
                raise ValueError(f"ff6 {atlas}: unexpected frames {sorted(actual - expected)}")
            if actual != expected:
                partial += 1
    print(f"{game}: {len(atlases)} atlases, {frames} frames, {len(sizes)} PNGs, "
          f"{native_partial} partial native atlases, {partial} partial FF6 source atlases: PASS")


if __name__ == "__main__":
    for game, name in PACKS.items():
        audit(game, ROOT / "build" / name)
