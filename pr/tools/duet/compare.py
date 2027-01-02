"""Where the two runs of a route differ, stop by stop.

What the party has and is (gil, items, levels, stats, gear, story flags ...) is compared as it stands after each stop, and a
difference is told at the stop where it first shows: one that was there before and is the same size is old news. What
happened on the way (the room it ends in, the battles, the lines, the song) is compared for the stop itself.

The duet's file may hold "accepted": [{"stop": "narshe.2" or "*", "what": regex, "why": "..."}]: a difference that is
known and fine. It stays in the report, with its reason, and isn't counted."""
import re
from collections import Counter
from itertools import takewhile, zip_longest

TAKEN = {"got", "took", "found", "received", "obtained"}      # the word of a notice of something taken: each game has its own
SHORT = 10                                                   # ... and it is no more than so many words
WALKED = "others walked into the party"
FAR = 2             # cells the party may stand elsewhere: rooms were redrawn a little here and there
GLIMPSE = 0.5       # seconds: a character shown for less is no part of a scene
STIR = 4                        # cells a scene may walk people on one side only: somebody steps aside


class Difference:
    def __init__(self, stop, what, snes="", pr="", grave=True, of=None):
        self.stop, self.what, self.snes, self.pr, self.grave, self.why = stop, what, snes, pr, grave, None
        self.of = of                                            # what it is one of several of: a character, what came right

    def __str__(self):
        both = f": SNES {self.snes}, port {self.pr}" if self.snes != "" or self.pr != "" else ""
        return self.what + both + (f" (accepted: {self.why})" if self.why else "")


def fold(found):
    """The differences with those of one character (or those that are gone again) told together, in one."""
    out, groups = [], {}
    for d in found:
        if d.of is None:
            out.append(d)
            continue
        at = groups.get((d.of, d.grave, d.why))
        if at is None:
            at = groups[(d.of, d.grave, d.why)] = Difference(d.stop, d.of + ": ", grave=d.grave)
            at.why, at.parts = d.why, []
            out.append(at)
        at.parts.append(str(Difference(d.stop, d.what.removeprefix(d.of).strip(), d.snes, d.pr)))
        at.what = f"{d.of}: " + "; ".join(at.parts)
    return out


def away(ids, k, snes):
    """Whether a fact is of a character the SNES game doesn't have now: nothing to tell about, and nothing has come right."""
    return k.startswith("character ") and not any(x.startswith(" ".join(k.split()[:2]) + " ") for x in ids.facts(snes))


def state(ids, snes, pr):
    """{what: (SNES, port)} of what differs between two states."""
    a, b = ids.facts(snes), ids.pr_facts(pr, ids.strangers(snes))
    here = {k.rsplit(" ", 1)[0] for k in a if k.startswith("character") and k.endswith(" level")}
    out = {}
    for k in sorted({*a, *b}):
        if k.startswith("character ") and " ".join(k.split()[:2]) not in here:
            continue
        none = 0 if k.startswith("item ") or " spell " in k else None
        x, y = a.get(k, none), b.get(k, none)
        if x != y:
            out[k] = (x, y)
    return out


def size(pair):
    """What a difference is, for telling whether it is still the same one: numbers by how far apart they are."""
    x, y = pair
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)  # noqa: E731
    return y - x if number(x) and number(y) else pair


def roams(snes, pr):
    """Whether both parties stand beside the person of the stop, wherever that one had walked to."""
    where = next((x[1:] for x in snes["log"] if x[0] == "person"), None)
    there = next((m.groups() for x in pr["lines"] if (m := re.fullmatch(r"[en]\d+ at (\d+),(\d+) is nearest", x))), None)
    beside = lambda a, b: max(abs(int(p) - int(q)) for p, q in zip(a, b)) <= FAR  # noqa: E731
    return bool(where and there) and beside(where, snes["at"][1:]) and beside(there, pr["after"]["cell"])


