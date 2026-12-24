"""SNES dialogue -> the PR story keys with the same Japanese, for any SNES-era Pixel Remaster (shared core).

A fan or official SNES English and the PR's English are two translations: comparing them by words (snes_line_map.build)
leaves many lines out and ties some to the wrong key. The PR's Japanese follows the Super Famicom's nearly character
for character, and a line keeps its number in every version of a game's ROM. So where the Japanese ROM is at hand a
line is matched through it: the ROM's text codes are learned from the PR's own story_mes_ja (snes_japanese.py, which FF
VI's dialog_map.py uses too), and each SNES line gets the run of one scene's PR keys that says the same, no more and no less.

    lines = {SNES line id: [glyph code, ...]}      (codes: any strings; NEWLINE for a row or page break)
    table = learn(lines, ja, anchors)              anchors: {line id: [PR keys]}, a rough map to start from
    match(decoded, ja) -> {line id: Match(keys, score, others)}

Only ids and keys come out: nothing of either game's text is written.
"""
import collections
import functools
import re
from dataclasses import dataclass, field

import snes_japanese as J
from snes_japanese import UNKNOWN, kana

NEWLINE = "\n"
HERO = "＠"               # the hero's name, one character in both scripts: the caller puts it for the PR's own tag
TAG = re.compile(r"<[^>]*>|\\n")
SPEAKER = re.compile(r"(^|\n)[^\n「]{1,9}「")           # a SNES line names its speaker; the PR keeps it in story_cha
NOISE = re.compile(r"[\s　「」『』…・。、！？!?.,ーｰ〜~\-]")
WIDE = {chr(0xFF10 + i): str(i) for i in range(10)}
MAX_RUN = 14             # PR keys one SNES line may be split over
SURE = 0.8               # a match that is the same text
RELATED = 0.3            # as little as two lines tied by their English may share
GOOD = 0.55              # the same line, reworded or with kanji for kana


def clean(text):
    """A PR message line without its tags."""
    return TAG.sub("", text)


def plain(text):
    """The characters that carry a line's words: no speakers, spaces, dots or long marks; katakana as hiragana."""
    t = NOISE.sub("", SPEAKER.sub(r"\1", text))
    return "".join(J.KATA.get(WIDE.get(c, c), WIDE.get(c, c)) for c in t)


@functools.lru_cache(maxsize=1 << 16)
def _grams(s):
    return collections.Counter(s[i:i + 2] for i in range(len(s) - 1)) if len(s) > 1 else collections.Counter([s] if s else [])


def _f1(a, b):
    n = sum(a.values()) + sum(b.values())
    return 2.0 * sum(min(n, b[g]) for g, n in a.items() if g in b) / n if n else 0.0


def _numbers(s):
    return re.findall(r"\d+", s)


def similarity(a, b):
    """How much two plain() lines are the same text: 1.0 the same, over their characters or over their kana alone.
    Lines that name different numbers ("160 gil", "10 gil") aren't the same however alike they are."""
    if not a or not b:
        return 1.0 if a == b else 0.0
    if a == b:
        return 1.0
    na, nb = _numbers(a), _numbers(b)
    if na and nb and na != nb:
        return 0.0
    raw = _f1(_grams(a), _grams(b))
    ka, kb = kana(a), kana(b)
    if min(len(ka), len(kb)) < 4:
        return raw
    # kana alone is a weaker witness: the kanji it leaves out may differ
    return max(raw, 0.97 * _f1(_grams(ka), _grams(kb)))


def learn(lines, ja, anchors, speakers=None, rounds=5, longest=70):
    """{code: text} (snes_japanese.learn) from lines set against the PR text of their anchor keys. speakers: {PR key:
    name}, since the SNES writes the speaker in the line. longest: longer lines cost much and teach little."""
    pairs, heads = [], collections.defaultdict(collections.Counter)
    for i, keys in sorted(anchors.items()):
        codes = [c for c in lines.get(i, ()) if c != NEWLINE]
        text, last = "", None
        for k in keys:
            who = clean((speakers or {}).get(k, ""))
            text += (who + "「" if who and who != last else "") + clean(ja.get(k, ""))
            last = who
        text = text.replace("　", "").replace(" ", "")
        if 0 < len(codes) <= longest and text and 0.4 <= len(text) / len(codes) <= 2.5:
            pairs.append((codes, text))
            who = clean((speakers or {}).get(keys[0], ""))
            if who:
                heads[codes[0]][who + "「"] += 1
    # a code used for little but starting one speaker's lines writes the name with its bracket
    uses = collections.Counter(c for codes, _t in pairs for c in codes)
    fixed = {c: v.most_common(1)[0][0] for c, v in heads.items()
             if v.most_common(1)[0][1] >= max(5, 0.6 * uses[c])}
    return J.learn(pairs, fixed, rounds)


