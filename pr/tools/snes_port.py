"""The game-free half of a blind porter (kit tool, any game): what turns a SNES mod's changed records
into the PR rows they belong to, once a game module has read the records and an id map has linked
them (snes_pr_map). port_ff4.py and port_ff5.py are built on it.

    class Port(SnesPort):
        def __init__(self, mod_data, name, ...):
            super().__init__(name, "ff5", gd, idmap, out)
            ...
        def port_items(self):
            self.port_rows("weapon", "weapon", van, mod, pr_id, [("attack", get, "attack", "identity"), ...])

- port_rows(): fits each field's conversion from the vanilla pairs (snes_pr_map.fit: identity, a
  ratio, a table), then writes only the values the mod changed, in PR units, onto the mapped rows.
- conv(): one value; a field with no learned conversion keeps the PR row's own ratio to the SNES
  value (the PR rebalanced that row) unless the slot now holds another thing.
- port_masks(): a SNES bit mask the PR keeps as a group id (element resistances, status immunities:
  attribute_group / condition_group rows) onto the group with those members, found or made
  (snes_pr_map.GroupTable). Never through port_rows: a fit there would write the mask itself.
- write_shop(): a shop's item list onto its PR product group (rows reused, added or emptied);
  port_shop_lists(), port_spell_rows() and port_parties() are the shops, spells and formations
  skeletons a game fills with its records and field specs.
- write_report(): build/port_checks/<name>_<game>_port.json.
- run() / main(): the pipeline. A game lists its stages (STAGES before the Magicite folder is
  written, WRITE_STAGES after it); --only / --skip pick stages by name.
"""
import argparse
import json
import os
import re

import snes_pr_map as SM
from prkit import data, magicite
from prkit import weapon_procs as WP

PR_ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def readable(text):
    """False for text still holding raw codes (a letter neither the table nor the font gave)."""
    return not re.search(r"\\x[0-9A-Fa-f]{2}", text or "")


def clean(text):
    """A SNES name/description for PR text: icon codes and padding dropped, spaces tidied."""
    t = re.sub(r"\\x[0-9A-Fa-f]{2}", "", text or "")
    t = re.sub(r"\\[a-z]+(\[[0-9A-F]{2}\])?", "", t)
    t = re.sub(r"\{[a-z_]+\}", "", t)          # icon names from the newer char tables ({dagger})
    return re.sub(r"\s+", " ", t).strip()


def pr_plain(text):
    """A PR text without its markup (<IC_NIF>Knife -> Knife)."""
    return re.sub(r"<[^>]*>", "", text or "").strip()


def with_icon(pr_text, name):
    """A new name keeping the PR text's leading icon tag (<IC_NIF>: the menu's weapon-type icon)."""
    m = re.match(r"<IC_[A-Z0-9_]+>", pr_text or "")
    return m.group(0) + name if m and not name.startswith("<") else name


def a_an(word):
    return ("an " if word[:1].lower() in "aeiou" else "a ") + word


COMBAT_RULES = ("snes", "pr")
BATTLE_EXTRA = (WP.GROUP, WP.ASSET + ".json")