def happened(ids, stop, snes, pr, loose=False):
    """[Difference] of the stop itself."""
    out = []
    add = lambda *a, **k: out.append(Difference(stop, *a, **k))  # noqa: E731
    if pr["how"] == "failed":
        add("the stop can't be played on the port: " + pr["lines"][0])
        return out                                              # (what it would have done is no news)
    after = pr.get("after")
    if after:
        room, off = ids.same_place(snes["at"], after["map"], after["cell"])
        if not room:
            add("the party ends in another room", f"map {snes['at'][0]} at {snes['at'][1]},{snes['at'][2]}",
                f"{ids.names.get(after['map'], after['map'])} at {after['cell'][0]},{after['cell'][1]}")
        elif max(map(abs, off)) > FAR and not roams(snes, pr):
            add(f"the party stands {off[0]:+d},{off[1]:+d} cells off")
    # (what a poisoned party loses with each step is no answer)
    changed = {k: v for k, v in (snes.get("change") or {}).items() if v and not (k == "characters" and all(set(c) == {"hp"} for c in v.values()))}
    if changed.keys() == {"flags"} and not any(ids.tied(b) for bits in changed["flags"].values() for b in bits):
        changed = {}                                            # (a hatch left open: the remaster has no flag for it)
    if "stepped, nothing answers" in pr["lines"] and (any(x[0] != "song" for x in snes["log"]) or changed):
        add("the step sets nothing off on the port, and something on the SNES (another cell there? port=c<x>,<y>)")
    # (a battle of nobody with a name is a scene drawn as one: the other game may have it in a room)
    battles = [x for x in snes["log"] if x[0] == "battle" and ids.battle(x[2])]
    fought = [ids.battle(x[2]) for x in battles]
    fights = [f for f in pr.get("fights") or [] if ids.pr_battle(f)]
    seen = [ids.pr_battle(f) for f in fights]
    # (who walks into the party on the way, and how often, is chance on both: what counts is the stop's own)
    came = snes.get("came", 0) if loose else 0
    # (monsters that come in waves until a clock runs out: as many as the clock lets come)
    waves = lambda a, b, f: a == b or len(f.get("forms") or []) > 1 and set(a) == set(b)  # noqa: E731
    held = [ids.held_back(x[1], x[2]) for x in battles]
    # (monsters somebody calls in when a fight goes on: a quick one on either side ends without them)
    def late(a, b, back):
        a, b = Counter(a), Counter(b)
        return a - Counter(back) <= b <= a
    if len(fought) == len(seen) and fought != seen and any(held) and all(map(late, fought, seen, held)):
        add("some monsters were called in on one side only: the fight was shorter on the other", fought, seen, grave=False)
        seen = fought
    if len(fought) == len(seen) and all(map(waves, fought, seen, fights)):
        seen = fought
    if fought != seen and not (came and seen[-len(fought[came:]):] == fought[came:]):
        add("the battles differ", fought, seen)
    elif fought != seen:
        add(WALKED, fought[:came], seen[:len(seen) - len(fought) + came], grave=False)
    for n, f in enumerate(fights, 1):
        if f["over"] and f["end"] != "Win":                             # (forced: its own scene ended it; held: one that began as the stop was over)
            add(f"battle {f['party']} ended {f['end']}", grave=not (f["end"].startswith("Forced") or f["end"] == "Held" and n == len(fights)))
    # (a choice's options may show as a line of the port's: they are its list)
    pr = {**pr, "messages": [k for k in pr.get("messages") or [] if "_c_" not in k]}
    said = [ids.said(x[1] if x[0] == "text" else tuple(x[1:])) for x in snes["log"] if x[0] in ("text", "speech")]
    # (a line the plugin filled in while playing says so itself: a reward's name, a price)
    filled = pr.get("words") or {}
    heard = [ids.words(filled[k]) if k in filled else ids.pr_said(k) for k in pr.get("messages") or []]
    # (a monster says some lines only when a fight goes on for long: one the SNES fight was too short for is no fault)
    chance = [line for k, line in zip(pr.get("messages") or [], heard) if ids.by_monster(k)]
    # (a chest's window isn't a script's: the chest tells. The story sets some without a word)
    found = [["received"]] if any(x.startswith("chest +") for x in pr["lines"]) else []
    unsaid = lambda line, other: line and " " + " ".join(line) + " " not in " " + " ".join(w for x in other for w in x) + " " and overlap(line, other) < 0.9  # noqa: E731
    # (a line the mod left alone has the remaster's own words there: one of the SNES's for one of the port's)
    alone = [ids.said(x[1]) for x in snes["log"] if x[0] == "text" and ids.untouched(x[1]) and not notice(ids.said(x[1]))]
    pairs = list(zip([x for x in alone if unsaid(x, heard)], [x for k, x in zip(pr.get("messages") or [], heard) if ids.remasters(k) and unsaid(x, said)]))
    for a, b in pairs:
        add(f"the mod left the line alone, the remaster has its own words for it: {' '.join(a)[:60]} / {' '.join(b)[:60]}", grave=False)
    said, heard = [x for x in said if x not in [a for a, _ in pairs]], [x for x in heard if x not in [b for _, b in pairs]]
    # (what a monster says is drawn by lot, turn by turn: a line unsaid is no fault where the port's own said something)
    # (... nor where the port has the line, and nothing in its fight called for it: what a crane says to the one spell that stops it)
    taunts = [ids.said(tuple(x[1:])) for x in snes["log"] if x[0] == "speech" and x[1] == "monster"]
    taunts = [x for x in taunts if chance or ids.speaks(x)]
    for mine, other, who in ((said, heard + found, "the port never says"), (heard, said, "only the port says")):
        whole = " " + " ".join(w for line in other for w in line) + " "
        for line in mine:
            if mine is said and line and overlap(line, other) < 0.9 <= overlap(line, ids.drawn()):
                add(f"the game's own code shows it, the text is the same: {' '.join(line)[:60]}", grave=False)
                continue
            if line and " " + " ".join(line) + " " not in whole and overlap(line, other) < 0.9 and \
                    not (notice(line) and any(map(notice, other))):
                add(f"{who}: {' '.join(line)[:140]}", grave=line not in (taunts if mine is said else chance))
    lists = [ids.options(line[1]) for line, x in zip(snes["log"], snes["log"][1:]) if line[0] == "text" and x[0] == "choice"]
    # (a menu whose question has no answers of its own is the remaster's plain "Yes / No")
    plain = [["yes"], ["no"]]
    for mine, theirs in zip(lists, [plain if x.startswith("asked  ") else [ids.pr_said(k) for k in x.split()[1].split("/")] for x in pr["lines"] if x.startswith("asked ")]):
        if sorted(mine) != sorted(theirs):
            add("other answers to choose from", *(" / ".join(" ".join(o) for o in w) for w in (mine, theirs)))
    for mine, theirs in zip_longest([x[2] for x in snes["log"] if x[0] == "shop"],
                                    [x[5:].split() for x in pr["lines"] if x.startswith("shop ")]):
        if mine is None or theirs is None:
            add(f"only {'the port' if mine is None else 'the SNES'} opens a shop")
            continue
        mine, theirs = ids.wares(mine), dict(map(int, x.split(":")) for x in theirs)
        for i in {**mine, **theirs}:
            if mine.get(i) != theirs.get(i):
                add("the shop's " + ids.name(f"item {i}")[5:], *("not sold" if w.get(i) is None else w[i] for w in (mine, theirs)))
        if mine.keys() == theirs.keys() and [*mine] != [*theirs]:
            add("the shop's goods lie in another order", grave=False)
    song = next((x[1] for x in reversed(snes["log"]) if x[0] == "song"), None)
    if song is not None and ids.song(song):
        plays = next((x.split()[1] for x in pr["lines"] if x.startswith("song ")), None)
        if plays is not None and int(plays) != ids.song(song):
            add("another song plays at the end", ids.song(song), plays)
    for what in [*cast(ids, snes, pr), *crowd(snes, pr)]:
        add(*what)
    for x in pr["errors"]:
        add("the port logs an error: " + x)
    taken = next((x for x in pr["lines"] if x.startswith("taken to ")), None)
    if taken:
        add("an earlier stop left the party in another room; the tool took it to the one this stop begins in", grave=False)
    if "way none" in pr["lines"]:
        add("the port's own route search finds no way on foot to it", grave=False)
    return out


