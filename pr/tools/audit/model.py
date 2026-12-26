"""A port for the audits: its files laid over the game's own, and the event package when it has one.

A port (a Magicite folder) holds whole files for the rooms and scripts it changes and the changed rows of the tables
and texts it changes, in the game's own folder layout; anything it doesn't hold is the game's.
"""
import base64
import csv
import io
import json
import os
from functools import lru_cache

SERIAL = ("Assets", "GameAssets", "Serial")
MASTER = ("master",) + SERIAL + ("Data", "Master")
MESSAGE = ("message",) + SERIAL + ("Data", "Message")
SEVERITIES = ("high", "medium", "low", "info")


def finding(audit, rule, key, severity, text, **detail):
    """One finding. `key` names the place, not the seed, wherever the finding is about the base (the same in every
    seed), so one baseline entry covers it; `text` is one line a person can act on."""
    assert severity in SEVERITIES, severity
    return {"audit": audit, "rule": rule, "key": f"{audit}/{rule}/{key}", "severity": severity, "text": text,
            "detail": detail}


def _rows(text):
    return list(csv.DictReader(io.StringIO(text)))


class Port:
    """One port for the audits: a folder with the port's files (in `port/`, or the folder itself), and beside them
    whatever its maker left: the seed's record (*_seed.json), the porter's report (port_report.json), a spoiler log
    (*_spoiler.txt, or *_log.txt). `pkg` and `dl` are the kit's event package and dialect when the port has them
    (event_vm.json, event_dialect.json: a port whose events run on the kit's SNES event VM), else None.

    `under`: folders the game also reads beneath this port's files and over its own, lowest first (a randomizer's
    static part, which every seed lies on). A `files/` folder inside the port holds more of its files (a live
    seed's: master/ and message/ beside files/<group>/Assets/...). `roots` is all of them, lowest first; the
    port's own are `own`."""

    def __init__(self, folder, vanilla, under=(), files=None):
        self.dir = folder
        sub = os.path.join(folder, "port")
        self.port = files or (sub if os.path.isdir(sub) else folder)     # files: the port's files, kept elsewhere
        self.van = vanilla
        files = os.path.join(self.port, "files")
        self.own = [self.port] + ([files] if os.path.isdir(files) else [])
        self.roots = [u for u in under if os.path.isdir(u)] + self.own
        self.info = self._json(self._first(folder, "_seed.json"), {})
        self.report = self._json(os.path.join(folder, "port_report.json"), {})
        self.pkg = self._json(os.path.join(self.port, "event_vm.json"), {}) or None
        self.dl = self._json(os.path.join(self.port, "event_dialect.json"), {}) or None
        self.code = base64.b64decode(self.pkg["code"]) if self.pkg else b""
        self.events = self.pkg["events"] if self.pkg else []
        self.owned = set(self.pkg.get("owned", [])) if self.pkg else set()
        path = self._first(folder, "_spoiler.txt") or self._first(folder, "_log.txt")
        self.spoiler = open(path, encoding="utf-8", errors="replace").read() if path else ""
        self.name = os.path.basename(os.path.normpath(folder))
        self.shared = {}      # what one audit found that a later one reads (the order is the caller's)
        self.extra_keys = set()   # line keys the mod's plugin gives text itself (its own dialogue file): the profile's
        # {SNES map: [[kind, x, y, entry]]}: the triggers and NPCs the mod left as the original game has them (the
        # profile's, from the two ROMs: ff5_events.vanilla_triggers); None when the profile couldn't tell
        self.vanilla_triggers = None

    def __hash__(self):
        return id(self)

    def __eq__(self, other):
        return self is other

    @staticmethod
    def _first(folder, suffix):
        for f in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
            if f.endswith(suffix):
                return os.path.join(folder, f)
        return None

    @staticmethod
    def _json(path, default=None):
        if not path or not os.path.exists(path):
            if default is None:
                raise FileNotFoundError(path)
            return default
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    # --- files: the port's over the game's ---

    def path(self, *rel):
        """The port's file when it has one, else the game's (which may not exist)."""
        for root in reversed(self.roots):
            p = os.path.join(root, *rel)
            if os.path.exists(p):
                return p
        return os.path.join(self.van, *rel)

    def from_port(self, *rel):
        return any(os.path.exists(os.path.join(root, *rel)) for root in self.roots)

    def rel(self, path):
        """A file's path inside the game's layout (from whichever root holds it), with forward slashes."""
        a = os.path.abspath(path)
        for root in sorted(self.roots + [self.van], key=len, reverse=True):
            r = os.path.abspath(root)
            if a.startswith(r + os.sep):
                return os.path.relpath(a, r).replace("\\", "/")
        return a.replace("\\", "/")

    def is_ours(self, path):
        """Whether a file is the port's (any of its roots), not the game's."""
        a = os.path.abspath(path)
        return any(a.startswith(os.path.abspath(r) + os.sep) for r in self.roots)

    def walk(self, want, own=False):
        """Every file of the port's roots (own=True: of the port itself, not what lies under it) whose name passes
        `want`, the highest root's copy of a file only."""
        seen = set()
        for root in reversed(self.own if own else self.roots):
            skip = [os.path.abspath(o) for o in self.roots if o != root and os.path.abspath(o).startswith(os.path.abspath(root) + os.sep)]
            for d, dirs, files in os.walk(root):
                dirs[:] = [x for x in dirs if os.path.abspath(os.path.join(d, x)) not in skip]
                for f in files:
                    if want(f):
                        p = os.path.join(d, f)
                        r = self.rel(p)
                        if r not in seen:
                            seen.add(r)
                            yield p

    @lru_cache(maxsize=None)
    def json_file(self, *rel):
        p = self.path(*rel)
        if not os.path.exists(p):
            return None
        with open(p, encoding="utf-8") as f:
            return json.load(f)

    @lru_cache(maxsize=None)
    def table(self, name, game=False):
        """{id: row} of a master table, the port's rows over the game's (game: the game's alone)."""
        out = {}
        for root in [self.van] + ([] if game else self.roots):
            p = os.path.join(root, *MASTER, name + ".csv")
            if os.path.exists(p):
                with open(p, encoding="utf-8-sig") as f:
                    for r in _rows(f.read()):
                        try:
                            out[int(r["id"])] = r
                        except (KeyError, ValueError):
                            pass
        return out

    @lru_cache(maxsize=None)
    def vanilla_table(self, name):
        """{id: row} of the game's own master table."""
        out = {}
        p = os.path.join(self.van, *MASTER, name + ".csv")
        if os.path.exists(p):
            with open(p, encoding="utf-8-sig") as f:
                for r in _rows(f.read()):
                    try:
                        out[int(r["id"])] = r
                    except (KeyError, ValueError):
                        pass
        return out

    @lru_cache(maxsize=None)
    def text(self, name):
        """{key: text} of a message file, the port's lines over the game's."""
        out = {}
        for root in [self.van] + self.roots:
            p = os.path.join(root, *MESSAGE, name + ".txt")
            if os.path.exists(p):
                with open(p, encoding="utf-8-sig") as f:
                    for line in f.read().split("\n"):
                        k, tab, v = line.rstrip("\r").partition("\t")
                        if tab:
                            out[k] = v
        return out

    @lru_cache(maxsize=None)
    def port_text_keys(self, name):
        """The keys the port itself writes in a message file."""
        keys = set()
        for root in self.roots:
            p = os.path.join(root, *MESSAGE, name + ".txt")
            if os.path.exists(p):
                with open(p, encoding="utf-8-sig") as f:
                    keys.update(line.partition("\t")[0] for line in f.read().split("\n") if "\t" in line)
        return frozenset(keys)

    # --- rooms ---

    @staticmethod
    def room_rel(room):
        place = "_".join(room.split("_")[:2])          # Map_20051
        return (place.lower(),) + SERIAL + ("Res", "Map", place, room)

    @lru_cache(maxsize=None)
    def room_files(self, room):
        """The file names of a room's folder, the port's and the game's together."""
        names = set()
        for root in self.roots + [self.van]:
            d = os.path.join(root, *self.room_rel(room))
            if os.path.isdir(d):
                names.update(os.listdir(d))
        return frozenset(names)

    @lru_cache(maxsize=None)
    def room_objects(self, room):
        """[{layer file, type, x, y, props}] of a room's objects: its own layout (entity_default.json) and each story
        layer (ev_*.json). Cells as the event package counts them (a tile object's y is its bottom edge)."""
        out = []
        for fn in sorted(self.room_files(room)):
            if not (fn == "entity_default.json" or fn.startswith("ev_")) or not fn.endswith(".json"):
                continue
            doc = self.json_file(*self.room_rel(room), fn)
            for layer in (doc or {}).get("layers", []):
                for o in layer.get("objects", []):
                    p = {x["name"]: x["value"] for x in o.get("properties", [])}
                    out.append({"layer": fn[:-5], "type": p.get("object_type"), "name": o.get("name", ""),
                                "x": int(o["x"] // 16), "y": int(o["y"] // 16) - ("gid" in o), "props": p})
        return out

    @lru_cache(maxsize=None)
    def _layouts(self):
        from room_layouts import Layouts

        def script(room):
            name = self.map_script(room)
            fn = next((f for f in self.room_files(room) if name and f.lower() == name.lower() + ".json"), None)
            return self.json_file(*self.room_rel(room), fn) if fn else None
        return Layouts(lambda room: [(o["layer"], o["type"], o["x"], o["y"], o["props"]) for o in self.room_objects(room)],
                       script, self.pkg.get("native_flags"))

    def met(self, room, entity):
        """{True, False}: whether a room's object can be on the field in this port, and whether it can be missing
        (room_layouts.Layouts, as the package's writer goes by it)."""
        return self._layouts()(room, entity)

    @lru_cache(maxsize=None)
    def rooms(self):
        """{PR map id: room name} (map.csv)."""
        return {i: r["map_name"] for i, r in self.table("map").items()}

    @lru_cache(maxsize=None)
    def room_ids(self):
        return {name: i for i, name in self.rooms().items()}

    @lru_cache(maxsize=None)
    def map_script(self, room):
        """The name of a room's own script (map.csv script_id -> map_script.csv), or None."""
        i = self.room_ids().get(room)
        row = self.table("map").get(i) if i is not None else None
        try:
            return self.table("map_script")[int(row["script_id"])]["script_name"]
        except (KeyError, TypeError, ValueError):
            return None

    @lru_cache(maxsize=None)
    def script_names(self):
        """{script id: name} (script.csv): what an object's script_id runs."""
        return {i: r["script_name"] for i, r in self.table("script").items()}

    # --- the package's maps ---

    @lru_cache(maxsize=None)
    def snes_maps_of(self):
        """{PR room name: [(SNES map, the package's room row)]}: every SNES map a PR room can stand for."""
        out = {}
        for m, d in ((self.pkg or {}).get("maps") or {}).items():
            for r in d.get("rooms") or []:
                out.setdefault(r["name"], []).append((int(m), r))
        return out

    def place(self, snes_map):
        """A short name for an SNES map: its PR room and area, or "no PR room"."""
        d = self.pkg["maps"].get(str(snes_map)) or {}
        pr = d.get("pr")
        if not pr:
            return f"SNES map {snes_map} (no PR room)"
        return f"SNES map {snes_map} ({pr['name']}{self.area(pr['name'])})"

    def area(self, room):
        row = self.table("map").get(self.room_ids().get(room))
        try:
            key = self.table("area")[int(row["area_id"])]["area_name"]
        except (KeyError, TypeError, ValueError):
            return ""
        t = self.text("system_en").get(key, "")
        return f", {t}" if t else ""
