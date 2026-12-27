"""Suggest and stage reviewed FF6 field-event bindings. See pr/docs/event-bindings.md."""
import argparse
from collections import Counter, defaultdict
import copy
import hashlib
import importlib
import json
from pathlib import Path
import re
import sys

import event_diff as D
import event_port as EP
import event_translate as T
import pr_script as S
import snes_events as E
import snes_maps as SM
from snes_event_common import NPC_PROPS, npc_object  # noqa: F401  (the PR NPC object, shared)
from prkit import data, magicite


SCHEMA = 1
MAP_PATH = "Assets/GameAssets/Serial/Res/Map"
TRIGGER_TYPES = {"tile": (2, 5, 10, 30), "npc": (6,)}
SCRIPT_NAME = re.compile(r"sc_[a-zA-Z0-9_]+")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value):
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _revision(doc):
    return {key: doc[key] for key in ("rom_sha256", "base_sha256")}


def _sources(inventory, program):
    if inventory.get("schema") != 1 or inventory.get("layout_problems"):
        raise ValueError("Supply a valid event_port inventory with a configured ROM layout")
    if hashlib.sha256(program.rom.data).hexdigest() != inventory["rom_sha256"]:
        raise ValueError("The decoded ROM does not match the event inventory")
    records = {_canonical([off, kind, room, detail]) for off, kind, room, detail in program.entries}
    bad = {_canonical(row) for row in program.bad_entries}
    scenes = {}
    sources = {}
    for row in inventory["triggers"]:
        key = _source_key(row)
        if key in sources:
            raise ValueError(f"Duplicate source trigger {key}")
        source = {k: row[k] for k in ("map", "kind", "selector", "vanilla_entry", "source_entry",
                                     "source_detail", "mode")}
        if source["source_entry"] is not None:
            address = E.parse_addr(source["source_entry"])
            record = _canonical([address, source["kind"], source["map"], source["source_detail"]])
            if record not in records:
                raise ValueError(f"{key}: the trigger record differs from the decoded ROM")
            entry = address, source["mode"]
            if entry in program.code and record not in bad and entry not in scenes:
                # Tighten the revision pin with the trigger's reachable instructions. A different
                # decoder or code range on the same ROM must not silently change a reviewed scene.
                code = T.scene(program, *entry)
                fingerprint = _digest([(i.off, i.raw.hex(), i.name, i.args, i.targets, i.flow, i.next_mode)
                                       for i in code])
                scenes[entry] = code, fingerprint
            if record not in bad and entry in scenes:
                source["code_sha256"] = scenes[entry][1]
        sources[key] = source
    return sources, scenes


def _source_key(source):
    return _canonical([source["map"], source["kind"], source["selector"]])


def _same(left, right):
    return _canonical(left) == _canonical(right)


def _properties(obj):
    return {p["name"]: p["value"] for p in obj.get("properties") or []}


