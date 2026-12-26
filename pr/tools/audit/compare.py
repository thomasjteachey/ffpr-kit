"""The SNES against the port, event by event, with no game: every event a ported seed's triggers can start is run on
the original game in the emulator (tools/audit/snes_ff5.py) and on the port's own event VM offline (tools/audit/vmrun: the
kit's VM sources with a recording host), from the same flags, and what each did is set side by side.

Compared, as what is left afterwards:
  flags      every event and NPC flag the event set or cleared (the VM's "bit" lines against the SNES's RAM)
  map        the SNES map the party is on at the end (the VM's last warp)
  fights     how many fights started, and against which formation
  gil        the party's gil, where neither side fought (a fight's spoils differ)
  rewards    each reward slot the port's run reached (the mod's reward command), as the porter read the seed's table
             (port_report.json), against what the SNES party really received: an independent check of that reading
  items      items given by the game's own item command

A difference is a finding: the port's VM would leave the story somewhere the SNES doesn't. Commands the VM has no
primitive for show up here as exactly that (a party change, a job, a vehicle: the flags or the party differ).

SNES records are kept in build/audit/snes/ under the event's bytes (with every event it calls), so a seed costs the
emulator only for events no earlier seed had, and a rerun costs nothing.
"""
import json
import os
import subprocess
import tempfile
from concurrent.futures import ProcessPoolExecutor

from . import snes_ff5 as snes
from .events import Events, answered
from .model import finding

AUDIT = "snes"
HERE = os.path.dirname(os.path.abspath(__file__))
STORY_GAPS = {"party_change", "job_add", "vehicle", "vehicle_show", "vehicle_hide", "vehicle_if", "char_data",
              "starting_jobs", "galuf_to_krile", "destination"}


# --- the jobs --------------------------------------------------------------------------------------------------------

def jobs(seed):
    """{event: (SNES map, x, y, why)}: each event a routed trigger, NPC or item of the seed can start, at the first
    place that starts it."""
    ev = Events(seed)
    out = {}
    for m, d in sorted(seed.pkg["maps"].items(), key=lambda kv: int(kv[0])):
        if int(m) not in seed.owned:
            continue
        for r in d.get("rooms", []):
            for kind, x, y, entry in answered(seed, r):
                for e in ev.entry_events(entry):
                    out.setdefault(e, (int(m), x, y, f"{kind} at ({x},{y}) of {seed.place(int(m))}"))
    return out


# --- the SNES side ---------------------------------------------------------------------------------------------------

_ROM = None


def _worker(args):
    global _ROM
    folder, vanilla, image, event, m, x, y = args
    if _ROM is None or _ROM.seed.dir != folder:
        from .model import Port
        with open(image, "rb") as f:
            _ROM = snes.Rom(Port(folder, vanilla), f.read())
    return event, snes.record(_ROM, event, m, x, y)


