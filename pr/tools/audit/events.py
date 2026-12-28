"""The SNES side of a ported seed: what each of the mod's events does, and which events anything can start.

Read from the port's own event package (event_vm.json) and dialect, so it is what the game will run, not what the ROM
said. An event is "reachable" when the package gives the kit's router a way to start it: a trigger or NPC of a map the
port owns that is tied to a PR object, an item's event, the mod's New Game event, or a call from one of those.
"""
import importlib
import os
import sys
from collections import namedtuple
from functools import lru_cache

Cmd = namedtuple("Cmd", "event pos op args")
# primitives that do nothing by themselves: the package has the command's PR ops, or it is skipped
NO_ARRIVAL = "warp with no PR arrival"
OWN_WORK = ("unsupported", "offer", "name_check", "vehicle", "tint")
SIZES = {"b": 1, "w": 2, "e": 2, "a": 3}


def _kit(game="ff5"):
    """The kit's event reader of a game (tools/ff5_events.py ...: this package's parent folder)."""
    tools = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if tools not in sys.path:
        sys.path.insert(1, tools)
    return importlib.import_module(f"{game}_events")


def game_of(seed):
    """The game a port's event package is for ("ff5")."""
    return (getattr(seed, "pkg", None) or {}).get("game") or "ff5"


class Play(namedtuple("Play", "event answers gil draw bits", defaults=((), None, None, ()))):
    """One way to play an event. answers: what the party answers, in order (0 the first answer, or the name asked for; 1 the
    other), 0 where the list is over. gil: what it has (None: a new game's). draw: the number every random draw gives
    (None: the game's own). bits: ((flag, 0 or 1), ...) it starts with, over a new game's."""

    def tag(self):
        """What tells it from the plain play of its event, in a file's name and a finding's key."""
        return "".join((self.answers and "-a" + "".join(map(str, self.answers)) or "", f"-g{self.gil}" if self.gil else "",
                        "" if self.draw is None else f"-d{self.draw}",
                        self.bits and "-b" + "".join(f"{'+' if on else '-'}{n:X}" for n, on in self.bits) or ""))

    def words(self):
        return "; ".join(t for t in (self.answers and "answers " + ", ".join(("yes", "no")[a] for a in self.answers),
                                     self.gil and f"with {self.gil} gil",
                                     self.draw is not None and f"each random draw {self.draw}",
                                     self.bits and "with " + ", ".join(f"flag {n:03X} {'on' if on else 'off'}" for n, on in self.bits)) if t)


def answered(seed, room):
    """[(kind, x, y, entry)] of one PR room row of the package: every SNES trigger and NPC the router answers there,
    through a PR object tied to it ("triggers") that can be on the field in this port, or by the party's cell ("steps":
    a step trigger no object stands for). An object without an entity id (0) answers only as a door or a stand-in, which
    the router knows by their cell."""
    C = _kit(game_of(seed)).C
    return [(t[0], t[1], t[2], t[3]) for t in room.get("triggers", [])
            if True in seed.met(room["name"], t[6]) and (t[6] != 0 or t[7:] in ([C.PASS], [C.STAND_IN]))] + \
           [("tile", s[0], s[1], s[2]) for s in room.get("steps", [])]


class Effects:
    """What an event (with the events it calls) does, as far as a static read tells."""

    def __init__(self):
        self.rewards, self.battles, self.warps, self.lines = [], [], [], []
        self.bits, self.shops, self.party, self.items, self.vehicles = [], [], [], [], []
        self.unsupported = []       # (op name, pos): commands the host has no primitive or PR op for, and no reason
        self.limits = []            # (op name, pos): the same, with the reason in the dialect's row ("limit")
        self.pr_ops = []            # the PR commands the port gave its commands
        self.events = set()

    def progress(self):
        return bool(self.rewards or self.battles or self.warps or self.shops or self.party or self.items
                    or self.vehicles or self.bits)

    def summary(self):
        out = []
        if self.rewards:
            out.append("reward slot " + ", ".join(str(s) for s in sorted(set(self.rewards))))
        if self.battles:
            out.append("battle pack " + ", ".join(str(b) for b in sorted(set(self.battles))[:4]))
        if self.warps:
            out.append("warp to SNES map " + ", ".join(str(w) for w in sorted(set(self.warps))[:4]))
        if self.shops:
            out.append("shop " + ", ".join(str(s) for s in sorted(set(self.shops))[:4]))
        if self.party:
            out.append("party change")
        if self.items:
            out.append("item " + ", ".join(str(i) for i in sorted(set(self.items))[:4]))
        if self.vehicles:
            out.append("vehicle")
        if self.bits:
            out.append(f"{len(set(self.bits))} flag write(s)")
        if self.lines:
            out.append(f"{len(set(self.lines))} line(s)")
        return "; ".join(out) or "nothing a player sees"


