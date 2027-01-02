"""PR event scripts (map_*/.../sc_e_*.json, sc_map_*.json): find, dump, edit.

A script is {"SystemFlag", "Segments": [{Label, EntryPoint, Count}], "Mnemonics": [...], "Name",
"Title", ...}; a mnemonic is {"label", "mnemonic", "operands": {"iValues", "rValues",
"sValues"}, "type" (1 main, 2 puppet), "comment"}. Jumps are mnemonic indices:
Jump/Call [target], Branch [index, value, target] [category, op, "imm"] (if
category[index] op value: goto target), SetPuppet [slot, entity, entry]. A jump to T goes on
at T + 1 (targets are labelled Nops, which never run themselves). Appending code at the end of a
script and jumping to it keeps every vanilla index unchanged (hook()).

  .venv/Scripts/python tools/pr_script.py NAME [NAME...]   (dump with indices)
"""
import copy
import csv
import fnmatch
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import prdata as P  # noqa: E402

_index = None


def _script_files():
    """Every vanilla script file, relative to the vanilla folder (cached: vcache)."""
    import vcache
    return vcache.cached("script_files_v1", lambda: [
        os.path.relpath(f, P.VANILLA) for f in glob.glob(os.path.join(P.VANILLA, "map_*", "**", "s*.json"), recursive=True)])


def index():
    """{script name: path} over every vanilla map folder."""
    global _index
    if _index is None:
        _index = {}
        for rel in _script_files():
            f = os.path.join(P.VANILLA, rel)
            _index.setdefault(os.path.splitext(os.path.basename(f))[0], f)
    return _index


_all = None


def all_paths(name):
    """Every vanilla file of a script name (some scenes exist in two maps: sc_e_0239_b)."""
    global _all
    if _all is None:
        _all = {}
        for rel in _script_files():
            f = os.path.join(P.VANILLA, rel)
            _all.setdefault(os.path.splitext(os.path.basename(f))[0].lower(), []).append(f)
    return sorted(_all.get(name.lower(), []))


def load_path(f):
    return json.load(open(f, encoding="utf-8"))


def first_choice(script):
    """The questions of a script the game doesn't have start on their first choice, as all of the SNES game's do: a third of
    the remaster's start on the second, and a script made from one of those would too. -> the script"""
    for m in script["Mnemonics"]:
        ints = m["operands"].get("iValues") or []
        if m["mnemonic"] == "Select" and any(ints[2:3]):
            m["operands"] = {**m["operands"], "iValues": [*ints[:2], 0, *ints[3:]]}
    return script


def save_path(script, out_root, f):
    """Write a script copy where Magicite serves it (its vanilla file's relative path)."""
    if not os.path.exists(f):
        first_choice(script)
    rel_ = os.path.relpath(f, P.VANILLA).replace("\\", "/")
    dest = os.path.join(out_root, *rel_.split("/"))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(script, ensure_ascii=False, separators=(",", ":")))
    return rel_


def path(name):
    """The vanilla file of a script (names inside files can differ in case: sc_Map_20190)."""
    ix = index()
    if name in ix:
        return ix[name]
    low = {k.lower(): v for k, v in ix.items()}
    return low[name.lower()]


def rel(name):
    """Mod-folder path of a vanilla script (relative to pr/vanilla)."""
    return os.path.relpath(path(name), P.VANILLA).replace("\\", "/")


def load(name):
    return json.load(open(path(name), encoding="utf-8"))


# the PR's instructions whose iValues hold jump targets (mnemonic indices), by operand position:
# every vanilla use of these lands on a labelled Nop (checked over all 2846 vanilla scripts)
JUMP_OPERANDS = {"Jump": (0,), "Call": (0,), "Branch": (2,), "SetPuppet": (2,), "BranchByCharacter": (3,),
                 "BranchByPlayerDirection": (0, 1, 2, 3), "BranchByLeader": (1,), "BranchByOriginalAudioType": (0,),
                 "BranchByNumOfMember": (2,), "BranchByEntityActive": (2,)}


