"""Any mod's dialogue, read from its ROM, as Pixel Remaster story lines (the porter's dialogue step).

    from rom_dialog import build
    out = build(mod_bytes, vanilla_bytes, prefix="MyMod")
    out.story     {PR key: text}      story_mes_en lines (the PR's own timing tags kept)
    out.speakers  {PR key: name}      story_cha_en, for the mod's new lines
    out.index     {dialogue: {...}}   each dialogue's keys, for the event translator
    out.stats     Counter

How:
  * tools/snes_dialog.py finds every dialogue by running the game's own reader (any pointer layout:
    vanilla's or a mod's own) and decodes it in FF3usME's caption form.
  * A dialogue the mod left as vanilla's keeps the PR's translation.
  * A changed dialogue that is still the same scene (the same speakers, or much of the same words)
    goes onto the PR lines dialog_map places on that dialogue number (tools/dialog_place.py, which a
    mod with its own script files uses too).
  * Every other dialogue (the mod's new numbers, and numbers it gave to a scene of its own) gets keys
    of its own, <prefix>_D<number>_<turn>, one per speaker turn, with the speaker's name, so the event
    translator can show it (index: {"keys": [...], "placed": bool, "options": [...]}).
"""
import collections
import json
import os
import re
import sys
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dialog_lint  # noqa: E402
import dialog_place as DP  # noqa: E402
import snes_dialog as D  # noqa: E402

SAME_WORDS = 0.3     # word overlap (Dice) that keeps a changed dialogue on its vanilla scene
TAIL = re.compile(r"((?:<WAIT[0-9a-fA-F]+>|<AUTO_P>|<PRESS>|<P>)+)\s*$")
BREAK = re.compile(r"((?:<WAIT[0-9a-fA-F]+>)?(?:<AUTO_P>|<PRESS>|<P>))(\\n)")
NL = "\\n"           # the message files write a line break as backslash-n


@dataclass
class Result:
    story: dict = field(default_factory=dict)
    speakers: dict = field(default_factory=dict)
    index: dict = field(default_factory=dict)
    stats: collections.Counter = field(default_factory=collections.Counter)
    lint: list = field(default_factory=list)     # tools/dialog_lint.py findings on the placed lines
    boxes: list = field(default_factory=list)    # turns the PR has no box for, and the PR's lines the mod's scenes don't have
    only: dict = field(default_factory=dict)     # {dialogue: character} of the boxes one of the party has to be there for
    parted: list = field(default_factory=list)   # [(line, the next one)] the mod says one or the other of (dialog_boxes.either_or)
    hide: set = field(default_factory=set)       # (dialog_place.Placement.boxes; dialog_boxes.port puts them into the scripts)


def compose(pr, pages):
    """The mod's pages in the PR line's form: its end tags kept, its page break between pages, a
    centered line's rows each centered (a plugin's dialog-text Compose, at port time)."""
    tail, brk = TAIL.search(pr), BREAK.search(pr)
    sep = brk.group(1) + brk.group(2) if brk else "<P>" + NL
    centered = pr.startswith("<CT>")
    parts = []
    for page in pages:
        rows = page.split("\n")
        parts.append(NL.join(("<CT>" + r if centered else r) for r in rows))
    return sep.join(parts) + (tail.group(1) if tail else "")


def unquote(page):
    """Speech a mod writes in quotes (e.g. Wedge: "So, have you heard...") without them, as the PR
    writes it. Only an unbalanced quote at either end, or one pair around the whole page, goes."""
    n = page.count('"')
    if n == 2 and page.startswith('"') and page.endswith('"'):
        return page[1:-1].strip()
    if n % 2:
        if page.startswith('"'):
            return page[1:].lstrip()
        if page.endswith('"'):
            return page[:-1].rstrip()
    return page


def speakers(caption):
    out = []
    for t in DP.turns(caption):
        m = DP.SPEAKER.match(t)
        out.append(m.group(1).strip().lower() if m else "")
    return out


def same_scene(mod_cap, van_cap):
    import dialog_align as DA
    a, b = speakers(mod_cap), speakers(van_cap)
    if a and a == b and any(a):
        return True
    x, y = set(DA.toks(mod_cap)), set(DA.toks(van_cap))
    return 2 * len(x & y) / max(1, len(x) + len(y)) >= SAME_WORDS


def other_lines(van, mod):
    """{dialogue: the one the mod's events show in its place}, every dialogue the mod shows, those it says just where vanilla
    does: a command of the event code that names another line in the mod's ROM than in vanilla's, the same for every place
    vanilla shows the dialogue in. (The remaster's scene still says its own version of the first; the mod's number for it may
    be left over, or say something else.) A scene the mod wrote a few bytes longer or shorter only moved its lines: a dialogue
    the mod still says within MOVED bytes of each of its places is no other line, and counts as said where it was."""
    import event_diff
    import event_layout
    import snes_events as E

    def shown(data):
        rom = event_diff.rom_for("rom", data=data)
        event_layout.grow_code_ranges(rom)
        return {off: ins.args["dlg"] & 0x3FFF for (off, _), ins in E.Program(rom).walk_all().code.items()
                if ins.cls == "dialog" and "dlg" in ins.args}
    was, now = shown(van), shown(mod)
    uses = collections.defaultdict(set)
    for off, d in was.items():
        uses[d].add(now.get(off))
    out = {d: next(iter(to)) for d, to in uses.items() if len(to) == 1 and to != {d} and None not in to}
    kept = {d for d, to in uses.items() if to == {d}}
    moved = moved_lines(was, now, out)
    return {d: to for d, to in out.items() if d not in moved}, set(now.values()), kept | moved


