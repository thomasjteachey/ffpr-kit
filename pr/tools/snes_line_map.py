"""SNES dialogue -> the PR story keys that tell the same thing, for any SNES-era Pixel Remaster (shared core).

A game's front end (tools/ff4_line_map.py, tools/ff5_line_map.py) supplies a `Source`: its SNES lines by id, which
lines each SNES map's events show (in order) and which its NPCs say alone, the SNES map -> PR room alignment, and
where the PR's rooms and messages are. This module does the rest, the same way for every game:

- the candidates: the PR keys the scripts of a map's aligned rooms show (their files' sValues), plus the scripts of
  other rooms that share the event's rarer words (a scene may play in a room its map isn't aligned to);
- each event's lines aligned in order with one script's keys (a monotone path that maximizes word overlap: the SNES
  English and the PR English are two translations of one script, so names, places and many words agree);
- an NPC's own line matched alone against its rooms' keys, with a second pass for unmapped lines using the
  script of the corresponding NPC.

The map holds ids and keys only, nothing of the ROM. `load` keeps the pairs sure enough to put text on; `place` puts a
mod's changed lines on the PR keys of their vanilla lines; `rows` gives the event VM's dialogue rows.
"""
import collections
import difflib
import functools
import json
import os
import re
import sys

from snes_event_common import match_object, script_names

PR_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MIN_SCORE = 0.22
MIN_EVENT_PAIR = 0.08
MIN_PLACE = 0.12        # a line against the talk keys of the PR NPC at its own NPC's place (a short, sure list)
REWORDED = 0.7          # a mod's line with this share of the vanilla line's words in order is that line
MOVED_WORDS = 5         # moved(): a line of fewer words is no sign of another line's text
PLACE_SCORE = 0.25      # a pair sure enough to put a mod's text on
ENGLISH_ONLY = 0.5      # an English pair that stands where the Japanese (when there is one) found nothing
PLACE_MAX_KEYS = 4      # a line shared by more keys than this is no single scene
STOP = set("a an the and or of to in on at is it i you he she we they me my your his her our their be was were are am "
           "this that there here what with for from but not no do did does have has had will would can could just so "
           "if then all up out by as".split())


class Source:
    """A game's SNES side and PR side. Subclasses fill these in."""
    msg_dir = ""            # the PR's Message folder (story_mes_<lang>.txt)
    game_dir = ""           # the PR game's extracted folder (map_* groups hold the rooms)

    def texts(self):
        """{SNES line id: text}."""
        raise NotImplementedError

    def maps(self):
        """The SNES maps to walk."""
        raise NotImplementedError

    def event_sequences(self, m):
        """[[line ids in the order an event shows them]] for SNES map m."""
        raise NotImplementedError

    def npc_lines(self, m):
        """[line ids] map m's NPCs say alone (matched one by one)."""
        return []

    def npc_place_keys(self, m):
        """{line id: [PR keys]}: the talk keys of the PR NPCs standing where the SNES NPC that says the line stands
        (in any of its room's story layouts). A short, sure list: a line is matched there first."""
        return {}

    def npc_script_keys(self):
        """Yield (room name, script name, SNES line ids) for NPCs with a PR talk script."""
        return ()

    def alignment(self):
        """{SNES map: [(PR map id, PR room name, ...)]}."""
        raise NotImplementedError

    def room_dir(self, name):
        raise NotImplementedError

    def words(self, text):
        return words(text)

    def ja_codes(self):
        """{SNES line id: [glyph code or snes_line_map_ja.NEWLINE]} of the game's Japanese ROM (a line has the same id
        in every version), or None without one: then the lines are matched by their English alone."""
        return None

    choices = ""            # a table of lines settled by hand (add_choices), or ""
    hero = ""               # the PR's tag for the hero's name in its text, where a game has one
    ja_fixed = {}           # glyph codes known beforehand: {code: text} (the hero's name: snes_line_map_ja.HERO)


