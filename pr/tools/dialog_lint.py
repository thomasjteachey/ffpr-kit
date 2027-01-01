"""Checks a port's story lines against the Pixel Remaster scenes they replace.

The dialogue step places a mod's SNES dialogue onto the PR's story keys through the line map
(tools/dialog_map.py). A weak match can put one scene's line on another scene's key, and a line with
a different page count can break a scene that the PR scripts around its pages. Three checks:

  pages    a key that a PR script shows with two Msg in a row (the same key twice: a line re-shown
           under its choice, or re-anchored on another speaker) given a different page count. More
           pages than the PR's can leave the next message box open and empty (a soft lock seen
           2026-12-17); fewer is reported as a warning.
  speaker  the PR line's speaker (story_cha) is not the speaker of any SNES turn placed on it.
  scene    a weak line-map match whose dialogue number lies far from the scene's strong matches.

    from dialog_lint import check, report
    findings = check(lines, pre, cha, dmap, speakers=..., reviewed=...)
    .venv/Scripts/python tools/dialog_lint.py <story.json> [--script <mod>]   (lines {key: [page, ...]})

Speakers are compared as the caller normalizes them (one lowercase word, "" = none); a key the caller
lists in `reviewed` ({key: reason}) is checked and reported as reviewed, not as a finding. Scene
findings the shared corrections list as right (pr/data/dialog_map_corrections.json "reviewed_scene")
are reviewed for every port.
"""
import collections
import glob
import json
import os
import re
import sys
from dataclasses import dataclass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import prdata as P  # noqa: E402

PAGE_BREAK = re.compile(r"<P>|<PRESS>|<AUTO_P>")
STRONG = {"jp", "pinned", "corrected"}   # line-map kinds that tie a key to its dialogue on their own
STRONG_SCORE = 0.7
SCENE_SPREAD = 15              # dialogue numbers a weak match may lie outside its scene's strong range


@dataclass
class Finding:
    kind: str                  # pages | speaker | scene | icon | unsaid
    level: str                 # error | warning
    key: str
    detail: str
    reviewed: str = ""         # the caller's reason, when it has looked at this key


def pr_pages(text):
    return len(PAGE_BREAK.findall(text or "")) + 1


# a control hint that lost its button: the SNES font's icon was dropped ("Press  to switch") or left as a stray character
ICON = re.compile(r"\b(?:press|hold|push|tap)(?:ing)?(?:\s*[^\w\s\x22'(<\[.,!?\u2026-]+|\s+(?:to|twice|when)\b|\s\s)", re.I)


def unsaid(changed, where=None, reviewed=None, closest=None):
    """A finding for each changed dialogue the mod shows just where vanilla does and no line of the PR's says: the PR's scene
    keeps its own words there. {dialogue: the mod's text}; reviewed {"dialogue N": why}; closest (dialog_map.closest): the line that may be its own."""
    guess = lambda d: f"; {closest[d][0]} is the most like it ({closest[d][1]:.0%})" if closest and d in closest else ""  # noqa: E731
    return [Finding("unsaid", "warning", f"dialogue {d}", f"no line of the remaster is mapped to it: {text[:70]!r}{guess(d)}",
                    (reviewed or {}).get(f"dialogue {d}", "")) for d, text in sorted(changed.items())]


def scene(key):
    """The scene a story key belongs to (dialog_map.scene's grouping)."""
    return key.rsplit("_", 1)[0] if key[:1] == "E" else key.rsplit("_", 2)[0]


def passed_over(dmap, turns, lines, weak=0.35):
    """[(key, dialogue, turn)]: a line without a dialogue of its own (or on a weak guess) right after a line whose dialogue goes
    on: the turn nobody says is most often this line's (the remaster gives each speaker a line, the SNES has them in one
    dialogue). Left so, a port says the turn twice, or the guess in its place. turns: jp_turns.json; lines {key: text}."""
    from dialog_align import keyorder
    scenes, said, out = collections.defaultdict(list), collections.defaultdict(set), []
    for k in lines:
        scenes[scene(k)].append(k)
    for d, a, b, *_ in dmap.values():
        said[d].update(range(a, b + 1))
    for keys in scenes.values():
        keys.sort(key=keyorder)
        for before, k in zip(keys, keys[1:]):
            d, _, last, *_ = dmap.get(before, (-1, 0, 0))
            own = dmap.get(k)
            if 0 <= d < len(turns) and last + 1 < len(turns[d]) and last + 1 not in said[d] and \
                    not (own and (own[3] >= weak or own[0] == d)):
                out.append((k, d, last + 1))
    return out


_doubled = None


def strangers(dmap, pre, original):
    """[(key, dialogue)]: a line on a mere guess that has hardly a word of the original dialogue it was placed on ("These wounds
    are awful" on somebody's "I-it was awful" in another town). pre: the PR's lines, original: the original game's dialogues."""
    def words(t):
        return set(re.findall(r"[a-z]{3,}", re.sub(r"<[^>]*>|\(\w+\)", " ", t).lower()))
    out = []
    for k, (d, _, _, score, how) in sorted(dmap.items()):
        a = words(pre.get(k, ""))
        if score < 0.3 and how != "corrected" and len(a) > 1 and 3 * len(a & words(original.get(d, ""))) <= len(a):
            out.append((k, d))
    return out


