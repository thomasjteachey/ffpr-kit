"""FF VI: the SNES game's rooms, items, characters, flags and lines as the remaster numbers them (snes_maps.py, idmap.py,
data/snes_event_maps.json, snes_dialog.py), for a mod's ROM and its port."""
import collections
import csv
import io
import json
import os
import re
import zipfile

import battle_text
import dialog_map
import event_diff
import event_layout
import ff6snes as S
import idmap as M
import prdata as P
import snes_dialog
import snes_events as E
import port_chests
import pr_flags
import snes_maps as SM

EMPTY = 0xFF
ITEMS = 0x185000
SCRIPTS_OWN = 900                       # from here on the remaster's chest flags are notes of its scripts, no chests
STATS = ("vigor", "speed", "stamina", "magic")
HEROES = 16                             # the rows of those who keep their gear while they are away (Banon and Leo the last two)
PLAYABLE = 14                           # ... and those of them who never leave for good
GUESTS = {0x1E: 30, 0x20: 31, 0x21: 32}    # who the remaster's list has in another place than the ROM's (one further on: the rest)
ROOMS, MAP_PROPS, MAP_SIZE, MAP_SONG = 415, 0x2D8F00, 33, 28
REUSED = range(0x170, 0x1A0)            # bits one scene after another uses for its own switches; the remaster has flags for each
SHOWS = 0x300                           # the first SNES bit that shows somebody in a room (the story's are below it)
SURE = 3                                # votes a song needs more than, to be known
JOINED = 0x2E0                          # the first SNES bit of who has joined, by character
PRESSED = 0x1B4                         # the SNES bit of an event that the action key began
STEPPED_ON = 2                          # the remaster's kind of object a step onto its cell sets off
USED = 5                                # ... and the kind the action key uses: a ladder, a lift
BESIDE = 2                              # ... from the cell of an event that is a door
DOOR = 8                                # cells a remaster's door may be from the SNES game's
DRAWN = ("E0315_00_112_a_18", "E0315_02_114_a_01", "E0315_02_114_a_02")    # lines the remaster's own code draws, not a script: the opera's
FORMATIONS, FORMATION, BATTLES = 0xF6200, 15, 576    # who is in a battle: its second byte says which of the six are there from the start


# what the remaster itself does another way, whatever the mod ("accepted" of every duet of this game)
ACCEPTED = (
    {"what": "^flag 3:33 ", "why": "the remaster counts with it how often Banon was refused; the SNES sets its bit on every answer and never asks for it"},
    {"what": "^Maduin ", "why": "he is only walked with, in the esper world long ago, and never fights: the remaster leaves him at level 1 without gear"},
    {"what": "^only the port says: (welcome|thank you)$", "why": "the remaster's shopkeepers greet; the SNES shop opens without a word"},
)


