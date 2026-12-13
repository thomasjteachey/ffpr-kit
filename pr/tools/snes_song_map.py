"""SNES songs and sounds -> the PR's own (bgm and SE ids), for any SNES-era Pixel Remaster (shared core).

The track names, when the disassembly names its songs (the PR's music player names its tracks: etc_text), and two
kinds of votes:
- maps: an SNES map's song (its map properties) and the bgm of the PR maps aligned to it (map.csv bgm_id);
- scenes: an SNES event's songs and sounds, in order, and the PlayBGM / PlaySE of the PR script that shows the same
  lines (tools/snes_line_map.py pairs lines with PR story keys; the script holding most of an event's keys is its
  scene). A scene whose two lists have the same length votes position by position, else each PR value gets a share.

A game's front end (tools/ff5_song_map.py) reads its SNES side: a line map RomSource that also gives map_songs() ({SNES
map: song}), event_audio(e) ({"songs", "sounds"} event e plays) and cases() (its trigger case lists); build_game and
trigger_pairs do the rest. The event VM package's "songs" and "sounds" come from the result ({SNES id: PR id}). Ids
only: nothing of the ROM or the game's data is stored.
"""
import collections
import csv
import json
import os
import re

import snes_event_common as C
import snes_line_map as S

PLAY = {"PlayBGM": "songs", "PlaySE": "sounds"}


def vote(pairs, weight=2, min_votes=1, min_share=0.5):
    """pairs: [(SNES values, PR values)] -> {SNES value: [PR value, votes, total]}: a pair of equal lengths votes
    position by position (weight each), else every PR value of the pair gets a share of one vote. A winner needs
    min_share of the votes cast for its SNES value, and min_votes."""
    votes = collections.defaultdict(collections.Counter)
    total = collections.Counter()
    for a_list, b_list in pairs:
        if not a_list or not b_list:
            continue
        if len(a_list) == len(b_list):
            for a, b in zip(a_list, b_list):
                votes[a][b] += weight
                total[a] += weight
        else:
            bs = sorted(set(b_list))
            for a in sorted(set(a_list)):
                for b in bs:
                    votes[a][b] += 1 / len(bs)
                total[a] += 1
    out = {}
    for a, c in votes.items():
        b, v = min(c.items(), key=lambda kv: (-kv[1], kv[0]))
        if v >= min_share * total[a] and v >= max(1, min_votes):
            out[a] = [b, round(v, 2), round(total[a], 2)]
    return out


STOP = {"the", "of", "a", "to", "in", "at", "theme", "s"}


def name_words(name):
    return [w for w in re.findall(r"[a-z]+", name.lower().replace("'", "")) if w not in STOP]


def snes_song_names(inc_path, enum="SONG"):
    """{song id: name} from a disassembly's song enum (lines "NAME ; $xx" inside ".enum <enum>")."""
    out, on = {}, False
    with open(inc_path, encoding="utf-8") as f:
        for line in f:
            if line.strip().startswith(".enum"):
                on = line.split()[1:2] == [enum]
                continue
            if on and line.strip().startswith(".endenum"):
                break
            m = re.match(r"\s*(\w+)\s*;\s*\$([0-9a-fA-F]+)", line)
            if on and m:
                out[int(m.group(2), 16)] = m.group(1).replace("_", " ")
    return out


def pr_bgm_names(master_dir, message_dir, game):
    """{PR bgm id: track name}: the music player's names (etc_text BGM_<GAME>_<nn>_NAME) on the bgm asset ids."""
    tag = game.upper()
    ids = {}
    with open(os.path.join(master_dir, "bgm_asset.csv"), encoding="utf-8") as f:
        for row in csv.DictReader(f):
            m = re.match(rf"SWAV_BGM_{tag}_(\d+)", row.get("asset_name", ""))
            if m:
                ids[int(m.group(1))] = int(row["id"])
    out = {}
    with open(os.path.join(message_dir, "etc_text_en.txt"), encoding="utf-8") as f:
        for line in f:
            k, _, v = line.rstrip("\n").partition("\t")
            m = re.fullmatch(rf"BGM_{tag}_(\d+)_NAME", k)
            if m and int(m.group(1)) in ids:
                out[ids[int(m.group(1))]] = v
    return out


def name_matches(snes, pr, min_score=0.75):
    """{SNES id: (PR id, score)}: each SNES name's best PR name by word overlap (Dice), when it scores min_score."""
    out = {}
    pw = {b: name_words(n) for b, n in pr.items()}
    for a, n in snes.items():
        aw = name_words(n)
        best = max(((S.score(aw, w), -b) for b, w in pw.items()), default=(0, 0))
        if best[0] >= min_score:
            out[a] = (-best[1], round(best[0], 2))
    return out