def op(mnemonic, i=(), s=(), r=(), label="", kind=1, comment=""):
    """One instruction. A jump target in `i` may be "@name": the index of label(name) in the
    same block (resolved by append/hook)."""
    iv = list(i) + [0] * (8 - len(i))
    sv = list(s) + [""] * (8 - len(s))
    rv = list(r) + [0] * (8 - len(r))
    return {"label": label, "mnemonic": mnemonic, "operands": {"iValues": iv, "rValues": rv, "sValues": sv},
            "type": kind, "comment": comment}


def label(name, kind=1):
    """A jump target: a labelled Nop. The VM continues at the instruction AFTER a jump's target
    (Jump [T], Branch [.., .., T], Call [T] go on at T + 1; vanilla targets are labelled Nops),
    so the target itself never runs."""
    return op("Nop", label=name, kind=kind)


def _resolve(ops, base):
    names = {o["label"]: base + n for n, o in enumerate(ops) if o["mnemonic"] == "Nop" and o["label"]}
    for o in ops:
        iv = o["operands"]["iValues"]
        for k, v in enumerate(iv):
            if isinstance(v, str):
                assert v.startswith("@") and v[1:] in names, f"unknown target {v}"
                iv[k] = names[v[1:]]


def append(script, name, ops):
    """Add label(name) + `ops` as a new segment at the end ("@x" targets resolved); returns
    the label's index (jump there to run the block)."""
    at = len(script["Mnemonics"])
    if not script.get("ScriptLocal"):
        # PlaySE [id, 1] keeps the sound's handle in a script-local variable: in a script that
        # declares none the game throws, and the VM hangs (Gau's father's house, 2026-11-05).
        # Vanilla scripts all declare one ("なし" = none) where they use it.
        script["ScriptLocal"] = ["なし"]
        script["ScriptLocalValue"] = [0]
    ops = [label(name)] + copy.deepcopy(ops)
    _resolve(ops, at)
    script["Mnemonics"].extend(ops)
    script["Segments"].append({"Label": name, "EntryPoint": at, "Count": len(ops)})
    return at


def copy_ops(script, a, b):
    """Copies of instructions [a, b) (absolute jump targets stay valid), labels dropped."""
    out = copy.deepcopy(script["Mnemonics"][a:b])
    for o in out:
        if o["mnemonic"] != "Nop":
            o["label"] = ""
    return [o for o in out if o["mnemonic"] != "Nop"]


def hook(script, at, name, ops):
    """Divert the vanilla code at `at` into an appended block: the instruction at `at` becomes
    Jump [block] and moves into the block under label "vanilla", followed by a jump back to
    at + 1. `ops` run first and may go to "@vanilla" to carry on with the vanilla code (or
    jump anywhere else). `at` must not be a jump target (vanilla targets are labelled Nops:
    use the instruction after one)."""
    ms = script["Mnemonics"]
    moved = copy.deepcopy(ms[at])
    assert moved["mnemonic"] != "Nop" or not moved["label"], f"{script.get('Name')}[{at}] is a jump target"
    moved["label"] = ""
    # Jump [at] continues at at + 1
    start = append(script, name, list(ops) + [label("vanilla"), moved, op("Jump", i=[at])])
    ms[at] = op("Jump", i=[start], label=ms[at]["label"], kind=ms[at].get("type", 1))
    return start


