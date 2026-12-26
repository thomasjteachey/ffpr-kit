"""The fight runner: every battle a port's events and chests start, fought in the game to its own end, and judged.

The walker (walker.py) plays an event for what it leaves and ends its battles itself, so a battle that never ends, a
form that stays invisible or a reward that comes twice goes past it. This one plays the same cases from the same
triggers and leaves the battle alone: a strong party fights by auto battle, the monsters keep their own HP, and the
game's own judgment ends it. The harness's `fights` (plugin/PrKit/HarnessFights.cs) writes each battle down.

  cases(seed, jobs)          the event battles: one case per event and battle group that plays differently (the triggers
                             that do the same are named in "same"), a group's rarer formation as a case of its own, the
                             monster-in-a-box chests, and the formations nothing of those reaches ("party", put straight
                             into a battle)
  batch(...)                 the walker's batch with the battle left alone, a sheet of pictures (one per line-up) and a
                             step of the party's afterwards
  read_log(path)             {case id: {"walk": record lines, "fights": [...], "step": text, "errors": [...]}}
  judge(seed, case, seen, records, reads)   ([fault], [note])
  run(profile, workshop, machine, ...)      the lot, port by port: a later port plays only the line-ups no earlier one had
  table(rows)                the results as Markdown

What a game's port adds (its party, which events end the game) comes from the mod's own script, beside its
audit's."""
import collections
import json
import os
import re
import shutil
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from audit import compare, walker                                        # noqa: E402
from audit.events import Events                                          # noqa: E402
from audit.model import finding                                          # noqa: E402

SECONDS = 240       # real seconds the walker gives a case's event, its battle included
GONE = 3.0          # game seconds a living monster may go undrawn or off the picture (a form changing, a move's own fade)
TURNS = 6           # batches a port's fights get: one the game doesn't come back from takes the rest of its launch with it
SLOTS = range(1, 10)
LINE = re.compile(r"\[fight\] (case \S+|step .*|\{.*\})\s*$")
ERROR = re.compile(r"\[Error|Exception")
CHEST = 6           # an object's action_id: a chest


# --- the port's battles ----------------------------------------------------------------------------------------------

def line_up(seed, party):
    """The monsters of a battle party (monster_party id) as the port has it, in place order."""
    row = seed.table("monster_party").get(int(party)) or {}
    return [int(row[f"monster{k}"]) for k in SLOTS if int(row.get(f"monster{k}") or 0)]


def script_of(seed, party):
    """The battle script of a party, or ""."""
    row = seed.table("monster_party").get(int(party)) or {}
    return (seed.table("script").get(int(row.get("script_name") or 0)) or {}).get("script_name", "")


def name_of(seed, monster):
    row = seed.table("monster").get(int(monster)) or {}
    return seed.text("system_en").get(row.get("mes_id_name", ""), "") or f"monster {monster}"


def names(seed, ids):
    n = collections.Counter(name_of(seed, i) for i in ids)
    return ", ".join(k + (f" x{v}" if v > 1 else "") for k, v in n.items())


def signature(seed, party):
    """What makes two ports' parties the same fight: the party, its monsters and their pictures, its script."""
    looks = seed.table("monster")
    return (int(party), tuple((m, (looks.get(m) or {}).get("monster_asset_id")) for m in line_up(seed, party)),
            script_of(seed, party))


def boxes(seed):
    """[{room, map, entity, parties, content, script}] of the monster-in-a-box chests."""
    scripts, out = seed.script_names(), []
    for room, mid in sorted(seed.room_ids().items()):
        seen = set()
        for o in seed.room_objects(room) if seed.room_files(room) else ():
            p = o["props"]
            name = scripts.get(p.get("script_id") or 0)
            if p.get("action_id") != CHEST or "content_id" not in p or not name or p.get("entity_id") in seen:
                continue
            doc = seed.json_file(*seed.room_rel(room), name + ".json")
            enc = next((m for m in (doc or {}).get("Mnemonics", []) if m.get("mnemonic") == "Encount"), None)
            if not enc:
                continue
            seen.add(p.get("entity_id"))
            out.append({"room": room, "map": mid, "entity": p.get("entity_id"), "script": name, "cell": (o["x"], o["y"]),
                        "parties": [int(v) for v in enc["operands"]["iValues"][:2] if int(v or 0) > 0],
                        "content": int(p["content_id"] or 0), "count": int(p.get("content_num") or 1)})
    return out