class Ids:
    ACCEPTED = ACCEPTED

    def __init__(self, rom_path, doc, zip_path=None):
        """doc: the duet's file: "items" names a function that sets the mod's own item rows ("module:function"), "dialog" the
        file and part of the player's zip that hold its lines, "spells" the attacks the port gives rows of their own, "rooms" the rooms it
        adds to the remaster's ({SNES map: {"pr", "id", "like": the remaster's room it is a copy of, "dx", "dy"}})."""
        self.notes = doc.get("notes", ())      # [[first, last]]: chest flags the mod keeps notes of its own in
        self.rom_path = rom_path
        with open(rom_path, "rb") as f:
            self.rom = f.read()
        if doc.get("items"):
            module, _, function = doc["items"].partition(":")
            getattr(__import__(module), function)()
        M.SPELL_OVERRIDES.update({int(k): v for k, v in (doc.get("spells") or {}).items()})
        with open(P.data_file("snes_event_maps.json"), encoding="utf-8") as f:
            maps = json.load(f)
        with open(P.data_file("snes_event_overrides.json"), encoding="utf-8") as f:
            by_hand = json.load(f)["flags"]
        maps["flags"].update({k: [*v[:2], 1, 1, 1, "by hand"] for k, v in by_hand.items()})      # (the ties confirmed by hand win, as in event_translate.py)
        self.flags, self.kept = story_flags(maps["flags"], pr_flags.catalog(), reused(rom_path))
        # (a bit the ROM's events ask for and none ever sets says nothing: the remaster's flag for it may well be used)
        put = ever_set(rom_path)
        self.flags = {k: bits for k, bits in self.flags.items() if put & set(bits)}
        # (the songs by what the rooms play, else by what the events play: a song few of them have is anybody's guess)
        self.songs = {int(k): v[0] for k, v in maps["bgm"].items() if v[1] > SURE}
        own, rooms = {r["map_name"]: int(r["bgm_id"] or 0) for r in P.Table("map")}, collections.defaultdict(collections.Counter)
        for m in range(3, ROOMS):
            for mt in SM.pr_maps(m)[:1]:
                if own.get(mt.pr):
                    rooms[self.rom[MAP_PROPS + MAP_SIZE * m + MAP_SONG]][own[mt.pr]] += 1
        self.songs.update({song: c.most_common(1)[0][0] for song, c in rooms.items() if c.most_common(1)[0][1] > SURE})
        self.songs.pop(0, None)                # (0 is silence)
        self.names = {int(r["id"]): r["map_name"] for r in P.Table("map")}
        for m, new in (doc.get("rooms") or {}).items():
            SM.add_room(int(m), new["pr"], new["id"], new["like"], new.get("dx", 0), new.get("dy", 0))
            self.names[new["id"]] = new["pr"]
        self.captions = snes_dialog.captions(self.rom)
        self.lines = {}
        self.rows = rom = S.Rom(rom_path)
        self.people = {who(c.id): c.name for c in S.characters(rom) if c.name.strip("?")}
        self.monsters = {str(M.monster(e.id)): f"{e.name} {e.id}" for e in reversed(S.enemies(rom))}
        self.gear = {M.item_content(i) for i in range(255) if M.item(i)} | {M.esper_content(e) for e in range(27)}
        self.zip_path, self._parties, self._old, self._lists = zip_path, None, None, None
        names = dict(P.messages())
        if zip_path:
            # (what its monsters say in a fight is among the game's own messages)
            with zipfile.ZipFile(zip_path) as z:
                for file in z.namelist():
                    if file.endswith(("/Message/story_mes_en.txt", "/Message/system_en.txt")):
                        rows = [x.split("\t", 1) for x in z.read(file).decode("utf-8-sig").splitlines() if "\t" in x]
                        names.update(rows) if "system" in file else self.lines.update({k: [text] for k, text in rows})
        if zip_path and doc.get("dialog"):
            name, part = doc["dialog"]
            with zipfile.ZipFile(zip_path) as z:
                told = json.loads(z.read(name))
            # (the boxes a port adds to its scenes: tools/dialog_boxes.py)
            own = lambda what: ((told.get(what) or {}).get(part) or {}).items()  # noqa: E731
            self.lines = {**self.lines, **told[part], **{k: [page] for k, (_, page) in own("boxes")}, **{k: x[1:] for k, x in own("added")}}
            # (the notice of an item names it as the mod does)
            for k, keys in (told.get("names") or {}).items():
                self.lines[k] = ["Got " + " ".join(re.sub(r"<[^>]*>", "", names.get(x, "")) for x in keys)]

    def parties(self):
        """{the port's battle: [its monsters]}, read once (read_parties)."""
        if self._parties is None:
            self._parties = self.read_parties()
        return self._parties

    def read_parties(self):
        """{the port's battle: [its monsters]}: the remaster's own, with the rows the player's zip replaces. (A port sorts its
        battles anew, so a formation's number says little: who is in it does.)"""
        rows = {int(r["id"]): r for r in P.Table("monster_party")}
        if self.zip_path:
            with zipfile.ZipFile(self.zip_path) as z:
                for name in z.namelist():
                    if name.endswith("/Master/monster_party.csv"):
                        rows.update({int(r["id"]): r for r in csv.DictReader(io.StringIO(z.read(name).decode("utf-8-sig")))})
        return {i: sorted(int(v) for k in range(1, 10) if (v := r.get(f"monster{k}") or "0") != "0") for i, r in rows.items()}

    # --- places -----------------------------------------------------------------------------------------------------
    def place(self, m, x, y, room=None):
        """SNES (map, cell) -> (PR map name, x, y), or None. room: in this one of the remaster's."""
        return SM.to_pr(m, x, y, room)

    def no_floor(self, tapes):
        """[line]: where the SNES party stood and the remaster's room for it has nothing to stand on near by: the room isn't
        paired with that part of the SNES map (data/snes_pr_maps_overrides.json "maps")."""
        told, out = set(), []
        for t in tapes.values():
            for name, stop in t["stops"].items():
                for m, x, y in (c for c in (stop.get("from"), stop.get("at")) if c and c[0] > 2 and any(c[1:]) and tuple(c) not in told):
                    told.add((m, x, y))
                    at = self.place(m, x, y)
                    floor = at and SM.pr_walkable(at[0])
                    if not at or floor and not any((at[1] + a, at[2] + b) in floor for a in (-1, 0, 1) for b in (-1, 0, 1)):
                        out.append(f"{name}: SNES map {m} at {x},{y}" + (f", the remaster's {at[0]} at {at[1]},{at[2]}" if at else ""))
        return out

    def everywhere(self, step, m, x, y, near=None, to=None):
        """{PR map id: (x, y)}: the cell in each of the remaster's rooms for the SNES one (it has a room of its own for some
        parts of the story, and may have drawn that a little aside). step: the party walks onto it, so a door counts."""
        out = {}
        for mt in SM.pr_maps(m):
            at = self.place(m, x, y, mt.pr) if not step else self.door(m, x, y, near, to, mt.pr) or self.step(m, x, y, mt.pr)
            if at:
                out.update({i: at[1:] for i, name in self.names.items() if name == mt.pr})
        return out

    def stepped_on(self, room, kind=STEPPED_ON):
        """[(cell, script)]: what a step sets off in a room of the remaster, at some time of the story (ev_*: the objects of
        one). kind: another of the remaster's kinds of object (USED: what the action key uses)."""
        out, folder = [], SM.pr_map_dirs()[room]
        for name in sorted(os.listdir(folder)):
            if not name.startswith(("entity_default", "ev_")) or not name.endswith(".json"):
                continue
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                for o in (o for lay in json.load(f).get("layers", []) for o in lay.get("objects") or []):
                    p = {q["name"]: q["value"] for q in o.get("properties", [])}
                    one = ((int(o["x"] // 16), int(o["y"] // 16) - ("gid" in o)), p.get("script_id"))
                    if p.get("object_type") == kind and one[1] and one not in out:
                        out.append(one)
        return out

    def doers(self, at, bits):
        """The scripts of the room's people that set the remaster's flag for one of the SNES story bits: of several who walk
        about, the one the stop is with. (Only flags that stand for one bit; none when half the room does it.)"""
        want = {k for k, own in self.flags.items() if len(own) == 1 and own[0] in bits}
        # (every room the remaster has for the place: after the world's end it is another one, with other people in it)
        rooms = {mt.pr for mt in SM.pr_maps(at[0]) if mt.pr in SM.pr_map_dirs() and self.place(*at, mt.pr)} if want else ()
        found = [i for room in sorted(rooms) for i in self.doers_in(SM.pr_map_dirs()[room], want)]
        return sorted(set(found)) if len(set(found)) <= 3 else []

    def doers_in(self, folder, want):
        """The scripts of one room's people that set a flag of `want`."""
        out = set()
        people = {one["script_id"] for name in os.listdir(folder) if name.startswith(("entity_default", "ev_")) and name.endswith(".json")
                  for one in self.objects(os.path.join(folder, name)) if one.get("script_id") and one.get("object_type") != STEPPED_ON}
        for i in people:
            texts = [t for t in [self.script_text(folder, port_chests.script_name(i))] if t]
            for name in re.findall(r'"(sc_\w+)"', texts[0]) if texts else ():
                texts.append(self.script_text(folder, name) or "")
            sets = {f"{re.sub(r'[^0-9]', '', c)}:{k}" for t in texts for k, c in
                    re.findall(r'"mnemonic":\s*"SetFlag",\s*"operands":\s*\{\s*"iValues":\s*\[\s*(\d+)[^\]]*\][^}]*?"(ScenarioFlag\d)"', t)}
            if sets & want:
                out.add(i)
        return out

    @staticmethod
    def objects(path):
        """The objects of a room's file as {property: value}."""
        with open(path, encoding="utf-8") as f:
            return [{q["name"]: q["value"] for q in o.get("properties", [])} for lay in json.load(f).get("layers", []) for o in lay.get("objects") or []]

    @staticmethod
    def script_text(folder, name):
        path = os.path.join(folder, f"{name}.json")
        if not name or not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as f:
            return f.read()

    def step(self, m, x, y, room=None):
        """The cell a step onto the SNES cell is for the remaster: `place`, or, where an event of the SNES room is and the
        remaster has none, the one trigger next to it that no other event of the room has (a raft moored one cell on)."""
        here = self.place(m, x, y, room)
        events = {(t["x"], t["y"]) for t in SM.event_tiles(self.rom, m)}
        if here is None or (x, y) not in events:
            return here
        triggers = {at for at, _ in self.stepped_on(here[0])}
        if here[1:] in triggers:
            return here
        taken = {at[1:] for e in events - {(x, y)} if (at := self.place(m, *e, here[0]))}
        near = [t for t in triggers - taken if abs(t[0] - here[1]) + abs(t[1] - here[2]) == 1]
        return (here[0], *near[0]) if len(near) == 1 else here

    def also(self, m, x, y, room=None):
        """Other cells beside the one of `step` with a trigger of a script of its own that no other event of the SNES room has:
        the remaster's room holds other triggers at another time of its story, where the SNES one has a single event."""
        here, events = self.step(m, x, y, room), {(t["x"], t["y"]) for t in SM.event_tiles(self.rom, m)}
        if here is None or (x, y) not in events:
            return []
        steps = self.stepped_on(here[0])
        mine = {s for at, s in steps if at == here[1:]}
        taken = {at[1:] for e in events - {(x, y)} if (at := self.place(m, *e, here[0]))}
        return sorted({at for at, s in steps if s not in mine and at not in taken and at != here[1:] and abs(at[0] - here[1]) + abs(at[1] - here[2]) == 1})

    def used(self, m, x, y):
        """The thing the remaster has for a SNES event that a step sets off, or None: a ladder, a lift or a belt, which its
        action key uses, on the cell or on the one cell beside it that no other event of the room has."""
        here, events = self.place(m, x, y), {(t["x"], t["y"]) for t in SM.event_tiles(self.rom, m)}
        if here is None or (x, y) not in events or here[1:] in {at for at, _ in self.stepped_on(here[0])}:
            return None
        things = {at for at, _ in self.stepped_on(here[0], USED)}
        if here[1:] in things:
            return here
        # (another event's cell isn't this one's, unless a step there sets off something too: that is the other event then)
        taken = {at[1:] for e in events - {(x, y)} if (at := self.place(m, *e, here[0]))} - {at for at, _ in self.stepped_on(here[0])}
        near = [t for t in things - taken if abs(t[0] - here[1]) + abs(t[1] - here[2]) == 1]
        return (here[0], *near[0]) if len(near) == 1 else None

    def faced(self, m, x, y):
        """The remaster's step trigger for a SNES event that a press towards the cell sets off, or None: an event of a cell
        beside it that asks which way the party looks (a crate to jump on). The remaster has the step alone, onto either cell."""
        for bit, dx, dy in ((0x1B0, 0, -1), (0x1B1, 1, 0), (0x1B2, 0, 1), (0x1B3, -1, 0)):
            for t in SM.event_tiles(self.rom, m):
                at = t["event"] & 0x3FFFFF
                if (t["x"], t["y"]) != (x - dx, y - dy) or self.rom[at:at + 1].hex()[:1] != "c":
                    continue
                asks = [int.from_bytes(self.rom[at + 1 + 2 * k:at + 3 + 2 * k], "little") & 0x7FFF for k in range((self.rom[at] & 7) + 1)]
                if bit not in asks or PRESSED in asks:
                    continue
                for here in filter(None, (self.place(m, x, y), self.place(m, t["x"], t["y"]))):
                    if here[1:] in {cell for cell, _ in self.stepped_on(here[0])}:
                        return here
        return None

    def edge(self, m, tiles, near, room=None):
        """The remaster's own way over a room's edge, for a SNES exit that is a whole strip of cells: a row of triggers that
        run one script beside the strip, or a trigger on just some of its cells (walls close the rest) -> the cell of it nearest
        to `near` (the party's, on the SNES), or None."""
        here = {self.place(m, *t, room) for t in tiles} - {None}
        rooms = {h[0] for h in here}
        if len(tiles) < 3 or len(rooms) != 1:
            return None
        room = rooms.pop()
        rows = collections.defaultdict(list)
        for at, script in self.stepped_on(room):
            if any((room, at[0] + dx, at[1] + dy) in here for dx in range(-2, 3) for dy in range(-2, 3)):
                rows[script].append(at)
        start = self.place(m, *near, room)
        # (the way out is the longest: a scene may have a few of its own just inside a gate)
        cells = max((row for row in rows.values() if len(row) >= 3), key=len, default=[]) or [at for row in rows.values() for at in row if (room, *at) in here]
        best = min(cells, key=lambda c: abs(c[0] - start[1]) + abs(c[1] - start[2]), default=None) if start else None
        return best and (room, *best)

    def door(self, m, x, y, near=None, to=None, room=None):
        """The remaster's own door for a SNES exit: (PR map name, x, y) of the one nearest to the cell that leads to a room
        of the same place; None when the cell is no exit or no such door is near. to: the SNES room the step led to, for a
        cell whose event is the door."""
        out = next((e for e in SM.exits(self.rom, m) if (x, y) in map(tuple, e["tiles"])), None)
        here = self.place(m, x, y, room)
        if here is None or out is None and to in (None, m):
            return None
        dest = to if out is None else out["dest"] & 0x1FF
        there = {mt.pr for d in ((0, 1) if dest >= 0x1FE else (dest,)) for mt in SM.pr_maps(d)}
        doors, _ = SM.pr_links(SM.pr_map_dirs()[here[0]])
        far = lambda d: abs(d[0] - here[1]) + abs(d[1] - here[2])  # noqa: E731
        others = {at[1:] for e in SM.exits(self.rom, m) if (x, y) not in map(tuple, e["tiles"]) for t in e["tiles"]
                  if (at := self.place(m, *t, here[0]))}     # (a door on another exit's own cell is that exit's)
        best = min((d for d in doors if self.names.get(d[2]) in there and tuple(d[:2]) not in others), key=far, default=None)
        if best and far(best) <= (DOOR if out else BESIDE):
            return here[0], best[0], best[1]
        if out is None:
            return None
        return self.edge(m, [tuple(t) for t in out["tiles"]], near or (x, y), room)

    def inside(self, m):
        """[(PR map id, x, y, the PR map id it leads to)]: the doors between the remaster's rooms for one SNES map (a cellar
        that map holds too, its stairs a jump inside it)."""
        own = {mt.pr for mt in SM.pr_maps(m)}
        ids = {i for i, name in self.names.items() if name in own}
        return [(i, *d[:3]) for i in sorted(ids) if self.names[i] in SM.pr_map_dirs()
                for d in SM.pr_links(SM.pr_map_dirs()[self.names[i]])[0] if d[2] in ids - {i}]

    def same_place(self, snes, pr_map, cell):
        """(whether the PR map is a room of the SNES map's, how far the cell is off, or None)."""
        name = self.names.get(pr_map)
        hit = next((mt for mt in SM.pr_maps(snes[0]) if mt.pr == name), None)
        if hit is None:
            return False, None
        return True, (cell[0] - snes[1] - hit.dx, cell[1] - snes[2] - hit.dy)

    # --- what the party has -----------------------------------------------------------------------------------------
    @staticmethod
    def actor(state, i):
        """Who is in one of the SNES game's sixteen places, as the remaster numbers him."""
        c = state["characters"].get(str(i))
        return who(c["actor"] if c else int(i))

    def facts(self, state):
        """The SNES state as the remaster's: {what: value}. Only what both games have."""
        out = {"gil": state["gil"], "chests opened": len(state["chests"]), "party": sorted(self.actor(state, i) for i in state["party"])}
        for i, n in state["items"].items():
            if M.item(int(i)):
                out[f"item {M.item_content(int(i))}"] = n
        for e in state["espers"]:
            out[f"item {M.esper_content(e)}"] = 1
        on = set(state["flags"])
        for flag, bits in self.flags.items():
            out[f"flag {flag}"] = any(b in on for b in bits)
        for i, c in state["characters"].items():
            if self.actor(state, i) > PLAYABLE and int(i) not in state["party"]:
                continue                                        # (an actor of a scene's battle: the remaster's list has none)
            name = f"character {self.actor(state, i)} "
            for k in ("level", "exp", "max_hp", "max_mp", *STATS):
                out[name + k] = c[k]
            worn = [self.rom[ITEMS + 30 * g + 9] for g in c["gear"] if g != EMPTY]
            for k, first, most in (("max_hp", 0, 9999), ("max_mp", 3, 999)):       # (the SNES adds a gear's share when it needs it)
                share = max((n for g in worn for bit, n in enumerate((4, 2, 8)) if g >> 2 + first + bit & 1), key=lambda n: -n, default=0)
                out[name + k] = min(c[k] + (c[k] // share if share else 0), most)
            out[name + "gear"] = sorted(M.item_content(g) for g in c["gear"] if g != EMPTY and M.item(g))
            out[name + "esper"] = 0 if c["esper"] == EMPTY else M.esper_content(c["esper"])
            for s, v in c["spells"].items():
                if M.spell(int(s)):
                    out[name + f"spell {M.spell(int(s))}"] = 100 if v == 255 else v
        return out

    def stays(self, fact):
        """Whether a fact is a flag the remaster never clears: once the SNES has had it on, it may be on in the port alone."""
        return fact.startswith("flag ") and fact[5:] in self.kept

    def strangers(self, state):
        """The remaster's rows of those who have not joined yet, by the SNES state: whoever lent a hand once has a row by then,
        with gear that is their own and in nobody's bag."""
        return {str(self.actor(state, i)) for i in range(PLAYABLE) if JOINED + i not in state["flags"] and i not in state["party"]}

    def pr_facts(self, state, strangers=()):
        out = {"gil": state["gil"], "party": sorted(state["party"]),
               "chests opened": sum(int(c) < SCRIPTS_OWN and not any(a <= int(c) <= b for a, b in self.notes) for c in state["chests"])}
        # (the remaster's bag holds what is worn too, and its bare hands)
        # (the guests' rows keep their gear when they leave the party, and the game has taken it by then)
        with_us = {int(i) for i in (*state["party"], *(i for p in state.get("parties") or () for i in p))}
        # (somebody named before they join has a row already, without experience, and gear no bag holds)
        here = {i: c for i, c in state["characters"].items() if int(i) in with_us or
                int(i) <= HEROES and i not in strangers and (c["exp"] or c.get("level", 1) > 1)}
        worn = collections.Counter(g for c in here.values() for _, g in c["gear"])
        # (who left for good took it along: his gear is still on his row, and in no bag. A guest whose gear the bag can't hold
        # whole is such a one)
        bag = dict(map(tuple, state["items"]))
        for i in [i for i in here if int(i) > PLAYABLE and int(i) not in with_us]:
            if any(bag.get(g, 0) < worn[g] for _, g in here[i]["gear"] if g in self.gear):
                worn -= collections.Counter(g for _, g in here[i]["gear"])
        out.update({f"item {i}": max(n - worn[i], 0) for i, n in state["items"] if i in self.gear})
        on = set(state["flags"])
        for flag in self.flags:
            out[f"flag {flag}"] = flag in on
        magic = {M.spell(k) for k in range(54)}
        for i, c in state["characters"].items():
            name = f"character {i} "
            if "level" not in c:
                continue
            for k in ("level", "exp", "max_hp", "max_mp"):
                out[name + k] = c[k]
            for k, v in zip(STATS, c["own"]):
                out[name + k] = v
            out[name + "gear"] = sorted(g for _, g in c["gear"] if g in self.gear)
            out[name + "esper"] = c["esper"]
            out.update({name + f"spell {s}": min(v, 100) for s, v in c["skills"] if s in magic and v})
        return out

    def battle(self, monsters):
        """A battle by who stands in it (the remaster has rows of its own for the story's)."""
        return self.named(self.monsters.get(str(M.monster(m)), str(m)) for m in monsters if m != 0xFFFF)

    @staticmethod
    def named(monsters):
        """Those with a name: who only acts in a scene, "(Event)", and who has a bare number for one are no opponents."""
        return sorted(n for n in monsters if not n.startswith("(Event)") and not n.strip().isdigit())

    def home(self, m, k):
        """The cell the room gives its person k, or None."""
        people = SM.npcs(self.rom, m)
        return (people[k]["x"], people[k]["y"]) if k < len(people) else None

    def strolls(self, m, k):
        """Whether the room lets its person k walk about by themselves."""
        people = SM.npcs(self.rom, m)
        return k < len(people) and people[k]["movement"] != 0

    def held_back(self, formation, monsters):
        """Those of a battle's monsters that aren't there when it starts: somebody has to call them in, if the fight lasts."""
        there = self.rom[FORMATIONS + FORMATION * formation + 1] if formation < BATTLES else 0x3F
        return self.battle([m for k, m in enumerate(monsters) if not there >> k & 1])

    def pr_monsters(self, rows):
        return sorted(self.monsters.get(str(i), f"PR {i}") for i in rows)

    def pr_battle(self, fight):
        # (who only acts in a scene's battle is a monster of the remaster's there, "(Event)", and none on the SNES)
        # (some come later or are hidden at first: the battle's row has them all, as the SNES one's formation)
        seen = collections.Counter()
        for form in fight.get("forms") or []:
            seen |= collections.Counter(m["id"] for m in form["monsters"])
        row = collections.Counter(self.parties().get(fight.get("party"), ()))
        return self.named(self.pr_monsters((row if seen <= row else seen).elements()))

    def item(self, i):
        return M.item_content(i)

    @staticmethod
    def who(actor):
        return who(actor)

    def wares(self, goods):
        """{the remaster's item: its price} of a SNES shop's goods, in their order."""
        return {M.item_content(i): price for i, price in goods}

    def song(self, n):
        return self.songs.get(n)

    # --- what is said -----------------------------------------------------------------------------------------------
    def said(self, index):
        """The SNES line, as plain words. index: a caption's number, or ("scene" or "monster", number) of what is said in a
        battle."""
        if isinstance(index, int):
            # (the answers are a list of their own on the port)
            line = words(self.captions.get(index, "").split("<C>")[0])
            return line[:-2] if line[-2:] == ["yes", "no"] else line
        kind, n = index
        line = battle_text.scene_line(self.rom, n)[1].replace("\\n", "\n") if kind == "scene" else "\n".join(battle_text.lines(self.rows, n, {}))
        return words(re.sub(r"\([A-Z]+\)", " ", line))

    def options(self, index):
        """[words] of the answers a SNES line lists."""
        return [words(o) for o in self.captions.get(index, "").split("<C>")[1:]]

    def answer(self, index, pick):
        """[key] of the port's messages that are the answer picked: the remaster lists some choices the other way round."""
        if self._lists is None:
            self._lists = collections.defaultdict(list)
            for key, at in dialog_map.load_map().items():
                if "_c_" in key:
                    self._lists[at[0]].append(key)
            self._said = collections.defaultdict(list)
            for key in {**P.messages("story_mes"), **P.messages(), **self.lines}:
                if "_c_" in key:
                    self._said[tuple(self.pr_said(key))].append(key)
        said = dict(enumerate(self.options(index))).get(pick)
        own = [k for k in self._lists.get(index, ()) if said and self.pr_said(k) == said]
        # (a list can borrow another question's answer: those that say the same, a plain yes or no aside)
        return own + [k for k in self._said.get(tuple(said), ()) if k not in own] if said and len(said) > 1 else own

    def untouched(self, index):
        """Whether a caption's words are still the old game's."""
        if self._old is None:
            self._old = {}
            if P.VANILLA_ROM and os.path.exists(P.VANILLA_ROM):
                with open(P.VANILLA_ROM, "rb") as f:
                    self._old = snes_dialog.captions(f.read())
        return index in self._old and words(self._old[index]) == words(self.captions.get(index, ""))

    def remasters(self, key):
        """Whether the port shows the remaster's own line: the mod has none for it."""
        if key not in self.lines:
            return True
        old = P.messages("story_mes").get(key) or P.messages().get(key)
        return old is not None and self.lines[key] == [old]

    @staticmethod
    def by_monster(key):
        return "_BTL_" in key

    def speaks(self, line):
        """Whether some monster of the port has the line."""
        return any(self.by_monster(k) and self.pr_said(k) == line for k in self.lines)

    def tied(self, bit):
        """Whether the remaster has a flag, a chest or a somebody for the SNES bit."""
        return bit >= SHOWS or any(bit in bits for bits in self.flags.values())

    def drawn(self):
        """What the remaster's own code shows on the screen, which no log has: the port's text for it."""
        return [self.pr_said(key) for key in DRAWN]

    @staticmethod
    def words(text):
        return words(re.sub(r"\([A-Z]+\)", " ", text))

    def pr_said(self, key):
        pages = self.lines.get(key)
        if pages is None:
            # (a line the mod leaves alone is the remaster's own)
            pages = [re.sub(r"<[^>]*>", " ", P.messages("story_mes").get(key) or P.messages().get(key, ""))]
        return words(re.sub(r"\([A-Z]+\)", " ", "\n".join(p or "" for p in pages).replace("\\n", "\n")))       # ("(TINA)": the ROM's have no name either)

    def skill(self, command, attack):
        """A battle command and its attack as the harness takes them ("15:132"); None where the port has no such command."""
        from port import SNES_CMD
        own = SNES_CMD.get(command)
        return own and f"{own}:{M.spell(attack) if attack != 0xFF else 0}"

    def name(self, what):
        """A fact's words with the names a reader knows."""
        def one(m):
            kind, n = m.group(1), int(m.group(2))
            if kind == "character":
                return self.people.get(n, m.group(0))
            if kind == "item":
                row = P.Table("content").rows.get(n) or {}
                return "item " + (re.sub(r"<[^>]*>", "", P.messages().get(row.get("mes_id_name", ""), "")) or str(n))
            row = P.Table("ability").rows.get(n) or {}
            key = next((r["mes_id_name"] for r in P.Table("content") if r["type_id"] == "4" and r["type_value"] == str(n)), "")
            return "spell " + (re.sub(r"<[^>]*>", "", P.messages().get(key, "")) or str(n)) if row else m.group(0)
        said = re.sub(r"\b(character|item|spell) (\d+)", one, what)
        bits = self.flags.get(said[5:], ()) if said.startswith("flag ") else ()
        return f"{said} (SNES bit {' or '.join(f'{b:X}' for b in bits)})" if bits else said


def story_flags(maps, used, reused=()):
    """({the remaster's flag: the SNES bits it stands for}, the flags the remaster never clears). maps: snes_event_maps.json's
    "flags"; used: pr_flags.catalog(). Only flags a script of the remaster asks for: one that nothing reads can't be wrong.
    Bits from SHOWS on say who stands in a room, which the remaster has no flags for. Several bits can share a flag, which is
    on when one of them is; where events that set just that one name some of them, the bits found by votes are left out, and
    where some were found in most of their scenes, those found in half of them or fewer.
    reused: bits that stand for one flag here and for another there, so for none."""
    found = collections.defaultdict(list)
    for k, v in maps.items():
        if v[0].startswith("ScenarioFlag") and int(k, 16) < SHOWS and int(k, 16) not in reused and used.get((v[0], v[1]), {}).get("test"):
            found[v[0], v[1]].append((int(k, 16), v[5].endswith(("single", "hand")), len(v) > 4 and 2 * v[2] <= max(v[3:5])))
    name = lambda at: f"{re.sub(r'[^0-9]', '', at[0])}:{at[1]}"
    return ({name(at): [b for b, sure, _ in bits if sure] or [b for b, _, weak in bits if not weak] or [b for b, _, _ in bits] for at, bits in found.items()},
            {name(at) for at in found if not used[at]["reset"]})


def reused(rom_path, apart=0x400):
    """The scratch bits (REUSED) that events far from each other set: each scene's own, cleared when it is over."""
    rom = event_diff.rom_for(rom_path)
    event_layout.grow_code_ranges(rom)
    at = collections.defaultdict(set)
    for i in E.Program(rom).walk_all().code.values():
        if i.name == "bit_set" and "bit" in i.args and i.args["bit"][0] in REUSED:
            at[i.args["bit"][0]].add(i.off)
    return {b for b, offs in at.items() if any(y - x > apart for x, y in zip(sorted(offs), sorted(offs)[1:]))}


def ever_set(rom_path):
    """The story bits some event of the ROM sets."""
    rom = event_diff.rom_for(rom_path)
    event_layout.grow_code_ranges(rom)
    return {i.args["bit"][0] for i in E.Program(rom).walk_all().code.values() if i.name == "bit_set" and "bit" in i.args}


def who(actor):
    return GUESTS.get(actor, actor + 1)


def words(text):
    text = re.sub(r"<[^>]*>|\(FULL_SPACE\)", " ", text)       # (an indent in the remaster's letters)
    text = re.sub(r"(?m)^\s*[\w ?.'-]{2,16}:", " ", text)          # who speaks
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).split()
