"""What a port's Track pages need to know of its events (port_ff5.write_track), read from the event package itself, so it
is what the game will run: which story bits show a reward slot taken, on which maps and worlds it is given, and by whose
rule it can be reached."""
from collections import defaultdict

import ff5_events as EV

SIZES = {"b": 1, "w": 2, "e": 2, "a": 3}
# FF V's world maps (SNES maps 0-4) -> the worlds 1-3: Bartz's, Galuf's and the merged one, then the last two's sea floors
WORLD_OF = {0: 1, 1: 2, 2: 3, 3: 2, 4: 3}


def arg(code, pos, row, name):
    """A plain command's argument by its dialect name (its row of the dialect's ops), or None."""
    at = pos + 1
    for spec in row["args"]:
        size, opts = SIZES.get(spec[1], 1), spec[2] if len(spec) > 2 else {}
        if spec[0] == name:
            return int.from_bytes(code[at:at + size], "little") + opts.get("add", 0)
        at += size
    return None


class Facts:
    """The package's events as Track reads them: .bits {event: {(bit, on)}} each event writes by its own commands, .slots
    {reward slot: {events that give it}}, .copies [where in the code] the reward commands of the events `copies` names:
    a mod's events that hand out another check's reward (which one is the seed's choice), so they take no check.
    .called {event: {events it calls, or starts later}}, .warps {event: {SNES maps its own warps land on}}."""

    def __init__(self, pkg, dl, copies=()):
        code = __import__("base64").b64decode(pkg["code"])
        self.pkg = pkg
        self.bits, self.slots, self.copies = defaultdict(set), defaultdict(set), []
        self.called, self.warps = defaultdict(set), defaultdict(set)
        warps = pkg.get("warps", {})
        for e in range(1, len(pkg["events"])):
            for pos, op, _n in EV.walk(code, pkg["events"][e], dl):
                if str(pos) in warps:
                    self.warps[e].add(warps[str(pos)][2])
                row = dl["ops"].get(f"{op:02X}")
                if not row:
                    continue
                later = arg(code, pos, row, "event")
                if later and later < len(pkg["events"]):
                    self.called[e].add(later)
                if row["prim"] == "event_bit":
                    self.bits[e].add((arg(code, pos, row, "bit"), not row["name"].endswith("clear")))
                elif row["name"] == "reward" and e in copies:
                    self.copies.append(pos)
                elif row["name"] == "reward":
                    self.slots[arg(code, pos, row, "slot")].add(e)
                else:
                    self.bits[e] |= {(b, bool(on)) for b, on in (pkg["pr_ops"].get(str(pos)) or {}).get("bits", [])}

    def calls(self, event):
        """The event and every event it calls, and so on."""
        seen, todo = set(), [event]
        while todo:
            e = todo.pop()
            if e not in seen:
                seen.add(e)
                todo.extend(self.called.get(e, ()))
        return seen

    def started(self, snes_map):
        """The events a SNES map's own triggers and people can start, the trigger cells' first."""
        m = self.pkg["maps"].get(str(snes_map)) or {}
        refs = [t[3] for r in m.get("rooms", []) for t in r.get("triggers", [])] + [n[3] for n in m.get("npcs", [])] + \
               [t[2] for t in m.get("tiles", [])] + [x[3] for x in self.pkg.get("exits", {}).get(str(snes_map), []) if x[2] < 0]
        return list(dict.fromkeys(e for a in refs for _c, e in (self.pkg["entries"].get(str(a)) or {}).get("cases", [])
                                  if isinstance(e, int) and e > 0))

    def sites(self):
        """{event: [SNES maps]} where each event is run: first the maps that start it themselves, then those that start
        one that calls it (a boss's reward is a few calls away from the trigger that starts the scene)."""
        own, called = defaultdict(list), defaultdict(list)
        for m in sorted(map(int, self.pkg["maps"])):
            for e in self.started(m):
                own[e].append(m)
                for x in self.calls(e) - {e}:
                    called[x].append(m)
        return {e: list(dict.fromkeys(own[e] + called[e])) for e in {*own, *called}}

    def worlds(self):
        """{SNES map: {worlds}} each map can be entered from, by the doors alone; for a map no door leads to, by the
        warps of the events on the way too (a scene's as well, so such a map may name a world too many, never too few)."""
        def flood(world, warps):
            seen, todo = {world}, [world]
            while todo:
                m = todo.pop()
                out = {x[2] for x in self.pkg.get("exits", {}).get(str(m), []) if x[2] >= 0}
                if warps:
                    out |= {w for e in self.started(m) for x in self.calls(e) for w in self.warps.get(x, ())}
                todo += [x for x in out if x not in seen and x not in WORLD_OF]
                seen |= {x for x in out if x not in WORLD_OF}
            return seen
        doors, any_way = defaultdict(set), defaultdict(set)
        for ways, warps in (doors, False), (any_way, True):
            for m, w in WORLD_OF.items():
                for x in flood(m, warps):
                    ways[x].add(w)
        return {m: doors.get(m) or any_way[m] for m in any_way}


def rule_of(slot, events, rules, of_event):
    """The mod's access rule for a reward slot ({"needs": [key item ids], "world": n}) or None: its own (rules["checks"]),
    that of the check the mod says it lies behind (rules["behind"]), or that of a check the same events give (a boss's
    second reward). of_event: {event: slots with a rule of their own}."""
    own = rules.get("checks", {})
    if slot in own:
        return own[slot]
    if slot in rules.get("behind", {}):
        return own[rules["behind"][slot]]
    with_it = [of_event.get(e, set()) for e in events]
    same = set.intersection(*with_it) if with_it else set()
    return own[min(same)] if same else None


def marks(pkg, dl, facts, spoken_for=()):
    """{reward slot: [[bit, 1|0], ...]}: the story bits that show it taken in any save: written only by the events that
    give it, never written back, not so from the start, and not one the engine or something else writes (step and load
    clears, a command's case list, spoken_for: a key item's own bits, which its item sets wherever it is found). A slot
    has none when one of its events writes no such bit: the others' would call it untaken after that one."""
    writers = defaultdict(set)
    for e, wrote in facts.bits.items():
        for w in wrote:
            writers[w].add(e)
    init = pkg.get("init_bits") or {"first": 0, "hex": ""}
    start = {init["first"] + 8 * i + b for i, v in enumerate(bytes.fromhex(init["hex"])) for b in range(8) if v >> b & 1}
    other = set(spoken_for) | set(dl.get("step_clears", ())) | set(dl.get("load_clears", ())) | \
        {b for r in pkg["entries"].values() for s in r.get("sets", []) for b, _on in s}
    out = {}
    for slot, events in facts.slots.items():
        own = {e: {(b, on) for b, on in facts.bits.get(e, ()) if b not in other and (b in start) != on
                   and writers[b, on] <= events and not writers.get((b, not on))} for e in events}
        out[slot] = [[b, int(on)] for b, on in sorted(set().union(*own.values()))] if all(own.values()) else []
    return out
