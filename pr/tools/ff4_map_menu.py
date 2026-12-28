"""The map menu of a mod's worlds on the remaster (FF IV): its places, what their chests and shops are, and which are known.

The remaster's list of places is `gps_point` (a place, its spot on the picture of its world, the story flag that says the
party has been there), its shops `shop_sign`, its chests `treasure_box` (a flag, the place it counts for). A place's own load
script sets the flag, so a mod's rooms, which have none, would never be listed. Here:

  places   each way into a place from a world: a point the remaster has stays while its way is there, a place with a way of
           its own elsewhere gets one more, a place the remaster hasn't gets its first
  chests   a chest counts for the place its room is in; one the mod took away counts for none, nor one the remaster's own
           events handed out
  shops    what the events of a place's rooms sell, and its inns
  known    map_menu.json beside the port's folder: {"visited": {area: [flag of ScenarioFlag4]}} (PrKit/KnownPlaces.cs)
"""
import collections
import json
import os

import ff4_events as E

SIDE = 800                      # a world's picture is 800 units wide on the map menu, whatever its cells
NEAR = 3                        # ways this many cells apart lead into one place on the map
KNOWN = 768                     # gps_point's map_flag: ScenarioFlag4 begins here
FIRST_FREE = 949                # the first flag past the remaster's own places
WEAPONS, ARMOR, ITEMS, INN = 1, 2, 3, 6         # shop_sign's sign_type (8, a pub, stays the remaster's)
CHEST = 7


class Ways:
    """The ways from the worlds into a ROM's maps."""

    def __init__(self, rom):
        self.rom = rom

    def into(self, world):
        """[((x, y), map)] of a world's ways."""
        return [((x, y), m) for x, y, kind, m, *_ in self.rom.map_triggers()[E.WORLD_MAP + world] if kind == "exit" and not E.is_world(m)]


def clusters(ways, near=NEAR):
    """[(place, [cells])]: the ways into one place that lie side by side, in the ROM's order."""
    out = []
    for cell, place in ways:
        home = next((c for p, c in out if p == place and any(max(abs(cell[0] - x), abs(cell[1] - y)) <= near for x, y in c)), None)
        if home is None:
            out.append((place, [cell]))
        else:
            home.append(cell)
    return out


def events_of(rom, m):
    """The events the triggers and people of room m can run, with those they call."""
    scripts, people = rom.triggers_scripts(), rom.npc_scripts()
    todo = [e for x, y, kind, k, *_ in rom.map_triggers().get(m, ()) if kind == "event" and k < len(scripts) for _c, e in scripts[k][0]]
    todo += [e for _s, n, _x, _y in rom.npcs().get(m, ()) if n < len(people) for _c, e in people[n][0]]
    return {e for e in todo if 0 < e < len(rom.events)}


def signs(rom, m, kind_of_shop):
    """The signs of room m's shops and inn."""
    out = set()
    for e in events_of(rom, m):
        for pos, op, n in E.walk(rom.code, rom.events[e], rom.dl):
            if op == 0xED and n == 2:
                out |= kind_of_shop(rom.code[pos + 1])
            elif op == 0xDC and n == 2:
                out.add(INN)
    return out