def battle_events(seed, ev):
    """{event: [battle group]} of the events a trigger, an item or the New Game starts that fight."""
    out = {}
    start = (seed.pkg.get("start") or {}).get("event")
    for e in {x for entry in ev.roots() for x in ev.entry_events(entry)} | ({start} if start else set()):
        packs = list(dict.fromkeys(ev.effects(e).battles))
        if packs:
            out[e] = packs
    return out


def cases(seed, jobs=None, every=False, known=()):
    """([case], [event no trigger starts]). every: each event, also those that do what another one does. known: the
    line-ups (signature) other ports' runs fought already: only what isn't among them."""
    ev = Events(seed)
    jobs = compare.jobs(seed) if jobs is None else jobs
    packs = seed.pkg["packs"]
    fights = battle_events(seed, ev)
    asked = [finding("snes", "asked", f"event:{e}", "high", "a battle", event=e) for e in sorted(fights)]
    out, first = [], {}
    played = walker.cases(seed, asked, {}, jobs)
    for c in played:
        e = c["events"][0]
        fx = ev.effects(e)
        rows = [packs.get(str(b)) for b in fights[e]]
        shape = (tuple(fights[e]), tuple(sorted(set(fx.rewards))), tuple(fx.warps), tuple(fx.party), tuple(fx.vehicles),
                 len(set(fx.bits)), len(fx.pr_ops))
        if shape in first and not every:
            first[shape]["same"].append(e)
            continue
        c = dict(c, key=f"event:{e}", kind="event", packs=fights[e], same=[], second=False,
                 parties=[r["party"] for r in rows if r])
        first[shape] = c
        out.append(c)
        if any(r and r.get("rare") and r["rare"]["party"] != r["party"] for r in rows):
            out.append(dict(c, key=f"event:{e}:second", second=True, same=[],
                            parties=[(r.get("rare") or r)["party"] for r in rows if r]))
    lost = sorted(set(fights) - {c["events"][0] for c in played})
    for b in boxes(seed):
        owner = next((m for m, r in seed.snes_maps_of().get(b["room"], []) if m in seed.owned), None)
        out.append({"key": f"box:{b['room']}:e{b['entity']}", "kind": "box", "room": b["room"], "map": b["map"],
                    "point": walker._point(seed, b["room"], b["cell"]), "snes_map": -1 if owner is None else owner,
                    "target": f"e{b['entity']}", "events": [], "near": list(b["cell"]), "same": [], "second": False,
                    "parties": b["parties"], "content": b["content"], "count": b["count"], "text": b["script"]})
    reached = {signature(seed, p) for c in out if c["kind"] == "event" for p in c["parties"]}
    reached |= {signature(seed, c["parties"][0]) for c in out if c["kind"] == "box"}
    for c in [c for c in out if c["kind"] == "box"]:
        for p in c["parties"][1:]:
            if signature(seed, p) not in reached:
                reached.add(signature(seed, p))
                out.append({"key": f"party:{p}", "kind": "party", "events": [], "same": [], "second": False, "parties": [p],
                            "room": c["room"], "text": f"the rarer formation of {c['key']}"})
    if known:
        out = [c for c in out if any(signature(seed, p) not in known for p in c["parties"])]
    for i, c in enumerate(out):
        c["id"] = f"c{i:04d}"
    return out, lost


# --- the batch -------------------------------------------------------------------------------------------------------

AFTER = ["film end", "fights step"]
WAYS = {"win": "Win", "flee": "Escape", "lose": "Lose"}      # how a case is to end
# after a lost battle: the game over, back at the title, and a New Game whose own first event runs
LOST = ["until title window 120 every 1 repeat press action", "sleep 3", *walker.START[2:8]]


def can_flee(seed, party):
    """Whether the party may run from this battle (monster_party not_escape: 0)."""
    return int((seed.table("monster_party").get(int(party)) or {}).get("not_escape") or 0) == 0


