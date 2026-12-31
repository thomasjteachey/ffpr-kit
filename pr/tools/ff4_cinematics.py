"""The pictures and the vehicles of an FF IV SNES game's events in the remaster (kit).

An event's FD command runs code of the game's own: an airship's flight over the world, a hole that opens, a town that burns.
The remaster has nearly all of them as scenes of its own, scripts on maps of their own, with its story's flags, items, lines and
music in them. So

  Scenes(map_port).write()     (the last step of ff4_map_port, before the rooms are written) puts cuts of these scripts into the
                               rooms: the picture alone, whatever song plays, whoever is in the party (cut); what the remaster
                               has no script for (the ship's three passages) is made from the event's own steps; the few that
                               play in the event's room are effects of the remaster's, parked in these rooms (effects). It also
                               makes the worlds' layers and load scripts (tunnels, tanks, the ship at Fabul) and the scripts the
                               vehicles start (the whale, the tunnels).
  Scenes.rows(rom, ops, ...)   the event package's rows for those commands, and for the warps a party comes to by a vehicle
  Scenes.extra(maps)           what the package says of vehicles and scenes as a whole

The plugin's part: PrKit/Events/SnesEventScenes.cs, VehicleRows.cs, PrKit/Ff4/Vehicles.cs. Which row plays what is in
pr/docs/porter.md ("Pictures and vehicles").
"""
import collections
import copy
import glob
import json
import os

import ff4_events as E
import ff4_map_port as MP
import ff4_worlds as WD
import pr_script as PS
import prdata as PD
import snes_event_common as C
import vcache

GROUND, UNDER, MOON = "Map_10010", "Map_10020", "Map_10030"
WORLDS = {GROUND: 0, UNDER: 1, MOON: 2}
PREFIX = "sn_"                          # the names of the port's own scripts and layers (sn_e_0008_1, ev_sn_tunnel)
PARTY, CAMERA = -1001, 0                # a script's puppets: the party's figure, the camera
VEHICLE = -98                           # and -98 - n: transportation n

# --- the story bits only the port has (behind the NPC switches) --------------------------------------------------------
BITS = E.NPC_BIT + 512
ON_MOON, SHIP, WRECK = BITS, BITS + 1, BITS + 2     # the whale is at the moon; a ship lies at Fabul; the Enterprise is down below
# The story flags the worlds' load scripts ask for, each the remaster's own that nothing else of a port reads: {flag: event bit}
DRILL, HOOK, LAVA, TANKS, TOWER, HOLE = 0x3D, 0x36, 0x39, 0x3E, 0x42, WD.STORY["agart"][0]
FLAGS = {DRILL: 63, TANKS: 46, TOWER: 61, SHIP: 32, WRECK: 37, ON_MOON: 108}

# --- vehicles ----------------------------------------------------------------------------------------------------------
# FE's vehicle on a world -> the remaster's transportation, as it is at first
RIDES = {1: 6, 2: 7, 3: 2, 4: 3, 5: 4, 6: 5}
CHOCOBO, BLACK, ENTERPRISE, FALCON, WHALE, WHALE_MOON = 6, 7, 3, 4, 5, 11
ROWS = [[ENTERPRISE, HOOK, 10], [FALCON, LAVA, 8], [FALCON, DRILL, 9]]
CALLS = {2: "ホバー船に乗る", 3: "エンタープライズに乗る", 4: "ファルコン号に乗る", 5: "魔導船に乗る", 6: "チョコボに乗る", 7: "黒チョコボに乗る",
         8: "ファルコン号（マグマ）に乗る", 9: "ファルコン号（ドリル）に乗る", 10: "エンタープライズ（フック）に乗る", 11: "魔導船(月面用)に乗る"}
OFF = "乗り物から降りる(BGM変更なし)"
FOLLOW, FOLLOW_END = "ホバー船追従", "ホバー船追従解除"
# The chocobos' own code that has them leave (field/vehicle.asm LandChoco, BoardBkChoco): {transportation: (file offset, bytes)}.
# A mod that changed it has them wait where the party got down.
LEAVES = {CHOCOBO: (0x1E67, bytes.fromhex("a9028d0f17")), BLACK: (0x1F30, b"\x02")}
# each vehicle's place in RAM: {address of (shown, x, y, world): the remaster's transportation on each world}
PLACES = {0x171C: ENTERPRISE, 0x1720: FALCON, 0x1724: WHALE, 0x1728: "ship"}
NAMES = 0x1500                          # the characters' names in RAM, six bytes each
SHIP_AT = (222, 56)                     # Special_0d: the ship at Fabul
WRECK_COMMAND = 0x28                    # Special_28: the Enterprise lies below, and nobody boards it before event switch 32
TAKE_OFF, LANDING = E.TRIGGER_BASE + 0x54, E.TRIGGER_BASE + 0x52        # the whale's button: in, and out of it (WhaleButton)
TUNNEL_EVENT = 0xC6                     # GoUpTunnel: the first time through a hole that is shut
TUNNEL_UP = 111, 199                    # where the remaster's tunnel comes out on the ground
SHIP_FIGURE, WRECK_FIGURE, PLAIN_FALCON, TUNNEL_CELLS = 6201, 6202, 6203, 6210      # entity ids of the port's own in the worlds

# --- the pictures ------------------------------------------------------------------------------------------------------
Part = collections.namedtuple("Part", "script room layers loaded hide camera upto after drop name", defaults=(None, (), (), (), None, False, False, (), None))
# script: the remaster's; room: which, when two have it; layers: loaded before it; loaded: those its world has by then; hide:
# entities out of sight at its start; camera: the cell the picture opens on (the script itself doesn't say); upto, after: the
# part through its first fade to black, the part behind it; drop: figures it can do without
P = Part
OPENS, CLOSES = "opens", "closes"       # FD 0E: the hole at Agart, as the event's next write of its switch says
PICTURES = {
    0x00: [P("sc_e_0001")],
    0x01: [P("sc_e_0001_6")],
    # The cut starts with the party hidden and the camera already at Damcyan. The original party's
    # Route from the PR approach never completes here. It holds track 0 through the raid and into battle.
    0x03: [P("sc_e_0015", layers=("ev_e_0015", "ev_e_0015_2"), loaded=("ev_e_0015_1",), hide=(1019,),
             camera=(125, 54), drop=(PARTY,))],
    0x04: [P("sc_e_0008_1")],
    0x09: [P("sc_e_0006_2", room="Map_40001")],
    0x0E: {OPENS: [P("sc_e_0045_1")], CLOSES: [P("sc_e_0053_10")]},
    0x0F: [P("sc_e_0023_5")], 0x10: [P("sc_e_0023_7")], 0x11: [P("sc_e_0023_9")],
    0x12: [P("sc_e_0034_9")], 0x13: [P("sc_e_0034_11")],
    0x14: [P("sc_e_0040", layers=("ev_e_0040",), camera=(41, 70))],
    0x16: [P("sc_e_0046_2")], 0x17: [P("sc_e_0053_3")],
    0x1F: [P("sc_e_0068_5")],
    0x20: [P("sc_e_0070_1"), P("sc_e_0070_2"), P("sc_e_0070_3")],
    0x21: [P("sc_e_0070_5")], 0x22: [P("sc_e_0070_7")], 0x23: [P("sc_e_0070_10")], 0x24: [P("sc_e_0070_14")],
    0x25: [P("sc_e_0070_16")], 0x26: [P("sc_e_0070_18")], 0x27: [P("sc_e_0070_20")],
    0x29: [P("sc_e_0068_3")], 0x2A: [P("sc_e_0068_7")],
    0x2B: [P("sc_goup_1", layers=("ev_e_0040_1",), camera=(41, 70))],
    0x2C: [P("sc_godown_1_1", drop=(1019,))],
    0x30: [P("sc_e_0072_4"), P("sc_e_0072_5"), P("sc_e_0072_6")],
    0x32: [P("sc_e_0030_1", room="Map_40002")],
    0x34: [P("sc_e_0161_1", room="Map_40008")],
    0x35: [P("sc_e_0074_7", after=True, name="sn_e_0074_7b")],
    0x37: [P("sc_e_0074_7", upto=True)],
    0x38: [P("sc_e_0074_19", upto=True, drop=(5, 2, 1))],
    0x39: [P("sc_e_0074_21")],
    0x3B: [P("sc_e_0053_1")],
    0x40: [P("sc_e_0072_2")],
}
# what needs nothing in the remaster, and why
NOTHING = {0x05: "a tent's picture: the item's own", 0x0A: "Teleport's: the spell's own", 0x0B: "Teleport's: the spell's own",
           0x15: "off the airship: the warp's row has it land", 0x1D: "the last way in forgotten: the remaster keeps none"}
