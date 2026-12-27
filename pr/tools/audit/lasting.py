"""What the player can walk away with: a state an event leaves behind it that only a later event takes back.

A story often sets something for one stretch and undoes it at the stretch's end: two of the party stay behind, a clock
runs, the airship is taken away, the party isn't drawn. That is safe only while the undo is the one way on, and a state
carried out of its stretch is where most of a randomizer port's bugs came from. So for every event that leaves one
(left.py's states, after the port's own run of it) this follows the player from where the event ends, through the maps'
exits and the events that don't undo it, and asks whether they can get outside (to a world map) with it:

  walk    by an exit, or an event that leads out and undoes nothing
  spell   the Warp spell, on a map where it works
  item    an item whose use runs an event (the package's "item_events"), on a map that doesn't refuse it

A stretch the player can leave in the port and not on the SNES is a finding (high): the remaster lets the spell work on a
map of it, and the SNES has no way out at all. Where the SNES has one too it is said (info): the mod's own doing, the same
in both. An event that ends outside already has nothing to get out of: that the port leaves what the SNES leaves is the
comparison's to say (compare.py).

It reads high: an event may need flags the player hasn't, an exit may be behind a wall. So "no way out" is sure, and a way
out is a place to look at.

The rule is the same for every event-VM port; the game answers for its maps through its Facts: outside(m), spell(m) ->
(on the SNES, in the port) and place names.
"""
from . import left
from .events import Events
from .model import finding

AUDIT = "lasting"


def held(before, after):
    """{kind: what} an event left of what lasts: `before` and `after` are its states (left.KINDS)."""
    out = {}
    if len(after["party"]) < len(before["party"]):
        out["party"] = before["party"] - after["party"]
    if gone := {v for v in before["vehicles"] if v not in after["vehicles"]} if not after["riding"] else None:
        out["vehicles"] = gone
    if after["timer"] and after["timer"] != before["timer"]:
        out["timer"] = after["timer"]
    for kind in ("hidden", "dark"):
        if after[kind] and not before[kind]:
            out[kind] = True
    return out


def undone(kind, after, now):
    """Whether `now`, the state after another event, has taken back what `after` left."""
    if kind == "party":
        return len(now["party"]) > len(after["party"])
    if kind == "vehicles":
        return bool(now["riding"]) or any(v not in after["vehicles"] for v in now["vehicles"])
    if kind == "timer":
        return now["timer"] != after["timer"]
    return not now[kind]


class Stretch:
    """The maps a player can be on from where an event ended until an undo, and the ways out of them."""

    def __init__(self, ways, runs, facts):
        """runs: {event: the port's acts} (compare.vm_records) of the events something can start."""
        self.ways, self.runs, self.facts = ways, runs, facts
        self.items = [(int(c), it) for c, it in (ways.seed.pkg.get("item_events") or {}).items()]

    def events(self, m):
        """The events the triggers and people of map m can start."""
        d = self.ways.maps.get(m) or {}
        return {e for entry in [t[2] for t in d.get("tiles", [])] + [n[3] for n in d.get("npcs", [])]
                for e in self.ways.ev.entry_events(entry)}

    def follow(self, event, kind, after):
        """({map: how the player got there}, {event: the map} that undo it, [(map, how)] outside)."""
        reach, undo, out, todo = {after["map"]: f"event {event} ends there"}, {}, [], [after["map"]]

        def go(m, how):
            if self.facts.outside(m):
                out.append((m, how))
            elif m not in reach:
                reach[m] = how
                todo.append(m)
        while todo:
            m = todo.pop(0)
            for x, y, to, *_ in self.ways.exits.get(m, ()):
                go(to, f"the exit of SNES map {m} at ({x},{y})")
            for e in sorted(self.events(m) - {event}):
                if (acts := self.runs.get(e)) is None:
                    continue
                now = left.play(dict(after, map=m), acts, self.facts)
                if undone(kind, after, now):
                    undo[e] = m
                elif not now["over"] and now["map"] != m:
                    go(now["map"], f"event {e} from SNES map {m}")
        return reach, undo, out

    def by_item(self, kind, after, reach):
        """[(content, [maps])]: the items whose event takes the player off some of these maps with the state still on."""
        out = []
        for content, it in self.items:
            for e in self.ways.ev.entry_events(it["entry"]):
                acts = self.runs.get(e)
                if acts is None or undone(kind, after, left.play(after, acts, self.facts)):
                    continue
                if maps := sorted(set(reach) - set(it.get("deny_snes_maps", []))):
                    out.append((content, maps))
        return out


def run(seed, facts, runs, states, key=None):
    """[finding]. runs: {event: acts}; states: {event: (before, after)}, the port's; key: an event's name in the
    baseline (compare.py's, a digest of its bytes)."""
    from .rooms import Ways         # here: rooms takes the walker's conditions, and the walker the comparison's jobs
    ways, out = Ways(seed), []
    walk = Stretch(ways, runs, facts)
    few = lambda rows, n=6: ", ".join(map(str, rows[:n])) + " ..." * (len(rows) > n)         # noqa: E731
    for e, (before, after) in sorted(states.items()):
        if after["over"] or facts.outside(after["map"]):
            continue
        for kind, what in sorted(held(before, after).items()):
            reach, undo, outside = walk.follow(e, kind, after)
            if not undo and kind in ("party", "vehicles"):
                continue            # nothing near takes it back: the story moved on (Galuf's end), it isn't a stretch
            spell = {m: facts.spell(m) for m in reach}
            ours = sorted(m for m, (snes, port) in spell.items() if port and not snes)
            both = sorted(m for m, (snes, port) in spell.items() if port and snes)
            items = walk.by_item(kind, after, reach)
            says = f"event {e} on {seed.place(after['map'])} leaves {facts.held(kind, what)}; " + \
                   (f"event {few(sorted(undo))} takes it back" if undo else "no event near takes it back")
            name = f"{kind}:{key(e) if key else e}"
            known = ([f"by {outside[0][1]}"] if outside else []) + \
                    ([f"by the Warp spell on SNES map {few(both)}"] if both else []) + \
                    [f"by item content {c} on SNES map {few(maps)}" for c, maps in items]
            if known:
                out.append(finding(AUDIT, "as-snes", name, "info", f"{says}. The player can get out with it "
                                   f"{', '.join(known)}, as on the SNES", event=e, undo=sorted(undo), maps=sorted(reach)))
            elif ours:
                out.append(finding(AUDIT, "way-out", name, "high",
                                   f"{says}. In the port the player can get out with it by the Warp spell on SNES map "
                                   f"{few(ours)}; the SNES refuses the spell there and has no other way out",
                                   event=e, undo=sorted(undo), maps=ours))
    return out