def batch(name, port_dir, dll, todo, bits, party, shots, per_launch=60, saves=None, seconds=SECONDS, last=(), turbo=4, way="win"):
    """The walker's batch for these cases with their battles left alone. party: the steps that make the party (they
    run before the base every case goes back to). shots: the folder for the pictures. last: the ids of the cases the
    game doesn't come back from (its ending): each the end of its launch, waited for only until the battle is over.
    way: "flee", the party runs from each battle; "lose", it does nothing and falls, one case to a launch (a game goes
    from there to the title), then a New Game."""
    if way == "lose":
        per_launch, last = 1, ()
    from_trigger = [c for c in todo if c["kind"] != "party"]
    doc = walker.batch(name, port_dir, dll, from_trigger, bits, per_launch=max(1, len(from_trigger)), saves=saves, seconds=seconds)
    start = doc["runs"][0]["requests"][0] if doc["runs"] else None
    if not start:
        raise SystemExit("fights: no case starts from a trigger")
    asks = {r["id"]: r for r in doc["runs"][0]["requests"][1:]}
    own = {"win": ["keepalive fit", "fights on auto"], "flee": ["keepalive fit", "fights on auto", "fights flee on"],
           "lose": ["keepalive off", "fights on"]}[way]
    start["steps"] = [*start["steps"][:-1], *party, "fast on", *own, start["steps"][-1]]

    def request(c):
        sheet = f"{shots}/{c['id']}.png".replace("\\", "/")
        film = f"film 12 40 {sheet} 480 each fight \\d+ form"
        head = [f"fights case {c['id']}", f"fights second {'on' if c['second'] else 'off'}", film]
        over = rf'until "case":"{c["id"]}".*"over":true {seconds} check fights every 1'
        # (longer than the walker's own limit for each of its phases: a walk still under way is in the next case's way)
        done = f"until walk (done|error) {c['id']} {3 * seconds + 60} check snesev walk status every 0.5"
        if c["kind"] == "party":
            steps = [*head, f"battle {c['parties'][0]}", over, "until scene field; map 60 every 0.5 repeat press action", *AFTER]
        elif way == "lose":
            steps = [*head, asks[c["id"]]["steps"][0] + " fight=own", over, "film end", *LOST]
        elif c["id"] in last:
            steps = [*head, asks[c["id"]]["steps"][0] + " fight=own", over, "film end"]
        else:
            steps = [*head, asks[c["id"]]["steps"][0] + " fight=own",
                     done, *AFTER]
        return {"id": c["id"], "from": f"{c['kind']}: {c['key']}", "steps": steps, "fail": walker.FAIL, "turbo": turbo,
                "pass": [r"\[fight\] \{.*\"case\":\"%s\".*\"over\":true" % c["id"]]}
    part, parts = [], []
    for c in todo:
        if c["id"] in last:
            continue
        part.append(c)
        if len(part) == per_launch:
            parts.append(part)
            part = []
    ends = [c for c in todo if c["id"] in last]
    if part or not parts:
        parts.append(part)
    for i, c in enumerate(ends):
        if i < len(parts):
            parts[-1 - i].append(c)
        else:
            parts.append([c])
    runs = []
    for k, part in enumerate(parts):
        runs.append({**doc["runs"][0], "name": f"{name}-{k + 1}", "minutes": int(10 + len(part) * 2.5),
                     "requests": [start, *(request(c) for c in part)]})
    return {**doc, "about": "generated by the fight runner (kit tools/audit/fights.py): edit the generator, not this file", "runs": runs}


def read_log(path):
    """{case id: {"walk", "fights", "step", "errors"}} from a run's log."""
    out = collections.defaultdict(lambda: {"walk": None, "fights": [], "step": "", "errors": [], "under": None, "at": 0})
    now, at = None, 0
    for k, v in walker.read_log(path).items():
        out[k]["walk"] = v
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            m = LINE.search(line)
            if m and m.group(1).startswith("case "):
                now, at = m.group(1)[5:], at + 1
                out[now]["at"] = at
            elif m and m.group(1).startswith("step "):
                if now:
                    out[now]["step"] = m.group(1)[5:]
            elif m:
                try:
                    r = json.loads(m.group(1))
                except ValueError:
                    continue
                if r["over"]:
                    out[r["case"]]["fights"].append(r)
                    out[r["case"]]["under"] = None
                else:
                    out[r["case"]]["under"] = r
            elif now and ERROR.search(line) and len(out[now]["errors"]) < 5:
                out[now]["errors"].append(line.strip()[:240])
    return dict(out)


