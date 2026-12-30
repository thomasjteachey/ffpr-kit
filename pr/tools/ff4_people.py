"""The people of an FF IV SNES mod's rooms in the remaster (kit): one object for each NPC of the SNES maps, and none of the
remaster's own.

The remaster puts its people where its own story wants them: in a room's default layer, and in story layers that the
room's load script brings on by its own flags. A port runs the SNES game's events, which know none of those flags. So

  clear(map_port)       takes the remaster's people, scripted objects and scene pictures out of every room of the port, and
                        its load script with them (the last step of ff4_map_port, before the rooms are written);
  People(rom, ...)      reads the mod's NPCs as InitNPCs does (field/npc.asm): the cell, the facing, the way one moves, the
                        looks; place() gives each one an object of its own in every room its map has.

What a look byte says (field/npc.asm): bits 0-1 the facing, 2-3 the palette, 10 turns to whoever speaks to it, 20 steps in
place, 40 and 80 the speed. Bit 7 of the x: it wanders. A wanderer steps only onto tiles with its own tile's properties
(levels and wall bit), half its steps the way it already goes, and stands as long after a cell as the cell took.
The kit's plugin does the rest (PrKit/Events: SnesEventRouter shows each object by its SNES switch, SnesWalkers gives the
wanderers their ground and pace).
"""
import collections
import json
import os

import ff4_events as E
import ff4_map_port as MP
import ff4_sprites as FS
import snes_event_common as C

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
WANDERS, TURNS, STEPS = 0x80, 0x10, 0x20
SAME_TILE = 0x83            # what a wanderer's next tile must share with its own (_00bfe3)
SIZE = 32                   # a map's cells a side
NOBODY = 0x65               # the empty sprite
FAR = 35.0                  # a palette further than this from every one the remaster has the sprite in: repainted (looks)
REPAINT_FIRST = 1000        # mapobject.csv ids of the repainted figures
MOVES = {1: "mo_ff4_b012_c00", 2: "mo_ff4_b017_c00", 4: "mo_ff4_e008_c00"}     # {pictures in turn: a thing of the remaster's that has as many}
# kinds of object (MapConstants.ObjectType)
POINT, REGION, DOOR, TO_LAYER, PERSON, CHEST, OPENER, SAVE_POINT, EFFECT, AREA, COUNTER = 0, 1, 3, 4, 6, 7, 8, 9, 11, 13, 16
SPOT = 5
PEOPLE = {2, 5, 6, 10, 13, 17, 21}          # events, spots, people, things that move, their grounds, shopkeepers, vehicles
SCENE_EFFECT, ROOM_EFFECT = "_e_", "_m_"    # an effect's group: a scene's, a room's (torches, water, light)
VISITED = "ScenarioFlag4"                   # the flags the map menu goes by: this place has been visited


# --- the rooms without the remaster's people ---------------------------------------------------------------------------

def stays(p, effect):
    """Whether an object of the remaster's stays in a room: what the room is made of, not who is in it or what happens
    there. p: its properties, effect: the name of its effect's group."""
    kind = p.get("object_type")
    if kind == EFFECT:
        return ROOM_EFFECT in effect
    return kind not in PEOPLE


def visits(script):
    """The commands of a load script that note the place as visited."""
    return [x for x in (script or {}).get("Mnemonics", ()) if x["mnemonic"] == "SetFlag" and x["operands"]["sValues"][0] == VISITED]


def load_script(empty, marks):
    """A room's load script with nothing in it but `marks`. empty: MapPort.R._map_script's."""
    m = empty["Mnemonics"]
    empty["Mnemonics"] = [m[0], *json.loads(json.dumps(marks)), m[-1]]
    empty["Segments"] = [{"Label": "Main", "EntryPoint": 0, "Count": len(empty["Mnemonics"])}]
    return empty


