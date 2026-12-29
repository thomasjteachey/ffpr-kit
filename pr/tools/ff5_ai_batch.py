"""FF V's monster scripts played in the game, both sides of the battle rules: a batch for the workshop's runner
(docs/ff5-monster-ai.md).

    python tools/ff5_ai_batch.py batch PORT DLL OUT.json [--monster SNES ...] [--pr N]
    python tools/ff5_ai_batch.py ends PORT DLL OUT.json [--party N ...]
    python tools/ff5_ai_batch.py own DLL OUT.json PORT [PORT ...]
    python tools/ff5_ai_batch.py read LOG

batch  PORT: a port folder with a snes_ai.json; DLL: a plugin with the kit's harness. The fewest battles whose monsters use
       every kind of command and condition their scripts have (or --monster's), each fought under the SNES rules by a weak
       party that nobody lets fall, then finished off so the last words are heard; the first --pr of them once more right
       after, under the remaster's rules, where no SNES script may run (so the rules change between battles both ways).
ends   the battles whose monsters stand at their last point until a script ends the fight, under the SNES rules and to
       that end, by a strong party's own blows: nothing else brings a monster down.
own    each PORT by the rules its own combat.json asks for, nothing forced: under the SNES rules its battles run the SNES
       scripts and the SNES arithmetic answers, under the remaster's neither does anything.
read   that run's log: every act the scripts planned, and whether the game took it (in its order, at its targets).
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ff5_ai as A  # noqa: E402
from audit.walker import REQFILE  # noqa: E402

START = ["titlesettle", "until host: hosting 90 check snesev host every 2", "newgame",
         r"until \[snesev\] start: New Game on map \d+ 120 check logfile",
         "until (naming: entered|unknown command) 120 check naming Butz every 2",
         "until (naming: closed|unknown command) 40 check naming every 2 repeat press action",
         "until done: 150 check snesev status every 2 repeat press action",
         r"until scene field; map \d+;(?!.*title window) 90 every 2 repeat press action", "sleep 3", "skipmsg on",
         "keepalive on", "fixture join 2 3 4", "fixture level party 20", "fixture heal", "fast on", "keepalive fit",
         "combat status", "snesai status", "snesai verbose on"]
BACK = ["until scene field 90 every 1 repeat press action", "sleep 2"]
FAIL = r"no such unit|error: no command|error: battle|Exception|\[Error|\[snesai\] (?:error|snesai-)"


def features(dialect):
    """{SNES monster: what its script uses, as words}"""
    out = {}
    for m, s in dialect["scripts"].items():
        mine = out.setdefault(int(m), set())
        for part, sets in s.items():
            for c, a in sets:
                conds = [x for x in A.conditions(bytes.fromhex(c)) if x[0] < 0x13]
                where = "fall" if any(x[0] == 0x0F for x in conds) else {"t": "turn", "r": "reaction"}[part]
                mine |= {f"condition {x[0]:02X}" for x in conds}
                mine |= {f"{where} {k if isinstance(k, str) else format(k, '02X')}" for k, _ in A.commands(bytes.fromhex(a))}
    return out


def pick(dialect, wanted=None):
    """[(PR party, its monsters, what they bring)]: parties until every feature (or every monster wanted) has one"""
    has = features(dialect)
    parties = {int(p): sorted({m for m in members if m >= 0 and m in has}) for p, (members, _) in dialect["formations"].items()}
    brings = {p: {m for m in ms if m in wanted} if wanted else set().union(*(has[m] for m in ms)) if ms else set() for p, ms in parties.items()}
    left, out = set().union(*brings.values()), []
    while left:
        p = max(sorted(brings), key=lambda q: (len(brings[q] & left), -len(parties[q])))
        out.append((p, parties[p], sorted(brings[p] & left, key=str)))
        left -= brings[p]
    return out


def run(name, port, dll, asks, undo=True):
    port = os.path.abspath(port).replace("\\", "/")
    out = {"name": name, "kind": "kit", "game": "ff5", "graphics": False, "reuse": False, "minutes": 5 + 2 * len(asks), "reqfile": REQFILE,
           "setup": [["python", "tools/ff5_port_check.py", "setup", port, os.path.abspath(dll).replace("\\", "/")]], "requests": asks}
    return {**out, "undo": [["python", "tools/ff5_port_check.py", "undo", port]]} if undo else out


def start():
    return {"id": "start", "from": "the port's New Game, past its opening", "steps": START, "keep_going": False, "pass": [r"snesai: .*ff5"], "fail": FAIL}


def fight(party, rules, *asked, weak=False):
    """one battle: a weak party that nobody lets fall, then the monsters are finished off, so the last words are heard
    (weak: monsters of the first fields, who'd fall before their first turn)"""
    return [f"combat {rules}", "fixture heal", "snesai clear", "ledger clear", f"battle {party}", "until battle phase Play 60", "units",
            *(["unithp e0 9999"] if weak else []), "snesai auto",
            "sleep 14", "snesai auto", "sleep 10", "snesai status", "snesai last", "units", "snesai auto", "finishfight 1", "sleep 6", "finishfight 1", "sleep 4",
            "snesai status", "snesai last", *asked, "ledger 40", "endfight", *BACK]


SCRIPTS, NO_SCRIPT = [r"\[snesai\] (?:turn|counter|fall) ", r"\[snesai\] act "], [r"snesai: .*turns 0, counters 0, falls 0, acts 0"]
ANY_SCRIPT = r"|\[snesai\] (?:turn|counter|fall|act) "


def batch(port, dll, wanted=None, pr=3, name="cd-snes-ai"):
    with open(os.path.join(port, "snes_ai.json"), encoding="utf-8") as f:
        dialect = json.load(f)["dialect"]
    fights = pick(dialect, wanted)
    asks = [start()]
    for i, (p, ms, why) in enumerate(fights):
        asks.append({"id": f"snes-{p}", "from": f"monsters {ms}: {', '.join(map(str, why))}", "steps": fight(p, "snes", weak=max(ms) < 0x20),
                     "pass": SCRIPTS, "fail": FAIL, "keep_going": True})
        if i < pr:
            asks.append({"id": f"pr-{p}", "from": f"monsters {ms} under the remaster's rules", "steps": fight(p, "pr"),
                         "pass": NO_SCRIPT, "fail": FAIL + ANY_SCRIPT, "keep_going": True})
    return {"name": name, "mod": "none", "about": "FF V's monster scripts under the SNES rules, and none of them under the remaster's",
            "runs": [run(name, port, dll, asks)]}


# the parties with a monster that stands at its last point until its SNES script ends the battle (monster flag 18): 295,
# 300, 315, Gilgamesh 373 -> 334, 357 and 369
BY_SCRIPT = (448, 452, 465, 473, 478, 502)
# four of level 99, a Ragnarok and the best gear each (FF V content ids: 93 Ragnarok, 239 Crystal Armor, 203 Ribbon)
STRONG = ["fixture job party 1", "fixture level party 99", "fixture give 93 4 239 4 203 4", "fixture optimize party", "fixture heal"]


def end_attacks(party):
    # Auto keeps hitting the first living enemy. Use the Attack menu to change targets, with every enemy at real HP.
    aim = "every 0.8 repeat press action ; press left ; press action"
    win = "until (battle phase Win|scene field) 400"
    auto = f"{win} every 6 repeat snesai auto"
    if party == 448:  # a hole stays at 1 HP while the Sandworm lives
        return ["autobattle off", f"{win} {aim}"]
    if party == 502:
        # Necrophobe stands before the last two Barriers. Aim by hand only for those two: leaving the targeting
        # menu open in the second phase (477) can select Gilgamesh as he leaves the battle.
        return [r"until monster 386 0/\d+, monster 386 0/ 90 every 1", "autobattle off",
                f"until monster 477 240 {aim}", "snesai auto", auto]
    return [auto]


def ends(port, dll, parties=BY_SCRIPT, name="cd-snes-ends"):
    """such battles to their real end: nothing but the party's blows and the scripts. (Until 2026-12-28 the
    harness brought the monsters down again and again, and that ended Gilgamesh's fight, which his script never did)"""
    asks = [start()]
    asks[0]["steps"] = [*asks[0]["steps"], *STRONG]
    for p in parties:
        asks.append({"id": f"ends-{p}", "from": f"party {p} ends by its own scripts", "pass": SCRIPTS, "fail": FAIL, "keep_going": True, "turbo": 4,
                     "steps": ["combat snes", "fixture heal", "snesai clear", f"battle {p}", "until battle phase Play 60", "units", "snesai auto",
                               *end_attacks(p), "snesai status", "snesai last", *BACK]})
    return {"name": name, "mod": "none", "about": "FF V's battles that only a script ends, under the SNES rules", "runs": [run(name, port, dll, asks)]}


def own(ports, dll, parties=(473, 133), name="cd-own-rules"):
    """parties: Gilgamesh, who takes another form and speaks (a boss), and a field battle"""
    runs = []
    for port in ports:
        with open(os.path.join(port, "combat.json"), encoding="utf-8") as f:
            snes = json.load(f)["rules"] == "snes"
        side, asks = "snes" if snes else "pr", [start()]
        for p in parties:
            asks.append({"id": f"{side}-own-{p}", "from": f"{os.path.basename(os.path.abspath(port))} says {side}: party {p}",
                         "steps": fight(p, "port", "combat status", "snesrules"), "keep_going": True,
                         "pass": SCRIPTS + [r"snesrules: SNES rules .*blows \d+"] if snes else NO_SCRIPT + [r"snesrules: PR rules .*no blow yet"],
                         "fail": FAIL if snes else FAIL + ANY_SCRIPT})
        runs.append(run(f"{name}-{side}", port, dll, asks))
    return {"name": name, "mod": "none", "about": "each seed by the battle rules it asks for itself", "runs": runs}


PLAN = re.compile(r"\[snesai\] (turn|counter|fall) (mon\d+\(\d+\)).*? => (.*?)(?: \[[^\]]*\])?$")
ACT = re.compile(r"\[snesai\] act (mon\d+\(\d+\)): (.*?)(, not planned)?$")


def read(path):
    """(acts planned, taken as planned, [the others, as the log has them])"""
    waiting, other, planned, taken = {}, [], 0, 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for n, line in enumerate(f, 1):
            line = line.rstrip()
            if "[snesai] battle:" in line:
                other += [f"never taken: {who} {act} (line {at})" for who, (at, acts) in waiting.items() for act in acts]
                waiting = {}
            elif m := PLAN.search(line):
                kind, who, acts = m.groups()
                acts = [] if acts == "nothing" else acts.split(", ")
                planned += len(acts)
                if acts:
                    other += [f"never taken: {who} {act} (line {waiting[who][0]})" for act in (waiting.get(who) or (0, []))[1]]
                    waiting[who] = (n, acts)
            elif m := ACT.search(line):
                who, act, unplanned = m.groups()
                acts = (waiting.get(who) or (0, []))[1]
                if not unplanned and act in acts:
                    acts.remove(act)
                    taken += 1
                else:
                    other.append(f"not planned: {who} {act} (line {n}); waiting: {acts}")
    return planned, taken, other


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("batch")
    b.add_argument("port"); b.add_argument("dll"); b.add_argument("out")
    b.add_argument("--monster", type=int, nargs="+"); b.add_argument("--pr", type=int, default=3); b.add_argument("--name", default="cd-snes-ai")
    e = sub.add_parser("ends")
    e.add_argument("port"); e.add_argument("dll"); e.add_argument("out")
    e.add_argument("--party", type=int, nargs="+", default=BY_SCRIPT); e.add_argument("--name", default="cd-snes-ends")
    o = sub.add_parser("own")
    o.add_argument("dll"); o.add_argument("out"); o.add_argument("ports", nargs="+"); o.add_argument("--name", default="cd-own-rules")
    r = sub.add_parser("read")
    r.add_argument("log")
    a = ap.parse_args(argv)
    if a.cmd == "read":
        planned, taken, other = read(a.log)
        print(f"{taken} acts taken of {planned} planned")
        for x in other:
            print(" ", x)
        return 0
    if a.cmd == "own":
        doc = own(a.ports, a.dll, name=a.name)
    elif a.cmd == "ends":
        doc = ends(a.port, a.dll, a.party, a.name)
    else:
        doc = batch(a.port, a.dll, set(a.monster) if a.monster else None, a.pr, a.name)
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, indent=1)
    for q in (q for r in doc["runs"] for q in r["requests"]):
        print(q["id"], "|", q["from"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