class RomSource(Source):
    """A Source on a game's event front end (`events`: its Rom, map_events, alignment and room_dir). A game gives
    lines_of(e, m) (the line ids event e shows on map m, in order) and npc_script_lines(m, script) (the lines an NPC
    script says alone); tag names the map in what the CLI prints."""
    events = None
    tag = "line map"

    def __init__(self, data=None, rom=None):
        self.data = data
        self.rom = rom if rom is not None else self.events.Rom(data)
        self.me = self.events.map_events(self.rom)
        self.scripts = self.rom.npc_scripts()

    def lines_of(self, e, m):
        raise NotImplementedError

    def npc_script_lines(self, m, script):
        raise NotImplementedError

    def shown_texts(self):
        """{SNES line id: text} as the CLI's check prints them."""
        return self.texts()

    def maps(self):
        return set(self.me) | set(self.rom.npcs())

    def event_sequences(self, m):
        return [self.lines_of(e, m) for e in sorted(self.me.get(m, ())) if 0 < e < len(self.rom.events)]

    def npc_lines(self, m):
        out = []
        for _slot, sc, _x, _y in self.rom.npcs().get(m, []):
            if sc < len(self.scripts):
                out += self.npc_script_lines(m, self.scripts[sc])
        return out

    def map_lines(self, m):
        """[line ids] map m shows: its events' lines, then its NPCs' own, each once."""
        ids = [i for seq in self.event_sequences(m) for i in seq] + self.npc_lines(m)
        seen = set()
        return [i for i in ids if not (i in seen or seen.add(i))]

    def owned_lines(self, owned):
        """The line ids the given SNES maps show (maps the event VM owns: their scenes run under the port's keys)."""
        maps = self.maps()
        return {i for m in owned if m in maps for i in self.map_lines(m)}

    def alignment(self):
        return self.events.alignment()

    def room_dir(self, name):
        return self.events.room_dir(name)

    def room_objects(self, name):
        return self.events.room_objects(name)

    @property
    def npc_alignment(self):
        return self.alignment()

    def npc_script_keys(self):
        master = os.path.join(self.game_dir, "master", "Assets", "GameAssets", "Serial", "Data", "Master")
        try:
            scripts = script_names(master)
        except FileNotFoundError:
            return
        alignment = self.npc_alignment
        for m, npcs in self.rom.npcs().items():
            for _pid, room, dx, dy, aligned in alignment.get(m, ()):
                if not aligned:
                    continue
                objects = self.room_objects(room)
                for _slot, script, x, y in npcs:
                    if script >= len(self.scripts):
                        continue
                    obj = match_object(objects, "npc", x + dx, y + dy)
                    name = scripts.get(obj.get("script_id")) if obj else None
                    if name:
                        yield room, name, self.npc_script_lines(m, self.scripts[script])


def words(text, sub=None):
    """Content words of a line in SNES or PR markup; sub(text) first turns a game's name codes into names."""
    if sub:
        text = sub(text)
    t = re.sub(r"<[^>]*>|\\n|\\[a-z]+(?:\[[^\]]*\])?|\{[^}]*\}|\[[^\]]*\]", " ", text).lower()
    return [w for w in re.findall(r"[a-z']+", t) if w not in STOP and len(w) > 1]


def score(a, b):
    """Dice over content words (names and places weigh what they weigh: they are words too)."""
    ca, cb = collections.Counter(a), collections.Counter(b)
    if not ca or not cb:
        return 0.0
    common = sum((ca & cb).values())
    return 2.0 * common / (sum(ca.values()) + sum(cb.values()))


def story_lines(msg_dir, lang="en"):
    out = {}
    with open(os.path.join(msg_dir, f"story_mes_{lang}.txt"), encoding="utf-8") as f:
        for line in f:
            k, _, v = line.rstrip("\n").partition("\t")
            if k:
                out[k] = v
    return out


def _object_keys(doc):
    """The message_key properties of a room layout's objects (what its NPCs say when talked to)."""
    out = []
    for layer in doc.get("layers") or []:
        for o in layer.get("objects") or []:
            for p in o.get("properties") or []:
                if p.get("name") == "message_key" and isinstance(p.get("value"), str):
                    out.append(p["value"])
    return out