def held_up(played):
    """The cases of one log (read_log) that came after one the game didn't come back from: a battle or an event still
    under way is in their way, so what they show is not theirs."""
    order = sorted((c for c in played if played[c]["at"]), key=lambda c: played[c]["at"])
    for k, c in enumerate(order):
        v = played[c]
        if v["under"] or not v["fights"] and v["walk"] is None or v["walk"] and walker.game_shape(v["walk"])["stuck"]:
            return order[k + 1:]
    return []


# --- the verdict -----------------------------------------------------------------------------------------------------

def judge(seed, case, seen, records, reads, way="win"):
    """([fault], [note]) of a played case. A fault is what a player would trip over; a note says what else there was."""
    bad, notes = [], []
    allowed = [int(p) for p in case["parties"]]
    fights = seen["fights"]
    if not fights:
        bad.append("no battle was fought to its end" + (f" (under way: {seen['under']['phase']}, {names(seed, [m for m, _ in seen['under']['now']])}, "
                                                        f"HP {[h for _, h in seen['under']['now']]})" if seen["under"] else ""))
    for f in fights:
        tag = f"battle {f['n']}: " if len(fights) > 1 else ""
        if f["party"] not in allowed:
            bad.append(f"{tag}party {f['party']} came, not {allowed}")
        first = f["forms"][0]["monsters"] if f["forms"] else []
        want = collections.Counter(line_up(seed, f["party"]))
        have = collections.Counter(m["id"] for m in first)
        if have != want:
            bad.append(f"{tag}it began with {names(seed, have.elements()) or 'nobody'}, the port's party has {names(seed, want.elements())}")
        for kind, word in (("unseen", "stood undrawn"), ("outside", "stood outside the picture")):
            for who, secs in sorted(f[kind].items()):
                if secs >= GONE:
                    bad.append(f"{tag}{name_of(seed, who.split(':')[1])} {word} for {secs:.0f} s, alive")
        if f["end"] != WAYS[way]:
            bad.append(f"{tag}it ended {f['end']} (phases {' '.join(f['phases'][-4:])})")
        if len(f["forms"]) > 1:
            notes.append(tag + "line-ups: " + " | ".join(names(seed, [m["id"] for m in x["monsters"]]) or "nobody" for x in f["forms"]))
        if f["exp"] < 0 and f["end"] == "Win":
            notes.append(tag + "no victory window")
    if way == "lose":           # (the game over takes the event with it)
        return bad, notes
    g = walker.game_shape(seen["walk"] or [])
    if case["kind"] != "party" and seen["walk"] is None:
        bad.append("the event never came to its end" if fights else "nothing recorded")
    elif case["kind"] != "party":
        if seen["walk"][:1] and seen["walk"][0].startswith("error"):
            bad.append(seen["walk"][0])
        if case["kind"] == "event":
            bad += against(seed, case, g, fights, records, reads)
        else:
            if g["stuck"]:
                bad.append(g["stuck"])
            if case["content"] > 1:
                drops = sum(n for f in fights for c, n in f["drops"] if c == case["content"])
                got = g["items"].get(case["content"], 0) - drops
                want = case["count"] if way == "win" else 0         # (run from its battle and the chest stays shut)
                if got != want:
                    bad.append(f"the chest's content {case['content']} came {got} time(s), not {want}")
        if case["kind"] == "event" and "routed" not in g["how"]:
            bad.append(f"the trigger didn't start the event ({g['how'] or 'nothing said'})")
    if seen["step"].startswith("no step"):
        bad.append("the party can't walk afterwards: " + seen["step"])
    elif not seen["step"]:
        notes.append("no step tried")
    if seen["errors"]:
        notes.append(f"{len(seen['errors'])} error line(s): {seen['errors'][0]}")
    return bad, notes


