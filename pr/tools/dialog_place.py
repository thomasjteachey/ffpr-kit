"""FF VI dialogue text for the remaster's story lines: SNES captions into the PR's text conventions, and each
caption's speaker turns onto the PR lines that say them. For any mod: its captions come from its ROM
(tools/rom_dialog.py) or from its own script files (a mod's dialogue tool), its exceptions as data.

    import dialog_place as DP
    DP.turns(caption), DP.convert(turn), DP.choices(caption), DP.speaker_name(turn)
    place = DP.Placement(turn_overrides={key: [turn, ...]})      # dialog_map's line map, with its corrections
    lines = place.lines(captions, stats)                         # {PR key: [page, ...]}
    findings = place.lint(lines)                                 # tools/dialog_lint.py
    options, extra = place.options(captions, stats)              # the choices' options

Captions are in FF3usME's form (tools/snes_dialog.py writes them so): <EOP> ends a page, <A1> a character's
name, "Name:" a speaker, <C> a choice, <E$hh> a wait, _ an ellipsis.

The PR's conventions: names as (TINA)-style tags, "Name:" prefixes dropped (the PR shows the speaker), pauses
and SNES end codes dropped. Left as the PR has them: lines dialog_map couldn't place, short centered lines,
item messages, speaker names, and the opera's sung lines (voiced: other words wouldn't match the singing).
"""
import collections
import glob
import itertools
import json
import os
import re
import sys
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dialog_map as M  # noqa: E402
import prdata as P  # noqa: E402

NAMES = ["(TINA)", "(ROCK)", "(KAIEN)", "(SHADOW)", "(EDGAR)", "(MASH)", "(CELES)", "(STRAGUS)", "(RELM)",
         "(SETZER)", "(MOG)", "(GAU)", "(GOGO)", "(UMARO)"]
SPEAKER = re.compile(r"^\s*(<A\d+>|[A-Z][A-Za-z0-9.'\- ]{0,16}):(?:\s+|(?=_))")
SPEAKERS = re.compile(r"^\s*<A\d+>(?:\s+<A\d+>)+:\s*")
TURN_SPLIT = re.compile(r"\n(?=\s*(?:<A\d+>|[A-Z][A-Za-z0-9.'\- ]{0,16}):(?:\s|_))")


def turns(caption):
    """A dialogue's speaker turns: its pages (<EOP>), and a page split where a new "Name:" starts."""
    # the battle script writes names in hex (<A$01>): as the field script's <A1>
    caption = re.sub(r"<A\$([0-9A-Fa-f]{2})>", lambda m: f"<A{int(m.group(1), 16)}>", caption)
    out = []
    for page in caption.split("<EOP>"):
        if not page.strip():
            continue
        out += [x for x in TURN_SPLIT.split(page) if x.strip()]
    return out


def convert(turn, mode="plain", centered_width=34):
    """One SNES turn as PR text (None: nothing to show). mode "plain": one paragraph (the PR wraps
    it); "lines": the SNES's line breaks kept, indents dropped (centered narration: the plugin centers
    each line; one long row is wrapped at centered_width); "formatted": line breaks kept, an indented line as the PR's (FULL_SPACE) indent, the
    SNES's waits (<E$hh>) as the PR's <WAIThh> (letters, the opera's lyrics: the PR kept the SNES's
    timing values, so the singing stays with the music)."""
    s = turn
    if "<I>" in s or re.match(r"\s*(Got|Received|Found|Obtained)\b(?=[^.!?]*([\[\x22\d]|magicite))", s):    # (not "Got 'em!")
        return None
    if "<C>" in s:
        s = s.split("<C>")[0]
    s = SPEAKER.sub("", s.strip("\n") if mode == "formatted" else s.strip())
    s = SPEAKERS.sub("", s)   # two speakers at once ("<A$04> <A$01>: *whisper* *whisper*"): the PR's name box shows them
    if re.search(r"[\\{}|^£]|\$(?![0-9A-F]{2}>)", s):
        return None   # SNES button glyphs (a controls tutorial): the PR's own lines show its controls
    s = re.sub(r"<A(\d+)>", lambda m: NAMES[int(m.group(1))] if int(m.group(1)) < len(NAMES) else "", s)
    s = s.replace("<$75>", "♪").replace("<P>", " ")   # <P>: a battle message's pause
    if mode == "formatted":
        s = re.sub(r"<E\$([0-9A-F]{2})[A-E]?>", lambda m: f"<WAIT{m.group(1).lower()}>", s)
        s = s.replace("<D>", "")
    else:
        s = s.replace("<D>", " ")
    s = re.sub(r"<D\d+>|<E\$[0-9A-F]+[A-E]?>|<OP\$[0-9A-F]+>|<\$[0-9A-F]+>", "", s)
    s = s.replace("_", "...")
    s = s.replace("[", '"').replace("]", '"')   # the SNES font shows these as quotation marks
    if mode == "plain":
        s = re.sub(r"\s*\n\s*", " ", s)
        s = re.sub(r" {2,}", " ", s).strip()
    elif mode == "lines":
        rows = [re.sub(r" {2,}", " ", r).strip() for r in s.split("\n")]
        rows = [r for r in rows if r]
        if len(rows) == 1 and len(rows[0]) > 36:
            rows = textwrap.wrap(rows[0], centered_width)
        s = "\n".join(rows)
    else:
        rows = []
        for r in s.split("\n"):
            if not r.strip():
                continue
            indent = len(r) - len(r.lstrip(" "))
            t = re.sub(r" {2,}", " ", r.strip())
            rows.append(("(FULL_SPACE)(FULL_SPACE)" if indent >= 2 and rows else "") + t)
        s = re.sub(r"(<WAIT[0-9a-f]+>)+$", "", "\n".join(rows))   # the PR line's own end wait follows
    return s or None


def mode_of(pr):
    """How a PR line takes the mod's text: None = it stays the PR's."""
    if "(ITEM_N)" in pr or "(NUM)" in pr:
        return None
    if "<CT>" in pr:
        if pr.startswith("<CT>Obtained"):
            return "obtained"
        plain = re.sub(r"<[^>]*>|\([A-Z_]+\)|\\n", " ", pr)
        return "lines" if len(re.findall(r"[A-Za-z]", plain)) >= 35 else None
    if re.search(r"<WAIT(?!00)[0-9a-f]+>\\n", pr):        # (timed rows; <WAIT00> is a pause in plain talk)
        return "lyrics"
    if "(FULL_SPACE)" in pr:
        return "formatted"
    return "plain"