TWICE = {0x18: [[P("sc_e_0053_5")], [P("sc_e_0053_7")]]}        # one command, another scene each time an event gets to it
DWARVES = {26: "sc_e_0048", 23: "sc_e_0049", 22: "sc_e_0050"}   # FD 36, in the party's place: the PR row it stands on
MOON_UP = [P("sc_ship_0003_1"), P("sc_ship_0003_2")]            # FD 2F: the whale to the moon, and back
MOON_DOWN = [P("sc_ship_0004_1"), P("sc_ship_0004_2")]
FADES_OUT = {0x2C}                      # ends black, though the remaster's scene goes on with the picture on

# a scene's commands that are the remaster's story, not the picture
STORY = {"StopBGM", "PlayBGM", "PauseBGM", "ReplayBgm", "SyncBGM", "SetFlag", "ResetFlag", "AutoSave", "ChangeScript", "RemoveCondition",
         "RecoveryHP", "RecoveryMP", "RemoveTelepoCache", "Msg", "MsgFunfare", "Select", "GetItem", "RemoveItem", "SetVehicle", "LoseVehicle",
         "OnTheVehicle", "HideMob", "RestoreMob", "PlayEnvSe", "StopEnvSe", "ChangeMap", "SetEventSkipMode", "OpenSaveWindow", "GoToTitle"}
SHOWN_CALLS = ("リヴァイアサンの渦", "魔導船の渦", "エピローグメッセージ", "プロローグメッセージ", "ミシディアの伝承メッセージ", "キー入力待ち",
               "スタッフロール", "エンディング：謝辞")

# --- effects of the remaster's in the event's own room -----------------------------------------------------------------
FIRST_EFFECT = 6100                     # their entity ids there
HEAL, MIST, BOMB, DANCE, BLAST = 6100, 6101, 6102, 6103, 6110
FIRES = 6104
EFFECTS = {HEAL: 276, MIST: 248, BOMB: 283, DANCE: 291, **{FIRES + k: 284 for k in range(5)}, **{BLAST + k: 250 for k in range(8)}}
WALLS, COMPUTER = (31, 32), 12          # tiles that move: the walls that close in (map 8A), the computer (map BD)
EXPLODES, BURNS = 0x23, 0x51            # sounds of the game's code
BLASTS = 0x14FC56                       # Special_0c: eight places on the screen
CENTER = 0x70                           # the party's own cell there, both ways
SCATTER = ((0, 0), (1, -1), (-1, 1), (1, 1), (-1, -1), (0, 1), (1, 0), (-1, 0))        # up to 1C pixels off, by chance
FPS = 60.0988


# --- commands ----------------------------------------------------------------------------------------------------------

def op(mnemonic, i=(), s=(), r=(), label="", kind=1):
    return PS.op(mnemonic, i, s, [float(v) for v in r], label=label, kind=kind)


def puppets(bodies, name="p", wait=True):
    """(the main commands, the blocks) that have several figures act at once. bodies: [(entity, [commands])]."""
    main = [op("SetPuppet", (k, entity, f"@{name}{k}"), kind=2) for k, (entity, _b) in enumerate(bodies)] + [op("ExecPuppet", (0 if wait else 1,), kind=2)]
    blocks = []
    for k, (_entity, body) in enumerate(bodies):
        for x in body:
            x["type"] = 2
        blocks.append([f"{name}{k}", [PS.label(f"{name}{k}", 2), *body, op("Exit", kind=2)]])       # (a SetPuppet looks for the label)
    return main, blocks


def inline(main, blocks, then):
    """The same as one run of commands for a script file: main, then a jump to `then`, the blocks behind it."""
    return [*main, op("Jump", (then,)), *(x for _name, body in blocks for x in body)]


def main_part(doc):
    seg = next(s for s in doc["Segments"] if s["Label"] == "Main")
    return range(seg["EntryPoint"], seg["EntryPoint"] + seg["Count"])


def silent(cmd):
    """The command as nothing, its label kept."""
    cmd.update(mnemonic="Nop", operands={"iValues": [0] * 8, "rValues": [0.0] * 8, "sValues": [""] * 8})


def ids(doc):
    return {MP.props(o).get("entity_id") for lay in MP.walk((doc or {}).get("layers")) for o in lay.get("objects") or ()}


def _entries():
    """{script name, lower: (PR map id, point, view)}: where the game's own ChangeMap that names a script opens, and whether in
    the airships' view (1) or from right above (0)."""
    out = {}
    for f in glob.glob(os.path.join(PD.VANILLA, "map_*", "**", "s*.json"), recursive=True):
        with open(f, encoding="utf-8-sig") as src:
            text = src.read()
        if '"ChangeMap"' in text:
            for c in json.loads(text)["Mnemonics"]:
                o = c.get("operands") or {}
                if c["mnemonic"] == "ChangeMap" and (o.get("sValues") or [""])[0]:
                    out.setdefault(o["sValues"][0].lower(), (*o["iValues"][:2], int(bool(o["iValues"][2]))))
    return out


