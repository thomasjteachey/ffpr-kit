"""Any port: what its files name that doesn't exist. The port's files are read over the game's own, so a name is
missing only when neither has it.

  script    a script (sc_*.json) the port wrote: a jump, call or branch past the script's end; a script it hands
            over to (ChangeScript, the script after a map change, a fight or a timer) that no file holds; a line
            (Msg) whose key has no text in any message file; a fight whose party has no row in monster_party.csv; a
            payment (RemoveGil, SetGilTag) whose product group no row of product.csv is in (it takes a group, not an
            amount of gil: the game throws and never gives the player the field back); an item no content row has; a
            question of the port's own whose cursor doesn't start on the first choice
  object    an object of a room file the port wrote: a script id with no row in script.csv, a line key with no text
  glide     a script that glides one of its room's people (Lerp) in an animation their sprite lacks and the script
            doesn't bring: the engine throws, that walk never ends, and what the scene asks of them next is lost
  gear      a character who starts with something a slot doesn't take (a relic as a hat): the game leaves the
            character without that slot, and its own lookups throw in the first fight
  battles   a room with monsters where no step brings a battle nearer
  learns    a character who learns an ability by level and has no command that lists it: it can't be used
  dialog    an event-VM port: a line the mod's reachable events or its people show that the package gives no text, or
            gives a PR line that has none
  wording   a text the port ships that is the base translation's wording (snes_wording.py's index of it), which no
            port ships: the package's lines and the port's own message lines
  audio     an event-VM port: a song or a sound the mod's reachable events play that the package has no PR id for, a
            command to the SNES sound driver the port has nothing for, an owned map whose own song has no PR id

Each is something a player meets as a hang, a blank window, a scene that stops or a silence.
"""
import json
import os

from .model import MESSAGE, finding

AUDIT = "lint"
JUMPS = {"Jump": 0, "Call": 0, "Branch": 2}
AFTER = ("ChangeScript", "ChangeScriptAtOnTrigger", "ChangeMap", "Encount", "EncountBoss", "SetTimer")
LINES = ("Msg", "MsgFunfare")
FIGHTS = ("Encount", "EncountBoss")
PAYMENTS, ITEMS = ("RemoveGil", "SetGilTag"), ("GetItem", "RemoveItem")      # their first number: a product group, a content


def _files(root, want):
    for d, _dirs, files in os.walk(root):
        for f in files:
            if want(f):
                yield os.path.join(d, f)


def _texts(port):
    """Every message key of the game's and the port's message files (any language file: a key is a key)."""
    keys = set(port.extra_keys)
    for root in [port.van] + port.roots:
        d = os.path.join(root, *MESSAGE)
        for path in _files(d, lambda f: f.endswith(".txt")) if os.path.isdir(d) else ():
            with open(path, encoding="utf-8-sig", errors="replace") as f:
                keys.update(line.partition("\t")[0] for line in f if "\t" in line)
    return keys


def _script_names(port):
    names = set()
    for root in [port.van] + port.roots:
        names.update(os.path.basename(p)[:-5] for p in _files(root, lambda f: f.startswith("sc_") and f.endswith(".json")))
    return names


def _vanilla_names(port, path):
    """{(command, first text operand)}, and {(command, row)} of its fights, payments and items, of the game's own copy of a script the port
    wrote, if it has one."""
    van = os.path.join(port.van, *port.rel(path).split("/"))
    if not os.path.exists(van):
        return set()
    try:
        with open(van, encoding="utf-8") as f:
            ms = json.load(f).get("Mnemonics") or []
    except (OSError, ValueError):
        return set()
    return {(m.get("mnemonic"), next((s for s in (m.get("operands") or {}).get("sValues") or [] if s), None)) for m in ms} | \
        {(m["mnemonic"], v) for m in ms if m.get("mnemonic") in FIGHTS + PAYMENTS + ITEMS for v in (m["operands"].get("iValues") or [])[:1]}


def _rows_named(port):
    """{command: (the numbers its first operand may be, what the number is)}, the tables the port and the game have."""
    groups, contents = {_int(r.get("group_id")) for r in port.table("product").values()}, set(port.table("content"))
    return {**{op: (groups, "a product group") for op in PAYMENTS if groups}, **{op: (contents, "a content") for op in ITEMS if contents}}


