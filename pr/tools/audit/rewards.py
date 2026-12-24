"""Can the player get every reward the seed placed, once?

A mod's reward command gives slot N of the seed's reward table. The port gives a slot one of two ways (the kit's
port_rewards and port_events): the mod's own event, run by the event VM with the reward command turned into PR
commands (the package's pr_ops at that command), or the remaster's own script where vanilla gave a reward there, with
the seed's reward written over the vanilla one. So for each slot of the seed (port_report.json: the porter's own
reading of the table):

  unobtainable   no event a trigger can start gives it and no script of the remaster's was edited for it: the check
                 gives nothing (or vanilla's reward)
  no-command     an event that can start reaches the reward command, but the port has no PR command for it there
  twice          a reachable event gives it, and a script of the remaster's that was edited to give the same
                 still runs too (the native audit's live, port-edited scripts: run that audit first)
  unplaced       the porter's own skip list names it (kept as information beside the verdicts above)
"""
import re
from collections import defaultdict

from .events import Events
from .model import finding

AUDIT = "rewards"
SKIP = re.compile(r"reward slot (\d+) \(event (\d+)\): (.*)")


def run(seed):
    slots = seed.report.get("slots") or []
    if not slots:
        return []
    ev = Events(seed)
    reach = ev.reachable()
    pr_ops = seed.pkg.get("pr_ops", {})
    gives = defaultdict(list)                   # slot -> [(event, pos, reachable, ops)]
    for e in range(1, len(seed.events)):
        for c in ev.cmds(e):
            if c.op == ev.reward_op and c.args:
                row = pr_ops.get(str(c.pos)) or {}
                gives[ev.arg(c, "slot")].append((e, c.pos, e in reach, row.get("ops") or [], row.get("bits") or []))
    skipped = {}
    for line in (seed.report.get("report") or {}).get("skipped", []):
        m = SKIP.match(line)
        if m:
            skipped[int(m.group(1))] = m.group(3)
    out = []
    for s in slots:
        n = s["n"]
        what = f"reward slot {n} ({s['kind']} {s['value']}; the mod's event {', '.join(str(e) for e in s['events'][:3])})"
        o = s.get("original") or {}
        vanilla = (o.get("kind"), o.get("id")) == (s["kind"], s["value"])
        native = bool(o) and "kind" in o and n not in skipped and not vanilla     # the remaster's script was edited
        live = [g for g in gives.get(n, []) if g[2]]
        nothing = s["kind"] == "gil" and not s["value"]       # the seed put no reward in the slot: no command to miss
        if live and not nothing and not any(g[3] or g[4] for g in live):
            out.append(finding(AUDIT, "no-command", f"slot:{n}", "high",
                               f"{what}: event {live[0][0]} reaches the reward command but the port has no PR command "
                               f"for it there", slot=n, events=[g[0] for g in live]))
        if live and native:
            # twice only when the edited script still runs too (the native audit's live, port-edited scripts)
            mine = {(o.get("mnemonic"), (o.get("operands", {}).get("iValues") or [None])[0]) if o.get("mnemonic") == "GetItem"
                    else (o.get("mnemonic"), next((x for x in o.get("operands", {}).get("sValues") or [] if x), None))
                    for g in live for o in g[3]}
            both = mine & seed.shared.get("native_gives", set())
            if both:
                out.append(finding(AUDIT, "twice", f"slot:{n}", "high",
                                   f"{what}: event {live[0][0]} gives it on the VM, and a script of the remaster's the "
                                   f"port edited to give the same ({sorted(both, key=str)[0]}) still runs from an "
                                   f"object no trigger is tied to", slot=n, events=[g[0] for g in live]))
        if not live and not native and not vanilla:
            why = skipped.get(n) or ("its events are not ones a trigger can start" if gives.get(n) else
                                     "no event holds its reward command")
            out.append(finding(AUDIT, "unobtainable", f"slot:{n}", "high",
                               f"{what}: nothing the player can do gives it ({why})", slot=n,
                               events=[g[0] for g in gives.get(n, [])][:6], kind=s["kind"]))
        elif n in skipped:
            out.append(finding(AUDIT, "unplaced", f"slot:{n}", "info",
                               f"{what}: not written into a script of the remaster's ({skipped[n]}); the VM's event "
                               f"gives it", slot=n))
    return out