def cast(ids, snes, pr):
    """[(what, SNES, port)] of the characters a scene shows beside the party's leader: who is on one side only, and who walks
    on one side only. (Neither a state after the stop nor its lines tell of a party that splits up and comes together again.)"""
    if "cast" not in snes or "before" not in pr:
        return []                                               # (a tape or a build from before somebody looked)
    mine = {ids.actor(snes["state"], int(i)): (c[0] / 60, c[1], c[3]) for i, c in snes["cast"].items()}
    theirs = {int(i): (c[0], c[1], c[3]) for i, c in (pr.get("cast") or {}).items()}
    twice = {int(i) for i, c in (pr.get("cast") or {}).items() if c[4] >= GLIMPSE}
    # (whoever leads on one side alone is no stranger on the other: the leader is on no list)
    leaders = {(x.get("party") or [None])[0] for x in (pr["before"], pr.get("after") or {})}
    shown = lambda c: f"shown {c[0]:.1f} s, walks {c[1]} cells" if c else "not shown"  # noqa: E731
    out = []
    for i in sorted({*mine, *theirs}):
        a, b = (c if c and c[0] >= GLIMPSE else None for c in (mine.get(i), theirs.get(i)))
        who = ids.name(f"character {i}")
        if i in twice:
            out.append((f"{who} is on the screen twice, as the leader and beside them", "", shown(theirs[i])))
        elif bool(a) != bool(b) and i not in leaders:
            out.append((f"{who} takes part in the scene on one side only", shown(a), shown(b)))
        elif a and b and (a[1] > FAR) != (b[1] > FAR) and abs(a[1] - b[1]) > FAR:
            out.append((f"{who} walks in the scene on one side only", shown(a), shown(b)))
    return out


