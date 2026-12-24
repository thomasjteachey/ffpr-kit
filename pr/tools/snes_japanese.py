"""The Japanese text of a Super Famicom game, read without its font (shared by every SNES-era Pixel Remaster's line
map: FF VI's dialog_map.py, FF V's through snes_line_map_ja.py).

The PR's Japanese follows the Super Famicom's nearly character for character, so what each of a ROM's glyph codes
writes is learned from the PR's own story_mes_ja: lines the English already ties give pairs of (codes, text), and the
codes vote. A game's reader cuts its ROM into codes (any strings); how lines are then matched is the caller's.
"""
import collections
import difflib
import functools
from dataclasses import dataclass

UNKNOWN = "□"            # a code the pairs don't settle
KATA = {chr(c): chr(c - 0x60) for c in range(0x30A1, 0x30F7)}


@dataclass(frozen=True)
class Rules:
    """How learn() reads the evidence. The defaults suit a ROM with a dictionary of whole words (FF V's)."""
    share: float = 0.4      # the part of its votes a code's text needs
    alike: float = 0.3      # a line whose decoding is less like its text than this teaches nothing
    wide: int = 8           # the most characters one code may write
    grow: int = 6           # the most characters no code accounts for that a neighbouring code may take (0: none)


@functools.lru_cache(maxsize=1 << 16)
def kana(text):
    """A text's kana alone, katakana as hiragana: one script writes kanji or katakana where the other writes kana
    (許して/ゆるして, ウソ/うそ). Other marks stay."""
    return "".join(KATA.get(c, c) for c in text if not ("一" <= c <= "鿿" or c == UNKNOWN))


def decode(codes, table):
    return "".join(table.get(c, UNKNOWN) for c in codes)


def learn(pairs, fixed=None, rounds=5, rules=Rules()):
    """{code: text}: what each glyph code writes, voted by [(codes, text)] lines set against the PR's text. A code may
    write more than one character (the ROM's dictionary codes). fixed: {code: text} known beforehand. rules: how far
    a line's evidence is trusted (Rules)."""
    fixed = fixed or {}
    votes = collections.defaultdict(collections.Counter)
    for codes, text in pairs:
        if len(codes) == len(text):
            for a, b in zip(codes, text):
                votes[a][b] += 1
    table = {a: v.most_common(1)[0][0] for a, v in votes.items() if v.most_common(1)[0][1] >= 2}
    table.update(fixed)
    for _ in range(rounds):
        votes = collections.defaultdict(collections.Counter)
        for codes, text in pairs:
            for code, says in _says(codes, text, table, rules):
                votes[code][says] += 1
        new = {}
        for a, v in votes.items():
            s, n = v.most_common(1)[0]
            if n >= 2 and n >= rules.share * sum(v.values()):
                new[a] = s
        new.update(fixed)
        if new == table:
            break
        table = new
    return table


def _says(codes, text, table, rules):
    """[(code, what it writes here)] of one line decoded with the table so far and laid along its text"""
    dec, owner = [], []
    for n, c in enumerate(codes):
        s = table.get(c, "\0")
        dec += s
        owner += [n] * len(s)
    sm = difflib.SequenceMatcher(None, dec, text, autojunk=False)
    if rules.alike and sm.ratio() < rules.alike:
        return []
    says = {}                        # {code's place: what it writes here}
    ops = sm.get_opcodes()
    for op, a1, a2, b1, b2 in ops:
        here = sorted(set(owner[a1:a2]))
        if op == "equal":
            for n in here:           # as long a piece of the text as the code writes, from where it begins to agree
                p = owner.index(n, a1)
                says[n] = text[b1 + p - a1:b1 + p - a1 + len(table[codes[n]])]
        elif op == "replace" and (b2 - b1) % len(here) == 0 and (b2 - b1) // len(here) <= rules.wide:
            each = (b2 - b1) // len(here)
            says.update((n, text[b1 + each * k:b1 + each * (k + 1)]) for k, n in enumerate(here))
    grown = []
    for op, a1, a2, b1, b2 in ops:
        if op == "insert" and b2 - b1 <= rules.grow:
            # text no code accounts for: one of its neighbours writes more than the table says
            if a1 > 0 and says.get(owner[a1 - 1]):
                grown.append((owner[a1 - 1], says[owner[a1 - 1]] + text[b1:b2]))
            if a1 < len(owner) and says.get(owner[a1]):
                grown.append((owner[a1], text[b1:b2] + says[owner[a1]]))
    for n, _t in grown:
        says.pop(n, None)
    return [(codes[n], t) for n, t in list(says.items()) + grown]