def recast_story(script, flag, people, cut=(), name="recast"):
    """Another cast for a scene that moves the story's own characters (SetPuppet with a negative number puts that
    character on the map whether or not he is in the party). While `flag` (an instruction that goes to "@vanilla" where
    the scene stays as it is) lets it, the scene runs as a copy of itself in which `people` ({-2: -1001}: the leader
    plays Locke) stand in, and the instructions `cut` don't run (lines, pauses). In a step that moves both the character
    and his stand-in only one goes on: the stand-in's own move if it shows him (he comes back at the scene's end), else
    the character's. Returns the copy's offset: vanilla instruction n is at offset + n."""
    ms = script["Mnemonics"]
    count, base = len(ms), len(ms) + 1
    copied = copy.deepcopy(ms)
    nothing = lambda m: op("Nop", kind=m.get("type", 1))

    def routine(at):
        out = []
        for m in ms[at + 1:]:
            if m["mnemonic"] in ("Exit", "Return"):
                return out
            out.append(m["mnemonic"])
        return out
    groups, group = [], []
    for n, m in enumerate(ms):
        if m["mnemonic"] == "SetPuppet":
            group.append(n)
        elif m["mnemonic"] == "ExecPuppet":
            groups.append(group)
            group = []
    who = lambda n: ms[n]["operands"]["iValues"][1]
    for group in groups:
        for old, new in people.items():
            his, theirs = [n for n in group if who(n) == old], [n for n in group if who(n) == new]
            if his and theirs:
                back = any("Show" in routine(ms[n]["operands"]["iValues"][2]) for n in theirs)
                for n in his if back else theirs:
                    copied[n] = nothing(ms[n])
    for n in cut:
        copied[n] = nothing(ms[n])
    for m in copied:
        iv = m["operands"]["iValues"]
        for k in JUMP_OPERANDS.get(m["mnemonic"], ()):
            iv[k] += base
        if m["mnemonic"] == "SetPuppet":
            iv[1] = people.get(iv[1], iv[1])
        if m["mnemonic"] == "Nop" and m["label"]:
            m["label"] = f"{name}_{m['label']}"
    at = append(script, name, copied)
    assert at + 1 == base and len(script["Mnemonics"]) == base + count
    hook(script, next(n for n in range(1, count) if ms[n]["mnemonic"] != "Nop"), name + "_start",
         [copy.deepcopy(flag), op("Jump", i=[base])])
    return base


def boss_falls(script, at, unit, flag, name="boss_falls"):
    """A battle script that ends its fight itself (BattleForceExit or BattleForceExitOnSave at `at`: the boss dives, flees
    or is struck down in a scene) leaves no spoils: the remaster pays a fight only when its monsters die. While `flag` (an
    instruction that goes to "@vanilla" otherwise) lets it, the monster `unit` (the battle's own number: 5 is the first)
    dies there instead and the script lets go, so the fight is won as any other."""
    assert script["Mnemonics"][at]["mnemonic"] in ("BattleForceExit", "BattleForceExitOnSave"), \
        f"{script.get('Name')}[{at}] doesn't end the fight"
    return hook(script, at, name, [
        copy.deepcopy(flag),
        op("BattleCondition", i=[2, unit, 5, 1]),
        op("BattleInteractive", i=[1]),
        op("BattlePause", i=[0]),
        op("Exit"),
    ])


def dumps(script):
    out = [f"{script.get('Name')}  {script.get('Title', {}).get('main', '')}  segments "
           + ", ".join(f"{s['Label']}@{s['EntryPoint']}" for s in script["Segments"])]
    for n, m in enumerate(script["Mnemonics"]):
        o = m.get("operands") or {}
        iv = list(o.get("iValues") or [])
        while iv and iv[-1] == 0:
            iv.pop()
        sv = [x for x in (o.get("sValues") or []) if x]
        rv = [x for x in (o.get("rValues") or []) if x]
        lab = f"{m['label']}: " if m.get("label") else ""
        out.append(f"{n:4d} {lab}{m['mnemonic']} {iv if iv else ''} {sv if sv else ''} {rv if rv else ''}".rstrip())
    return "\n".join(out)


def save(script, out_root, name=None):
    """Write the script where Magicite serves it: out_root/<its vanilla relative path>."""
    dest = os.path.join(out_root, *rel(name or script["Name"]).split("/"))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", encoding="utf-8") as f:
        f.write(json.dumps(script, ensure_ascii=False, separators=(",", ":")))
    return dest


def _objects(doc):
    for part in doc.get("layers", ()):
        yield from part.get("objects") or ()
        yield from _objects(part)


