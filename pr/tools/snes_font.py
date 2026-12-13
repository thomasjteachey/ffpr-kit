"""Read the letters a mod drew into its font (kit tool, any SNES game).

Some mods pack two or three narrow letters into one 8x8 font tile ("li", "ll", "ing") so longer
names fit the menus, and put those tiles at codes the game's character table leaves unused. A
porter that decodes names with the vanilla table then shows `\\x8B` where the player sees "li".
This module reads each changed tile as the letters it shows, using the mod's own single-letter
tiles as the templates (no OCR model, no hand-made table):

    import snes_font as F
    tiles_mod = F.tiles_2bpp(mod_bytes, offset, 256)
    tiles_van = F.tiles_2bpp(vanilla_bytes, offset, 256)
    letters = {code: "A", ...}                 # the single letters of the game's table
    extra = F.read_ligatures(tiles_mod, tiles_van, letters)   # {code: "li", ...}

A tile is split into runs of letters left to right; each letter must match a template's columns
exactly (or with one stray pixel), letters may touch or be one blank column apart. Tiles that
don't read as letters (icons, window parts) are left out.
"""


def tiles_2bpp(data, off, count):
    """count 8x8 2bpp tiles -> [[row of 8 colour indexes] x 8]."""
    out = []
    for t in range(count):
        b = data[off + 16 * t:off + 16 * t + 16]
        if len(b) < 16:
            break
        out.append([[((b[2 * y] >> (7 - x)) & 1) | (((b[2 * y + 1] >> (7 - x)) & 1) << 1) for x in range(8)]
                    for y in range(8)])
    return out


def tiles_1bpp(data, off, count, height=8):
    out = []
    for t in range(count):
        b = data[off + height * t:off + height * (t + 1)]
        out.append([[(b[y] >> (7 - x)) & 1 for x in range(8)] for y in range(height)])
    return out


def _background(tiles, sample):
    from collections import Counter
    c = Counter(px for code in sample for row in tiles[code] for px in row)
    return c.most_common(1)[0][0]


def _columns(tile, bg):
    """A tile as column bitmasks (bit y set = ink), height rows."""
    return [sum(1 << y for y in range(len(tile)) if tile[y][x] != bg) for x in range(len(tile[0]))]


def _trim(cols):
    s = 0
    while s < len(cols) and not cols[s]:
        s += 1
    e = len(cols)
    while e > s and not cols[e - 1]:
        e -= 1
    return cols[s:e]


def _bits(x):
    return bin(x).count("1")


ORDER = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-'.!?%/:,"


def _templates(tiles, letters, bg):
    out = []
    for code, ch in letters.items():
        if code < len(tiles):
            cols = _trim(_columns(tiles[code], bg))
            if cols:
                out.append((ch, cols))
    out.sort(key=lambda t: (ORDER.index(t[0]) if t[0] in ORDER else 99))
    return out