def clear(mp):
    """Takes the remaster's people and story out of every room the port's maps have (mp: ff4_map_port.MapPort). A room keeps
    its load script's note that the place was visited; a room made new gets it from the game's room of its map. A thing of
    the remaster's that stood in the way where nobody walks on the SNES either stays as that: an unseen thing in the way."""
    R = mp.R
    groups = {int(i): r["asset_name"] for i, r in mp.mm.table("mapobject").rows.items()}
    game = E.alignment()
    done, tally = set(), collections.Counter()
    rooms = {m: [r[:4] for r in rows] for m, rows in E.FE.rooms_in_use(mp.world.rom, game).items()}
    rooms.update({m: [r[:4] for r in rows] for m, rows in mp.place.items() if rows})
    scripts = {}

    def script_of(name):
        if name not in scripts:
            scripts[name] = E.FE.room_script(name)
        return scripts[name]
    for m, rows in sorted(rooms.items()):
        if E.is_world(m):
            continue
        host = next((r[1] for r in game.get(m, ()) if visits(script_of(r[1]))), None)
        for _pid, name, dx, dy in rows:
            if name in done:
                continue
            done.add(name)
            room = mp.room(name)
            open_cells = mp.world.levels(m).states
            gone = []
            for _l, o, p, (x, y) in room.objects():
                if stays(p, groups.get(int(p.get("asset_id") or 0), "")):
                    continue
                if p["object_type"] == SPOT and p.get("collision") and 0 <= x - dx < SIZE and 0 <= y - dy < SIZE and (x - dx, y - dy) not in open_cells:
                    room.set(o, asset_id=0, action_id=0, script_id=0, entity_id=0, interactive_icon_type=0)
                    tally["things in the way"] += 1
                else:
                    gone.append(o)
            room.remove(*gone)
            tally["tiles that move"] += tile_animations(room)
            mp.secret_doors(m, room, dx, dy)
            room.touched.add("entity_default")
            room.cleared = True
            tally["objects"] += len(gone)
            like = name if not room.new else host
            if like is None or script_of(like) is None:
                continue
            doc = load_script(R._map_script(E.room_dir(like), like, name), visits(script_of(like)))
            # (the game's own file name: its script.csv row and package entry stay as they are)
            room.scripts[next(k for k in room.scripts if k.lower() == f"sc_map_{name[4:].lower()}") if room.new else file_name(E.room_dir(name), name)] = doc
            tally["load scripts"] += 1
    mp.log(f"rooms: the remaster's people out of {len(done)} rooms: " + ", ".join(f"{n} {k}" for k, n in tally.items()))
    return tally


def one_use(mp, looks):
    """The game loads a figure once, as whatever names it first: a thing's one picture, or somebody with all their movements
    (MapManager.entityAssetLoadList goes by the group's name alone), and a room that needs the other never opens. So a story
    layer of the remaster's that has a thing of a figure the mod's people use (looks: their mapobject ids) leaves its
    room's package. Returns [(room, layer)]; a layer that a scene of the port puts up can't go: ValueError."""
    groups = {int(i): r["asset_name"] for i, r in mp.mm.table("mapobject").rows.items()}
    out, figures = [], {groups[k] for k in looks}
    for room in mp.files.values():
        if not room.cleared or not room.source:
            continue
        for file in sorted(os.listdir(room.source)):
            if not (file.startswith("ev_") and file.endswith(".json")):
                continue
            with open(os.path.join(room.source, file), encoding="utf-8-sig") as f:
                things = {groups.get(int(p.get("asset_id") or 0)) for lay in MP.walk(json.load(f)["layers"]) for o in lay.get("objects") or ()
                          if (p := MP.props(o)).get("object_type") == SPOT}
            if not things & figures:
                continue
            layer = file[:-5]
            if any(layer in x["operands"]["sValues"] for s in room.scripts.values() for x in s.get("Mnemonics", ())):
                raise ValueError(f"{room.name}: {layer} has {sorted(things & figures)} as a thing, and a scene of the port puts it up")
            package = mp.package(room)
            entry = next(e for e in package["map"] if e["name"] == room.name)
            entry["entity"] = [e for e in entry.get("entity") or [] if e["name"] != layer]
            mp.mm.asset(room.group, f"{MP.RES}/{room.folder}/package.json", package)
            out.append((room.name, layer))
    return out