def recast(scene, name, layer, people, room_layers=(), first_id=5900):
    """(a copy `name` of a scene's script, the entity layer it loads): the scene as it is, played by other people.

    `people`: {entity id: the asset that stands in its place}. `layer`: the entity document those entities are in, the
    layer the scene loads (SetEntities) or the room's default one. Of the scene's own layer the copy has everything; people
    of the default layer, which stays, get stand-ins of their own (`first_id` on) and the copy moves those instead.
    `room_layers`: the layers the room has (a scene may name one it doesn't: that load does nothing)."""
    script, doc = copy.deepcopy(scene), copy.deepcopy(layer)
    script["Name"] = name
    loads = [m for m in script["Mnemonics"] if m["mnemonic"] == "SetEntities"]
    if len(loads) != 1:
        raise ValueError(f"{scene['Name']}: {len(loads)} layers loaded")
    own = loads[0]["operands"]["sValues"][0] in room_layers
    props = {id(o): {q["name"]: q for q in o.get("properties", ())} for o in _objects(doc)}
    entity = lambda o: props[id(o)].get("entity_id", {}).get("value")
    there = sorted(entity(o) for o in _objects(doc) if entity(o) in people and "asset_id" in props[id(o)])
    if there != sorted(people):
        raise ValueError(f"{scene['Name']}: entities {sorted(people)} wanted, the layer has {there}")
    renamed = {} if own else {e: first_id + n for n, e in enumerate(sorted(people))}

    def keep(part):
        for g in part.get("layers", ()):
            if g.get("objects"):
                g["objects"] = [o for o in g["objects"] if entity(o) in people]
            keep(g)
    if not own:
        keep(doc)
    for o in _objects(doc):
        if entity(o) in people:
            props[id(o)]["asset_id"]["value"] = people[entity(o)]
            props[id(o)]["entity_id"]["value"] = renamed.get(entity(o), entity(o))
    for m in script["Mnemonics"]:
        iv = m["operands"]["iValues"]
        if m["mnemonic"] == "SetPuppet" and iv[1] in renamed:
            iv[1] = renamed[iv[1]]
    loads[0]["operands"]["sValues"][0] = name.replace("sc_", "ev_", 1)
    return script, doc


def register_room_assets(entry, *, scripts=(), entities=()):
    """Register room-local scripts and trigger layers in a package map entry."""
    for kind, names in (("script", scripts), ("entity", entities)):
        for name in names:
            asset = f"{entry['name']}/{name}"
            assets = entry.setdefault(kind, [])
            if not any(x["asset"] == asset or x["name"] == name for x in assets):
                assets.append({"name": name, "asset": asset})


def list_in_map(out_root, group, folder, sub, names=(), *, entities=()):
    """Register room assets in the output package, starting from vanilla if needed.

    Returns the package's Magicite asset key.
    """
    tail = (group, "Assets", "GameAssets", "Serial", "Res", "Map", folder, "package.json")
    out = os.path.join(out_root, *tail)
    src = out if os.path.exists(out) else os.path.join(P.VANILLA, *tail)
    with open(src, encoding="utf-8") as f:
        doc = json.load(f)
    entry = next(m for m in doc["map"] if m["name"] == sub)
    register_room_assets(entry, scripts=names, entities=entities)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, separators=(",", ":"))
    return f"Assets/GameAssets/Serial/Res/Map/{folder}/package"


_MAP_FILES = "map_*/Assets/GameAssets/Serial/Res/Map"
_MAP_CSV = "master/Assets/GameAssets/Serial/Data/Master/map.csv"


PARTY = -1001                                           # SetPuppet's entity for the character one walks with
STEPS = {0: (0, -1), 1: (1, 0), 2: (0, 1), 3: (-1, 0)}    # Move's directions


def party_moves(script):
    """Where a scene's puppet moves take the character one walks with: [("by", dx, dy) or ("to", x, y)], in order."""
    ops, out = script["Mnemonics"], []
    for o in ops:
        i = o["operands"]["iValues"]
        if o["mnemonic"] != "SetPuppet" or i[1] != PARTY:
            continue
        for p in ops[i[2] + 1:]:
            v = p["operands"]["iValues"]
            if p["mnemonic"] == "Exit":
                break
            if p["mnemonic"] == "Move":
                out.append(("by", STEPS[v[0]][0] * v[1], STEPS[v[0]][1] * v[1]))
            elif p["mnemonic"] in ("SetPos", "Lerp"):
                relative = p["mnemonic"] == "SetPos" and v[3] == 1       # an offset from an entity
                out.append(("by" if relative else "to", v[0], v[1]))
    return out


