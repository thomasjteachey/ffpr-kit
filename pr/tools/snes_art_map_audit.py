"""Audit the field map conversions and the native layers they would replace.

Uses the extracted Pixel Remaster metadata and the existing map correspondence table.
Layout scores are evidence for finding pairs. Each enabled field layout has its own review.
"""
import argparse
import collections
import json
from pathlib import Path

from prdata import Table
from snes_maps import pr_tilemaps

ROOT = Path(__file__).resolve().parents[1]


def audit(art, paired):
    by_key = {}
    for snes_id, rows in paired.items():
        for row in rows:
            if row.get("pr_id") is not None:
                by_key[(str(row["pr_id"]), int(snes_id), row["dx"], row["dy"])] = row
    results = []
    for pr_id, (snes_id, dx, dy, flags) in sorted(art.items(), key=lambda item: int(item[0])):
        row = by_key.get((pr_id, snes_id, dx, dy))
        reasons = []
        if row is None:
            reasons.append("pair absent from source table")
        else:
            if row["how"] == "manual" and row["share"] == 0:
                reasons.append("manual pair has no layout score")
            elif row["share"] < 0.9:
                reasons.append("SNES layout share below 0.9")
            if row["share_pr"] < 0.8:
                reasons.append("PR layout share below 0.8")
            if row["coverage"] < 0.95:
                reasons.append("PR drawn-cell coverage below 0.95")
            if row.get("lookalike"):
                reasons.append("lookalike room")
            if row.get("cross"):
                reasons.append("paired across world versions")
        results.append({
            "pr_id": int(pr_id), "snes_id": snes_id, "offset": [dx, dy], "flags": flags,
            "pr_name": row["pr"] if row else None,
            "method": row["how"] if row else None,
            "share": row["share"] if row else None,
            "share_pr": row["share_pr"] if row else None,
            "coverage": row["coverage"] if row else None,
            "reasons": reasons,
        })
    return results


def native_layout(path):
    if path is None:
        return None
    tilemap = json.loads(Path(path).read_text(encoding="utf-8"))
    animated = {tileset["firstgid"] + tile["id"] for tileset in tilemap["tilesets"]
                for tile in tileset.get("tiles", []) if tile.get("animation")}
    layers = {}

    def visit(items):
        for layer in items:
            if layer["type"] == "tilelayer":
                ids = layer.get("data")
                if ids is None:
                    ids = [gid for chunk in layer.get("chunks", []) for gid in chunk["data"]]
                gids = [gid & 0x0fffffff for gid in ids]
                layers[layer["name"]] = {
                    "nonempty_cells": sum(gid != 0 for gid in gids),
                    "animated_cells": sum(gid in animated for gid in gids),
                }
            visit(layer.get("layers", []))

    visit(tilemap["layers"])
    return {"size": [tilemap["width"], tilemap["height"]], "layers": layers}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, help="write all selected rooms and review reasons as JSON")
    args = ap.parse_args()
    plugin = ROOT / "plugin/BattleOptionsPlugin"
    art = json.loads((plugin / "snes_art.json").read_text(encoding="utf-8"))["maps"]
    reviewed = json.loads((plugin / "snes_field_layouts.json").read_text(encoding="utf-8"))
    pairs = json.loads((ROOT / "data/snes_pr_maps.json").read_text(encoding="utf-8"))["maps"]
    rows = audit(art, pairs)
    table = {int(row["id"]): row["map_name"] for row in Table("map").rows.values()}
    tilemaps = pr_tilemaps()
    for row in rows:
        map_id = str(row["pr_id"])
        name = table[row["pr_id"]]
        row["pr_name"] = name
        row["native_layout"] = native_layout(tilemaps.get(name))
        entry = reviewed.get(map_id)
        row["uses_snes_field_layout"] = entry is not None and entry["source"] == art[map_id]
        row["reviewed_runtime_grid"] = [entry["width"], entry["height"]] if entry else None
        if entry and not row["uses_snes_field_layout"]:
            raise ValueError(f"{name}: reviewed source does not match current pair")
    if reviewed.keys() - art.keys():
        raise ValueError(f"Reviewed maps outside the correspondence table: {sorted(reviewed.keys() - art.keys())}")
    overworld = [{"pr_id": pr_id, "pr_name": name, "native_layout": native_layout(tilemaps.get(name)),
                  "uses_snes_field_layout": False, "reason": "overworld renderer"}
                 for pr_id, name in table.items() if name.startswith("Map_100")]
    reasons = collections.Counter(reason for row in rows for reason in row["reasons"])
    print(f"{len(rows)} selected field maps; {sum(not row['reasons'] for row in rows)} pass the layout screen; "
          f"{sum(row['uses_snes_field_layout'] for row in rows)} reviewed for replacement")
    print(f"{len(overworld)} overworld map variants use the native renderer")
    for reason, count in reasons.most_common():
        print(f"  {count:3} {reason}")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps({"fields": rows, "overworld": overworld}, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