def against(seed, case, g, fights, records, reads):
    """The event's own end set against the SNES's record of it, and each reward counted."""
    e = case["events"][0]
    ev, rec = Events(seed), records.get(e)
    rewards = walker.rewards_of(seed, e)
    items = seed.pkg.get("items") or {}
    out = []
    want = collections.Counter(int(items[str(v)]) for k, v in rewards if k == "item" and str(v) in items)
    drops = collections.Counter()
    for f in fights:
        for c, n in f["drops"]:
            drops[c] += n
    for c, n in want.items():
        if g["items"].get(c, 0) - drops[c] > n:
            out.append(f"content {c} came {g['items'][c] - drops[c]} times, not {n}")
    if rec:
        diffs = walker.against_snes(seed, g, rec, case["snes_map"], reads, rewards,
                                    dict(case, swaps=bool(ev.effects(e).party), chance=ev.by_chance(e), trades=ev.trades(e)))
        out += diffs or []
    elif g["stuck"]:
        out.append(g["stuck"])
    return out


# --- one command -----------------------------------------------------------------------------------------------------

def row_of(seed, case, seen, bad, notes):
    """One played case as its result is kept."""
    fights = seen["fights"]
    return {"key": case["key"], "port": seed.name, "room": case.get("room", ""), "place": seed.area(case["room"]).strip(", ") if case.get("room") else "",
            "same": case["same"], "packs": case.get("packs", []), "parties": case["parties"],
            "monsters": names(seed, line_up(seed, case["parties"][0])), "script": script_of(seed, case["parties"][0]),
            "forms": [[m["id"] for m in x["monsters"]] for f in fights for x in f["forms"]],
            "form_names": [names(seed, [m["id"] for m in x["monsters"]]) for f in fights for x in f["forms"]],
            "ends": [f["end"] for f in fights], "game": [f["game"] for f in fights], "secs": [f["secs"] for f in fights],
            "result": "fault" if bad else "good", "faults": bad, "notes": notes, "signatures": [list(signature(seed, p)) for p in case["parties"]]}


def table(rows):
    """The results as a Markdown table, an event battle to a line."""
    out = ["| Fight | Where | Monsters | Line-ups after the first | Fought | Result |", "|---|---|---|---|---|---|"]
    for r in rows:
        kind, _, rest = r["key"].partition(":")
        what = {"event": f"event {rest.split(':')[0]}" + (", rarer formation" if rest.endswith("second") else ""),
                "box": "monster in a box", "party": f"party {rest}"}[kind]
        what += {"flee": ", run from", "lose": ", lost"}.get(r.get("way"), "")
        if r["same"]:
            what += f" (and {len(r['same'])} that do the same)"
        later = " → ".join(x or "nobody" for x in r["form_names"][1:7]) or "-"
        out.append(f"| {what} | {r['place'] or r['room']} ({r['room']}) | {r['monsters']} | {later} | "
                   f"{', '.join(f'{s:.0f} s' for s in r['game']) or '-'} | {'good' if r['result'] == 'good' else '**' + '; '.join(r['faults']) + '**'} |")
    return "\n".join(out) + "\n"