def centered_speech(dmap, pre, mode, option, speaker):
    """The short centered lines that belong to somebody's speech (the last word of a tirade), not to the place captions
    mode_of keeps: spoken by someone, and of the dialogue that other lines of their scene say."""
    spoken = {(x[0], k.rsplit("_", 1)[0]) for k, x in dmap.items() if k not in option and mode.get(k)}
    return [k for k, x in dmap.items() if k in pre and mode.get(k) is None and pre[k].startswith("<CT>") and "\u266a" not in pre[k]
            and "(ITEM_N)" not in pre[k] and "(NUM)" not in pre[k] and speaker.get(k) and (x[0], k.rsplit("_", 1)[0]) in spoken]


def obtained(pr, caption):
    """An esper's "Obtained X magicite!": the mod's name for it (the menus show the mod's names); items stay
    the PR's (the PR's script gives its own item)."""
    m = re.search(r"magicite \[([^\]]+)\]", caption)
    if "magicite" not in pr or not m:
        return None
    return [f"Obtained {m.group(1).strip()} magicite!"]


def choices(caption):
    """A caption's choice options in order (converted), or None."""
    if "<C>" not in caption:
        return None
    opts = [convert(o.strip()) for o in caption.split("<C>")[1:]]
    return opts if all(opts) else None


TAG_NAME = {"(TINA)": "terra", "(ROCK)": "locke", "(KAIEN)": "cyan", "(SHADOW)": "shadow", "(EDGAR)": "edgar",
            "(MASH)": "sabin", "(CELES)": "celes", "(STRAGUS)": "strago", "(RELM)": "relm", "(SETZER)": "setzer",
            "(MOG)": "mog", "(GAU)": "gau", "(GOGO)": "gogo", "(UMARO)": "umaro", "(KINGAKU)": "kefka"}
SNES_NAME = ["terra", "locke", "cyan", "shadow", "edgar", "sabin", "celes", "strago", "relm", "setzer", "mog",
             "gau", "gogo", "umaro"]
SAME = {"biggs": "biggs/wedge", "wedge": "biggs/wedge", "vicks": "biggs/wedge", "madonna": "madeline", "daryl": "darill",
        "general leo": "leo", "the king": "king"}
# speakers compared at all: named characters (generic NPC names differ between the scripts:
# "Old Man" / "Man", "Soldier" / "Guard")
NAMED = set(SNES_NAME) | {"kefka", "biggs/wedge", "banon", "leo", "gestahl", "ultros", "arvis", "cid", "duane",
                          "katarin", "lone wolf", "siegfried", "ziegfried", "maduin", "madeline", "elder", "draco", "maria"}


def speaker_key(name):
    """A speaker as one comparable word ("" = none)."""
    if not name:
        return ""
    n = name.strip()
    m = re.fullmatch(r"<A(\d+)>", n)
    if m:
        n = SNES_NAME[int(m.group(1))] if int(m.group(1)) < len(SNES_NAME) else ""
    n = TAG_NAME.get(n, n).lower()
    return SAME.get(n, n)


def speaker_name(turn):
    """The speaker a turn names, as the PR's name box takes it (a party member's tag, or the name as written; "" = none)."""
    m = SPEAKER.match(turn)
    if not m:
        return ""
    s = m.group(1).strip()
    a = re.fullmatch(r"<A(\d+)>", s)
    if a:
        i = int(a.group(1))
        return NAMES[i] if i < len(NAMES) else ""
    return s


def turn_speaker(turn):
    m = SPEAKER.match(turn)
    return speaker_key(m.group(1)) if m else ""


# a line left as the PR's costs nothing, a turn left out a little, a weak match more: wrong text
# in a box is worse than the PR's own
DROP_TURN, EMPTY_KEY, ASSIGN_COST = 0.04, 0.0, 0.08


def _segment(order, pr_text, mod_turns, key_speaker, guess, guess_weight=0.2):
    """Several PR lines on one dialogue: each line gets a run of consecutive mod turns (maybe none,
    and a turn may go to no line), the runs in order, maximizing for each line the English word
    overlap with the PR line, plus a little for the first guess's turns and the speaker's name
    (a named speaker in another named speaker's line costs a lot)."""
    import dialog_align as D
    n, m = len(order), len(mod_turns)
    tt = [set(D.toks(convert(t) or "")) for t in mod_turns]
    ts = [turn_speaker(t) for t in mod_turns]
    kt = [set(D.toks(pr_text.get(k, ""))) for k in order]
    ks = [key_speaker.get(k, "") for k in order]
    gi = {j: i for i, k in enumerate(order) for j in guess.get(k, [])}

    def score(i, a, b):
        if a == b:
            return -EMPTY_KEY
        words = set().union(*tt[a:b])
        s = 2 * len(words & kt[i]) / max(1, len(words) + len(kt[i])) - ASSIGN_COST
        for j in range(a, b):
            if gi.get(j) == i:
                s += guess_weight / (b - a)
            if ts[j] in NAMED and ks[i] in NAMED:
                s += 0.15 if ts[j] == ks[i] else -0.6
            elif ts[j] and ks[i] and (ts[j] in NAMED) != (ks[i] in NAMED):
                s -= 0.1    # a soldier's answer isn't the king's line (nor the king's the soldier's)
        return s

    NEG = float("-inf")
    best = [[NEG] * (m + 1) for _ in range(n + 1)]
    back = [[None] * (m + 1) for _ in range(n + 1)]
    best[0][0] = 0.0
    for j in range(1, m + 1):
        best[0][j] = best[0][j - 1] - DROP_TURN
        back[0][j] = (0, j - 1, None)
    for i in range(1, n + 1):
        for j in range(m + 1):
            for a in range(j + 1):
                for start in range(a + 1):
                    if best[i - 1][start] == NEG:
                        continue
                    v = best[i - 1][start] - DROP_TURN * (a - start) + score(i - 1, a, j)
                    if v > best[i][j]:
                        best[i][j], back[i][j] = v, (start, a, j)
    # the last line's run may end before the last turn: the rest dropped
    j_end = max(range(m + 1), key=lambda j: best[n][j] - DROP_TURN * (m - j))
    out, i, j = {}, n, j_end
    while i > 0:
        start, a, b = back[i][j]
        out[order[i - 1]] = list(range(a, b))
        i, j = i - 1, start
    return out