def doubled_keys(root=None):
    """{key: [script, ...]}: keys a vanilla event script shows with two Msg in a row."""
    global _doubled
    if _doubled is not None and root is None:
        return _doubled
    out = collections.defaultdict(list)
    for path in glob.glob(os.path.join(root or P.VANILLA, "map_*", "**", "sc_*.json"), recursive=True):
        try:
            ms = json.load(open(path, encoding="utf-8-sig")).get("Mnemonics", [])
        except (OSError, ValueError):
            continue
        for a, b in zip(ms, ms[1:]):
            if a.get("mnemonic") == "Msg" and b.get("mnemonic") == "Msg":
                ka = ((a.get("operands") or {}).get("sValues") or [""])[0]
                kb = ((b.get("operands") or {}).get("sValues") or [""])[0]
                if ka and ka == kb:
                    out[ka].append(os.path.splitext(os.path.basename(path))[0])
    if root is None:
        _doubled = dict(out)
    return dict(out)


def shared_reviewed():
    """{key: why}: weak matches the shared line-map corrections list as right ({} without the file)."""
    path = os.path.join(HERE, "..", "data", "dialog_map_corrections.json")
    try:
        return json.load(open(path, encoding="utf-8")).get("reviewed_scene", {})
    except (OSError, ValueError):
        return {}


def check(lines, pre, cha, dmap, speakers=None, reviewed=None, doubled=None, named=None):
    """lines {key: [page, ...]} (the mod's pages for PR keys); pre {key: PR text}; cha {key: PR
    speaker, normalized}; dmap {key: [dialogue, first, last, score, how]} (the line map as placed);
    speakers {key: {speaker, ...}} (the SNES turns' speakers placed on each key, normalized);
    reviewed {key: reason}; named: the speakers worth comparing (story characters; None = all), since
    a crowd's speakers (man, old man, guard) differ between scripts. Returns [Finding], errors first."""
    reviewed = reviewed or {}
    doubled = doubled_keys() if doubled is None else doubled
    out = []
    for k, pages in lines.items():
        if k in doubled and k in pre:
            want, got = pr_pages(pre[k]), len(pages)
            if got != want:
                out.append(Finding("pages", "error" if got > want else "warning", k,
                                   f"shown by two Msg in a row ({', '.join(sorted(set(doubled[k])))}): "
                                   f"{got} pages for the PR's {want}"))
    for k, sps in (speakers or {}).items():
        want = cha.get(k, "")
        sps = {s for s in sps if s and (named is None or s in named)}
        if want and (named is None or want in named) and sps and want not in sps:
            out.append(Finding("speaker", "warning", k,
                               f"the PR's speaker is {want}; the placed text is {', '.join(sorted(sps))}'s"))
    strong = collections.defaultdict(list)
    for k, v in dmap.items():
        if v[4] in STRONG and v[3] >= STRONG_SCORE:
            strong[scene(k)].append(v[0])
    for k in lines:
        v = dmap.get(k)
        if not v or (v[4] in STRONG and v[3] >= STRONG_SCORE):
            continue
        nums = strong.get(scene(k))
        if nums and not (min(nums) - SCENE_SPREAD <= v[0] <= max(nums) + SCENE_SPREAD):
            out.append(Finding("scene", "warning", k,
                               f"{v[4]} match ({v[3]}) on dialogue {v[0]}, its scene's strong matches "
                               f"are {min(nums)}-{max(nums)}"))
    for k, pages in lines.items():
        for page in pages:
            if ICON.search(page):
                out.append(Finding("icon", "warning", k, f"a control hint without its button's name: {page[:70]!r}"))
                break
    shared = shared_reviewed()
    for f in out:
        f.reviewed = reviewed.get(f.key, "") or (shared.get(f.key, "") if f.kind == "scene" else "")
    out.sort(key=lambda f: (f.level != "error", bool(f.reviewed), f.kind, f.key))
    return out


def report(findings, title="dialogue check", limit=40, say=print):
    """Prints the open findings (errors first) and a count line; returns the open errors' count."""
    open_ = [f for f in findings if not f.reviewed]
    counts = collections.Counter((f.kind, f.level) for f in open_)
    say(f"{title}: " + (", ".join(f"{n} {k} {lv}s" for (k, lv), n in sorted(counts.items())) or "clean") +
        f" ({len(findings) - len(open_)} reviewed)")
    for f in open_[:limit]:
        say(f"  {f.level} {f.kind} {f.key}: {f.detail}")
    if len(open_) > limit:
        say(f"  ... {len(open_) - limit} more")
    return sum(1 for f in open_ if f.level == "error")


def as_json(findings):
    return [f.__dict__ for f in findings]


def main(argv):
    import dialog_map as M
    path = argv[0]
    data = json.load(open(path, encoding="utf-8"))
    if "--script" in argv:
        data = data[argv[argv.index("--script") + 1]]
    pre = M.pr_lines("en")
    dmap = M.load_map()
    lines = {k: v if isinstance(v, list) else PAGE_BREAK.split(v) for k, v in data.items()}
    return 1 if report(check(lines, pre, {}, dmap), os.path.basename(path)) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