def snes_records(seed, image, todo, cache, workers=None, say=print):
    """{event: record} for the jobs, from the cache where the event's bytes were recorded before. image: the ROM
    file (the mod's, with the seed written in)."""
    os.makedirs(cache, exist_ok=True)
    ev = Events(seed)
    with open(image, "rb") as f:
        rom = snes.Rom(seed, f.read())
    paths = {e: os.path.join(cache, f"{snes.event_key(seed, e, m)}.json") for e, (m, _x, _y, _w) in todo.items()}
    out, need = {}, []
    for e, path in paths.items():
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                out[e] = json.load(f)
        else:
            need.append(e)
    if need:
        workers = workers or max(1, min(8, (os.cpu_count() or 4) // 2))
        say(f"snes: {len(need)} event(s) to record ({len(out)} kept), {workers} at a time")
        args = [(seed.dir, seed.van, image, e, *todo[e][:3]) for e in need]
        with ProcessPoolExecutor(max_workers=workers) as ex:
            for e, rec in ex.map(_worker, args, chunksize=4):
                rec["event"], rec["calls"] = e, sorted(ev.calls(e))
                with open(paths[e], "w", encoding="utf-8", newline="\n") as f:
                    json.dump(rec, f)
                out[e] = rec
    return out, rom.marker


# --- the port's VM ---------------------------------------------------------------------------------------------------

def vm_runner(seed, work):
    """The offline VM, built from the kit's sources the seed's port came from -> the command to run it."""
    events = os.path.join(os.path.dirname(os.path.dirname(HERE)), "plugin", "PrKit", "Events")
    out = os.path.join(work, "vmrun")
    dll = os.path.join(out, "bin", "VmRun.dll")
    srcs = [os.path.join(events, f) for f in os.listdir(events) if f.endswith(".cs")] + \
           [os.path.join(HERE, "vmrun", f) for f in os.listdir(os.path.join(HERE, "vmrun"))]
    if not os.path.exists(dll) or any(os.path.getmtime(p) > os.path.getmtime(dll) for p in srcs):
        r = subprocess.run(["dotnet", "build", os.path.join(HERE, "vmrun", "VmRun.csproj"), "-c", "Release", "-nologo",
                            "-v", "q", f"-p:KitEvents={events}", "-o", os.path.join(out, "bin"),
                            f"-p:BaseIntermediateOutputPath={os.path.join(out, 'obj')}{os.sep}"],
                           capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError("the offline VM didn't build:\n" + r.stdout[-2000:])
    return ["dotnet", dll]


def vm_records(seed, todo, records, marker, work):
    """{event: {"trace", "error", "running"}}: the port's VM on each event, from the flags the SNES started with."""
    js = []
    for e, (m, _x, _y, _w) in todo.items():
        bits = records[e].get("start_bits")
        if not bits:
            continue
        b = bytearray.fromhex(bits)
        b[marker >> 3] &= ~(1 << (marker & 7)) & 0xFF
        js.append({"id": str(e), "event": e, "map": m, "bits": b.hex()})
    with tempfile.TemporaryDirectory() as tmp:
        jf, of = os.path.join(tmp, "jobs.json"), os.path.join(tmp, "out.json")
        with open(jf, "w") as f:
            json.dump(js, f)
        r = subprocess.run(vm_runner(seed, work) + [os.path.join(seed.port, "event_dialect.json"),
                                                    os.path.join(seed.port, "event_vm.json"), jf, of],
                           capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError("the offline VM failed:\n" + (r.stdout + r.stderr)[-2000:])
        with open(of, encoding="utf-8") as f:
            return {int(k): v for k, v in json.load(f).items()}


# --- side by side ----------------------------------------------------------------------------------------------------

def _net(lines, kind):
    """{number: +1 or -1}: what `kind` lines ("bit +1F", "item 12 +1") leave changed."""
    out = {}
    for line in lines:
        parts = line.split()
        if parts[0] != kind:
            continue
        sign, n = parts[-1][0], parts[-1][1:]
        if kind == "bit":
            out[int(n, 16)] = 1 if sign == "+" else -1
    return out


def shape(lines, vm, pr_ops=None):
    """A record as what it leaves: {"bits": {n: ±1}, "map": m or None, "fights": k, "items": {...}, ...}.
    foes: each fight's formation (a VM record: its event battle).
    pr_ops: the package's (a VM record): a command the offline VM can't run but the port gives PR commands and flag
    writes (a reward: its key item's flags) counts with those flags, as the game's host applies them."""
    out = {"bits": _net(lines, "bit"), "map": None, "fights": 0, "foes": [], "items": {}, "got": set(), "gaps": [],
           "stuck": False}
    for line in lines:
        p = line.split()
        if p[0] == ("warp" if vm else "map"):
            out["map"] = int(p[1])
        elif p[0] == "battle":
            out["fights"] += 1
            out["foes"].append(int(p[1]) if len(p) > 1 else None)
        elif p[0] == "item" and vm:
            out["items"][int(p[1][1:])] = out["items"].get(int(p[1][1:]), 0) + (1 if p[1][0] == "+" else -1)
        elif p[0] == "item":
            out["items"][int(p[1])] = int(p[2])
            out["got"].add(("item", int(p[1])))
        elif p[0] in ("job", "spell", "ability") and p[1][0] == "+":
            out["got"].add((p[0], int(p[1][1:])))
        elif p[0] == "gil":
            out["gil"] = out.get("gil", 0) + int(p[1])
            if not vm:
                out["got"].add(("gil", int(p[1])))
        elif p[0] == "random":
            out["random"] = True
        elif p[0] == "choice":
            out["choice"] = True
        elif p[0] == "unsupported" and len(p) > 2:
            row = (pr_ops or {}).get(str(int(p[-1], 16))) if p[-2] == "at" else None
            if row is not None:
                for bit, on in row.get("bits") or []:
                    out["bits"][bit] = 1 if on else -1
            elif p[2].rstrip(":") in STORY_GAPS:
                out["gaps"].append(p[2].rstrip(":"))
        elif p[0] in ("stuck", "no"):
            out["stuck"] = True
    return out


def differences(seed, e, rec, vm, slots):
    """[(rule, severity, text)] for one event."""
    out = []
    ev = Events(seed)
    s, v = shape(rec["trace"], False), shape(vm["trace"], True, seed.pkg.get("pr_ops"))
    # the SNES names a map by the id it loads under (the package's loads_as: a few maps load under another's)
    ids = {int(k): i for k, i in (seed.pkg.get("loads_as") or {}).items()}
    v["map"] = ids.get(v["map"], v["map"])
    rec = dict(rec, map=ids.get(rec.get("map"), rec.get("map")))
    if s["map"] == rec.get("map"):
        s["map"] = None             # the same map, another cell: the event moved the party, it didn't warp
    if s["stuck"]:
        return [("unrecorded", "info", "the SNES run did not finish (a menu, a choice or a long scene): not compared")]
    if vm.get("error") or vm.get("running"):
        out.append(("vm-error", "high", f"the port's VM {'stopped: ' + str(vm['error']) if vm.get('error') else 'never finished'}"))
    only_s = {n: d for n, d in s["bits"].items() if v["bits"].get(n) != d}
    only_v = {n: d for n, d in v["bits"].items() if s["bits"].get(n) != d}
    # a flag the event leaves as it found it is no difference: the VM traces every write, the SNES shows what changed
    start = bytes.fromhex(rec["start_bits"])
    only_v = {n: d for n, d in only_v.items() if bool(start[n >> 3] & (1 << (n & 7))) != (d > 0) or n in s["bits"]}
    if only_s or only_v:
        f = lambda d: ", ".join(f"{'+' if x > 0 else '-'}{n:03X}" for n, x in sorted(d.items())[:10])   # noqa: E731
        why = f" (the VM has no primitive for: {', '.join(sorted(set(v['gaps'])))})" if v["gaps"] else ""
        story = any(n < 512 for n in list(only_s) + list(only_v))
        out.append(("flags", "high" if story else "medium",
                    "flags differ: " + "; ".join(x for x in (only_s and f"only the SNES {f(only_s)}",
                                                             only_v and f"only the port {f(only_v)}") if x) + why))
    if s["map"] != v["map"] and not (s["map"] is None and v["map"] == rec.get("map")):
        f = lambda m: "stays on its map" if m is None else f"ends on map {m}"      # noqa: E731
        out.append(("map", "high", f"the SNES {f(s['map'])}, the port {f(v['map'])}"))
    chancy = v.get("random") or v.get("choice")      # a random branch, a question: the two runs may have gone two ways
    if s["fights"] != v["fights"] and not chancy:
        out.append(("fights", "high", f"the SNES fights {s['fights']} time(s), the port {v['fights']}"))
    elif not chancy:
        packs = seed.pkg.get("packs") or {}
        for f, b in zip(s["foes"], v["foes"]):
            row = packs.get(str(b)) or {}
            mine = [r["formation"] for r in (row, row.get("rare")) if r and "formation" in r]
            if f is not None and b is not None and f not in mine:
                out.append(("fights", "high", f"event battle {b}: the SNES fights formation {f}, the port "
                                              + (" or ".join(map(str, mine)) or "nothing")))
    # an inn or a shop takes what the player chose to spend: the recorder's button presses, not the event
    trade = any((ev.ops.get(c.op) or {}).get("prim") in ("inn", "shop") for x in ev.calls(e) for c in ev.cmds(x))
    if not s["fights"] and not v["fights"] and not chancy and not trade and s.get("gil", 0) != v.get("gil", 0):
        out.append(("gil", "high", f"the SNES party's gil changes by {s.get('gil', 0)}, the port's by {v.get('gil', 0)}"))
    # the reward commands the port's run reached (their places in its record)
    reached = {int(t.split()[-1], 16) for t in vm["trace"] if t.startswith("unsupported") and " at " in t}
    given = [ev.arg(c, "slot") for x in ev.calls(e) for c in ev.cmds(x) if c.op == ev.reward_op and c.pos in reached]
    for n in given:
        slot = slots.get(n)
        if not slot or slot["kind"] in (None, "key") or (slot["kind"] == "gil" and not slot["value"]):
            continue            # a key item is its flags: the flags rule
        # a progressive reward names a chain: the game gives the first of it the party doesn't have
        wants = [(slot["kind"], v) for v in (slot.get("chain") or [slot["value"]])]
        if slot["kind"] == "gil":
            ok = any(k == "gil" and val >= slot["value"] for k, val in s["got"])
        else:
            ok = any(w in s["got"] for w in wants)
        if not ok:
            out.append(("reward", "high", f"reward slot {n}: the port's table reads {slot['kind']} {slot['value']}"
                                          + (f" (chain {slot['chain']})" if slot.get("chain") else "") + ", "
                                          f"the SNES party received {sorted(s['got']) or 'nothing'}"))
    return out


def run(seed, image, work=None, workers=None, say=print, cache=None):
    """image: the path of the port's SNES ROM (a randomizer's: its base with this seed written in). cache: where the
    SNES records are kept (default <work>/snes); a record's name is a digest of everything it depends on, so one
    folder can serve every checkout of the mod (a record costs seconds of emulator time, a seed's worth minutes)."""
    work = work or os.path.join(os.path.dirname(os.path.dirname(seed.dir)))
    todo = jobs(seed)
    records, marker = snes_records(seed, image, todo, cache or os.path.join(work, "snes"), workers, say)
    vms = vm_records(seed, todo, records, marker, work)
    slots = {s["n"]: s for s in seed.report.get("slots", [])}
    ev = Events(seed)
    out = []
    for e, (m, x, y, why) in sorted(todo.items()):
        if e not in vms:
            out.append(finding(AUDIT, "unrecorded", f"event:{snes.event_key(seed, e, m)}", "info",
                               f"event {e} ({why}): the SNES run never reached it", event=e))
            continue
        records[e]["map"] = m
        for rule, sev, text in differences(seed, e, records[e], vms[e], slots):
            out.append(finding(AUDIT, rule, f"event:{snes.event_key(seed, e, m)}", sev,
                               f"event {e} ({why}; {ev.effects(e).summary()}): {text}",
                               event=e, snes_map=m, snes=records[e]["trace"][:40],
                               port=[t for t in vms[e]["trace"] if not t.startswith(("sound", "song", "start"))][:40]))
    return out