class Events:
    """The events of a port's package, read with its dialect: a command is known by its primitive and its name there
    ("event_bit", "warp", "battle", "message", "call", "shop", "item"; the mod's own "reward"), not by its number.
    Events call each other by index (FF V's packages)."""

    def __init__(self, seed):
        self.seed = seed
        self.EV = _kit(game_of(seed))
        self.dl = seed.dl
        self.mask = self.dl.get("dialog_mask", 0x7FFF)
        self.ops = {int(k, 16): v for k, v in self.dl["ops"].items()}
        self.reward_op = next((c for c, r in self.ops.items() if r["name"] == "reward"), None)
        self.entries = seed.pkg["entries"]

    def goes_by_map(self, c, name):
        """Is this argument counted from the map the party is on (FF IV's EF: that map's own lines)?"""
        return any(spec[0] == name and len(spec) > 2 and spec[2].get("map_shift") for spec in (self.ops.get(c.op) or {}).get("args", []))

    def arg(self, c, name):
        """A command's argument by its dialect name, or None: read at its place, masked, shifted, scaled."""
        row = self.ops.get(c.op)
        raw = bytes((c.op,)) + c.args
        at = 1
        for spec in (row or {}).get("args", []):
            opts = spec[2] if len(spec) > 2 else {}
            size = SIZES.get(spec[1], 1)
            here = opts.get("at", at)
            if "at" not in opts:
                at += size
            if spec[0] != name:
                continue
            if here + size > len(raw):
                return None
            v = int.from_bytes(raw[here:here + size], "little")
            if "mask" in opts:
                v &= opts["mask"]
            bit, factor = opts.get("mul_if", (0, 1))
            mul = factor if int.from_bytes(raw[here:here + size], "little") & bit else opts.get("mul", 1)
            return (v >> opts.get("shift", 0)) * mul + opts.get("add", 0)
        return None

    @lru_cache(maxsize=None)
    def cmds(self, e):
        """[Cmd] of event e alone."""
        if not 0 < e < len(self.seed.events):
            return ()
        code = self.seed.code
        return tuple(Cmd(e, pos, op, bytes(code[pos + 1:pos + n]))
                     for pos, op, n in self.EV.walk(code, self.seed.events[e], self.dl) if n)

    def prim(self, c):
        """What a command does, by its dialect's word for it."""
        return (self.ops.get(c.op) or {}).get("prim")

    def warp(self, c):
        """(SNES map, x, y) a warp lands on: by the game's own reader where it has one (a world map's cell can take bits
        that name a facing elsewhere)."""
        at = getattr(self.EV, "warp_at", None)
        return at and at(bytes((c.op,)) + c.args, 0, c.op, 1 + len(c.args)) or tuple(self.arg(c, k) for k in ("map", "x", "y"))

    def _is(self, c, prim=None, name=None):
        row = self.ops.get(c.op) or {}
        return (prim is None or row.get("prim") == prim) and (name is None or row.get("name", "").startswith(name))

    @lru_cache(maxsize=None)
    def calls(self, e):
        """Event e and every event it calls, transitively."""
        seen, todo = set(), [e]
        while todo:
            x = todo.pop()
            if x in seen or not 0 < x < len(self.seed.events):
                continue
            seen.add(x)
            # (a call, or a command whose event starts later by itself: a timer's)
            todo.extend(self.arg(c, "event") or 0 for c in self.cmds(x))
        return frozenset(seen)

    @lru_cache(maxsize=None)
    def within(self, e):
        """Event e and every event that runs as a part of it (calls without the timers' events)."""
        seen, todo = set(), [e]
        while todo:
            x = todo.pop()
            if x not in seen and 0 < x < len(self.seed.events):
                seen.add(x)
                todo.extend(self.arg(c, "event") or 0 for c in self.cmds(x) if self.prim(c) == "call")
        return frozenset(seen)

    def timers(self, e):
        """The events that event e leaves to a timer."""
        return sorted({t for x in self.within(e) for c in self.cmds(x) if self.prim(c) != "call" and (t := self.arg(c, "event"))
                       and 0 < t < len(self.seed.events)})

    @lru_cache(maxsize=None)
    def effects(self, e):
        out = Effects()
        out.events = set(self.calls(e))
        pr_ops, warps = self.seed.pkg.get("pr_ops", {}), self.seed.pkg.get("warps", {})
        bit_cases = self.seed.pkg.get("bit_cases", {})
        for x in sorted(out.events):
            for c in self.cmds(x):
                row = self.ops.get(c.op) or {}
                prim, name = row.get("prim"), row.get("name", "")
                if c.op == self.reward_op:
                    out.rewards.append(self.arg(c, "slot"))
                elif prim == "battle":
                    out.battles.append(self.arg(c, "pack"))
                elif prim == "warp":
                    out.warps.append(self.arg(c, "map"))
                elif prim in ("message", "choice") and self.arg(c, "dlg") is not None:
                    out.lines.append(("npc", self.arg(c, "dlg")) if name.startswith("npc") else self.arg(c, "dlg") & self.mask)
                elif prim == "event_bit":
                    out.bits.append((self.arg(c, "bit"), int(not name.endswith("clear"))))
                elif prim == "shop":
                    out.shops.append(self.arg(c, "shop"))
                elif name.startswith("party_change"):
                    out.party.append(self.arg(c, "char"))
                elif prim == "item":
                    out.items.append(self.arg(c, "item"))
                elif name.startswith("vehicle"):
                    out.vehicles.append(name)
                if str(c.pos) in pr_ops:
                    out.pr_ops.append((c.pos, pr_ops[str(c.pos)]))
                elif row.get("limit") and not any(self.arg(c, k) in v for k, v in row.get("limit_but", {}).items()):
                    out.limits.append((name, c.pos))
                elif prim in OWN_WORK and str(c.pos) not in bit_cases:
                    out.unsupported.append((name, c.pos))
                if prim == "warp" and str(c.pos) not in warps:
                    out.unsupported.append((NO_ARRIVAL, c.pos))
        return out

    def by_chance(self, e):
        """Whether event e, or one it calls, goes one way or another by a random draw."""
        return self._uses(e, "random_skip", "random_jump")

    def trades(self, e):
        """Whether event e, or one it calls, opens an inn or a shop: what is bought there is the player's choice (in a
        recording, its button presses), not the event's."""
        return self._uses(e, "inn", "shop")

    def _uses(self, e, *prims):
        return any((self.ops.get(c.op) or {}).get("prim") in prims for x in self.calls(e) for c in self.cmds(x))

    def bytes_of(self, e):
        """Event e's own bytes in the package's code."""
        cs = self.cmds(e)
        return bytes(self.seed.code[cs[0].pos:cs[-1].pos + 1 + len(cs[-1].args)]) if cs else b""

    @lru_cache(maxsize=None)
    def all_bits(self):
        """Every flag an event writes or a trigger's condition names (any number in a condition list counts)."""
        out = set()
        for e in range(1, len(self.seed.events)):
            for c in self.cmds(e):
                if self._is(c, "event_bit"):
                    out.add(self.arg(c, "bit"))

        def flat(v):
            if isinstance(v, int):
                out.add(abs(v))
            elif isinstance(v, (list, tuple)):
                for x in v:
                    flat(x)
            elif isinstance(v, dict):
                for x in v.values():
                    flat(x)
        for row in self.entries.values():
            for conds, _ev in row.get("cases", []):
                flat(conds)
        return frozenset(out)

    @lru_cache(maxsize=None)
    def written_bits(self):
        """The flags that can be set at all: a new game's own (the package's init_bits) and those an event sets; None
        when the package doesn't say what a new game starts with."""
        init = self.seed.pkg.get("init_bits")
        if not init:
            return None
        raw = bytes.fromhex(init["hex"])
        out = {init["first"] + 8 * i + b for i, v in enumerate(raw) for b in range(8) if v >> b & 1}
        for e in range(1, len(self.seed.events)):
            out |= {b for b, v in self.effects(e).bits if v}
        return frozenset(out)

    @lru_cache(maxsize=None)
    def new_game_bits(self):
        """The flags a new game starts with (the package's init_bits)."""
        init = self.seed.pkg.get("init_bits") or {"first": 0, "hex": ""}
        return frozenset(init["first"] + 8 * i + b for i, v in enumerate(bytes.fromhex(init["hex"])) for b in range(8) if v >> b & 1)

    def entry_events(self, entry):
        """The events an entry's cases can run."""
        return [ev for _conds, ev in (self.entries.get(str(entry)) or {}).get("cases", []) if isinstance(ev, int) and ev > 0]

    def entry_effects(self, entry):
        """One Effects for every event an entry's cases can run."""
        out = Effects()
        for ev in self.entry_events(entry):
            e = self.effects(ev)
            for k in ("rewards", "battles", "warps", "lines", "bits", "shops", "party", "items", "vehicles",
                      "unsupported", "pr_ops"):
                getattr(out, k).extend(getattr(e, k))
            out.events |= e.events
        row = self.entries.get(str(entry)) or {}
        out.lines.extend(("own", i) for i in row.get("npc_list", []))
        return out

    @lru_cache(maxsize=None)
    def roots(self):
        """{entry: [why]}: the entries the router can start (a routed trigger or NPC of an owned map, an item)."""
        out = {}
        for m, d in self.seed.pkg["maps"].items():
            if int(m) not in self.seed.owned:
                continue
            for r in d.get("rooms", []):
                for kind, x, y, entry in answered(self.seed, r):
                    out.setdefault(entry, []).append(f"{kind} ({x},{y}) of SNES map {m} in {r['name']}")
        for cid, it in (self.seed.pkg.get("item_events") or {}).items():
            out.setdefault(it["entry"], []).append(f"item content {cid}")
        return out

    @lru_cache(maxsize=None)
    def reachable(self):
        """Every event something can start (with the events they call)."""
        out = set()
        for entry in self.roots():
            for ev in self.entry_events(entry):
                out |= self.calls(ev)
        start = (self.seed.pkg.get("start") or {}).get("event")
        if start:
            out |= self.calls(start)
        return frozenset(out)
