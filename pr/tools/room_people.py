"""People and things to talk to in the rooms room_clones.Cloner makes, and in the game's own rooms it changes.

A copied SNES map has nobody in it but those the mod puts there. The mod lists them by SNES map and tile, with the look
and what happens when the party talks to them (PR script instructions, pr_script.op); where each stands in the Pixel
Remaster's room, how the party reaches it, its object, its scripts and when it is there are done here:

  Cloner(..., people={SNES map: [Person(...), ...]}, no_saves={SNES maps})

  Person(at=(x, y), look=PR asset, talk=function (Scripts) -> instructions, facing=2, thing=False, gone=None)

    at      the SNES tile. `facing`: SNES facing (0 up, 1 right, 2 down, 3 left).
    look    the PR's picture (asset_id): a person's, or with `thing` an object's (magicite, a save point's sparkle).
    talk    gives the instructions of the script it runs, from the label "Main" on; None: it doesn't speak. It gets a
            Scripts: `.me` the entity's id in the room, `.more(instructions)` -> the name of a further script of the room
            (what a battle or a change of map goes on with), `.named(name, document)` one under a name the game asks
            for, `.leave()` -> instructions that take it out of sight.
    gone    a story flag (category, index): once it is set, the room opens without this one.

`no_saves`: maps whose save points the mod took away.

A person with `gone` is an entity layer of its own (ev_*.json) which the room's map script puts in while the flag is
clear, as the game's rooms do with theirs; the others are among the room's own objects. The game's counters work: a
person behind one keeps the object that passes the talk on (RelayInteraction).
"""
import collections
import copy
import json
import os

import mod_maps as MM
import pr_script as PS
import room_doors as D
import snes_event_common as SE
import snes_rooms as R
from prkit import room_walk as W

FIRST_ENTITY = 900                     # their entity ids in a room: the game's stay far below
SAVE_POINT, SPARKLE, RELAY = 9, "savepoint", 16           # the save point's two objects; a counter's talk
SAVE_LESSON = 20                       # the script of the trigger on every save point: the first one's explanation
EQ = "＝"
# a thing's properties, as the game's magicite to pick up has them
THING_PROPS = [("accept_action_direction", "int", 15), ("action_id", "int", 2), ("affected", "bool", True),
               ("asset_id", "int", 0), ("birdview_puppet", "bool", False), ("blend_type", "int", 0),
               ("building", "bool", False), ("collision", "bool", True), ("direction", "int", 15),
               ("entity_id", "int", 0), ("flight_altitude_ratio", "float", 1), ("front", "bool", False),
               ("interactive_icon_h_offset", "int", 0), ("interactive_icon_type", "int", 0),
               ("interactive_icon_v_offset", "int", 0), ("link_object_id", "int", 0), ("object_id", "int", 0),
               ("object_type", "int", 10), ("play_on_awake", "bool", True), ("script_id", "int", 0),
               ("split", "bool", False), ("talk_target_transportation_ids", "string", ""),
               ("visible_minimap", "bool", False), ("zoffset", "int", 1)]
THING_GID = 1003

Person = collections.namedtuple("Person", "at look talk facing thing gone", defaults=(None, 2, False, None))


def thing_object(x, y, entity, look, script_id, name):
    """A thing one can examine (a Tiled tile object; its y is the tile's bottom edge) at PR tile (x, y)."""
    values = {"asset_id": look, "entity_id": entity, "script_id": script_id, "action_id": 2 if script_id else 0}
    return {"gid": THING_GID, "height": 16, "id": entity, "name": name, "rotation": 0, "type": "", "visible": True,
            "width": 16, "x": x * 16, "y": (y + 1) * 16,
            "properties": [{"name": n, "type": t, "value": values.get(n, v)} for n, t, v in THING_PROPS]}


def layer(name, group, objects):
    """An entity layer file with these objects, as the game's ev_*.json are."""
    return {"id": 20, "name": name, "opacity": 1, "type": "group", "visible": True, "x": 0, "y": 0, "width": 0, "height": 0,
            "layers": [{"draworder": "topdown", "id": 21, "name": group, "objects": objects, "opacity": 1,
                        "type": "objectgroup", "visible": True, "x": 0, "y": 0}]}