def _int(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def _vanilla_objects(port, path):
    """{(entity id, script id, line key)} of the game's own copy of a room file the port wrote."""
    van = os.path.join(port.van, *port.rel(path).split("/"))
    out = set()
    try:
        with open(van, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return out
    for layer in doc.get("layers", []) if isinstance(doc, dict) else []:
        for o in layer.get("objects", []):
            p = {x["name"]: x["value"] for x in o.get("properties", [])}
            out.add((p.get("entity_id", o.get("id")), p.get("script_id") or 0, p.get("message_key")))
    return out


def run(port):
    out = []
    texts = _texts(port)
    names = _script_names(port)
    parties = port.table("monster_party")
    rows = _rows_named(port)
    rel = port.rel
    short = lambda p: "/".join(rel(p).split("/")[-2:])                    # noqa: E731
    for path in port.walk(lambda f: f.startswith("sc_") and f.endswith(".json")):
        try:
            with open(path, encoding="utf-8") as f:
                ms = json.load(f).get("Mnemonics") or []
        except (OSError, ValueError) as x:
            out.append(finding(AUDIT, "script", f"{short(path)}:unreadable", "high", f"{rel(path)}: not readable: {x}"))
            continue
        theirs = _vanilla_names(port, path)
        for i, m in enumerate(ms):
            op = m.get("mnemonic") or ""
            o = m.get("operands") or {}
            ints, strs = o.get("iValues") or [], [s for s in (o.get("sValues") or []) if s]
            if op in FIGHTS and ints and parties and ints[0] not in parties and (op, ints[0]) not in theirs:
                out.append(finding(AUDIT, "script", f"{short(path)}:{i}:party", "high",
                                   f"{rel(path)} command {i} ({op}): no party {ints[0]} in monster_party.csv"))
            if op in rows and ints and ints[0] not in rows[op][0] and (op, ints[0]) not in theirs:
                out.append(finding(AUDIT, "script", f"{short(path)}:{i}:row", "high",
                                   f"{rel(path)} command {i} ({op}): {ints[0]} is not {rows[op][1]}"))
            if strs and (op, strs[0]) in theirs:
                continue                    # the game's own script names it too: the game's business
            if op in JUMPS and len(ints) > JUMPS[op] and not 0 <= ints[JUMPS[op]] < len(ms):
                out.append(finding(AUDIT, "script", f"{short(path)}:{i}:jump", "high",
                                   f"{rel(path)} command {i} ({op}): goes to command {ints[JUMPS[op]]} of {len(ms)}"))
            if op in AFTER and strs and strs[0].startswith("sc_") and strs[0] not in names:
                out.append(finding(AUDIT, "script", f"{short(path)}:{i}:script", "high",
                                   f"{rel(path)} command {i} ({op}): no script {strs[0]}"))
            if op == "Select" and any(ints[2:3]) and (strs or (op, None) not in theirs):       # (without a name: its line's own answers)
                out.append(finding(AUDIT, "script", f"{short(path)}:{i}:cursor", "medium",
                                   f"{rel(path)} command {i} (Select): a question the game doesn't have starts on choice {ints[2] + 1}; the SNES's all start on the first"))
            if op in LINES and strs and strs[0] not in texts:
                out.append(finding(AUDIT, "script", f"{short(path)}:{i}:line", "medium",
                                   f"{rel(path)} command {i} ({op}): the line {strs[0]} has no text"))
    script_ids = port.script_names()
    for path in port.walk(lambda f: (f == "entity_default.json" or f.startswith("ev_")) and f.endswith(".json")):
        try:
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            continue
        theirs = _vanilla_objects(port, path)
        for layer in doc.get("layers", []) if isinstance(doc, dict) else []:
            for o in layer.get("objects", []):
                p = {x["name"]: x["value"] for x in o.get("properties", [])}
                eid = p.get("entity_id", o.get("id"))
                sid = p.get("script_id") or 0
                if (eid, sid, p.get("message_key")) in theirs:
                    continue                # as the game has it
                if isinstance(sid, int) and sid > 0 and script_ids and sid not in script_ids:
                    out.append(finding(AUDIT, "object", f"{short(path)}:e{eid}:script", "high",
                                       f"{rel(path)} object {eid} ({o.get('name', '')}): no script id {sid} in script.csv"))
                key = p.get("message_key")
                if key and isinstance(key, str) and key not in texts:
                    out.append(finding(AUDIT, "object", f"{short(path)}:e{eid}:line", "medium",
                                       f"{rel(path)} object {eid} ({o.get('name', '')}): the line {key} has no text"))
    out += glides(port)
    out += gear(port)
    out += learns(port)
    out += battles(port)
    if port.pkg:
        out += commands(port)
        out += dialog(port, texts)
        out += wording(port)
        out += audio(port)
    return out


def _json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def glides(port):
    """Glides in an animation the sprite lacks (a mod's own sprite, whose animations no file of the game's lists, and a
    person of no file of the room are passed over)."""
    sprites = {i: row.get("asset_name") for i, row in port.table("mapobject").items()}
    have, rooms, out = {}, {}, []

    def animations(asset):
        name = sprites.get(asset)
        if asset not in have:
            info = next(iter(_files(os.path.join(port.van, name), lambda f: f == "anim_info.json")), None) if name else None
            have[asset] = {a["name"] for a in _json(info).get("animation", [])} if info else set()
        return have[asset]

    def people(room):                       # {entity id: sprites} over the room's files, the port's and the game's
        if room not in rooms:
            rooms[room] = who = {}
            files = {f for root in [port.van] + port.roots if os.path.isdir(d := os.path.join(root, *room.split("/")))
                     for f in os.listdir(d) if f == "entity_default.json" or f.startswith("ev_") and f.endswith(".json")}
            for f in files:
                doc = _json(port.path(*room.split("/"), f))
                for layer in doc.get("layers", []) if isinstance(doc, dict) else []:
                    for o in layer.get("objects", []):
                        p = {x["name"]: x["value"] for x in o.get("properties", [])}
                        if p.get("entity_id") and p.get("asset_id"):
                            who.setdefault(p["entity_id"], set()).add(p["asset_id"])
        return rooms[room]
    for path in port.walk(lambda f: f.startswith("sc_") and f.endswith(".json")):
        sc = _json(path)
        ms = sc.get("Mnemonics") or []
        if not any(m.get("mnemonic") == "Lerp" for m in ms):
            continue
        rel = port.rel(path)
        theirs, own = _vanilla_names(port, path), {a.get("name") for a in sc.get("Animations") or []}
        for m in ms:
            ints = m["operands"].get("iValues") or []
            if m.get("mnemonic") != "SetPuppet" or len(ints) < 3:
                continue
            looks = [a for a in map(animations, people(rel.rsplit("/", 1)[0]).get(ints[1], ())) if a]
            for i in range(ints[2], len(ms)):
                name = next((s for s in ms[i]["operands"].get("sValues") or [] if s), None)
                if ms[i]["mnemonic"] in ("Exit", "Return"):
                    break
                if ms[i]["mnemonic"] == "Lerp" and name and looks and name not in own and ("Lerp", name) not in theirs \
                        and not any(name in a for a in looks):
                    out.append(finding(AUDIT, "glide", f"{'/'.join(rel.split('/')[-2:])}:{i}", "high",
                                       f"{rel} command {i}: entity {ints[1]} glides as {name}, which its sprite lacks"))
    return out


def gear(port):
    """A slot takes the kinds (weapon or armor row, its parts_group_id) the game's own characters start with there;
    the two hands take the same."""
    contents, theirs = port.table("content"), port.table("content", game=True)
    rows = {"2": port.table("weapon"), "3": port.table("armor")}
    game = {"2": port.table("weapon", game=True), "3": port.table("armor", game=True)}

    def kind(cid, content, tables):
        c = content.get(int(cid or 0))
        row = c and tables.get(c["type_id"], {}).get(int(c["type_value"]))
        return (c["type_id"], row.get("parts_group_id")) if row else None
    chars, slots = port.table("character_status", game=True), range(1, 7)
    if not chars or "content_id1" not in next(iter(chars.values())):
        return []
    takes = {k: {kind(r[f"content_id{k}"], theirs, game) for r in chars.values()} for k in slots}
    takes[1] = takes[2] = takes[1] | takes[2]
    out = []
    for cid, r in port.table("character_status").items():
        for k in slots:
            item = r[f"content_id{k}"]
            if kind(item, contents, rows) not in takes[k]:
                out.append(finding(AUDIT, "gear", f"{cid}:{k}", "high",
                                   f"character_status {cid} starts with content {item} in slot {k}, which doesn't take it"))
    return out


def learns(port):
    """A character who learns an ability by level has a command that lists it (FF VI adds the Magic command only when an
    esper is put on, so a mod's natural caster needs it in the starting list). Only what the port's own rows teach: a
    port that hands a command to someone else leaves its old owner's lessons. Lessons go by job, and the moogles who
    fight for Narshe have Mog's: a lesson somebody of the job can use is that one's."""
    learning, contents, abilities = port.table("learning"), port.table("content"), port.table("ability")
    theirs = port.table("learning", game=True)
    chars, cmds = port.table("character_status"), port.table("command")
    if not chars or "command_id1" not in next(iter(chars.values())):
        return []
    group = {i: r.get("ability_group_id", "0") for i, r in cmds.items()}
    listed = set(group.values()) - {"0", None}
    out, by_job = [], {}
    for r in chars.values():
        by_job.setdefault(r["job_id"], set()).update(
            group.get(int(r[f"command_id{k}"] or 0)) for k in range(1, 7) if f"command_id{k}" in r)
    for cid, r in chars.items():
        has, lacks = by_job[r["job_id"]], {}
        for i, row in learning.items():
            if row["type_id"] != "1" or row["job_id"] != r["job_id"] or theirs.get(i) == row:
                continue
            c = contents.get(int(row["content_id"]))
            a = c and c["type_id"] == "4" and abilities.get(int(c["type_value"]))
            if a and a.get("ability_group_id") in listed - has:
                lacks.setdefault(a["ability_group_id"], []).append(int(c["type_value"]))
        for g, ids in sorted(lacks.items()):
            out.append(finding(AUDIT, "learns", f"{cid}:{g}", "high",
                               f"character_status {cid} learns abilities {ids[:6]} by level and has no command that lists them"))
    return out


def battles(port):
    """A room with monsters whose steps don't count down (map.csv subtract_steps 0) never has a battle."""
    return [finding(AUDIT, "battles", str(i), "high",
                    f"map {i} ({r['map_name']}) has monster set {r['monster_set_id']} and no battle ever comes (subtract_steps 0)")
            for i, r in sorted(port.table("map").items())
            if int(r.get("monster_set_id") or 0) > 0 and int(r.get("subtract_steps") or 1) <= 0]


def commands(port):
    """The commands of the events a player can start that the port can't run (no primitive, no PR command) and whose
    dialect row doesn't say why ("limit")."""
    from .events import Events, NO_ARRIVAL
    ev, seen = Events(port), {}
    for e in sorted(ev.reachable()):
        own = {c.pos: c for c in ev.cmds(e)}
        for name, pos in ev.effects(e).unsupported:
            if pos in own and name != NO_ARRIVAL:       # (a warp with no arrival: the SNES comparison plays it)
                seen.setdefault((own[pos].op, name), []).append(e)
    return [finding(AUDIT, "command", f"{op:02X}", "high",
                    f"event command {op:02X} ({name}) does nothing in the port, in events {', '.join(map(str, es[:8]))}")
            for (op, name), es in sorted(seen.items())]


def _npc_lines(ev, entry):
    """Which of its own lines a person says: the numbers its events' NPC-line commands name."""
    return sorted({ev.arg(c, "dlg") for e in ev.entry_events(entry) for x in ev.calls(e) for c in ev.cmds(x)
                   if (ev.ops.get(c.op) or {}).get("name", "").startswith("npc_line")} - {None})


def dialog(port, texts=()):
    """An event-VM port: the lines the mod's reachable events and the people of its maps show that the package has no
    text for (texts: the PR lines there are)."""
    from .events import Events
    ev = Events(port)
    table = port.pkg.get("dialog") or {}
    shown = {}
    for e in sorted(ev.reachable()):
        for c in ev.cmds(e):
            row = ev.ops.get(c.op) or {}
            if row.get("prim") in ("message", "choice") and not row.get("name", "").startswith("npc"):
                d = ev.arg(c, "dlg")
                if d is not None and not ev.goes_by_map(c, "dlg"):      # (those: compare.py, which knows the map)
                    shown.setdefault(d & ev.mask, f"event {e}")
    for entry, row in sorted(ev.entries.items()):
        said = row.get("npc_list")
        for n in _npc_lines(ev, entry) if said else ():
            if n < len(said):
                shown.setdefault(said[n] & ev.mask, f"entry {entry}'s line {n}")
    out = []
    for d, where in sorted(shown.items()):
        row = table.get(str(d))
        keys = row.get("keys") or [row["key"]] if row and row.get("key") else []
        gone = [k for k in keys if texts and k not in texts]
        if row and (row.get("text") or keys) and not gone:
            continue
        why = f"is told by the PR line {gone[0]}, which has no text: the window is blank" if gone else \
            f"has no text in the port: the game shows \"(SNES dialogue {d})\" (the VM's placeholder)"
        out.append(finding(AUDIT, "dialog", f"line:{d}", "medium", f"the mod's line {d} ({where}) {why}", line=d,
                           where=where))
    return out


def audio(port):
    """An event-VM port: what the mod's reachable events and owned maps play that the port has nothing for (the event
    host skips it: the song before plays on, the sound isn't heard)."""
    from .events import Events
    ev, pkg = Events(port), port.pkg
    ids = {"song": pkg.get("songs") or {}, "sound": pkg.get("sounds") or {}}
    missing = {}
    for e in sorted(ev.reachable()):
        for c in ev.cmds(e):
            row = ev.ops.get(c.op) or {}
            prim = row.get("prim")
            if prim in ids:
                i = ev.arg(c, prim)
                if i is not None and row["name"] == "song":
                    i &= 0x7F               # (as the event host reads it: bit 7 is how it starts)
                # song 0 is silence where the package names none
                if i is not None and str(i) not in ids[prim] and (prim, i) != ("song", 0):
                    missing.setdefault((prim, f"{i:02X}"), f"event {e}")
            elif prim == "sound_driver" and str(c.pos) not in pkg.get("pr_ops", {}):
                missing.setdefault(("driver", c.args.hex().upper()), f"event {e}")
    for m in sorted(port.owned):
        song = (pkg["maps"].get(str(m)) or {}).get("song")
        if song and str(song) not in ids["song"]:
            missing.setdefault(("song", f"{song:02X}"), f"SNES map {m}'s own")
    said = {"song": "the SNES song", "sound": "the SNES sound", "driver": "the sound driver's command"}
    return [finding(AUDIT, "audio", f"{kind}:{i}", "medium", f"{said[kind]} {i} ({where}) has nothing in the port: the "
                    f"game leaves it out", **{kind: i, "where": where}) for (kind, i), where in sorted(missing.items())]


def _own_lines(port):
    """{key: text} of the port's message lines that aren't the game's, and the game's own lines"""
    def read(root):
        out = {}
        d = os.path.join(root, *MESSAGE)
        for path in _files(d, lambda f: f == "story_mes_en.txt") if os.path.isdir(d) else ():
            with open(path, encoding="utf-8-sig", errors="replace") as f:
                out.update((k, v) for k, t, v in (line.rstrip("\n").partition("\t") for line in f) if t)
        return out
    game, out = read(port.van), {}
    for root in port.roots:
        out.update((k, v) for k, v in read(root).items() if game.get(k) != v)
    return out, set(game.values())


def wording(port, index=None):
    """The texts the port ships in the base translation's words (index: snes_wording's, default the game's own)."""
    import snes_wording as W
    if index is None:
        path = W.path(port.pkg.get("game"))
        if not os.path.exists(path):
            return []               # a game whose mods build on no fan translation (or none indexed yet)
        index = W.load(path)
    texts, theirs = _own_lines(port)
    texts.update((f"line:{i}", r["text"]) for i, r in (port.pkg.get("dialog") or {}).items() if r.get("text"))
    texts = {k: t for k, t in texts.items() if t not in theirs}         # the PR's own English, on another key
    return [finding(AUDIT, "wording", k, "high", f"{k} is the base translation's wording, not the PR's or the mod's own "
                    f"({s:.0%} of its word runs): {texts[k][:80]!r}") for k, s in W.copied(texts, index)]