@functools.lru_cache(maxsize=None)
def _room_strings(d):
    """((file, is it an object layout?, (the strings that may be story keys)), ...) of a PR room's folder"""
    out = []
    for fn in sorted(os.listdir(d)) if os.path.isdir(d) else ():
        layout = fn.startswith("ev_") or fn == "entity_default.json"
        if not fn.endswith(".json") or not (layout or fn.startswith("sc_")):
            continue
        try:
            with open(os.path.join(d, fn), encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            continue
        found = _object_keys(doc) if layout else [s for m in doc.get("Mnemonics", []) for s in
                                                  (m.get("operands") or {}).get("sValues") or []]
        out.append((fn, layout, tuple(dict.fromkeys(found))))
    return tuple(out)


def room_scripts(room_dir, name, story):
    """{script file: [story keys in row order]} of a PR room; its objects' own lines (message_key, in the event
    layouts ev_*.json and entity_default.json) as one more entry, "<room>/objects"."""
    out = {}
    objects = []
    for fn, layout, strings in _room_strings(room_dir(name)):
        keys = [s for s in strings if s in story]
        if layout:
            objects += [s for s in keys if s not in objects]
        elif keys:
            out[f"{name}/{fn}"] = keys
    if objects:
        out[f"{name}/objects"] = objects
    return out


def complete_npc_lines(source, doc, scripts, snes_words, pr_words):
    """Add unambiguous pairs missed by the first pass, using the NPC's own PR script."""
    lines = doc["lines"]
    used_keys = {key for pairs in lines.values() for key, _ in pairs}
    scores = collections.defaultdict(dict)
    for room, script, ids in source.npc_script_keys():
        keys = set(scripts.get(f"{room}/{script}.json", ()))
        ids = {i for i in ids if snes_words.get(i)}
        unresolved = [i for i in ids if str(i) not in lines]
        remaining = keys - used_keys
        known = [lines.get(str(i), ()) for i in ids if str(i) in lines]
        confirmed = {pairs[0][0] for pairs in known if len(pairs) == 1 and pairs[0][0] in keys}
        if (len(unresolved) == len(remaining) == 1 and len(confirmed) >= 2
                and len(ids) == len(keys) == len(confirmed) + 1):
            # The NPC's other lines identify the script even when translations share few words.
            scores[unresolved[0]][next(iter(remaining))] = 1.0
        for i in unresolved:
            for key in keys:
                similarity = score(snes_words[i], pr_words[key])
                if similarity >= PLACE_SCORE:
                    scores[i][key] = max(similarity, scores[i].get(key, 0.0))

    # Require a unique best match from both sides. A PR line with two equally good SNES candidates
    # is safer left for a more specific mapping, even when they came from the same NPC.
    def best(values):
        winner = max(values, key=values.get)
        return winner if list(values.values()).count(values[winner]) == 1 else None

    by_key = collections.defaultdict(dict)
    for i, keys in scores.items():
        for key, similarity in keys.items():
            by_key[key][i] = similarity
    for i, keys in scores.items():
        key = best(keys)
        if key and key not in used_keys and best(by_key[key]) == i:
            lines[str(i)] = [[key, round(keys[key], 3)]]
    doc["lines"] = dict(sorted(lines.items(), key=lambda pair: int(pair[0])))


def room_keys(room_dir, name, story):
    """The story keys a PR room's scripts show, in file and row order."""
    out = []
    for keys in room_scripts(room_dir, name, story).values():
        out += [k for k in keys if k not in out]
    return out


def all_room_scripts(source, story):
    out = {}
    for d in sorted(os.listdir(source.game_dir)):
        if not d.startswith("map_"):
            continue
        base = os.path.join(source.game_dir, d, "Assets", "GameAssets", "Serial", "Res", "Map")
        if not os.path.isdir(base):
            continue
        for folder in os.listdir(base):
            for rname in os.listdir(os.path.join(base, folder)):
                out.update(room_scripts(source.room_dir, rname, story))
    return out


def align(sl, kl, sim):
    """Monotone assignment of PR keys kl to SNES lines sl (several keys may share a line, in order): the path that
    maximizes the summed similarity. ([(key index, line index, similarity)], total)."""
    n, m = len(sl), len(kl)
    NEG = -1e9
    best = [[NEG] * n for _ in range(m)]
    back = [[None] * n for _ in range(m)]
    for j in range(m):
        for i in range(n):
            s = sim[i][j]
            cand, arg = 0.0, None
            if j > 0:
                for jj in range(j - 1, max(-1, j - 4), -1):      # skip up to 3 keys
                    for ii in range(0, i + 1):
                        v = best[jj][ii]
                        if v > cand:
                            cand, arg = v, (jj, ii)
            best[j][i] = cand + s
            back[j][i] = arg
    end, ev = None, 0.0
    for j in range(max(0, m - 4), m):
        for i in range(n):
            if best[j][i] > ev:
                end, ev = (j, i), best[j][i]
    path = []
    while end:
        j, i = end
        path.append((j, i, sim[i][j]))
        end = back[j][i]
    return list(reversed(path)), ev


def build(source, verbose=True, tag="line map"):
    """The line map document {"version", "min_score", "lines": {SNES id: [[PR key, score]]}}."""
    texts = source.texts()
    story = story_lines(source.msg_dir)
    al = source.alignment()
    best_for = {}
    sw = {i: source.words(t) for i, t in texts.items()}
    kw = {k: words(v) for k, v in story.items()}
    stats = collections.Counter()
    all_scripts = all_room_scripts(source, story)
    sbag = {sc: collections.Counter(w for k in kl for w in kw[k]) for sc, kl in all_scripts.items()}
    index = collections.defaultdict(set)
    for sc, bag in sbag.items():
        for w in bag:
            index[w].add(sc)

    def near(ids):
        """The six scripts that share most of these lines' rarer words (a scene may play in a room its map isn't
        aligned to, or the map has no aligned room); ties by name, so every run gives the same map."""
        bag = collections.Counter(w for i in ids for w in sw[i])
        hits = collections.Counter()
        for w in bag:
            if len(index[w]) <= 40:
                for sc in index[w]:
                    hits[sc] += 1
        return {sc: all_scripts[sc] for sc, _n in sorted(hits.items(), key=lambda x: (-x[1], x[0]))[:6]}

    for m in sorted(source.maps()):
        scripts = {}
        for row in al.get(m, []):
            scripts.update(room_scripts(source.room_dir, row[1], story))
        for seq in source.event_sequences(m):
            sl = [i for i in seq if i in texts]
            if not sl:
                continue
            cands = dict(scripts)
            cands.update(near(sl))
            best = None
            for sc, kl in cands.items():
                sim = [[score(sw[i], kw[k]) for k in kl] for i in sl]
                path, total = align(sl, kl, sim)
                if best is None or total > best[0]:
                    best = (total, sc, kl, path)
            if best is None or best[0] < MIN_SCORE:
                stats["events unmatched"] += 1
                continue
            total, sc, kl, path = best
            stats["events matched"] += 1
            for j, i, s in path:
                if s >= MIN_EVENT_PAIR and s > best_for.get(kl[j], (None, 0.0))[1]:
                    best_for[kl[j]] = (sl[i], s)
        placed = source.npc_place_keys(m)
        for i in source.npc_lines(m):
            if i not in texts:
                continue
            here = [(score(sw[i], kw[k]), k) for k in placed.get(i, ()) if k in kw]
            if here and max(here)[0] >= MIN_PLACE:
                s, k = max(here)
                stats["npc lines by place"] += 1
            else:
                cands = [(score(sw[i], kw[k]), k) for kl in list(scripts.values()) + list(near([i]).values()) for k in kl]
                if not cands:
                    continue
                s, k = max(cands)
                if s < MIN_SCORE:
                    continue
            if s > best_for.get(k, (None, 0.0))[1]:
                best_for[k] = (i, s)
    keymap = collections.defaultdict(list)
    for k, (i, s) in best_for.items():
        keymap[i].append((k, round(s, 3)))
    order = {k: n for n, k in enumerate(story)}
    doc = {"version": 2, "min_score": MIN_SCORE,
           "lines": {str(i): sorted(ks, key=lambda x: order.get(x[0], 0)) for i, ks in sorted(keymap.items())}}
    complete_npc_lines(source, doc, all_scripts, sw, kw)
    codes = source.ja_codes()
    if codes:
        rooms = {m: {k for row in al.get(m, []) for ks in room_scripts(source.room_dir, row[1], story).values() for k in ks}
                 for m in source.maps()}
        doc = by_japanese(source, doc, codes, sw, kw, rooms)
    if source.choices and os.path.exists(source.choices):
        add_choices(doc, source.choices)
    if verbose:
        print(f"[{tag}] {len(keymap)} SNES lines -> {len(best_for)} PR keys by English ({dict(stats)}); in all "
              f"{len(doc['lines'])} lines on PR keys, {len(doc.get('own', ()))} in our own words, "
              f"{len(doc.get('english', ()))} by English alone (SNES lines {len(texts)}, PR story keys {len(story)})")
    return doc


def by_japanese(source, doc, codes, sw, kw, rooms):
    """The line map matched through the Japanese (tools/snes_line_map_ja.py), the English one its start: version 3,
    {"lines": {id: [[key, score], ...]}, "also": {id: [[key, ...], ...]}, "english": [id, ...]}. A line's keys are
    the run that says it, in order; "also" holds the other runs with the same text (the same line in another room);
    "english" lists the lines only their English ties (the Japanese found none)."""
    import snes_line_map_ja as JA
    def named(text):
        return text.replace(source.hero, JA.HERO) if source.hero else text
    ja = {k: named(v) for k, v in story_lines(source.msg_dir, "ja").items()}
    speakers = {}
    path = os.path.join(source.msg_dir, "story_cha_ja.txt")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            speakers = {k: named(v) for k, _, v in (row.rstrip("\n").partition("\t") for row in f) if v}
    where = collections.defaultdict(set)
    for m, keys in rooms.items():
        for i in {i for seq in source.event_sequences(m) for i in seq} | set(source.npc_lines(m)):
            where[i] |= keys

    def prefer(i, keys):
        """Of runs with the same Japanese: the one in the line's own rooms, then the one whose English is nearest."""
        words_ = [w for k in keys for w in kw.get(k, ())]
        return (sum(k in where[i] for k in keys) / len(keys) >= 0.5) + 0.9 * score(sw.get(i, []), words_)

    pr = JA.Keys(ja)
    anchors = {int(i): [k for k, _s in ks] for i, ks in doc["lines"].items()
               if len(ks) <= 6 and all(s >= 0.4 for _k, s in ks)}
    for last in (False, True):
        table = dict(JA.learn(codes, ja, anchors, speakers), **source.ja_fixed)
        text = {i: JA.decode(c, table) for i, c in codes.items()}
        # the first pass only finds more lines to learn from: half of them do
        found = JA.match(text if last else {i: t for i, t in text.items() if i % 2 or i in anchors}, pr, prefer)
        anchors = {i: m.keys for i, m in found.items() if m.score >= 0.6}
    lines, also, english = {}, {}, []
    for i in sorted(set(found) | {int(i) for i in doc["lines"]}):
        m = found.get(i)
        if m and (m.score >= JA.SURE or JA.agrees(m, score(sw.get(i, []), [w for k in m.keys for w in kw.get(k, ())]))):
            lines[str(i)] = [[k, m.score] for k in m.keys]
            if m.others:
                also[str(i)] = m.others
        else:
            # the English pairs: only the best ones stand without the Japanese
            ks = [[k, s] for k, s in doc["lines"].get(str(i), ()) if s >= ENGLISH_ONLY]
            if ks and (ks[0][1] == 1.0 or not text.get(i) or JA.related(text[i], [k for k, _s in ks], ja)):
                lines[str(i)] = ks
                english.append(i)
    return {"version": 3, "min_score": doc["min_score"], "lines": lines, "also": also, "english": english}


def add_choices(doc, path):
    """The lines settled by hand (a game's data/<game>_line_choices.json) over the matched ones: "keys" {id: [PR key]}
    become the line's pairs, "text" {id: our own words, for a line the PR has no key for} the map's "own" lines."""
    with open(path, encoding="utf-8") as f:
        hand = json.load(f)
    settled = list(hand["keys"]) + list(hand["text"])
    for i in settled:
        doc["lines"].pop(i, None)
        doc.get("also", {}).pop(i, None)
    for i, keys in hand["keys"].items():
        doc["lines"][i] = [[k, 1.0] for k in keys]
    if "english" in doc:
        doc["english"] = [i for i in doc["english"] if str(i) not in settled]
    doc["lines"] = dict(sorted(doc["lines"].items(), key=lambda pair: int(pair[0])))
    doc["own"] = dict(sorted(hand["text"].items(), key=lambda pair: int(pair[0])))


def write(doc, path):
    """The map file, a SNES line to a row."""
    flat = lambda v: json.dumps(v, ensure_ascii=False)          # noqa: E731
    parts = [f" {flat(k)}: " + ("{\n" + ",\n".join(f"  {flat(i)}: {flat(x)}" for i, x in v.items()) + "\n }"
                               if isinstance(v, dict) and v else flat(v)) for k, v in doc.items()]
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("{\n" + ",\n".join(parts) + "\n}\n")


def load(path, min_score=PLACE_SCORE, max_keys=PLACE_MAX_KEYS):
    """{SNES line id: [PR keys]}: the pairs sure enough to place text on. A map matched by English alone (version 2)
    holds every key a line resembles: one that maps to too many (a short cry) is no single scene and is left out. One
    matched through the Japanese (version 3) holds the run of keys that says the line, however long."""
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    runs = doc.get("version", 2) >= 3
    out = {}
    for k, v in doc["lines"].items():
        keys = [key for key, s in v if s >= min_score]
        if keys and (runs or len(v) <= max_keys):
            out[int(k)] = keys
    return out


def load_also(path):
    """{SNES line id: [[PR key, ...], ...]}: the other runs of keys with a line's text (version 3)."""
    with open(path, encoding="utf-8") as f:
        return {int(k): v for k, v in json.load(f).get("also", {}).items()}


def load_own(path):
    """{SNES line id: text}: our own words for the lines the PR has no key for."""
    with open(path, encoding="utf-8") as f:
        return {int(k): v for k, v in json.load(f).get("own", {}).items()}


def said(text):
    """A line's words as they are read (PR message text): no speakers, no page or wait marks."""
    t = re.sub(r"<[^>]*>|\\n|\\wait\[\d+\]", " ", text)
    t = re.sub(r"(^|\s)\(?[A-Z][A-Za-z ]{0,14}\)?:\s", " ", t)
    return re.findall(r"[a-z0-9']+", t.lower())


def reworded(mod, van):
    """Is a mod's line the vanilla one with a name changed or a word mended ("the Walse Tower" for "the Worus Tower")?
    Then the PR's own line says it, and most of its words are the base translation's: it isn't the mod's own line."""
    a, b = said(mod), said(van)
    if a == b:
        return bool(a)
    return min(len(a), len(b)) >= 2 and difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= REWORDED


def moved(mod_texts, van_texts):
    """{line id: vanilla line id} of a mod's lines that say another vanilla line's words: that line's PR keys (or our
    words for it) say them."""
    at = {}
    for j, t in van_texts.items():
        w = tuple(said(t))
        if len(w) >= MOVED_WORDS:
            at.setdefault(w, j)
    return {i: at[w] for i, t in mod_texts.items() if t != van_texts.get(i) and (w := tuple(said(t))) in at}


def pages(text):
    """A line's pages in PR message text (the page breaks are <P>\\n, the PR's literal \\n)."""
    parts = [p for p in text.split("<P>\\n") if p.strip()]
    return parts or [text]


def place(mod_texts, van_texts, lmap, owned_lines=(), also=None):
    """{PR key: text} for the mod's lines on vanilla scenes: lines the mod changed whose ids map to PR keys, minus
    lines that play in maps the event VM owns (owned_lines: their ids). Texts are PR message text already. A line over
    several keys gives each an even share of its pages (a key whose share is empty repeats the last page).
    also: load_also's other runs with the line's text (they get it too); with it, a line said in more places or over
    more keys than PLACE_MAX_KEYS is no single scene and goes on none."""
    out = {}
    for i, first in lmap.items():
        if i in owned_lines or i not in mod_texts or mod_texts[i] == van_texts.get(i):
            continue
        runs = [first] + list((also or {}).get(i, ()))
        if also is not None and max(len(runs), len(first)) > PLACE_MAX_KEYS:
            continue
        ps = pages(mod_texts[i])
        for keys in runs:
            n = len(keys)
            for k, key in enumerate(keys):
                chunk = ps[k * len(ps) // n:(k + 1) * len(ps) // n] or ps[-1:]
                out[key] = "<P>\\n".join(chunk)
    return out


def rows(mod_texts, van_texts, lmap, ids=None, own=None, moved=None):
    """The event VM's dialogue rows {line id: {"key"/"keys"} or {"text"}} (PrKit/Events SnesEventPackage "dialog"):
    a line the mod left as it was shows the PR's own keys for it (the PR's translation: the SNES English isn't
    shipped); a line the mod wrote or changed shows the mod's text (PR message text already). A vanilla line with no
    PR key shows own's text (load_own: our words for it); with neither it gets no row (the host shows a placeholder).
    moved: {line id: the vanilla line it says} (moved()): told as that line is. ids: the lines to give rows (default:
    all of the mod's)."""
    out = {}
    for i in (mod_texts if ids is None else ids):
        if i not in mod_texts:
            continue
        says = (moved or {}).get(i, i)
        if says == i and mod_texts[i] != van_texts.get(i):
            out[i] = {"text": mod_texts[i]}
        elif says in lmap:
            keys = lmap[says]
            out[i] = {"key": keys[0]} if len(keys) == 1 else {"key": keys[0], "keys": keys}
        elif own and says in own:
            out[i] = {"text": own[says]}
    return out


def told(i, lmap, story, own=None):
    """The text a vanilla line is told with: its keys' own (story: {PR key: text}), or our words; None with neither."""
    return "<P>\\n".join(story[k] for k in lmap[i]) if i in lmap else (own or {}).get(i)


def build_game(source_cls, rom_path, verbose=True):
    """A line map from a game's vanilla ROM."""
    with open(rom_path, "rb") as f:
        data = f.read()
    return build(source_cls(data), verbose)


def main(source_cls, path, rom_path, argv=None, doc=None):
    """A game's line map CLI: build (write the map) or check (what it maps)."""
    import argparse
    ap = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["build", "check"])
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    tag = source_cls.tag
    if a.cmd == "build":
        write(build_game(source_cls, rom_path()), path)
        print(f"[{tag}] wrote", os.path.relpath(path, PR_ROOT))
        return
    lm = load(path)
    story = story_lines(source_cls.msg_dir)
    with open(rom_path(), "rb") as f:
        tx = source_cls(f.read()).shown_texts()
    print(f"[{tag}] {len(lm)} of {len(tx)} SNES lines mapped; {sum(len(v) for v in lm.values())} of "
          f"{len(story)} PR story keys")
    for i, ks in list(lm.items())[:12]:
        print(f"  {i}: {tx.get(i, '')[:70]!r}\n     -> {ks[0]}: {story[ks[0]][:70]!r}"
              + (f" (+{len(ks) - 1})" if len(ks) > 1 else ""))