def crowd(snes, pr):
    """[(what, SNES, port)] when a scene walks the room's own people about on one side only, or the leader."""
    a, b = snes.get("crowd"), pr.get("crowd")
    if a is None or b is None:
        return []
    out = []
    if bool(a["people"][1] > STIR) != bool(b["people"][1] > STIR) and min(a["people"][1], b["people"][1]) <= FAR:
        out.append(("the scene walks the room's people about on one side only", *("{} of them, {} cells".format(*x["people"]) for x in (a, b))))
    if bool(a["leader"] > STIR) != bool(b["leader"] > STIR) and min(a["leader"], b["leader"]) <= FAR:
        out.append(("the scene walks the party's leader on one side only", *(f"{x['leader']} cells" for x in (a, b))))
    return out


def notice(line):
    """Whether a line only says that something was taken (what, the picture tells)."""
    return bool(TAKEN & {*line}) and len(line) <= SHORT


def overlap(line, others):
    """The share of a line's words some other line has, in their order."""
    import difflib
    best = 0.0
    for o in others:
        m = difflib.SequenceMatcher(None, line, o, autojunk=False)
        best = max(best, sum(b.size for b in m.get_matching_blocks()) / max(len(line), 1))
    return best


def earned(k, now):
    """Whether fights pay the fact: money, and somebody's experience with what a level brings."""
    who = re.match(r"character \d+ ", k)
    return k == "gil" or bool(who) and f"{who.group()}exp" in now and bool(re.search(r" (exp|level|max_hp|max_mp|spell \d+)$", k))


def raised(k, old, pair, fought=False):
    """Whether a stop moved somebody's level on one side alone: the story's doing, never chance's (a character who joins
    at the party's average may differ by a level or two where the averages do; fights on the way pay a few more)."""
    return k.endswith(" level") and abs(size(pair) - (size(old[k]) if k in old else 0)) > (5 if fought else 2)


def person(ids, k, first=""):
    """Whose a fact is, by name; None when it is nobody's."""
    return first + ids.name(" ".join(k.split()[:2])) if k.startswith("character ") else None


