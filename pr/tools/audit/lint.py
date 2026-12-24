"""Any port: what its files name that doesn't exist. The port's files are read over the game's own, so a name is
missing only when neither has it.

  script    a script (sc_*.json) the port wrote: a jump, call or branch past the script's end; a script it hands
            over to (ChangeScript, the script after a map change, a fight or a timer) that no file holds; a line
            (Msg) whose key has no text in any message file; a fight whose party has no row in monster_party.csv
  object    an object of a room file the port wrote: a script id with no row in script.csv, a line key with no text
  dialog    an event-VM port: a line the mod's reachable events show that the package gives no text

Each is something a player meets as a hang, a blank window or a scene that stops.
"""
import json
import os

from .model import MESSAGE, finding

AUDIT = "lint"
JUMPS = {"Jump": 0, "Call": 0, "Branch": 2}
AFTER = ("ChangeScript", "ChangeScriptAtOnTrigger", "ChangeMap", "Encount", "EncountBoss", "SetTimer")
LINES = ("Msg", "MsgFunfare")
FIGHTS = ("Encount", "EncountBoss")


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
    """{(command, first text operand)}, and {(command, party)} of its fights, of the game's own copy of a script the port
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
        {(m["mnemonic"], v) for m in ms if m.get("mnemonic") in FIGHTS for v in (m["operands"].get("iValues") or [])[:1]}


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
            if strs and (op, strs[0]) in theirs:
                continue                    # the game's own script names it too: the game's business
            if op in JUMPS and len(ints) > JUMPS[op] and not 0 <= ints[JUMPS[op]] < len(ms):
                out.append(finding(AUDIT, "script", f"{short(path)}:{i}:jump", "high",
                                   f"{rel(path)} command {i} ({op}): goes to command {ints[JUMPS[op]]} of {len(ms)}"))
            if op in AFTER and strs and strs[0].startswith("sc_") and strs[0] not in names:
                out.append(finding(AUDIT, "script", f"{short(path)}:{i}:script", "high",
                                   f"{rel(path)} command {i} ({op}): no script {strs[0]}"))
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
    if port.pkg:
        out += dialog(port)
    return out


def dialog(port):
    """An event-VM port: the lines the mod's reachable events show that the package has no text for."""
    from .events import Events
    ev = Events(port)
    table = port.pkg.get("dialog") or {}
    missing = {}
    for e in sorted(ev.reachable()):
        for c in ev.cmds(e):
            row = ev.ops.get(c.op) or {}
            if row.get("prim") in ("message", "choice") and not row.get("name", "").startswith("npc"):
                d = ev.arg(c, "dlg")
                if d is not None and str(d & ev.mask) not in table:
                    missing.setdefault(d & ev.mask, e)
    return [finding(AUDIT, "dialog", f"line:{d}", "medium",
                    f"the mod's line {d} (event {e}) has no text in the port: the window is blank or skipped", line=d, event=e)
            for d, e in sorted(missing.items())]
