"""FF IV SNES dialogue as the remaster shows it.

The SNES text is laid out by hand for a window of 26 letters and 4 lines: words cut at the edge ("al-\\nright"), no blank
after a comma to save a letter, a picture and a short name for a thing ("\\blackMeteo"), blank lines to start a new window.
The remaster's window wraps by itself, holds about 170 letters a page and wants whole names. compose() turns one into the
other; what it can't tell by itself (a word it doesn't know, a mod's own phrase) comes in as data.

  T = Texts(tags, names, words, phrases)
  T.compose(snes_text) -> PR message text;  T.unknown: cut words it had to guess at (joined), T.hyphens: those it kept the
  hyphen of, since both halves are words, T.short: short names it knows nothing of
  speeches(PR message text) -> [(who says it, the words)]: the SNES writes the name into the text ("Cecil: ..."), the remaster
  shows it on the window's name plate (story_cha), one name a message
"""
import re
import string

PAGE = 160                      # letters on a page before it is split at the end of a sentence (the PR's longest page: 179)
LINES = 3                       # lines of a page kept apart; a longer list runs on
WIDTH = 26                      # letters on a line of the SNES window
TURN = "<P>\\n"                 # the PR's page break
CODES = re.compile(r"\\(?:(line)|char(\d\d)|(song|wait)\[[0-9A-Fa-f]{2}\]|x([0-9A-Fa-f]{2})|(item)(?![a-z])|(gp)(?![a-z])|(0))")
SPEAKER = re.compile(r"(\?{2,}|(?:\(?[A-Z][\w.')]*)(?: (?:\(?[A-Z&][\w.')(]*|of|the|and)){0,3}):(?=\S|$)")
NAMED = re.compile(SPEAKER.pattern.replace(r"(?=\S|$)", r"(?=\s)"))          # the same once composed: "Name: words"
SMALL = set("a an the of to in for by with over and from his her their its your my learned joined Received Obtained".split())
NOT_SPEAKERS = {"CAUTION", "NOTE", "WARNING"}
NEWS = re.compile(r"(?:\([A-Z]+\)|[A-Z]\w+)(?: [A-Z(][\w)]*){0,2} (?:joined|learned|became|recalled|mastered)\b|(?:Received|Obtained|Lost|Also received)\b")
TITLE = re.compile(r"(?:^|\\n)- [^\\]+ -(?:\\n|$)| - [^.!?\\]+ - \w+!$")               # a thing's name alone on its line, between dashes: got or learned


CONTROLS = {"n", "line", "blank", "item", "gp", "tail"}         # char table names that are no pictures


def says_something(text):
    """Has an SNES line letters at all (some are empty, or only wait)?"""
    return bool(re.search(r"[A-Za-z0-9!?\u2026.]", re.sub(r"\\n", "", CODES.sub("", text))))