class Scenes:
    def __init__(self, map_port):
        self.mp, self.rom, self.log = map_port, map_port.world.rom, map_port.log
        self.entries = vcache.cached("scene_entries_v2_" + E.GAME, _entries)
        self.rooms = {pid: name for name, pid in self.mp.ids.items()}
        self.events = [None] + [list(E.walk(self.rom.code, self.rom.events[e], self.rom.dl)) for e in range(1, len(self.rom.events))]
        self.lit, self.first, self.known = {}, {}, {}         # {cut: it ends with the picture on}, {PR map: point}
        self.stats = collections.Counter()

    # --- the events' commands ---

    def picture(self, pos):
        return self.rom.code[pos + 1]

    def pictures(self):
        """[(event, where it is in the event's commands, address, FD's number)]."""
        return [(e, k, pos, self.picture(pos)) for e, run in enumerate(self.events) if run for k, (pos, o, _n) in enumerate(run) if o == 0xFD]

    def warp(self, pos):
        """(SNES map, x, y, vehicle, facing) of a warp to a world, or None."""
        at = E.warp_at(self.rom.code, pos, 0xFE, 5)
        flags = self.rom.code[pos + 4]
        return (*at, flags & 0x1F, (flags >> 3) & 3) if E.is_world(at[0]) else None

    def places_of(self, e, k):
        """The SNES maps command k of event e can run on: the last warp's before it, else those the event starts on."""
        for pos, o, _n in reversed(self.events[e][:k]):
            if o == 0xFE:
                return [E.warp_at(self.rom.code, pos, o, 5)[0]]
        starts = E.map_events(self.rom)
        return sorted(m for m, evs in starts.items() if e in evs)

    # --- scripts of the remaster's, cut ---

    def script_file(self, part):
        paths = [f for f in PS.all_paths(part.script) if part.room in (None, os.path.basename(os.path.dirname(f)))]
        if len(paths) != 1:
            raise ValueError(f"{part.script}: {len(paths)} files")
        return paths[0], os.path.basename(os.path.dirname(paths[0]))

    def layer_ids(self, room, name):
        """A layer's entities, or None: the room has none of that name (loading it does nothing)."""
        doc = room.scripts.get(name)
        if doc is None:
            path = os.path.join(room.source, name + ".json")
            if not os.path.exists(path):
                return None
            with open(path, encoding="utf-8-sig") as f:
                doc = json.load(f)
        return ids(doc)

    def cut(self, part, tail=()):
        """The cut of a scene's script in its room: {"map", "point", "script"} for the package. tail: commands before its end."""
        path, rname = self.script_file(part)
        name = part.name or PREFIX + part.script.split("_", 1)[1]
        room = self.mp.room(rname)
        pid, point, view = self.entries.get(part.script.lower(), (self.mp.ids[rname], 1, 0))
        doc = PS.load_path(path)
        out = {"map": pid, "point": point, "script": name, **({"view": 1} if self.view(part, doc, view) else {})}
        if self.rooms[pid] != rname:
            raise ValueError(f"{part.script} opens on {self.rooms[pid]}, not {rname}")
        self.first.setdefault(pid, point)
        if name in room.scripts:
            return out
        doc["Name"] = name
        cmds = doc["Mnemonics"]
        # the vehicles that wait in the world are out of the picture, unless the scene takes place where one of them is (the
        # whale's own flights)
        empty = rname in WORLDS and not any(self.at_vehicle(c) for c in cmds)
        run = [i for i in main_part(doc)]
        there = ids(room.doc("entity_default", False))
        for lay in [*part.layers, *part.loaded, *(c["operands"]["sValues"][0] for c in cmds if c["mnemonic"] == "SetEntities")]:
            there |= self.layer_ids(room, lay) or set()
        blasts, channels, filled = [i for i in run if cmds[i]["mnemonic"] == "FadeOut"], set(), {}
        for i, c in enumerate(cmds):
            kind, v = c["mnemonic"], c["operands"]
            if kind == "PlaySE":
                channels.add(v["iValues"][2])
            if (kind in STORY or kind == "SysCall" and not v["sValues"][0].startswith(SHOWN_CALLS)
                    or kind == "Calc" and v["sValues"][0].startswith("ScenarioVariable")
                    or kind == "StopSE" and v["iValues"][0] not in channels
                    or kind == "SetPuppet" and self.absent(part, v["iValues"][1], there)):
                filled[kind] = filled.get(kind, 0) + 1
                silent(c)
        loads = list(part.layers)
        cut_at = None
        if part.upto or part.after:
            cut_at = blasts[0]
        if part.upto:
            run = [i for i in run if i <= cut_at]
        if part.after:
            loads += [cmds[i]["operands"]["sValues"][0] for i in run if i < cut_at and cmds[i]["mnemonic"] == "SetEntities"]
            run = [i for i in run if i > cut_at]
        shows = ["FadeIn"] * bool(part.camera) + [cmds[i]["mnemonic"] for i in run if cmds[i]["mnemonic"] in ("FadeIn", "FadeOut")]
        lit = bool(shows) and shows[-1] == "FadeIn"
        ends = self.left_on(cmds, run)
        # the end: the tail, a loop stopped, a tremor stopped, the vehicles shown again
        end = [*copy.deepcopy(list(tail)), *ends]
        if self.picture_off(part) and lit:
            end.append(op("FadeOut", (0, 0, 0, 255), r=(0.7,)))
            lit = False
        if empty:
            end.append(op("SwitchVehicleActive", (0,)))
        end = PS.append(doc, "sn_end", [*end, op("Exit")])
        for i in run:
            if cmds[i]["mnemonic"] == "Exit":
                cmds[i] = op("Jump", (end,), label=cmds[i]["label"])
        if part.upto:
            cmds[cut_at + 1] = op("Jump", (end,), label=cmds[cut_at + 1]["label"])
        # the beginning: nobody of ours in the picture
        begin = [op("SwitchVehicleActive", (1,))] if empty else []
        begin += [op("SetEntities", s=[lay]) for lay in loads]
        # a camera that goes back to the party: they wait, unseen, where the scene's picture begins, as in the remaster's story (the
        # map's arrival point is the first castle's door: the view ran across the world to it)
        back = part.camera and any(PARTY in c["operands"]["iValues"] for c in cmds if c["mnemonic"] in ("MoveTo", "Lerp", "SetPos"))
        bodies = [(PARTY, [op("Hide"), *([op("SetPos", (*part.camera, 2))] if back else [])]), *((e, [op("Hide")]) for e in part.hide)]
        if part.camera:
            bodies.append((CAMERA, [op("SetPos", (*part.camera, 2))]))
        main, blocks = puppets(bodies, "sn_p")
        begin += main
        if part.camera:
            begin.append(op("FadeIn", (0, 0, 0, 255), r=(0.7,)))
        first = next(i for i in run if cmds[i]["mnemonic"] != "Nop" or not cmds[i]["label"])
        if part.after:
            first = next(i for i in main_part(doc) if cmds[i]["mnemonic"] != "Nop" or not cmds[i]["label"])
        PS.hook(doc, first, "sn_begin", inline(begin, blocks, cut_at if part.after else "@vanilla"))
        if lit:
            doc.setdefault("SystemFlag", {})["KeepPlayerPuppet"] = 1
        self.lit[name] = lit
        self.mp.script(room, name, doc)
        self.stats["scenes"] += 1
        return out

    @staticmethod
    def at_vehicle(cmd):
        """Whether a command puts somebody where a vehicle is."""
        v = cmd["operands"]["iValues"]
        return cmd["mnemonic"] == "SetPos" and v[3] == 1 and VEHICLE - 11 <= v[4] < VEHICLE

    @staticmethod
    def view(part, doc, opens):
        """The view a scene's map opens in; for a scene cut from the middle of a script, the one the script has there."""
        for i in main_part(doc) if part.after else ():
            cmd = doc["Mnemonics"][i]
            if cmd["mnemonic"] == "FadeOut":
                break
            if cmd["mnemonic"] == "ChangeView":
                opens = cmd["operands"]["iValues"][0]
        return opens

    @staticmethod
    def picture_off(part):
        return part.script in {p.script for k in FADES_OUT for p in PICTURES[k]}

    @staticmethod
    def absent(part, entity, there):
        """Whether a scene's puppet is nobody in the port: a member of the remaster's party there, or one the scene can do
        without (part.drop). Any other that isn't there would stop the game's script for good."""
        if entity in (PARTY, CAMERA) or entity in there or VEHICLE - 11 <= entity < VEHICLE:
            return entity in part.drop
        if VEHICLE - 1 < entity < 0 or entity in part.drop:
            return True
        raise ValueError(f"{part.script}: nobody is entity {entity}")

    def left_on(self, cmds, run):
        """What a scene leaves on for the next: [commands that end it]. (A tremor, a sound that goes round.)"""
        shakes = [c for c in cmds if c["mnemonic"] == "Shake"]
        out = []
        if shakes and shakes[-1]["operands"]["iValues"][0] == 1:
            out.append(op("Shake", (0, *shakes[-1]["operands"]["iValues"][1:4])))
        plays = {}
        for c in cmds:
            v = c["operands"]["iValues"]
            if c["mnemonic"] == "PlaySE" and v[1] == 1:
                plays[v[2]] = v[0]
            elif c["mnemonic"] == "StopSE":
                plays.pop(v[0], None)
        out += [op("StopSE", (channel,), r=(0.5,)) for channel, se in sorted(plays.items()) if se in self.loops()]
        return out

    _loops = None

    def loops(self):
        """The sounds of the game's scripts that go on until they are stopped: those some script stops."""
        if Scenes._loops is None:
            Scenes._loops = frozenset(vcache.cached("looped_sounds_v1_" + E.GAME, _stopped_sounds))
        return Scenes._loops

    # --- scripts and layers of the port's own ---

    def script(self, rname, name, commands, puppet=None, keep=0, row=False):
        """A script of ours in a room: its commands, then an Exit; puppet: [[label, [commands]]] blocks behind them; keep: the
        party's figure stays as the script left it."""
        doc = {"Mnemonics": [PS.label("Main"), *commands, op("Exit")], "SystemFlag": {"SkipInitialize": 0, "KeepPlayerPuppet": keep},
               "Segments": [], "ScriptLocal": ["なし"], "ScriptLocalValue": [0], "Animations": [], "Name": name, "Title": {"main": "", "sub": ""}}
        doc["Segments"].append({"Label": "Main", "EntryPoint": 0, "Count": len(doc["Mnemonics"])})
        for lb, body in puppet or ():
            doc["Segments"].append({"Label": lb, "EntryPoint": len(doc["Mnemonics"]), "Count": len(body)})
            doc["Mnemonics"] += body
        PS._resolve(doc["Mnemonics"], 0)
        return self.mp.script(self.mp.room(rname), name, doc, row=row)

    def layer(self, rname, name, objects):
        """A layer of ours: objects [(object layer, Tiled object)], in the shape of one of the room's own."""
        room = self.mp.room(rname)
        like = next(f for f in sorted(os.listdir(room.source)) if f.startswith("ev_") and f.endswith(".json"))
        with open(os.path.join(room.source, like), encoding="utf-8-sig") as f:
            doc = json.load(f)
        groups = {lay["name"]: lay for lay in MP.walk(doc["layers"]) if lay.get("type") == "objectgroup"}
        for lay in groups.values():
            lay["objects"] = []
        for k, (at, o) in enumerate(objects):
            o["id"] = 1 + k
            groups.get(at, groups["GroundObject"])["objects"].append(o)
        doc["width"], doc["height"] = room.size()           # (a world can have grown)
        room.scripts[name] = doc
        entry = next(e for e in self.mp.package(room)["map"] if e["name"] == rname)
        entry["entity"] = [s for s in entry.get("entity") or [] if s["name"] != name] + [{"name": name, "asset": f"{rname}/{name}"}]

    def of_layer(self, rname, name, wanted):
        """[(object layer, object)]: copies of a layer's objects that `wanted`(entity, properties) keeps."""
        with open(os.path.join(self.mp.room(rname).source, name + ".json"), encoding="utf-8-sig") as f:
            doc = json.load(f)
        return [(lay["name"], copy.deepcopy(o)) for lay in MP.walk(doc["layers"]) for o in lay.get("objects") or ()
                if wanted(MP.props(o).get("entity_id"), MP.props(o))]

    @staticmethod
    def put(o, at=None, **values):
        """An object moved to a cell, with other properties."""
        if at:
            o.update(x=at[0] * MP.CELL, y=(at[1] + ("gid" in o)) * MP.CELL)
        have = {p["name"]: p for p in o["properties"]}
        for k, v in values.items():
            if k in have:
                have[k]["value"] = v
            else:
                o["properties"] += MP.typed({k: v})
        return o

    def cell(self, world, x, y):
        _pid, _name, dx, dy = self.mp.place[E.WORLD_MAP + world][0][:4]
        return x + dx, y + dy

    # --- the worlds: their layers, their load scripts, what the vehicles start ---

    def wreck_cell(self):
        """The wreck is a solid figure in the PR. Keep it off the party's disembarkation cell."""
        at = next((x, y) for v, _s, x, y, _w in self.vehicle_writes(WRECK_COMMAND) if v == ENTERPRISE)
        x, y = self.cell(1, *at)
        for e, k, _, f in self.pictures():
            if f != WRECK_COMMAND:
                continue
            for pos, op, size in self.events[e][k + 1:]:
                warp = E.warp_at(self.rom.code, pos, op, size)
                if not warp:
                    continue
                if warp == (E.WORLD_MAP + 1, *at):
                    # Use the cliff by the crash site so every approach stays open, even on reload.
                    foot = next(l for l in WD.tile_layers(self.mp.room(UNDER).doc("transportation", False))
                                if l["name"] == "Transportation01")
                    # Some worlds have a plain instead. Prefer the north side there.
                    width, height = foot["width"], foot["height"]
                    around = [(u, v) for u, v in ((x, y - 1), (x + 1, y), (x, y + 1), (x - 1, y))
                              if 0 <= u < width and 0 <= v < height]
                    return next(((u, v) for u, v in around if foot["data"][v * width + u]), around[0])
                break
        return x, y

    def worlds(self):
        from ff4_people import EFFECT
        ship = self.of_layer(GROUND, "ev_e_0023", lambda e, p: e == 193)
        self.layer(GROUND, "ev_sn_ship", [(lay, self.put(o, self.cell(0, *SHIP_AT), entity_id=SHIP_FIGURE)) for lay, o in ship])
        wreck = self.of_layer(UNDER, "ev_e_0046", lambda e, p: e == 75)
        at = self.wreck_cell()
        self.layer(UNDER, "ev_sn_wreck", [(lay, self.put(o, at, entity_id=WRECK_FIGURE)) for lay, o in wreck])
        self.tunnels()
        self.layer(UNDER, "ev_sn_tower", self.of_layer(UNDER, "ev_e_0060", lambda e, p: p["object_type"] == EFFECT))
        fight = {k: self.of_layer(UNDER, "ev_e_0048", lambda e, p, k=k: e and (e in range(41, 46) or e in range(157, 162)) == k and p["object_type"] != 2)
                 for k in (True, False)}
        self.layer(UNDER, "ev_sn_tanks", fight[True])
        self.layer(UNDER, "ev_sn_blasts", fight[False])
        flag = lambda bit, is_set, to: op("Branch", (FLAGS.get(bit, WD.STORY["agart"][1]), is_set, to), ("ScenarioFlag1", "＝", "imm"))  # noqa: E731
        load = lambda name: op("SetEntities", s=[name])                         # noqa: E731
        tunnel = [flag(HOLE, 1, "@open"), flag(DRILL, 0, "@shut"), PS.label("open"), load("ev_sn_tunnel"), PS.label("shut")]
        only = lambda bit, name: [flag(bit, 0, f"@not_{name}"), load(name), PS.label(f"not_{name}")]        # noqa: E731
        more = {GROUND: [*tunnel, *only(SHIP, "ev_sn_ship")],
                UNDER: [*tunnel, load("ev_sn_blasts"), *only(TANKS, "ev_sn_tanks"), *only(TOWER, "ev_sn_tower"), *only(WRECK, "ev_sn_wreck")]}
        for rname, ops in more.items():
            room = self.mp.room(rname)
            name = next(k for k in room.scripts if k.lower() == f"sc_map_{rname[4:]}".lower())
            doc = room.scripts[name]
            at = next(i for i in main_part(doc) if doc["Mnemonics"][i]["mnemonic"] == "Exit")
            start = PS.append(doc, "sn_layers", [*ops, op("Exit")])
            doc["Mnemonics"][at] = op("Jump", (start,), label=doc["Mnemonics"][at]["label"])
        # the whale: its button runs the SNES's own events, the way in and the landing; the game's own names stay (their
        # rows in transportation.csv, and those two in script.csv, start them)
        for rname, get_in, get_down, gps in ((GROUND, "sc_ship_0001", "sc_ship_0005", "GPSの対象を魔導船に"),
                                             (MOON, "sc_ship_0002", "sc_ship_0006", "GPSの対象を魔導船(月面用)に")):
            self.script(rname, get_in, [op("SysCall", s=[gps]), op("SysCall", s=[f"KIT:snesev_run {TAKE_OFF}"])])
            self.script(rname, get_down, [op("Wait", r=(0.7,)), op("SysCall", s=[f"KIT:snesev_run {LANDING}"])])
        fade = op("FadeIn", (0, 0, 0, 255), r=(-0.7,))
        gets_on = lambda row: [op("ShowPlayer"), op("OnTheVehicle", (row,)), op("SysCall", s=[CALLS[row]])]     # noqa: E731
        self.script(GROUND, "sn_whale", [*gets_on(WHALE), fade])
        self.script(MOON, "sn_whale", [*gets_on(WHALE_MOON), fade])
        self.script(MOON, "sn_whale_there", [*self.first_moon_arrival(), *gets_on(WHALE_MOON),
                                             op("SysCall", s=["GPSの対象を魔導船(月面用)に"]), op("Wait", r=(1.05,)), fade])
        self.script(GROUND, "sn_whale_back", [*gets_on(WHALE), op("SysCall", s=["GPSの対象を魔導船に"]), op("Wait", r=(1.05,)), fade])

        self.whale_exits()

    def whale_exits(self):
        """The cabin has no fixed parent. Its return doors lead to the parked
        ship on the current world, even after loading a save inside it."""
        scripts = self.rom.triggers_scripts()

        def cabins(entry):
            cases, _ = scripts[entry - E.TRIGGER_BASE]
            return {m for _, event in cases for m, _, _ in self.mp.world.landings(event)}

        for m in sorted(cabins(TAKE_OFF) & cabins(LANDING)):
            backs = {cell for cell, _ in self.mp.world.backs(m)}
            for _, name, dx, dy in self.mp.place.get(m, ()):
                room = self.mp.room(name)
                doors = [d for d in room.objects(MP.DOOR) if (d[3][0] - dx, d[3][1] - dy) in backs]
                if not doors:
                    continue
                sid = self.script(name, "sn_whale_exit", [
                    op("Branch", (FLAGS[ON_MOON], 1, "@moon"), ("ScenarioFlag1", "＝", "imm")),
                    op("ChangeMap", (self.mp.ids[GROUND], 1), ("sc_ship_0007_1",)), op("Exit"),
                    PS.label("moon"), op("ChangeMap", (self.mp.ids[MOON], 1), ("sc_ship_0008_1",))], row=True)
                for layer, obj, props, at in doors:
                    room.remove(obj)
                    room.add(MP.EVENT, at, {"action_id": 2, "direction": 0, "entity_id": props["entity_id"],
                                            "script_id": sid, "gimmick": False, "link_object_id": 0,
                                            "ignore_route_link_object_id": -1}, layer=layer, name="WhaleExit")

    def first_moon_arrival(self):
        """The remaster first places the lunar copy of the Whale in a story scene
        the port never runs. Give it its berth once, before OnTheVehicle can
        read the unused slot. Later flights return to where the party parked."""
        path, _ = self.script_file(P("sc_e_0072_8"))
        place, = (c for c in PS.load_path(path)["Mnemonics"]
                  if c["mnemonic"] == "SetVehicle" and c["operands"]["iValues"][0] == WHALE_MOON)
        flag = int(self.mp.mm.table("transportation")[WHALE_MOON]["release_flag"])
        group, bit = divmod(flag, 256)
        return [op("Branch", (bit, 1, "@aboard"), (f"TreasureFlag{group + 1}", "＝", "imm")),
                op("SetVehicle", place["operands"]["iValues"][:6]), PS.label("aboard")]

    def tunnels(self):
        """The ways through the hole at Agart: with any airship (the remaster has them for two), and the first time up through
        it while it is shut, that by the SNES's event."""
        event = self.rom.events[TUNNEL_EVENT]
        files = {ENTERPRISE: "2", 10: "2", FALCON: "1", 8: "1", 9: "1"}
        looks = {FALCON: 239, 8: 239}
        spots = {GROUND: self.of_layer(GROUND, "ev_e_0357", lambda e, p: p.get("target_transportation_ids") == "9"),
                 UNDER: self.of_layer(UNDER, "ev_e_0358", lambda e, p: p.get("target_transportation_ids") == "9")}
        made = {GROUND: [], UNDER: []}
        figures = {GROUND: 1081, UNDER: 134}
        for rname, entity in figures.items():               # the plain Falcon's figure, beside the one with the drill
            room = self.mp.room(rname)
            o, p = next((o, p) for _l, o, p, _c in room.objects() if p.get("entity_id") == entity)
            room.add(p["object_type"], MP.cell_of(o), {**p, "entity_id": PLAIN_FALCON, "asset_id": looks[FALCON]}, layer="GroundObject", name="PlainFalcon",
                     px=(o["x"], o["y"], o["width"], o["height"], o["gid"]))
        for row, src in files.items():
            for rname, other, way in ((GROUND, UNDER, "sc_toground_000"), (UNDER, GROUND, "sc_tounder_000")):
                names = [f"{PREFIX}{'down' if rname == GROUND else 'up'}_{row}{tail}" for tail in ("", "_1")]
                for (here, name, script) in ((rname, names[0], way + src), (other, names[1], way + src + "_1")):
                    doc = PS.load_path(next(f for f in PS.all_paths(script) if os.path.basename(os.path.dirname(f)) == here))
                    doc["Name"] = name
                    for c in doc["Mnemonics"]:
                        kind, v = c["mnemonic"], c["operands"]
                        if kind == "SetVehicle":
                            v["iValues"][0] = row
                        elif kind == "ChangeMap":
                            v["sValues"][0] = names[1]
                        elif kind == "SetPuppet" and row in looks and v["iValues"][1] == figures[here]:
                            v["iValues"][1] = PLAIN_FALCON
                        elif (kind == "SetEntities" or kind == "Branch" and v["sValues"][0] == "ScenarioFlag1" or kind == "SetFlag"
                              or kind == "SysCall" and row != 10 and FOLLOW in v["sValues"][0]):
                            silent(c)
                    if name == names[0] and here == UNDER:
                        first = next(i for i, c in enumerate(doc["Mnemonics"]) if c["mnemonic"] == "SetVehicle")
                        PS.hook(doc, first, "sn_shut", [op("Branch", (WD.STORY["agart"][1], 1, "@vanilla"), ("ScenarioFlag1", "＝", "imm")),
                                                       op("SysCall", s=[f"KIT:snesev_run {event}"]), op("Exit")])
                    sid = self.mp.script(self.mp.room(here), name, doc, row=name == names[0])
                    if sid is not None:
                        made[here] += [(lay, self.put(copy.deepcopy(o), entity_id=TUNNEL_CELLS + 10 * list(files).index(row) + n, script_id=sid, target_transportation_ids=str(row)))
                                       for n, (lay, o) in enumerate(spots[here])]
            # the first time: out of the hole the event opened
            opens = [(e, [op("CueAnim", r=(1,))]) for e in (1047, 1023, 1070)]
            main, blocks = puppets([(PARTY, [op("SetPos", TUNNEL_UP)]), *opens])
            self.script(GROUND, f"{PREFIX}rise_{row}",
                        [op("ShowPlayer"), *main,
                         op("SetVehicle", (row, 1, *TUNNEL_UP, 2, 3)), op("SysCall", s=[CALLS[row]]), op("FadeIn", (0, 0, 0, 255), r=(-0.7,))], puppet=blocks)
        for rname, objects in made.items():
            self.layer(rname, "ev_sn_tunnel", objects)

    # --- the ship's passages, from the event's own steps ---

    def steps(self, run):
        """[((dx, dy), cells)]: how the party's steps go on in a stretch of an event's commands."""
        out, code = [], self.rom.code
        times, until = 1, -1
        for pos, o, n in run:
            if pos >= until:
                times = 1
            if o == 0xEB:
                times, until = max(1, code[pos + 1]), pos + n + code[pos + 2]
            elif o in E.PARTY_STEPS:
                way = E.PARTY_STEPS[o]
                if out and out[-1][0] == way:
                    out[-1] = way, out[-1][1] + times
                else:
                    out.append((way, times))
        return out

    def passages(self):
        """The warps to the ship on the sea: {address: (the scene's script, [the addresses of the steps it shows])}."""
        out = {}
        for run in self.events[1:]:
            for k, (pos, o, _n) in enumerate(run):
                at = self.warp(pos) if o == 0xFE else None
                if not at or at[3] < 7:
                    continue
                end = next((j for j in range(k + 1, len(run)) if run[j][1] == 0xFE), len(run))
                steps = self.steps(run[k + 1:end])
                if not steps or pos in out:
                    continue
                x, y = self.cell(at[0] - E.WORLD_MAP, at[1], at[2])
                clip = {(0, -1): "WalkB", (-1, 0): "WalkL", (1, 0): "WalkR", (0, 1): "Default"}
                bodies, start = {193: [], CAMERA: []}, clip[steps[0][0]]
                cx, cy = x, y
                for (dx, dy), cells in steps:
                    cx, cy = cx + dx * cells, cy + dy * cells
                    for e, body in bodies.items():
                        body.append(op("MoveTo", (1 if dy else 0, 0, cy if dy else cx, 2, 2), [clip[dx, dy]] if e == 193 else ()))
                main, blocks = puppets([(PARTY, [op("Hide")]), (CAMERA, [op("SetPos", (x, y, 2))]), (193, [op("SetPos", (x, y, 2), [start])])], "at")
                sail, more = puppets(list(bodies.items()), "go")
                name = f"{PREFIX}sail_{len(out) + 1}"
                self.script(GROUND, name, [op("SwitchVehicleActive", (1,)), op("SetEntities", s=["ev_e_0023"]), *main, op("FadeIn", (0, 0, 0, 255), r=(0.7,)),
                                           *sail, op("SwitchVehicleActive", (0,))], puppet=blocks + more, keep=1)
                out[pos] = name, [p for p, o2, _n2 in run[k + 1:end] if E.is_actor(o2) or o2 == 0xEB]
        return out

    # --- effects in the event's own rooms ---

    EFFECT_USE = {0x02: (BOMB, DANCE), 0x06: (HEAL,), 0x07: (MIST,), 0x08: tuple(FIRES + k for k in range(5)),
                  **{f: tuple(BLAST + k for k in range(8)) for f in (0x0C, 0x1E, 0x31, 0x3A)}}

    def effects(self):
        """The effects' objects into every room a command that shows them can run in, out of sight until then."""
        port = self.mp.port
        want = collections.defaultdict(set)
        for e, k, _pos, f in self.pictures():
            for m in self.places_of(e, k) if f in self.EFFECT_USE else ():
                want[m] |= set(self.EFFECT_USE[f])
        for m, entities in sorted(want.items()):
            for _pid, name, *_at in [] if E.is_world(m) else self.mp.place.get(m) or E.alignment().get(m, ()):
                room = self.mp.room(name)
                have = {p.get("entity_id") for _l, _o, p, _c in room.objects()}
                for e in sorted(entities - have):
                    values = {n: v for n, _t, v in port.EFFECT_PROPS}
                    values.update(entity_id=e, asset_id=EFFECTS[e], play_on_awake=False, front=True)
                    room.add(values["object_type"], (-3, e - FIRST_EFFECT), values, layer="GroundObject", name="SnesEffect",
                             px=(-3 * MP.CELL, (1 + e - FIRST_EFFECT) * MP.CELL, MP.CELL, MP.CELL, 1000))
                    self.stats["effects"] += 1

    def write(self):
        self.worlds()
        self.sails = self.passages()
        self.cuts = {}
        for f, parts in PICTURES.items():
            for key, row in (parts.items() if isinstance(parts, dict) else [(None, parts)]):
                self.cuts[f, key] = [self.cut(p) for p in row]
        for f, times in TWICE.items():
            for k, row in enumerate(times):
                self.cuts[f, k] = [self.cut(p) for p in row]
        self.cuts["up"], self.cuts["down"] = [self.cut(p) for p in MOON_UP], [self.cut(p) for p in MOON_DOWN]
        self.dwarves()
        self.effects()
        table = self.mp.mm.table("transportation")
        if BLACK in self.stays():
            table.set(BLACK, "start_takeoff", 0)
        # The Tower of Babil take-off puts the camera in flight but can leave
        # the party on foot after the drill is fitted. Use ordinary boarding.
        table.set(9, "start_takeoff", 0)
        self.log("rooms: pictures and vehicles: " + ", ".join(f"{n} {k}" for k, n in sorted(self.stats.items())) + f", {len(self.sails)} passages at sea")

    def dwarves(self):
        """FD 36: the fight below, seen from where the party stands: with the dwarves' tanks and without."""
        for y, script in DWARVES.items():
            for tail, gone in (("", False), ("_none", True)):
                path = next(f for f in PS.all_paths(script) if os.path.basename(os.path.dirname(f)) == UNDER)
                doc = PS.load_path(path)
                doc["Name"] = f"{PREFIX}dwarves_{y}{tail}"
                for c in doc["Mnemonics"]:
                    e = c["operands"]["iValues"][1] if c["mnemonic"] == "SetPuppet" else None
                    if c["mnemonic"] in STORY - {"ChangeMap"} or e is not None and (gone and e in range(41, 46) or e in range(136, 141)):
                        silent(c)
                doc.setdefault("SystemFlag", {})["KeepPlayerPuppet"] = 1
                self.mp.script(self.mp.room(UNDER), doc["Name"], doc)

    # --- what the ROM's code does with the vehicles ---

    _handlers = None

    def handler(self, f):
        """The code of an FD command as instructions, from its start to the next one's (the accumulator 8 bits, X and Y 16)."""
        import snes_disasm as SD
        rom = self.rom
        if self._handlers is None:
            i = rom.van.find(E.DISPATCH, 0, 0x8000)
            fd = rom.word((rom.word(i + len(E.DISPATCH)) & 0x7FFF) + 2 * (0xFD - 0xD0)) & 0x7FFF
            table = rom.word(rom.data.index(b"\xBD", fd) + 1) & 0x7FFF
            self._handlers = [rom.word(table + 2 * k) for k in range(E.SCENES)]
        at = self._handlers[f]
        return SD.linear(SD.Rom(rom.data), at, until=min((a for a in self._handlers if a > at), default=at + 0x100), m8=True, x8=False)

    def vehicle_writes(self, f):
        """[(vehicle, shown, x, y, world)] an FD command's code writes: x and y None where it only takes the vehicle away."""
        a = x = None
        got = collections.defaultdict(dict)
        for i in self.handler(f):
            text = i.text.split()
            mn, arg = text[0], text[1] if len(text) > 1 else ""
            if mn in ("LDA", "LDX") and arg.startswith("#$"):
                a, x = (int(arg[2:], 16), x) if mn == "LDA" else (a, int(arg[2:], 16))
            elif mn in ("STA", "STX", "STZ") and arg.startswith("$17") and len(arg) == 5:
                at = int(arg[1:], 16)
                for base, v in PLACES.items():
                    if 0 <= at - base < 4:
                        value = 0 if mn == "STZ" else a if mn == "STA" else x
                        if value is None:
                            continue
                        if mn == "STX":
                            got[v].update({1: value & 0xFF, 2: value >> 8})
                        else:
                            got[v][at - base] = value
            elif mn in ("LDA", "PLA", "TXA", "TYA", "JSR", "JSL"):
                a = None
            elif mn in ("LDX", "PLX", "TAX", "INX", "DEX"):
                x = None
        return [(v, w.get(0, 1 if 1 in w else None), w.get(1), w.get(2), w.get(3, 0)) for v, w in got.items() if 1 in w or 0 in w]

    def stays(self):
        """The chocobos that wait where the party got down."""
        d, van = self.rom.data, self.rom.van
        out = []
        for row, (at, was) in LEAVES.items():
            if van[at:at + len(was)] != was:
                raise ValueError(f"the original's code at {at:04X} isn't the chocobo's")
            if d[at:at + len(was)] != was:
                out.append(row)
        return out

    def renaming(self):
        """(event bit, name) of a mod's Special_0d: once the event bit is set it gives everyone that name; or None."""
        code = self.handler(0x0D)
        to = next((i for i in code[:3] if i.mn == "JML"), None)
        if to is None:
            return None
        d = self.rom.data
        at = E.lorom(int(to.text.split()[1][1:], 16))
        body = d[at:at + 0x40]
        if body[0] != 0xAD or body[3] != 0x29:
            raise ValueError("FD 0D: other code than expected")
        bit = (int.from_bytes(body[1:3], "little") - 0x14E0) * 8 + body[4].bit_length() - 1
        k = body.find(b"\x99" + NAMES.to_bytes(2, "little")) - 4               # LDA long,X; STA $1500,Y
        if k < 0 or body[k] != 0xBF:
            raise ValueError("FD 0D: it writes no names")
        src = E.lorom(int.from_bytes(body[k + 1:k + 4], "little"))
        img = self.mp.port.mod.img             # (it knows the letters the mod drew)
        codec = img.codec(img.rip.spec("characterNames")["assembly"].get("encoding", "nullTerminated"))
        return bit, codec.decode(d[src:src + 6]).strip()

    # --- the package's rows ---

    PASSIVE = {0xD0, 0xD8, 0xDA, *range(0xC4, 0xC8), 0xE0, 0xE1, 0xE2, 0xEA, *range(0xF2, 0xF6), 0xF9, 0xFA, 0xFB}      # nobody needs to see the room for them
    DOWN_AT_ONCE = 0x15         # FD: out of the airship (Special_15)

    def rows(self, ops, sounds=None):
        """The rows of the event package this makes, into `ops` ({address: row}), on top of what is there."""
        self.sounds = sounds or {}
        mine = {}
        for e, run in enumerate(self.events):
            seen = collections.Counter()
            for k, (pos, o, _n) in enumerate(run or ()):
                if o == 0xFD:
                    f = self.picture(pos)
                    row = self.picture_row(e, k, pos, f, seen[f])
                    seen[f] += 1
                elif o == 0xFE:
                    row = self.arrival_row(e, k, pos)
                else:
                    continue
                if row:
                    mine[str(pos)] = row
        for _pos, (_name, steps) in self.sails.items():
            mine.update({str(p): {"skip": True} for p in steps})
        for pos, row in mine.items():
            have = ops.get(pos, {})
            ops[pos] = {**have, **row, "ops": have.get("ops", []) + row.get("ops", [])}
        return len(mine)

    @staticmethod
    def own():
        """What a new game begins without: (the port's own story bits, the remaster's vehicles)."""
        return (ON_MOON, SHIP, WRECK), sorted({*RIDES.values(), WHALE_MOON})

    def scene_row(self, cuts, ops=(), **more):
        return {"ops": list(ops), "scenes": cuts, **({"lit": True} if self.lit.get(cuts[-1]["script"]) else {}), **more}

    def next_bit(self, e, k, bit):
        """How the event writes an event switch next: OPENS (set), CLOSES (clear), or None."""
        return next(({0xF2: OPENS, 0xF3: CLOSES}[o] for pos, o, _n in self.events[e][k:] if o in (0xF2, 0xF3) and self.rom.code[pos + 1] == bit), None)

    def picture_row(self, e, k, pos, f, times):
        vehicles, bits = self.vehicle_ops(f)
        more = {"bits": bits} if bits else {}
        if f in (0x2D, 0x2F):
            return self.whale_row(f)
        if f == 0x0D:
            return self.ship_row(more)
        if f in NOTHING:
            return {"ops": [], "note": NOTHING[f]}
        if f == 0x36:
            return {"ops": [], "lit": True, "when": [[TANKS, 1]], "scenes": [{"script": PREFIX + "dwarves_{y}"}],
                    "else": {"ops": [], "lit": True, "scenes": [{"script": PREFIX + "dwarves_{y}_none"}]}}
        if f == 0x33:
            return {"ops": [C.pr_op("SysCall", s=["世界地図表示"], comment="the world seen from afar")]}
        if f == 0x3F:
            return {"ops": [C.pr_op("SysCall", s=["ラストバトル前の状態異常"], comment="Cecil alone stands")]}
        if f in self.EFFECT_USE or f in (0x19, 0x1A, 0x1B):
            return self.effect_row(f)
        key = self.next_bit(e, k, HOLE) if isinstance(PICTURES.get(f), dict) else times if f in TWICE else None
        cuts = self.cuts.get((f, key))
        if cuts is None:
            return {"ops": vehicles, **more} if vehicles or more else None
        if f == 0x04:
            fight = next(i for i in self.handler(f) if i.mn == "STA" and "$1800" in i.text)
            before = [i for i in self.handler(f) if i.addr < fight.addr and i.mn == "LDA"][-1]
            more["fight"] = int(before.text.split("#$")[1], 16)
        if e == TUNNEL_EVENT and key == OPENS:
            pid = self.mp.ids[GROUND]
            cuts = [*cuts, {"map": pid, "point": self.first[pid], "script": PREFIX + "rise_{riding}", "lands": E.WORLD_MAP, "view": 1}]
        return self.scene_row(cuts, vehicles, **more)

    def vehicle_ops(self, f):
        """(the PR's commands, the port's story bits) for what an FD command's code does with the vehicles."""
        ops, bits = [], []
        for v, shown, x, y, world in self.vehicle_writes(f):
            if v == "ship":
                if shown and x is None:
                    continue            # (for its picture alone)
                bits.append([SHIP, int(bool(shown))])
                continue
            if v == ENTERPRISE and (f == WRECK_COMMAND or shown == 0):
                bits.append([WRECK, int(f == WRECK_COMMAND)])
                ops.append(C.pr_op("LoseVehicle", [v], comment="the Enterprise is out of reach"))
                continue
            if x is None:
                continue
            row = WHALE_MOON if v == WHALE and world == 2 else v
            ops.append(C.pr_op("SetVehicle", [row, world + 1, *self.cell(world, x, y), 2, 3], comment="a vehicle waits there"))
            if v == WHALE:
                bits.append([ON_MOON, int(world == 2)])
        return ops, bits

    def ship_row(self, more):
        name = self.renaming()
        row = {"ops": [], **more}
        if name:
            bit, text = name
            everyone = [i for s in range(14) if (i := self.mp.port.idm.character(s)) is not None]
            row = {**row, "when": [[bit, 0]], "else": {"ops": [C.pr_op("SysCall", s=[f"KIT:rename {','.join(map(str, sorted(set(everyone))))} {text}"],
                                                                      comment="everyone's name")]}}
        return row

    def whale_row(self, f):
        """FD 2D: into the whale and up, where it is; 2F: to the other world with it. (In the airships' view from the start, as the
        remaster has it: from right above the game shows the arrival point until the whale is up.)"""
        ground, moon = self.mp.ids[GROUND], self.mp.ids[MOON]
        at = lambda pid, script, world: {"map": pid, "point": 1, "script": script, "lands": E.WORLD_MAP + world, "view": 1}      # noqa: E731
        if f == 0x2D:
            return {"ops": [], "lit": True, "when": [[ON_MOON, 0]], "scenes": [at(ground, "sn_whale", 0)],
                    "else": {"ops": [], "lit": True, "scenes": [at(moon, "sn_whale", 2)]}}
        return {"ops": [], "lit": True, "when": [[ON_MOON, 0]], "scenes": [*self.cuts["up"], at(moon, "sn_whale_there", 2)], "bits": [[ON_MOON, 1]],
                "else": {"ops": [], "lit": True, "scenes": [*self.cuts["down"], at(ground, "sn_whale_back", 0)], "bits": [[ON_MOON, 0]]}}

    def arrival_row(self, e, k, pos):
        """A warp's row: the vehicle the party comes with; the ship's passage; or that nobody sees the place before the next picture."""
        if pos in self.sails:
            name, _steps = self.sails[pos]
            pid = self.mp.ids[GROUND]
            at = self.warp(pos)
            return {"ops": [], "lit": True, "scenes": [{"map": pid, "point": self.first[pid], "script": name}],
                    **({"bits": [[SHIP, 0]]} if at[1:3] == SHIP_AT else {})}
        run, at = self.events[e], self.warp(pos)
        row, ahead, down = {}, False, False
        for p, o, _n in run[k + 1:]:
            if o == 0xFD and any(self.cuts.get((self.picture(p), key)) for key in (None, 0, 1, OPENS, CLOSES)):
                ahead = True
                break
            if o not in self.PASSIVE:
                break
        for p, o, _n in run[k + 1:]:
            if o == 0xFE:
                break
            down |= o == 0xFD and self.picture(p) == self.DOWN_AT_ONCE
        if ahead:
            row["ahead"] = True
        if at and at[3] in RIDES:
            m, x, y, v, _facing = at
            if down:
                row["ops"] = [C.pr_op("SetVehicle", [RIDES[v], m - E.WORLD_MAP + 1, *self.cell(m - E.WORLD_MAP, x, y), 2, 3], comment="it lands here")]
            elif not ahead:
                row["ride"] = RIDES[v]
                if self.rom.code[pos + 4] & 0x40:           # in the air at once; else the take-off is seen
                    row["view"] = 1
                if v == 1:
                    row["left"] = True          # (LoadMapEvent: to where the party left that world from)
        return row

    # --- the rows of the effects ---

    def sound(self, n):
        se = self.sounds.get(n)
        # PrScriptBuilder declares only local 0. Writing a sound handle to another
        # slot terminates the whole event script, including any party changes.
        return [op("PlaySE", (se, 1))] if isinstance(se, int) and se > 0 else []

    def effect_row(self, f):
        on = lambda dx=0, dy=0: op("SetPos", (dx, dy, 3, 1, PARTY))            # noqa: E731
        once, always, hide = op("PlayAnim", (0, 1), r=(1,)), op("PlayAnim", (0, -1), r=(1,)), op("Hide")
        wait = lambda frames: [op("Wait", r=(round(frames / FPS, 2),))] if frames else []      # noqa: E731
        before = []
        if f == 0x06:
            before, bodies = [op("PlaySE", (206, 1))], [(HEAL, [on(), once])]
        elif f == 0x07:
            bodies = [(MIST, [on(), op("PlaySE", (117, 1)), once, op("StopSE", (0,))])]
        elif f == 0x02:
            bodies = [(BOMB, [on(), once]), (DANCE, [*wait(330), on(), always]), (PARTY, wait(380))]
        elif f == 0x08:
            at = ((10, 10), (16, 10), (11, 15), (15, 14), (8, 18))
            before = self.sound(BURNS)
            bodies = [(BOMB, [hide]), (DANCE, [hide]), *((FIRES + k, [op("SetPos", c), copy.deepcopy(always)]) for k, c in enumerate(at))]
        elif f == 0x0C:
            d = self.rom.data[E.lorom(BLASTS):][:16]
            at = [((d[2 * k] - CENTER) // 16, (d[2 * k + 1] - CENTER) // 16) for k in range(8)]
            bodies = [(BLAST + k, [*wait(64 * k), *self.sound(EXPLODES), on(*c), copy.deepcopy(once)]) for k, c in enumerate(at)]
        elif f in (0x1E, 0x31, 0x3A):
            by, last = {}, 0
            for i in self.handler(f):
                if i.mn == "STA" and i.text.split()[1] in ("$0AD4", "$0AD5"):
                    by[i.text.split()[1]] = last
                elif i.mn == "LDA" and "#$" in i.text:
                    last = int(i.text.split("#$")[1], 16)
            dx, dy = ((by[k] - CENTER) // 16 for k in ("$0AD4", "$0AD5"))
            bodies = [(BLAST + k, [*wait(48 * k), *(self.sound(EXPLODES) if k % 4 != 3 else []), on(dx + ox, dy + oy), copy.deepcopy(once)])
                      for k, (ox, oy) in enumerate(SCATTER)]
            if f == 0x31:
                bodies.append((COMPUTER, [*wait(384), op("CueAnim", r=(1,))]))
        else:
            far = {0x19: 0.34, 0x1A: 0.68, 0x1B: 1}[f]
            bodies = [(w, [op("CueAnim", r=(far,))]) for w in WALLS]
        main, blocks = puppets(bodies, "fx")
        return {"ops": before + main, "blocks": blocks}

    def extra(self):
        """The package's words about scenes and vehicles as a whole."""
        rooms = {}
        for m, rows in self.mp.place.items():
            for pid, name, *_at in rows:
                points = [p.get("object_id") for _l, _o, p, _c in self.mp.room(name).objects(MP.POINT)]
                if points:
                    rooms[str(pid)] = min(points)
        return {"scene_back": rooms, "vehicle_rows": ROWS, "vehicle_calls": {str(k): v for k, v in CALLS.items()}, "vehicles_stay": self.stays(),
                # Field CheckTriggerWorld dispatches the Enterprise's script at cruising altitude.
                # The overworld and underground scripts each choose their own event by switch.
                "flight_entries": [[E.WORLD_MAP + world, ENTERPRISE, E.TRIGGER_BASE + script]
                                   for world, script in enumerate((0x2D, 0x2F))],
                "ride_off": {str(k): {"ops": [C.pr_op("SysCall", s=[OFF], comment="off the vehicle")]} for k in CALLS},
                "native_flags": [[0, flag, bit] for bit, flag in FLAGS.items()]}


def _stopped_sounds():
    """The sounds some script of the game's stops: [id]."""
    out = set()
    for rel in PS._script_files():
        with open(os.path.join(PD.VANILLA, rel), encoding="utf-8-sig") as f:
            text = f.read()
        if '"StopSE"' not in text:
            continue
        plays = collections.defaultdict(set)
        cmds = json.loads(text)["Mnemonics"]
        for c in cmds:
            v = (c.get("operands") or {}).get("iValues") or [0] * 8
            if c["mnemonic"] == "PlaySE" and v[1] == 1:
                plays[v[2]].add(v[0])
        for c in cmds:
            if c["mnemonic"] == "StopSE":
                out |= plays[c["operands"]["iValues"][0]]
    return sorted(out)
