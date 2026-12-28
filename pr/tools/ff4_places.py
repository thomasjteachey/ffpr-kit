"""What the rooms of an FF IV ROM are called in the remaster: an SNES room has one title (or none), a remaster map belongs to an
area ("Mt. Hobs") and may have a title of its own in it ("Summit", "B1", "Inn").

What the remaster calls the vanilla rooms (its map and area tables, through the room alignment) tells what each vanilla title
is there. A title only the mod has is a place of its own, or a kind of room (rooms), and gets the mod's words. A room without
a title, or with one many places have ("1F"), belongs to the place it is reached from.

  p = Places(van, mod, gd, names={SNES title: words, or (the area's words, the room's)}, rooms=(titles that are kinds of rooms))
  p.of(m) -> (area, title): area is a remaster area id, or the words of a place the remaster hasn't; title a message key, the
  words of a title it hasn't, or None
"""
import re
from collections import Counter, defaultdict

import ff4_events as EV
import snes_pr_map as SM

FLOOR = re.compile(r"(B?)(\d+)F")


class Places:
    def __init__(self, van, mod, gd, names=None, rooms=()):
        """van, mod: ff4snes.Game."""
        self.gd, self.align = gd, EV.alignment()
        self.words = names or {}
        self.maps, self.areas, self.text = gd.table("map").rows, gd.table("area").rows, gd.messages("system")
        self.vtitles, self.titles = van.map_titles(), mod.map_titles()
        self.van, self.mod = ([(p["title"], bool(p["hideTitle"]) or len(names[p["title"]]) < 2 and names[p["title"]] != "?")
                               for p in g.img.read("mapProperties")] +    # (a free number's title is a letter)
                              [(0, True)]                                 # (the last number's row is past the original's table)
                              for g, names in ((van, self.vtitles), (mod, self.titles)))
        self.vexits, self.exits = (self._exits(EV.Rom(g.img.data, van.img.data)) for g in (van, mod))
        self.scenes = self._scenes(EV.Rom(mod.img.data, van.img.data))
        self.doors = [{(w, r[0], r[1]): r[3] for w in range(EV.WORLD_MAP, EV.WORLD_MAP + 3) for r in EV.Rom(g.img.data, van.img.data).map_triggers()[w]
                       if r[2] == "exit" and not EV.is_world(r[3])} for g in (van, mod)]           # ({way on a world: the room it leads to})
        self.key_of = {}
        for r in self.maps.values():
            t = self.text.get(r["map_title"])
            if t:
                self.key_of.setdefault(t, r["map_title"])
        # what the remaster calls the rooms with each vanilla title
        self.ties, self.keys = defaultdict(Counter), defaultdict(Counter)
        self.own = own = EV.alignment(twins=False)                                 # (a twin's room may be another place's)
        for m, (t, hidden) in enumerate(self.van):
            alike = [self.maps[r[0]] for r in [*own.get(m, ()), *self.align.get(m, ())] if r[0] in self.maps]
            if alike and not hidden:                                    # rooms alike: the one whose area sounds like the title
                sounds = [SM.name_score(self.vtitles[t], self.area_name(r["area_id"]) or "") for r in alike]
                k = sounds.index(max(sounds))
                if m in own or sounds[k] >= 0.5:
                    r = alike[k if sounds[k] >= max(0.6, sounds[0] + 0.05) else 0]
                    self.ties[t][self.area_name(r["area_id"])] += 1
                    self.keys[t][r["map_title"]] += 1
        self.new = {t for t in range(len(self.titles)) if self._is_new(t)}
        self.kinds = {t for t in self.new if self.titles[t] in rooms}
        self.found = {}

    @staticmethod
    def _scenes(rom):
        """{map: the rooms its events take the party to and those whose events come here} (the worlds left out)."""
        out, runs = defaultdict(set), EV.map_events(rom)
        for m, events in runs.items():
            for e in events:
                for pos, op, n in EV.walk(rom.code, rom.events[e], rom.dl) if 0 < e < len(rom.events) else ():
                    at = EV.warp_at(rom.code, pos, op, n)
                    if at and not EV.is_world(m) and not EV.is_world(at[0]) and at[0] != m:
                        out[m].add(at[0])
                        out[at[0]].add(m)
        return out

    # --- what the tables say --------------------------------------------------------------------
    @staticmethod
    def _exits(rom):
        """{map: the rooms its exits lead to and those that lead to it} (the worlds left out)."""
        out = defaultdict(set)
        for m, rows in rom.map_triggers().items():
            for r in rows:
                if r[2] == "exit" and not EV.is_world(m) and not EV.is_world(r[3]):
                    out[m].add(r[3])
                    out[r[3]].add(m)
        return out

    def rooms_of(self, m):
        """The remaster's rooms of a vanilla map, one in the title's own area first."""
        t, hidden = self.van[m]
        rooms = [self.maps[r[0]] for r in self.align.get(m, ()) if r[0] in self.maps]
        return sorted(rooms, key=lambda r: not hidden and self.area_name(r["area_id"]) not in self.ties[t])

    def area_name(self, a):
        return self.text.get(self.areas[int(a)]["area_name"]) if int(a) in self.areas else None

    def area_id(self, name):
        """The remaster's area of this name (the first, of two halves of one place)."""
        return next(a for a in sorted(self.areas) if self.area_name(a) == name)

    def _is_new(self, t):
        """Is the title's place one vanilla hasn't? Its number was free there, or none of its rooms kept it."""
        old = self.vtitles[t] if t < len(self.vtitles) else ""
        if len(old) < 2 and old != "?":
            return True
        return self.titles[t] != old and not any(a[0] == t and b[0] == t and not a[1] for a, b in zip(self.van, self.mod))

    def common(self, t):
        """A title rooms of many places have: a floor, a shop."""
        return t in self.kinds or t not in self.new and (
            bool(FLOOR.fullmatch(self.titles[t])) or len(self.titles[t]) < 2 or len(self.ties[t]) != 1)

    # --- answers --------------------------------------------------------------------------------
    def say(self, t):
        """(the area's words, the room's or None) of one of the mod's own titles."""
        w = self.words.get(self.titles[t]) or re.sub(r"\.(?=[A-Z])", ". ", self.titles[t])
        return w if isinstance(w, tuple) else (None, w) if t in self.kinds else (w, None)

    def on_the_world(self, m):
        """The remaster's place at the way into a room on the world, when that way led to a room of the same title before (the
        chocobo forests, all one title)."""
        t, hidden = self.mod[m]
        for at, to in self.doors[1].items() if t not in self.new and not hidden else ():
            old = self.doors[0].get(at)
            if to == m and old is not None and self.van[old][0] == t and (got := self.rooms_of(old)):
                return self.area_id(self.area_name(got[0]["area_id"]))
        return None

    def seed(self, m):
        """The place a room's own title or the remaster's room tells, or None."""
        t, hidden = self.mod[m]
        there = self.on_the_world(m)
        if there is not None:
            return there
        if not hidden and not self.common(t):
            return self.say(t)[0] if t in self.new else self.area_id(next(iter(self.ties[t])))
        got = self.rooms_of(m)
        same = got and self.mod[m] == self.van[m] and self.exits[m] == self.vexits[m] and self.area_name(got[0]["area_id"])
        return self.area_id(same) if same else None

    def area(self, m):
        """The place a room belongs to: its own, else the nearest one through the exits (most of the ways there), else (a room only
        scenes show) where the scenes are."""
        if m not in self.found:
            self.found[m] = None
            for ways in (lambda x: self.exits[x], lambda x: self.exits[x] | self.scenes[x]):
                seen, ring, votes = {m}, [m], Counter()
                while ring and not votes:
                    votes.update(s for s in map(self.seed, ring) if s is not None)
                    ring = [y for x in ring for y in sorted(ways(x)) if y < len(self.mod) and y not in seen and not seen.add(y)]
                if votes:
                    self.found[m] = votes.most_common(1)[0][0]
                    break
        return self.found[m]

    def of(self, m):
        t, hidden = self.mod[m]
        area, got = self.area(m), self.rooms_of(m)
        here = got[0] if got and isinstance(area, int) and self.area_name(got[0]["area_id"]) == self.area_name(area) else None
        mine = here["map_title"] if here and here["map_title"] != "None" else None
        if here:
            area = int(here["area_id"])                                 # (of two halves of a place, the room's own)
            if self.van[m] == self.mod[m]:
                return area, mine
        title = None
        if not hidden:
            floor = FLOOR.fullmatch(self.titles[t])
            if t in self.new:
                words = self.say(t)[1]
                title = self.key_of.get(words, words)
            elif floor:
                title = self.key_of.get(f"B{floor[2]}" if floor[1] else self.titles[t])
                if mine and re.findall(r"\d+", self.text[mine])[-1:] == [floor[2]]:
                    title = mine                                        # (the remaster counts this place's floors its own way)
            else:
                title = self.keys[t].most_common(1)[0][0] if self.keys[t] else None
                if title and re.search(r"\d|^Entrance$", self.text.get(title, "0")) and not self.common(t):
                    title = mine                                        # (the floor of the one room that bears the place's name)
        return area, title if title != "None" else None