MOVED = 0x80


def moved_lines(was, now, others):
    """The dialogues of others ({dialogue: the one at its place now}) the mod still says near each of their old places.
    was, now: {offset of the command: dialogue}."""
    places, still = collections.defaultdict(list), collections.defaultdict(list)
    for off, d in was.items():
        places[d].append(off)
    for off, d in now.items():
        still[d].append(off)
    return {d for d in others if all(any(abs(a - b) <= MOVED for b in still[d]) for a in places[d])}


def build(mod, van, prefix, placement=None, reviewed=None):
    """placement: a dialog_place.Placement with the mod's own exceptions (None: the kit's line map as it is)."""
    res = Result()
    mod_caps, van_caps = D.captions(mod), D.captions(van)
    st = res.stats
    other, said, kept = other_lines(van, mod)
    other = {d: to for d, to in other.items() if d not in said and max(d, to) < D.COUNT and mod_caps.get(to)}
    mod_caps.update({d: mod_caps[to] for d, to in other.items()})
    st["dialogues the mod's scenes say another line for"] = len(other)
    st["dialogues"] = len(mod_caps)
    same, own = set(), []
    for n, cap in sorted(mod_caps.items()):
        if n < D.COUNT and cap == van_caps.get(n):
            st["kept as vanilla's (the PR's text)"] += 1
        elif n in other or n in kept or n < D.COUNT and same_scene(cap, van_caps.get(n, "")):
            same.add(n)
        else:
            own.append(n)
    place = placement or DP.Placement()
    import dialog_boxes
    st["PR lines for a message the mod says another for"] = len(place.stand_ins(dialog_boxes.replaced(van, mod)))
    same |= {place.dmap[k][0] for k in place.instead}
    own = [n for n in own if n not in same]
    caps = {n: mod_caps[n] for n in same}
    pst = collections.Counter()
    lines = place.lines(caps, pst, dialogues=same)
    lines.update(place.captions(caps, van_caps, kept & same, pst))
    follows = {d: p for d, p in dialog_boxes.inserted(van, mod).items() if d not in {x for x, _ in place.said.values()}}
    res.boxes, res.hide = place.boxes({**{d: mod_caps[d] for d in follows if d in mod_caps}, **caps}, lines,
                                      heard=dialog_boxes.heard(mod) | set(other), follows=follows, asks=dialog_boxes.questions())
    res.only = dialog_boxes.party_only(mod)
    res.parted = place.parted(dialog_boxes.either_or(van, mod))
    for k, (who, page) in dialog_boxes.texts(mod_caps, res.boxes, place.named).items():
        res.story[k], res.speakers[k] = compose("", [unquote(page)]), who
    res.speakers.update(place.plates(caps, lines))
    st["boxes added for turns the PR has none for"] = len(res.boxes)
    options, _ = place.options(caps, pst)
    res.lint = place.lint(lines, reviewed)
    for f in res.lint:
        st[f"dialogue check: {f.kind} {f.level}s"] += 1
    lines.update(options)
    placed_dlg = collections.defaultdict(list)
    for k, (d, *_rest) in place.dmap.items():
        if k in lines:
            placed_dlg[d].append(k)
    for k, pages in lines.items():
        res.story[k] = compose(place.pre[k], [unquote(p) for p in pages])
    silent = place.silent({n: mod_caps[n] for n in kept & same})
    res.lint += dialog_lint.unsaid(silent, reviewed=reviewed, closest=DP.M.closest(silent, place.dmap))
    st["changed, but no line of the PR says it"] = len(silent)
    st["changed, same scene: onto the PR's lines"] = len(placed_dlg)
    st["PR lines given the mod's text"] = len(lines)
    for n in sorted(same - set(placed_dlg)):
        own.append(n)                              # changed, but no PR line took it: its own keys
    for n in sorted(set(own)):
        keys, opts = [], []
        for t, turn in enumerate(DP.turns(mod_caps[n])):
            text = DP.convert(turn)
            if not text:
                continue
            key = f"{prefix}_D{n:04d}_{t:02d}"
            res.story[key] = compose("", [unquote(text)])
            res.speakers[key] = DP.speaker_name(turn)
            keys.append(key)
        for i, o in enumerate(DP.choices(mod_caps[n]) or []):
            key = f"{prefix}_D{n:04d}_c_{i + 1:02d}"
            res.story[key] = o
            res.speakers[key] = ""
            opts.append(key)
        if keys or opts:
            res.index[n] = {"keys": keys, "options": opts, "placed": False}
    for n, ks in placed_dlg.items():
        res.index[n] = {"keys": sorted(ks), "options": [], "placed": True}
    st["the mod's own dialogues: new keys"] = sum(1 for v in res.index.values() if not v["placed"])
    st["new keys"] = sum(len(v["keys"]) + len(v["options"]) for v in res.index.values() if not v["placed"])
    return res


def write_index(res, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"dialogues": {str(n): v for n, v in sorted(res.index.items())}, "stats": dict(res.stats),
                   "lint": dialog_lint.as_json(res.lint)},
                  f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    import ff6snes as S
    import prdata as P
    r = build(S.rom_bytes(sys.argv[1]), S.rom_bytes(P.VANILLA_ROM), sys.argv[2] if len(sys.argv) > 2 else "MOD")
    for k, v in r.stats.items():
        print(f"{k}: {v}")