def script(name, ops):
    """A field script of these instructions; "@name" is the instruction label(name) is at."""
    ops = copy.deepcopy(list(ops))
    PS._resolve(ops, 0)
    return {"SystemFlag": {"SkipInitialize": 0, "KeepPlayerPuppet": 0, "KeepBadStatusVisual": 0, "RidingVehicle": 0},
            "Segments": [{"Label": "Main", "EntryPoint": 0, "Count": len(ops)}], "ScriptLocal": ["なし"],
            "ScriptLocalValue": [0], "Animations": [], "Mnemonics": ops, "Name": name, "Title": {"main": name, "sub": ""}}


class Scripts:
    """What a person's `talk` is given, to write its scripts with."""

    def __init__(self, me, name, files):
        self.me, self.name, self.files = me, name, files

    def more(self, ops):
        """A further script of the room with these instructions. -> its name."""
        name = f"{self.name}_{len(self.files) + 1}"
        self.files[name] = None                       # the name is taken before its own instructions ask for one
        self.files[name] = script(name, [PS.label("Main"), *(ops(self) if callable(ops) else ops)])
        return name

    def named(self, name, doc):
        """A further script of the room under a name of its own: one the game goes on with by name."""
        self.files[name] = doc

    def leave(self):
        """Instructions that take this one out of sight at once (put its flag beside them)."""
        k = len(self.files)
        return [PS.op("SetPuppet", i=[0, self.me, f"@gone_{k}"], kind=2), PS.op("ExecPuppet", kind=2),
                PS.op("Jump", i=[f"@after_{k}"]),
                PS.label(f"gone_{k}", kind=2), PS.op("Hide", kind=2), PS.op("Exit", kind=2), PS.label(f"after_{k}")]