def journeys(name, _seen=(), read=None):
    """The places an event may leave the party in: [(PR map id, PointIn id, its moves there)], following the scenes a
    map change goes on with (a fall through two rooms is one journey). [] for a script that changes no map.
    read: a function (name) -> the script or None, for scripts that aren't the game's."""
    read = read or (lambda n: load(n) if path(n) else None)
    script = None if name in _seen else read(name)
    if not script:
        return []
    out = []
    for o in script["Mnemonics"]:
        if o["mnemonic"] != "ChangeMap":
            continue
        (m, point), then = o["operands"]["iValues"][:2], o["operands"]["sValues"][0]
        after = read(then) if then else None
        out += (after and journeys(then, _seen + (name,), read)) or [(m, point, party_moves(after) if after else [])]
    return out


def field_scripts(out_root, paths=None):
    """Yield (relative path, document) for room scripts written by a port."""
    if paths is None:
        paths = (os.path.relpath(path, out_root) for path in
                 sorted(glob.glob(os.path.join(out_root, _MAP_FILES, "*", "*", "sc_*.json"))))
    for path in paths:
        rel = path.replace("\\", "/")
        if fnmatch.fnmatchcase(rel, _MAP_FILES + "/*/*/sc_*.json"):
            with open(os.path.join(out_root, rel), encoding="utf-8-sig") as f:
                yield rel, json.load(f)


def continuation_problems(out_root, scripts=None, *, registrations=None, map_rows=None):
    """Find named battle and warp continuations absent from the room that will run them.

    Supply (relative path, script) pairs to check a subset or scripts still in memory.
    Seed builders can supply their baseline's registrations as {script: (group, folder, room)}.
    A porter can supply pending map rows by ID before it writes map.csv.
    """
    links = []
    for rel, script in field_scripts(out_root) if scripts is None else scripts:
        for index, op in enumerate(script.get("Mnemonics", ())):
            command = op["mnemonic"]
            if command not in ("ChangeMap", "Encount", "EncountBoss"):
                continue
            operands = op.get("operands") or {}
            names = operands.get("sValues") or ()
            if not names or not names[0]:
                continue
            source = os.path.basename(os.path.dirname(rel))
            target = operands["iValues"][0] if command == "ChangeMap" else source
            links.append((rel, index, command, names[0], target))
    if not links:
        return []

    packages = {}
    for base in (P.VANILLA, out_root):
        for path in sorted(glob.glob(os.path.join(base, _MAP_FILES, "*", "package.json"))):
            packages[os.path.relpath(path, base)] = path
    listed = {}
    for path in packages.values():
        with open(path, encoding="utf-8-sig") as f:
            for room in json.load(f)["map"]:
                listed.setdefault(room["name"], set()).update(s["name"] for s in room.get("script", ()))
    for name, (_, _, room) in (registrations or {}).items():
        listed.setdefault(room, set()).add(name)

    rooms = {}
    if any(command == "ChangeMap" for _, _, command, _, _ in links):
        for base in (P.VANILLA, out_root):
            path = os.path.join(base, _MAP_CSV)
            if os.path.isfile(path):
                with open(path, encoding="utf-8-sig", newline="") as f:
                    rooms.update((int(row["id"]), row["map_name"]) for row in csv.DictReader(f))
        rooms.update((mid, row["map_name"]) for mid, row in (map_rows or {}).items())

    problems = []
    for rel, index, command, name, target in links:
        room = rooms.get(target) if command == "ChangeMap" else target
        if name not in listed.get(room, ()):
            destination = room or f"map ID {target}"
            problems.append(f"{rel}[{index}] {command}: {name} is missing from {destination}'s script list")
    return problems


def require_continuations(out_root, scripts=None, **kwargs):
    """Fail an event build before shipping references the field interpreter cannot resolve."""
    problems = continuation_problems(out_root, scripts, **kwargs)
    if problems:
        raise ValueError("Unresolved field event continuations:\n" + "\n".join(problems))