def _scaled(t, w):
    """A template's columns squeezed or stretched to w columns (two samplings)."""
    n = len(t)
    a = [t[min(n - 1, i * n // w)] for i in range(w)]
    b = [t[min(n - 1, (2 * i + 1) * n // (2 * w))] for i in range(w)]
    c = [t[min(n - 1, -(-(i * (n - 1)) // max(1, w - 1)))] for i in range(w)]
    return (a, b, c)


def _cost(seg, t):
    """Mismatch of a segment against a template squeezed to its width (0 = same picture)."""
    ink = sum(_bits(c) for c in seg) + sum(_bits(c) for c in t)
    best = min(sum(_bits(x ^ y) for x, y in zip(seg, v)) for v in _scaled(t, len(seg)))
    # a letter drawn much narrower or wider than its template is less likely
    return (best + 0.5 * abs(len(seg) - len(t))) / max(1, ink / 2)


def _classify(seg, templates, k=4):
    return sorted((_cost(seg, t), ch) for ch, t in templates)[:k]


def read_tile(cols, templates, limit=0.3, lm=None, k=6):
    """The letters a tile's columns show (letters packed into one tile, maybe narrower than the
    font's own), or None. lm(text) -> a penalty for unlikely spellings (bigram_model)."""
    c = read_tile_candidates(cols, templates, limit, k)
    if not c:
        return None
    if lm is not None:
        c = sorted(c, key=lambda x: x[0] + lm(x[1]))
    return c[0][1]


def read_tile_candidates(cols, templates, limit=0.3, k=6):
    """[(cost, letters)] best first."""
    cols = _trim(cols)
    if not cols:
        return []
    runs, cur = [], []
    for c in cols:
        if c:
            cur.append(c)
        elif cur:
            runs.append(cur); cur = []
    if cur:
        runs.append(cur)
    beam = [(0.0, "")]
    for run in runs:
        opts = _read_run(run, templates, limit, 3, k)
        if not opts:
            return []
        beam = sorted(((max(a, b), s + t) for a, s in beam for b, t in opts), key=lambda x: _rank(x))[:k]
    return sorted(beam, key=_rank)


def _rank(c):
    cost, text = c
    upper_inside = sum(1 for ch in text[1:] if ch.isupper())
    return cost + 0.06 * len(text) + 0.15 * upper_inside


def _read_run(run, templates, limit, depth, k=6):
    """[(cost, letters)] for one run of touching columns: one letter, or split into up to depth."""
    out = [(c, ch) for c, ch in _classify(run, templates) if c <= limit]
    if depth > 1 and len(run) >= 4:
        for cut in range(2, len(run) - 1):
            for a in _read_run(run[:cut], templates, limit, 1, 2):
                for b in _read_run(run[cut:], templates, limit, depth - 1, 2):
                    out.append((max(a[0], b[0]) + 0.05, a[1] + b[1]))
    return sorted(out, key=_rank)[:k]


def bigram_model(corpus, weight=0.15):
    """A spelling penalty from a text corpus: weight x mean -log P(letter | previous letter)."""
    import math
    from collections import Counter
    pairs, singles = Counter(), Counter()
    for w in corpus:
        w = "^" + w + "$"
        for a, b in zip(w, w[1:]):
            pairs[a, b] += 1
            singles[a] += 1

    def lm(text, before="", after=""):
        w = (before[-1:] or "") + text + (after[:1] or "")
        if len(w) < 2:
            return 0.0
        t = sum(-math.log((pairs[a, b] + 0.1) / (singles[a] + 5.0)) for a, b in zip(w, w[1:]))
        return weight * t / (len(w) - 1)
    return lm


def read_ligatures(tiles_mod, tiles_van, letters, codes=None, lm=None):
    """{code: letters} for each tile the mod changed that reads as letters. letters: {code: char}
    of the game's single-letter tiles (their mod drawings are the templates)."""
    sample = [c for c in letters if c < len(tiles_mod)][:20]
    bg = _background(tiles_mod, sample)
    templates = _templates(tiles_mod, letters, bg)
    out = {}
    for code in (codes if codes is not None else range(len(tiles_mod))):
        if code in letters or code >= len(tiles_mod):
            continue
        if code < len(tiles_van) and tiles_mod[code] == tiles_van[code]:
            continue
        text = read_tile(_columns(tiles_mod[code], bg), templates, lm=lm)
        if text and len(text) >= 1:
            out[code] = text
    return out


def ligature_candidates(tiles_mod, tiles_van, letters, codes=None, k=6):
    """{code: [(cost, letters)]} for each changed tile that reads as letters."""
    sample = [c for c in letters if c < len(tiles_mod)][:20]
    bg = _background(tiles_mod, sample)
    templates = _templates(tiles_mod, letters, bg)
    out = {}
    for code in (codes if codes is not None else range(len(tiles_mod))):
        if code in letters or code >= len(tiles_mod):
            continue
        if code < len(tiles_van) and tiles_mod[code] == tiles_van[code]:
            continue
        c = read_tile_candidates(_columns(tiles_mod[code], bg), templates, k=k)
        if c:
            out[code] = c
    return out


def resolve(cands, strings, decode, lm, vocab=(), rounds=4, used_only=True):
    """Pick one reading per code from its candidates so the strings using it (a list of bytes: the
    mod's names) spell most like the corpus: words found in vocab (lower case) cost nothing, others
    their lm penalty plus a fixed charge. decode(bytes, {code: text}) -> str. Returns {code: text}."""
    vocab = set(vocab)
    use = {c: [s for s in strings if c in s] for c in cands}
    pick = {c: v[0][1] for c, v in cands.items()}

    def word_cost(w):
        if w.lower() in vocab:
            return 0.0
        return lm(w) + 0.4

    for _ in range(rounds):
        changed = False
        for c, opts in cands.items():
            if not use[c]:
                continue

            def score(text):
                trial = dict(pick)
                trial[c] = text
                return sum(word_cost(w) for s in use[c] for w in _words(decode(s, trial)))

            best = min(opts, key=lambda o: _rank(o) + score(o[1]) / max(1, len(use[c])))
            if best[1] != pick[c]:
                pick[c] = best[1]; changed = True
        if not changed:
            break
    return {c: t for c, t in pick.items() if use[c] or not used_only}


def _words(text):
    """Words of a name, split at spaces and at a capital inside a word (FireClaw -> Fire, Claw)."""
    import re
    return re.findall(r"[A-Z]?[a-z']+|[A-Z]+(?![a-z])", text)


# --- whole strings ------------------------------------------------------------------------------
# A mod with a proportional-looking menu font draws a word across several tiles: one letter may
# start in one tile and end in the next. So strings are read as a strip of columns, not per tile.


class StripReader:
    """Reads strings drawn with a mod's font (the tile per code), letters from its single-letter tiles.

        r = StripReader(tiles_mod, letters, lm=bigram_model(corpus), vocab=words)
        r.read(codes)                  # -> "Apocalypse"
        r.code_letters(strings)        # -> {code: "li", ...} by where each letter's middle falls
    """

    def __init__(self, tiles, letters, lm=None, vocab=(), space_gap=5, limit=0.3):
        self.tiles = tiles
        sample = [c for c in letters if c < len(tiles)][:20]
        self.bg = _background(tiles, sample)
        self.templates = _templates(tiles, letters, self.bg)
        self.lm = lm or (lambda w: 0.0)
        self.vocab = set(vocab)
        self.space_gap = space_gap
        self.limit = limit
        self._cols = {}
        self._memo = {}

    def cols(self, code):
        if code not in self._cols:
            self._cols[code] = _columns(self.tiles[code], self.bg) if code < len(self.tiles) else [0] * 8
        return self._cols[code]

    def runs(self, codes):
        """[(first column, columns)] of the strip's ink runs, and the gap before each."""
        strip = [c for code in codes for c in self.cols(code)]
        out, cur, start, gap, gaps = [], [], 0, 0, []
        for i, c in enumerate(strip):
            if c:
                if not cur:
                    start = i
                    gaps.append(gap)
                cur.append(c)
                gap = 0
            else:
                if cur:
                    out.append((start, cur)); cur = []
                gap += 1
        if cur:
            out.append((start, cur))
        return out, gaps

    def read_candidates(self, codes, k=8):
        runs, gaps = self.runs(codes)
        beam = [(0.0, "", [])]          # cost, text, [(letter, centre column)]
        for (start, run), gap in zip(runs, gaps):
            opts = _read_run_pos(run, self.templates, self.limit, 5, k, self._memo)
            if not opts:
                return []
            sep = " " if gap >= self.space_gap and beam[0][1] else ""
            nb = []
            for a, t, pos in beam:
                for b, txt, cuts in opts:
                    p2 = pos + ([(" ", start)] if sep else []) + [(ch, start + c) for ch, c in zip(txt, cuts)]
                    nb.append((a + b, t + sep + txt, p2))
            beam = sorted(nb, key=lambda x: x[0] + 0.06 * len(x[1]))[:k * 4]
        return sorted(beam, key=lambda x: self._score(x))[:k]

    def _score(self, cand):
        cost, text, _ = cand
        words = _words(text)
        n = max(1, sum(len(w) for w in words))
        lang = sum(0.0 if w.lower() in self.vocab else self.lm(w) * len(w) + 0.4 for w in words) / n
        odd = sum(1 for a, b in zip(text, text[1:]) if (a.islower() and b.isupper()) or (a.isalpha() and b.isdigit())
                  or (a.isdigit() and b.isalpha()))
        return 3 * cost + lang + 0.2 * odd

    def read(self, codes):
        c = self.read_candidates(codes)
        return c[0][1] if c else None

    def code_letters(self, strings, known=()):
        """{code: letters} for the codes of these strings not in known, each letter credited to the
        tile its middle column falls in; the most common reading per code wins."""
        from collections import Counter, defaultdict
        votes = defaultdict(Counter)
        for codes in strings:
            if all(c in known for c in codes):
                continue
            c = self.read_candidates(codes)
            if not c:
                continue
            per = defaultdict(str)
            for ch, col in c[0][2]:
                if ch != " ":
                    per[col // 8] += ch
            for i, code in enumerate(codes):
                if code not in known:
                    votes[code][per.get(i, "")] += 1
        return {code: v.most_common(1)[0][0] for code, v in votes.items() if v.most_common(1)[0][0]}


def _read_run_pos(run, templates, limit, depth, k=6, _memo=None):
    """[(cost, letters, [centre column of each letter])] for one run of touching columns."""
    memo = {} if _memo is None else _memo
    key = (tuple(run), depth)
    if key in memo:
        return memo[key]
    out = [(c, ch, [len(run) // 2]) for c, ch in _classify(run, templates) if c <= limit]
    if depth > 1 and len(run) >= 4:
        for cut in range(2, len(run) - 1):
            for a in _read_run_pos(run[:cut], templates, limit, 1, 2, memo):
                for b in _read_run_pos(run[cut:], templates, limit, depth - 1, 3, memo):
                    out.append((max(a[0], b[0]) + 0.05, a[1] + b[1], a[2] + [cut + x for x in b[2]]))
    res = sorted(out, key=lambda o: _rank(o[:2]))[:k]
    memo[key] = res
    return res