class SnesPort:
    # the port's default battle rules (kit CombatRules, combat.json): its SNES AI and engine routines, or the PR's own;
    # the player's config or a mod's own switch (a seed flag) can still pick the other
    combat_rules = "snes"
    # the game's SNES ATB on the PR's battle system (kit PrKit/Ff5/OriginalAtb: "snes" on, "pr" off), or None for a
    # game the kit has none for; written to combat.json as "atb" (a seed option can still switch it)
    snes_atb = None
    # more of combat.json: what the port asks of the kit's battle rules beside those two, by the kit feature that reads
    # it (kit CombatRules.PortSetting). A randomizer's seed sets these from its options:
    #   "rewards": {"experience": {"times", "max"}, "ability_points": {"times", "max"}}   PrKit/PortRewards
    #   "encounters": "every_step"                                                         PrKit/PortEncounters
    #   "next_forms": {"monster": the one that takes over from it}                         PrKit/Ff5/FormRewards
    #   "battle_speed": 0-4 (the Config menu's, 0 slowest), for a new game                 PrKit/Events/PortStart
    #   "jobs": "one_each" (FF V: four fighters leave the menu with four jobs)             PrKit/Ff5/OneEachJobs
    #   "weapon_rules": {"plain": [items], "escapes": {weapon: how many it counts}}        PrKit/Ff5/WeaponRules
    combat_settings = None


    ADDED_POINT_ENTITY_FIRST = 9500   # entity ids of the arrival points a port adds to a room (point id added)

    # own maps: a game's porter tells the PR map id of a room and the PR bgm of an SNES map's song (None: the room's)
    def host_room_id(self, room):
        raise NotImplementedError

    def snes_map_bgm(self, pkg, m):
        return None

    def own_map(self, pkg, m, h):
        """A hosted SNES map as a new PR map of its own (kit prkit.new_map): a copy of its host room with only the
        port's objects for it (its added NPCs, its arrival points), the SNES map's size and walkable cells (data
        own_map {"size", "blocked": SNES cells}), the SNES map's song, no ambient sound, encounters or place name; the host
        room gets back what the port added to it for this map, and the package points the map at the new one."""
        from prkit import new_map as NM
        room, dx, dy = h["room"], int(h.get("dx", 0)), int(h.get("dy", 0))
        pid = self.host_room_id(room)
        mine = {a["entity"] for a in pkg.get("added", {}).get(str(pid), []) if a.get("snes_map") == m}
        points = [p for p in pkg.get("added_points", {}).get(str(pid), []) if p.get("snes_map", m) == m]
        mine |= {self.ADDED_POINT_ENTITY_FIRST + p["point"] for p in points}
        own = h["own_map"] if isinstance(h["own_map"], dict) else {}
        size = tuple(own["size"]) if own.get("size") else None
        walkable = None
        if size:
            # the SNES map's cells (it wraps: shifted by dx, dy they wrap into the new map too), all but the blocked
            W, H = size
            blocked = {tuple(c) for c in own.get("blocked", [])}
            walkable = {((x + dx) % W, (y + dy) % H) for x in range(W) for y in range(H) if (x, y) not in blocked}
        row = {"environmental_se_id": 0, "monster_set_id": 0, "required_steps_min": 0, "required_steps_max": 0,
               "map_title": "None", "reverb_flag": 0}
        bgm = own.get("bgm_id", self.snes_map_bgm(pkg, m))
        if bgm is not None:
            row["bgm_id"] = bgm

        def keep(o):
            return NM.points_only(o) or NM.props(o).get("entity_id") in mine
        name, nid = NM.new_map(self.mm, self.gd, room, keep=keep, walkable=walkable, row=row, size=size)
        # the host room as it was but for its own map's objects
        group, folder = NM._place(room)
        rel = f"{NM.RES}/{folder}/{room}/entity_default.json"
        have = self.mm.assets.get((group, rel))
        if have:
            doc = json.loads(have[1])
            NM._filter(doc["layers"], lambda o: NM.props(o).get("entity_id") not in mine)
            self.mm.asset(group, rel, doc)
        # the package: the map's room is the new map; its NPCs mirror no host object (they aren't in it)
        mp = pkg["maps"][str(m)]
        for r in mp.get("rooms", []) + [mp.get("pr", {})]:
            if r.get("id") == pid:
                r["id"], r["name"] = nid, name
                if "entities" in r:
                    r["entities"] = {k: v for k, v in r["entities"].items() if v >= 0}
        if "entities" in mp:
            mp["entities"] = {k: v for k, v in mp["entities"].items() if v >= 0}
        for k, w in pkg.get("warps", {}).items():
            if isinstance(w, list) and len(w) == 3 and w[0] == pid and w[2] == m:
                w[0] = nid
        if (start := pkg.get("start")) and start["map"] == pid and start["snes_map"] == m:
            start["map"] = nid
        for key in ("added", "added_points"):
            rows = pkg.get(key, {}).get(str(pid), [])
            moved = [r for r in rows if (r.get("snes_map") == m if key == "added" else r.get("snes_map", m) == m)]
            if moved:
                pkg[key][str(pid)] = [r for r in rows if r not in moved]
                if not pkg[key][str(pid)]:
                    del pkg[key][str(pid)]
                for r in moved:
                    r["room"] = name
                pkg[key].setdefault(str(nid), []).extend(moved)
        self.log(f"SNES map {m}: its own PR map {nid} ({name}, from {room}): {len(mine)} objects, "
                 f"{len(walkable) if walkable else 'the room'}'s walkable cells, bgm {row.get('bgm_id', 'kept')}")
        self.report.setdefault("own_maps", {})[str(m)] = {"id": nid, "name": name, "from": room}

    def __init__(self, name, game, gd=None, idmap=None, out=None, combat=None, atb=None):
        if combat is not None:
            if combat not in COMBAT_RULES:
                raise ValueError(f"combat rules {combat!r}: one of {COMBAT_RULES}")
            self.combat_rules = combat
        if atb is not None:
            if atb not in COMBAT_RULES:
                raise ValueError(f"ATB {atb!r}: one of {COMBAT_RULES}")
            self.snes_atb = atb
        self.name = name
        self.game = game
        self.gd = gd or data.GameData(game)
        self.idm = idmap
        self.out = out or os.path.join(PR_ROOT, "mods", name)
        self.mm = magicite.MagiciteMod(self.out, self.gd, keys_name=name.lower())
        self.report = {"mod": name, "game": game, "tables": {}, "skipped": [], "fits": {}, "text": {}}
        self._levels = {}           # (_level's: what it read of each room)

    # --- what the event package adds to the rooms ---------------------------------------------------
    def added_npcs(self, added, people=None):
        """The NPC objects the event package adds to rooms (snes_event_common.AddedPeople): written into each room's
        entity_default (the port's own copy of it when an earlier stage edited it). They talk through the event VM's
        router (no PR script); the kit shows them only while the room stands for their SNES map. people: the package's, for
        a game whose port says how its people stand and walk (dress_person)."""
        import snes_event_common as SC
        for rows in added.values():
            rname = rows[0]["room"]
            group, rel, doc = self._room_doc(rname, "entity_default.json")
            first = next(l for l in doc["layers"] if l.get("type") == "objectgroup" or "objects" in l)
            grounds = {}
            for r in rows:
                if r.get("body") == "tiles":            # (tiles of the room's own that move with another object)
                    continue
                layer = self._level(rname, doc, r["x"], r["y"], first, near="facing" in r)
                o = SC.npc_object(r["x"], r["y"], r["entity"], r["look"], 4, 0,
                                  f"PrKitNpc_{r['snes_map']}_{r['npc']}")
                scene_actor = r["show_bit"] < 0
                for prop in o["properties"]:
                    if prop["name"] == "action_id" and not scene_actor:
                        prop["value"] = 2      # talks: the router answers it (the SNES NPC's event)
                    elif prop["name"] == "collision" and scene_actor:
                        prop["value"] = False
                if "facing" in r or "body" in r:
                    self.dress_person(o, r, layer, grounds, people or {})
                for l in doc["layers"]:
                    if any(x.get("id") == r["entity"] for x in l.get("objects", [])):
                        l["objects"] = [x for x in l["objects"] if x.get("id") != r["entity"]]
                layer["objects"] = layer.get("objects", []) + [o]
            self.mm.asset(group, rel, doc)
            self.log(f"room {rname}: {len(rows)} NPC objects added")

    # an NPC's pace (cells a second by the SNES's four speeds) as the nearest of the remaster's own: move_speed_id and
    # move_interval_id. (PrKit SnesPeople gives it the exact one.)
    PACES = {0: (4, 2), 1: (2, 0), 2: (0, 0), 3: (0, 0)}
    SPOT_PROPS = [("accept_action_direction", "int", 15), ("action_id", "int", 0), ("affected", "bool", False), ("asset_id", "int", 0),
                  ("background", "bool", False), ("birdview_puppet", "bool", False), ("collision", "bool", True), ("confirm_landing", "bool", False),
                  ("direction", "int", 0), ("entity_id", "int", 0), ("flight_altitude_ratio", "float", 1), ("front", "bool", False),
                  ("gimmick", "bool", False), ("interactive_icon_h_offset", "int", 0), ("interactive_icon_type", "int", 0),
                  ("interactive_icon_v_offset", "int", 0), ("link_object_id", "int", 0), ("message_key", "string", ""), ("object_id", "int", 0),
                  ("object_type", "int", 5), ("script_id", "int", 0), ("se_id", "int", 0), ("talk_target_transportation_ids", "string", ""),
                  ("target_transportation_ids", "string", ""), ("visible_minimap", "bool", False)]
    EFFECT_PROPS = [("action_id", "int", 0), ("affected", "bool", False), ("asset_id", "int", 0), ("birdview_puppet", "bool", False),
                    ("blend_type", "int", 0), ("building", "bool", False), ("collision", "bool", False), ("direction", "int", 0),
                    ("entity_id", "int", 0), ("flight_altitude_ratio", "float", 1), ("front", "bool", False), ("ignore_depth_test", "bool", False),
                    ("link_object_id", "int", 0), ("object_id", "int", 0), ("object_type", "int", 11), ("play_on_awake", "bool", True),
                    ("script_id", "int", 0), ("split", "bool", True), ("visible_minimap", "bool", False), ("zoffset", "int", -1)]
    AREA_FIRST = 9000           # object ids of the grounds a port gives its wanderers

    def dress_person(self, o, r, layer, grounds, people):
        """An added NPC as its game's port describes it (ff4_people): the way it faces, steps in place, turns to who speaks
        to it, wanders (a ground of its own in the layer); or no person at all: an unseen thing in the way ("spot"), a
        picture of the effects' ("effect")."""
        kind = r.get("body")
        if kind:
            o["properties"] = [{"name": n, "type": t, "value": v} for n, t, v in (self.SPOT_PROPS if kind == "spot" else self.EFFECT_PROPS)]
        values = {"entity_id": r["entity"], "asset_id": r["look"]}
        if kind == "spot":
            values.update(action_id=2 if r["talks"] else 0, interactive_icon_type=5 if r["talks"] else 0)
        elif not kind:
            values.update(direction=1 << r["facing"], action_id=2 if r["talks"] else 0, eye_contact=bool(r.get("turns")),
                          turn_around=bool(r.get("turns")), move_type=1 if r.get("steps") else 0, idling=bool(r.get("steps")))
            if "ground" in r:
                if r["ground"] not in grounds:
                    grounds[r["ground"]] = self.AREA_FIRST + len(grounds)
                    x, y, lines = people["grounds"][r["ground"]]
                    layer["objects"] = layer.get("objects", []) + [
                        {"height": 16 * len(lines), "id": 1000 + grounds[r["ground"]], "name": "MoveArea", "rotation": 0, "type": "", "visible": True,
                         "width": 16 * max(v.bit_length() for v in lines), "x": 16 * x, "y": 16 * y,
                         "properties": [{"name": n, "type": "int", "value": v} for n, v in
                                        (("entity_id", 0), ("object_id", grounds[r["ground"]]), ("object_type", 13))]}]
                speed, pause = self.PACES[r["speed"]]
                values.update(move_type=2, link_object_id=grounds[r["ground"]], move_speed_id=speed, move_interval_id=pause, move_step=1)
        for prop in o["properties"]:
            prop["value"] = values.get(prop["name"], prop["value"])

    def added_points(self, added):
        """The arrival points the event package adds to the rooms (a warp lands on its own cell, facing its way): a copy
        of the room's first arrival point (PointIn; first_point where only events lead) at each cell, written into
        entity_default."""
        for rows in added.values():
            rname = rows[0]["room"]
            group, rel, doc = self._room_doc(rname, "entity_default.json")
            layer, like = None, None
            for l in doc["layers"]:
                for o in l.get("objects", []):
                    if {x["name"]: x["value"] for x in o.get("properties", [])}.get("object_type") == 0:
                        layer, like = l, o
                        break
                if like:
                    break
            if like is None:
                like, layer = self.first_point(rname), next((l for l in doc["layers"] if "objects" in l), None)
                if layer is None:
                    self.log(f"room {rname}: no layer for an arrival point: {len(rows)} points not added")
                    continue
            top = max([o.get("id", 0) for l in doc["layers"] for o in l.get("objects", [])] + [0])
            for k, r in enumerate(rows):
                o = json.loads(json.dumps(like))
                o["id"] = top + 1 + k
                o["name"] = f"PrKitPoint_{r['point']}"
                o["x"] = r["x"] * 16
                o["y"] = (r["y"] + ("gid" in o)) * 16
                for prop in o["properties"]:
                    if prop["name"] == "object_id":
                        prop["value"] = r["point"]
                    elif prop["name"] == "entity_id":
                        prop["value"] = self.ADDED_POINT_ENTITY_FIRST + r["point"]
                    elif prop["name"] == "direction" and "direction" in r:
                        prop["value"] = r["direction"]
                on = self._level(rname, doc, r["x"], r["y"], layer)
                on["objects"] = on.get("objects", []) + [o]
            self.mm.asset(group, rel, doc)
            self.log(f"room {rname}: {len(rows)} arrival points added")

    def first_point(self, rname):
        """The arrival point of a room that has none yet (a game's port gives it the room's title)."""
        import snes_event_common as SC
        return SC.point_object()

    def _room_doc(self, rname, fn):
        """(group, path, document) of a PR room's file: the port's own copy when an earlier stage wrote one."""
        f = os.path.join(self.gd.root, *self._room_rel(rname), fn)
        group, rel = self._group_path(f)
        have = self.mm.assets.get((group, rel))
        if have:
            return group, rel, json.loads(have[1])
        with open(f, encoding="utf-8-sig") as src:
            return group, rel, json.load(src)

    def _level(self, rname, doc, x, y, other, near=False):
        """The object layer of a room's entity file that something standing on cell (x, y) goes on. A room can have two or
        three levels, each a collision layer with an object layer of the same name (GroundCollision, GroundObject): the
        one that is open there, as for all the games' own arrival points and people. other: the layer where no level is
        open there, or several; near: then first the one open beside it."""
        if rname not in self._levels:
            try:
                layers = self._room_doc(rname, "collision.json")[2]["layers"]
            except FileNotFoundError:
                layers = []
            self._levels[rname] = [(l["name"].replace("Collision", "Object"), l["width"], l["data"]) for l in layers
                                             if l.get("data") and l.get("width")]
        for xx, yy in [(x, y), (x, y + 1), (x, y - 1), (x + 1, y), (x - 1, y)][:5 if near else 1]:
            at = [name for name, w, data in self._levels[rname]
                  if 0 <= xx < w and 0 <= yy * w + xx < len(data) and data[yy * w + xx] != 1]
            if len(at) == 1:
                return next((l for l in doc["layers"] if l["name"] == at[0]), other)
        return other

    def _room_rel(self, rname):
        """(group, path parts...) of a PR room's folder in the extracted data."""
        place = "_".join(rname.split("_")[:2])
        return (place.lower(), "Assets", "GameAssets", "Serial", "Res", "Map", place, rname)

    def _group_path(self, f):
        rel = os.path.relpath(f, self.gd.root).replace("\\", "/")
        group, path = rel.split("/", 1)
        return group, path

    def set_start(self, start):
        """A port's own New Game start (its event package's "start"): the game's initialize_data rows put a new game on
        that PR map and arrival point instead of the PR's opening (the kit's PortStart runs the start event there).
        start["gil"], when the game's module gives it: the gil the SNES game holds before that event runs. The PR's
        own INIT_GIL can stand for a grant its opening no longer makes as an event (FF V: 500, the SNES intro's), and
        the mod's start event makes its own grant, so a port that kept the PR's figure started with both.
        start["items"], likewise: [(PR content, count)] the SNES game holds before the event (FF V: none; the PR's rows
        hand out a Memento and three Potions on top of the three the event gives)."""
        t = self.mm.table("initialize_data")
        keys = {r["key_name"]: i for i, r in t.rows.items()}
        rows = [("INT_START_MAP_ID", start["map"]), ("INT_MAP_POINTIN", start["point"])]
        if start.get("gil") is not None:
            rows.append(("INIT_GIL", start["gil"]))
        for key, value in rows:
            if key not in keys:
                raise KeyError(f"initialize_data has no {key}")
            t.set(keys[key], "value1", value)
        if start.get("items") is not None:
            self.set_start_items(t, keys, list(start["items"]))

    START_ITEMS = 5         # initialize_data's INIT_ITEM_1..5 (value1 the content, value2 the count)

    def set_start_items(self, t, keys, items):
        if len(items) > self.START_ITEMS:
            raise ValueError(f"{len(items)} starting items: initialize_data has room for {self.START_ITEMS}")
        for n in range(1, self.START_ITEMS + 1):
            key = f"INIT_ITEM_{n}"
            if n <= len(items):
                content, count = items[n - 1]
                row = keys.get(key)
                if row is None:
                    t.add({"key_name": key, "value1": content, "value2": count})
                else:
                    t.set(row, "value1", content)
                    t.set(row, "value2", count)
            elif key in keys:
                # the game looks each row up by its key and skips one it doesn't find; a row can't be taken out of
                # the game's own table, only changed
                t.set(keys[key], "key_name", key + "_UNUSED")

    # --- items that run an event ------------------------------------------------------------------
    ITEM_EVENT = "KIT:item_event"         # the kit's SysCall (PrKit/Events/ItemEvents.cs)

    def item_event_item(self, like_item, name, description, tag):
        """A new PR item the field item menu uses the way it uses its tent (`like_item`, a PR item id whose menu
        function runs a script: ScriptExecution): its own function group names its own script row, whose request the
        kit's item hook takes (PrKit/Events/ItemEvents.cs: the item's content id from that script id); the kit runs
        the event the port's package gives that content (event_vm.json "item_events"). Returns the content id.
        English name and description only."""
        items, content, groups = self.mm.table("item"), self.mm.table("content"), self.mm.table("function_group")
        scripts = self.mm.table("script")
        src = items.rows[like_item]
        gid = groups.add({}, copy_of=int(src["menu_function_group_id"]))
        name_key, desc_key = f"MSG_ITEM_NAME_PRKIT_{tag}", f"MSG_ITEM_INF_PRKIT_{tag}"
        iid = items.add({"sort_id": max(int(r["sort_id"]) for r in items.rows.values()) + 1,
                         "menu_function_group_id": gid, "sales_not_possible": 1, "sell": 0}, copy_of=like_item)
        cid = content.add({"mes_id_name": name_key, "mes_id_battle": "None", "mes_id_description": desc_key,
                           "icon_id": 0, "type_id": 1, "type_value": iid})
        script = f"sc_prkit_item_{tag.lower()}"
        sid = scripts.add({"script_name": script})
        groups.set(gid, "function1_value1", sid)
        # No resident script asset and no Map_Script package entry: the kit takes the menu's request for this script
        # id (ItemEvents.AfterRequest) before the field looks the script up by name. A port's own Map_Script package
        # (the game's 16 resident scripts plus this one, through Magicite) left FF V with no pad or keyboard input
        # on the Steam Deck, title screen included (2026-12-13), and FF V never found the script anyway.
        msg = self.mm.text("system_en")
        like_key = next(r["mes_id_name"] for r in content.rows.values() if r["type_id"] == "1" and r["type_value"] == str(like_item))
        icon = re.match(r"(<IC_[^>]*>)?", self.gd.messages("system").get(like_key, "")).group(1) or ""
        msg[name_key] = icon + name
        msg[desc_key] = description or name
        return cid

    # --- reporting -----------------------------------------------------------------------------
    def log(self, msg):
        print(msg)
        self.report.setdefault("log", []).append(msg)

    def skip(self, what):
        self.report["skipped"].append(what)

    def write_combat(self):
        """combat.json beside the port's data: the default the kit's CombatRules reads."""
        os.makedirs(self.out, exist_ok=True)
        with open(os.path.join(self.out, "combat.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump({"rules": self.combat_rules, **({"atb": self.snes_atb} if self.snes_atb else {}),
                       **(self.combat_settings or {})}, f)
            f.write("\n")
        self.report["combat_rules"] = self.combat_rules
        if self.snes_atb:
            self.report["atb"] = self.snes_atb
        if self.combat_settings:
            self.report["combat_settings"] = self.combat_settings
        self.log(f"combat rules: {self.combat_rules}" + (f", ATB: {self.snes_atb}" if self.snes_atb else "") +
                 (f", {json.dumps(self.combat_settings)}" if self.combat_settings else "") + " (combat.json)")

    def write_report(self):
        path = os.path.join(PR_ROOT, "build", "port_checks", f"{self.name}_{self.game}_port.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(self.report, f, indent=1, ensure_ascii=False)
        return path

    # --- conversions ---------------------------------------------------------------------------
    # --- battle_extra_data: the PR's per-weapon effects ----------------------------------------
    # Weapon spell procs (add_ability_weapon: the weapon casts a proc copy of a spell ability_per % of
    # the time), swapped acts, added statuses and each weapon's attack routine (weapon_prog_list) live
    # here, not in the weapon table. A game's porter reads its own weapon records and calls these (the proc
    # parts are prkit.weapon_procs, shared with the porters that don't run on SnesPort).
    def battle_extra(self):
        """The game's battle_extra_data, as a copy to change (written by write_battle_extra)."""
        if getattr(self, "_extra", None) is None:
            self._extra = WP.load(self.gd.root)
            self._extra_van = json.loads(json.dumps(self._extra))   # the game's own, for templates
            self._extra_n = {}
        return self._extra

    def _extra_note(self, what, n=1):
        self._extra_n[what] = self._extra_n.get(what, 0) + n

    def clear_weapon_specials(self, wid, cid):
        """A row the mod gave another weapon loses the PR weapon's own proc, swapped act and added status."""
        ex = self.battle_extra()
        for key, field, value in (("add_ability_weapon", "weapon_id", wid), ("change_ability_by_weapon", "content_id", cid),
                                  ("add_condition_weapon", "content_id", cid)):
            keep = [e for e in ex[key] if e.get(field) != value]
            if len(keep) != len(ex[key]):
                ex[key] = keep
                self._extra_note(f"{key} cleared")

    def proc_copy(self, spell_pid, fields, known):
        """The ability a weapon casts as a proc of PR spell spell_pid: a copy known already (vanilla's, or one
        made earlier: known {spell: copy} is updated), else a new copy of the spell's row with fields (the
        game's proc-copy columns: no MP, no price ...) and a content row named as the spell's (the battle shows it)."""
        if spell_pid in known:
            return known[spell_pid]
        new, _ = WP.new_copy(self.mm.table("ability"), self.mm.table("content"), spell_pid, fields,
                             name_from=self.idm.content(("ability", spell_pid)))
        known[spell_pid] = new
        self._extra_note("proc copies made")
        return new

    def sync_proc_copies(self, known, fields):
        """The game's own proc copies ({spell: copy}) carry the mod's changes to their spells (power, element,
        status ...), all but the copy's own columns (fields)."""
        n = len(WP.sync_copies(self.mm.table("ability"), self.gd.table("ability"), known, fields))
        if n:
            self._extra_note("proc copies synced", n)

    def set_weapon_proc(self, wid, ability, percent):
        ex = self.battle_extra()
        ex["add_ability_weapon"] = WP.set_proc(ex["add_ability_weapon"], wid, ability, percent)
        self._extra_note("procs")

    def set_weapon_prog(self, wid, prog):
        """A weapon's attack routine (weapon_prog_list: DAGGER, SP_BOW ...), its weak_category and data as a
        vanilla weapon with that routine has them."""
        ex = self.battle_extra()
        like = next((e for e in self._extra_van["weapon_prog_list"] if e["weapon_prog"] == prog), None)
        mine = next((e for e in ex["weapon_prog_list"] if e["weapon_id"] == wid), None)
        if like is None:
            return False
        if mine is None:       # a weapon the PR gives no routine of its own
            mine = {"weapon_id": wid}
            ex["weapon_prog_list"].append(mine)
            ex["weapon_prog_list"].sort(key=lambda e: e["weapon_id"])
        elif mine["weapon_prog"] == prog:
            return True
        mine.clear()
        mine.update(like, weapon_id=wid)
        self._extra_note("attack routines")
        return True

    def set_weapon_data(self, wid, **data):
        """The numbers of a weapon's routine that are the weapon's own (data_a: its hit rate ...)."""
        self.battle_extra()
        entry = next((e for e in self._extra["weapon_prog_list"] if e["weapon_id"] == wid), None)
        if entry is not None and any(entry.get(k) != v for k, v in data.items()):
            entry.update(data)
            self._extra_note("weapon numbers")

    def _set_entry(self, key, field, value, entry):
        """The one entry of a list of the battle data that is about `value` (its `field`): `entry`, or none."""
        ex = self.battle_extra()
        kept = [e for e in ex[key] if e.get(field) != value]
        new = kept + ([{field: value, **entry}] if entry is not None else [])
        if not WP.same(new, ex[key]):
            ex[key] = new
            self._extra_note(key)

    def set_weapon_command(self, cid, ability, percent):
        """A weapon (its content) whose blow gives way to an ability so many times in a hundred."""
        self._set_entry("change_ability_by_weapon", "content_id", cid, {"change_ability_id": ability, "ability_per": percent})

    def set_raised_elements(self, cid, attributes):
        """The elements whose attacks a piece of gear makes stronger."""
        self._set_entry("attribute_enhancement_weapon", "content_id", cid, {"attribute_ids": attributes} if attributes else None)

    def set_weapon_breaks(self, cid, breaks):
        """Whether a weapon is gone once it is used in battle (the game's own spelling of the list)."""
        self._set_entry("use_destory_item_by_weapon", "content_id", cid, {} if breaks else None)

    def set_group_member(self, table, group, column, member, belongs):
        """A member of one of the game's groups (rows of group_id and `column`), put in or taken out."""
        t = self.mm.table(table)
        there = [k for k, r in t.rows.items() if r["group_id"] == str(group) and r[column] == str(member)]
        if belongs and not there:
            t.add({"group_id": group, column: member})
        elif not belongs:
            for k in there:
                t.set(k, "group_id", 0)        # (a mod's rows can only change the game's, not take one away)

    def species_group(self, species):
        """The species_group id holding exactly these PR species (made when the game has none)."""
        species = sorted(set(species))
        t = self.mm.table("species_group")
        groups = {}
        for r in t.rows.values():
            groups.setdefault(int(r["group_id"]), set()).add(int(r["species_id"]))
        for gid, s in sorted(groups.items()):
            if sorted(s) == species:
                return gid
        gid = max(groups) + 1
        for s in species:
            t.add({"group_id": gid, "species_id": s})
        return gid

    def write_battle_extra(self):
        if getattr(self, "_extra", None) is None or not self._extra_n:
            return
        group, container = BATTLE_EXTRA
        self.mm.asset(group, container, self._extra)
        self.report["battle_extra"] = dict(self._extra_n)
        self.log("battle_extra_data: " + ", ".join(f"{k} {v}" for k, v in sorted(self._extra_n.items())))

    def fit(self, key, pairs):
        f = SM.fit(pairs)
        self.report["fits"][key] = f.describe()
        return f

    def conv(self, fit, value, pr_vanilla, snes_vanilla, default="identity", row_ratio=True):
        """A mod value in PR terms; a field with no learned conversion keeps the SNES value
        (default identity: the same unit) or is skipped (default None)."""
        if value == snes_vanilla:
            return pr_vanilla
        if fit.kind == "none":
            if default != "identity":
                return None
            # the PR rebalanced this row on its own: keep its ratio to the SNES value
            if row_ratio and isinstance(value, int) and snes_vanilla and pr_vanilla is not None:
                return int(round(value * pr_vanilla / snes_vanilla))
            return value
        if fit.kind == "table" and value not in fit.table:
            return value if default == "identity" else None
        return fit.convert(value)

    # --- table porter --------------------------------------------------------------------------
    def port_rows(self, label, table, van_recs, mod_recs, pr_id, specs, extra=()):
        """Generic: specs [(field, getter, pr column, default)] -> fits from vanilla pairs, then the
        mod's changed values onto the mapped PR rows. getter(record) -> value. extra: (template
        record, mod record, new PR row) for rows the port added, compared with their template.
        Returns rows touched."""
        t = self.mm.table(table)
        base = self.gd.table(table)
        fits = {}
        for fname, get, col, default in specs:
            pairs = []
            for v in van_recs:
                pid = pr_id(v)
                if pid in base.rows:
                    try:
                        pairs.append((get(v), int(base[pid][col])))
                    except (ValueError, TypeError, KeyError):
                        pass
            fits[fname] = self.fit(f"{table}.{col}<-{fname}", pairs)
        touched = set()
        work = [(v, m, pr_id(v)) for v, m in zip(van_recs, mod_recs)] + list(extra)
        for v, m, pid in work:
            if pid is None or pid not in t.rows:
                continue
            # a slot the mod gave another thing (a new name) doesn't inherit the PR's rebalance of it
            vn, mn = clean(getattr(v, "name", "") or ""), clean(getattr(m, "name", "") or "")
            same = not vn or not mn or SM.name_score(vn, mn) >= 0.75
            for fname, get, col, default in specs:
                try:
                    mv, vv = get(m), get(v)
                except (KeyError, TypeError, IndexError):
                    continue
                if mv == vv:
                    continue
                new = self.conv(fits[fname], mv, int((base.rows.get(pid) or t[pid])[col]), vv, default, row_ratio=same)
                if new is None:
                    self.skip(f"{label} {v.id}: {fname} {vv}->{mv} (no PR conversion for {col})")
                    continue
                t.set(pid, col, new)
                touched.add(pid)
        self.report["tables"][label] = len(touched)
        return touched

    def port_masks(self, label, table, van_recs, mod_recs, pr_id, specs, extra=()):
        """specs [(field, getter, pr column, group table)]: a SNES bit mask whose PR column holds the id of
        a group (attribute_group, condition_group: rows of group_id + a member). Each bit's members are
        learned from vanilla's (mask, group id) pairs; a changed mask takes the row's own PR group with the
        removed bits' members out and the added bits' in, an existing group when one holds exactly those,
        else a new one (SM.GroupTable.change). A bit no vanilla pair explains is skipped. A spec's fifth item, if any,
        is the members per bit where the game's own facts say them ({bit: {member}}), instead of learning. extra:
        (template record, mod record, new PR row) as port_rows'. Returns rows touched."""
        t, base = self.mm.table(table), self.gd.table(table)
        touched = set()
        work = [(v, m, pr_id(v)) for v, m in zip(van_recs, mod_recs)] + list(extra)
        for fname, get, col, gtable, *bits in specs:
            pairs = [(get(v), int(base[pr_id(v)][col])) for v in van_recs if pr_id(v) in base.rows]
            grp = SM.GroupTable(self.mm.table(gtable))
            grp = grp.know(bits[0], pairs) if bits else grp.learn(pairs)
            self.report["fits"][f"{table}.{col}<-{fname} bits"] = f"{len(grp.bits)} bits ({grp.agree:.0%} of vanilla)"
            for v, m, p in work:
                if p is None or p not in t.rows or get(m) == get(v):
                    continue
                g = grp.change(get(v), get(m), int((base.rows.get(p) or t[p])[col]))
                if g is None:
                    self.skip(f"{label} {v.id}: {fname} {get(v)}->{get(m)} (a bit with no PR {gtable} member)")
                else:
                    t.set(p, col, g)
                    touched.add(p)
        return touched

    def carry_to_copies(self, table, mapped, same, but=()):
        """The PR's own copies of a row carry the mod's changes to it. A copy: a row no SNES record maps to (mapped:
        those one does) that reads like a mapped one in vanilla in every `same` column; the remaster keeps such rows
        for a monster's later stages. Each column the mod changed on the original, and where the copy read like it,
        is changed on the copy too (never one of `but`). Of several originals, the one most like the copy. Returns
        {copy: original}."""
        t, base = self.mm.table(table), self.gd.table(table)
        mapped, out = sorted(p for p in mapped if p in base.rows), {}
        kin = {}
        for p in mapped:
            kin.setdefault(tuple(base[p][c] for c in same), []).append(p)
        for c in sorted(set(base.rows) - set(mapped)):
            of = kin.get(tuple(base[c][k] for k in same))
            if not of:
                continue
            o = min(of, key=lambda p: (sum(base[p][k] != base[c][k] for k in base[c]), p))
            for k, v in t[o].items():
                if k != "id" and k not in but and v != base[o][k] and base[o][k] == base[c][k]:
                    t.set(c, k, v)
                    out[c] = o
        return out

    def resell(self, kind, touched):
        """A row whose buy price changed gets the sell price vanilla's buy/sell pairs give."""
        t, base = self.mm.table(kind), self.gd.table(kind)
        sell = self.fit(f"{kind}.sell<-buy", [(int(r["buy"]), int(r["sell"])) for r in base if int(r["buy"])])
        for pid in touched:
            if t[pid]["buy"] != (base.rows.get(pid) or {}).get("buy") and sell.kind != "none":
                t.set(pid, "sell", sell.convert(int(t[pid]["buy"])))

    # --- shops ---------------------------------------------------------------------------------
    def product_groups(self):
        groups = {}
        for r in self.gd.table("product"):
            groups.setdefault(int(r["group_id"]), []).append(int(r["id"]))
        return groups

    def write_shop(self, gid, contents, groups=None, *, reset_price_adjustments=False):
        """A PR product group sells exactly `contents` (content ids, in order): its rows are reused,
        rows added past them, and rows left over taken out of every shop."""
        t = self.mm.table("product")
        rows = sorted((groups or self.product_groups())[gid])
        for j, c in enumerate(contents):
            if j < len(rows):
                t.set(rows[j], "content_id", c)
                if reset_price_adjustments:
                    t.set(rows[j], "coefficient", 0)
            else:
                t.add({"content_id": c, "group_id": gid, "coefficient": 0, "purchase_limit": 0})
        for rid in rows[len(contents):]:
            t.set(rid, "group_id", 0)


    def port_shop_lists(self, changed, what="", *, reset_price_adjustments=False):
        """changed: [(shop index, fn() -> [content id or None per SNES id], SNES ids)] for the shops the mod changed:
        each onto its PR product group (the id map's shops)."""
        groups = self.product_groups()
        n = 0
        for k, contents, ids in changed:
            gid = self.idm.shops.get(k)
            if gid is None:
                self.skip(f"shop {k}: no PR product group")
                continue
            cs = contents()
            if None in cs:
                self.skip(f"shop {k}: {what}{[i for i, c in zip(ids, cs) if c is None]} have no PR row")
                cs = [c for c in cs if c]
            self.write_shop(gid, cs, groups, reset_price_adjustments=reset_price_adjustments)
            n += 1
        self.report["tables"]["product"] = n
        self.log(f"product: {n} shops")

    # --- spells ------------------------------------------------------------------------------------
    SPELL_FIELDS = ()      # (label, SNES spell prop, PR ability column, conversion) the game's spells port

    def port_spell_rows(self, counted=lambda s: True, more=""):
        """The changed spell fields (SPELL_FIELDS) onto the PR abilities the id map trusts (ability_of_spell); spells
        changed with no trusted ability (and counted) are listed as skipped."""
        van, mod = self.van.spells(), self.mod.spells()
        pairs = [(v, m) for v, m in zip(van, mod) if self.ability_of_spell(v.id) is not None]
        specs = [(label, (lambda s, k=k: s.props[k]), col, conv) for label, k, col, conv in self.SPELL_FIELDS]
        self.port_rows("ability", "ability", [p[0] for p in pairs], [p[1] for p in pairs],
                       lambda s: self.ability_of_spell(s.id), specs)
        weak = [v.id for v, m in zip(van, mod) if v.props != m.props and self.ability_of_spell(v.id) is None and counted(v)]
        if weak:
            self.skip(f"spells changed with no confident PR ability: {len(weak)} (SNES {weak[:12]}{more})")
        self.log(f"ability: {len(self.mm.table('ability').changed)} rows")

    # --- formations --------------------------------------------------------------------------------
    def port_parties(self, changed, add_missing=False):
        """changed: [(label, PR party id, [SNES monster ids])] for the battles whose monsters the mod changed: each
        PR monster_party row takes the mapped monsters in its own slots, new slots beside the last one the PR placed,
        leftover slots emptied. A party the PR lacks is skipped, or with add_missing copied from the nearest row
        (added_parties). Returns the parties written."""
        t = self.mm.table("monster_party")
        n = 0
        for label, pid, monsters in changed:
            if pid not in t.rows:
                if not add_missing:
                    self.skip(f"{label}: no PR party {pid}")
                    continue
                near = min(t.rows, key=lambda r: (abs(r - pid), r))
                t.add({}, copy_of=near, id=pid)
                self.added_parties.add(pid)
            row = t[pid]
            want = [self.idm.monster(x) for x in monsters]
            if None in want:
                self.skip(f"{label}: a monster has no PR row")
                continue
            slots = [k for k in range(1, 10) if int(row[f"monster{k}"])]
            free = [k for k in range(1, 10) if not int(row[f"monster{k}"])]
            used = slots + free[:max(0, len(want) - len(slots))]
            if len(want) > len(used):
                self.skip(f"{label}: {len(want)} monsters, the PR party has room for 9")
                want = want[:len(used)]
            for k, mid in zip(used, want):
                t.set(pid, f"monster{k}", mid)
                if k not in slots:      # a new slot: placed beside the last one the PR placed
                    last = slots[-1] if slots else 1
                    t.set(pid, f"monster{k}_x_position", int(row[f"monster{last}_x_position"]) + 20 * (k - last))
                    t.set(pid, f"monster{k}_y_position", int(row[f"monster{last}_y_position"]))
                    t.set(pid, f"monster{k}_group", row[f"monster{last}_group"])
            for k in used[len(want):]:
                t.set(pid, f"monster{k}", 0)
            n += 1
        self.report["tables"]["monster_party"] = n
        return n

    # --- monster AI ----------------------------------------------------------------------------------
    ai_package = None       # what a game's port_ai stage made for the kit's SNES AI host (PrKit/Ai/SnesAiPort.cs)

    def write_ai(self):
        """snes_ai.json beside the port's data (a WRITE_STAGES entry of a game with a port_ai stage)."""
        with open(os.path.join(self.out, "snes_ai.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(self.ai_package, f, separators=(",", ":"))

    # --- the pipeline ------------------------------------------------------------------------------
    STAGES = ()            # the game's stages before the Magicite folder is written (method names, in order)
    WRITE_STAGES = ()      # and after it (files beside the written folder)

    def stages(self, only=None, skip=()):
        """The stage names a run takes: all of them, only some, or all but some."""
        names = list(self.STAGES) + list(self.WRITE_STAGES)
        bad = [x for x in list(only or ()) + list(skip or ()) if x not in names]
        if bad:
            raise ValueError(f"no stage {', '.join(bad)} (the stages: {', '.join(names)})")
        return [x for x in names if (only is None or x in only) and x not in (skip or ())]

    def stage(self, name):
        getattr(self, name)()

    MISC = ("misc", "Assets/GameAssets/Serial/Data/Misc/serial_misc_assets.json")

    def misc(self):
        """The game's misc assets (serial_misc_assets: thrown weapons, summons that stay, order of the party ...), to read
        or change in place; run() writes the mod's copy when a stage changed it."""
        if not hasattr(self, "_misc"):
            with open(self.gd.asset_path(*self.MISC), encoding="utf-8") as f:
                self._misc_text = f.read()
            self._misc = json.loads(self._misc_text)
        return self._misc

    def _keep_misc(self):
        if hasattr(self, "_misc") and self._misc != json.loads(self._misc_text):
            self.mm.asset(*self.MISC, self._misc)

    def run(self, write=True, only=None, skip=()):
        keep = set(self.stages(only, skip))
        for x in self.STAGES:
            if x in keep:
                self.stage(x)
        self._keep_misc()
        if write:
            groups = self.mm.write()      # clears the folder first: the WRITE_STAGES go in after it
            self.log(f"wrote {self.out}: {groups}")
            for x in self.WRITE_STAGES:
                if x in keep:
                    self.stage(x)
            self.write_combat()
            self.write_report()
        return self.report

    # --- the CLI -----------------------------------------------------------------------------------
    vanilla_rom_path = None          # fn() -> the game's vanilla ROM (a staticmethod)
    NO_FONT_HELP = "decode names with the vanilla table only"
    COMBAT_HELP = "default snes: its SNES AI and engine routines"

    @classmethod
    def cli_args(cls, ap):
        """The game's own options."""

    @classmethod
    def cli_kwargs(cls, a):
        """The game's own Port arguments from its options."""
        return {}

    @classmethod
    def main(cls, argv=None, doc=None):
        import snes_patch as SP
        ap = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
        ap.add_argument("rom", help="the mod: a patched ROM, or an .ips/.bps patch for the vanilla ROM")
        ap.add_argument("--name", required=True)
        ap.add_argument("--out")
        ap.add_argument("--vanilla")
        ap.add_argument("--base", help="the image a patch applies to when it isn't vanilla (a ROM, or a patch on vanilla: "
                                       "a randomizer's base for its seed's patch)")
        ap.add_argument("--define", action="append", default=[], metavar="NAME=VALUE",
                        help="an asm patch's !flag (repeat)")
        ap.add_argument("--no-font", action="store_true", help=cls.NO_FONT_HELP)
        ap.add_argument("--combat", choices=("snes", "pr"), default=None,
                        help=f"the port's default battle rules (combat.json; {cls.COMBAT_HELP})")
        cls.cli_args(ap)
        ap.add_argument("--only", nargs="+", metavar="STAGE", help="run only these stages")
        ap.add_argument("--skip", nargs="+", metavar="STAGE", default=(), help="run every stage but these")
        a = ap.parse_args(argv)
        with open(a.vanilla or cls.vanilla_rom_path(), "rb") as f:
            van = SP.unheader(f.read())
        mod = SP.load(a.rom, van, base=a.base, defines=SP.defines(a.define))
        p = cls(mod, a.name, van, out=a.out, combat=a.combat, **cls.cli_kwargs(a))
        rep = p.run(only=a.only, skip=a.skip)
        print(f"skipped {len(rep['skipped'])} (see build/port_checks/{a.name}_{p.game}_port.json)")
        return 1 if rep.get("not_ported") else 0