class MapMenu:
    """maps: the port's MapPort after its run (ff4_map_port): `place`, {SNES map: [(PR map id, room, dx, dy)]}."""

    def __init__(self, maps, log=print):
        self.maps, self.port, self.mm, self.log = maps, maps.port, maps.port.mm, log
        self.rom, self.old = (E.Rom(g.img.data, self.port.van.img.data) for g in (self.port.mod, self.port.van))
        self.visited, self.counts = {}, collections.Counter()

    def run(self):
        self.chests()
        self.points()
        self.shops()
        self.log("map menu: " + ", ".join(f"{n} {what}" for what, n in sorted(self.counts.items())))

    # --- places ---

    def area(self, m, old=False):
        """The place a map belongs to: its first room's."""
        if old:
            rows = E.alignment().get(m, ())
            return int(self.maps.gd.table("map").rows[rows[0][0]]["area_id"]) if rows else None
        rows = self.maps.place.get(m)
        return int(self.mm.table("map").rows[rows[0][0]]["area_id"]) if rows else None

    def free_flags(self):
        """Flags of ScenarioFlag4 past the remaster's places that none of its scripts names."""
        used = {int(r["map_flag"]) - KNOWN for r in self.mm.table("gps_point").rows.values()} | taken_flags()
        return iter(f for f in range(FIRST_FREE - KNOWN, 256) if f not in used)

    def points(self):
        gps, points, groups = (self.mm.table(t) for t in ("gps", "gps_point", "gps_point_group"))
        flags, free, at = {}, self.free_flags(), max(points.rows) + 1
        for r in points.rows.values():
            flags.setdefault(int(r["area_id"]) or int(r["parent_area_id"]), int(r["map_flag"]))
        for w in range(3):
            pid, _name, dx, dy = self.maps.place[E.WORLD_MAP + w][0]
            row = next(r for r in gps.rows.values() if int(r["map_id"]) == pid)
            W, H = int(row["width"]), int(row["height"])
            group = groups.rows[int(row["gps_point_group_id"])]
            first = int(group["base_id"])
            mine = [dict(points.rows[i]) for i in range(first, first + int(group["point_max"])) if i in points.rows]
            spot = lambda c: (((c[0] + dx) % W + .5) * SIDE / W, ((c[1] + dy) % H + .5) * SIDE / H)       # noqa: B023, E731
            now = clusters([(c, self.area(m)) for c, m in Ways(self.rom).into(w) if self.area(m) is not None])
            was = clusters([(c, self.area(m, True)) for c, m in Ways(self.old).into(w) if self.area(m, True) is not None])
            close = lambda p, cells: any(max(abs(int(p["pos_x"]) - x), abs(int(p["pos_y"]) - y)) <= 1.5 * SIDE / W     # noqa: B023, E731
                                         for x, y in map(spot, cells))
            keep, met = [], set()
            for p in mine:
                place = int(p["area_id"]) or int(p["parent_area_id"])
                here = next((k for k, (a, cells) in enumerate(now) if a == place and close(p, cells)), None)
                if here is not None:
                    met.add(here)
                elif any(a == place and close(p, cells) for a, cells in was) or not self.used(place):
                    self.counts["places gone"] += 1             # (its way is no more: a place no way led to stays)
                    continue
                keep.append(p)
            for k, (place, cells) in enumerate(now):
                if k in met or any(a == place and set(cells) & set(theirs) for a, theirs in was):
                    continue                                    # (a way the SNES game had too: the remaster shows none there)
                if place not in flags:
                    flags[place] = next(free) + KNOWN
                main = any(int(p["area_id"]) == place for p in keep)
                x, y = spot(cells[len(cells) // 2])
                keep.append({"area_id": 0 if main else place, "parent_area_id": place if main else 0, "pos_x": round(x), "pos_y": round(y),
                             "icon_type": 1, "map_flag": flags[place], "display_flag": 1})
                self.counts["more ways into a place" if main else "places added"] += 1
            for p in list(keep):                                # (a side door of a place that lost its front)
                if not int(p["area_id"]) and not any(int(q["area_id"]) == int(p["parent_area_id"]) for q in keep):
                    p.update(area_id=p["parent_area_id"], parent_area_id=0)
            if [{**p, "id": 0} for p in keep] == [{**p, "id": 0} for p in mine]:
                continue
            for n, p in enumerate(keep):
                points.add({c: v for c, v in p.items() if c != "id"}, id=at + n)
            groups.set(int(row["gps_point_group_id"]), "base_id", at)
            groups.set(int(row["gps_point_group_id"]), "point_max", len(keep))
            at += len(keep)
        for place, flag in flags.items():
            self.visited.setdefault(place, []).append(flag - KNOWN)

    def used(self, place):
        """Whether a room of the mod's is in a place."""
        if not hasattr(self, "_used"):
            self._used = {self.area(m) for m in self.maps.place if m in self.maps.world.reached and not E.is_world(m)}
        return place in self._used

    # --- chests and shops ---

    def chests(self):
        boxes, area = self.mm.table("treasure_box"), {}
        for m, rows in self.maps.place.items():
            for pid, name, *_ in rows if m in self.maps.world.reached else ():
                for _l, _o, p, _c in self.maps.room(name).objects(CHEST):
                    area.setdefault(int(p["flag_id"]), int(self.mm.table("map").rows[pid]["area_id"]))
        for i, r in list(boxes.rows.items()):
            place = area.get(int(r["flag"]))
            if place is None:
                if int(r["count"]):
                    boxes.set(i, "count", 0)
                    self.counts["chests that count no more"] += 1
            elif int(r["gps_area_id"]) != place:
                boxes.set(i, "gps_area_id", place)
                self.counts["chests that count for another place"] += 1

    def kinds(self, k):
        """What shop k sells, as signs."""
        table = self.mm.table("content").rows
        types = {int(table[c]["type_id"]) for c in map(self.port.content_of_item, self.port.mod.shops()[k]) if c}
        return {{2: WEAPONS, 3: ARMOR}.get(t, ITEMS) for t in types}

    def shops(self):
        want = collections.defaultdict(set)
        for m in self.maps.place:
            if m in self.maps.world.reached and not E.is_world(m) and (place := self.area(m)) is not None:
                want[place] |= signs(self.rom, m, self.kinds)
        t = self.mm.table("shop_sign")
        have = collections.defaultdict(dict)
        for i, r in t.rows.items():
            have[int(r["gps_area_id"])][int(r["sign_type"])] = i
        for place, there in list(have.items()):
            for sign, i in there.items():
                if sign in (WEAPONS, ARMOR, ITEMS, INN) and sign not in want[place]:
                    t.set(i, "gps_area_id", 0)
                    self.counts["shop signs gone"] += 1
        for place, those in sorted(want.items()):
            for sign in sorted(those - set(have[place])):
                t.add({"gps_area_id": place, "sign_type": sign, "display_start": 0, "display_end": 0})
                self.counts["shop signs added"] += 1

    def write(self, out):
        with open(os.path.join(out, "map_menu.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump({"visited": {str(a): fs for a, fs in sorted(self.visited.items())}}, f)


def taken_flags(game=None):
    """The ScenarioFlag4 numbers the remaster's scripts name."""
    import glob
    import re
    from prkit import games
    root, out = (game or games.get("ff4")).vanilla, set()
    for path in glob.iglob(os.path.join(root, "map_*", "**", "sc_*.json"), recursive=True):
        with open(path, encoding="utf-8-sig") as f:
            text = f.read()
        if "ScenarioFlag4" not in text:
            continue
        for m in json.loads(text).get("Mnemonics", ()):
            o = m.get("operands") or {}
            if "ScenarioFlag4" in (o.get("sValues") or ()):
                out |= {int(v) for v in o.get("iValues") or () if 0 < int(v) < 256}
    return out