class People:
    """The people of a Cloner's rooms."""

    def __init__(self, cloner, people=None, no_saves=()):
        self.c, self.people, self.no_saves = cloner, dict(people or {}), set(no_saves)
        self.placed = []                         # {"map", "room", "at", "look", "script", "gone"}, for reports and tests

    # --- where --------------------------------------------------------------------------------------------------------
    def rooms(self, m):
        """[(PR map id, room's name, the PR room its floor is of, the index's entry, the doors one comes in by)]"""
        c = self.c
        if m in c.copies:
            return [(r.map_id, r.name, r.pr, r.entry, sorted(r.exits)) for r in c.of[m]]
        return [(c.ids[r["pr"]], r["pr"], r["pr"], r, sorted(int(i) for i in r["doors"])) for r in D.own_rooms(m)]

    def floor(self, pr, entry, doors):
        return self.c._room(pr).reach(self.c.landing_cells(entry, [i for i in doors if self._lands(entry, i)]))

    @staticmethod
    def _lands(entry, i):
        rec = entry["doors"][str(i)]
        return "in" in rec or "land" in rec

    def stand(self, m, at):
        """(room, PR layer, x, y) of the first of a map's rooms where the party can talk to someone at this SNES tile:
        from beside it, or across a counter."""
        for room in self.rooms(m):
            _, _, pr, entry, doors = room
            x, y = at[0] + entry["dx"], at[1] + entry["dy"]
            floor = self.floor(pr, entry, doors)
            for dx, dy in ((0, 1), (0, -1), (-1, 0), (1, 0)):
                across = self._relay(pr, x + dx, y + dy)
                for n in range(3):
                    if (n, x + dx, y + dy) in floor or across and (n, x + 2 * dx, y + 2 * dy) in floor:
                        return room, n, x, y
        return None

    def _relay(self, pr, x, y):
        return any((x, y) in W.cells(o) for _, o, _ in self.c._room(pr).of_type(RELAY))

    # --- what ---------------------------------------------------------------------------------------------------------
    def into(self, m, room_id, doc, keep_relays=False):
        """The people of SNES map `m` who stand in one of its rooms: objects and layers. doc: the room's entity file, which
        takes those that are always there. -> {layer name: its document}, instructions for the map script."""
        layers, ops, k = {}, [], 0
        for n, who in enumerate(self.people.get(m, ())):
            at = self.stand(m, who.at)
            if at is None:
                if room_id == self.rooms(m)[0][0]:           # said once, for the first of the map's rooms
                    self.c.problems.append(f"people of {m}: nobody can get to {who.at}")
                continue
            (map_id, name, pr, _, _), n_layer, x, y = at
            if map_id != room_id:
                continue
            entity, sid = FIRST_ENTITY + n, 0
            if who.talk:
                sid = self.c.doors.own_script(name, lambda s, me=entity, talk=who.talk: self._scripts(s, me, talk))
            obj = thing_object(x, y, entity, who.look, sid, f"person_{n}") if who.thing else \
                SE.npc_object(x, y, entity, who.look, MM.DIRECTION[who.facing], sid, f"person_{n}")
            if keep_relays:
                relays = [o for _, o, _ in self.c._room(pr).of_type(RELAY)
                          if any(D._far(a, (x, y)) == 1 for a in W.cells(o))]
                R.put_objects(doc, W.LAYERS[n_layer], copy.deepcopy(relays))
            if who.gone is None:
                R.put_objects(doc, W.LAYERS[n_layer], [obj])
            else:
                lay = f"ev_{name[4:]}_{k}".lower()
                k += 1
                layers[lay] = layer(lay, W.LAYERS[n_layer], [obj])
                ops += [PS.op("Branch", i=[who.gone[1], 1, f"@without_{k}"], s=[who.gone[0], EQ, "imm"]),
                        PS.op("SetEntities", s=[lay]), PS.label(f"without_{k}")]
            self.placed.append({"snes": m, "map": map_id, "room": name, "at": [x, y], "snes_at": list(who.at),
                                "look": who.look, "script": sid, "entity": entity, "gone": who.gone and list(who.gone)})
        return layers, ops

    @staticmethod
    def _scripts(name, me, talk):
        """{script name: document} of what someone does when talked to, the first being the talk itself."""
        more = {}
        first = script(name, [PS.label("Main"), *talk(Scripts(me, name, more))])
        return {name: first, **more}

    # --- a copy -------------------------------------------------------------------------------------------------------
    def in_copy(self, c):
        """The people of a copied room, into the files clone_map wrote for it."""
        if c.snes not in self.people:
            return
        folder = c.name.rsplit("_", 1)[0]
        group, base = R.group_of(c.pr), f"{R.RES}/{folder}"
        path = os.path.join(self.c.out, group, *base.split("/"), c.name)
        file = os.path.join(path, "entity_default.json")
        with open(file, encoding="utf-8") as f:
            doc = json.load(f)
        layers, ops = self.into(c.snes, c.map_id, doc, keep_relays=True)
        self._put(file, doc)
        if not layers:
            return
        for name, lay in layers.items():
            self._put(os.path.join(path, name + ".json"), lay)
        file = os.path.join(path, f"sc_map_{c.name[4:].lower()}.json")
        with open(file, encoding="utf-8") as f:
            sc = json.load(f)
        PS.hook(sc, 1, "people", ops)
        self._put(file, sc)
        PS.list_in_map(self.c.out, group, folder, c.name, entities=sorted(layers))
        R.add_keys(self.c.out, group, "room_clones", [(f"{c.name}/{n}", f"{base}/{c.name}/{n}") for n in sorted(layers)] +
                   [("package", f"{base}/package")])
        self.c.written |= {f"{group}/{base}/{c.name}/{n}.json" for n in layers} | \
            {f"{group}/{base}/package.json", f"{group}/keys/room_clones.json"}

    @staticmethod
    def _put(path, doc):
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps(doc, ensure_ascii=False))

    # --- the game's own rooms ---------------------------------------------------------------------------------------
    def in_game(self):
        """The people of the maps that stay the game's own, and the save points that are gone, into its changed rooms."""
        for m in sorted((set(self.people) | self.no_saves) - set(self.c.copies)):
            for map_id, _, pr, _, _ in self.rooms(m):
                doc = self.c.doc(pr, out=self.c.out)
                if m in self.no_saves:
                    without_saves(doc)
                layers, _ = self.into(m, map_id, doc)
                if layers:
                    self.c.problems.append(f"people of {m}: only a copied room can have people who go away")


def without_saves(doc):
    """A room's entity file with its save points gone: the trigger, the sparkle and the first one's explanation."""
    at = {cell for lay in W.object_layers(doc) for o in lay.get("objects") or [] for cell in W.cells(o)
          if W.props(o).get("object_type") == SAVE_POINT}

    def stays(o):
        p = W.props(o)
        return not (p.get("object_type") == SAVE_POINT or o.get("name") == SPARKLE or
                    p.get("script_id") == SAVE_LESSON and at & set(W.cells(o)))
    for lay in W.object_layers(doc):
        if lay.get("objects"):
            lay["objects"] = [o for o in lay["objects"] if stays(o)]
    return len(at)