def room_objects(out_root, room, extra=(), skip=()):
    """[(file name, object)] of every object file of a PR room: entity_default.json and its event layers (ev_*.json),
    the port's copy where it wrote one, plus files only the port wrote; `extra`: docs not written yet (file name
    None); `skip`: file names left out (the caller's own file from an earlier run). `room`: the room's folder
    (Map_NNNNN_N), relative to the game data or absolute under vanilla or out_root."""
    for base in (P.VANILLA, out_root):
        if os.path.isabs(room) and os.path.normcase(os.path.abspath(room)).startswith(os.path.normcase(os.path.abspath(base))):
            room = os.path.relpath(room, base)
    docs = {}
    for base in (P.VANILLA, out_root):   # the port's copy wins
        d = os.path.join(base, room)
        for f in sorted(os.listdir(d)) if os.path.isdir(d) else ():
            if f.endswith(".json") and not f.startswith("sc_") and f not in ("package.json", "tilemap.json", "collision.json")                     and f not in skip:
                try:
                    docs[f] = json.load(open(os.path.join(d, f), encoding="utf-8"))
                except (OSError, ValueError):
                    pass

    def walk(layers):
        for lay in layers or []:
            yield lay
            yield from walk(lay.get("layers"))
    out = []
    for f, doc in list(docs.items()) + [(None, d) for d in extra]:
        if isinstance(doc, dict):
            out += [(f, o) for lay in walk(doc.get("layers")) for o in lay.get("objects") or []]
    return out


def entity_id(o):
    """An object's entity_id, or None."""
    return next((q["value"] for q in o.get("properties") or [] if q.get("name") == "entity_id" and isinstance(q.get("value"), int)), None)


def room_ids(out_root, room, extra=(), skip=()):
    """(highest Tiled object id, highest entity_id) over a PR room's object files (room_objects: its event layers
    too). A new object takes max + 1 of each: one room's files share both numberings (vanilla repeats an entity_id
    only for versions of one object, and 0 = none), and SetPuppet/Show/Hide find an entity by its id in whatever
    layers are loaded. Numbering past one file alone hung the game: a mod's recovery point in the Phantom Train's
    caboose took entity 14 from entity_default.json, the id of the hidden Tent's sparkle in ev_e_1106, and picking
    up the rack's Fire Scroll then never ended (2026-11-25)."""
    objs = room_objects(out_root, room, extra, skip)
    return (max([o.get("id", 0) for _, o in objs] + [0]),
            max([e for _, o in objs if (e := entity_id(o)) is not None] + [0]))


_text = None


def text(key):
    """Story/system text for a message key (for dumps)."""
    global _text
    if _text is None:
        _text = {}
        for f in ("story_mes_en", "system_en"):
            for line in open(f"{P.VANILLA}/message/Assets/GameAssets/Serial/Data/Message/{f}.txt", encoding="utf-8"):
                if "\t" in line:
                    k, v = line.rstrip("\n").split("\t", 1)
                    _text[k] = v
    return _text.get(key, "")


def scene(script, quiet=("SetPuppet", "ExecPuppet", "Return", "SetPos", "LookAt", "Move", "PlayAnim",
                         "CueAnim", "Route", "Lerp", "Wait", "Hide", "Show")):
    """Like dumps, without puppet noise and with each Msg's text."""
    out = []
    for line, m in zip(dumps(script).splitlines()[1:], script["Mnemonics"]):
        if m["mnemonic"] in quiet:
            continue
        sv = (m.get("operands") or {}).get("sValues") or []
        if m["mnemonic"] in ("Msg", "Select") and sv and sv[0]:
            line += "  # " + " / ".join(text(k)[:70].replace("\\n", " ") for k in sv if k)
        out.append(line)
    return "\n".join(out)


if __name__ == "__main__":
    args = sys.argv[1:]
    brief = "--scene" in args
    for n in [a for a in args if a != "--scene"]:
        sc = load(n)
        print(scene(sc) if brief else dumps(sc))
        print()
