"""What SNES Tiles shows, room by room: python tools/snes_tile_report.py DIR [--csv FILE]

DIR holds ff4, ff5 and ff6, each with the tile_parity.json that snes_tile_retile.py writes.
Prints each game's totals over the cells that show something (rooms by their share of SNES
tiles, kept cells by reason) and, with --csv, writes one row per room: the rooms with the most
Pixel Remaster cells left first. World maps (and the scenes on them) are counted apart from the
rooms: a world is 65,536 cells, as many as a hundred rooms. Their cells that an event changes are
"scripted" in the plan and drawn in place (`staged`): `events` says how many, and how many of them
show SNES tiles in both of their states, in one, in none.
"""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path

SNES = ("exact", "usual")
WORLD = 0x8000      # snes_tile_sources.WORLD: a SNES world map's number starts here
BANDS = ((95, "95 % or more"), (80, "80 to 95 %"), (0.0001, "under 80 %"), (0, "all PR"))


def rooms(folder, game):
    """One row per room that shows something."""
    report = json.loads((folder / f"ff{game}" / "tile_parity.json").read_text(encoding="utf-8"))
    for room in report["maps"]:
        plan = room.get("plan_shown") or {}
        shown = sum(plan.values())
        if not shown:
            continue
        snes = sum(plan.get(kind, 0) for kind in SNES)
        kept = {kind.removeprefix("kept: "): count for kind, count in plan.items() if kind not in SNES}
        yield {"game": game, "map": room["map"], "id": room["id"], "status": room.get("status") or "",
               "snes_map": room.get("snes", ""), "shown": shown, "snes": snes, "pr": shown - snes,
               "percent": round(100 * snes / shown, 1), "kept": kept,
               "world": isinstance(room.get("snes"), int) and room["snes"] >= WORLD,
               "staged": room.get("staged") or {}}, report


def summary(rows):
    shown, snes = sum(row["shown"] for row in rows), sum(row["snes"] for row in rows)
    bands = Counter(next(label for least, label in BANDS if row["percent"] >= least) for row in rows)
    kept = Counter()
    for row in rows:
        kept.update(row["kept"])
    return {"rooms": len(rows), "shown": shown, "snes": snes, "percent": round(100 * snes / shown, 1),
            "bands": {label: bands[label] for _, label in BANDS}, "kept": dict(kept.most_common())}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--csv", type=Path)
    args = parser.parse_args()
    everything = []
    for game in (4, 5, 6):
        found = list(rooms(args.folder, game))
        everything += [row for row, _ in found]
        worlds = [row for row, _ in found if row["world"]]
        rows = [row for row, _ in found if not row["world"]]
        total = summary(rows)
        report = found[0][1]
        if worlds:
            world = summary(worlds)
            staged = [row["staged"] for row in worlds if row["staged"]]
            cells, both, one = (sum(item.get(key, 0) for item in staged) for key in ("cells", "both", "one"))
            print(f"FF{game} world maps: {world['rooms']} maps, {world['snes']} of {world['shown']} cells SNES ({world['percent']} %); "
                  f"events {cells} cells: both states SNES {both}, one {one}, none {cells - both - one}")
            print("  kept: " + ", ".join(f"{kind} {count}" for kind, count in world["kept"].items()))
        print(f"FF{game}: {total['rooms']} rooms, {total['snes']} of {total['shown']} cells SNES ({total['percent']} %)")
        print("  rooms: " + ", ".join(f"{count} {label}" for label, count in total["bands"].items()))
        print("  kept: " + ", ".join(f"{kind} {count}" for kind, count in total["kept"].items()))
        print(f"  of cells whose SNES tile is known for sure: {report['totals']['same_of_known']} % show it; "
              f"dressing {report['dressing']}")
    if args.csv:
        kinds = sorted({kind for row in everything for kind in row["kept"]})
        with args.csv.open("w", newline="\n", encoding="utf-8") as file:
            out = csv.writer(file, lineterminator="\n")
            out.writerow(["game", "map", "id", "room", "snes_map", "cells_shown", "snes_cells", "pr_cells", "percent_snes"] + kinds
                         + ["event_cells", "event_both", "event_one"])
            for row in sorted(everything, key=lambda row: (row["game"], row["world"], -row["pr"], row["map"])):
                staged = row["staged"]
                out.writerow([f"FF{row['game']}", row["map"], row["id"], row["status"],
                              f"world {row['snes_map'] - WORLD}" if row["world"] else row["snes_map"], row["shown"],
                              row["snes"], row["pr"], row["percent"]] + [row["kept"].get(kind, "") for kind in kinds]
                             + ([staged.get("cells", ""), staged.get("both", ""), staged.get("one", "")] if staged else ["", "", ""]))
        print(f"{len(everything)} rooms -> {args.csv}")


if __name__ == "__main__":
    main()