def pr_map_bgm(master_dir):
    """{PR map id: bgm id} from map.csv (0: the map plays none of its own)."""
    out = {}
    with open(os.path.join(master_dir, "map.csv"), encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                out[int(row["id"])] = int(row["bgm_id"])
            except (KeyError, ValueError):
                pass
    return out


def script_names(master_dir):
    """{script id: script file name} from script.csv (a PR object's script_id)."""
    out = {}
    with open(os.path.join(master_dir, "script.csv"), encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                out[int(row["id"])] = row["script_name"]
            except (KeyError, ValueError):
                pass
    return out


def script_audio(path):
    """{"songs": [bgm ids], "sounds": [SE ids]} a PR script plays, in row order."""
    out = {"songs": [], "sounds": []}
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return out
    for m in doc.get("Mnemonics", []):
        kind = PLAY.get(m.get("mnemonic"))
        iv = (m.get("operands") or {}).get("iValues") or []
        if kind and iv and iv[0] > 0:
            out[kind].append(iv[0])
    return out


def key_scripts(source, story):
    """{PR story key: [script files that show it]} over every PR room (files as snes_line_map.room_scripts names
    them: "<room>/<file>"; the rooms' object lines are left out, they play no audio)."""
    out = collections.defaultdict(list)
    for sc, keys in S.all_room_scripts(source, story).items():
        if sc.endswith("/objects"):
            continue
        for k in keys:
            out[k].append(sc)
    return out


def scene_script(lines, line_keys, by_key, min_keys=2):
    """The PR script holding most of these SNES lines' keys (at least min_keys of them), else None."""
    c = collections.Counter()
    for i in lines:
        for k in line_keys.get(i, ()):
            for sc in by_key.get(k, ()):
                c[sc] += 1
    if not c:
        return None
    sc, n = min(c.items(), key=lambda kv: (-kv[1], kv[0]))
    return sc if n >= min_keys else None


def build(map_pairs, scene_pairs, names=None):
    """{"songs": {SNES song: [bgm, votes, total]}, "sounds": {...}} from map pairs [(SNES song, PR bgm)], scene
    pairs [({"songs", "sounds"} SNES, {"songs", "sounds"} PR)] and song names {SNES song: (PR bgm, score)}
    (name_matches, words shared by three in four): the same name decides; a near one votes as much as two maps."""
    names = names or {}
    songs = vote([([a], [b]) for a, b in map_pairs if a and b] +
                 [(sn["songs"], pr["songs"]) for sn, pr in scene_pairs] +
                 [([a], [b]) for a, (b, sc) in names.items() for _ in range(2) if sc < 1],
                 min_votes=3, min_share=0.66)      # songs few scenes play (ambience) stay unmapped, not guessed
    for a, (b, sc) in names.items():
        if sc >= 1:
            songs[a] = [b, "name", 1.0]
    sounds = vote([(sn["sounds"], pr["sounds"]) for sn, pr in scene_pairs])
    return {"version": 1,
            "songs": {str(k): v for k, v in sorted(songs.items())},
            "sounds": {str(k): v for k, v in sorted(sounds.items())}}


def load(path):
    """({SNES song: PR bgm}, {SNES sound: PR SE})."""
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    return ({int(k): v[0] for k, v in doc["songs"].items()}, {int(k): v[0] for k, v in doc["sounds"].items()})


def trigger_pairs(src, master_dir):
    """[(SNES audio, PR audio)]: each SNES trigger or NPC event with the script of the PR object at the same place of
    its aligned room (the event VM router's tie: match_object), one pair per case event."""
    rom = src.rom
    names = script_names(master_dir)
    conds, npcs = src.cases(), rom.npc_scripts()
    mt, mn = rom.map_triggers(), rom.npcs()
    out = []
    for m, rows in sorted(src.alignment().items()):
        here = [("tile", x, y, conds[a][0]) for x, y, kind, a, _b, _c in mt.get(m, []) if kind == "event" and a < len(conds)]
        here += [("npc", x, y, npcs[sc][0]) for _slot, sc, x, y in mn.get(m, []) if sc < len(npcs)]
        for _pid, rname, dx, dy, _aligned in rows:
            objs = src.room_objects(rname)
            for kind, x, y, cases in here:
                p = C.match_object(objs, kind, x + dx, y + dy)
                name = names.get((p or {}).get("script_id") or 0)
                if not name:
                    continue
                pr = script_audio(os.path.join(src.room_dir(rname), name + ".json"))
                for _c, e in cases:
                    if e:
                        out.append((src.event_audio(e), pr))
    return out


def build_game(src, master_dir, line_map_path, song_names_path, game, tag="song map", verbose=True):
    """A game's song map from its source (see the module's docstring), its line map and its PR data."""
    rom = src.rom
    al = src.alignment()
    bgm = pr_map_bgm(master_dir)
    ms = src.map_songs()
    map_pairs = [(ms.get(m, 0), bgm.get(row[0], 0)) for m, rows in al.items() for row in rows]
    with open(line_map_path, encoding="utf-8") as f:
        line_keys = {int(k): [key for key, _s in v] for k, v in json.load(f)["lines"].items()}
    story = S.story_lines(src.msg_dir)
    by_key = key_scripts(src, story)
    scene_pairs = []
    for m in sorted(src.maps()):
        for e in sorted(src.me.get(m, ())):
            sc = scene_script(src.lines_of(e, m), line_keys, by_key)
            if sc is None:
                continue
            room, fn = sc.split("/", 1)
            scene_pairs.append((src.event_audio(e), script_audio(os.path.join(src.room_dir(room), fn))))
    trig = trigger_pairs(src, master_dir)
    names = name_matches(snes_song_names(song_names_path), pr_bgm_names(master_dir, src.msg_dir, game))
    doc = build(map_pairs, scene_pairs + trig, names)
    if verbose:
        print(f"[{tag}] {len(doc['songs'])} songs, {len(doc['sounds'])} sounds "
              f"({len(map_pairs)} map pairs, {len(scene_pairs)} scenes by lines, {len(trig)} by trigger place)")
    return doc