def together(first, more):
    """The record of stops the port played in one go, as if they were one."""
    for rec in more:
        if rec:
            first = {**first, "at": rec["at"], "state": rec["state"], "log": [*first["log"], *rec["log"]], "came": first.get("came", 0) + rec.get("came", 0),
                     "change": {**(first.get("change") or {}), **(rec.get("change") or {})}}
    return first


def run(ids, route, tapes, seen, accepted=()):
    """-> [(stop, record on tape, record of the port, [Difference])] of every stop both games played."""
    out, old, begun, shut, been = [], {}, False, [set(), set()], set()       # been: what the SNES has had on
    luck = False    # whether chance gave one side more fights than the other: what they paid differs from there on
    kept = lambda k, v: k in been and v == (False, True) and ids.stays(k)  # noqa: E731
    for leg in route.legs:
        tape = tapes.get(leg.id)
        if tape is None:
            break
        for n, stop in enumerate(leg.stops):
            snes, pr = tape["stops"].get(stop.id), seen.get(stop.id)
            if "with" in stop.options:
                continue
            snes = snes and together(snes, [tape["stops"].get(s.id) for s in takewhile(lambda s: "with" in s.options, leg.stops[n + 1:])])
            if snes is not None:
                been |= {k for k, v in ids.facts(snes["state"]).items() if v is True}
            if snes is None or pr is None:
                continue
            if begun and pr.get("before") and not ids.same_place(snes["from"], pr["before"]["map"], pr["before"]["cell"])[0]:
                # (it took another way before: what it does here says nothing)
                out.append((stop, snes, pr, [Difference(stop.id, "not compared: the party isn't in the room the stop begins in", grave=False)]))
                continue
            found = happened(ids, stop.id, snes, pr, "loose" in stop.options)
            luck = luck or any(d.what == WALKED for d in found)
            if not begun and pr.get("before"):
                # (how the two games start: told once, before the first stop)
                begun, was = True, tape["start"] if stop is leg.stops[0] else None
                old = {k: v for k, v in state(ids, was, pr["before"]).items() if k != "chests opened" and not kept(k, v)} if was else {}
                shut = [set(s.get("chests", ())) for s in (was or snes["state"], pr["before"])]
                found = [Difference(stop.id, "at the start: " + ids.name(k), *v, of=person(ids, k, "at the start: ")) for k, v in old.items()] + found
            if pr.get("after") and pr["how"] != "failed":
                # (a chest counts from where the two began: each game has bits of its own among them)
                now = state(ids, *({**s, "chests": sorted(set(s.get("chests", ())) - b)} for s, b in zip((snes["state"], pr["after"]), shut)))
                now = {k: v for k, v in now.items() if not kept(k, v)}
                now.update({k: v for k, v in old.items() if away(ids, k, snes["state"])})
                quiet = not pr.get("fights") and not any(x[0] == "battle" for x in snes["log"])
                for k, pair in now.items():
                    if k not in old or size(old[k]) != size(pair):
                        by_luck = luck and earned(k, now) and not raised(k, old, pair, not quiet)
                        found.append(Difference(stop.id, ids.name(k), *pair, grave=not by_luck, of="by the fights that came by chance" if by_luck else person(ids, k)))
                found += [Difference(stop.id, ids.name(k), grave=False, of="the same again") for k in old if k not in now]
                old = now
            for d in found:
                d.why = next((a["why"] for a in accepted if a.get("stop", "*") in ("*", stop.id, leg.id) and re.search(a["what"], str(d))), None)
            out.append((stop, snes, pr, fold(found)))
    return out


def text(rows):
    """(the report, how many differences count)."""
    out, bad = [], 0
    for stop, _, _, found in rows:
        count = [d for d in found if d.grave and not d.why]
        bad += len(count)
        out.append(f"{stop.id} {stop.line}: " + (f"{len(count)} difference{'s' * (len(count) != 1)}" if count else "same"))
        out += [f"    {'' if d.grave and not d.why else '. '}{d}" for d in found]
    return "\n".join(out), bad