def decode(codes, table):
    return J.decode(codes, {**table, NEWLINE: NEWLINE})


def scene(key):
    """The scene a story key belongs to: its name without the last number."""
    return key.rsplit("_", 1)[0]


@dataclass
class Match:
    keys: list                          # the PR keys that say the line, in order
    score: float                        # similarity of their text to the line's
    others: list = field(default_factory=list)     # other runs of keys with (nearly) the same text
    length: int = 0                     # the line's own length, plain


class Keys:
    """The PR side of match(): each key's plain text and its bigram counts, joined without counting again."""

    def __init__(self, ja):
        self.scenes = collections.defaultdict(list)
        for k in ja:
            self.scenes[scene(k)].append(k)
        self.at = {k: (s, n) for s, ks in self.scenes.items() for n, k in enumerate(ks)}
        self.text = {k: plain(clean(v)) for k, v in ja.items()}
        self.kana = {k: kana(t) for k, t in self.text.items()}
        self.grams = {k: (set(_grams(self.text[k])), set(_grams(self.kana[k]))) for k in ja}
        # the fewest shared bigrams that can reach candidates()' share
        self.least = {k: 0.3 * min([len(ga)] + [len(gb)] * (len(gb) > 2)) for k, (ga, gb) in self.grams.items()}
        self.index = collections.defaultdict(set)
        for k, gs in self.grams.items():
            for g in gs[0] | gs[1]:
                self.index[g].add(k)

    def candidates(self, want, limit=16):
        """The keys that share most of their own bigrams with a line, the ones that cover most of it first."""
        a, b = set(_grams(want)), set(_grams(kana(want)))
        hits = collections.Counter(k for g in a | b for k in self.index[g])
        scored = []
        for k, shared in hits.items():
            if shared < self.least[k]:
                continue
            ga, gb = self.grams[k]
            n = max(len(ga & a), len(gb & b) if len(gb) > 2 else 0)
            share = max(len(ga & a) / len(ga) if ga else 0, len(gb & b) / len(gb) if len(gb) > 2 else 0)
            if share >= 0.3:
                scored.append((-n, k))
        return [k for _n, k in sorted(scored)[:limit]]


def related(text, keys, ja):
    """Do these keys' texts share enough of a decoded line to be a loose translation of it?"""
    return similarity(plain(text), "".join(plain(clean(ja.get(k, ""))) for k in keys)) >= RELATED


def agrees(found, english):
    """Is a reworded match (GOOD to SURE) the same line? A long line is; a short one shares its few characters with
    many, so it needs a near text or its English to agree (english: the two texts' snes_line_map.score)."""
    return found.score >= GOOD and (found.length >= 8 or found.length >= 5 and found.score >= 0.7 or english >= 0.2)


def match(decoded, ja, prefer=None, min_score=GOOD):
    """{line id: Match} for decoded lines ({id: text}): the run of one scene's keys whose text is most like the line's.
    prefer(line id, keys) -> a number: of equally good runs the one it rates highest wins (the line's own room)."""
    pr = ja if isinstance(ja, Keys) else Keys(ja)
    out = {}
    for i, text in decoded.items():
        want = plain(text)
        if not want.replace(UNKNOWN, ""):
            continue
        most = 1.6 * len(want) + 6
        runs = {}
        for k in pr.candidates(want):
            s, n = pr.at[k]
            ks = pr.scenes[s]
            for a in range(max(0, n - MAX_RUN + 1), n + 1):
                if not pr.text[ks[a]] or sum(len(pr.text[x]) for x in ks[a:n + 1]) > most:
                    continue
                joined = "".join(pr.text[x] for x in ks[a:n])
                for b in range(n + 1, min(len(ks), a + MAX_RUN) + 1):
                    joined += pr.text[ks[b - 1]]
                    if len(joined) > most and b > n + 1:
                        break
                    if len(joined) < 0.35 * len(want):
                        continue            # too short to reach GOOD
                    if (s, a, b) not in runs and pr.text[ks[b - 1]]:
                        runs[s, a, b] = similarity(want, joined)
        if not runs:
            continue
        top = max(runs.values())
        if top < min_score:
            continue
        near = [([k for k in pr.scenes[s][a:b] if pr.text[k]], v) for (s, a, b), v in runs.items() if v >= top - 0.02]
        near.sort(key=lambda r: (-(prefer(i, r[0]) if prefer else 0), -round(r[1], 2), len(r[0]), r[0]))
        out[i] = Match(near[0][0], round(near[0][1], 3), [r[0] for r in near[1:]], len(want))
    return out