def distribute(keys, jp_turns, mod_turns, key_speaker=None, pr_text=None):
    """keys: [(first JP turn, last JP turn, key)] in the dialogue's order -> {key: [mod turn indexes]}.
    Same number of turns: by the JP turn ranges; otherwise by position (each mod turn's middle, as a
    fraction of the dialogue's length, falls in one key's range)."""
    keys = sorted(keys)
    out = _place(keys, jp_turns, mod_turns)
    if len(keys) == 1 and (key_speaker or {}).get(keys[0][2]) in NAMED:
        # (one line for a dialogue of two: it takes its own speaker's turns, and boxes() adds the other's)
        k, who = keys[0][2], [turn_speaker(t) for t in mod_turns]
        if key_speaker[k] in who:
            return {k: [j for j in out[k] if who[j] in ("", key_speaker[k])]}
    if pr_text and len(keys) > 1 and mod_turns:
        same = len(mod_turns) == len(jp_turns)
        return _segment([k for a, b, k in keys], pr_text, mod_turns, key_speaker or {}, out, 0.2 if same else 0.05)
    if not key_speaker:
        return out
    # a turn whose speaker isn't its key's goes to the key of its speaker in the dialogue, else
    # nowhere (its PR line wasn't placed, or the PR cut it): never into another speaker's box
    order = [k for a, b, k in keys]
    fixed = {k: [] for k in order}
    for k in order:
        for j in out[k]:
            ts, ks = turn_speaker(mod_turns[j]), key_speaker.get(k, "")
            if ts not in NAMED or ks not in NAMED or ts == ks:
                fixed[k].append(j)
                continue
            same = [k2 for k2 in order if key_speaker.get(k2, "") == ts]
            if same:
                k2 = min(same, key=lambda x: abs(order.index(x) - order.index(k)))
                fixed[k2].append(j)
    return {k: sorted(v) for k, v in fixed.items()}


def _place(keys, jp_turns, mod_turns):
    if len(keys) == 1:
        return {keys[0][2]: list(range(len(mod_turns)))}
    out = {k: [] for a, b, k in keys}
    if len(mod_turns) == len(jp_turns):
        for j in range(len(mod_turns)):
            for a, b, k in keys:
                if a <= j <= b:
                    out[k].append(j)
                    break
        return out
    jl = [max(1, len(t)) for t in jp_turns]
    total = sum(jl)
    starts = [sum(jl[:i]) / total for i in range(len(jl))] + [1.0]
    ranges = [(starts[a], starts[b + 1], k) for a, b, k in keys]
    bl = [max(1, len(t)) for t in mod_turns]
    btot = sum(bl)
    pos = 0
    for j, n in enumerate(bl):
        mid = (pos + n / 2) / btot
        pos += n
        hit = next((k for lo, hi, k in ranges if lo <= mid < hi), None)
        if hit is None:
            hit = min(ranges, key=lambda r: min(abs(mid - r[0]), abs(mid - r[1])))[2]
        out[hit].append(j)
    return out


def _give_back_first_pages(lines, pre, mode, st):
    """One mod box holding two speakers' turns, placed on the PR's second line only: the PR's first
    line kept its own text and the box repeated it (the Tzen child's "I'm scared!" twice). When a
    line's first page is the PR line just before it in the scene, and that line got no text of its
    own, the page goes back to it."""
    import dialog_align as DA
    for k in sorted(lines):
        pages = lines[k]
        m = re.match(r"(.+_)(\d+)$", k)
        if len(pages) < 2 or not m or int(m.group(2)) < 1:
            continue
        prev = m.group(1) + str(int(m.group(2)) - 1).zfill(len(m.group(2)))
        if prev in lines or prev not in pre or not mode.get(prev) or mode[prev] == "obtained":
            continue
        a, b = set(DA.toks(pre[prev])), set(DA.toks(pages[0]))
        # short lines ("But...!", "N-no!") have no words toks keeps: their letters must match
        letters = [re.sub(r"<[^>]*>|\([A-Z_]+\)|[^a-z]", "", t.lower()) for t in (pre[prev], pages[0])]
        if (a and 2 * len(a & b) / (len(a) + len(b)) >= 0.75) or (letters[0] and letters[0] == letters[1]):
            lines[prev], lines[k] = pages[:1], pages[1:]
            st["first page given back"] += 1


def unsaid(pre):
    """The remaster's story lines nothing says: in no script and no other data of the game (the touch screen's wording
    of an explanation, a line its scene lost). Keys a script puts together while it runs (an NPC's) don't count."""
    import vcache

    def named():
        said = set()
        for top in sorted(os.listdir(P.VANILLA)):
            if not os.path.isdir(os.path.join(P.VANILLA, top)) or top in ("message", "master") or top[:3] in ("mo_", "ef_"):
                continue
            for f in glob.glob(os.path.join(P.VANILLA, top, "**", "*.json"), recursive=True):
                with open(f, encoding="utf-8", errors="replace") as fh:
                    said |= set(re.findall(r'"(E\d\w+)"', fh.read()))
        return sorted(said)
    said = set(vcache.cached("story_lines_named_v1", named))
    return {k for k in pre if re.match(r"E\d+_\w+_a_\d+$", k) and k not in said}


TRAP = "T0001_04_01"      # "Monster-in-a-box!"


