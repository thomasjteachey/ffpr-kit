"""What a port's Track pages need to know of its events (port_ff5.write_track), read from the event package itself, so it
is what the game will run: which story bits show a reward slot taken."""
from collections import defaultdict

import ff5_events as EV

SIZES = {"b": 1, "w": 2, "e": 2, "a": 3}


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
    a mod's events that hand out another check's reward (which one is the seed's choice), so they take no check."""

    def __init__(self, pkg, dl, copies=()):
        code = __import__("base64").b64decode(pkg["code"])
        self.bits, self.slots, self.copies = defaultdict(set), defaultdict(set), []
        for e in range(1, len(pkg["events"])):
            for pos, op, _n in EV.walk(code, pkg["events"][e], dl):
                row = dl["ops"].get(f"{op:02X}")
                if not row:
                    continue
                if row["prim"] == "event_bit":
                    self.bits[e].add((arg(code, pos, row, "bit"), not row["name"].endswith("clear")))
                elif row["name"] == "reward" and e in copies:
                    self.copies.append(pos)
                elif row["name"] == "reward":
                    self.slots[arg(code, pos, row, "slot")].add(e)
                else:
                    self.bits[e] |= {(b, bool(on)) for b, on in (pkg["pr_ops"].get(str(pos)) or {}).get("bits", [])}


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