def tile_animations(room):
    """The tiles that move only in the remaster's story layers (a bridge that falls), kept: they lie still until something
    plays them. Returns how many."""
    if room.new:
        return 0
    have, n = {at for _l, _o, _p, at in room.objects(REGION)}, 0
    for f in sorted(os.listdir(room.source)):
        if f.startswith("ev_") and f.endswith(".json"):
            with open(os.path.join(room.source, f), encoding="utf-8-sig") as src:
                layers = [lay for lay in MP.walk(json.load(src)["layers"]) if lay.get("objects")]
            for lay in layers:
                for o in lay["objects"]:
                    p, at = MP.props(o), MP.cell_of(o)
                    if p.get("object_type") == REGION and at not in have:
                        have.add(at)
                        props = {k: v for k, v in p.items() if k not in ("entity_id", "object_id")}
                        # A reversed story layer builds the bridge when that scene loads. In
                        # the permanent layer it must start intact, then fall on the cue.
                        if props.get("reverse"):
                            props["reverse"] = False
                        room.add(REGION, at, props, layer=lay["name"], name=o["name"])
                        n += 1
    return n


def file_name(folder, room):
    """The name of a room's load script file, as the game spells it."""
    return next(f[:-5] for f in os.listdir(folder) if f.lower() == f"sc_map_{room[4:].lower()}.json")


# --- the SNES game's people --------------------------------------------------------------------------------------------

Person = collections.namedtuple("Person", "slot npc x y sprite palette facing speed wanders turns steps")


class Looks:
    """What the remaster draws for a sprite in a palette (data/ff4_npc_looks.json)."""

    def __init__(self, sprites, vanilla):
        with open(os.path.join(DATA, "ff4_npc_looks.json"), encoding="utf-8") as f:
            d = json.load(f)
        self.table = {int(s, 16): rows for s, rows in d["looks"].items()}
        self.poses = {int(s, 16): v for s, v in d["poses"].items()}
        self.unseen, self.tiles, self.drawn = ({int(s, 16) for s in d[k]} for k in ("unseen", "tiles", "drawn"))
        self.effects = set(d["effects"])
        self.sprites, self.vanilla, self.far = sprites, vanilla, {}

    def distance(self, sprite, mine, theirs):
        """How far a sprite in the mod's palette `mine` is from itself in the game's palette `theirs`: its pixels' mean."""
        used = collections.Counter(v for row in self.vanilla.front(sprite) for v in row if v)
        a, b = self.sprites.colors(*mine), self.vanilla.colors(*theirs)
        total = sum(n * sum((p - q) ** 2 for p, q in zip(a[v], b[v])) ** .5 for v, n in used.items())
        return total / max(1, sum(used.values()))

    def of(self, sprite, palette):
        """(PR look, the palette it was drawn from, how far that is), or None: nothing to draw."""
        if sprite in self.unseen or sprite in self.tiles:
            return None
        rows = self.table.get(sprite)
        if not rows:
            raise KeyError(f"no look for sprite {sprite:02X}")
        if "p" in rows or "*" in rows:
            return rows.get("p") or rows["*"], palette, 0.0
        near = min((self.distance(sprite, palette, ("n", int(k))), k != str(palette[1]), int(k), a) for k, a in rows.items())
        return near[3], ("n", near[2]), near[0]


