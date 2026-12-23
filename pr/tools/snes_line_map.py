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
import json
import os
import re
import sys

from snes_event_common import match_object, script_names

PR_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MIN_SCORE = 0.22
MIN_EVENT_PAIR = 0.08
MIN_PLACE = 0.12        # a line against the talk keys of the PR NPC at its own NPC's place (a short, sure list)
PLACE_SCORE = 0.25      # a pair sure enough to put a mod's text on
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


def _object_keys(doc, story, keys):
    """The message_key properties of a room layout's objects (what its NPCs say when talked to)."""
    for layer in doc.get("layers") or []:
        for o in layer.get("objects") or []:
            for p in o.get("properties") or []:
                if p.get("name") == "message_key" and p.get("value") in story and p["value"] not in keys:
                    keys.append(p["value"])


def room_scripts(room_dir, name, story):
    """{script file: [story keys in row order]} of a PR room; its objects' own lines (message_key, in the event
    layouts ev_*.json and entity_default.json) as one more entry, "<room>/objects"."""
    d = room_dir(name)
    out = {}
    if not os.path.isdir(d):
        return out
    objects = []
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".json"):
            continue
        layout = fn.startswith("ev_") or fn == "entity_default.json"
        if not fn.startswith("sc_") and not layout:
            continue
        try:
            with open(os.path.join(d, fn), encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            continue
        if layout:
            _object_keys(doc, story, objects)
            continue
        keys = []
        for m in doc.get("Mnemonics", []):
            for s in (m.get("operands") or {}).get("sValues") or []:
                if s in story and s not in keys:
                    keys.append(s)
        if keys:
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
    if verbose:
        print(f"[{tag}] {len(keymap)} SNES lines -> {len(best_for)} PR keys ({dict(stats)}; "
              f"SNES lines {len(texts)}, PR story keys {len(story)})")
    return doc


def write(doc, path):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, indent=1, ensure_ascii=False)
        f.write("\n")


def load(path, min_score=PLACE_SCORE, max_keys=PLACE_MAX_KEYS):
    """{SNES line id: [PR keys]}: the pairs sure enough to place text on (a line shared by many scenes, such as a
    short cry, maps to too many keys to be one scene: left out)."""
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)["lines"]
    out = {}
    for k, v in doc.items():
        keys = [key for key, s in v if s >= min_score]
        if keys and len(v) <= max_keys:
            out[int(k)] = keys
    return out


def pages(text):
    """A line's pages in PR message text (the page breaks are <P>\\n, the PR's literal \\n)."""
    parts = [p for p in text.split("<P>\\n") if p.strip()]
    return parts or [text]


def place(mod_texts, van_texts, lmap, owned_lines=()):
    """{PR key: text} for the mod's lines on vanilla scenes: lines the mod changed whose ids map to PR keys, minus
    lines that play in maps the event VM owns (owned_lines: their ids). Texts are PR message text already. A line over
    several keys gives each an even share of its pages (a key whose share is empty repeats the last page)."""
    out = {}
    for i, keys in lmap.items():
        if i in owned_lines or i not in mod_texts or mod_texts[i] == van_texts.get(i):
            continue
        ps = pages(mod_texts[i])
        n = len(keys)
        for k, key in enumerate(keys):
            chunk = ps[k * len(ps) // n:(k + 1) * len(ps) // n] or ps[-1:]
            out[key] = "<P>\\n".join(chunk)
    return out


def rows(mod_texts, van_texts, lmap, ids=None):
    """The event VM's dialogue rows {line id: {"key"/"keys"} or {"text"}} (PrKit/Events SnesEventPackage "dialog"):
    a line the mod left as it was shows the PR's own keys for it (the PR's translation: the SNES English isn't
    shipped); a line the mod wrote or changed shows the mod's text (PR message text already). Vanilla lines with no
    sure PR key get no row (the host shows a placeholder). ids: the lines to give rows (default: all of the mod's)."""
    out = {}
    for i in (mod_texts if ids is None else ids):
        if i not in mod_texts:
            continue
        if mod_texts[i] != van_texts.get(i):
            out[i] = {"text": mod_texts[i]}
        elif i in lmap:
            keys = lmap[i]
            out[i] = {"key": keys[0]} if len(keys) == 1 else {"key": keys[0], "keys": keys}
    return out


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