def _tile(obj):
    return int(obj["x"] // 16), int(obj["y"] // 16) - ("gid" in obj)


def _trigger_target(room, asset, layer, obj):
    props = _properties(obj)
    if (type(obj.get("id")) is not int or type(props.get("object_type")) is not int
            or type(props.get("script_id")) is not int or props.get("action_id") not in (0, 2)
            or layer is None):
        return None
    x, y = _tile(obj)
    return {"room": room, "asset": asset, "layer": layer, "object_id": obj["id"],
            "object_type": props["object_type"], "action_id": props["action_id"],
            "script_id": props["script_id"], "x": x, "y": y}


_EXTRACT_ROOMS = {}


class RoomAssets:
    """Resolve PR room files from the extract or a mod-provided package layer."""

    def __init__(self, game_data, rooms=None, package_root=None, assets=None, tables=None):
        self.data = game_data
        self.package_root = Path(package_root) if package_root is not None else None
        self.assets = assets if assets is not None else {}
        self.tables = tables if tables is not None else {}
        root = Path(game_data.root)
        if root not in _EXTRACT_ROOMS:          # the extract's rooms, read once a process
            dirs = sorted(root.glob(f"map_*/{MAP_PATH}/*/*/entity_default.json"))
            _EXTRACT_ROOMS[root] = {p.parent.name: (p.relative_to(root).parts[0], p.parent.parent.name) for p in dirs}
        self.rooms = dict(_EXTRACT_ROOMS[root])
        self.rooms.update(rooms or {})
        self.packages = {}
        self.entities = {}

    def table(self, name):
        return self.tables[name] if name in self.tables else self.data.table(name)

    def load(self, path, *, staged=True):
        if staged and path in self.assets:
            return json.loads(self.assets[path][1])
        if self.package_root is not None:
            existing = self.package_root.joinpath(*path)
            if existing.is_file():
                return read_json(existing)
        return read_json(self.data.asset_path(*path))

    def package_entry(self, room):
        if room not in self.packages:
            group, folder = self.rooms[room]
            doc = self.load((group, f"{MAP_PATH}/{folder}/package.json"))
            entries = [row for row in doc["map"] if row["name"] == room]
            if len(entries) != 1:
                raise ValueError(f"{room}: expected one room entry in the package, found {len(entries)}")
            self.packages[room] = entries[0]
        return self.packages[room]

    def path(self, room, asset):
        if not re.fullmatch(r"[A-Za-z0-9_]+", asset):
            raise ValueError(f"{room}: invalid room asset name {asset!r}")
        group, folder = self.rooms[room]
        return group, f"{MAP_PATH}/{folder}/{room}/{asset}.json"

    def entity_files(self, room):
        entry = self.package_entry(room)
        layers = [entry["entity_default"]] if entry.get("entity_default") else []
        layers.extend(row["asset"] for row in entry.get("entity", []))
        for asset in dict.fromkeys(layers):
            parent, name = asset.split("/", 1)
            if parent == room:
                yield name

    def objects(self, room, asset):
        path = self.path(room, asset)
        if path not in self.entities:
            self.entities[path] = self.load(path)
        return SM._pr_objects_nested(self.entities[path])

    def points(self, room):
        for asset in self.entity_files(room):
            for _, obj in self.objects(room, asset):
                props = _properties(obj)
                if obj.get("name") == "PointIn" and type(props.get("object_id")) is int:
                    yield props["object_id"], _tile(obj), props.get("direction")

    def entrance(self, room, map_row):
        script = self.table("map_script").rows.get(int(map_row["script_id"]))
        if not script:
            return None
        name = script["script_name"]
        if not any(item["asset"] == f"{room}/{name}" for item in self.package_entry(room).get("script", [])):
            return None
        native = self.load(self.path(room, name), staged=False)
        return {"room": room, "asset": name, "sha256": _digest(native)}

    def map_rows(self):
        return {row["map_name"]: (mid, row) for mid, row in self.table("map").rows.items()}


def _room_matches(index, snes_map, map_matches):
    for match in map_matches(snes_map):
        if match.pr in index.rooms:
            yield match, {"room": match.pr, "dx": match.dx, "dy": match.dy, "how": match.how,
                          "walk": match.walk, "world": match.world, "cross": match.cross,
                          "lookalike": match.lookalike}


def _spot(source):
    if source["kind"] == "tile":
        return source["source_detail"]
    if source["kind"] == "npc":
        detail = source["source_detail"]
        return detail["x"], detail["y"]
    return None


def _distance(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def _triggers(source, match, index, map_rows):
    room, kind = match.pr, source["kind"]
    if kind == "entrance":
        if room in map_rows and (target := index.entrance(room, map_rows[room][1])):
            yield {"target": target}
        return
    x, y = _spot(source)
    projected = x + match.dx, y + match.dy
    for asset in index.entity_files(room):
        for layer, obj in index.objects(room, asset):
            object_type = _properties(obj).get("object_type")
            if object_type not in TRIGGER_TYPES[kind]:
                continue
            distance = _distance(projected, _tile(obj))
            # a step-on tile on its spot; an object to examine next to it; an NPC up to 2 tiles off (the PR moved a
            # few, as Translator.npc_entity allows)
            if distance > (0 if object_type == 2 else 2 if kind == "npc" else 1):
                continue
            target = _trigger_target(room, asset, layer, obj)
            if target is not None:
                yield {"target": target, "distance": distance, "projected": list(projected)}


def _status(candidates):
    if len(candidates) > 1:
        return "ambiguous"
    return "candidate" if candidates else "missing"


def _arrival_evidence(code, index, map_matches, map_rows, problems, rom=None, snes_map=None, program=None):
    warps = defaultdict(set)
    for ins in code:
        if ins.op in (0x6A, 0x6B) and ins.cls == "map":
            key = tuple(ins.args[k] for k in ("map", "x", "y"))
            if key[0] == E.PARENT_MAP and rom is not None:
                # back to the parent map: where the map the scene runs on is entered from (Translator.warp)
                key = T.parent_spot(rom, snes_map, program) or key
            warps[key].add(E.fmt(ins.off))
    for key, addresses in sorted(warps.items()):
        snes_map, x, y = key
        candidates = {}
        learned = T.maps()["arrivals"].get(key)
        for match, evidence in _room_matches(index, snes_map, map_matches):
            if match.pr not in map_rows:
                continue
            projected = x + match.dx, y + match.dy
            try:
                points = sorted(set(index.points(match.pr)), key=_canonical)
            except FileNotFoundError as error:
                problems.add(f"{match.pr}: missing PR arrival evidence ({Path(error.filename).name})")
                continue
            if not points:
                continue
            nearest = min(_distance(projected, point) for _, point, _ in points)
            point_ids = {point_id for point_id, point, _ in points
                         if _distance(projected, point) == nearest or (map_rows[match.pr][0], point_id) == learned}
            for point_id, point, direction in points:
                if point_id not in point_ids:
                    continue
                distance = _distance(projected, point)
                paired = (map_rows[match.pr][0], point_id) == learned
                target = {"room": match.pr, "point_id": point_id, "tile": list(point), "direction": direction}
                candidates[_canonical(target)] = {
                    "target": target, "map": evidence, "projected": list(projected), "distance": distance,
                    "paired_scene": paired}
        choices = sorted(candidates.values(), key=lambda c: (not c["paired_scene"], c["distance"]))
        yield {"source": list(key), "instructions": sorted(addresses), "status": _status(choices),
               "candidates": choices}


def _target_key(target):
    return target["room"], target["asset"], target.get("object_id")


def suggest(inventory, program, index, *, previous=None, map_matches=SM.pr_maps):
    """Produce a review sheet. Every decision starts empty until a reviewer fills it."""
    sources, scenes = _sources(inventory, program)
    previous = previous or {}
    if previous and previous.get("schema") != SCHEMA:
        raise ValueError("Unsupported binding manifest schema")
    same_revision = bool(previous) and _revision(previous) == _revision(inventory)
    old = {_source_key(row["source"]): row for row in previous.get("entries", []) if row.get("decision") is not None}
    rows, claimed = [], defaultdict(set)
    map_rows = index.map_rows()
    for key, source in sorted(sources.items()):
        rooms, candidates, arrivals = [], [], []
        problems = set()
        if "code_sha256" in source:
            for match, evidence in _room_matches(index, source["map"], map_matches):
                rooms.append(evidence)
                try:
                    candidates.extend(_triggers(source, match, index, map_rows))
                except FileNotFoundError as error:
                    problems.add(f"{match.pr}: missing PR trigger evidence ({Path(error.filename).name})")
            entry = E.parse_addr(source["source_entry"]), source["mode"]
            arrivals = list(_arrival_evidence(scenes[entry][0], index, map_matches, map_rows, problems,
                                              program.rom, source["map"], program))
        status = _status(candidates) if "code_sha256" in source else (
            "removed" if source["source_entry"] is None else "undecoded")
        row = {"source": source, "status": status, "rooms": rooms, "candidates": candidates,
               "arrivals": arrivals, "conflicts": [], "evidence_problems": sorted(problems), "decision": None}
        for candidate in candidates:
            claimed[_target_key(candidate["target"])].add(key)
        if key in old:
            if same_revision and _same(source, old[key]["source"]):
                row["decision"] = old[key]["decision"]
            else:
                row["stale"] = old[key]
        rows.append(row)
    for row in rows:
        key = _source_key(row["source"])
        for candidate in row["candidates"]:
            target = candidate["target"]
            others = sorted(claimed[_target_key(target)] - {key})
            if others:
                row["conflicts"].append({"target": target, "other_sources": [json.loads(k) for k in others]})
    return {"schema": SCHEMA, **_revision(inventory), "entries": rows,
            "missing_approvals": [old[key] for key in sorted(old.keys() - sources.keys())]}


def _decisions(inventory, manifest, program):
    if manifest.get("schema") != SCHEMA or _revision(manifest) != _revision(inventory):
        raise ValueError("The binding manifest is stale for this event inventory")
    sources, _ = _sources(inventory, program)
    approved, targets, names, ids = {}, set(), set(), set()
    for row in manifest["entries"]:
        decision = row.get("decision")
        if decision is None:
            continue
        source = row["source"]
        key = _source_key(source)
        current = sources.get(key)
        if current is None or "code_sha256" not in current or not _same(source, current):
            raise ValueError(f"{key}: the approved source trigger is stale, removed or undecoded")
        target = decision.get("target")
        if not isinstance(target, dict) or not {"room", "asset"} <= target.keys():
            raise ValueError(f"{key}: missing or ambiguous binding, select one explicit PR target")
        if source["kind"] != "entrance" and "object_id" not in target:
            raise ValueError(f"{key}: missing or ambiguous binding, select one PR object")
        target_key = _target_key(target)
        name = decision.get("script_name", "")
        if not isinstance(name, str) or not SCRIPT_NAME.fullmatch(name):
            raise ValueError(f"{key}: choose a unique script_name starting with sc_")
        if key in approved or target_key in targets or name.casefold() in names:
            raise ValueError(f"{key}: conflicting source, PR target or script name")
        if source["kind"] != "entrance":
            script_id = decision.get("script_id")
            if type(script_id) is not int or script_id <= 0 or script_id in ids:
                raise ValueError(f"{key}: choose a positive, unused script_id")
            ids.add(script_id)
        targets.add(target_key)
        names.add(name.casefold())
        approved[key] = source, decision
    if not approved:
        raise ValueError("No approved event bindings in the manifest")
    return [approved[key] for key in sorted(approved)]


def _bind_trigger(index, source, decision):
    target = decision["target"]
    room, asset, sid = target["room"], target["asset"], decision["script_id"]
    if asset not in index.entity_files(room) or target.get("object_type") not in TRIGGER_TYPES[source["kind"]]:
        raise ValueError(f"{room}/{asset}: selected asset or object type cannot run this trigger")
    matches = [(layer, obj) for layer, obj in index.objects(room, asset) if obj.get("id") == target["object_id"]]
    if len(matches) != 1:
        raise ValueError(f"{room}/{asset}: missing or ambiguous object {target['object_id']}")
    layer, obj = matches[0]
    current = _trigger_target(room, asset, layer, obj)
    if current not in (target, {**target, "action_id": 2, "script_id": sid}):
        raise ValueError(f"{room}/{asset}: PR object {target['object_id']} has changed since review")
    for prop in obj["properties"]:
        if prop["name"] in ("script_id", "action_id"):
            prop["value"] = sid if prop["name"] == "script_id" else 2
    return index.path(room, asset)


def _bind_arrivals(index, decision, map_rows):
    arrivals = {}
    for row in decision.get("arrivals", []):
        key, target = tuple(row["source"]), row["target"]
        if len(key) != 3 or key in arrivals:
            raise ValueError(f"{decision['script_name']}: invalid or conflicting arrival {key}")
        room, point_id = target["room"], target["point_id"]
        if room not in map_rows or room not in index.rooms:
            raise ValueError(f"Unknown PR arrival room {room} for SNES arrival {key}")
        points = {(xy, direction) for pid, xy, direction in index.points(room) if pid == point_id}
        if len(points) != 1:
            raise ValueError(f"{room}: missing or ambiguous PointIn {point_id} for SNES arrival {key}")
        (xy, direction), = points
        if list(xy) != target.get("tile"):
            raise ValueError(f"{room}: PointIn {point_id} has moved since review")
        if "direction" not in target or direction != target["direction"]:
            raise ValueError(f"{room}: PointIn {point_id} has changed direction since review")
        arrivals[key] = (map_rows[room][0], room, *xy, point_id)
    return arrivals


def _place(arrivals, name):
    # Translator.child carries this instance hook into post-warp and post-battle continuations.
    def bound_place(m, x, y):
        key = m, x, y
        if key not in arrivals:
            raise ValueError(f"{name}: missing approved PR arrival for SNES map/tile {key}")
        return arrivals[key]
    return bound_place


def _entrance(index, source, decision, translated, map_row, program, prepare):
    room, asset, scene = decision["target"]["room"], decision["target"]["asset"], decision["script_name"]
    if index.entrance(room, map_row) != decision["target"]:
        raise ValueError(f"{room}/{asset}: the selected PR entrance script has changed since review")
    native = index.load(index.path(room, asset), staged=False)
    if prepare is not None:
        translated = prepare(source, decision, translated)
    # Timed commands can deadlock during a map load. A mod can adapt them through prepare_entrance.
    for ins in translated["Mnemonics"]:
        if ins["mnemonic"] in ("Wait", "Move", "Route") or (
                ins["mnemonic"] == "ColorFade" and ins["operands"]["rValues"][0]):
            raise ValueError(f"{room}/{scene}: {ins['mnemonic']} requires entrance review in the mod adapter")
    linker = T.Translator(program.rom, asset, prog=program, pr_map=room)
    original = linker.graft(native, callable_=True)
    addition = linker.graft(translated)
    main = [T.lab("Main"), T.op("Call", i=["@" + original]), T.op("Jump", i=["@" + addition])]
    linked = linker.assemble(asset, main, linker.blocks)
    linked.update({key: native[key] for key in ("SystemFlag", "Title") if key in native})
    return linked


def stage(mod, inventory, manifest, program, *, rooms=None, package_root=None,
          make_translator=None, prepare_entrance=None, drafts=None):
    """Compile and stage a batch on a MagiciteMod. A rejected batch leaves its assets and tables intact.
    `drafts`: a callable given each compiled scene (event_port.SceneDraft) before its blockers are checked, returning
    the draft to stage (e.g. one with cosmetic stubs made Nops: event_autobind.nop_cosmetic)."""
    approved = _decisions(inventory, manifest, program)
    batch = copy.copy(mod)
    batch.assets = mod.assets.copy()
    batch.tables = mod.tables.copy()
    index = RoomAssets(batch.data, rooms, package_root, batch.assets, batch.tables)
    map_rows = index.map_rows()
    compiled, edits, hooks, review = [], set(), set(), {}
    table = None
    for source, decision in approved:
        target, name = decision["target"], decision["script_name"]
        room, kind = target["room"], source["kind"]
        if room not in index.rooms or room not in map_rows:
            raise ValueError(f"{name}: unknown PR room {room}")
        if kind != "entrance":
            edits.add(_bind_trigger(index, source, decision))
        arrivals = _bind_arrivals(index, decision, map_rows)
        if make_translator is None:
            translator = T.Translator(program.rom, name, snes_map=source["map"], prog=program, pr_map=room)
        else:
            translator = make_translator(program, source, decision)
        if (translator.prog is not program or translator.rom is not program.rom
                or (translator.snes_map, translator.pr_map, translator.name) != (source["map"], room, name)):
            raise ValueError(f"{name}: the adapter must translate the approved source and room")
        if "spawn" in decision:
            raise ValueError(f"{name}: a spawned NPC is placed by the mod's builder (event_bindings.Routes)")
        if decision.get("patches"):
            translator.__class__ = patched(type(translator), decision["patches"], manifest.get("flags"))
        translator.place = _place(arrivals, name)
        if kind != "entrance" and translator.layers is None:
            translator.layers = target["asset"]
        preamble = ()
        if decision.get("conditions"):
            preamble = condition_preamble(translator, decision["conditions"], manifest.get("flags"))
        draft = EP.compile_scene(translator, E.parse_addr(source["source_entry"]), preamble=preamble,
                                 kind=kind, object_type=target.get("object_type"), mode=source["mode"])
        if drafts is not None:
            draft = drafts(draft)
        if draft.blockers:
            raise ValueError(f"{name}: unresolved event translation:\n" + "\n".join(draft.blockers))
        if kind == "entrance":
            native = target["asset"]
            path = index.path(room, native)
            linked = _entrance(index, source, decision, draft.scripts[0][2], map_rows[room][1],
                               program, prepare_entrance)
            draft.scripts[0] = room, native, linked
            hooks.add(path)
        else:
            if table is None:
                table = copy.deepcopy(mod.tables["script"]) if "script" in mod.tables else batch.table("script")
                batch.tables["script"] = table
            sid = decision["script_id"]
            if sid in mod.data.table("script") or (sid in table and table[sid]["script_name"] != name):
                raise ValueError(f"{name}: script.csv ID {sid} is already in use")
            if any(other != sid and row["script_name"].casefold() == name.casefold()
                   for other, row in table.rows.items()):
                raise ValueError(f"{name}: script.csv already uses this name")
            table.add({"script_name": name}, id=sid)
        compiled.append(draft)
        review[name] = draft.review

    emitted, registrations, names = {}, {}, {}
    for draft in compiled:
        for room, name, script in draft.scripts:
            if room not in index.rooms:
                raise ValueError(f"{name}: no package path for PR room {room}")
            path = index.path(room, name)
            group, folder = index.rooms[room]
            if name.casefold() in names and names[name.casefold()] != path:
                raise ValueError(f"{name}: the batch uses the script name at more than one asset path")
            names[name.casefold()] = path
            registrations[name] = group, folder, room
            errors = T.check(script)
            if errors:
                raise ValueError(f"{room}/{name}: " + ", ".join(errors))
            if path not in hooks:
                try:
                    base_script = index.load(path, staged=False)
                except FileNotFoundError:
                    pass
                else:
                    if base_script != script:
                        raise ValueError(f"{room}/{name}: conflicts with an existing PR script")
            relative = "/".join(path)
            if relative in emitted and emitted[relative] != script:
                raise ValueError(f"{room}/{name}: conflicting batch scripts")
            emitted[relative] = script
    S.require_continuations(package_root or mod.data.root, emitted.items(), registrations=registrations,
                            map_rows={mid: row for mid, row in map_rows.values()})
    EP.stage_scripts(batch, compiled, index.rooms, package_root=package_root)
    for path in sorted(edits):
        asset_key = batch.assets[path][0] if path in batch.assets else None
        if asset_key is None and not Path(batch.data.asset_path(*path)).is_file():
            asset_key = "/".join(path[1].removesuffix(".json").split("/")[-2:])
        batch.asset(*path, index.entities[path], key=asset_key)
    mod.assets.update(batch.assets)
    mod.tables.update(batch.tables)
    return review


# --- decision fields past the trigger (docs/event-bindings.md "Conditions, patches and spawned NPCs") ---------------
def flag_ref(t, ref, named=None):
    """A manifest flag reference -> (PR flag category, index): "bit:2E7" (an SNES event bit through the translator's
    ties and the mod's allocation, Translator.flag), "alloc:2E7" (the mod's own allocated flag for that bit, never a
    learned tie), ["ScenarioFlag2", 50] (a PR flag as it is), or a name from the manifest's "flags" (`named`)."""
    if isinstance(ref, (list, tuple)):
        return tuple(ref)
    if isinstance(ref, str) and ref.startswith("bit:"):
        return tuple(t.flag(int(ref[4:], 16)))
    if isinstance(ref, str) and ref.startswith("alloc:"):
        return tuple(t.alloc.get(int(ref[6:], 16)))
    if named and ref in named:
        return tuple(named[ref])
    raise ValueError(f"unknown flag reference {ref!r}")


def manifest_ops(t, specs, named=None):
    """Op specs -> PR ops: {"op": mnemonic, "i": [...], "s": [...], "r": [...], "comment": ...}, or with "flag": a
    flag reference (SetFlag / ResetFlag / a Branch's category and index come from it)."""
    out = []
    for spec in specs:
        spec = dict(spec)
        mnemonic, comment = spec.pop("op"), spec.pop("comment", "")
        if "flag" in spec:
            cat, idx = flag_ref(t, spec.pop("flag"), named)
            out.append(T.op(mnemonic, i=[idx, *spec.get("i", [])], s=[cat, *spec.get("s", [])], comment=comment))
        else:
            out.append(T.op(mnemonic, i=spec.get("i", []), s=spec.get("s", []), r=spec.get("r", []), comment=comment))
    return out


def condition_preamble(t, conditions, named=None):
    """Ops that end the scene unless every condition holds ([{"flag": reference, "value": 0 or 1}]): put before the
    translated scene (Translator.translate's `preamble`); a spawned NPC is also hidden while one fails."""
    out = [T.op("Branch", i=[idx, 1 - c["value"], "@unavailable"], s=[cat, T.EQ, "imm"])
           for c in conditions for cat, idx in [flag_ref(t, c["flag"], named)]]
    return out + [T.op("Jump", i=["@available"]), T.lab("unavailable"), T.op("Exit"), T.lab("available")]


def resolved_conditions(t, conditions, named=None):
    """[(category, index, value)] of a decision's conditions."""
    return [(*flag_ref(t, c["flag"], named), c["value"]) for c in conditions]


def patched(base, patches, named=None, arrivals=None, battle_rules=()):
    """A Translator subclass with a manifest's per-instruction patches ({SNES address: patch}) and shared arrivals
    ({(SNES map, x, y): (PR room, PointIn id)}). A patch: "before" / "after" (op specs around the instruction's own
    ops), "replace" (op specs instead of them; [] = nothing), "match": "any" | "all" (a conditional's terms), "case":
    a DE-E3 load's name (a test of the case word its event never loads: Translator.case_words),
    "payment": a literal-payment command for 85 (Translator.gil_payment_command). `battle_rules`: the battle bits
    whose PR rule the builder ends with the story (Routes.battle_scripts)."""
    by_off = {E.parse_addr(a): p for a, p in (patches or {}).items()}
    arrivals = dict(arrivals or {})
    if not by_off and not arrivals and not battle_rules:
        return base

    class Patched(base):
        battle_rules_ended = base.battle_rules_ended | frozenset(battle_rules)
        case_words = {**base.case_words, **{off: p["case"] for off, p in by_off.items() if "case" in p}}

        def condition_matches_any(self, ins):
            p = by_off.get(ins.off)
            if p is not None and "match" in p:
                return p["match"] == "any"
            return super().condition_matches_any(ins)

        def gil_payment_command(self, ins):
            p = by_off.get(ins.off)
            if p is not None and "payment" in p:
                return p["payment"]
            return super().gil_payment_command(ins)

        def place(self, m, x, y):
            hit = arrivals.get((m, x, y))
            if hit is None:
                return super().place(m, x, y)
            room, point = hit
            _, px, py = next(q for q in T.pr_points(room) if q[0] == point)
            return T.map_ids()[0][room], room, px, py, point

        def instr(self, ins, sub, last):
            p = by_off.get(ins.off)
            if p is None or not {"before", "after", "replace"} & p.keys():
                return super().instr(ins, sub, last)
            if "replace" in p:
                ops = manifest_ops(self, p["replace"], named)
                self.done[ins.cls] += 1
                self.report[(ins.cls, p.get("why") or (ops[0]["operands"]["sValues"][0] if ops and ops[0]["mnemonic"] == "SysCall"
                                                       else "manifest patch"))] += 1
                return ops, True
            ops, continues = super().instr(ins, sub, last)
            return manifest_ops(self, p.get("before", []), named) + ops + manifest_ops(self, p.get("after", []), named), continues

    return Patched


# --- entities a port adds to a PR room (NPCs and event tiles the PR room lacks) ----------------------------------------
# a PR field NPC's properties (as the PR's own townsfolk), with the values that vary set by npc_object
SNES_DIRECTION = {0: 1, 1: 2, 2: 4, 3: 8}   # an SNES NPC record's facing up/right/down/left -> the PR's direction
NPC_SHOW_BITS = 0x300                       # an NPC record's show bit n is event bit 300 + n





def trigger_object(px, py, eid, script_id, name):
    """A PR step-on trigger (object_type 2, Tiled tile object) at PR tile (px, py) running `script_id` (0: none yet,
    action_id 0)."""
    vals = {"action_id": 2 if script_id else 0, "direction": 0, "entity_id": eid, "gimmick": False,
            "ignore_route_link_object_id": -1, "link_object_id": 0, "object_id": 0, "object_type": 2,
            "script_id": script_id, "target_transportation_ids": ""}
    types = {bool: "bool", int: "int", str: "string"}
    return {"gid": 998, "height": 16, "id": eid, "name": name, "rotation": 0, "type": "", "visible": True,
            "width": 16, "x": px * 16, "y": (py + 1) * 16,
            "properties": [{"name": k, "type": types[type(v)], "value": v} for k, v in vals.items()]}


def answering_side(facing):
    """The accept_action_direction bit of a PR object (1 its upper side, 2 right, 4 lower, 8 left) for a party that
    faces it looking `facing` (event_translate.action_facings: 0 up, 1 right, 2 down, 3 left)."""
    return 1 << (facing + 2) % 4


def answers(spot, facings, at, props):
    """Whether the PR object of `props` on tile `at` answers a party on tile `spot` that looks one of `facings`: it is
    underfoot, or the next tile that way and open to be examined from this side."""
    return tuple(at) == tuple(spot) or any(
        (spot[0] + T.FACING_STEP[f][0], spot[1] + T.FACING_STEP[f][1]) == tuple(at)
        and props.get("accept_action_direction", 15) & answering_side(f) for f in facings)


def examine_object(px, py, eid, script_id, name, underfoot=False, doorway=False, sides=15):
    """A PR thing to examine (object_type 5) at PR tile (px, py) running `script_id`: something the party faces, from
    any of `sides` (answering_side's bits), or with `underfoot` a spot of the floor they stand on.
    With `doorway` the party can walk onto it once the wall there opens: the ground alone blocks it until then."""
    vals = {"accept_action_direction": 0 if underfoot else sides, "action_id": 2 if script_id else 0, "affected": True, "asset_id": 0,
            "birdview_puppet": False, "collision": not (underfoot or doorway), "confirm_landing": False, "direction": 0, "entity_id": eid,
            "flight_altitude_ratio": 1, "front": False, "gimmick": underfoot, "interactive_icon_h_offset": 0,
            "interactive_icon_type": 4, "interactive_icon_v_offset": -4 if underfoot else 0, "link_object_id": 0, "message_key": "",
            "object_id": 0, "object_type": 5, "script_id": script_id, "se_id": 0, "talk_target_transportation_ids": "",
            "target_transportation_ids": "", "visible_minimap": False}
    types = {bool: "bool", int: "int", str: "string"}
    return {"gid": 1001, "height": 16, "id": eid, "name": name, "rotation": 0, "type": "", "visible": True,
            "width": 16, "x": px * 16, "y": (py + 1) * 16,
            "properties": [{"name": k, "type": types[type(v)], "value": v} for k, v in vals.items()]}


def tile_object(prog, entry, x, y, px, py, eid, script_id, name, mode="field", doors=()):
    """The PR object for the event at `entry` of an SNES tile (x, y) drawn at PR tile (px, py): one to step on, or one
    to examine where the event only answers the action button (event_translate.examined_spot). `doors`: the map's exit
    tiles; a wall examined there is one the scene opens."""
    spot = T.examined_spot(prog, entry, x, y, mode)
    if spot is None:
        return trigger_object(px, py, eid, script_id, name)
    # (one side only: another thing can stand on the same tile, as a gravestone read from its other side)
    sides = sum(answering_side(f) for f in T.action_facings(prog, entry, mode)) if spot != (x, y) else 15
    return examine_object(px + spot[0] - x, py + spot[1] - y, eid, script_id, name, underfoot=spot == (x, y),
                          doorway=spot in doors, sides=sides)


def visibility_ops(t, items, always=(), untied_shown=True):
    """Room load-script ops hiding added NPCs: `items` = [(SNES map, NPC, show bit or None, entity id)]. A None bit:
    an actor its scene shows (always hidden at first); else hidden while the bit's PR flag is clear. A bit of
    `always`, or (with `untied_shown`) one the translator `t` has no tie or allocation for (Translator.untied),
    leaves its NPC shown; without it such a bit gets the mod's own flag (clear until a scene sets it).
    -> (ops, [(entity id, bit)] hidden)."""
    ops, hidden = [], []
    for snes_map, n, bit, eid in items:
        if bit is None:
            ops += t.puppet_ops([eid], [[T.op("Hide", kind=2)]])
            hidden.append((eid, bit))
            continue
        if bit in always or (untied_shown and t.untied(bit)):
            continue
        cat, idx = t.flag(bit)
        skip = "shown_%d_%03X" % (eid, bit)      # (an NPC may wait for two bits)
        ops += [T.op("Branch", i=[idx, 1, "@" + skip], s=[cat, T.EQ, "imm"],
                     comment="SNES map %d NPC %d: shown while bit %03X is set" % (snes_map, n, bit))]
        ops += t.puppet_ops([eid], [[T.op("Hide", kind=2)]])
        ops += [T.lab(skip)]
        hidden.append((eid, bit))
    return ops, hidden


def idle_actors(objects, scripts):
    """The entity ids of added NPC objects nobody needs: they have no script of their own, and none of the room's played
    `scripts` names them (the scene they were added for stayed the PR's, with the PR's people)."""
    named = {v for sc in scripts for m in sc["Mnemonics"] for v in m["operands"]["iValues"] if isinstance(v, int)}
    out = set()
    for o in objects:
        props = {q["name"]: q["value"] for q in o["properties"]}
        if not props.get("script_id") and props["entity_id"] not in named:
            out.add(props["entity_id"])
    return out


class Routes:
    """A mod's route manifest (data/<mod>_event_bindings.json): bindings that need more than a PR trigger, as data.
    Rows are `entries` ({"source": {"entry", "map", "npc", "kind"}, "decision": {...}}), top-level `patches` and
    `arrivals` shared by every scene the builder translates through `translator`, and named `flags`."""

    def __init__(self, path):
        self.path = path
        self.doc = read_json(path)
        self.flags = {k: tuple(v) for k, v in self.doc.get("flags", {}).items()}
        self.entries = self.doc.get("entries", [])
        self.patches = self.doc.get("patches", {})
        self.battle_rules = {r["bit"]: r["until"] for r in self.doc.get("battle_rules", [])}
        self.arrivals = {tuple(r["source"]): (r["target"]["room"], r["target"]["point_id"])
                         for r in self.doc.get("arrivals", [])}
        self.by_entry = {E.parse_addr(r["source"]["entry"]): r for r in self.entries}

    def decision(self, addr):
        row = self.by_entry.get(addr)
        return row["decision"] if row else {}

    def spawns(self):
        """The entries whose decision spawns an NPC (staged by the builder, not by its generic translation)."""
        return [r for r in self.entries if "spawn" in r["decision"]]

    def owned(self):
        """Entry addresses the manifest stages itself (their generic translation is skipped)."""
        return {E.parse_addr(r["source"]["entry"]) for r in self.spawns()}

    def rooms(self, kind=None):
        """{entry: the PR room a decision fixes} (a trigger the room match would put elsewhere), of one source kind."""
        return {E.parse_addr(r["source"]["entry"]): r["decision"]["target"]["room"]
                for r in self.entries if "room" in r["decision"].get("target", {})
                and kind in (None, r["source"].get("kind"))}

    def retired(self):
        """Script-name prefixes earlier builds used for these entries (their registrations are removed)."""
        return tuple(p for r in self.entries for p in r["decision"].get("retire", []))

    def translator(self, base, decision=None, shared=True):
        """`base` with the shared patches and arrivals (unless not `shared`), and a decision's own patches."""
        if not shared:
            return patched(base, (decision or {}).get("patches"), self.flags)
        patches = dict(self.patches)
        for a, p in ((decision or {}).get("patches") or {}).items():
            patches[a] = {**patches.get(a, {}), **p}
        return patched(base, patches, self.flags, self.arrivals, self.battle_rules)

    def battle_scripts(self, translator):
        """[(name, script)]: the PR battle scripts whose rule ends once a story flag is set (`battle_rules`)."""
        import port_native_bits
        return [port_native_bits.rule_until(bit, flag_ref(translator, ref, self.flags))
                for bit, ref in sorted(self.battle_rules.items())]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("suggest", "stage"))
    parser.add_argument("source", help="patched ROM path or a named loader")
    parser.add_argument("inventory", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--reviewed", type=Path, help="previous review (suggest) or approved review (stage)")
    parser.add_argument("--module", action="append", default=[], help="load a mod's ROM adapter")
    parser.add_argument("--adapter", help="module with optional room evidence and translation hooks")
    parser.add_argument("--ranges", default="", help="extra event address ranges, as in event_port")
    args = parser.parse_args(argv)
    try:
        for module in args.module:
            importlib.import_module(module)
        adapter = importlib.import_module(args.adapter) if args.adapter else None
        ranges = [tuple(int(x, 16) for x in interval.split("-")) for interval in args.ranges.split(",") if interval]
        rom = (E.load(args.source) if args.source in ("us", "jp") or args.source in E.LOADERS
               else D.rom_for(args.source, ranges))
        program = E.Program(rom).walk_all()
        inventory = read_json(args.inventory)
        previous = read_json(args.reviewed) if args.reviewed is not None else None
        game_data = data.GameData()
        rooms = getattr(adapter, "rooms", None)
        if args.command == "suggest":
            review = suggest(inventory, program, RoomAssets(game_data, rooms), previous=previous,
                             map_matches=getattr(adapter, "map_matches", SM.pr_maps))
            args.output.write_text(json.dumps(review, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"Review {dict(Counter(row['status'] for row in review['entries']))}: {args.output}")
        else:
            if previous is None:
                raise ValueError("Supply the approved binding manifest with --reviewed")
            if args.output.exists() and (not args.output.is_dir() or any(args.output.iterdir())):
                raise ValueError("Stage into a new or empty output directory")
            mod = magicite.MagiciteMod(args.output, game_data, keys_name="event_bindings")
            review = stage(mod, inventory, previous, program, rooms=rooms,
                           make_translator=getattr(adapter, "make_translator", None),
                           prepare_entrance=getattr(adapter, "prepare_entrance", None))
            mod.write(clean=False)
            print(f"Staged {len(review)} approved bindings: {args.output}")
            for script, notes in review.items():
                for note in notes:
                    print(f"{script}: {note}")
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"event_bindings: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