def run(profile, workshop, machine, image_of, cache, party, only=None, wanted=None, dll=None, dry=False, ends=None,
        every=False, whole=1, per_launch=60, read=None, say=print, turbo=4, way="win", beside=()):
    """Every port's battles, port by port: the first `whole` ports in full, a later one only the line-ups no earlier one
    had. party: the steps that make the party. ends(seed, ev, event): the game doesn't come back from this event.
    wanted: case keys (or their beginnings) to play, nothing else. read: run logs to judge again instead of playing.
    way: how the battles are to end (batch): "win", "flee" (only those the party may run from), "lose". beside: ports
    whose battles were played before: every port here plays only the line-ups they don't have."""
    from . import gate
    work = os.path.join(profile.work, "fights")
    os.makedirs(work, exist_ok=True)
    kept_path = os.path.join(work, "results.json")
    kept = {}
    kit_plugin = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "plugin", "PrKit")
    known, stats = set(), []
    for folder in gate.seeds(profile, beside) if beside else ():
        port = profile.open(folder)
        known |= {signature(port, p) for c in cases(port)[0] for p in c["parties"]}
        whole = 0
    for at, folder in enumerate(gate.seeds(profile, only)):
        port = profile.open(folder)
        ev = Events(port)
        jobs = compare.jobs(port)
        todo, lost = cases(port, jobs, every, known if at >= whole else ())
        for e in lost:
            say(f"fights: {port.name}: event {e} fights, and no trigger the runner can play starts it")
        known |= {signature(port, p) for c in todo for p in c["parties"]}
        if wanted:
            todo = [c for c in todo if any(c["key"] == w or c["key"].startswith(w + ":") for w in wanted)]
        if way == "flee":
            todo = [c for c in todo if can_flee(port, c["parties"][0])]
        if not todo:
            say(f"fights: {port.name}: nothing to fight")
            continue
        last = {c["id"] for c in todo if c["events"] and ends and ends(port, ev, c["events"][0])}
        need = {c["events"][0]: jobs[c["events"][0]] for c in todo if c["events"] and c["events"][0] in jobs}
        records, marker = {}, 0
        image = image_of(port) if need else None
        if need and image:
            records, marker = compare.snes_records(port, image, need, cache, say=say)
            for e, rec in records.items():
                rec["map"] = need[e][0]
        bits = {c["id"]: walker.start_bits(records, marker, c["events"]) for c in todo if c["events"]}
        kinds = collections.Counter(c["kind"] for c in todo)
        say(f"fights: {port.name}: {len(todo)} fight(s) ({', '.join(f'{k} {n}' for k, n in sorted(kinds.items()))})")
        name = f"fights-{port.name}" + ("" if way == "win" else "-" + way)
        with open(os.path.join(work, name + ".cases.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(todo, f, indent=1)
        shots = os.path.join(work, "shots", port.name + ("" if way == "win" else "-" + way)).replace("\\", "/")
        os.makedirs(shots, exist_ok=True)
        dest = os.path.join(work, "ports", port.name, profile.port_name)
        t, tail, seen, left = time.time(), "", {}, todo
        if read is None:
            shutil.rmtree(os.path.dirname(dest), ignore_errors=True)
            shutil.copytree(port.port, dest)
            if dll is None and not dry:
                dll = walker.host_dll(workshop, kit_plugin, os.path.join(work, "dll"))
        for turn in range(1, TURNS + 1):
            logs = read
            if read is None:
                doc = batch(name, dest, dll or "DLL", left, bits, party, shots, per_launch, last=last, turbo=turbo, way=way,
                            saves=os.path.join(workshop, "build", "ff5_check", "saves"))
                path = os.path.join(work, name + ".json")
                with open(path, "w", encoding="utf-8", newline="\n") as f:
                    json.dump(doc, f, indent=1)
                if dry:
                    break
                logs, tail = walker.run_batch(workshop, path, machine)
            again = set()
            for log in logs:
                played = read_log(log)
                again |= set(held_up(played))
                for k, v in played.items():
                    if v["walk"] or v["fights"] or v["under"] or k not in seen:
                        seen[k] = v
            for k in again:
                if not seen[k]["fights"]:
                    del seen[k]
            again = [c for c in left if c["id"] not in seen]
            if read is not None or not again or len(again) == len(left):
                break
            say(f"fights: {port.name}: {len(again)} fight(s) stood behind one the game didn't come back from: played again")
            left = again
        if dry:
            continue
        reads = walker.read_bits(port)
        n = collections.Counter()
        for c in todo:
            if c["id"] not in seen:
                n["not played"] += 1
                say(f"  {c['key']}: not played")
                continue
            bad, notes = judge(port, c, seen[c["id"]], records, reads, way)
            r = row_of(port, c, seen[c["id"]], bad, notes)
            r["sheet"] = f"{shots}/{c['id']}.png"
            r["way"] = way
            kept[f"{port.name}/{c['key']}" + ("" if way == "win" else "/" + way)] = r
            n[r["result"]] += 1
            say(f"  {c['key']} [{c['id']}] {r['monsters']}: {r['result']} ({', '.join(f'{x:.0f}' for x in r['game'])} s of game, "
                f"{', '.join(f'{x:.0f}' for x in r['secs'])} s)" + "".join(f"\n      FAULT {b}" for b in bad) + "".join(f"\n      {x}" for x in notes))
        if os.path.exists(kept_path):       # another run may have written its own in the meantime
            with open(kept_path, encoding="utf-8") as f:
                kept = {**json.load(f), **kept}
        with open(kept_path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(kept, f, indent=1)
        say(f"fights: {port.name}: " + ", ".join(f"{v} {k}" for k, v in sorted(n.items())) + f" in {time.time() - t:.0f} s" +
            (f"\n{tail}" if n["not played"] else ""))
        stats.append({"port": port.name, **n})
    with open(os.path.join(work, "fights.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write(table(kept.values()))
    return stats