def norm(name):
    """A name's letters and digits, for finding "Cure2" as "Cure-2"."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def words_of(texts):
    out = set()
    for t in texts:
        t = re.sub(r"<[^>]*>|\\n|\([A-Z_ ]+\)", " ", t)
        out.update(w.lower().strip("'") for w in re.findall(r"[A-Za-z][A-Za-z']*", t))
    return out


class Texts:
    def __init__(self, tags, names, words, phrases=None, symbols=()):
        """tags: {character: what the PR writes for its name}; names: {(symbol or None, norm(short name)): the full name};
        words: known words (lower case), to tell a cut word from one with a hyphen; phrases: {SNES text: PR text}, taken as
        they stand before anything else (a blank also stands for a line's end); symbols: the names of the picture codes ("black", "key")."""
        self.tags, self.names, self.words = tags, names, set(words)
        self.phrases = {a.replace("\\n", "\n"): b.replace("\\n", "\n") for a, b in (phrases or {}).items()}
        self.phrase = re.compile("|".join(re.escape(a).replace("\\ ", "[ \n]") for a in sorted(self.phrases, key=len, reverse=True)) or r"(?!)")
        self._flat = {re.sub(r"\s", " ", a): b for a, b in self.phrases.items()}
        syms = "|".join(sorted(map(re.escape, symbols), key=len, reverse=True))
        self.symbol = re.compile(rf"\\({syms})") if syms else None
        self.unknown, self.short, self.hyphens = {}, {}, {}

    # --- pieces ---------------------------------------------------------------------------------
    def compose(self, text):
        t = text
        # line breaks first: "\n" + "one" is no code of its own
        t = re.sub(r"\\n", "\n", t)
        t = self.phrase.sub(lambda m: self._flat[re.sub(r"\s", " ", m.group(0))], t)
        t = CODES.sub(self._code, t)
        t = t.replace("\u2026", "...")
        pages = [self.flow(p) for part in re.split(r"\f+", t) for p in self.turns(part)]
        out = []
        for p in self.together(p for p in pages if p):
            out += self.split(p)
        return TURN.join(p.replace("\n", "\\n") for p in out)

    def _code(self, m):
        line, char, timed, raw, item, gp, end = m.groups()
        if line:
            return "\f"
        if char:
            return self.tags.get(int(char)) or self.short.setdefault(f"character {int(char)}", 1) and "(?)"
        if item:
            return "(ITEM_N)"
        if gp:
            return "(NUM)"
        return ""

    def turns(self, part):
        """A window's text cut where somebody else begins to speak, or the game itself does ("... joined!", "Received ...")."""
        out, cur = [], []
        for line in part.split("\n"):
            m = SPEAKER.match(line)
            ended = not cur or not cur[-1].strip() or cur[-1].rstrip()[-1] in ".!?-\""
            if (m and m.group(1) not in NOT_SPEAKERS or ended and NEWS.match(line)) and any(x.strip() for x in cur):
                out.append(cur)
                cur = []
            cur.append(line)
        return out + [cur]

    @staticmethod
    def together(pages):
        """A page that only leads up to the next one ("Also received...", a line without an end) shares the window with it."""
        out = []
        for p in pages:
            if out and len(out[-1]) + len(p) < PAGE and not SPEAKER.match(p) and (
                    out[-1][-1].isalnum() or re.fullmatch(r"(?:Also )?(?:[Rr]eceived|[Oo]btained)\.\.\.", out[-1].split("\n")[-1])):
                out[-1] += "\n" + p
            else:
                out.append(p)
        return out

    def flow(self, lines):
        """One page's lines joined where the SNES broke them for its window, kept apart where they are lines (a title, a list)."""
        out = ""
        prev = None
        for raw in lines:
            line = self.spell_out(raw).strip()
            if not line:
                if prev is not None and out:
                    prev = ("", prev[1])
                continue
            centred = raw.startswith("  ") and len(raw.strip()) < WIDTH - 2
            if prev is None:
                out = line
            else:
                out = self.join(out, line, prev, (raw, centred))
            prev = (raw, centred)
        return self.tidy(out)

    def join(self, out, line, prev, this):
        cut = re.search(r"([A-Za-z']+)-$", out)
        nxt = re.match(r"[a-z']+", line)
        if cut and nxt:
            whole = (cut.group(1) + nxt.group(0)).lower()
            if whole in self.words or whole.rstrip("s") in self.words:
                return out[:-1] + line
            if not (cut.group(1).lower() in self.words and nxt.group(0) in self.words):
                self.unknown[whole] = self.unknown.get(whole, 0) + 1
                return out[:-1] + line
            self.hyphens[f"{cut.group(1)}-{nxt.group(0)}"] = whole
            return out + line
        if line.startswith("...") and out[-1].isalnum():
            return out + line
        first, last = line.split(" ")[0], out.split()[-1]
        ended = out[-1] in ".!?,:;-\"'"
        leads = first[:1].islower() or last in SMALL                     # the sentence goes on
        if self.listed(this[0], ended) or self.listed(prev[0], ended):
            return out + ("\n" if not leads else " ") + line
        if prev[1] or this[1]:                                          # a centred line stands alone
            return out + (" " if leads else "\n") + line
        fits = len(prev[0]) + 1 + len(this[0].split(" ")[0]) <= WIDTH - 2
        if fits and not ended and not leads and (first[:1].isupper() or first[:1].isdigit()) and not first.startswith("I") and prev[0]:
            return out + "\n" + line
        return out + " " + line

    def listed(self, raw, ended=True):
        """Is this line one of a list? ("1x Tent", "- Name -", or a thing with its picture and nothing else)"""
        return bool(re.match(r"\s*(\d+x |\d-[A-Z]|- +\S)", raw) or ended and self.symbol and
                    re.fullmatch(r"\s*" + self.symbol.pattern + r" ?[A-Z0-9][\w'-]*(?: [A-Z][\w'-]*){0,2}!?(?: and)?\s*", raw))

    def spell_out(self, line):
        """Pictures and short names -> the thing's full name."""
        if not self.symbol:
            return line

        def one(m):
            sym, rest = m.group(1), m.group(2)
            got = self.name(sym, rest)
            return got if got is not None else rest
        t = re.sub(self.symbol.pattern + r" ?((?:[^\\\n])*)", one, line)

        def camel(m):
            w = m.group(0)
            full = self.names.get((None, norm(w)))
            if full is None:
                self.short[w] = self.short.get(w, 0) + 1
            return full or w
        return re.sub(r"\b[A-Z][a-z]+[A-Z][A-Za-z]*\b", camel, t)

    def name(self, sym, rest):
        """`rest` with the name it begins with spelled out, or None. The longest that is a name, first among the things with
        this picture."""
        ends = [m.end() for m in re.finditer(r"[A-Za-z0-9](?![A-Za-z0-9'\-])", rest)][:4]
        for s in (sym, None):
            for e in reversed(ends):
                w, tail = rest[:e], rest[e:]
                for cut in (w, re.sub(r"'s$", "", w), re.sub(r"s$", "", w)):
                    full = self.names.get((s, norm(cut)))
                    if full:
                        again = re.match(rf" {full.split()[-1]}\b", tail)   # ("Loki" is "Loki's Harp": then "Loki Harp" too)
                        return full + w[len(cut):] + (tail[again.end():] if again else tail)
        return None

    @staticmethod
    def tidy(t):
        t = re.sub(r"^\?{2,}:", "???:", re.sub(r"[ \t]+", " ", t))
        t = re.sub(r"\.{4,}|\.\.\.(?: \.\.\.)+", "...", t)
        t = re.sub(r"([,;!?])(?=[A-Za-z(])", r"\1 ", t)
        t = re.sub(r"(?<![A-Z.])\.(?=[A-Z(])", ". ", t)                   # (not in W.Meteo)
        t = re.sub(r"(\.\.\.)(?=[A-Z(])", r"\1 ", t)
        t = re.sub(r"(?<=[A-Za-z)])'(?=(?:Sides|Tis|Twas)\b)", " '", t)
        t = re.sub(r"([.!?])'(?=[A-Z])", r"\1 '", t)
        t = re.sub(r"^\.\.\. (?=\S)", "...", t)                         # a page that begins with them keeps the word close
        t = re.sub(r"^([^:\n]{1,30}):(?=\S)", lambda m: m.group(0) + " " if SPEAKER.match(m.group(0) + "x") else m.group(0), t)
        t = re.sub(r"(?<=: )\.\.\. (?=\S)", "...", t)
        t = re.sub(r"(?<!:) +([,.!?])(?!\.)", r"\1", t)
        return "\n".join(x.strip() for x in t.split("\n")).strip()

    @staticmethod
    def split(page):
        """Pages of at most PAGE letters, cut behind a sentence."""
        out = []
        if page.count("\n") >= LINES:
            head, *rest = page.split("\n")
            page = head + "\n" + " ".join(rest) if head.endswith("...") else " ".join([head] + rest)
        while len(page) > PAGE:
            ends = [m.end() for m in re.finditer(r"(?<!Mt)(?<!Dr)[.!?][\"']?(?= |\n)", page[:PAGE])]
            ends = [e for e in ends if e > PAGE // 4] or [m.start() for m in re.finditer(r"\n", page[:PAGE])][-1:]
            if not ends:
                ends = [page.rfind(" ", 0, PAGE)]
            out.append(page[:ends[-1]].strip())
            page = page[ends[-1]:].strip()
        return out + [page] if page else out


def speeches(text, names=None):
    """A message as compose() makes it, cut where somebody else speaks: [(the speaker or "", the words without the name)].
    A page without a name goes on with the one before; what the game itself says ("... joined!", "- Nirvana -") is nobody's.
    names: {a name as the text has it: what the plate shows}."""
    out = []
    for page in text.split(TURN):
        m = NAMED.match(page)
        if m and m.group(1) not in NOT_SPEAKERS and page[m.end():].strip():
            who, page = (names or {}).get(m.group(1), m.group(1)), page[m.end():].lstrip()
        else:
            who = "" if not out or NEWS.match(page) or TITLE.search(page) else out[-1][0]
        if out and out[-1][0] == who:
            out[-1] = (who, out[-1][1] + TURN + page)
        else:
            out.append((who, page))
    return out


CLEAN = set(string.ascii_letters + string.digits + " .,!?'\"&:;-+/%*()<>_$\u2014")


def faults(text):
    """What must not be in a line the player reads: codes, a stray picture, a cut word, no blank behind a comma, too long a page."""
    out = []
    for page in text.split(TURN):
        plain = page.replace("\\n", "\n")
        if "\\" in plain:
            out.append("a code: " + repr(plain[plain.index("\\"):][:20]))
        if len(plain) > 179:
            out.append(f"{len(plain)} letters on a page")
        if not plain.strip():
            out.append("an empty page")
        for m in re.finditer(r"[a-z]-\n|[,!?][A-Za-z]|[a-z]\.[A-Z]|  |\(\?\)", plain):
            out.append(repr(plain[max(0, m.start() - 10):m.end() + 10]))
        bad = set(plain) - CLEAN - {"\n"}
        if bad:
            out.append(f"letters {''.join(sorted(bad))!r}")
    return out
