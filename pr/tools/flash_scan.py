"""Find screen flashes in a run's pictures (a mod's headless check flashes_scan, or any numbered shot series).

    python pr/tools/flash_scan.py <folder> [--ratio 1.6]

Pictures are named <prefix>_<n>_<tag>.png (n = order, tag = the ability cast). For each picture: the mean
luminance (0-255, Rec. 601) and the share of near-white pixels. A flash = a picture at least --ratio times as
bright as the median of its tag's pictures, or with more than 25% near-white pixels; printed per tag with the
brightest frame. Large jumps between neighbouring pictures (the photosensitivity rule of thumb: a big
luminance swing several times a second) are counted too.
"""
import argparse
import re
import statistics
from collections import defaultdict
from pathlib import Path

from PIL import Image


def stats(path):
    im = Image.open(path).convert("L")
    # the battle window band only (the menus at the bottom stay put)
    w, h = im.size
    im = im.crop((0, 0, w, int(h * 0.75)))
    hist = im.histogram()
    n = sum(hist)
    mean = sum(i * c for i, c in enumerate(hist)) / n
    white = sum(hist[220:]) / n
    return mean, white


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--ratio", type=float, default=1.6)
    a = ap.parse_args()
    rows = []
    for p in sorted(Path(a.folder).glob("*.png")):
        m = re.match(r".*_(\d+)_(\w+)\.png$", p.name)
        if not m:
            continue
        mean, white = stats(p)
        rows.append((int(m.group(1)), m.group(2), mean, white, p.name))
    rows.sort()
    by = defaultdict(list)
    for r in rows:
        by[r[1]].append(r)
    for tag, rs in by.items():
        med = statistics.median(r[2] for r in rs)
        flashes = [r for r in rs if r[2] >= med * a.ratio or r[3] > 0.25]
        swings = sum(1 for x, y in zip(rs, rs[1:]) if abs(y[2] - x[2]) >= 40)
        top = max(rs, key=lambda r: r[2])
        print(f"{tag}: {len(rs)} pictures, median {med:5.1f}, brightest {top[2]:5.1f} (white {top[3]:.0%}) {top[4]}; "
              f"flash frames {len(flashes)}, swings >= 40: {swings}")


if __name__ == "__main__":
    main()