class People:
    """The NPCs of a mod's maps. world: its ff4_ways.World; vanilla: the game's own ROM; rule: {"first": the first sprite
    number that stands for one of the party, "members": [(event flag, sprite)]}, a mod's own (the k-th sprite of the rule is
    the k-th of these whose flag is set, nobody when there are fewer); own: {sprite: file offset} of sprites it keeps elsewhere;
    looks: {sprite: {palette, or "*" in any: PR look}} for what the mod drew over a sprite."""

    def __init__(self, data, world, vanilla, rule=None, own=None, looks=None):
        self.rom, self.world, self.rule = world.rom, world, rule
        self.looks = Looks(FS.Sprites(data, own), FS.Sprites(vanilla))
        for s, rows in (looks or {}).items():
            self.looks.table[s] = {str(k): v for k, v in rows.items()}
        self.props = [bytes(p) for p in self.rom.map_props()]
        self.cases = self.rom.npc_scripts()
        self.grounds, self._index = [], {}
        self.tally = collections.Counter()
        self.repaints = {}          # {(sprite, palette, it moves): (its mapobject id, the remaster's look, the palette that is in)}

    def of(self, m):
        """[Person] of a map, in slot order."""
        out, sprites = [], self.rom.npc_sprites()[m]
        for slot, npc, x, y, bits, look in self.rom.npc_rows()[m]:
            s = sprites[slot]
            out.append(Person(slot, npc, x, y, s, FS.palette(s, look, self.props[m]), look & 3, look >> 6, bool(bits & WANDERS),
                              bool(look & TURNS), bool(look & STEPS)))
        return out

    def talks(self, npc):
        """Whether speaking to it does anything: one of its cases runs an event."""
        return any(ev for _c, ev in self.cases[npc][0]) if npc < len(self.cases) else False

    def ground(self, m, x, y):
        """The cells a wanderer standing on (x, y) can come to, nobody in its way."""
        tiles = self.world.tiles(m)
        kind = tiles[y][x][0] & SAME_TILE if x < SIZE and y < SIZE else None
        seen, todo = {(x, y)}, [(x, y)]
        while todo:
            a, b = todo.pop()
            for c in ((a + 1, b), (a - 1, b), (a, b + 1), (a, b - 1)):
                if c not in seen and 0 <= c[0] < SIZE and 0 <= c[1] < SIZE and tiles[c[1]][c[0]][0] & SAME_TILE == kind:
                    seen.add(c)
                    todo.append(c)
        return frozenset(seen)

    def ground_row(self, cells, dx, dy):
        """The package's number for a wanderer's ground in a room: [x, y, [a row's cells as bits]], in the room's cells."""
        x0, y0 = min(x for x, _y in cells), min(y for _x, y in cells)
        rows = [sum(1 << (x - x0) for x, y in cells if y == k) for k in range(y0, max(y for _x, y in cells) + 1)]
        row = (x0 + dx, y0 + dy, tuple(rows))
        if row not in self._index:
            self._index[row] = len(self.grounds)
            self.grounds.append([row[0], row[1], rows])
        return self._index[row]

    def bodies(self, person):
        """[(sprite, palette, the number of the member it is, or None)]: the pictures an NPC can have (-1: the party has fewer)."""
        if self.rule and self.rule["first"] <= person.sprite < self.rule["first"] + 0x10:
            return [(s, ("p", FS.PARTY_PALETTES[s]) if s < FS.PARTY else person.palette, k)
                    for k, s in [*enumerate(s for _flag, s in self.rule["members"]), (-1, NOBODY)]]
        return [(person.sprite, person.palette, None)]

    def place(self, maps, added, size):
        """An object for each NPC in each room of its map (added: snes_event_common.AddedPeople). size(room name) -> cells."""
        for key, d in maps.items():
            m = int(key)
            if E.is_world(m):
                continue
            pace = {p.slot: p.speed for p in self.of(m)}
            d["npcs"] = [[*row[:5], pace.get(row[0], 0)] for row in d["npcs"]]        # (how long an event's step of theirs takes)
            if not d["rooms"]:
                continue
            for p in self.of(m):
                self.tally["people"] += 1
                inside = [r for r in d["rooms"] if (at := C.row_cell(r, p.x, p.y)) and all(0 <= v < n for v, n in zip(at, size(r["name"])))]
                self.tally["off the room"] += not inside
                for r in inside or d["rooms"][:1]:
                    self.add(m, p, r, added, off=not inside)
        return self.tally

    def add(self, m, p, r, added, off=False):
        """off: beside the room the remaster has of the map (its second copy of a corridor, a row above the walls): out of sight there."""
        at = C.row_cell(r, p.x, p.y, anyway=True)
        dx, dy = at[0] - p.x, at[1] - p.y
        ground = self.ground(m, p.x, p.y) if p.wanders else None
        for sprite, palette, member in self.bodies(p):
            look = self.looks.of(sprite, palette)
            more, place, bit = {"facing": p.facing, "talks": self.talks(p.npc)}, (r["id"], r["name"], dx, dy), E.NPC_BIT + p.npc
            effect = look is not None and look[0] in self.looks.effects
            if look is None or effect:
                more["body"] = "spot"
            else:
                if sprite in self.looks.poses:
                    more["pose"] = self.looks.poses[sprite]
                if sprite >= FS.FIGURES:        # (a thing has no sides, and moves by itself)
                    more["thing"] = True
                else:
                    more.update({k: True for k, v in (("turns", p.turns), ("steps", p.steps)) if v})
            if off:
                more["off"] = True
            if ground is not None and len(ground) > 1 and "body" not in more:
                more.update(speed=p.speed, ground=self.ground_row(ground, dx, dy))
            if member is not None:
                more.update(rank=p.sprite - self.rule["first"], member=member)
            eid = added.add(m, p.slot, p.npc, p.x, p.y, place, r["entities"], r["triggers"],
                            0 if "body" in more else self.painted(sprite, palette, look, p.steps), bit, **more)
            if effect:          # what one sees of a fire; what one bumps into and speaks to is the spot
                added.row(m, p.slot, p.x, p.y, place, look[0], bit, body="effect", follows=eid)
            elif sprite in self.looks.tiles:            # (the room's own tiles, as the remaster's scene moves them)
                added.row(m, p.slot, p.x, p.y, place, 0, bit, body="tiles", follows=eid)
            self.tally["objects"] += 1

    def painted(self, sprite, palette, look, steps=False):
        """The mapobject id of a look in its palette: the remaster's; where it has nothing near, a repainted copy, or for a
        thing whose shape it drew another way, the mod's own pictures (steps: it moves)."""
        if look[2] <= FAR:
            return look[0]
        moves = steps and sprite in self.looks.drawn
        key = sprite, palette, moves
        if key not in self.repaints:
            self.repaints[key] = REPAINT_FIRST + len(self.repaints), look[0], look[1]
        return self.repaints[key][0]

    def write_rows(self, table):
        """The repainted figures' rows (table: mapobject), and their groups for write_art: {group: (the remaster's it moves as,
        its colors' grade or None, {frame: (width, height, rgba)})}."""
        import color_grade as CG
        groups = {}
        by_name = {r["asset_name"]: i for i, r in table.rows.items()}
        for (sprite, palette, moves), (oid, like, theirs) in sorted(self.repaints.items(), key=lambda r: r[1][0]):
            used = collections.Counter(v for row in self.looks.vanilla.front(sprite) for v in row if v)
            old, new = self.looks.vanilla.colors(*theirs), self.looks.sprites.colors(*palette)
            name = f"mo_ff4_s{sprite:02x}_{palette[0]}{palette[1]:02d}{'m' * moves}"
            if sprite in self.looks.drawn:
                n = FS.pictures(sprite) if moves else 1
                like = by_name[MOVES[n]]
                groups[name] = MOVES[n], None, {f"Default_{k:02d}": self.looks.sprites.picture(sprite, FS.THING + k, palette) for k in range(n)}
            else:
                groups[name] = table.rows[like]["asset_name"], CG.pack(CG.table([(old[v], new[v], n) for v, n in sorted(used.items())])), {}
            table.add({"asset_name": name}, copy_of=like, id=oid)
        return groups

    def document(self):
        """What the package tells the plugin beside its "added" rows."""
        out = {"grounds": self.grounds}
        if self.rule:
            out["members"] = [flag for flag, _s in self.rule["members"]]
        return out