class Placement:
    """Where each PR story line sits in the SNES script (dialog_map.load_map: the line map with the kit's
    corrections) and how it takes a mod's text. A mod's own exceptions are data:
      dialogues {PR key: dialogue}: the line says that whole dialogue in this mod (on top of the kit's corrections);
      turn_overrides {PR key: [turn, ...]}: the dialogue's turns for a line, where the mod's turns can't be told apart;
      centered_widths {PR key: characters}: where a long centered row wraps (34)."""

    touch, _van, asked = {}, None, frozenset()

    def __init__(self, rebuild_map=False, dialogues=None, turn_overrides=None, centered_widths=None):
        self.turn_overrides, self.centered_widths = turn_overrides or {}, centered_widths or {}
        self.speakers = {}   # {PR key: {speaker of each SNES turn placed on it}}, for tools/dialog_lint.py
        self.dmap = dmap = M.load_map(rebuild_map)
        with open(os.path.join(M.OUT, "jp_turns.json"), encoding="utf-8") as f:
            self.jp = jp = json.load(f)
        for d, _, last in M.corrections()["place"].values():        # (what monsters say has no text of its own there)
            jp += [["."] * (last + 1) for _ in range(len(jp), d + 1)]
            if d >= M.SPEECH:
                jp[d] = ["."] * max(len(jp[d]), last + 1)
        self.touch = {k: v for k, v in M.corrections().get("touch", {}).items() if not k.startswith("_")}
        for k, d in (dialogues or {}).items():
            dmap[k] = [d, 0, max(0, len(jp[d]) - 1), 1.0, "pinned"]
        pre = M.pr_lines("en")
        # kept as the PR has them: centered narration, item/number lines, names, and timed lines (the
        # opera's lyrics: <WAITnn> then a new line, (FULL_SPACE) indents)
        mode = {k: (None if k.startswith("SPEAKER") else mode_of(v)) for k, v in pre.items()}
        # the opera stays the PR's, since its singing is voiced: every sung line (♪), and any line or choice
        # that quotes the lyrics (Celes's script, "(O my hero...)" on stage)
        def norm(t):
            return " ".join(re.findall(r"[a-z']+", re.sub(r"<[^>]*>|\([A-Z_]+\)|\\n", " ", t).lower()))
        lyric = {norm(r) for v in pre.values() if "♪" in v for r in re.split(r"\\n", v) if len(norm(r).split()) >= 3}
        for k, v in pre.items():
            rows = [norm(r) for r in re.split(r"\\n", v)]
            if "♪" in v or any(r in lyric for r in rows if r) or \
                    (k.split("_")[-2:-1] == ["c"] and len(norm(v)) >= 8 and any(l.startswith(norm(v)) for l in lyric)):
                mode[k] = None
        mode[TRAP] = "plain"      # (a chest's own line: its centering and pace are kept by whoever shows it)
        self.unsaid = unsaid(pre)
        option = {k for k in pre if re.search(r"_c_\d+$", k)}   # choice options: options() gives their text
        cha, self.names = {}, {}      # {PR key: speaker}: as compared, as shown
        with open(f"{P.MESSAGE}/story_cha_en.txt", encoding="utf-8") as f:
            for line in f.read().splitlines():
                if "\t" in line:
                    k, v = line.split("\t", 1)
                    cha[k], self.names[k] = speaker_key(v), v
        mode.update(dict.fromkeys(centered_speech(dmap, pre, mode, option, cha), "lines"))
        by_dlg = collections.defaultdict(list)
        for k, (d, a, b, score, how) in dmap.items():
            if k in pre and mode.get(k) and k not in option and k not in self.touch:
                by_dlg[d].append((a, b, k))
        self.pre, self.mode, self.option, self.cha, self.by_dlg = pre, mode, option, cha, by_dlg
        self.instead = set()          # stand_ins(): these say a dialogue of another scene's on purpose

    def stand_ins(self, instead):
        """instead: dialog_boxes.replaced. The PR's line for a message the mod's scene says another in the place of takes that
        one: the line whose scene says, just before, the message before it. -> those lines."""
        moved = {}
        for k, (d, *_rest) in sorted(self.dmap.items()):
            m = re.match(r"(.+_a_)(\d+)$", k)
            before = self.dmap.get(f"{m[1]}{int(m[2]) - 1:02d}") if m else None
            if before and before[0] == d and _rest[0] > before[1]:
                continue                      # (the next page of one message, not the message once more)
            if before is None or (new := instead.get((before[0], d))) is None:
                continue
            self.by_dlg[d] = [x for x in self.by_dlg[d] if x[2] != k]
            if k in self.pre and self.mode.get(k) and k not in self.touch:
                self.by_dlg[new].append((0, 0, k))
            moved[k] = [new, 0, 0, 1.0, "stand-in"]
        self.dmap.update(moved)
        self.instead |= set(moved)
        return sorted(moved)

    def lines(self, caps, st, reused=(), dialogues=None):
        """{PR key: [page, ...]} from caps ({dialogue: caption text}); dialogues: only these numbers; reused: numbers
        the mod gave to another scene (a line keeps the PR's text unless the mod's says much the same).
        Each placed key's turn speakers go to self.speakers (the last call's)."""
        self.speakers, self.said = {}, {}
        import dialog_align as DA
        lines = {}
        for d, keys in self.by_dlg.items():
            if dialogues is not None and d not in dialogues:
                continue
            bt = turns(caps.get(d, ""))
            if not bt:
                st["no mod text"] += len(keys)
                continue
            st["same turn count" if len(bt) == len(self.jp[d]) else "by position"] += 1
            # the PR repeats a dialogue in several events (a scene's copy for each route): each
            # scene's lines get the whole dialogue, not a share of it
            scenes = collections.defaultdict(list)
            for key in keys:                       # a line nothing says takes no turn from the ones that are said
                scenes[M.scene(key[2]), key[2] in self.unsaid].append(key)
            for group in scenes.values():
                for a, b, k in [key for key in group if self.mode[key[2]] == "obtained"]:
                    got = obtained(self.pre[k], caps.get(d, ""))
                    if got:
                        lines[k] = got
                        st["obtained"] += 1
                group = [key for key in group if self.mode[key[2]] != "obtained"]
                if not group:
                    continue
                for k, idx in distribute(group, self.jp[d], bt, self.cha, self.pre).items():
                    idx = self.turn_overrides.get(k, idx)
                    self.said[k] = (d, idx)   # boxes(): which turns have a box
                    m = self.mode[k]
                    if m == "lyrics":
                        # sung lines only from the mod's own timed version (its <E$hh> waits)
                        if not any("<E$" in bt[j] for j in idx):
                            continue
                        m = "formatted"
                    width = self.centered_widths.get(k, 34)
                    pages = [p for p in (convert(bt[j], m, width) for j in idx) if p]
                    if pages and self.mode[k] == "lyrics":
                        # the PR sings two lines a box, each box turned by its own timed page break
                        rows = [r for p in pages for r in p.split("\n")]
                        pages = ["\n".join(rows[i:i + 2]) for i in range(0, len(rows), 2)]
                        pages = [re.sub(r"^(\(FULL_SPACE\))+", "", p) for p in pages]
                    if pages and d in reused and k not in self.instead:
                        a, b = set(DA.toks(self.pre[k])), set(DA.toks(" ".join(pages)))
                        if 2 * len(a & b) / max(1, len(a) + len(b)) < 0.3:
                            st["repurposed: PR's kept"] += 1
                            continue
                    if pages:
                        lines[k] = pages
                        self.speakers[k] = {turn_speaker(bt[j]) for j in idx}
                        if m != "plain":
                            st[m] += 1
                    else:
                        st["key without text"] += 1
        _give_back_first_pages(lines, self.pre, self.mode, st)
        for t, k in self.touch.items():      # the same hint for touch controls says what the gamepad's says
            if k in lines:
                lines[t], self.said[t] = list(lines[k]), self.said[k]
                self.speakers[t] = self.speakers.get(k, set())
        return lines

    ITEM_NOTICE = re.compile(r"\s*(Got|Received|Found|Obtained|Learned)\b")
    spoken = {}     # {a notice of the PR's: the dialogue somebody speaks in its place}, filled by captions()

    def captions(self, caps, was, kept, st, reused=()):
        """{PR key: [page]}: short centered lines ("Later that day...", a gravestone). mode_of leaves them the PR's,
        since most are the PR's own signs and names; here one takes the mod's words when nothing is in doubt: the very
        command vanilla says it with still says it (kept: rom_dialog.other_lines), the mod changed its words, it is
        one turn in both, and nobody speaks it. A single letter (a cipher's, a puzzle's) stays, unless the line was
        paired by hand (data/dialog_map_corrections.json): then the whole puzzle was. Where the mod has somebody speak in the
        notice's place, boxes() puts the spoken turns there and takes the notice out (self.spoken)."""
        def words(t):
            return re.findall(r"[a-z0-9]+", re.sub(r"<[^>]*>", " ", t).lower())
        lines, self.spoken = {}, {}
        for k, (d, _, _, score, how) in self.dmap.items():
            pr, sure = self.pre.get(k, ""), how == "corrected" and d not in reused
            if "<CT>" in pr and self.mode.get(k) in (None, "obtained") and (d in kept or sure) and (score >= 0.6 or sure):
                now, old = ([t for t in turns(c.get(d, "")) if t.strip()] for c in (caps, was))
                speech = [t for t in now if not self.ITEM_NOTICE.match(t)]
                alone = not any(x != k and e[0] == d and M.scene(x) == M.scene(k) for x, e in self.dmap.items())
                if alone and speech and all(map(turn_speaker, speech)) and not any(map(turn_speaker, old)) and \
                        (speech == now or not self.mode.get(k)):
                    self.spoken[k] = d
            # (an item's notice stays the PR's, whose script gives its own item, but for one in words of the mod's own: "Bought lubricant!")
            own = self.mode.get(k) == "obtained" and "[" not in caps.get(d, "") and (sure or not self.ITEM_NOTICE.match(caps.get(d, ""))) and k not in self.said
            if "<CT>" not in pr or self.mode.get(k) and not own or not (score or sure) or k in self.option or k in self.touch or not (d in kept or sure) or \
                    "(ITEM_N)" in pr or "(NUM)" in pr or "\u266a" in pr:
                continue
            now, old = turns(caps.get(d, "")), turns(was.get(d, ""))
            if len(now) != 1 or len(old) != 1 or words(now[0]) == words(old[0]) or turn_speaker(now[0]):
                continue
            page = convert(now[0], "lines", self.centered_widths.get(k, 34))
            if page and (sure or re.search(r"[a-z]{2}|\w\W+[A-Z]{3}", page) or page.isdigit()):
                lines[k] = [page]
                st["short centered lines"] += 1
        return lines

    def boxes(self, caps, lines, reused=(), keep=(), heard=None, follows=None, asks=None):
        """What the remaster's boxes don't show of the mod's scenes, after lines() (whose answer is completed here).
        A dialogue's turns that no line says, in order:
          * go to the lines beside them that still have the PR's own text and the turn's speaker;
          * a page with no speaker of its own joins the line before it, where the page before went;
          * the rest are boxes to add: [(PR key, "before" | "after", dialogue, turn), ...], in the order they show.
        A line nothing says (unsaid()) shows nothing: its turns count as missing. A line with turns from before and after
        another speaker's missing one keeps the ones before it: the others count as missing too, so each comes in its place.
        A PR line of a dialogue the scene's other lines say whole is a box to hide: {PR key, ...}. So is one that stands
        between two lines of one dialogue and says none of it, and one whose dialogue is the notice of an item its scene
        gives with a notice of its own.
        keep: PR keys left as they are. heard: the dialogues the mod's events show (dialog_boxes.heard), None for all: no box
        for a text its ROM holds and no scene says. follows: the messages the mod's scenes have more (dialog_boxes.inserted):
        one no line of the PR's scene says comes after the line that says the one before it. asks: {a line a choice is asked
        with: the one before it} (dialog_boxes.questions()): one of its own the remaster asks with ("Send the letter?") says the
        mod's last words before the choice instead. Returns (add, hide): tools/dialog_boxes.py puts them into the scripts."""
        def number(k):
            m = re.match(r"(.+_)(\d+)$", k)
            return (m.group(1), int(m.group(2))) if m else (k, 0)

        def flat(t):
            return " ".join(re.findall(r"\w+", t.lower()))

        def free(k):
            """A line showing the PR's own words where the mod has others."""
            return k in self.pre and k not in lines and k not in keep and self.mode.get(k) == "plain" and \
                k not in self.option and k not in self.unsaid and (k not in self.said or self.said[k][0] not in reused)

        def beside(k, step):
            """The free lines next to a line, up to the next one with a text of the mod's."""
            stem, n = number(k)
            width, out = len(k) - len(stem), []
            for i in range(1, 7):
                x = f"{stem}{n + step * i:0{width}d}"
                if not free(x):
                    if x in self.pre and x not in self.option:
                        break
                    continue
                out.append(x)
            return out if step > 0 else out[::-1]
        self.named = {}              # {(dialogue, turn): speaker} of the boxes whose caption names none

        def said_beside(k):
            """(the said line next to one nothing says, "before" | "after"), None where it has none."""
            stem, n = number(k)
            width = len(k) - len(stem)
            for step, side in ((1, "before"), (-1, "after")):
                x = f"{stem}{n + step:0{width}d}"
                if x in self.pre and x not in self.unsaid and x not in keep and x not in self.option:
                    return x, side
            return None
        groups, lost = collections.defaultdict(list), collections.defaultdict(list)
        for k, (d, idx) in self.said.items():
            if d not in reused or k in self.instead:
                (lost if k in self.unsaid else groups)[d, M.scene(k)].append(k)
        for (d, scene), keys in groups.items():      # the PR's same line once per way through its scene: the same words
            for k in keys:
                twin = next((x for x in keys if x in lines and self.pre[x] == self.pre[k]), None)
                if twin and free(k):
                    lines[k] = list(lines[twin])
        shown = collections.defaultdict(set)         # {scene: every page its lines say}
        for k, pages in lines.items():
            if k in self.unsaid:
                continue
            shown[M.scene(k)] |= {flat(p) for p in pages}
        def cut(k, d, bt, owner, scene):
            """Leaves line k its turns up to the first gap where somebody else has something to say that nothing shows."""
            idx = [j for j in self.said[k][1] if convert(bt[j])]
            if k in keep or self.mode.get(k) != "plain" or k.split("_")[-2] != "a" or choices(caps.get(d, "")) or \
                    lines[k] != [convert(bt[j]) for j in idx]:
                return
            for n in range(1, len(idx)):
                if any(j not in owner and speaker_name(bt[j]) and flat(convert(bt[j]) or "") and
                       flat(convert(bt[j])) not in shown[scene] for j in range(idx[n - 1] + 1, idx[n])):
                    lines[k] = lines[k][:n]
                    for j in idx[n:]:
                        shown[scene].discard(flat(convert(bt[j])))
                        if owner.get(j) == k:
                            del owner[j]
                    return

        def one_voice(k, d, bt, owner, scene):
            """Leaves line k the turns of one speaker (its own, where they have some): the box has one name on it, and the
            others' turns count as missing, so each gets a box with its own."""
            idx = [j for j in self.said[k][1] if convert(bt[j])]
            who = [turn_speaker(bt[j]) for j in idx]
            if k in keep or self.mode.get(k) != "plain" or k.split("_")[-2] != "a" or choices(caps.get(d, "")) or \
                    len(set(who) - {""}) < 2 or lines[k] != [convert(bt[j]) for j in idx] or re.search(r"<WAIT|<AUTO_P>|<CT>", self.pre[k]):
                return
            a = who.index(self.cha[k]) if self.cha.get(k) in who else 0
            b = next((n for n in range(a + 1, len(who)) if who[n] not in ("", who[a] or self.cha.get(k))), len(who))
            lines[k] = lines[k][a:b]
            self.speakers[k] = {who[a]}
            for j in idx[:a] + idx[b:]:
                shown[scene].discard(flat(convert(bt[j])))
                if owner.get(j) == k:
                    del owner[j]

        add, whole, between, given = [], set(), set(), set()
        for (d, scene), keys in sorted(groups.items(), key=lambda g: (g[0][1], g[0][0])):
            bt = turns(caps.get(d, ""))
            owner = {j: k for k in sorted(keys, key=number, reverse=True) if k in lines for j in self.said[k][1]}
            if not owner:
                # (the mod gave the whole dialogue to somebody else: the old speaker's line goes, the new one's comes in its place)
                names = {turn_speaker(t) for t in bt if convert(t)}
                if names and names <= NAMED and not choices(caps.get(d, "")) and all(free(k) and k.split("_")[-2] == "a" and self.cha.get(k) in NAMED - names for k in keys):
                    lost[d, scene] += [k for k in keys if said_beside(k)]
                    given.add((d, scene))
                # (the line of this dialogue already says the end of the one before: this one's comes after it)
                elif names and names <= NAMED and d < M.BATTLE and not choices(caps.get(d, "")) and len(keys) == 1 and keys[0] in lines and keys[0] not in keep and \
                        keys[0].split("_")[-2] == "a" and not self.said[keys[0]][1] and names.isdisjoint(self.speakers.get(keys[0]) or {self.cha.get(keys[0])}):
                    for j, turn in enumerate(bt):
                        page = convert(turn)
                        if page and flat(page) and flat(page) not in shown[scene]:
                            add.append((keys[0], "after", d, j))
                            shown[scene].add(flat(page))
                continue
            whole.add((d, scene))
            for k in sorted(set(owner.values()), key=number):
                cut(k, d, bt, owner, scene)
                one_voice(k, d, bt, owner, scene)
            runs, run = [], []
            for j in range(len(bt) + 1):
                if j < len(bt) and j not in owner:
                    run.append(j)
                elif run:
                    runs.append(run)
                    run = []
            for run in runs:
                before, after = owner.get(run[0] - 1), owner.get(run[-1] + 1)
                spots = beside(before, 1) if before else beside(after, -1)
                at, side = (before, "after") if before else (after, "before")
                joined, last = before, ""            # the line the turn before this one is in, or who has the box it is in
                for j in run:
                    page, name = convert(bt[j]), speaker_name(bt[j])
                    echo = j and flat(convert(bt[j - 1]) or "") == flat(page)      # ("Biff!" "...biff?")
                    if not page or flat(page) and flat(page) in shown[scene] and not echo:
                        continue
                    who = turn_speaker(bt[j])
                    n = next((i for i, k in enumerate(spots) if self.cha.get(k, "") == who), None)
                    if n is not None and (flat(page) or who in NAMED):
                        lines[spots[n]] = [page]
                        self.speakers[spots[n]] = {who}
                        owner[j] = spots[n]
                        at, side, joined, spots = spots[n], "after", spots[n], spots[n + 1:]
                    elif not flat(page):             # (only dots: no box of its own for them)
                        continue
                    elif not name and not last:
                        if joined in lines and joined not in keep and self.mode[joined] == "plain":
                            lines[joined] = lines[joined] + [page]
                        continue
                    elif at not in keep and at.split("_")[-2] == "a":
                        add.append((at, side, d, j))
                        joined, last = None, name or last
                        if not name:
                            self.named[d, j] = last
                    shown[scene].add(flat(page))
            stems = collections.defaultdict(list)
            for k in set(owner.values()):
                stems[number(k)[0], len(k)].append(number(k)[1])
            for (stem, width), ns in stems.items():
                rest = (f"{stem}{i:0{width - len(stem)}d}" for i in range(min(ns) + 1, max(ns)))
                between |= {x for x in rest if x not in self.dmap or x in self.said and not self.said[x][1]}
        for (d, scene), keys in groups.items():
            notice = [t for t in turns(caps.get(d, "")) if t.strip()]
            if notice and all(re.fullmatch(r"\s*(Got|Received|Found|Obtained)\b[^\[]*\[[^\]]*\]\W*", t) for t in notice) and \
                    any(M.scene(k) == scene and m == "obtained" for k, m in self.mode.items()):
                between |= set(keys)
        for (d, scene), keys in sorted(lost.items(), key=lambda g: (g[0][1], g[0][0])):
            if (d, scene) in groups and (d, scene) not in given:      # said by the scene's other lines, above
                continue
            bt = turns(caps.get(d, ""))
            for k in sorted(keys, key=number):       # a line the remaster's scene lost: beside the scene's next one
                # (one with its own pace belongs to a scene that runs by the clock, the opera's: a box would stop it)
                near = None if re.search(r"<WAIT|<AUTO_P>|<CT>", self.pre[k]) else said_beside(k)
                for j in () if not near else range(len(bt)) if (d, scene) in given else self.said[k][1]:
                    page = convert(bt[j])
                    if page and re.search(r"\w", page) and flat(page) not in shown[scene]:
                        self.named[d, j] = speaker_name(bt[j]) or self.names.get(k, "")
                        add.append((*near, d, j))
                        shown[scene].add(flat(page))
                        if (d, scene) in given:
                            between.add(k)
        ends = {}                                    # {(dialogue, scene): the line that says its last turn}
        for (d, scene), keys in groups.items():
            keys = [k for k in keys if k in lines and self.said[k][1] and k.split("_")[-2] == "a" and k not in keep]
            if keys:
                ends[d, scene] = max(keys, key=lambda k: (max(self.said[k][1]), number(k)))
        fresh = set()
        for _ in range(3):                           # (one put in may follow another put in)
            for d, before in sorted((follows or {}).items()):
                bt = turns(caps.get(d, ""))
                if d in fresh or choices(caps.get(d, "")) or any(p and re.fullmatch(r"\W*(Got|Received|Found|Obtained|Learned)\b.*", p, re.S) for p in map(convert, bt)):
                    continue
                for scene in sorted(s for x, s in ends if x == before and (d, s) not in ends):
                    at = ends[before, scene]
                    for j, turn in enumerate(bt):
                        page = convert(turn)
                        if page and flat(page) and flat(page) not in shown[scene]:
                            self.named[d, j] = speaker_name(turn)
                            add.append((at, "after", d, j))
                            shown[scene].add(flat(page))
                            fresh.add(d)
                    ends[d, scene] = at
        # a choice whose question the remaster's scene may not have: the mod's, before the choice comes up (dialog_boxes.port
        # puts it in only where a script shows the first option as its line, or asks with no line before it)
        for ks in self.option_groups().values():
            d = self.dmap[ks[0]][0] if ks[0] in self.dmap else None
            scene = M.scene(ks[0])
            if d is None or not self.own_choice(ks, caps) or any(self.pre[k] == "" or k in keep for k in ks) or \
                    any(self.dmap[k][0] == d and M.scene(k) == scene for k in self.dmap if k in self.pre and k not in self.option):
                continue
            for j, turn in enumerate(turns(caps[d])):
                page = convert(turn)
                if page and flat(page) and flat(page) not in shown[scene]:
                    self.named[d, j] = speaker_name(turn)
                    add.append((ks[0], "before", d, j))
                    shown[scene].add(flat(page))
        # ... and one whose options were paired one by one (several questions in one group of them)
        alone = collections.defaultdict(list)
        for k, (d, a, b, score, how) in sorted(self.dmap.items()):
            if how == "corrected" and k in self.option and k not in keep:
                alone[d, M.scene(k)].append(k)
        for (d, scene), ks in alone.items():
            if not choices(caps.get(d, "")) or any(x[0] == d and M.scene(k) == scene for k, x in self.dmap.items() if k in self.pre and k not in self.option):
                continue
            for j, turn in enumerate(turns(caps[d])):
                page = convert(turn)
                if page and flat(page) and flat(page) not in shown[scene]:
                    self.named[d, j] = speaker_name(turn)
                    add.append((ks[-1], "before", d, j))
                    shown[scene].add(flat(page))

        def left_over(k):
            """Whether the line before or after this one says the rest of the dialogue, which a mod made shorter (a loose
            match by itself, but no other dialogue is between them; what is may be more of the same that nothing says)."""
            if self.said[k][1]:
                return False
            stem, n = number(k)
            for step in (-1, 1):
                i = n + step
                while self.said.get(x := f"{stem}{i:0{len(k) - len(stem)}d}", (None,))[0] == self.said[k][0]:
                    if x in lines and x not in self.unsaid:
                        return True
                    i += step
            return False
        hide = {k for g in whole for k in groups[g] if free(k) and k.split("_")[-2] == "a" and (self.dmap[k][3] >= 0.6 or left_over(k))}
        hide |= {k for k in between if free(k) and k.split("_")[-2] == "a"}
        # a centered heading of a dialogue the scene's other lines say ("Learning Spells" over the second half of a lesson),
        # which the original's words have and the mod's no longer do
        for k, (d, a, b, *_) in self.dmap.items():
            if (d, M.scene(k)) not in whole or self.mode.get(k) is not None or not self.pre.get(k, "").startswith("<CT>") or \
                    k in lines or k in keep or k in self.option or k.split("_")[-2] != "a" or re.search(r"\(ITEM_N\)|\(NUM\)|\u266a", self.pre[k]):
                continue
            old = [flat(convert(t) or "") for t in turns(self._vanilla().get(d, ""))[a:b + 1]]
            now = flat(" ".join(convert(t) or "" for t in turns(caps.get(d, ""))))
            if any(old) and not any(t and t in now for t in old):
                hide.add(k)
        for k, before in sorted((asks or {}).items()):
            if k not in hide or before not in lines or self.said.get(before, (None,))[0] != self.dmap[k][0] or any(b[0] == before for b in add):
                continue
            d, idx = self.said[before]
            idx = [j for j in idx if convert(turns(caps.get(d, ""))[j])]
            if len(idx) != len(lines[before]) or not choices(caps.get(d, "")):
                continue
            lines[k], lines[before] = lines[before][-1:], lines[before][:-1]
            self.said[k], self.said[before] = (d, idx[-1:]), (d, idx[:-1])
            hide.discard(k)
            if not lines[before]:
                del lines[before]
                hide.add(before)
        for k, d in sorted(self.spoken.items()):
            if k in keep or k in lines or k.split("_")[-2] != "a":
                continue
            for j, turn in enumerate(turns(caps.get(d, ""))):
                page = convert(turn)
                if page and flat(page) and turn_speaker(turn):
                    add.append((k, "after", d, j))
                    hide.add(k)
        # the mod says what its scene gives where the remaster's line gives way and no notice of the scene's tells it
        self.news = set()
        for k in sorted(hide, key=number):
            d, idx = self.said.get(k, (None, ()))
            bt = turns(caps.get(d, ""))
            got = [re.fullmatch(r"\s*(?:Got|Received|Found|Obtained)\s+\[([^\]]+)\]\W*", bt[j]) for j in idx if j < len(bt)]
            if got and all(got) and self.mode.get(k) == "plain" and \
                    not any(M.scene(x) == M.scene(k) and x not in hide and ("(ITEM_N)" in self.pre[x] or m == "obtained") for x, m in self.mode.items() if x in self.pre):
                lines[k] = [f"Obtained {g.group(1).strip()}!" for g in got]
                self.news.add(k)
                hide.discard(k)
        return [b for b in add if heard is None or b[2] in heard], hide

    def parted(self, pairs):
        """{(PR line, the PR line of its scene after it)} of the dialogues a mod says one or the other of (dialog_boxes.either_or)."""
        by = collections.defaultdict(list)
        for k, x in self.dmap.items():
            if k in self.pre and k not in self.option:
                by[x[0]].append(k)
        return sorted((a, b) for x, y in pairs for a in by[x] for b in by[y] if M.scene(a) == M.scene(b))

    def _vanilla(self):
        """The original's captions."""
        if self._van is None:
            import snes_dialog
            self._van = {}
            if P.VANILLA_ROM and os.path.exists(P.VANILLA_ROM):
                with open(P.VANILLA_ROM, "rb") as f:
                    self._van = snes_dialog.captions(f.read())
        return self._van

    def plates(self, caps, lines):
        """{PR key: the name on its box} of the lines whose mod text names somebody else than the remaster's box does, or
        somebody where it has no name: the SNES writes the speaker into the text ("LEEROY: ..."), which convert() takes out.
        (A generic speaker the mod left as the original has them keeps the remaster's word for them.) After boxes()."""
        out = {k: "" for k in getattr(self, "news", ()) if self.names.get(k)}      # (a notice in the box of somebody's line)
        for k, pages in lines.items():
            if k not in self.said or self.mode.get(k) != "plain" or k in self.unsaid or k in self.option:
                continue
            d, idx = self.said[k]
            bt = turns(caps.get(d, ""))
            said = [bt[j] for j in idx if j < len(bt) and convert(bt[j]) in pages]
            name = speaker_name(said[0]) if said else ""
            if not name or self.cha.get(k, "") in {turn_speaker(t) for t in said} - {""} or pages[0].startswith(name + ":"):
                continue
            plate = self.names.get(k, "")
            if plate and speaker_key(name) not in NAMED and name.lower() in {speaker_name(t).lower() for t in turns(self._vanilla().get(d, ""))}:
                continue
            out[k] = name
        return out

    def silent(self, changed):
        """{dialogue: text}: of the changed dialogues ({dialogue: caption}), those with words that no line or choice of the PR
        is mapped to (after lines() and options()); an item notice is the chest's or the event's own. A question whose
        answers were not placed counts too, plain yes and no aside: the remaster still asks it with its own."""
        yes = re.compile(r"\W*(yes|no)\W*", re.I)
        said = {self.dmap[k][0] for k in self.dmap if k in self.pre}
        said -= {d for d in said if not all(map(yes.fullmatch, choices(changed.get(d, "")) or ()))}
        said |= self.asked
        out = {d: re.sub(r"<[^>]*>|\s+", " ", t).strip() for d, t in changed.items() if d not in said}
        return {d: re.sub(" +", " ", t) for d, t in out.items()
                if re.search(r"[A-Za-z]{2}", t) and not re.match(r"(Got|Found|Received|Obtained)\b[^.!?]*[\[\x22\d]", t)}

    def lint(self, lines, reviewed=None):
        """tools/dialog_lint.py's findings for lines this placement made (the last lines() call)."""
        import dialog_lint
        return dialog_lint.check(lines, self.pre, self.cha, self.dmap, self.speakers, reviewed, named=NAMED)

    def option_groups(self):
        """{PR option group: [its keys, in order]} (_c_NN after its question)."""
        groups = collections.defaultdict(list)
        for k in sorted(self.option):   # sorted: a set's order follows each process's string hashes (identical ports, same bytes)
            groups[k.rsplit("_", 1)[0]].append(k)
        return groups

    def own_choice(self, ks, caps):
        """The dialogue that is these options' own choice, by the line map, when the mod's has as many; else None."""
        placed = {self.dmap[k][0] for k in ks if k in self.dmap}
        d = placed.pop() if len(placed) == 1 else None
        return d if d is not None and len(choices(caps.get(d, "")) or ()) == len(ks) else None

    def as_asked(self, d, opts):
        """A mod's options in the order the PR's scene takes them: the same answers in another order (No/Yes for Yes/No) go
        back to vanilla's, whose branches the scene has; so do reworded ones, where the order is plain from their words."""
        self._vanilla()

        def key(o):
            return re.sub(r"\W", "", o).lower()
        was = [key(o) for o in choices(self._van.get(d, "")) or ()]
        now = {key(o): o for o in opts or ()}
        if len(now) == len(opts or ()) and sorted(was) == sorted(now):
            return [now[w] for w in was]
        if not opts or len(was) != len(opts) or not 1 < len(opts) < 6:
            return opts
        def words(o):
            return set(re.findall(r"[a-z0-9]+", o.lower())) - {"the", "a", "to", "it", "i"}
        old, new = [words(o) for o in choices(self._van[d])], [words(o) for o in opts]
        like = [[2 * len(a & b) / max(1, len(a) + len(b)) for b in new] for a in old]
        order = max(itertools.permutations(range(len(opts))), key=lambda p: (sum(like[i][j] for i, j in enumerate(p)), p == tuple(range(len(p)))))
        plain = [i for i, j in enumerate(order) if i != j and like[i][j] >= 0.6]      # (two answers that changed places, by their words)
        return [opts[j] for j in order] if len(plain) > 1 and not any(like[i][i] >= like[i][order[i]] for i in plain) else opts

    def options(self, caps, st, extra_options=None):
        """({PR key: [option]}, {key the PR lacks: ["", option]}): each PR option group from the mod's choice in its
        question's dialogue (in its own, where the scene has no question), when they have as many options. extra_options
        {PR option group: [key, ...]}: options the mod adds after the PR's own."""
        lines, extra = {}, {}
        self.asked = set()   # the dialogues whose choices are placed
        stem_dlg = collections.defaultdict(set)
        for k, (d, a, b, score, how) in self.dmap.items():
            if k in self.pre and k not in self.option:
                stem_dlg["_".join(k.split("_")[:3])].add(d)
        for g, ks in self.option_groups().items():
            own = self.own_choice(ks, caps)
            ks = ks + (extra_options or {}).get(g, [])
            if any(self.mode.get(k) is None for k in ks if k in self.mode):
                continue   # an option that quotes the opera's lyrics: the PR's choice stays
            asked = sorted(stem_dlg.get("_".join(ks[0].split("_")[:3]), ()))
            for d in asked + [own] * (own is not None and own not in asked):
                opts = self.as_asked(d, choices(caps.get(d, "")))
                if opts and len(opts) == len(ks):
                    self.asked.add(d)
                    for k, o in zip(ks, opts):
                        if k in self.pre:
                            lines[k] = [o]
                        else:
                            extra[k] = ["", o]
                    st["choice options"] += len(ks)
                    break
        for k, (d, a, b, score, how) in self.dmap.items():    # an option placed on its own: [dialogue, option, option]
            opts = self.as_asked(d, choices(caps.get(d, ""))) if how == "corrected" and k in self.option and k not in lines else None
            if opts and a < len(opts):
                lines[k] = [opts[a]]
                self.asked.add(d)
                st["choice options"] += 1
        return lines, extra
