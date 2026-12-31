"""SNES FF6 event scripts -> Pixel Remaster event scripts (kit): learn how the two games' scenes
correspond, translate an SNES event command by command, compare a translation with the PR's own.

Built on tools/snes_events.py (the decoder) and tools/pr_script.py (the PR's script format).

Learning (`learn`, writes data/snes_event_maps.json): every SNES entry point's scene (what it can
reach through branches and calls) is paired with the PR scripts that show the same dialogue
(build/dialog/dialog_map.json: SNES dialogue -> PR story keys, through the Japanese); over all
pairs, each SNES event bit is tied to the PR story flag set (or tested) in the same scenes, each
SNES song to the PR BGM played there, each sound to the PR sound effect. Ties need agreement over
several scenes (a pair of one-off flags in one scene counts too, marked "single").

Translation (`Translator`): one PR script from an SNES entry point, in pr_script's format:
  * flow: the SNES code is a graph; each instruction becomes PR ops at a label L_<address> when
    something jumps there; conditionals (C0-C7: any, C8-CF: all of up to 8 bits) become Branch chains on
    the mapped flags; calls (B2/B3) become Call into a block whose returns (FE) are Return; a return
    in the event's own body is Exit; B6's choices become Msg + Select + Branch MessageSelection;
    repeats (B0/B1) are unrolled;
  * dialogue: a translator-provided key per SNES dialogue (vanilla: the PR's own key from
    dialog_map; e.g. new keys from its text, e.g. a mod's dialog tool);
  * flags: data/snes_event_maps.json's ties, else a flag of the mod's own (an allocation table
    the caller passes: `FlagAlloc`, kept in data/snes_event_alloc_<mod>.json so numbers stay put);
  * battles (4D/4C): the pack's first formation -> the PR party (idmap.party); the code after a
    battle goes on in a script of its own (the PR's Encount names the script to run after it);
  * gifts: items (idmap.item_content), gil, espers (idmap.esper_content);
  * party: 3F join/leave -> the PR's SysCalls (メンバー加入/離脱：<name>), 98 name menu, 99 party menu;
  * maps (6A/6B): snes_maps.to_pr (SNES map + tile -> PR map + tile) -> ChangeMap with a PR
    arrival point, or SysCall stubs when the place has no PR map yet (a mod's maps file, later);
  * objects (00-34 queues, 41/42 show/hide): puppets (SetPuppet/ExecPuppet) whose actions are
    Move/LookAt/SetPos/Wait/Show/Hide; a queue without the wait bit runs beside the scene
    (moves_together) and the next obj_wait is a FinishPuppet;
  * waits, fades, shakes, flashes, songs, sounds;
  * NPC show bits (untied) -> Show/Hide of the NPC's PR entity; tile changes (73/74) -> CueAnim on a
    TileAnimRegion, nothing (the PR map shows it), or the mod's `tiles_command`; a warp to the event's
    own SNES map inside its PR room stays there (split rooms); 88/46/8D-run/40/7F party commands.
Anything not translatable becomes `SysCall "SNES:<name> <hex>"` (the bytes in its comment) and is
counted per command class in `report`. Nothing here runs the game.

  .venv/Scripts/python tools/event_translate.py learn                 (writes data/snes_event_maps.json)
  .venv/Scripts/python tools/event_translate.py pairs [n]             (paired scenes, best first)
  .venv/Scripts/python tools/event_translate.py translate CC/B148 [us] (prints the PR script;
                         a mod's ROM: translate <address> <profile> --module <module>)
  .venv/Scripts/python tools/event_translate.py compare CC/B148        (signature vs the PR's scene)
  .venv/Scripts/python tools/event_translate.py half-tied <profile> <FlagAlloc file> <built mod> --module <module>
                         (story bits a built mod tests and never sets)
"""
import collections
import copy
import functools
import glob
import itertools
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import kitpath  # noqa: E402,F401  (a mod repository's: the kit on the path; the kit has none)
except ImportError:
    pass
import prdata as P  # noqa: E402
import pr_script as S  # noqa: E402
import snes_events as E  # noqa: E402
import snes_stage as ST  # noqa: E402
import snes_tints as TI  # noqa: E402

DATA = os.path.join(P.ROOT, "data")
MAPS_FILE = P.data_file("snes_event_maps.json")
OVERRIDES_FILE = P.data_file("snes_event_overrides.json")
DIALOG_MAP = os.path.join(P.ROOT, "build", "dialog", "dialog_map.json")
EQ = "＝"
JOIN = "メンバー加入："        # メンバー加入：
LEAVE = "メンバー離脱："       # メンバー離脱：
NAMING = "名前入力："                  # 名前入力：
RESERVE = "控えに移動："                # 控えに移動：
PARTY_MENU = "パーティ編成：{}パーティ"   # パーティ編成：Nパーティ
# the PR's names in its SysCalls, by SNES character id (Terra ... Umaro, then the guests)
PR_NAMES = ["ティナ", "ロック", "カイエン", "シャドウ",
            "エドガー", "マッシュ", "セリス", "ストラゴス",
            "リルム", "セッツァー", "モグ", "ガウ",
            "ゴゴ", "ウーマロ", "ビックス", "ウェッジ",
            "バナン", "レオ"]
FLAG_CATS = ("ScenarioFlag1", "ScenarioFlag2", "ScenarioFlag3", "ScenarioFlag4",
             "TreasureFlag1", "TreasureFlag2", "TreasureFlag3", "TreasureFlag4")
PARTY_SLOT = -1001          # PR entity of party slot 1 (-1001..-1004)
# SNES character -> the PR's id in party ops (OrganizePartySlot): the 14 playable ones SNES + 1, the guests Banon (0E)
# and Leo (0F) 31 and 32 (vanilla's paired scenes: CC/9F6D 3C 00 0E 0F FF = [1, 1, 31, 32, -2, 0])
PARTY_IDS = {**{c: c + 1 for c in range(14)}, 0x0E: 31, 0x0F: 32}
# the characters behind the SNES's two guest slots (0E, 0F) are whoever an event gave them the properties of (40 c <props>)
# -> the PR's character status ids: Banon, Leo, the two ghosts, the ten moogles, Mog and Maduin where they are guests,
# Wedge and Biggs, Kefka, Gestahl
GUEST_IDS = {0x0E: 15, 0x0F: 16, 0x10: 17, 0x11: 18, **{0x12 + k: 19 + k for k in range(10)}, 0x1C: 29, 0x1D: 30,
             0x20: 31, 0x21: 32, 0x29: 33, 0x2A: 34}
# SNES event bits that aren't story flags: the case word (1A0-1AF: party checks, word compares,
# loaded by DE-E4/EB), bits the field code keeps (1B0-1CF: character availability, menus), and the
# scratch bits 1F0-1FF, cleared on every map load (C0/BFB2): those are the PR's map-local variables
SCRATCH = range(0x1F0, 0x200)
ENGINE_BITS = range(0x1A0, 0x1D0)
ACTION_BUTTON_BIT = 0x1B4            # this event began with an interaction (C0/BA94)
EXAMINE_OBJECT_TYPES = (5, 10)       # PR field objects operated by the action button
# engine bits whose value is known when the party walks into a map, so Translator.cond decides tests of them:
#   1B5 clear: the map-load routine clears it (US C0/4A1D); scenes guard a once-a-visit run with "if 1B5 return; set
#       1B5". The PR entity runs its scene again when touched again in the same visit (a review note, not a stub);
#   1B6 clear: set by the field code when an event loads the map (vanilla's 54 entrance events skip their NPCs' walking
#       on it; no event sets or clears it);
#   1CC clear: an event's song carries over the map load (set and cleared by the scene that plays it)
STATIC_ENGINE_BITS = {0x1B5: False, 0x1B6: False, 0x1CC: False}
GIL_SHORT = 0x1BE                 # set by 85 (take gil) when the party has too little: the PR's RemoveGil
                                  # leaves 1 (paid) or 0 in MapLocalVariable 0, and its scripts branch on that
CHAR_BITS = range(0x2E0, 0x300)   # 2E0 + c: c recruited (shops, items), 2F0 + c: c available (party menus)
NPC_BITS = range(0x300, 0x700)    # an NPC record's show bit: event bit 300 + n
# engine bits the PR keeps no state for (1CC: a scene's song override, 1CE: party switching, 1C1/1C2: sprint / menu
# off...): setting or clearing one does nothing there (1BE, the gil-short bit, is read back: GIL_SHORT)
FIELD_ENGINE_BITS = range(0x1B0, 0x1D0)
UNEQUIP_ALL = "全員の装備を外す"   # the PR's "everyone's equipment off" (8D run over all 14 characters)
# vanilla's event words (E8-EB on 7E/1FC2 + 2n) the PR keeps as ScenarioVariables: word n -> variable index (paired
# scenes: word 0 the Coliseum / Cid counters, 1 the Imperial dinner score, 5-7 the shared counters)
WORD_VARIABLES = {0: 2, 7: 7, 1: 11, 5: 12, 6: 13}
# vanilla's routine copying the party's facing (engine bits 1B0-1B3: up / right / down / left, set from the leader's
# facing when an event starts, C0/BA80) into the case bits 1A0-1A3 (US CA/CA64); a mod's copies keep the bytes
FACING_PATTERN = bytes.fromhex("D3A0D3A1D3A2D3A3C0B001")
FACING_BITS = range(0x1B0, 0x1B4)
# vanilla's routine counting the party (US CA/C5C1, JP CA/C5B7): DE, then the case bits 1A0-1A3 = one / two / three / four
# members, its count kept in bits 124-126 on the way. Its start, clearing those three before the DE load and the first test
COUNT_PATTERN = bytes.fromhex("D324D325D326DEC0A001")
COUNT_BITS = range(0x1A0, 0x1A4)
CASE_BITS = range(0x1A0, 0x1AE)       # after a party load: bit 1A0 + c = character c (0-13)
COMPARE_BITS = {0x1A0: ("＝", "≠"), 0x1A1: ("＞", "≦"), 0x1A2: ("＜", "≧")}   # a word compare's result (EB)
_routines = {}


_vanilla_shop_groups = None


def vanilla_shop_groups():
    """{SNES shop: [PR product groups]}: the porter's own match of vanilla's shops to the PR's groups by stock
    (port.port_shops run read-only on the US ROM; the PR keeps a town's two shops, WoB and WoR, as two groups).
    A port that keeps vanilla's shop numbers writes its stock into these groups."""
    global _vanilla_shop_groups
    if _vanilla_shop_groups is None:
        import idmap
        import port
        van = E.load("us")
        with idmap.vanilla_items():               # vanilla's stock (a build may have a mod's items in)
            port.port_shops(van, van, {})
        _vanilla_shop_groups = {}
        for shop, group in port.port_shops.pairs:
            _vanilla_shop_groups.setdefault(shop, []).append(group)
    return _vanilla_shop_groups


def routines(rom, pattern):
    """Event offsets of the ROM's copies of the routine that starts with the bytes `pattern`, in its event banks."""
    key = (P.image_key(rom), pattern)
    if key not in _routines:
        data = getattr(rom, "data", b"")
        _routines[key] = {m.start() - 0x0A0000 for m in re.finditer(re.escape(pattern), data)
                          if 0x0A0000 <= m.start() < 0x0D0000}
    return _routines[key]


def facing_routines(rom):
    """The ROM's copies of the facing routine (FACING_PATTERN)."""
    return routines(rom, FACING_PATTERN)


def count_routines(rom):
    """The ROM's copies of the party-counting routine (COUNT_PATTERN)."""
    return routines(rom, COUNT_PATTERN)


def in_facing_routine(rom, off):
    """True for an instruction inside a copy of the facing routine (from its start to its return): never emitted,
    since every call to the routine becomes a direction branch."""
    data = getattr(rom, "data", b"")
    for start in facing_routines(rom):
        end = data.find(b"\xFE",0x0A0000 + start + len(FACING_PATTERN)) - 0x0A0000
        if start <= off <= end:
            return True
    return False


FRAME = 1 / 60
WAIT_FRAMES = {"wait_15": 15, "wait_30": 30, "wait_45": 45, "wait_60": 60, "wait_120": 120}
VOLUME_TIME = 0.035       # seconds per unit of an F6 fade: CB/2125 (14, to 32) and sc_e_0347 (0.7 s, to 0.2)
LOOP_SLOT = 1             # the environment sound slot of a scene's looping sound: a room's own ambience plays in 0
# the PR Move's speed index (0 as it walks, 1 half, 2 double, 3 a quarter, 4 four times, -1 the entity's own) for the
# SNES's speeds 0-5: what the PR's own scenes use where their event sets one
MOVE_SPEED = (3, 1, 0, 2, 4, 4)
PR_CONDITIONS = (9, 34, 10, 607, 604, 601, 11, 5)     # status 1's bits: Dark, Zombie, Poison, Magitek, Clear, Imp, Petrify, Wound
WALK_ANIM = {"up": "WalkB", "right": "WalkR", "down": "Default", "left": "WalkL"}
WALK_PICTURES = ("Default_", "WalkB_", "WalkL_", "WalkR_")
OWN_POSES = 0x29          # SNES poses from here on aren't a full character sheet's: each sprite's own
ARRIVAL_NEAR = 8          # tiles: how far a paired scene's arrival point may be from where the SNES warp lands
SCENE_ROOMS = "Map_4"     # the PR's rooms that only scenes use (Map_40012, Map_40034...): no door leads there
PLACE = len("Map_2005")   # the part of a PR room's name its town or dungeon shares (Map_20050, Map_20051_1...)
WORLD = {0: "Map_10010", 1: "Map_10020"}   # the World of Balance / Ruin
JUMP_OPERANDS = S.JUMP_OPERANDS
RANDOM_LOCAL = "$random_local"
NL = chr(10)


# --- the PR's scripts ------------------------------------------------------------------------------
def _json(path):
    return read_json(path)


def pr_summary(sc):
    """What a PR script does, in order: msgs, flag sets/resets/tests, music, sounds, battles, map
    changes, gifts, joins/leaves."""
    out = collections.defaultdict(list)
    for m in sc.get("Mnemonics", []):
        o = m.get("operands") or {}
        iv, sv = o.get("iValues") or [], o.get("sValues") or []
        op = m["mnemonic"]
        if op == "Msg" and sv and sv[0]:
            out["msgs"].append(sv[0])
        elif op == "Select":
            out["msgs"].extend(s for s in sv if s)
        elif op in ("SetFlag", "ResetFlag") and sv and sv[0] in FLAG_CATS:
            out["sets" if op == "SetFlag" else "resets"].append((sv[0], iv[0]))
        elif op == "Branch" and sv and sv[0] in FLAG_CATS:
            out["tests"].append((sv[0], iv[0]))
        elif op == "PlayBGM":
            out["bgm"].append(iv[0])
        elif op == "PlaySE":
            out["se"].append(iv[0])
        elif op in ("Encount", "EncountBoss"):
            out["battles"].append(iv[0])
        elif op == "ChangeMap":
            out["maps"].append(iv[0])
            out["arrivals"].append((iv[0], iv[1]))
        elif op == "GetItem":
            out["items"].append(iv[0])
        elif op == "SysCall" and sv and sv[0].startswith((JOIN, LEAVE)):
            out["party"].append(sv[0])
    return dict(out)


_pr_index = None


def pr_index():
    """{script name: summary} over every vanilla script (names lower-case; first file of a name)."""
    global _pr_index
    if _pr_index is None:
        import vcache

        def build():
            out = {}
            for rel in S._script_files():
                f = os.path.join(P.VANILLA, rel)
                try:
                    sc = _json(f)
                except (ValueError, UnicodeDecodeError):
                    continue
                name = os.path.splitext(os.path.basename(f))[0].lower()
                out.setdefault(name, pr_summary(sc))
            return out
        _pr_index = vcache.cached("event_translate_pr_index_v2", build)
        for summ in _pr_index.values():         # JSON made the (category, index) pairs lists
            for k in ("sets", "resets", "tests", "arrivals"):
                if k in summ:
                    summ[k] = [tuple(x) for x in summ[k]]
    return _pr_index


def key_scripts():
    """{PR story key: [script names that show it]}."""
    out = collections.defaultdict(list)
    for name, summ in pr_index().items():
        for k in summ.get("msgs", []):
            if name not in out[k]:
                out[k].append(name)
    return out


def index_dialog_hook(path):
    """A Translator `dialog` hook from the porter's dialogue index (rom_dialog.write_index: {"dialogues": {n: {"keys",
    "options"}}}): a mod's own dialogue -> its keys and choice keys; one the index doesn't list (kept, or written onto
    the PR's own lines) -> the PR's keys for that dialogue. None when there is no index."""
    if not path or not os.path.exists(path):
        return None
    index = read_json(path)["dialogues"]

    def hook(key):
        row = index.get(str(key)) if isinstance(key, int) else None
        if row and (row.get("keys") or row.get("options")):
            return list(row.get("keys") or []), list(row.get("options") or [])
        if row:
            return None, []
        keys = dialog_keys().get(key, []) if isinstance(key, int) else []
        msg = [k for k in keys if "_c_" not in k]
        return (msg[0] if msg else None), [k for k in keys if "_c_" in k]
    return hook


def dialog_keys():
    """{SNES dialogue: [PR story keys]} (dialog_map's pairs, in key order)."""
    st = os.stat(DIALOG_MAP)
    key = DIALOG_MAP, st.st_mtime_ns, st.st_size
    if key not in _dialog_keys:
        out = collections.defaultdict(list)
        for k, v in sorted(_json(DIALOG_MAP).items()):
            out[v[0]].append(k)
        _dialog_keys.clear()
        _dialog_keys[key] = out
    return collections.defaultdict(list, _dialog_keys[key])


_dialog_keys = {}     # the file as it was last read


def group(name):
    """A PR script's scene group: sc_e_0089_1 -> sc_e_0089 (the scene's scripts share it)."""
    parts = name.split("_")
    if len(parts) >= 3 and parts[0] == "sc" and parts[1] == "e":
        return "_".join(parts[:3])
    return name


# --- SNES scenes -----------------------------------------------------------------------------------
def scene(prog, entry, mode="field", follow_calls=True):
    """The instructions an entry point can reach (branches, choices, calls), in address order."""
    seen, todo, out = set(), [(entry, mode)], []
    while todo:
        off, md = todo.pop()
        while (off, md) not in seen:
            seen.add((off, md))
            ins = prog.code.get((off, md))
            if ins is None:
                break
            out.append(ins)
            for kind, t in ins.targets:
                if kind == "call" and not follow_calls:
                    continue
                if kind != "timer":
                    todo.append((t, md))
            if ins.flow in ("end", "choice") or off in prog.dead or off in prog.map_ends:
                break
            off += ins.size
            md = ins.next_mode if ins.next_mode in ("field", "vehicle") else md
    return sorted(out, key=lambda i: i.off)


def snes_summary(instrs, rom=None):
    out = collections.defaultdict(list)
    for ins in instrs:
        a = ins.args
        if "dlg" in a:
            out["dialogs"].append(E.dialog_key(ins))
        if ins.name in ("bit_set", "bit_clear", "v_bit_set", "v_bit_clear"):
            b = a["bit"][0]
            if b not in SCRATCH and b not in ENGINE_BITS and b not in CHAR_BITS:
                out["sets" if a["bit"][1] else "resets"].append(b)
        if "bits" in a:
            out["tests"].extend(b for b, _ in a["bits"] if b not in SCRATCH and b not in ENGINE_BITS and b not in CHAR_BITS)
        if ins.name in ("song", "song_volume", "song_fade_in"):
            out["songs"].append(a["song"])
        if ins.name == "sound":
            out["sounds"].append(a["sound"])
        if ins.name in ("battle", "battle_nogameover", "v_battle"):
            out["battles"].append(a["pack"])
        if ins.name in ("map", "map_fade", "v_map", "v_map2"):
            out["maps"].append(a["map"])
            out["arrivals"].append((a["map"], a["x"], a["y"]))
        if ins.name == "item_add":
            out["items"].append(a["item"])
        if ins.name == "esper_add":
            out["espers"].append(a["esper"])
        if ins.name == "gil_add":
            out["gil"].append(a["gil"])
        if ins.name == "party_char":
            out["party"].append((a["char"], a["party"]))
    return dict(out)


def pairs(prog=None, min_shared=1):
    """[(entry address, kind, map, PR scene group, shared dialogues, SNES dialogues, PR scripts)]:
    each SNES entry point's scene paired with the PR scene group showing most of its dialogue."""
    prog = prog or E.Program(E.load("us")).walk_all()
    dk, ks = dialog_keys(), key_scripts()
    out, done = [], set()
    for off, kind, m, det in prog.entries:
        if off in done or (off, "field") not in prog.code:
            continue
        done.add(off)
        ins = scene(prog, off)
        dl = [d for d in snes_summary(ins).get("dialogs", []) if isinstance(d, int)]
        if not dl:
            continue
        votes = collections.Counter()
        scripts = collections.defaultdict(set)
        for d in set(dl):
            gs = set()
            for k in dk.get(d, []):
                for sname in ks.get(k, []):
                    gs.add(group(sname))
                    scripts[group(sname)].add(sname)
            for g in gs:
                votes[g] += 1
        if not votes:
            continue
        g, n = min(votes.items(), key=lambda kv: (-kv[1], kv[0]))   # deterministic on ties
        if n >= min_shared:
            out.append((off, kind, m, g, n, len(set(dl)), sorted(scripts[g])))
    out.sort(key=lambda r: (-r[4], r[0]))
    return out


def group_summary(g, scripts=None):
    """The union of a PR scene group's scripts' summaries (sc_e_0089, sc_e_0089_1...)."""
    idx = pr_index()
    names = scripts or [n for n in idx if group(n) == g]
    out = collections.defaultdict(list)
    for n in names:
        for k, v in idx.get(n, {}).items():
            out[k].extend(v)
    return dict(out)


# --- learning --------------------------------------------------------------------------------------
def _associate(pairs_, a_key, b_key, min_support=2):
    """Tie each SNES value to the PR value seen with it in the most paired scenes. -> {a: [b,
    together, a's scenes, b's scenes, how]}."""
    co = collections.defaultdict(collections.Counter)
    na, nb = collections.Counter(), collections.Counter()
    for sn, pr in pairs_:
        A, B = sorted(set(sn.get(a_key, [])), key=repr), sorted(set(pr.get(b_key, [])), key=repr)
        for a in A:
            na[a] += 1
            for b in B:
                co[a][b] += 1
        for b in B:
            nb[b] += 1
    out = {}
    for a, c in co.items():
        ranked = sorted(c.items(), key=lambda kv: (-kv[1] / (na[a] + nb[kv[0]] - kv[1]), -kv[1], repr(kv[0])))
        b, n = ranked[0]
        jacc = n / (na[a] + nb[b] - n)
        if n >= min_support and jacc >= 0.34:
            out[a] = [b, n, na[a], nb[b], "votes"]
        elif n == na[a] == nb[b] == 1 and len(c) == 1:
            out[a] = [b, n, na[a], nb[b], "single"]
    return out


def _associate_seq(pairs_, a_key, b_key):
    """Songs and sounds: several SNES values may share one PR value, and a PR sound may be in many
    scenes. A scene whose SNES and PR lists have the same length votes position by position (2),
    else every PR value of the scene gets a share. Tie = the value with most of a's votes (>= half)."""
    votes = collections.defaultdict(collections.Counter)
    total = collections.Counter()
    for sn, pr in pairs_:
        A, B = sn.get(a_key, []), pr.get(b_key, [])
        if not A or not B:
            continue
        if len(A) == len(B):
            for a, b in zip(A, B):
                votes[a][b] += 2
                total[a] += 2
        else:
            for a in sorted(set(A)):
                for b in sorted(set(B)):
                    votes[a][b] += 1 / len(set(B))
                total[a] += 1
    out = {}
    for a, c in votes.items():
        b, v = min(c.items(), key=lambda kv: (-kv[1], kv[0]))
        if v >= 0.5 * total[a] and v >= 1:
            out[a] = [b, round(v, 2), total[a], "votes" if total[a] >= 2 else "single"]
    return out


def learn(write=True):
    """Learns SNES -> PR ties over every paired scene; writes data/snes_event_maps.json."""
    prog = E.Program(E.load("us")).walk_all()
    ps = pairs(prog)
    data = []
    for off, kind, m, g, n, nd, scripts in ps:
        if n < 1:
            continue
        sn = snes_summary(scene(prog, off))
        pr = group_summary(g)
        data.append((sn, pr))
    # flags: sets with sets, resets with resets, tests with tests; a tie from sets wins
    flag = {}
    for a_key, b_key, how in (("sets", "sets", "set"), ("resets", "resets", "reset"), ("tests", "tests", "test")):
        for bit, v in _associate(data, a_key, b_key).items():
            if bit not in flag:
                flag[bit] = [v[0][0], v[0][1], v[1], v[2], v[3], f"{how}-{v[4]}"]
    # second pass: in a pair whose still-untied SNES sets and PR sets are as many, tie them in order
    # (both games set a scene's flags in the scene's order); a tie needs every such pair to agree
    tied_pr = {(v[0], v[1]) for v in flag.values()}
    votes = collections.defaultdict(collections.Counter)
    for sn, pr in data:
        a = [b for b in dict.fromkeys(sn.get("sets", [])) if b not in flag]
        b = [f for f in dict.fromkeys(pr.get("sets", [])) if f not in tied_pr]
        if a and len(a) == len(b):
            for x, y in zip(a, b):
                votes[x][y] += 1
    for bit, c in sorted(votes.items()):
        f, n = min(c.items(), key=lambda kv: (-kv[1], kv[0]))
        if n == sum(c.values()) and f not in tied_pr:
            flag[bit] = [f[0], f[1], n, n, n, "set-order"]
            tied_pr.add(f)
    bgm = _associate_seq(data, "songs", "bgm")
    se = _associate_seq(data, "sounds", "se")
    # map loads: each SNES arrival (map, x, y) -> the PR ChangeMap (map, point) in the same place of
    # the paired scene; a SNES map -> the PR map most of its arrivals went to
    arr = {k: v for k, v in _associate_seq(data, "arrivals", "arrivals").items() if v[3] == "votes"}  # 2+ scenes
    by_map = collections.defaultdict(collections.Counter)
    for (m, x, y), v in arr.items():
        by_map[m][v[0][0]] += 1
    map_ties = {m: [min(c.items(), key=lambda kv: (-kv[1], kv[0]))[0], sum(c.values())] for m, c in by_map.items()}
    out = {"_doc": "SNES -> PR ties learned by tools/event_translate.py learn from paired vanilla scenes "
                   "(SNES event bit -> [PR flag category, index, scenes together, SNES scenes, PR scenes, how]; "
                   "song -> [PR bgm id, ...]; sound -> [PR se id, ...]; arrival 'map,x,y' -> [[PR map id, point], "
                   "votes, scenes, how]; SNES map -> [PR map id, arrivals])",
           "pairs": len(data),
           "flags": {f"{b:03X}": v for b, v in sorted(flag.items())},
           "bgm": {str(k): v for k, v in sorted(bgm.items())},
           "se": {str(k): v for k, v in sorted(se.items())},
           "arrivals": {"%d,%d,%d" % k: [list(v[0])] + v[1:] for k, v in sorted(arr.items())},
           "maps": {str(k): v for k, v in sorted(map_ties.items())}}
    if write:
        write_json(MAPS_FILE, out, ensure_ascii=False, indent=0)
    return out


_maps = None


def read_json(path, tries=10):
    """json.load of a file another tool or port may be replacing (write_json): Windows refuses the open
    for the instant of a replace (PermissionError), so that is retried 10 times, 50 ms apart."""
    import time
    for attempt in range(tries):
        try:
            with open(path, encoding="utf-8-sig") as f:
                return json.load(f)
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(0.05)


def write_json(path, obj, **dump_args):
    """json.dump to a temporary file next to `path`, then os.replace() it over `path`: a tool or port
    reading the file meanwhile sees the old whole file or the new one, never a half-written one.
    (Windows refuses the replace while another process has the file open: retried for ~2 s.)"""
    import time
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, **dump_args)
    for attempt in range(40):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 39:
                os.remove(tmp)
                raise
            time.sleep(0.05)


# A ported mod's own song table {SNES song: PR bgm id} (tools/snes_music.py's song_bgm.json: its own songs 1000 + n,
# the song pack's ids; vanilla's songs their tracks), set by use_mod_songs; empty: vanilla's songs only
MOD_SONGS = {}


def use_mod_songs(table):
    """Translate song commands with a mod's own song table: a dict, or the path of snes_music's song_bgm.json (or of
    the music folder holding it). Returns how many songs it names."""
    if isinstance(table, str):
        path = os.path.join(table, "song_bgm.json") if os.path.isdir(table) else table
        table = {int(k): v for k, v in _json(path)["songs"].items()}
    MOD_SONGS.clear()
    MOD_SONGS.update({int(k): v for k, v in table.items()})
    return len(MOD_SONGS)


def song_bgm(song):
    """An SNES song id -> the PR's bgm id: a ported mod's own table (use_mod_songs), the kit's song table
    (snes_songs.FF6_SONG_PR_BGM, checked by hand), else a tie learned from paired scenes; None: no PR track
    (jingles, a mod's new songs without a song pack)."""
    import snes_songs
    if song in MOD_SONGS:
        return MOD_SONGS[song]
    b = snes_songs.FF6_SONG_PR_BGM.get(song)
    return b if b is not None else maps()["bgm"].get(song)


def maps():
    global _maps
    if _maps is None:
        from kit_data import kit_data
        d = _json(kit_data(MAPS_FILE, "the remaster's flags, songs and sounds for the SNES's"))
        _maps = {"flags": {int(k, 16): (v[0], v[1]) for k, v in d["flags"].items()},
                 "bgm": {int(k): v[0] for k, v in d["bgm"].items()},
                 "se": {int(k): v[0] for k, v in d["se"].items()},
                 "arrivals": {tuple(int(x) for x in k.split(",")): tuple(v[0]) for k, v in d.get("arrivals", {}).items()},
                 "maps": {int(k): v[0] for k, v in d.get("maps", {}).items()},
                 "either": {},                      # bit -> the PR flags that mean it is set when any of them is
                 "se_loops": {},                    # SNES sound -> the PR SE that loops as it does
                 "se_silent": set(),                # SNES sounds that play nothing
                 "song_env": {}}                    # SNES song that is a place's noise -> the PR's environment sound
        o = _json(kit_data(OVERRIDES_FILE, "the ties of SNES flags, songs and sounds confirmed by hand"))   # these win
        for k, v in o.get("flags", {}).items():
            _maps["flags"][int(k, 16)] = (v[0], v[1])
        _maps["either"] = {int(k, 16): [tuple(x) for x in v[:-1]] for k, v in o.get("either", {}).items()}
        for k, v in o.get("se", {}).items():         # SNES sound (decimal) -> PR SE id
            if not k.startswith("_"):
                _maps["se"].setdefault(int(k), v)
        _maps["se_loops"] = {int(k): v[0] for k, v in o.get("se_loops", {}).items()}
        _maps["song_env"] = {int(k): v[0] for k, v in o.get("song_env", {}).items()}
        import recorded_sounds                      # the mod's own recordings, for the sounds the PR has none for
        once, loops, _maps["se_silent"] = recorded_sounds.ties()
        for cue, se in once.items():
            if cue not in _maps["se_loops"]:
                _maps["se"].setdefault(cue, se)
        for cue, se in loops.items():
            _maps["se_loops"].setdefault(cue, se)
    return _maps


# --- flags of a mod's own --------------------------------------------------------------------------
# The PR's flags no vanilla script or master table uses (one 1024-flag array, ScenarioFlag1-4 x 256; the minimap's
# map_flag uses ScenarioFlag4 132-206), in the order a mod's own bits take them: 366 flags. The PR's 1024 treasure
# flags past its chests (0-272) are free too, but a port's new chests take them from 300 (mod_maps.CHEST_FLAGS): a
# caller adds a treasure range above its chests' (TreasureFlag3 = treasure flags 512-767).
FREE_FLAG_RANGES = (("ScenarioFlag4", 0, 131), ("ScenarioFlag3", 80, 255), ("ScenarioFlag4", 207, 255),
                    ("ScenarioFlag3", 23, 31))


def loop_stop(comment="", slot=LOOP_SLOT):
    return op("StopEnvSe", i=[slot], comment=comment)


SOUND_VOLUME = "KIT:sound_volume"   # PrKit/Events/SceneSounds.cs: <0-255 of the player's setting> <seconds>


def sound_volume(level, seconds, comment=""):
    return op("SysCall", s=[f"{SOUND_VOLUME} {level} {seconds}"], comment=comment)


def _env_slot(o):
    """The environment slot an op plays a sound in, None for any other op."""
    return o["operands"]["iValues"][2] if o["mnemonic"] == "PlayEnvSe" else None


def _low_sounds(o):
    call = (o["operands"]["sValues"] or [""])[0] if o["mnemonic"] == "SysCall" else ""
    return call.startswith(SOUND_VOLUME) and call.split()[1] != "255"


def end_sounds(ops, loop=False, quiet=False, noise=False, low=False):
    """`ops` of an event that starts a looping sound (`loop`), a place's noise for a song (`noise`) or turns the music
    (`quiet`) or the effects (`low`) down, with it undone where the scene leaves off (a map, a battle, its end), so that
    none outlives it. The next sound ends the loop too: on the SNES it takes its channel; the next song ends the noise."""
    out = []
    for k, o in enumerate(ops):
        n = o["mnemonic"]
        leaves = n in ("ChangeMap", "Encount", "Exit")
        if loop and (leaves or n == "PlaySE" or _env_slot(o) == LOOP_SLOT):
            out.append(loop_stop("the looping sound ends"))
        if noise and (n in ("PlayBGM", "ReplayBgm") or n == "StopBGM" and not (k + 1 < len(ops) and _env_slot(ops[k + 1]) == 0)):
            out.append(loop_stop("the next song ends the noise", 0))
        if quiet and leaves:
            out.append(op("SetVolume", i=[0, 1], r=[0, 1], comment="the music as loud as it was"))
        if low and leaves:
            out.append(sound_volume(255, 0, "the effects as loud as they were"))
        out.append(o)
    return out


# ops a scene can run while its people still walk; before any other the walks are waited for
BESIDE_MOVES = {"Nop", "Wait", "Msg", "MsgClose", "MsgFinishWait", "ExecMsg", "Tag", "SetGilTag", "Select", "Jump", "Return",
                "PlaySE", "StopSE", "PlayEnvSe", "StopEnvSe", "PlayBGM", "StopBGM", "PauseBGM", "ReplayBgm", "SetVolume",
                "WaitBgmTiming", "SyncBGM", "SyncSE", "Flash", "ColorFade", "FadeIn", "FadeOut", "Shake", "BackdropColor",
                "SetFlag", "ResetFlag", "Calc", "VariableAssign", "SetRandomValue", "GetItem", "RemoveItem", "RemoveGil"}
PUPPET_TRACKS = 32          # Last.Interpreter.Integrator.kPuppetCoreNum


def beside_moves(o):
    n = o["mnemonic"]
    if n == "SysCall":
        return o["operands"]["sValues"][0].startswith("SNES:") or \
            o["operands"]["sValues"][0].startswith("KIT:") and not o["operands"]["sValues"][0].startswith("KIT:party")
    return n in BESIDE_MOVES or n.startswith("Branch")


def same_actor(a, b):
    """Whether two PR entity ids can be one person: the same id, or a party slot (-1001..) and a character (-1..)."""
    return a == b or a < 0 and b < 0 and (a <= PARTY_SLOT) != (b <= PARTY_SLOT)


def moves_together(segs):
    """`segs` ([(label, ops)] with jumps as "@label") with the walks the SNES doesn't wait for running beside the scene.
    The PR's switch for that is ExecPuppet's first operand (Call's second one does nothing): all its own such blocks have
    both. A walk has a track, and SetPuppet on one still in use fails, so every person of the script gets a track of their
    own, and a FinishPuppet goes before the next order to somebody who may still walk (the SNES waits for them too) and
    before whatever a scene can't do beside a walk: a battle, a map, its end."""
    ops = [o for _, block in segs for o in block]
    at = {}
    for n, o in enumerate(ops):
        if o["mnemonic"] == "Nop" and o["label"]:
            at.setdefault(o["label"], n)
    def goes(o):                # the ops it can jump to
        return [at[v[1:]] for v in o["operands"]["iValues"] if isinstance(v, str) and v[1:] in at]
    def block(n):               # (its SetPuppets, its ExecPuppet) of the puppet block at op n, or None
        people = []
        for o in ops[n:]:
            if o["mnemonic"] == "SetPuppet":
                people.append(o)
            elif o["mnemonic"] == "ExecPuppet":
                return people, o
            elif o["mnemonic"] != "Nop":
                return None
    calls, alone = {}, {}       # call op -> its puppet block; block -> whether nobody waits for it
    for n, o in enumerate(ops):
        found = block(goes(o)[0]) if o["mnemonic"] == "Call" and goes(o) else None
        if found:
            calls[n] = found
            loose = (o["operands"]["iValues"] + [0, 0])[1] == 1
            alone[id(found[1])] = alone.get(id(found[1]), True) and loose
    if not any(alone.values()):
        return segs
    track = {}
    for people, run in calls.values():
        taken = set()
        for o in people:
            t = track.setdefault(o["operands"]["iValues"][1], len(track) % PUPPET_TRACKS)
            while t in taken:
                t = (t + 1) % PUPPET_TRACKS
            taken.add(t)
            o["operands"]["iValues"][0] = t
        run["operands"]["iValues"][:1] = [int(alone[id(run)])]

    def inside(n):              # the Returns of the subroutine at op n
        seen, todo, out = set(), [n], []
        while todo:
            k = todo.pop()
            if k in seen or k >= len(ops):
                continue
            seen.add(k)
            m = ops[k]["mnemonic"]
            if m == "Return":
                out.append(k)
            elif m != "Exit":
                todo += ([] if m in ("Call", "SetPuppet") else goes(ops[k])) + ([] if m == "Jump" else [k + 1])
        return out
    back = collections.defaultdict(set)
    for n, o in enumerate(ops):
        if o["mnemonic"] == "Call" and n not in calls and goes(o):
            for r in inside(goes(o)[0]):
                back[r].add(n + 1)
    # who may still walk when an op runs: every way there taken together, until nothing changes
    walking, waits = [None] * (len(ops) + 1), set()
    todo = [sum(len(part) for _, part in segs[:k]) for k, (_, part) in enumerate(segs) if part]
    for n in todo:
        walking[n] = frozenset()
    while todo:
        n = todo.pop()
        if n >= len(ops):
            continue
        o, now = ops[n], walking[n]
        m = o["mnemonic"]
        people = [tuple(p["operands"]["iValues"][:2]) for p in calls[n][0]] if n in calls else []
        if now and (any(t == u or same_actor(e, f) for t, e in people for u, f in now) if n in calls else
                    m not in ("Call", "SetPuppet", "ExecPuppet", "FinishPuppet") and not beside_moves(o)):
            waits.add(n)
        if n in waits or m == "FinishPuppet":
            now = frozenset()
        if n in calls:
            now, onward = now | frozenset(people) if alone[id(calls[n][1])] else frozenset(), [n + 1]
        elif m == "Return":
            onward = sorted(back[n])
        elif m == "Call":
            onward = goes(o) or [n + 1]
        else:
            onward = ([] if m == "SetPuppet" else goes(o)) + ([] if m in ("Jump", "Exit") else [n + 1])
        for k in onward:
            if walking[k] is None or not now <= walking[k]:
                walking[k] = now | (walking[k] or frozenset())
                todo.append(k)
    out, n = [], 0
    for label, part in segs:
        new = []
        for o in part:
            if n in waits:
                new.append(op("FinishPuppet", comment="who still walks arrives first"))
            new.append(o)
            n += 1
        out.append((label, new))
    return out


class FlagAlloc:
    """PR flags for SNES bits vanilla's PR has no tie for (a mod's new story bits, NPC bits on its
    own maps): handed out in order from a free range and kept in a JSON file, so a bit keeps its
    flag from one build to the next. Default range: ScenarioFlag4 0-131, which no vanilla script
    touches (a mod uses the same range for its own flags: the two mods never run together).
    `ranges`: [(category, first, last)] handed out in order instead (FREE_FLAG_RANGES: all of the
    PR's free scenario flags)."""

    def __init__(self, path, category="ScenarioFlag4", first=0, last=131, ranges=None):
        assert category.startswith("ScenarioFlag"), "treasure flags are the chests' (T-Edition's new ones: 300-369)"
        self.path, self.category, self.first, self.last = path, category, first, last
        self.ranges = tuple(ranges) if ranges else ((category, first, last),)
        self.table = self._disk()

    def _disk(self):
        if self.path and os.path.exists(self.path):
            return {int(k, 16): tuple(v) for k, v in read_json(self.path).items()}
        return {}

    def get(self, bit):
        if bit not in self.table:
            # another session may share the file (a mod's events and EX's): take its entries first
            for k, v in self._disk().items():
                self.table.setdefault(k, v)
        if bit not in self.table:
            used = {tuple(v) for v in self.table.values()}
            free = next(((c, i) for c, a, b in self.ranges for i in range(a, b + 1) if (c, i) not in used), None)
            if free is None:
                raise ValueError(f"{self.path}: every free PR flag is taken ({self.ranges}); bit {bit:03X} has none")
            self.table[bit] = free
        return self.table[bit]

    def reserve(self, bits):
        """Hands out flags for `bits` now, in this order (bits other tools read by flag: a mod's
        achievement or boss bits), and saves."""
        for b in bits:
            self.get(b)
        self.save()
        return {b: self.table[b] for b in bits}

    def save(self):
        """Writes the table merged with what's on disk now (entries another session added are kept;
        the same bit on two flags, or two bits on one flag, is an error)."""
        if not self.path:
            return
        disk = self._disk()
        for k, v in disk.items():
            if k in self.table and self.table[k] != v:
                raise ValueError(f"{self.path}: bit {k:03X} is {v} on disk but {self.table[k]} here")
            self.table.setdefault(k, v)
        owners = {}
        for k, v in self.table.items():
            if v in owners:
                raise ValueError(f"{self.path}: {v} given to bits {owners[v]:03X} and {k:03X}")
            owners[v] = k
        write_json(self.path, {f"{k:03X}": list(v) for k, v in sorted(self.table.items())}, indent=0)


def story_flag(bit, alloc_path):
    """A story bit's PR flag (category, index): vanilla's tie (maps()["flags"]), else the mod's own from its
    FlagAlloc file (a path relative to prdata.ROOT, or absolute), saved there. Every step that sets, clears or
    reads a mod's bit outside the event port asks here, so they agree on its flag."""
    flag = maps()["flags"].get(bit)
    if flag:
        return tuple(flag)
    assert alloc_path, f"story bit {bit:03X}: no PR flag of vanilla's and no FlagAlloc file for the mod's own"
    import prdata as P
    alloc = FlagAlloc(alloc_path if os.path.isabs(alloc_path) else os.path.join(P.ROOT, alloc_path))
    flag = alloc.get(bit)
    alloc.save()
    return tuple(flag)


def added_bits(mod_rom, van_rom, call_site):
    """The story bits a mod's inserted event subroutine sets or clears beyond what it displaced: the mod's
    call at `call_site` (an event address, offset from CA/0000) runs to its return; the vanilla ops in the
    bytes the call overwrote are the displaced ones it repeats. -> [(bit, set?)] for bits below 0x300 (NPC bits
    are a room's own, the port's rooms decide them)."""
    import copy
    import snes_events as E
    raw = mod_rom.ev(call_site, 4)
    assert raw[0] == 0xB2, f"{call_site:05X}: not a call (B2) in the mod's events"
    target, size = raw[1] | raw[2] << 8 | raw[3] << 16, 4
    # the mod's subroutine may sit past the event code the decoder knows (a mod's own bank): a copy that
    # takes that bank as code
    rom = copy.copy(mod_rom)
    rom.tables = copy.copy(mod_rom.tables)
    rom.tables.code_ranges = list(mod_rom.tables.code_ranges) + [(target & ~0xFFFF, (target & ~0xFFFF) + 0x10000)]
    displaced, at = set(), call_site
    while at < call_site + size:
        ins = E.decode(van_rom, at)
        if ins is None:
            break
        if ins.name in ("bit_set", "bit_clear"):
            displaced.add(tuple(ins.args["bit"]))
        at += ins.size
    out = []
    for ins in E.script(rom, target):
        if ins.name in ("bit_set", "bit_clear") and ins.args["bit"][0] < 0x300 and tuple(ins.args["bit"]) not in displaced:
            out.append(tuple(ins.args["bit"]))
    return out


# --- translation -----------------------------------------------------------------------------------
def op(mnemonic, i=(), s=(), r=(), label="", kind=1, comment=""):
    o = S.op(mnemonic, i=i, s=s, r=r, label=label, kind=kind)
    o["comment"] = comment
    return o


def lab(name, kind=1):
    return S.label(name, kind=kind)


def _with_bits(ins, bits):
    """A copy of condition `ins` testing only `bits` (the terms another part of a translation left)."""
    out = copy.copy(ins)
    out.args = dict(ins.args, bits=bits)
    return out


def stub(ins, why=""):
    return op("SysCall", s=[f"SNES:{ins.name}"], comment=f"{E.fmt(ins.off)} {ins.raw.hex(' ').upper()} {why}".strip())


def trigger_uses_action(kind, object_type=None):
    """Whether an entrance, NPC talk or tile binding starts with the action button."""
    return kind == "npc" or (kind == "tile" and object_type in EXAMINE_OBJECT_TYPES)


def battle_bits_tested(prog):
    """The battle bits ($1DC9+) a program's events test (B7)."""
    if not hasattr(prog, "battle_bits_tested"):
        prog.battle_bits_tested = {i.args["bit"] for i in prog.code.values() if i.name == "if_battle_bit_clear"}
    return prog.battle_bits_tested


@functools.lru_cache(maxsize=None)
def native_battle_rules():
    """The battle bits whose rule the PR runs from a battle script (port_native_bits)."""
    import port_native_bits
    return frozenset(r["bit"] for r in port_native_bits.rules().get("battle_bits", ()))


# what the remaster's scripts have no command for, and what they do instead (the reason a stub carries)
NO_PR_FORM = {
    "obj_graphics": "another look for the actor: PR scenes bring a second entity with that look",
    "obj_palette": "another palette for the actor: PR actors have their colours in their sprites",
    "obj_vehicle": "riding art: PR scenes bring an entity drawn riding",
    "obj_event": "another event on the actor: PR rooms keep one entity layer per state",
    "bg_palette": "a palette of the room: PR rooms are drawn in their colours",
    "bg_anim_speed": "speed of the room's tile animation: the PR's runs by itself",
    "spotlight": "a circle of light: the PR's is a command for one room",
    "party_map": "where a party waits: PR rooms place the parties of their own scenes",
    "party_pos": "where a party waits: PR rooms place the parties of their own scenes",
    "party_restore": "the party before the split: PR scenes keep it by a command of their own",
    **dict.fromkeys(("scroll_bg1", "scroll_bg2", "scroll_bg3", "scroll_bg1_to", "scroll_bg2_to", "scroll_bg3_to"),
                    "one layer scrolled by itself: the PR has it for the rooms of its own scenes alone"),
    **dict.fromkeys(("ending", "ending2", "cut_airship_ending", "cut_title", "cut_magitek_march", "cut_mine_cart"),
                    "a film of the SNES's: the PR has its own"),
    "char_name": "another name for a character: the PR keeps the one the player gave",
    "party_set": "nobody named",
    "song_ctrl2": "a wait for a place in the SNES's song",
}
# why a tile change isn't drawn (snes_rooms.tile_plan's tags)
NO_TILES = {
    "bg3": "a change of the third layer: PR rooms draw it their own way",
    "no layout": "the SNES map has no such layer",
    "no SNES layout": "the SNES map has no such layer",
    "no PR tiles": "the PR room isn't drawn after this SNES map",
}
GAME_OVER = ("Map_40012", 1, "sc_e_0258_1")          # the PR's game over for a scene the player fails: room, point, script


FACING_STEP = ((0, -1), (1, 0), (0, 1), (-1, 0))     # the tile in front of the party facing up, right, down, left (1B0-1B3)


def action_facings(prog, entry, mode="field"):
    """The directions (0 up, 1 right, 2 down, 3 left) in which the event at `entry` answers the action button, when it
    does nothing without it (it tests the button and leaves); None for an event that a step on its tile starts."""
    def acts(pressed, facing):
        seen, todo = set(), [(entry, mode)]
        while todo:
            key = todo.pop()
            ins = prog.code.get(key)
            if key in seen or ins is None:
                continue
            seen.add(key)
            if ins.cls not in ("flow", "wait"):
                return True
            ways = [(t, key[1]) for kind, t in ins.targets if kind != "timer"]
            onward = ins.flow not in ("end", "choice") and ins.name != "return" and key[0] not in prog.dead
            bits = ins.args.get("bits", ())
            met = [w == (pressed if b == ACTION_BUTTON_BIT else b == FACING_BITS[facing]) for b, w in bits
                   if b == ACTION_BUTTON_BIT or b in FACING_BITS]
            if met:                                # these terms decide the branch, alone or with the rest
                any_of, alone = E.matches_any(ins.op), len(met) == len(bits)
                if any(met) if any_of else alone and all(met):
                    onward = False
                elif alone if any_of else not all(met):
                    ways = []
            todo += ways + ([(key[0] + ins.size, key[1])] if onward else [])
        return False
    if any(acts(False, facing) for facing in range(4)):
        return None
    return tuple(facing for facing in range(4) if acts(True, facing)) or None


def examined_spot(prog, entry, x, y, mode="field"):
    """Where the PR has the thing to examine (EXAMINE_OBJECT_TYPES) for an event of the SNES tile (x, y) that only
    answers the action button: the tile it makes the party face (its own when any direction will do; so do all but a
    few of vanilla's 177 such tiles). None: a tile to step on."""
    facings = action_facings(prog, entry, mode)
    if facings is None:
        return None
    dx, dy = FACING_STEP[facings[0]] if len(facings) == 1 else (0, 0)
    return x + dx, y + dy


class BattleContinuations:
    """Share translated post-battle scripts across entry points with the same room bindings.

    Use one instance per decoded program and matching event bindings, and a unique script-name
    prefix. The caller writes each entry's newly generated scripts from Translator.after.
    """

    def __init__(self, prefix):
        self.prefix = prefix
        self.scripts = {}
        self.calls = {}


class Translator:
    """One SNES entry point -> one PR script (plus after-battle scripts). Hooks a mod overrides:
    dialog(key) -> (msg key, choice keys), entity(obj) -> PR entity, place(map, x, y)."""

    def __init__(self, rom, name, snes_map=None, alloc=None, dialog=None, prog=None, pr_map=None):
        self.rom, self.name, self.snes_map = rom, name, snes_map
        self.prog = prog or E.Program(rom)
        self.alloc = alloc or FlagAlloc(None)
        self.dialog_hook = dialog
        self.pr_map = pr_map
        self.report = collections.Counter()      # (class, how) -> count
        self.stubs = collections.Counter()       # class -> count of SNES commands left as SysCall stubs
        self.done = collections.Counter()        # class -> count translated
        self.blocks = []                         # [(label, ops)] (segments after Main)
        self.subs = {}                           # SNES call target -> label
        self.puppet_n = 0
        self.after = []                          # [(name, script)] after-battle scripts
        self.shared_n = 0                        # scripts not made again because another way had made them (continuation)
        self.passed_on = {}                      # what a continuation got from the script before it (child)
        self.pending_wait = False                # an async puppet call not yet finished
        self.joined = set()                      # characters joined in this scene
        self.stub_at = {}                        # SNES address -> (class, command) left as a stub
        self.fallbacks = {}                      # SNES routine -> a PR script to graft in its place
        self.needs_formations = set()            # formations whose battles wait for a PR party
        self.needs_npcs = set()                  # (PR map, SNES map, NPC) a scene shows that the PR room lacks
        self.grafted = {}                        # PR script name -> its Main label here
        self.extra_locals, self.extra_anims = [], []
        self._dk = None
        self.sub_case = {}                       # called routine -> the case word it leaves (None: the caller's)
        self._exits = None                       # the case word at each return of the routine being translated
        self.colors = TI.OWN_COLORS              # what the scene has made of the room's colors so far (snes_tints)
        self.guests = {}                         # guest slot (0E, 0F) -> the properties this script gave it (40)
        self.stage_from = self._stages = None    # (address, mode) this script starts at; snes_stage.stages of it
        self.start_tiles = {}                    # SNES object -> the PR tile it stands on when this script starts

    # --- hooks ----------------------------------------------------------------------------------
    pressed_a = None                  # set per entry once its trigger is known
    battle_continuations = None       # opt in for field subroutines that cross a battle
    native_random_jump = False       # opt in to emitting the PR's native roll and branch
    gil_award_syscall = None          # runtime command for awarding a literal amount of gil
    # runtime command for a tile change the PR map can't show by itself (73/74: cells copied from other cells of the
    # same PR map, `tiles_call`): PrKit's KIT:tiles (plugin/PrKit/Ff6/FieldTiles.cs; the mod's plugin opts in with
    # FieldTiles.Enable); None: such a change stays a stub
    tiles_command = "KIT:tiles"
    # runtime command that opens a PR product group (9B): PrKit's KIT:shop (plugin/PrKit/Ff6/FieldShops.cs; the mod's
    # plugin opts in with FieldShops.Enable); shop_groups: {SNES shop: [PR groups]} (None: vanilla_shop_groups)
    shop_command = "KIT:shop"
    # runtime command that unequips one character (8D outside an all-14 run): PrKit's KIT:unequip
    # (plugin/PrKit/Ff6/FieldEquip.cs; FieldEquip.Enable); None: a stub
    unequip_command = "KIT:unequip"
    # field timers (A0 / A1): PrKit's KIT:timer_start / KIT:timer_reset (plugin/PrKit/FieldTimers.cs;
    # FieldTimers.Enable plus its Update / OnGUI each frame); None: stubs
    timer_command = "KIT:timer"
    # who is in the parties (3F, 3C, and the choice made in a party menu): PrKit's KIT:party / KIT:party_order, and a
    # character raised to the party's average level (77): KIT:level_avg (plugin/PrKit/Ff6/FieldParty.cs and
    # SnesRecruitLevels.cs; FieldParty.EnableEventCommands, SnesRecruitLevels.EnableLevelAverage); None: stubs
    party_command = "KIT:party"
    level_command = "KIT:level_avg"
    shop_groups = None
    # the case word (1A0-1AF) as the last load left it: "facing", "count" (the party's size), "cmp" (cmp_state =
    # (category, index, value) the result tests compare, or (category, (equal, greater, less), None): the variables a
    # runtime command of the mod's left the three results in, 1 or 0), or the DE-E3 load's name; tests and switches of the case bits read it (cond, switch)
    case_kind = None
    cmp_state = None
    # {address of a test: the DE-E3 load it counts on} where a mod's event never loads the case word itself and reads
    # what the last event left in it
    case_words = {}
    # the case word's loads the PR can test per character: DE (the active party) -> BranchByCharacter scope 0; the
    # created / recruited / available / any-party loads -> scope 1 (the PR's "who's here at all" checks)
    CASE_SCOPE = {"case_party": 0, "case_created": 1, "case_recruited": 1, "case_available": 1, "case_parties": 1}

    def untied(self, bit):
        """A story bit with no PR flag: no learned tie, not one of the mod's own (own_bits), not already given a flag
        of the mod's (alloc). Setting an NPC's show bit that is untied shows or hides its PR entity instead."""
        return (bit not in self.own_bits and maps()["flags"].get(bit) is None and bit not in SCRATCH
                and bit not in ENGINE_BITS and bit not in CHAR_BITS
                and bit not in (self.alloc.table if self.alloc is not None else ()))

    def decided(self, bit):
        """The value of an untied story or NPC bit that nothing in the game changes (snes_events.Program.constant_bit), or
        None. Leftovers of the SNES game's making: scenes test them, no event and no code sets them."""
        if bit in self.own_bits or bit in SCRATCH or bit in CHAR_BITS or maps()["flags"].get(bit) or bit in maps()["either"] \
                or bit in (self.alloc.table if self.alloc is not None else ()):
            return None
        return self.prog.constant_bit(bit)

    def known_bit(self, bit):
        """The value a condition can take a bit to have: an engine bit's as the party walks in, or a decided one's."""
        known = STATIC_ENGINE_BITS.get(bit)
        return self.decided(bit) if known is None else known

    def npc_absent(self, obj):
        """Whether SNES object `obj` is an NPC of this map (its record exists) that the PR room the scene runs in has
        no entity for in any of its layers (npc_entity found none)."""
        if not 0x10 <= obj < 0x30 or self.snes_map is None or self.pr_map is None:
            return False
        import snes_maps
        if self.pr_map not in snes_maps.pr_tilemaps():
            return False
        return (self.snes_map, obj - 0x10) in snes_npcs(self.rom)

    def npc_show_bits(self, snes_map):
        """{NPC index: its show bit (event bit)} of an SNES map (the ROM's NPC records)."""
        return {n: det["bit"] for (m, n), det in snes_npcs(self.rom).items() if m == snes_map}

    def room_offset(self, m, pr_map):
        """(dx, dy): SNES map m's tile -> PR room pr_map's tile (snes_maps' room match), or None."""
        import snes_maps
        mt = next((mt for mt in snes_maps.pr_maps(m) if mt.pr == pr_map), None)
        return (mt.dx, mt.dy) if mt else None

    def same_room_ok(self, m):
        """Whether a warp to SNES map m may stay in the event's own PR room (_same_room); a mod's own maps with
        rooms of their own say no."""
        return True

    def plan_tiles(self, m, pr_map, x, y, w, h, tiles):
        """A tile change on SNES map m drawn on PR room pr_map -> snes_rooms.tile_plan's {"tag", "cells", "why"}:
        this ROM's layouts as the map loads (vanilla's are what the PR drew). A mod whose maps load differently or
        whose rooms are its own overrides this (e.g. a mod module's tile_plan)."""
        return vanilla_tile_plan(self.rom, self.prog, m, pr_map, x, y, w, h, tiles)

    def gil_payment_command(self, ins):
        """A mod's command that takes a literal amount (it writes RemoveGil's result, 1 paid or 0, to map-local 0). Without
        one, only an amount the game has a product group for can be paid: RemoveGil takes the group."""
        return None

    def dialog(self, key):
        """SNES dialogue -> (PR message key, [choice keys]); vanilla: the PR's own keys."""
        if self.dialog_hook:
            return self.dialog_hook(key)
        if self._dk is None:
            self._dk = dialog_keys()
        keys = self._dk.get(key, []) if isinstance(key, int) else []
        msg = [k for k in keys if "_c_" not in k]
        cho = [k for k in keys if "_c_" in k]
        return (msg[0] if msg else None), cho

    own_bits = frozenset()   # a mod's bits whose meaning isn't vanilla's: never the learned tie

    def flag(self, bit):
        m = maps()["flags"].get(bit)
        if m and bit not in self.own_bits:
            return m
        return self.alloc.get(bit)

    def entity(self, obj):
        """SNES object -> PR entity: characters 00-0F -> -(id + 1), party slots 31-34 -> -1001..
        -1004, the camera -> None, map NPCs (10 + n) -> the PR entity at the NPC's spot (pr_map)."""
        if obj < 0x10:
            return -(obj + 1)
        if 0x31 <= obj <= 0x34:
            return PARTY_SLOT - (obj - 0x31)
        if obj == 0x30:
            return None
        return self.npc_entity(obj - 0x10)

    layers = None        # the PR entity layer the scene runs with (its NPCs' ids are looked up there first)
    created = None       # {(PR map, SNES map, NPC): entity id} of NPC entities a builder added to the PR room
    party_lookup = None  # a port's own parties: formation -> PR party, None (no party yet) or False (party_for's own)

    def npc_entity(self, n):
        """SNES NPC n of this map -> an entity a builder added for it (`created`), else npc_object's; or None. A thing the
        PR's scripts never name has the id -1 in its room, which in a script is Terra."""
        e = self.created.get((self.pr_map, self.snes_map, n)) if self.created and self.snes_map is not None else None
        if e is not None:
            return e
        found = self.npc_object(n)
        return found[0] if found and found[0] > 0 else None

    def npc_object(self, n):
        """SNES NPC n of this map -> (entity id, x, y, asset id) of the PR entity standing on its
        spot (within 2 tiles: the PR moved a few) in the PR map's entity layers, the scene's layer (`layers`) first,
        then the others its package lists, then entity_default. The PR keeps a room's NPCs per story state (ev_e_*
        layers, chosen by the map script): the same NPC can carry another entity id in each."""
        if self.snes_map is None:
            return None
        det = snes_npcs(self.rom).get((self.snes_map, n))
        if det is None:
            return None
        if self.pr_map is not None:
            room, spot = self.pr_map, self.local(det["x"], det["y"])
        else:                                   # no room given: the one drawn at the NPC's tile
            import snes_maps
            r = snes_maps.to_pr(self.snes_map, det["x"], det["y"])
            if not r:
                return None
            room, spot = r[0], (r[1], r[2])
        best = None
        looks = sprite_assets(self.rom).get(det["sprite"], ())
        for k, (layer, objs) in enumerate(pr_entities(room, self.layers)):
            for name, x, y, eid, asset in objs:
                if not eid or name in NOT_NPCS:
                    continue
                d = abs(x - spot[0]) + abs(y - spot[1])
                # on its spot (the PR moved a few by a tile or two), else the nearest entity in the
                # room that looks like it (the PR asset its SNES sprite became), up to 8 tiles off
                rank = (0, d, k) if d <= 2 else (1, d, k) if asset in looks and d <= 8 else None
                if rank and (best is None or rank < best[0]):
                    best = (rank, (eid, x, y, asset))
        return best[1] if best else None

    def place(self, m, x, y):
        """SNES map, tile -> (PR map id, PR map name, x, y, point or None) or None: the PR room snes_maps draws at that
        tile (room_at; the nearest arrival point is picked by the caller, or the one a paired vanilla scene used for
        this very SNES arrival), else a paired scene's arrival or the PR map most of this SNES map's learned arrivals
        went to (at the SNES tile), else the world maps (0 = Map_10010, 1 = Map_10020: SNES and PR world tiles
        agree)."""
        r = self._place(m, x, y)
        if r is not None and r[1] != self.pr_map:
            here = self._same_room(m, x, y)
            if here is not None:
                self.report[("map", "same SNES map: the event's own room")] += 1
                return here
        return r

    def _place(self, m, x, y):
        ids, names = map_ids()
        learned = maps()["arrivals"].get((m, x, y))
        learned = learned if learned and learned[0] in names else None
        if learned and names[learned[0]].startswith(SCENE_ROOMS):
            return learned[0], names[learned[0]], x, y, learned[1]       # a room the PR made for that very scene
        room = self.room_at(m, x, y, names[learned[0]] if learned else None)
        if room:
            # (a learned arrival is one of the scene's map changes, matched by their order: only one that is the room of
            # this tile, near it, says more than the tile does)
            pr, px, py = room
            point = learned[1] if learned and names[learned[0]] == pr and any(
                q == learned[1] and abs(qx - px) + abs(qy - py) <= ARRIVAL_NEAR for q, qx, qy in pr_points(pr)) else None
            return ids[pr], pr, px, py, point
        if learned:
            return learned[0], names[learned[0]], x, y, learned[1]
        mt = maps()["maps"].get(m)
        if mt in names:
            return mt, names[mt], x, y, None
        if m in WORLD:
            return ids[WORLD[m]], WORLD[m], x, y, None
        return None

    def room_at(self, m, x, y, learned=None):
        """(PR room, x, y) of SNES map m's tile, or None. Where the PR drew one SNES map as several rooms that all have
        the tile (a town's two world versions, the inns of four towns): one of the place the event runs in, else the
        one a paired vanilla scene went to (`learned`), else one of the event's own world, else the best match."""
        import snes_maps as SM
        ids = map_ids()[0]
        spots = [(mt.pr, x + mt.dx, y + mt.dy) for mt in SM.pr_maps(m) if mt.pr in ids]
        near = [r for r in spots if any((r[1] + a, r[2] + b) in SM.pr_walkable(r[0]) for a in (-1, 0, 1) for b in (-1, 0, 1))]
        rooms = near or [r for r in spots if SM.drawn(*r)]
        if not rooms:
            return None
        here, world = (self.pr_map or "")[:PLACE], pr_worlds().get(self.pr_map, set())

        def rank(r):
            theirs = pr_worlds().get(r[0], set())
            return r[0][:PLACE] != here, r[0] != learned, bool(world and theirs and not world & theirs)
        return min(rooms, key=rank)

    # --- assembly --------------------------------------------------------------------------------
    def translate(self, entry, mode="field", preamble=(), returns=()):
        """The script; `preamble`: ops to run first (a test entry: flags set, an entity layer)."""
        self.colors = TI.OWN_COLORS
        main = [lab("Main")] + list(preamble)
        main += self.body(entry, mode, sub=False, returns=returns)
        script = self.assemble(self.name, main + [op("Exit")], self.blocks)
        return script

    def assemble(self, name, main, blocks):
        sc = {"SystemFlag": {"SkipInitialize": 0, "KeepPlayerPuppet": 0, "KeepBadStatusVisual": 0, "RidingVehicle": 0},
              "Segments": [], "ScriptLocal": ["なし"], "ScriptLocalValue": [0], "Mnemonics": [],
              "Animations": [], "Name": name, "Title": {"main": "SNES event (event_translate.py)", "sub": ""}}
        sc["Animations"] = list(self.extra_anims)
        ops = []
        segs = [("Main", main)] + blocks
        every = [o for _, block in segs for o in block]
        undo = {"loop": any(_env_slot(o) == LOOP_SLOT for o in every), "noise": any(_env_slot(o) == 0 for o in every),
                "quiet": any(o["mnemonic"] == "SetVolume" and o["operands"]["rValues"][1] < 1 for o in every),
                "low": any(_low_sounds(o) for o in every)}
        if any(undo.values()):
            segs = [(label, end_sounds(block, **undo)) for label, block in segs]
        segs = moves_together(segs)
        for label, block in segs:
            sc["Segments"].append({"Label": label, "EntryPoint": len(ops), "Count": len(block)})
            ops.extend(block)
        locals_ = self.extra_locals
        random_operands = [iv for o in ops if (iv := o["operands"]["iValues"])[:1] == [RANDOM_LOCAL]]
        if random_operands:
            # Append the roll after any grafted locals and keep the SNES map scratch bits intact.
            for iv in random_operands:
                iv[0] = len(locals_)
            locals_ = [*locals_, ("SNES Random Roll", 0)]
        if locals_:
            names, values = zip(*locals_)
            sc["ScriptLocal"], sc["ScriptLocalValue"] = list(names), list(values)
        names = {}
        for n, o in enumerate(ops):
            if o["mnemonic"] == "Nop" and o["label"]:
                names.setdefault(o["label"], n)
        missing = sorted({v[1:] for o in ops for v in o["operands"]["iValues"] if isinstance(v, str)} - set(names))
        for m in missing:                  # a target no run starts at (shouldn't happen): end there, noted
            self.stubs["flow"] += 1
            self.report[("flow", "stub:missing_target")] += 1
            names[m] = len(ops)
            ops.extend([lab(m), op("SysCall", s=["SNES:missing_target"], comment=m), op("Exit")])
            sc["Segments"].append({"Label": m, "EntryPoint": names[m], "Count": 3})
        for o in ops:
            iv = o["operands"]["iValues"]
            for k, v in enumerate(iv):
                if isinstance(v, str):
                    iv[k] = names[v[1:]]
        sc["Mnemonics"] = ops
        return sc

    def body(self, entry, mode, sub, returns=()):
        """PR ops for the code reachable from `entry` in one context (an event's body, or a called
        block when `sub`): straight-line runs, each jump target labelled L_<address>."""
        prog = self.prog
        if (entry, mode) not in prog.code:
            prog.walk([(entry, "tile", self.snes_map, None)] if mode == "field" else
                      [(entry, "tile", 0, None)])
        if self.stage_from is None:
            self.stage_from = entry, mode
        first_run = (entry, mode, returns)
        runs, todo, emitted = {}, [first_run], set()
        targets = self._targets(entry, mode)
        # the case word and the room's colors where each run starts
        case_at = {first_run: (self.case_kind, self.cmp_state, self.colors)}
        resumable = self.battle_continuations is not None and not sub and mode == "field"
        while todo:
            off, md, stack = run = todo.pop(0)
            if run in emitted:
                continue
            self.case_kind, self.cmp_state, self.colors = case_at[run]
            out = runs[run] = [lab(self.flow_label(off, stack))]
            last = None
            while True:
                state = (off, md, stack)
                label = self.flow_label(off, stack)
                if state in emitted:
                    out.append(op("Jump", i=["@" + label]))
                    break
                ins = prog.code.get((off, md))
                if ins is None:
                    out.append(op("SysCall", s=["SNES:not_code"], comment=E.fmt(off)))
                    out.append(op("Exit"))
                    break
                emitted.add(state)
                if (resumable or (off, md) in targets or off in prog.callers) and out[-1].get("label") != label:
                    out.append(lab(label))
                if resumable and ins.name == "call" and self.call_crosses_battle(ins.args["event"], md):
                    next_off = off + ins.size
                    following = prog.code.get((next_off, md))
                    if following is None or following.name != "return":
                        if next_off in stack:
                            ops, _ = self.left(ins, "recursive call across battle")
                            out.extend(ops + [op("Exit")])
                            break
                        stack += (next_off,)
                    off = ins.args["event"]
                    continue
                if stack and ins.name == "return":
                    off, stack = stack[-1], stack[:-1]
                    continue
                self.skip_to = None
                self.battle_returns = stack
                ops, cont = self.instr(ins, sub, last)
                self.label_flow_ops(ops, stack)
                out.extend(ops)
                if self.skip_to is not None:
                    off = self.skip_to
                    continue
                if "dlg" in ins.args:
                    last = ins
                elif ins.cls != "wait" and ins.name != "dialog_close":
                    last = last if ins.name == "obj" else None
                for kind, t in ins.targets:
                    if kind in ("cond", "choice", "switch", "random"):
                        todo.append((t, md, stack))
                        case_at.setdefault((t, md, stack), (self.case_kind, self.cmp_state, self.colors))
                if not cont or ins.flow in ("end", "choice") or off in prog.dead or off in prog.map_ends:
                    if off in prog.dead or (off in prog.map_ends and ins.flow != "end"):
                        out.append(op("Exit" if not sub else "Return"))
                    break
                off += ins.size
                nm = ins.next_mode
                md = nm if nm in ("field", "vehicle") else md
        # every run ends in Exit/Return/Jump/a battle, so runs can go in the SNES's address order
        # (the entry's first: Main falls into it), which is how the scene reads
        first = runs.pop(first_run)
        return first + [o for k in sorted(runs) for o in runs[k]]

    @staticmethod
    def flow_label(off, stack):
        return f"L_{off:06X}" + "".join(f"_{caller:06X}" for caller in stack)

    @staticmethod
    def label_flow_ops(ops, stack):
        if not stack:
            return
        suffix = "".join(f"_{caller:06X}" for caller in stack)
        local = {o["label"] for o in ops if o.get("label")}
        for o in ops:
            if o.get("label"):
                o["label"] += suffix
            iv = o["operands"]["iValues"]
            for k, v in enumerate(iv):
                if isinstance(v, str) and (v.startswith("@L_") or v[1:] in local):
                    iv[k] = v + suffix

    battle_returns = ()
    battle_rules_ended = frozenset()      # battle bits whose PR rule ends with the story (port_native_bits.rule_until)

    def call_crosses_battle(self, target, mode):
        if target in self.fallbacks or self.game_over_check(target):
            return False
        calls = self.battle_continuations.calls if self.battle_continuations else {}
        key = (target, mode)
        if key not in calls:
            calls[key] = any(
                ins.name in ("battle", "battle_nogameover") for ins in scene(self.prog, target, mode)
            )
        return calls[key]

    def _targets(self, entry, mode):
        return {(t, mode) for ins in scene(self.prog, entry, mode, follow_calls=False) for _, t in ins.targets}

    def child(self, name, snes_map, pr_map):
        """A translator for a continuation script (after a battle, on arrival after a warp): the
        same class and hooks (a mod's text, entity layers), its own blocks."""
        t = type(self)(self.rom, name, snes_map, self.alloc, self.dialog_hook, self.prog, pr_map)
        t.passed_on = {k: v for k, v in vars(self).items()
                       if k not in vars(t)}   # a subclass's hooks set on the instance (texts, layers...)
        vars(t).update(t.passed_on)
        t.joined = self.joined
        return t

    def nth(self):
        """The number of this script's next continuation: a shared one counts each time, so sharing renames nothing."""
        return len(self.after) + self.shared_n + 1

    def continuation(self, letter, entry, snes_map, pr_map, start=None):
        """The name of the script the scene goes on in (_m: on another map, _b: after a battle). It is made once for a
        place, a state and what a script passes on: a scene whose ways meet again after each map change (one test per
        character, each with its own room) would otherwise double at every test."""
        if getattr(self, "continued", None) is None:
            self.continued = {}
        name = f"{self.name}_{letter}{self.nth()}"
        t = self.child(name, snes_map, pr_map)
        t.start_tiles = dict(start or {})
        state = {k: v if isinstance(v, (int, str, tuple, type(None))) else id(v) for k, v in t.passed_on.items()
                 if k not in ("continued", "timer_scripts", "skip_to")}
        key = (letter, entry, snes_map, pr_map, tuple(sorted(t.start_tiles.items())), tuple(sorted(self.joined)),
               repr(sorted(state.items(), key=lambda kv: kv[0])))
        if key in self.continued:
            name, size = self.continued[key]
            self.shared_n += size
            return name
        self.continued[key] = name, 1       # (a way back to here while it is being made)
        script = t.translate(entry)
        self.after.append((name, script, pr_map))
        self.after.extend(t.after)
        self.shared_n += t.shared_n
        self.take_counts(t)
        self.continued[key] = name, 1 + len(t.after) + t.shared_n
        return name

    def timer_script(self, event):
        """A0's expiry event -> the name of its script (a continuation in this script's PR room, translated once per
        event and room; a child translator shares the cache so a repeating timer reuses its script)."""
        if getattr(self, "timer_scripts", None) is None:
            self.timer_scripts = {}
        key = (event, self.pr_map)
        after = self.timer_scripts.get(key)
        if after is None:
            after = self.timer_scripts[key] = "%s_t%d" % (self.name, self.nth())
            t = self.child(after, self.snes_map, self.pr_map)
            script = t.translate(event)
            self.after.append((after, script, self.pr_map))
            self.after.extend(t.after)
            self.shared_n += t.shared_n
            self.take_counts(t)
        return after

    def graft(self, pr_sc, callable_=False):
        """A PR script's code as blocks of this one (labels prefixed G<k>_, jump indices made
        labels again); -> its Main label. `callable_`: its main-level Exits (type 1; a puppet's
        Exit, type 2, ends the puppet) become Return, so Call runs it and comes back. Its local
        variables and animations come along (a script that declares locals of its own can't be
        grafted next to another such)."""
        name = pr_sc["Name"]
        key = (name, callable_)
        if key in self.grafted:
            return self.grafted[key]
        pre = f"G{len(self.grafted)}{'c' if callable_ else ''}_"
        ms = copy.deepcopy(pr_sc["Mnemonics"])
        if callable_:
            for m in ms:
                if m["mnemonic"] == "Exit" and m.get("type", 1) == 1:
                    m["mnemonic"] = "Return"
        # a label vanilla uses twice (12 scripts: sc_map_30531_4's OFF457_OFF458 names a Main branch target and the
        # subroutine its Call reaches) would send every jump to one copy: Call [354] became a Call of the label just
        # before it, endless recursion, and map 408 (the Cave to the Sealed Gate) never loaded (2026-11-28). Every
        # copy after the first gets its own name.
        seen, renamed = {}, {}
        for n, m in enumerate(ms):
            if m["mnemonic"] == "Nop" and m["label"]:
                if m["label"] in seen:
                    m["label"] = renamed[n] = f"{m['label']}__{n}"
                seen.setdefault(m["label"], n)
        seg_label = {sg["EntryPoint"]: renamed[sg["EntryPoint"]] for sg in pr_sc["Segments"] if sg["EntryPoint"] in renamed}
        for n, m in enumerate(ms):                       # every target becomes a labelled Nop
            for k in JUMP_OPERANDS.get(m["mnemonic"], ()):
                t = m["operands"]["iValues"][k]
                if isinstance(t, int) and 0 <= t < len(ms) and not (ms[t]["mnemonic"] == "Nop" and ms[t]["label"]):
                    raise ValueError(f"{name}[{n}] {m['mnemonic']} -> {t}: not a label")
        for m in ms:
            for k in JUMP_OPERANDS.get(m["mnemonic"], ()):
                iv = m["operands"]["iValues"]
                if isinstance(iv[k], int) and (k > 0 or iv[k] > 0 or m["mnemonic"] in ("Jump", "Call")):
                    iv[k] = "@" + pre + ms[iv[k]]["label"]
            if m["mnemonic"] == "JumpIfSpecificLanguage":
                raise ValueError(f"{name}: JumpIfSpecificLanguage (its operands aren't known)")
        for m in ms:
            if m["label"]:
                m["label"] = pre + m["label"]
        segs = pr_sc["Segments"]
        for sg in segs:
            block = ms[sg["EntryPoint"]:sg["EntryPoint"] + sg["Count"]]
            self.blocks.append((pre + seg_label.get(sg["EntryPoint"], sg["Label"]), block))
        locals_ = list(zip(pr_sc.get("ScriptLocal") or [], pr_sc.get("ScriptLocalValue") or []))
        if [x for x in locals_ if x[0] != "なし"]:
            if self.extra_locals and self.extra_locals != locals_:
                raise ValueError(f"{name}: its local variables clash with another grafted script's")
            self.extra_locals = locals_
        self.extra_anims += [a for a in pr_sc.get("Animations") or [] if a not in self.extra_anims]
        self.grafted[key] = pre + seg_label.get(segs[0]["EntryPoint"], segs[0]["Label"])
        return self.grafted[key]

    def sub_label(self, t, mode="field"):
        before, colors = (self.case_kind, self.cmp_state), self.colors
        if t not in self.subs:
            label = f"S_{t:06X}"
            self.subs[t] = label
            outer, self._exits = self._exits, []
            block = self.body(t, mode, sub=True)
            loaded = [case for case in self._exits if case != before]
            self.sub_case[t], self._exits = loaded[-1] if loaded else None, outer
            # the block keeps its entry's L_ label after the S_ one: code that jumps (not calls) to the routine's
            # start, such as a menu looping back to itself, lands there too (it was a missing target, ending the script)
            self.blocks.append((label, [lab(label)] + block + [op("Return")]))
        self.case_kind, self.cmp_state = self.sub_case.get(t) or before
        self.colors = TI.after_routine(self.prog.code, t, colors, mode)
        return f"@{self.subs[t]}"

    # --- one instruction -------------------------------------------------------------------------
    def instr(self, ins, sub, last):
        """-> (ops, continues): ops for one SNES instruction."""
        a, n = ins.args, ins.name
        cls = ins.cls

        def ok(ops, how="ok"):
            self.done[cls] += 1
            self.report[(cls, how)] += 1
            return ops, True

        if ins.mode == "vehicle":
            return self.vehicle(ins, sub)
        if (0xC0 <= ins.op <= 0xCF or n in ("bit_set", "bit_clear")) and in_facing_routine(self.rom, ins.off):
            return ok([], "facing routine body (its calls become direction branches)")
        if n == "random_jump" and self.native_random_jump:
            # BD compares a fair roll against one of its two outcomes.
            target = next(t for kind, t in ins.targets if kind == "random")
            local = "ScriptLocalVariable"
            return ok([op("SetRandomValue", i=[RANDOM_LOCAL, 2], s=[local], comment="SNES BD: 50%"),
                       op("Branch", i=[RANDOM_LOCAL, 1, f"@L_{target:06X}"], s=[local, EQ, "imm"])],
                      "random jump")
        if n == "obj":
            return ok(self.puppet(ins))
        if n in ("obj_show", "obj_hide", "obj_create", "obj_delete"):
            e = self.entity(a["obj"])
            if e is None and self.npc_absent(a["obj"]):
                if n in ("obj_hide", "obj_delete"):
                    # an NPC of this SNES map the PR room has no entity for: the room doesn't show it anyway
                    return ok([], "NPC not in the PR room: nothing to hide")
                # one the scene shows: a builder adds an entity for it (needs_npcs), then translates again
                self.needs_npcs.add((self.pr_map, self.snes_map, a["obj"] - 0x10))
            if e is None:
                return self.left(ins, "no PR entity")
            verb = "Show" if n in ("obj_show", "obj_create") else "Hide"
            return ok(self.puppet_ops([e], [[op(verb, kind=2)]]))
        if n == "obj_wait":
            self.pending_wait = False
            return ok([op("FinishPuppet")])
        if n in ("dialog", "dialog_nowait", "dialog2"):
            return ok(self.message(ins))
        if n == "choice":
            return ok(self.choice(ins, last), "choice")
        if n in ("dialog_close", "dialog_keywait"):
            return ok([op("MsgClose")] if n == "dialog_close" else [])
        if n in ("bit_set", "bit_clear") and a["bit"][0] in SCRATCH:
            idx = a["bit"][0] - SCRATCH.start
            cat = "MapLocalVariable" if idx < 8 else "AreaLocalVariable"
            return ok([op("Calc", i=[idx & 7, 1 if a["bit"][1] else 0], s=[cat, "←", "imm"],
                          comment=f"SNES scratch bit {a['bit'][0]:03X}")], "scratch")
        if n in ("bit_set", "bit_clear") and a["bit"][0] in CHAR_BITS:
            return ok(self.char_bit(*a["bit"]), "character")
        if n in ("bit_set", "bit_clear") and self.decided(a["bit"][0]) is not None:
            return ok([], "a bit that never changes")
        if n in ("bit_set", "bit_clear") and a["bit"][0] in NPC_BITS and self.snes_map is not None \
                and self.untied(a["bit"][0]):
            return self.npc_show_bit(ins)
        if n in ("bit_set", "bit_clear") and a["bit"][0] in FIELD_ENGINE_BITS and a["bit"][0] != GIL_SHORT \
                and a["bit"][0] not in self.story_engine_bits:
            self.done["flag"] += 1
            self.report[("flag", "engine bit, nothing in the PR")] += 1
            return [], True
        if n in ("bit_set", "bit_clear") and a["bit"][0] in ENGINE_BITS and a["bit"][0] not in self.story_engine_bits:
            return self.left(ins, "engine bit")
        if n in ("bit_set", "bit_clear") and a["bit"][0] not in NPC_BITS and self.untied(a["bit"][0]) \
                and self.prog.entries and not self.prog.bit_uses()[a["bit"][0]].get("test"):
            return ok([], "a bit no event tests")
        if n in ("bit_set", "bit_clear"):
            cat, idx = self.flag(a["bit"][0])
            if cat.endswith("Variable"):               # the PR keeps it while the party stays in the room or the area
                return ok([op("Calc", i=[idx, 1 if a["bit"][1] else 0], s=[cat, "←", "imm"],
                              comment=f"SNES bit {a['bit'][0]:03X}")])
            return ok([op("SetFlag" if a["bit"][1] else "ResetFlag", i=[idx], s=[cat],
                          comment=f"SNES bit {a['bit'][0]:03X}")])
        if 0xC0 <= ins.op <= 0xCF:
            return ok(self.cond(ins))
        if n == "call" and a["event"] in facing_routines(self.rom):
            # the facing routine copies the party's facing into the case bits: nothing to run in the PR; the tests and
            # switch after it read the facing (cond, switch)
            self.case_kind = "facing"
            return ok([], "facing -> case bits")
        if n == "call" and a["event"] in count_routines(self.rom):
            self.case_kind = "count"             # how many are in the party: the tests after it ask the PR (case_cond)
            return ok([], "party size -> case bits")
        if n in self.CASE_SCOPE or n == "case_leader":
            # DE-E3 load the case word (who's in the party, recruited, available, the leader): the tests after it
            # become the PR's per-character branches (cond)
            self.case_kind = n
            return ok([], "case load")
        if n in ("word_set", "word_add", "word_sub", "word_cmp") and a["word"] in WORD_VARIABLES:
            # an event word the PR keeps as a ScenarioVariable: Calc; a compare leaves its operands for the result
            # tests (cond) and switch that follow
            idx, v = WORD_VARIABLES[a["word"]], a["value"]
            if n == "word_cmp":
                self.case_kind, self.cmp_state = "cmp", ("ScenarioVariable", idx, v)
                return ok([], "word compare")
            sym = {"word_set": "←", "word_add": "＋", "word_sub": "－"}[n]
            return ok([op("Calc", i=[idx, v], s=["ScenarioVariable", sym, "imm"],
                          comment=f"SNES {n} word {a['word']} {v}")], "word -> ScenarioVariable")
        if n == "switch":
            r = self.switch(ins)
            if r is not None:
                return ok(r, "switch on " + self.case_kind)
        if n == "call" and a["event"] in self.fallbacks:
            # a mod's event that ends in vanilla's routine: the PR's own script for it, grafted in
            # (its Exit ends the event, so this is a jump; the SNES's return after the call is moot)
            nxt = self.prog.code.get((ins.off + ins.size, "field"))
            if sub or nxt is None or nxt.flow != "end":
                # mid-script: a callable copy (its Exits Return) so the SNES code after the call goes on
                label = self.graft(self.fallbacks[a["event"]], callable_=True)
                return ok([op("Call", i=[f"@{label}"], comment=f"SNES call {E.fmt(a['event'])}: the PR's own script")],
                          "fallback call")
            label = self.graft(self.fallbacks[a["event"]])
            return ok([op("Jump", i=[f"@{label}"], comment=f"SNES call {E.fmt(a['event'])}: the PR's own script")],
                      "fallback")
        if n == "call" and self.game_over_check(a["event"]):
            # after a battle: "lost -> the game-over scene" (US CA/5EA9, a mod CA/5E9F); the PR's
            # Encount ends in its own game over, and its after-battle script only runs on a win
            return ok([], "game over check")
        if n == "call" and self.game_over_scene(a["event"]):
            # a scene the player failed (a timer ran out, the opera): the PR's own game over, as its scenes go there
            stops = [o for t in self.game_over_scene(a["event"]) if t.name == "timer_reset" for o in self.instr(t, sub, last)[0]]
            return ok(stops + [op("ChangeMap", i=[map_ids()[0][GAME_OVER[0]], GAME_OVER[1]], s=[GAME_OVER[2]],
                                  comment=f"SNES call {E.fmt(a['event'])}: game over"), op("Exit")], "game over")[0], False
        if n == "call":
            return ok([op("Call", i=[self.sub_label(a["event"])], comment=f"SNES call {E.fmt(a['event'])}")])
        if n == "call_times":
            t = self.sub_label(a["event"])
            return ok([op("Call", i=[t]) for _ in range(a["count"])])
        if n in ("return", "end"):
            if sub and self._exits is not None:
                self._exits.append((self.case_kind, self.cmp_state))
            return ok([op("Return" if sub else "Exit")])
        if n == "repeat":
            return self.repeat(ins, sub)
        if n == "repeat_end":
            return ok([], "repeat end")
        if cls == "wait":
            return ok([op("Wait", r=[round(self.wait_length(ins) * FRAME, 3)])])
        if n in ("fade_in", "fade_out", "fade_in_speed", "fade_out_speed"):
            speed = a.get("speed", 4)
            secs = round(min(2.0, max(0.2, 256 / max(speed, 1) / 60)), 2) if "speed" in a else 0.7
            return ok([op("FadeIn" if "in" in n else "FadeOut", i=[0, 0, 0, 255], r=[secs])])
        if n == "fade_wait":
            return ok([])
        if n == "mosaic":
            # 62 v: the picture breaks up and comes back in 480 / (v + 1) frames (C0/0E37). The PR's scenes answer it
            # with the blur of screen effect 3; its second form starts blurred, clears and ends by itself
            return ok([op("ScreenEffect", i=[3, 1], r=[round(480 / (a["v"] + 1) * FRAME, 2)])], "mosaic -> ScreenEffect")
        if n == "shake":
            return ok([op("Shake", i=[1 if a["mode"] & 0x03 else 0, 1])])
        if n == "flash":
            # 55 v: red, green, blue (bits 5-7) at full strength, gone again in 31 frames (C0/A795)
            r, g, b = (255 * on for on in TI.flags(a["color"]))
            if not r | g | b:
                return ok([], "flash of no color")
            return ok([op("Flash", i=[r, g, b, 255 if r & g & b else 200], r=[0.2])])
        if n in ("song", "song_volume", "song_fade_in") or n in self.song_commands:
            song = a["song"] & 0x7F if n == "song" else a["song"]    # F0: bit 7 picks a play mode
            if n == "song" and song == 0:
                return ok([op("StopBGM", r=[0.0], comment="SNES F0: explicit silence")])
            b = self.song_bgm(song, n)
            if b is None and song in maps()["song_env"]:
                return ok(self.song_noise(song), "song -> environment sound")
            if b is None:
                return self.left(ins, "song not tied")
            return ok([op("PlayBGM", i=[b, 1], comment=f"SNES song {song}")])
        if n == "song_wait":                   # FA: wait for a jingle to end (PR scripts don't)
            return ok([], "song wait")
        if n == "song_resume":                 # F3: back to the song a jingle interrupted
            return ok([op("ReplayBgm")])
        if n == "song_fade_out":
            return ok([op("StopBGM", r=[0.7])])
        if n == "sound_wait":
            # FB advances the event pointer and returns to the field loop (C0/9AA5).
            return ok([op("Wait", r=[1 / 60], comment="SNES FB: yield one field frame")])
        if n == "song_ctrl":
            return self.sound_command(ins)
        if n in ("sound", "sound_pan"):
            if a["sound"] == 0xFF:             # no sound: cuts the one that plays (the auction house's murmur)
                return ok([op("StopSE", i=[0]), loop_stop("SNES sound FF: silence")], "sound off")
            loop = maps()["se_loops"].get(a["sound"])
            if loop is not None:
                return ok([op("PlayEnvSe", i=[loop, 1, LOOP_SLOT], comment=f"SNES sound {a['sound']:02X}, loops")], "sound loop")
            if a["sound"] in maps()["se_silent"]:
                return ok([], "silent sound")
            se = maps()["se"].get(a["sound"])
            if se is None:
                return self.left(ins, "sound not tied")
            pan = a.get("pan", self.effects_pan)      # F5's own, else where F6 83 put the effects
            return ok([op("PlaySE", i=[se, 1], comment=f"SNES sound {a['sound']:02X}",
                          **({"r": [0, 0, round((pan - 0x80) / 128, 2)]} if pan != 0x80 else {}))])
        if n in ("battle", "battle_nogameover"):
            return self.battle(ins, sub)
        if n in ("item_add", "item_remove"):
            import idmap
            try:
                cid = idmap.item_content(a["item"])
            except KeyError:                       # a mod's new item: its row is the porter's to make
                cid = 0
            if not cid:
                return self.left(ins, "no PR item")
            return ok([op("GetItem" if n == "item_add" else "RemoveItem", i=[cid, 1])])
        if n == "esper_add":
            import idmap
            if a["esper"] >= 0x36 and idmap.esper_content(a["esper"] - 0x36):
                return ok([op("GetItem", i=[idmap.esper_content(a["esper"] - 0x36), 1])])
            return self.left(ins, "esper")
        if n == "gil_add" and self.gil_award_syscall is not None:
            if a["gil"] == 0:
                return ok([])
            command = self.gil_award_syscall
            return ok([op("SysCall", s=[f"{command} {a['gil']}"], comment="SNES 84")], f"gil -> {command}")
        if n == "gil_remove":
            command = self.gil_payment_command(ins)
            if command is not None:
                return ok([op("SysCall", s=[f"{command} {a['gil']}"], comment="SNES 85")], f"gil -> {command}")
            group, new = P.gil_group(dict(P.Table("product").rows), dict(P.Table("product_group").rows), a["gil"])
            if new is not None:                    # (a group that isn't there: the game throws, and the scene never ends)
                return self.left(ins, "gil")
            return ok([op("RemoveGil", i=[group])], "gil -> a product group")
        if n == "party_char" and self.party_command:
            return self.party_change(ins)
        if n in TI.PEOPLE:
            return ok([], "the people's colors: PR actors keep their own")
        if n == "bg_palette":
            ops = self.tint([ins], 0)              # (the colors it put another palette over may be back)
            return self.left(ins, NO_PR_FORM[n])[0] + ops, True
        if n in TI.COMMANDS:
            # 56 and 57 go on by themselves while the event does (a time below 0: ColorFade doesn't wait)
            seconds = -TI.light_seconds(a["v"]) if n in ("color_add", "color_sub") else 0
            ops = self.tint([ins], seconds)
            return ok(ops, "the room's colors -> an overlay" if ops else "a few of the room's colors: not shown")
        if n == "name_menu" and a["char"] < len(PR_NAMES):
            return ok([op("SysCall", s=[NAMING + PR_NAMES[a["char"]]])])
        if n == "party_set" and self.party_command:
            # 3C c1-c4 picks whom the party's four slots show (C0/A0D8 fills $07FB only): nobody enters or leaves (that is
            # 3F's work), the first is who walks -> `party_command`_order
            chars = [a[k] for k in ("c1", "c2", "c3", "c4") if a[k] != 0xFF]
            ids = [self.party_id(c, ins.off) for c in chars]
            if ids and None not in ids:
                return ok([op("SysCall", s=[f"{self.party_command}_order " + " ".join(map(str, ids))],
                              comment="SNES 3C %s" % " ".join("%02X" % a[k] for k in ("c1", "c2", "c3", "c4")))], "party order")
        if n == "party_menu" and 1 <= a["parties"] & 0x7F <= 3:
            # bit 7 of the count is a mode bit (vanilla's own 99 81/82/83: the WoR party change CA/CB95, the final
            # dungeon's split): the PR's party menu for that many parties either way
            # (the bare `party_command` after it: the party chosen there is what the scene goes on with)
            return ok([op("SysCall", s=[PARTY_MENU.format("１２３"[(a["parties"] & 0x7F) - 1])],
                          comment="SNES 99 %02X" % a["parties"] if a["parties"] > 0x80 else "")]
                      + ([op("SysCall", s=[self.party_command])] if self.party_command else []))
        if n == "timer_start" and self.timer_command:
            # A0: field timer n (0-3) running `frames`, then its event -> `timer_command`_start <n> <frames> <flags>
            # <script>: the event as a script of this room; flags = zz & F0 (bits 4-6 show a countdown)
            zz = a["timer_flags"] << 2
            after = self.timer_script(a["event"])
            return ok([op("SysCall", s=["%s_start %d %d 0x%02X %s" % (self.timer_command, (zz >> 2) & 3, a["frames"],
                                                                      zz & 0xF0, after)],
                          comment="SNES A0 -> %s" % E.fmt(a["event"]))], "timer start")
        if n == "timer_reset" and self.timer_command:
            return ok([op("SysCall", s=["%s_reset %d" % (self.timer_command, a["timer"])])], "timer reset")
        if n == "shop":
            ops = self.shop_ops(a["shop"])
            if ops is None:
                return self.left(ins, f"shop {a['shop']}")
            return ok(ops)
        if n == "main_menu":                                    # a mod's own command (event_layout.grow_commands)
            return ok([op("SysCall", s=["KIT:menu"])])           # FieldMenuStop.cs
        if n in ("hp_restore", "mp_restore", "status_remove", "status_add", "status_toggle"):
            return self.condition(ins)
        if n in ("tiles_set", "tiles_set_later", "tiles_refresh") and self.pr_map:
            r = self.tiles(ins)
            if r is not None:
                return r
        if n == "party_active" and 1 <= a["party"] <= 3:
            # 46 n: party n takes over (multi-party scenes) -> the PR's ChangePartySlot [n, 1, 0] (its form where
            # paired vanilla scenes keep the switch)
            self.done["party"] += 1
            self.report[("party", "party switch")] += 1
            return [op("ChangePartySlot", i=[a["party"], 1, 0, 0], comment="SNES 46 %02X" % a["party"])], True
        if n == "char_unequip":
            # a run of 8D covering all 14 characters (New Game+, a mod's reset) -> the PR's "everyone's equipment off"
            # once, at the run's start; one character -> `unequip_command` (the PR has no per-character unequip)
            run = unequip_run(self.prog, ins.off, ins.mode)
            if run is not None:
                self.done["party"] += 1
                if ins.off != run:
                    return [], True
                self.report[("party", "unequip all -> " + UNEQUIP_ALL)] += 1
                return [op("SysCall", s=[UNEQUIP_ALL], comment="SNES 8D x14: every character unequipped")], True
            if a["char"] < 14 and self.unequip_command:
                # one character: PrKit's KIT:unequip (plugin/PrKit/Ff6/FieldEquip.cs), the PR character id
                return ok([op("SysCall", s=[f"{self.unequip_command} {a['char'] + 1}"],
                              comment=f"SNES 8D: character {a['char']} unequipped")], "unequip one character")
        if n == "char_props" and a["char"] < 0x10 and (a["props"] < 14 or a["props"] in GUEST_IDS):
            self.guests[a["char"]] = a["props"]      # who the character's slot is from here on (party_id)
        if n in ("char_props", "char_name") and a["char"] < 14 and a["char"] == a.get("props", a.get("name")):
            # 40 c c / 7F c c: character c gets its own properties / name back, which the PR's join (and its naming)
            # gives a character: nothing to do
            return ok([], "own properties: the PR's join")
        if n in ("char_props", "char_name") and a["char"] < 0x10 and a.get("props", a.get("name")) in \
                {p for _, p in self.props_given(a["char"], ins.off - 0x40, ins.off + 0x40)} & set(GUEST_IDS):
            # 40 c p / 7F c p: the slot is a guest from here on (Banon, a ghost, a moogle...); the PR's guests are
            # characters of their own, with their own properties and names (GUEST_IDS, party_id)
            return ok([], "a guest: the PR's own character")
        if n == "char_level_avg" and a["char"] < 14 and self.level_command:
            return ok([op("SysCall", s=[f"{self.level_command} {a['char'] + 1}"], comment="SNES 77 %02X" % a["char"])], "level")
        if n == "if_battle_bit_clear" and a.get("bit") == 0x40:
            prev = self.prog.code.get((ins.off - 3, ins.mode))
            if prev is not None and prev.name == "battle":
                # right after a battle the PR's Encount ends a lost one in its own game over: "not lost" holds
                self.done["flow"] += 1
                self.report[("flow", "lost-battle test after a battle")] += 1
                tgt = next(x for k, x in ins.targets if k == "cond")
                return [op("Jump", i=["@L_%06X" % tgt], comment="SNES B7 40: won (a loss is Encount's game over)")], True
        if n in ("battle_bit_set", "battle_bit_clear"):
            # B8 / B9 on $1DC9+: the SNES's battle switches, no story bits. The PR has none: a rule they turn on is in
            # its formation's battle script (snes_native_bits.json's battle_bits, port_native_bits)
            rules = native_battle_rules() - self.battle_rules_ended
            if n == "battle_bit_clear" and a["bit"] not in battle_bits_tested(self.prog) | rules:
                return ok([], "battle switch off: the PR keeps none")
            return self.left(ins, "a battle switch: the PR has the rule in its battle scripts")
        if n in ("map", "map_fade"):
            return self.warp(ins, sub)
        if n in ("screen_hold", "screen_free", "player_control", "objs_refresh", "party_formation", "obj_pass_on",
                 "obj_pass_off", "party_leader", "tiles_refresh", "colors_reset", "nop",
                 "obj_touch_on", "obj_touch_off"):
            return ok([], "no-op")
        return self.left(ins, NO_PR_FORM.get(n, ""))

    def patient(self, ins):
        """Whom a status, HP or MP command is for, as the PR's instructions count them: 0 the whole party, a character's
        id, () nobody new, None when the PR has no such character. SNES scripts take the party member by member
        (31-34, one command each): the first stands for all."""
        c = ins.args["char"]
        if c == 0x31:
            return 0
        if 0x32 <= c <= 0x34:
            prev = self.prog.code.get((ins.off - ins.size * (c - 0x31), ins.mode))
            return () if prev is not None and prev.op == ins.op and prev.args["char"] == 0x31 else None
        return self.party_id(c, ins.off) if c < 0x10 else None

    def condition(self, ins):
        """88-8A: a character's statuses (two bytes: status 1, status 4), 8B/8C: their HP or MP."""
        a, n, who = ins.args, ins.name, self.patient(ins)
        raw = f"SNES {ins.op:02X} {ins.raw[1:].hex(' ').upper()}"

        def ok(ops, how):
            self.done[ins.cls] += 1
            self.report[(ins.cls, how)] += 1
            return ops, True
        if who is None:
            return self.left(ins, "a party member by place: PR scripts name the character or the whole party")
        if who == ():
            return ok([], "with the party's first")

        def owned(ops):
            """The PR's instructions fail (and end the scene) on a character who hasn't joined; the SNES's do nothing seen."""
            if not who or not ops:
                return ops
            skip = f"cu_{ins.off:06X}"
            return [op("BranchByCharacter", i=[who, 1, 1, "@" + skip], comment="not joined yet")] + ops + [lab(skip)]
        if n in ("hp_restore", "mp_restore"):
            # 7F: all of it; else a power of two (C0/AED8), given, or taken with bit 7 (never the last one)
            amount = a["amount"]
            if amount & 0x80 and (who or n == "mp_restore"):
                return self.left(ins, "taken from one character: PR scripts take HP from the whole party alone")
            if amount & 0x80:
                return ok([op("SubtractionHP", r=[1 << (amount & 0x7F)], comment=raw)], "HP taken")
            return ok(owned([op("RecoveryHP" if n == "hp_restore" else "RecoveryMP", comment=raw,
                                i=[9999 if amount == 0x7F else 1 << amount, 1, 1, int(n == "mp_restore"), who])]), "ok")
        bits = a["status"] >> 8
        if n == "status_remove":
            if not bits & 0xF7:                    # (scripts spare Magitek, which nobody has outside its scenes)
                return ok(owned([op("RemoveCondition", i=[0, who], comment=raw)]), "status cure")
            bits ^= 0xFF
        name = "RemoveCondition" if n == "status_remove" else "AddCondition"
        ops = [op(name, i=[PR_CONDITIONS[k], who], comment=raw) for k in range(8) if bits >> k & 1]
        return ok(owned(ops), "status" if ops else "a status of battles alone")

    def props_given(self, c, first, end):
        """[(address, properties)] of the 40s that give SNES character c properties in the code from `first` to `end`."""
        return [(o, i.args["props"]) for o in range(first, end) if (i := self.prog.code.get((o, "field"))) is not None
                and i.name == "char_props" and i.args["char"] == c]

    def party_id(self, c, off):
        """The PR's character status id for SNES character c in a party command at `off`: the fourteen SNES + 1; a guest
        slot (0E, 0F), or one of the fourteen's played by somebody else (the ghosts and the moogles take them over), by the
        properties this script gave it, else the last ones given in the code before the command, else the opening's
        soldiers (PARTY_IDS). None: a guest the PR has no character for."""
        props = self.guests.get(c)
        if props is None:
            props = next((p for _, p in reversed(self.props_given(c, off - 0x100, off))), None)
        if props is None:
            return PARTY_IDS.get(c)
        return props + 1 if props < 14 else GUEST_IDS.get(props)

    def party_change(self, ins):
        """3F c n: character c goes to party n (1-3), or out of every party (0) -> `party_command` <PR id>:<party>, one
        command for a run of them (the party changes once, and never stands empty in between)."""
        start, run = party_run(self.prog, ins.off, ins.mode)
        moves = []
        for i in run:
            c, party = i.args["char"], i.args["party"] & 7
            party = party if party <= 3 else 0       # 4-7: no party of the PR's (nor one the party menu shows)
            if c >= 0x10:
                continue                             # an NPC object: its party number shows nowhere, no character moves
            who = self.party_id(c, i.off)
            if who is None and not party:
                continue                             # a guest the PR has no character for never joined
            if who is None:
                return self.left(ins, "a guest the PR has no character for") if ins.off == i.off else ([], True)
            moves.append(f"{who}:{party}")
        self.done[ins.cls] += 1
        if ins.off != start:
            return [], True
        self.report[("party", "3F -> " + self.party_command)] += 1
        if not moves:
            return [], True
        return [op("SysCall", s=[f"{self.party_command} " + " ".join(moves)],
                   comment="SNES 3F " + ", ".join("%02X:%d" % (i.args["char"], i.args["party"]) for i in run))], True

    def switch(self, ins):
        """BE (jump to the first case whose case bit is set) after a compare, a facing copy or a party load -> the
        PR's branches, or None (another case word: a stub)."""
        cases = ins.args["cases"]
        if self.case_kind == "cmp" and self.cmp_state:
            return [self.compared(k, True, f"@L_{tgt:06X}", f"SNES BE case {k}") for k, tgt in cases if k < 3]
        if self.case_kind == "facing":
            cont, first = f"sw_{ins.off:06X}", {}
            for k, tgt in cases:
                if k < 4:
                    first.setdefault(k, tgt)
            return [op("BranchByPlayerDirection", i=[f"@L_{first[d]:06X}" if d in first else "@" + cont
                                                     for d in range(4)]), lab(cont)]
        if self.case_kind in self.CASE_SCOPE:
            scope = self.CASE_SCOPE[self.case_kind]
            return [op("BranchByCharacter", i=[k + 1, 0, scope, f"@L_{tgt:06X}"], comment=f"SNES BE case {k}")
                    for k, tgt in cases if k < 14]
        if self.case_kind == "count":
            return [op("BranchByNumOfMember", i=[0, k + 1, f"@L_{tgt:06X}"], s=[EQ], comment=f"SNES BE case {k}")
                    for k, tgt in cases if k < 4]
        return None

    def compared(self, k, want, to, comment):
        """A Branch to `to` when result k of the last compare (0 equal, 1 greater, 2 less) is `want`."""
        cat, idx, val = self.cmp_state
        if val is None:
            return op("Branch", i=[idx[k], int(want), to], s=[cat, EQ, "imm"], comment=comment)
        return op("Branch", i=[idx, val, to], s=[cat, COMPARE_BITS[0x1A0 + k][0 if want else 1], "imm"], comment=comment)

    def case_cond(self, ins, any_of):
        """A condition on the case word or the party's facing (see case_kind) -> ops, or None (not one)."""
        bits, target = ins.args["bits"], f"@L_{ins.args['event']:06X}"

        def split(terms, branch, per):
            # terms -> branches: any of them jumps; all of them: a failing one skips the jump. `per`(b, w, to,
            # negate) is one term's branch; the other bits are tested after them as usual
            rest = [(b, w) for b, w in bits if (b, w) not in terms]
            if any_of:
                out = [x for b, w in terms for x in per(b, w, target, False)]
                return out + (self.cond(_with_bits(ins, rest)) if rest else [])
            skip = f"skip_{ins.off:06X}"
            out = [x for b, w in terms for x in per(b, w, "@" + skip, True)]
            out += self.cond(_with_bits(ins, rest)) if rest else [op("Jump", i=[target])]
            return out + [lab(skip)]

        roster = [(b, w) for b, w in bits if b in CHAR_BITS and b not in self.own_bits
                  and (b & 0xF) < 14]
        if roster:
            # a story-bit test of "character c recruited / available": the PR keeps no flag for it (char_bit turns the
            # writes into joins and leaves), its roster answers: BranchByCharacter's scope 1 reads the characters who
            # may be put in a party. As a flag of its own nothing would ever set it.
            self.report[("flow", "roster check")] += 1

            def per(b, w, to, negate):
                return [op("BranchByCharacter", i=[(b & 0xF) + 1, 0 if w != negate else 1, 1, to],
                           comment=f"SNES bit {b:03X}")]
            return split(roster, None, per)

        if self.case_kind == "case_leader":
            lead = [(b, w) for b, w in bits if b in CASE_BITS]
            if lead:
                # after E2: "the leader is c" -> BranchByLeader [c + 1, target]
                self.report[("flow", "leader check")] += 1

                def per(b, w, to, negate):
                    if w != negate:
                        return [op("BranchByLeader", i=[b - 0x1A0 + 1, to])]
                    other = f"lead_{ins.off:06X}_{b:03X}"
                    return [op("BranchByLeader", i=[b - 0x1A0 + 1, "@" + other]), op("Jump", i=[to]), lab(other)]
                return split(lead, None, per)

        def facing_of(b):
            if b in FACING_BITS:
                return b - 0x1B0
            if self.case_kind == "facing" and 0x1A0 <= b <= 0x1A3:
                return b - 0x1A0
            return None
        facing = [(facing_of(b), w) for b, w in bits if facing_of(b) is not None]
        if facing:
            # the party's facing (up / right / down / left) -> BranchByPlayerDirection per direction
            rest = [(b, w) for b, w in bits if facing_of(b) is None]
            self.report[("flow", "facing test")] += 1
            if any_of:
                dirs = {d for d in range(4) if any((d == k) == w for k, w in facing)}
                cont = f"dir_{ins.off:06X}"
                out = [op("BranchByPlayerDirection", i=[target if d in dirs else "@" + cont for d in range(4)]),
                       lab(cont)]
                return out + (self.cond(_with_bits(ins, rest)) if rest else [])
            dirs = {d for d in range(4) if all((d == k) == w for k, w in facing)}
            ok_, skip = f"dirok_{ins.off:06X}", f"skip_{ins.off:06X}"
            out = [op("BranchByPlayerDirection", i=["@" + (ok_ if d in dirs else skip) for d in range(4)]), lab(ok_)]
            out += self.cond(_with_bits(ins, rest)) if rest else [op("Jump", i=[target])]
            return out + [lab(skip)]
        if self.case_kind == "cmp" and self.cmp_state:
            terms = [(b, w) for b, w in bits if b in COMPARE_BITS]
            if terms:
                # a compare's result (1A0 equal, 1A1 greater, 1A2 less) -> a Branch on the compared variable
                self.report[("flow", "compare result")] += 1

                def per(b, w, to, negate):
                    return [self.compared(b - 0x1A0, w != negate, to, f"SNES compare bit {b:03X}")]
                return split(terms, None, per)
        if self.case_kind == "count":
            size = [(b, w) for b, w in bits if b in COUNT_BITS]
            if size:
                # "the party has n members" -> BranchByNumOfMember [0, n, target]
                self.report[("flow", "party size")] += 1

                def per(b, w, to, negate):
                    return [op("BranchByNumOfMember", i=[0, b - 0x1A0 + 1, to], s=[EQ if w != negate else "≠"],
                               comment=f"SNES case bit {b:03X}: party size")]
                return split(size, None, per)
        if self.case_kind in self.CASE_SCOPE:
            case = [(b, w) for b, w in bits if b in CASE_BITS]
            if case:
                # "character c is here" -> BranchByCharacter [c + 1, 0 = here / 1 = not, scope, target]
                scope = self.CASE_SCOPE[self.case_kind]
                self.report[("flow", "party check")] += 1

                def per(b, w, to, negate):
                    return [op("BranchByCharacter", i=[b - 0x1A0 + 1, 0 if w != negate else 1, scope, to],
                               comment=f"SNES {self.case_kind} bit {b:03X}")]
                return split(case, None, per)
        return None

    def left(self, ins, why=""):
        """An SNES command the translator doesn't do yet: a SysCall stub, counted."""
        self.stubs[ins.cls] += 1
        self.report[(ins.cls, "stub:" + ins.name)] += 1
        self.stub_at[ins.off] = (ins.cls, ins.name)
        return [stub(ins, why)], True

    def npc_show_bit(self, ins):
        """An untied NPC show bit set / cleared: what the scene means is "this NPC appears / goes": Show / Hide its PR
        entity in this room (the PR keeps NPC visibility in entity layers); no NPC of this room shows by it (a
        scene's placeholder bit, 3FE): nothing to do in the PR."""
        bit, on = ins.args["bit"]
        ents = [e for n, b in sorted(self.npc_show_bits(self.snes_map).items()) if b == bit
                for e in [self.npc_entity(n)] if e is not None]
        if ents:
            self.done["object"] += 1
            self.report[("object", "NPC show bit -> %s" % ("Show" if on else "Hide"))] += 1
            return self.puppet_ops(ents, [[op("Show" if on else "Hide", kind=2)] for _ in ents]), True
        self.done["flag"] += 1
        self.report[("flag", "NPC show bit, no NPC here")] += 1
        return [], True

    def tiles(self, ins):
        """73/74 (tile change), 75 (redraw) in a known PR room -> (ops, True), or None (left to the caller). The PR
        changes map tiles only through regions its maps carry (TileAnimRegion objects, played by CueAnim: the Big
        Bridge's staircase): a change over such a region cues it; 75 needs nothing; a change the PR map already
        shows needs nothing; any other -> `tiles_command` (cells copied from cells of the same PR map that show the
        new look, on passability changes the cell's PR collision too: plan_tiles), when the mod has that runtime."""
        if ins.name == "tiles_refresh":
            self.done["map"] += 1
            self.report[("map", "tiles redraw")] += 1
            return [], True
        a = ins.args
        m, pr = self.snes_map, self.pr_map      # after a map load: a child translator on that map
        off = self.room_offset(m, pr) if m is not None else None
        px, py = (a["x"] + off[0], (a["y"] & 0x3F) + off[1]) if off else (a["x"], a["y"] & 0x3F)
        ents = tile_regions(pr, (px, py, max(1, a["w"]), max(1, a["h"])))
        if ents:
            self.done["map"] += 1
            self.report[("map", "tiles -> CueAnim")] += 1
            return self.puppet_ops(ents, [[op("CueAnim", kind=2)] for _ in ents]), True
        if m is None:
            return None
        p = self.plan_tiles(m, pr, a["x"], a["y"], a["w"], a["h"], bytes(ins.raw[5:]))
        if p["tag"] == "none":
            self.done["map"] += 1
            self.report[("map", "tiles: the PR map shows it")] += 1
            return [], True
        if p["cells"] and self.tiles_command:
            self.done["map"] += 1
            self.report[("map", "tiles -> %s %s" % (self.tiles_command, p["tag"]))] += 1
            return [op("SysCall", s=[tiles_call(self.tiles_command, p["cells"])],
                       comment="SNES %02X %s on map %d" % (ins.op, p["tag"], m))], True
        return self.left(ins, NO_TILES[p["tag"]]) if p["tag"] in NO_TILES else None

    def _same_room(self, m, x, y):
        """A warp to the event's own SNES map, to a tile inside the PR room the event runs in: that room. One SNES
        map is several PR rooms when the PR drew it for several towns (SNES map 206, the shared inn interior: the
        inns of Map_20431_5, 20151_5, 20331_2, 20191_2): an inn routine that walks the party to the bed and warps to
        map 206 itself resolved to one town's inn for all four. A tile outside the room (another part of a split
        SNES map) is left to the usual placing."""
        if self.pr_map is None or m != self.snes_map or not self.same_room_ok(m):
            return None
        import snes_maps as SM
        if self.pr_map not in map_ids()[0] or self.pr_map not in SM.pr_tilemaps():
            return None
        off = self.room_offset(m, self.pr_map)
        if off is None:
            return None
        # walkable at or next to the spot (snes_maps.to_pr's test): a split SNES map's rooms each draw the whole
        # layout but are walkable only in their own part (SNES map 7's warps went to Map_20171_2's far point by
        # tile bounds alone)
        px, py = x + off[0], y + off[1]
        wk = SM.pr_walkable(self.pr_map)
        if not any((px + a, py + b) in wk for a in (-1, 0, 1) for b in (-1, 0, 1)):
            return None
        return map_ids()[0][self.pr_map], self.pr_map, px, py, None

    # --- pieces ----------------------------------------------------------------------------------
    def char_bit(self, bit, value):
        """2E0 + c set: c recruited -> the PR's join; 2F0 + c set: c available again (a join unless
        recruited in the same scene); either cleared: c leaves."""
        c = bit & 0xF
        if c >= len(PR_NAMES):
            return []
        if value:
            if c in self.joined:
                return []
            self.joined.add(c)
            return [op("SysCall", s=[JOIN + PR_NAMES[c]], comment=f"SNES bit {bit:03X}")]
        return [op("SysCall", s=[LEAVE + PR_NAMES[c]], comment=f"SNES bit {bit:03X} cleared")]

    def puppet_ops(self, entities, bodies, wait=True):
        """A puppet block (SetPuppet per entity, ExecPuppet, Return) as a segment; -> the Call (without `wait`, marked for
        moves_together)."""
        self.puppet_n += 1
        name = f"Puppet_{self.puppet_n:04d}"
        block = [lab(name, kind=2)]
        block += [op("SetPuppet", i=[k, e, f"@{name}_{k}"], kind=2) for k, e in enumerate(entities)]
        block += [op("ExecPuppet", kind=2), op("Return", kind=2)]
        for k, b in enumerate(bodies):
            block += [lab(f"{name}_{k}", kind=2)] + b + [op("Exit", kind=2)]
        self.blocks.append((name, block))
        return [op("Call", i=[f"@{name}"] + ([] if wait else [1]))]

    def stage(self, ins, obj):
        """How SNES object `obj` stands when the command finds it (snes_stage.Stage; tiles are the PR room's)."""
        if self.stage_from is None:                # one instruction by itself: nothing goes before it
            return ST.HERE
        if self._stages is None:
            start = dict(self.start_tiles)
            if not start and self.pressed_a is False:      # stepped on: the leader stands on the one tile that starts it
                spots = {(m, *det) if kind == "tile" else None for off, kind, m, det in self.prog.entries if off == self.stage_from[0]}
                if len(spots) == 1 and None not in spots and next(iter(spots))[0] == self.snes_map:
                    start[ST.SLOTS[0]] = self.local(*spots.pop()[1:])
            self._stages = ST.stages(self.prog, *self.stage_from, start, self.local)
        st = self._stages.get((ins.off, ins.mode), {}).get(obj, ST.HERE)
        if st.tile and st.tile[0] == "+" and 0x10 <= obj < ST.CAMERA:
            st = st._replace(tile=ST.moved(self.npc_spot(obj - 0x10), *st.tile[1:]))
        return st

    def npc_spot(self, n):
        """The PR tile NPC n of this map stands on until something moves it, or None (it walks about, or isn't there)."""
        det = snes_npcs(self.rom).get((self.snes_map, n))
        if det is None or det["walks"]:
            return None
        if self.created and (self.pr_map, self.snes_map, n) in self.created:
            return self.local(det["x"], det["y"])
        found = self.npc_object(n)
        return found and (found[1], found[2])

    def npc_asset(self, n):
        """The PR asset (mapobject id) that draws NPC n of this map, or None."""
        found = None if self.created and (self.pr_map, self.snes_map, n) in self.created else self.npc_object(n)
        if found:
            return found[3]
        det = snes_npcs(self.rom).get((self.snes_map, n))
        return next(iter(sprite_assets(self.rom).get(det["sprite"], ())), None) if det else None

    def looks(self, obj):
        """{animation: its pictures} of the PR sprite that stands for SNES object `obj` ({}: not known)."""
        if obj in ST.SLOTS:
            return pr_animations("mo_ff6_p004")             # whoever it is: the fourteen have the same pictures
        if obj in ST.CHARS:
            return pr_animations("mo_ff6_p%03d" % (obj + 1))
        return pr_animations(asset_name(self.npc_asset(obj - 0x10)))

    def still(self, obj, pose):
        """The name of the animation that holds SNES pose `pose` (7 bits: the picture, 40 = mirrored) on the PR sprite
        for `obj`: the sprite's own one-picture animation, else one this script defines, as the PR's scripts do for a
        mirrored picture; or None (the PR's sprite has no such picture)."""
        looks = self.looks(obj)
        have = {f for frames in looks.values() for f in frames}
        picture = next((f for f in pose_pictures().get(pose & 0x3F, ()) if f in have), None)
        if picture is None and pose & 0x3F >= OWN_POSES:
            # past the poses every full sheet has, a sprite's own extra picture: the PR's sprite has one, or no telling
            own = sorted(have - {f for f in have if f.startswith(WALK_PICTURES)})
            picture = own[0] if len(own) == 1 else None
        if picture is None:
            return None
        if not pose & 0x40:
            name = next((n for n, frames in looks.items() if frames == [picture]), None)
            if name:
                return name
        return self.animation([(picture, bool(pose & 0x40))])

    def animation(self, pictures, seconds=0, loop=False):
        """The name of a script animation of these [(picture, mirrored)], defined once per script."""
        white = {"r": 1, "g": 1, "b": 1, "a": 1}
        frames = [{"sprite_name": p, "offsetx": 0, "offsety": 0, "alpha": 1, "rgb": dict(white), "flip": flip} for p, flip in pictures]
        new = {"frames": frames, "play_speed": round(seconds, 3), "play_mode": int(loop), "is_reverse": False, "next_anim_name": ""}
        base = "-".join(p + "R" * flip for p, flip in dict.fromkeys(pictures)) + "_loop" * loop
        for name in itertools.chain([base], (f"{base}{n}" for n in itertools.count(2))):
            old = next((x for x in self.extra_anims if x["name"] == name), None)
            if old is None:
                self.extra_anims.append(dict(new, name=name))
            if old is None or {k: v for k, v in old.items() if k != "name"} == new:
                return name

    def pose_loop(self, obj, actions):
        """The looping animation of a queue's endless round of poses, turns and waits (a head shaken, an arm waved), or
        None: it moves the object, or the PR's sprite lacks a picture."""
        times, now = [], None
        for name, args in actions:
            if name == "wait":
                if now is not None and args[0]:
                    times.append((now, args[0]))
            elif name == "pose" or name.startswith("face_"):
                now = args[0] if name == "pose" else ST.STAND[name[5:]]
            elif not name.startswith(("speed", "walk_anim", "layer")):
                return None
        looks = {f for frames in self.looks(obj).values() for f in frames}
        pictures = [(next((f for f in pose_pictures().get(p & 0x3F, ()) if f in looks), None), bool(p & 0x40), n) for p, n in times]
        if len(pictures) < 2 or any(p is None for p, _, _ in pictures):
            return None
        unit = math.gcd(*(n for _, _, n in pictures))
        frames = [(p, flip) for p, flip, n in pictures for _ in range(n // unit)]
        return self.animation(frames, len(frames) * unit * 4 * FRAME, loop=True)

    def puppet(self, ins):
        """An object queue (00-34) -> a puppet of its PR entity. Steps are the PR's Move at the queue's speed; a
        diagonal, a glide or a jump the PR's Lerp to the tile it ends on, when the object's own tile is known
        (snes_stage), else straight steps; a pose the PR sprite's picture of it, held."""
        a = ins.args
        obj, e = a["obj"], self.entity(a["obj"])
        if e is None:
            self.report[("object", "camera" if obj == ST.CAMERA else "queue of an object the PR room lacks")] += 1
            return []
        body, before = [], []
        st, jump = self.stage(ins, obj), None
        leader = ST.known(self.stage(ins, ST.SLOTS[0]).tile)
        actions = a["actions"]

        def note(how):
            self.report[("object", how)] += 1

        def slide_anim():
            """The picture kept while moving with the walking animation off."""
            name = self.still(obj, st.pose) if st.slide is True and isinstance(st.pose, int) else None
            return [name] if name else []

        looks = self.looks(obj)

        def glide(tile, seconds, height=0, anim=None):
            # (a Lerp with an animation the sprite lacks throws, and its track never ends: a spark has only Default)
            shown = [a for a in anim or [] if a in looks or any(a == x["name"] for x in self.extra_anims)]
            body.append(op("Lerp", i=[*tile, 0], r=[round(seconds, 3), height], s=shown, kind=2))

        def hop(kind):
            """A jump on the spot."""
            seconds, height = ST.JUMPS[kind]
            if not ST.known(st.tile):
                note("jump on the spot of an object whose tile isn't known: left out")
                return 0
            name = self.still(obj, st.pose) if isinstance(st.pose, int) else None
            glide(st.tile, seconds, height, [name or "Default"])
            note("jump -> Lerp")
            return seconds
        waited = 0                                            # seconds of the next wait a jump has already taken
        for k, (name, args) in enumerate(actions):
            if jump and name not in ("move", "diag"):
                waited, jump = hop(jump), None
            after = ST.act(st, name, args, self.local, leader)
            tile_time = ST.TILE_TIME[st.speed if isinstance(st.speed, int) else 2]
            speed = MOVE_SPEED[st.speed] if isinstance(st.speed, int) else -1
            if name == "move":
                d, steps = args
                if jump:
                    seconds, height = ST.JUMPS[jump]
                    n = min(steps, max(1, math.ceil(seconds / tile_time - .01)))      # the tiles passed in the air
                    dx, dy = ST.STEP[d]
                    to = ST.known(ST.moved(st.tile, dx * n, dy * n))
                    if to:
                        glide(to, max(seconds, n * tile_time), height, slide_anim() or [WALK_ANIM[d]])
                        steps -= n
                        note("jump -> Lerp")
                    else:
                        note("jump from a tile that isn't known: a step")
                if steps:
                    body.append(op("Move", i=[E.DIRS.index(d), steps, speed], s=slide_anim(), kind=2))
            elif name == "diag":
                dx, dy = E.DIAG_STEPS.get(args[0], (0, 0))
                to = ST.known(after.tile)
                height = ST.JUMPS[jump][1] if jump else 0
                seconds = max(tile_time * max(abs(dx), abs(dy)), ST.JUMPS[jump][0] if jump else 0)
                if to:
                    glide(to, seconds, height, slide_anim() or [WALK_ANIM[ST.DIAG_FACE.get(args[0], "down")]])
                    note("diagonal -> Lerp")
                else:
                    for d, n in E.diag_moves(dx, dy):
                        body.append(op("Move", i=[E.DIRS.index(d), n, speed], s=slide_anim(), kind=2))
                    note("diagonal -> straight steps (its tile isn't known)")
            elif name.startswith("face_"):
                body.append(op("LookAt", i=[E.DIRS.index(name[5:])], kind=2))
            elif name == "pose":
                d = next((d for d, p in ST.STAND.items() if p == args[0] & 0x7F), None)
                anim = None if d else self.still(obj, args[0])
                if d:
                    body.append(op("LookAt", i=[E.DIRS.index(d)], kind=2))
                elif anim:
                    body.append(op("CueAnim", s=[anim], kind=2))
                note("pose" if d or anim else "pose the PR's sprite has no picture of")
            elif name == "wait":
                seconds = args[0] * 4 * FRAME - waited
                if seconds > 0:
                    body.append(op("Wait", r=[round(seconds, 3)], kind=2))
            elif name == "show":
                body.append(op("Show", kind=2))
            elif name == "hide":
                body.append(op("Hide", kind=2))
            elif name == "pos":
                if after.tile:
                    body.append(op("SetPos", i=list(after.tile), kind=2))
            elif name == "to_leader":
                body.append(op("SetPos", i=[0, 0, 0, 1, PARTY_SLOT], kind=2))
            elif name in ST.JUMPS:
                jump = name
            elif name == "back":
                start = ST.loop_start(actions, k)
                anim = self.pose_loop(obj, actions[start:k]) if start is not None else None
                if anim:
                    body.append(op("CueAnim", r=[1], s=[anim], kind=2))
                note("endless poses -> a looping animation" if anim else "endless steps: once round (a puppet has no loop)")
                break
            elif name in ("rand_back", "rand_fwd"):
                note("random turn of a queue: not taken")
            elif name[:-1] in ("bit_set", "bit_clear"):
                bit, on = E.action_bits([(name, args)])[0]
                before += self.queue_bit(ins, bit, on)
            elif name == "event":
                note("event started from a queue: left out")
            waited = 0 if name not in ST.JUMPS else waited
            jump = None if name in ("move", "diag") else jump
            st = after
        if jump:
            hop(jump)
        if not body:
            return before
        wait = a["wait"]
        if not wait:
            self.pending_wait = True
        return before + self.puppet_ops([e], [body], wait=wait)

    def queue_bit(self, ins, bit, on):
        """An event bit an object's queue sets or clears (E1-E6), as the command D0-DB of the same bit."""
        same = copy.copy(ins)
        same.name, same.cls, same.args = "bit_set" if on else "bit_clear", "flag", {"bit": (bit, on)}
        return self.instr(same, False, None)[0]

    def local(self, x, y):
        """An SNES tile on this event's map -> the PR map's tile (the map's offset)."""
        if self.snes_map is None:
            return x, y
        import snes_maps
        r = snes_maps.to_pr(self.snes_map, x, y, pr=self.pr_map)
        return (r[1], r[2]) if r else (x, y)

    def message(self, ins):
        key, choices = self.dialog(E.dialog_key(ins))
        if key is None:
            self.stubs["dialog"] += 1
            self.report[("dialog", "no key")] += 1
            return [stub(ins, "no PR key")]
        keys = key if isinstance(key, list) else [key]       # a mod's dialogue may be several turns
        out = [op("Msg", s=[k], comment=f"SNES dialogue {ins.args['dlg'] & 0x1FFF}") for k in keys]
        if choices:
            out.append(op("Select", s=choices))
        return out

    def choice(self, ins, last):
        """B6: the choice made in the last dialogue (its Select) -> Branch on MessageSelection."""
        out = []
        ts = [t for _, t in ins.targets]
        for k, t in enumerate(ts[:-1]):
            out.append(op("Branch", i=[0, k, f"@L_{t:06X}"], s=["MessageSelection", EQ, "imm"]))
        out.append(op("Jump", i=[f"@L_{ts[-1]:06X}"]))
        return out

    def condition_matches_any(self, ins):
        return E.matches_any(ins.op)

    def cond(self, ins):
        """Branch chains on mapped flags. A bit of the case word (1A0-1AF: party checks
        after DE-E4, word compares) is left as a stub test."""
        a = ins.args
        t = f"@L_{a['event']:06X}"
        bits = a["bits"]
        any_of = self.condition_matches_any(ins)
        if self.pressed_a is not None and any(b == ACTION_BUTTON_BIT for b, _ in bits):
            met = [w == self.pressed_a for b, w in bits if b == ACTION_BUTTON_BIT]
            rest = [(b, w) for b, w in bits if b != ACTION_BUTTON_BIT]
            self.done["flow"] += 1
            self.report[("flow", "A button (1B4) decided")] += 1
            jump = [op("Jump", i=[t], comment=f"SNES bit 1B4: {self.pressed_a}")]
            if any_of:
                if any(met):
                    return jump
                if not rest:
                    return []
            elif not all(met):
                return []
            elif not rest:
                return jump
            ins2 = copy.copy(ins)
            ins2.args = dict(a, bits=rest)
            return self.cond(ins2)
        self.case_kind = self.case_words.get(ins.off, self.case_kind)
        cased = self.case_cond(ins, any_of)
        if cased is not None:
            return cased
        known = {b: self.known_bit(b) for b, _ in bits}
        static = [(b, w) for b, w in bits if known[b] is not None]
        if static:
            # bits with a known value (engine bits when the party walks in, bits nothing ever changes): the condition is
            # decided, or loses those terms
            for b, _ in static:
                self.report[("flow", "engine bit (as on a walk-in)" if b in STATIC_ENGINE_BITS else "a bit that never changes")] += 1
            met = [known[b] == w for b, w in static]
            rest = [(b, w) for b, w in bits if known[b] is None]
            jump = [op("Jump", i=[t], comment="SNES bits always as here: %s" % " ".join("%s%03X" % ("-+"[known[b]], b) for b, _ in static))]
            if any_of:
                if any(met):
                    return jump
                if not rest:
                    return []
            else:                                  # all
                if not all(met):
                    return []
                if not rest:
                    return jump
            ins2 = copy.copy(ins)
            ins2.args = dict(a, bits=rest)
            return self.cond(ins2)
        out = []
        tests = []                      # ([PR flags or variables], wanted): a term holds when "any of them is 1" is wanted
        for b, want in bits:
            if b == GIL_SHORT:
                tests.append(([("MapLocalVariable", 0)], not want))
            elif b in ENGINE_BITS and b not in self.story_engine_bits:
                self.stubs["flow"] += 1
                self.report[("flow", "stub:case_bit" if b < 0x1B0 else "stub:engine_bit")] += 1
                tests.append(None)
            elif b in SCRATCH:
                k = b - SCRATCH.start
                tests.append(([("MapLocalVariable" if k < 8 else "AreaLocalVariable", k & 7)], want))
            elif b in NPC_BITS and self.untied(b):
                # whether an NPC shows: the PR keeps that in its entity layers (npc_show_bit sets it there), no flag has it
                self.stubs["flow"] += 1
                self.report[("flow", "stub:npc_bit")] += 1
                tests.append(None)
            elif b in maps()["either"] and b not in self.own_bits:
                tests.append((maps()["either"][b], want))
            else:
                tests.append(([self.flag(b)], want))
        if any(x is None for x in tests):
            # a test of the engine's bits (the case word after DE-E4 or a word compare; the field
            # code's own bits) or an NPC's: dropped from the condition (an "all" takes it as met, an "any" as
            # not met), noted
            why = "; ".join("%03X: %s" % (b, "whether somebody shows, which PR rooms keep in their entity layers" if b in NPC_BITS
                                           else "the field engine's own bit") for (b, _), x in zip(bits, tests) if x is None)
            out.append(op("SysCall", s=["SNES:case_test"], comment=f"{E.fmt(ins.off)} {ins.raw.hex(' ').upper()} {why}"))
            tests = [x for x in tests if x is not None]
            if not tests:
                return out

        def term(n, holds, to):
            # jump to `to` when term n holds (or, `holds` False, when it doesn't)
            flags, want = tests[n]
            if len(flags) == 1:
                return [op("Branch", i=[flags[0][1], int(want == holds), to], s=[flags[0][0], EQ, "imm"])]
            some = f"some_{ins.off:06X}_{n}"
            ops = [op("Branch", i=[idx, 1, to if want == holds else "@" + some], s=[cat, EQ, "imm"]) for cat, idx in flags]
            return ops if want == holds else ops + [op("Jump", i=[to]), lab(some)]

        if any_of or len(tests) == 1:
            return out + [o for n in range(len(tests)) for o in term(n, True, t)]
        # all of n: any test failing skips the jump
        skip = f"skip_{ins.off:06X}"
        out += [o for n in range(len(tests)) for o in term(n, False, "@" + skip)]
        return out + [op("Jump", i=[t]), lab(skip)]

    @staticmethod
    def wait_length(ins):
        """The frames a wait command (91-95, B4, B5) takes."""
        if ins.name in WAIT_FRAMES:
            return WAIT_FRAMES[ins.name]
        return ins.args.get("frames", 0) if ins.name == "wait_frames" else ins.args.get("quarters", 0) * 15

    def tint(self, commands, seconds):
        """The PR's ColorFade for color commands: one color over the room, the closest to what they make of its palettes
        (snes_tints). Nothing where it is the one the room has already."""
        was = self.colors.overlay()
        for ins in commands:
            self.colors = self.colors.after(ins)
        now = self.colors.overlay()
        if now == was and not any(TI.restores(ins) for ins in commands):
            return []
        what = " ".join(ins.raw.hex(" ").upper() for ins in commands[:3])
        return [op("ColorFade", i=list(now), r=[round(seconds, 3)], comment=f"SNES {what}")]

    def tint_loop(self, body, count):
        """A loop of color commands and waits: the one fade it is, as long as the SNES takes for it (a frame for each
        color command); None for a loop of anything else, or one whose colors go to and fro."""
        if not all(b.name in TI.COMMANDS and b.name != "bg_palette" or b.cls == "wait" for b in body) \
                or not any(b.name in TI.COMMANDS for b in body):
            return None
        colors, shown = self.colors, [self.colors.overlay()]
        for b in body * count:
            colors = colors.after(b)
            shown.append(colors.overlay())
        if not TI.steady(shown):
            return None
        frames = count * sum(self.wait_length(b) if b.cls == "wait" else b.name in TI.ENDS_THE_FRAME for b in body)
        seconds = round(frames * FRAME, 3)
        return self.tint(body * count, seconds) or [op("Wait", r=[seconds])]

    def repeat(self, ins, sub):
        """B0 n ... B1: the loop body (straight-line, up to the B1) unrolled n times (up to 32)."""
        body, off = [], ins.off + ins.size
        for _ in range(64):
            i = self.prog.code.get((off, "field"))
            if i is None or i.name == "repeat_end" or not (i.flow == "next" or (
                    i.name in ("call", "call_times") and not self.call_crosses_battle(i.args["event"], "field"))):
                break
            body.append(i)
            off += i.size
        if i is None or i.name != "repeat_end" or not body:
            return self.left(ins, "repeat")
        count = min(ins.args["count"], 32)
        ops = self.tint_loop(body, ins.args["count"])
        if ops is None:
            ops = []
            for _ in range(count):
                for b in body:
                    o, _ = self.instr(b, sub, None)
                    ops.extend(copy.deepcopy(o))
        self.done["flow"] += 1
        self.report[("flow", "repeat")] += 1
        self.skip_to = off            # the body was emitted: go on after B1
        return ops, True

    def battle(self, ins, sub):
        """4D/4C: the pack's PR party (battle_parties); the code after it goes in a script of its
        own (Encount names it)."""
        f, party = self.battle_party(ins.args["pack"])
        if f is None:
            return self.left(ins, "pack")
        if self.battle_scene(f):               # nobody to fight: the event goes on as it does after the scene
            self.done["battle"] += 1
            self.report[("battle", "a scene, no fight")] += 1
            return [], True
        if party is None:                      # a formation the PR has no party for yet
            self.needs_formations.add(f)
            return self.left(ins, f"formation {f} has no PR party yet")
        self.done["battle"] += 1
        self.report[("battle", "ok")] += 1
        cont = ins.off + ins.size
        registry = self.battle_continuations
        if registry is None:
            after = self.continuation("b", cont, self.snes_map, self.pr_map)
        else:
            returns = self.battle_returns
            key = (self.pr_map, self.snes_map, self.pressed_a, cont, returns)
            after = registry.scripts.get(key)
            if after is None:
                after = f"{registry.prefix}_{len(registry.scripts) + 1}"
                registry.scripts[key] = after
                self.add_battle_script(after, cont, returns)
        return [op("Encount", i=self.battle_parties(ins.args["pack"]), s=[after], comment=f"SNES pack {ins.args['pack']} formation {f}"),
                op("Exit")], False

    def add_battle_script(self, name, entry, returns):
        t = self.child(name, self.snes_map, self.pr_map)
        t.fallbacks.update(self.fallbacks)
        script = t.translate(entry, returns=returns)
        self.after.append((name, script, self.pr_map))
        self.after.extend(t.after)
        self.shared_n += t.shared_n
        self.take_counts(t)

    effects_pan, effects_low = 0x80, False      # F6 83 / 82: where and whether lower the sounds after it play

    def song_noise(self, song):
        """The ops of a SNES "song" that is a place's noise (wind, waves, a fire): the PR's scenes stop the music and
        play the noise in the room's environment slot, where the next room's own replaces it."""
        return [op("StopBGM", r=[0.0]),
                op("PlayEnvSe", i=[maps()["song_env"][song], 1, 0], comment=f"SNES song {song}: a noise")]

    def sound_command(self, ins):
        """F6: a command straight to the SNES's sound program, with its two parameters."""
        c, time, level = ins.args["a"], round(ins.args["b"] * VOLUME_TIME, 2), round(ins.args["c"] / 255, 2)

        def ok(ops, how):
            self.done[ins.cls] += 1
            self.report[(ins.cls, how)] += 1
            return ops, True

        def volume(seconds):
            return op("SetVolume", i=[0, 1], r=[seconds, level], comment=f"SNES F6 {c:02X}: song volume {ins.args['c']:02X}")
        if c in (0x10, 0x11):                      # a song from the start, at a volume
            b = self.song_bgm(ins.args["b"], "song")
            if b is None and ins.args["b"] in maps()["song_env"]:
                return ok(self.song_noise(ins.args["b"]), "song -> environment sound")
            if b is None:
                return self.left(ins, "song not tied")
            return ok([op("PlayBGM", i=[b, 1], comment=f"SNES song {ins.args['b']}"), volume(0)], "song at a volume")
        if c in (0x80, 0x81):
            return ok([volume(time)], "song volume")
        if c in (0xF0, 0xF1, 0xF2):                # stop everything / the song / the sounds
            return ok(([op("StopBGM", r=[0.0])] if c != 0xF2 else [])
                      + ([op("StopSE", i=[0]), loop_stop()] if c != 0xF1 else []), "stop")
        if c == 0x82 and ins.args["c"] == 0:       # the effects fade out: what plays then is a loop
            return ok([loop_stop("SNES F6 82: the effects fade out")], "effects fade out")
        if c == 0x82:
            low, self.effects_low = self.effects_low, ins.args["c"] != 0xFF
            if not low and not self.effects_low:
                return ok([], "effects at full volume, as the PR always plays them")
            return ok([sound_volume(ins.args["c"], time, f"SNES F6 82: effects at {ins.args['c']:02X}")], "volume of the effects")
        if c == 0x83:
            self.effects_pan = ins.args["c"]
            return ok([], "panning of the effects: on the sounds after it")
        return self.left(ins, "tempo or pitch of the song: PR scripts have none")

    def take_counts(self, t):
        """Adds a continuation script's counts and needs to this script's."""
        for k in ("report", "stubs", "done", "stub_at", "needs_formations", "needs_npcs"):
            getattr(self, k).update(getattr(t, k))

    def game_over_check(self, t):
        """True when the routine at `t` is the battle loss check: `if_battle_bit_clear 40 -> R;
        call <game-over scene>; R: return` (found by shape, so a mod that moved it is found too)."""
        code = self.prog.code
        a = code.get((t, "field"))
        if a is None or a.name != "if_battle_bit_clear" or a.args.get("bit") != 0x40:
            return False
        b = code.get((t + a.size, "field"))
        r = code.get((a.targets[0][1], "field")) if a.targets else None
        return (b is not None and b.name == "call" and r is not None and r.name == "return"
                and a.targets[0][1] == t + a.size + b.size)

    def game_over_scene(self, t):
        """The game-over scene's commands when the routine at `t` is that scene: it ends by loading the saved game (4F).
        None for any other. (US CC/E566: found by what it does, so a mod that moved it is found too.)"""
        out = []
        ins = self.prog.code.get((t, "field"))
        while ins is not None and ins.flow != "end" and len(out) < 100:
            out.append(ins)
            if ins.name == "game_restore":
                return out
            ins = self.prog.code.get((ins.off + ins.size, "field"))
        return None

    # a mod's own song commands (e.g. 76, 9E, 9F on its second sound driver): played like F0/EF/F1
    song_commands = frozenset()
    # bits in the engine's range (1B0-1CF) a mod uses as story flags (vanilla's events never touch them; a mod's
    # costume unlocks and dream chapters): set, cleared and tested as flags (self.flag) instead of left as engine bits
    story_engine_bits = frozenset()

    def song_bgm(self, song, command):
        """An SNES song number (as `command` plays it) -> the PR's bgm id or None. A mod whose song
        numbers aren't vanilla's (more songs, a second driver) overrides this."""
        return song_bgm(song)

    def battle_party(self, pack, which=0):
        """An event battle's pack -> (its first or second formation, the PR party to fight or None). A mod whose packs
        map straight to parties of its own overrides this (a mod's EX data: packs 0-12 -> 30768+)."""
        f = self.pack_formation(pack, which)
        return f, (None if f is None else self.party_for(f))

    def battle_scene(self, formation):
        """True for a formation whose monsters only run battle events (snes_ai.directs): a scene the SNES stages as a
        battle. The PR stages its own where the story has it, so no fight starts. A mod whose events start one of them
        anywhere else says which (its formations and scripts are where its ROM has them)."""
        return False

    def battle_parties(self, pack):
        """The PR parties an Encount draws from for a pack. The SNES fights the pack's second formation one time in four
        (C0/A5B1: a random byte of C0 or more), the PR any of the up to four parties given, all alike (its own
        sc_e_0404_1: 112, 112, 112, 118)."""
        first, second = self.battle_party(pack)[1], self.battle_party(pack, 1)[1]
        return [first] if second in (None, first) else [first] * 3 + [second]

    def shop_ops(self, shop):
        """9B <shop> -> PR ops that open it, or None (a stub): `shop_command` with the PR product group the porter
        gave that shop (`shop_groups`; the porter's stock match of vanilla's shops, which a mod's stock fills). A mod
        whose plugin opens shops another way overrides this."""
        groups = (self.shop_groups if self.shop_groups is not None else vanilla_shop_groups()).get(shop)
        if not groups or not self.shop_command:
            return None
        return [op("SysCall", s=[f"{self.shop_command} {groups[0]}"], comment=f"SNES shop {shop}")]

    def party_for(self, formation):
        """The PR monster party of an SNES formation, or None when the PR has none (a mod's new
        formation the porter hasn't made yet): `party_lookup`'s answer when it has one (a port's parties for the
        formations its mod changed), else idmap.party (vanilla's, or the porter's numbering)."""
        if self.party_lookup is not None:
            found = self.party_lookup(formation)
            if found is not False:
                return found
        import idmap
        return idmap.party(formation)

    def pack_formation(self, pack, which=0):
        import port_chests as C
        d = self.rom.data
        a = C.PACK2 + 4 * pack + 2 * which
        return (d[a] | d[a + 1] << 8) & 0x7FFF

    def parent_map(self, m):
        """(SNES map, x, y) a parent-map warp (0x1FF) on SNES map m goes to (parent_spot), or None."""
        return parent_spot(self.rom, m, self.prog) if m is not None else None

    def warp(self, ins, sub):
        a = ins.args
        if a["map"] == E.PARENT_MAP:
            spot = self.parent_map(self.snes_map)
            if spot is None:
                return self.left(ins, "parent map")
            a = dict(a, map=spot[0], x=spot[1], y=spot[2])
        p = self.place(a["map"], a["x"], a["y"])
        if p is None or p[0] is None:
            return self.left(ins, "no PR map")
        pr_id, pr_name, x, y, point = p
        if point is not None:
            px, py = x, y
            self.report[("map", "learned arrival")] += 1
        else:
            pts = pr_points(pr_name)
            if not pts:
                return self.left(ins, f"no arrival point on {pr_name}")
            point, px, py = min(pts, key=lambda q: (abs(q[1] - x) + abs(q[2] - y), q[0]))
            self.report[("map", "ok" if (px, py) == (x, y) else "nearest point")] += 1
        self.done["map"] += 1
        if a["map"] in E.WORLD_MAPS:
            # the world map: what follows is a vehicle script (the airship flying off...) or nothing
            if (ins.off + ins.size, "vehicle") in self.prog.code:
                self.stubs["vehicle"] += 1
                self.report[("vehicle", "stub:vehicle_script")] += 1
            return [op("ChangeMap", i=[pr_id, point], comment=f"SNES world map {a['map']} ({a['x']},{a['y']})"),
                    op("Exit")], False
        # the SNES event goes on on the new map: the PR's ChangeMap names the script it runs there
        cont = ins.off + ins.size
        nxt = self.prog.code.get((cont, "field"))
        after = ""
        if nxt is not None and nxt.flow != "end" and ins.off not in self.prog.map_ends:
            after = self.continuation("m", cont, a["map"], pr_name, {ST.SLOTS[0]: (px, py)})
        iv = [pr_id, point] + ([0, 0, 1 if ins.op == 0x6B else 0, 0] if after else [])
        return [op("ChangeMap", i=iv, s=[after] if after else [],
                   comment=f"SNES map {a['map']} ({a['x']},{a['y']}) -> {pr_name} ({x},{y}), point {point} at ({px},{py})"),
                op("Exit")], False

    def vehicle(self, ins, sub):
        if ins.name == "v_end":
            return [op("Return" if sub else "Exit")], False
        return self.left(ins, "vehicle")


_npc_cache = {}


def snes_npcs(rom):
    """{(SNES map, NPC index): its record's details (x, y, sprite, bit)} (entry_points' NPCs, per ROM)."""
    if P.image_key(rom) not in _npc_cache:
        _npc_cache[P.image_key(rom)] = {(e[2], e[3]["npc"]): e[3] for e in E.entry_points(rom) if e[1] in ("npc", "npc_object")}
    return _npc_cache[P.image_key(rom)]


_parents = {}


def parent_spot(rom, m, prog=None):
    """(SNES map, x, y) where a parent-map warp (0x1FF) on SNES map m lands: the SNES keeps the world-map spot the
    party last entered from, so it is the world-map entrance of m, else of the maps leading into m (a town's, for a
    house in it), the nearest such maps first, on the tile below it; None unless that is one spot of one world map
    (an entrance of a tile or two). Read at the ROM's own map tables. A map no exit leads into (a place reached only
    by a scene) is looked up again with the warps of the walked event code (`prog`) as ways in: a world-map event
    tile's scene gives its tile, another map's scene that map."""
    if P.image_key(rom) not in _parents:
        import snes_maps as SM
        t = rom_map_tables(rom) or SM.US
        world, into = collections.defaultdict(set), collections.defaultdict(set)
        for v in range(t.maps):
            try:
                found = SM.exits(rom.data, v, t)
            except (IndexError, ValueError):
                continue
            for e in found:
                if e["dest"] == v or e["dest"] == E.PARENT_MAP or not e["tiles"]:
                    continue
                if v in E.WORLD_MAPS:
                    world[e["dest"]].update((v, x, y) for x, y in e["tiles"])
                else:
                    into[e["dest"]].add(v)
        _parents[P.image_key(rom)] = world, into, None
    world, into, by_event = _parents[P.image_key(rom)]
    spots = _parent_search(m, world, into)
    if spots is None and prog is not None:
        if by_event is None:
            by_event = _event_ways_in(prog)
            _parents[P.image_key(rom)] = world, into, by_event
        ev_world, ev_into = by_event
        both = lambda a, b: {k: a.get(k, set()) | b.get(k, set()) for k in a.keys() | b.keys()}
        spots = _parent_search(m, both(world, ev_world), both(into, ev_into))
    if not spots or len({v for v, _, _ in spots}) != 1:
        return None
    xs, ys = [x for _, x, _ in spots], [y for _, _, y in spots]
    if max(xs) - min(xs) > 2 or max(ys) - min(ys) > 2:
        return None
    v, x, y = min(spots)
    return v, x, y + 1


def _parent_search(m, world, into):
    """The world-map spots of m's nearest ways in (None when nothing leads in from a world map)."""
    seen, level, spots = {m}, [m], set()
    while level and not spots:
        spots = set().union(*(world.get(x, set()) for x in level))
        level = sorted({v for x in level for v in into.get(x, ()) if v not in seen})
        seen.update(level)
    return spots or None


EVENT_WARPS = ("map", "map_fade", "v_map", "v_map2")


def _event_ways_in(prog, shared=3):
    """({dest: {(world map, x, y)}}, {dest: {map}}) from the warps of walked event code: a world-map event tile's
    scene (followed through its calls) gives that tile; other code the maps whose triggers reach it, when no more
    than `shared` do (a routine many places call says nothing of where a place is entered from)."""
    world, into = collections.defaultdict(set), collections.defaultdict(set)
    by_off = {}
    for (off, _), ins in prog.code.items():
        by_off.setdefault(off, ins)
    for (off, _), ins in prog.code.items():
        if ins.name not in EVENT_WARPS or not isinstance(ins.args, dict) or "map" not in ins.args:
            continue
        maps = {v for v in prog.maps_of.get(off, ()) if v not in E.WORLD_MAPS}
        if 0 < len(maps) <= shared:
            for v in maps:
                if v != ins.args["map"]:
                    into[ins.args["map"]].add(v)
    for off, kind, v, det in prog.entries:
        if kind != "tile" or v not in E.WORLD_MAPS:
            continue
        todo, seen = [off], set()
        while todo and len(seen) < 2000:
            o = todo.pop()
            while o not in seen and o in by_off:
                seen.add(o)
                ins = by_off[o]
                if ins.name in EVENT_WARPS and isinstance(ins.args, dict) and ins.args.get("map") not in (None, v):
                    world[ins.args["map"]].add((v, det[0], det[1]))
                todo += [t for _, t in ins.targets]
                if ins.flow in ("end", "choice") or o in prog.dead:
                    break
                o += ins.size
    return world, into


# --- tile changes (73/74) ------------------------------------------------------------------------------------------
def party_run(prog, off, mode="field"):
    """(its start, its instructions) of the run of consecutive 3F (party_char) commands holding `off`; one that something
    jumps to starts a run of its own."""
    at = lambda o: i if (i := prog.code.get((o, mode))) is not None and i.name == "party_char" else None
    start = off
    while start not in prog.callers and at(start - 3) is not None:
        start -= 3
    run = [at(start)]
    while (i := at(run[-1].off + 3)) is not None and i.off not in prog.callers:
        run.append(i)
    return start, run


def half_tied(prog, flags, scripts):
    """What stays open about the story bits kept in flags of a mod's own: {bit: (the scripts that test its flag, the SNES
    events that set the bit)}, for flags a built mod's scripts test and none of them sets. Such a test always sees the flag
    as it starts: the remaster's own scenes don't know it (the bit wants a tie, its event a translation, or the plugin sets it).
    `flags`: a FlagAlloc table {bit: (category, index)}; `scripts`: {name: PR script}, the whole built mod's."""
    bits = {tuple(flag[:2]): bit for bit, flag in flags.items()}
    tested, given = collections.defaultdict(set), set()
    for name, script in scripts.items():
        for m in script["Mnemonics"]:
            values, names = m["operands"].get("iValues"), m["operands"].get("sValues")
            bit = bits.get((names[0], values[0])) if values and names else None
            if bit is not None and m["mnemonic"] == "SetFlag":
                given.add(bit)
            elif bit is not None and m["mnemonic"] == "Branch":
                tested[bit].add(name)
    return {bit: (sorted(at), sorted(prog.bit_uses().get(bit, {}).get("set", []))) for bit, at in sorted(tested.items()) if bit not in given}


def built_scripts(root):
    """{name: script} of every PR event script under a built mod's folder."""
    return {os.path.basename(f)[:-5]: read_json(f) for f in sorted(glob.glob(os.path.join(root, "**", "sc_*.json"), recursive=True))}


def unequip_run(prog, off, mode="field"):
    """The start of the run of consecutive 8D (char_unequip) holding `off` when that run unequips all 14 characters
    (0-13), else None."""
    def at(o):
        i = prog.code.get((o, mode))
        return i if i is not None and i.name == "char_unequip" else None
    start = off
    while at(start - 2) is not None:
        start -= 2
    chars, o = set(), start
    while at(o) is not None:
        chars.add(at(o).args["char"])
        o += 2
    return start if chars >= set(range(14)) else None


def tiles_call(command, cells):
    """A runtime tile-change SysCall, one item per PR cell: "px,py=sx,sy" (copy every tile layer of PR cell (sx, sy)
    as the map loaded), "px,py=#b/g/u/c" (these gids: Bottom, Ground, Upper, Ceil; 0 = none) or "px,py=-" (no look),
    then ":attr" when the cell's collision changes (snes_rooms.tile_plan's cells)."""
    def look(src):
        if src is None:
            return "-"
        if src[0] == "gids":
            return "#" + "/".join(str(g) for g in src[1])
        return "%d,%d" % src
    return command + " " + " ".join("%d,%d=%s%s" % (px, py, look(src), "" if attr is None else ":%d" % attr)
                                    for px, py, src, attr in cells)


_tile_regions = {}


def tile_regions(pr_map, rect):
    """The entity ids of the PR room's TileAnimRegion objects (its pre-made tile changes, played by CueAnim)
    that overlap rect (x, y, w, h in the room's tiles)."""
    if pr_map not in _tile_regions:
        out = []
        pk = room_file(pr_map, "../package.json")
        if pk:
            pk = _json(pk)
            entry = next((m for m in pk["map"] if m["name"] == pr_map), {})
            for nm in [x["name"] for x in entry.get("entity", [])] + ["entity_default"]:
                f = room_file(pr_map, nm + ".json")
                if not f:
                    continue
                for lay in _json(f).get("layers", []):
                    for o in lay.get("objects") or []:
                        if not str(o.get("name", "")).startswith("TileAnimRegion"):
                            continue
                        p = {q["name"]: q["value"] for q in o.get("properties", [])}
                        x0, y0 = o["x"] / 16, o["y"] / 16 - (1 if "gid" in o else 0)
                        out.append((x0, y0, o.get("width", 16) / 16, o.get("height", 16) / 16, p.get("entity_id")))
        _tile_regions[pr_map] = out
    x, y, w, h = rect
    return sorted({e for x0, y0, w0, h0, e in _tile_regions[pr_map]
                   if e and x0 < x + w and x < x0 + w0 and y0 < y + h and y < y0 + h0})


_vanilla_layouts, _vanilla_writes, _tile_models, _rom_map_tables = {}, {}, {}, {}


def rom_map_tables(rom):
    """snes_maps.Tables where `rom` keeps its map tables, or None: vanilla's (the US and JP ROMs, and a mod whose
    field code still reads them there). A mod that moved them (RotDS: properties in bank 50, layouts re-based)
    gets what tools/mod_maps.locate finds from its field code; read at vanilla's places its layouts are garbage."""
    if rom.name in ("us", "jp"):
        return None
    if P.image_key(rom) not in _rom_map_tables:
        import mod_maps as MM
        import snes_rooms as R
        t, _ = MM.locate(rom.data, R.vanilla().us)
        _rom_map_tables[P.image_key(rom)] = t if MM.moved(t) else None
    return _rom_map_tables[P.image_key(rom)]


def rom_layouts(rom, m):
    """(BG1, BG2, tile props) of SNES map m as the map loads, read at the ROM's own map tables (rom_map_tables).
    A layout that doesn't decode is None (no plan: the tile change stays a stub)."""
    key = (P.image_key(rom), m)
    if key not in _vanilla_layouts:
        import snes_maps as SM
        t = rom_map_tables(rom)
        out = []
        for layer in (0, 1):
            try:
                out.append(SM.layout(rom.data, m, layer) if t is None else SM.layout(rom.data, m, layer, t=t))
            except (IndexError, ValueError):
                out.append(None)
        if t is None:
            props = SM.tile_props(rom.data, m)
        else:
            import mod_maps as MM
            props = MM.tile_props(rom.data, m, t)
        _vanilla_layouts[key] = (out[0], out[1], props)
    return _vanilla_layouts[key]


def rom_tile_writes(rom, prog):
    """{(SNES map, layer, x, y): True if some write there changes the BG1 tile's SNES properties} for every tile
    change (73/74) the program reaches, against the map as it loads: the cells a later change may have to put back."""
    if id(prog) not in _vanilla_writes:
        out = {}
        for (off, md), ins in prog.code.items():
            if md != "field" or ins.op not in (0x73, 0x74):
                continue
            a, tiles = ins.args, bytes(ins.raw[5:])
            layer, y = a["y"] >> 6, a["y"] & 0x3F
            if layer > 1:
                continue
            for m in prog.maps_of.get(off, ()):
                if m is None or m in E.WORLD_MAPS:
                    continue
                bg1, bg2, props = rom_layouts(rom, m)
                L = (bg1, bg2)[layer]
                if not L:
                    continue
                for j in range(a["h"]):
                    for i in range(a["w"]):
                        cx, cy, n = (a["x"] + i) % len(L[0]), (y + j) % len(L), j * a["w"] + i
                        if n >= len(tiles) or L[cy][cx] == tiles[n]:
                            continue
                        k = (m, layer, cx, cy)
                        out[k] = out.get(k, False) or (layer == 0 and props[L[cy][cx]] != props[tiles[n]])
        _vanilla_writes[id(prog)] = out
    return _vanilla_writes[id(prog)]


def vanilla_tile_plan(rom, prog, m, pr_map, x, y, w, h, tiles):
    """snes_rooms.tile_plan for a ROM with vanilla's map tables (vanilla, or a mod that kept them): its layouts as
    the map loads, vanilla US's as what the PR drew, the room's model, and the other changes' writes."""
    import snes_maps as SM
    import snes_rooms as R
    mt = next((mt for mt in SM.pr_maps(m) if mt.pr == pr_map), None)
    if mt is None or pr_map not in SM.pr_tilemaps():
        return {"tag": "no PR tiles", "cells": [], "why": collections.Counter()}
    cells = R._cells(pr_map)[0]
    bg1, bg2, props = rom_layouts(rom, m)
    if bg1 is None:
        return {"tag": "no SNES layout", "cells": [], "why": collections.Counter()}
    t = rom_map_tables(rom)
    drawn = None
    if rom.name not in ("us", "jp"):
        us = R.vanilla().us
        drawn = (SM.layout(us, m, 0), SM.layout(us, m, 1))
    mine = {(k[1], k[2], k[3]): v for k, v in rom_tile_writes(rom, prog).items() if k[0] == m}

    def model():
        key = (P.image_key(rom), m, pr_map)
        if key not in _tile_models:
            _tile_models[key] = (R.model(rom.data, m, group=R.group_of(pr_map), rows=bg1, rows2=bg2) if t is None else
                                 R.model(rom.data, m, props=t.props, group=R.group_of(pr_map), rows=bg1, rows2=bg2, t=t))
        return _tile_models[key]
    return R.tile_plan(cells, (mt.dx, mt.dy), bg1, bg2, props, x, y, w, h, tiles, drawn=drawn, model=model,
                       tilesets=R._tilesets_of.get(pr_map), writes=mine)


_looks = {}


def sprite_assets(rom):
    """{SNES NPC sprite: (PR asset ids it became, most often first)}: learned from the NPCs found on
    their own spot in their PR room (a tile or two off at most), over every map of the ROM."""
    if P.image_key(rom) not in _looks:
        import snes_maps
        votes = collections.defaultdict(collections.Counter)
        for (m, n), det in snes_npcs(rom).items():
            r = snes_maps.to_pr(m, det["x"], det["y"])
            if not r:
                continue
            for layer, objs in pr_entities(r[0]):
                for name, x, y, eid, asset in objs:
                    if eid and asset and name not in NOT_NPCS and abs(x - r[1]) + abs(y - r[2]) <= 1:
                        votes[det["sprite"]][asset] += 1
        _looks[P.image_key(rom)] = {sp: tuple(a for a, c in v.most_common() if c >= max(2, v.most_common(1)[0][1] // 4))
                           for sp, v in votes.items()}
    return _looks[P.image_key(rom)]


NOT_NPCS = {"PointIn", "GotoMap", "OpenTrigger", "TileAnimRegion", "MoveArea", "MapRange", "EffectEntity_fire"}
_layers = {}
MAP_ROOTS = []      # port folders whose rooms are read before the extract's (add_map_root)
_room_dirs = {}     # {PR room: [its folders, a port folder's first]}
ROOM_SUBDIR = ("Assets", "GameAssets", "Serial", "Res", "Map")


def add_map_root(root):
    """Read PR rooms from a port's Magicite folder `root` before the extract (its new rooms, and its copies of
    vanilla rooms whose entities or tiles it changed): pr_entities, pr_points, tile_regions and map_ids see them; a
    room only the port has is added to snes_maps.pr_tilemaps. Caches of rooms already read are cleared."""
    import snes_maps
    root = os.path.abspath(root)
    if root not in MAP_ROOTS:
        MAP_ROOTS.insert(0, root)
    tilemaps = snes_maps.pr_tilemaps()
    for p in glob.glob(os.path.join(root, "map_*", *ROOM_SUBDIR, "*", "*", "tilemap.json")):
        tilemaps.setdefault(os.path.basename(os.path.dirname(p)), p)
    global _ids
    _ids = None
    for cache in (_room_dirs, _layers, _points, _tile_regions):
        cache.clear()


def room_file(pr_map, name):
    """The path of a PR room's file `name` (e.g. "entity_default.json"; "../package.json" for its folder's package),
    from the first port folder (add_map_root) that has it, else the extract's; None when none has it."""
    if pr_map not in _room_dirs:
        import glob
        import snes_maps
        dirs = [d for root in MAP_ROOTS for d in glob.glob(os.path.join(root, "map_*", *ROOM_SUBDIR, "*", pr_map))]
        tm = snes_maps.pr_tilemaps().get(pr_map)
        van = os.path.dirname(tm) if tm else None
        if van and van not in dirs:
            dirs.append(van)
        _room_dirs[pr_map] = dirs
    for d in _room_dirs[pr_map]:
        p = os.path.normpath(os.path.join(d, name))
        if os.path.exists(p):
            return p
    return None


def pr_entities(pr_map, prefer=None):
    """[(layer, [(object name, x, y, entity id)])] of a PR map: the preferred entity layer first,
    then the others its package lists, then entity_default."""
    key = (pr_map, prefer)
    if key in _layers:
        return _layers[key]
    out = []
    pk = room_file(pr_map, "../package.json")
    if pk:
        with open(pk, encoding="utf-8-sig") as f:
            pk = json.load(f)
        entry = next((m for m in pk["map"] if m["name"] == pr_map), {})
        names = [x["name"] for x in entry.get("entity", [])]
        if prefer in names:
            names.remove(prefer)
            names.insert(0, prefer)
        for nm in names + ["entity_default"]:
            f = room_file(pr_map, nm + ".json")
            if not f:
                continue
            objs = []
            with open(f, encoding="utf-8-sig") as fh:
                doc = json.load(fh)
            for lay in doc.get("layers", []):
                for o in lay.get("objects") or []:
                    props = {q["name"]: q["value"] for q in o.get("properties", [])}
                    objs.append((o.get("name", ""), int(o["x"] // 16), int(o["y"] // 16) - (1 if "gid" in o else 0),
                                 props.get("entity_id"), props.get("asset_id")))
            out.append((nm, objs))
    _layers[key] = out
    return out


_ids = None


def map_ids():
    """({PR map name: id}, {id: name}) from map.csv. A room with two rows (the Narshe mines, the Floating Continent: other
    monsters and music at one point of the story) is the first one's: the game's scenes lead there."""
    global _ids
    if _ids is None:
        a, names = {}, {}
        for row in P.Table("map"):
            a.setdefault(row["map_name"], int(row["id"]))
            names[int(row["id"])] = row["map_name"]
        for root in MAP_ROOTS[::-1]:       # a port folder's own map rows (its new rooms)
            path = os.path.join(root, "master", "Assets", "GameAssets", "Serial", "Data", "Master", "map.csv")
            if os.path.exists(path):
                import csv
                with open(path, encoding="utf-8-sig", newline="") as f:
                    a.update({row["map_name"]: int(row["id"]) for row in csv.DictReader(f)})
        _ids = (a, {**names, **{v: k for k, v in a.items()}})
    return _ids


_points = {}


_pr_worlds = None


def pr_worlds():
    """{PR map: the world map(s) nearest it by the PR's doors} (snes_maps.world_labels)."""
    global _pr_worlds
    if _pr_worlds is None:
        import snes_maps as SM
        _pr_worlds = SM.world_labels(SM.PrDoors().graph(), SM.PR_WORLD_SOURCES)
    return _pr_worlds


_animations = {}


def pr_animations(asset):
    """{animation: [its pictures' names]} of a PR field sprite (mo_ff6_p001, mo_ff6_n001_c00...: its anim_info); {} for
    one the game doesn't have (a mod's own)."""
    if asset not in _animations:
        import glob
        found = glob.glob(os.path.join(P.VANILLA, asset or "-", "**", "anim_info.json"), recursive=True)
        info = _json(found[0]) if found else {"animation": []}
        _animations[asset] = {a["name"]: [f["sprite_name"] for f in a["frames"]] for a in info["animation"]}
    return _animations[asset]


_asset_names = None


MOVES_AS = {}       # a mod's own mapobject ids: {id: the game's group whose animations it has}


def asset_name(asset):
    """A PR field sprite's asset name by its mapobject id (None: none); for a mod's own sprite, the one it moves as."""
    global _asset_names
    if _asset_names is None:
        _asset_names = {int(row["id"]): row["asset_name"] for row in P.Table("mapobject")}
    return MOVES_AS.get(asset) or _asset_names.get(asset)


_pose_pictures = None


def pose_pictures():
    """{SNES pose: the PR pictures of it, best first}: the pixel-matched frames of the character sheets
    (snes_charsprites). A body on the floor (28) is the scenes' Fall, as the PR's scripts draw it (28 of the 31 paired)."""
    global _pose_pictures
    if _pose_pictures is None:
        import snes_charsprites
        by_pose = collections.defaultdict(list)
        for picture, spec in sorted(snes_charsprites.data()["frames"].items()):
            if not spec.get("mirror") and "dy" not in spec:
                by_pose[spec["pose"]].append(picture)
        by_pose[0x28].insert(0, "Fall_00")
        _pose_pictures = dict(by_pose)
    return _pose_pictures


def pr_points(pr_name):
    """A PR map's arrival points (PointIn objects): [(point id, tile x, tile y)]."""
    if pr_name not in _points:
        out = []
        ent = room_file(pr_name, "entity_default.json")
        if ent:
            if True:
                d = _json(ent)
                for lay in d.get("layers", []):
                    for o in lay.get("objects") or []:
                        props = {q["name"]: q["value"] for q in o.get("properties", [])}
                        # arrival points: PointIn objects, or (the world maps, named by place) any
                        # object of type 0 with a point id
                        if o.get("name") == "PointIn" or (props.get("object_type") == 0 and props.get("object_id")
                                                          and "action_id" not in props):
                            out.append((props.get("object_id"), int(o["x"] // 16),
                                        int(o["y"] // 16) - (1 if "gid" in o else 0)))
        _points[pr_name] = out
    return _points[pr_name]


def check(sc):
    """Problems with a PR script's structure (none for a good one): a jump, call, branch or puppet
    whose target isn't a labelled Nop, segments that don't add up or don't start at their label,
    operand arrays not 8 long (the game's own Nops carry empty ones)."""
    ms, errs = sc["Mnemonics"], []
    if sum(s["Count"] for s in sc["Segments"]) != len(ms):
        errs.append("segments")
    for s in sc["Segments"]:
        m = ms[s["EntryPoint"]]
        if m["mnemonic"] != "Nop" or m["label"] != s["Label"]:
            errs.append("segment " + s["Label"])
    for n, m in enumerate(ms):
        o = m["operands"]
        if any(len(o[k]) != 8 for k in ("iValues", "sValues", "rValues")) and not (
                m["mnemonic"] == "Nop" and not any(o.values())):
            errs.append(f"{n} operands")
        for k in JUMP_OPERANDS.get(m["mnemonic"], ()):
            t = o["iValues"][k]
            # (a scene the mod took apart comes back by a jump to the one that led away, and goes on after it: pr_script.hook)
            if m["mnemonic"] == "Jump" and isinstance(t, int) and 0 <= t < n and ms[t]["mnemonic"] == "Jump":
                continue
            if not isinstance(t, int) or not 0 <= t < len(ms) or ms[t]["mnemonic"] != "Nop" or not ms[t]["label"]:
                errs.append(f"{n} {m['mnemonic']} -> {t}")
    return errs


def translate(rom, entry, name, **kw):
    t = Translator(rom, name, **kw)
    sc = t.translate(entry)
    return sc, t


# --- comparison with the PR's own scenes -----------------------------------------------------------
def signature(sc):
    """What a PR script does that a scene comparison checks: flags set (in order), battles, map
    changes, gifts, dialogue order."""
    s = pr_summary(sc)
    return {"msgs": s.get("msgs", []), "sets": s.get("sets", []), "battles": s.get("battles", []),
            "maps": s.get("maps", []), "items": s.get("items", []), "party": s.get("party", [])}


def compare(translated, pr_names):
    """Translated script(s) vs the PR's scripts of the same scene: per aspect, (ours, theirs,
    agreement 0-1). Dialogue: the share of the PR's lines we show, in the PR's order."""
    ours = collections.defaultdict(list)
    for sc in translated:
        for k, v in signature(sc).items():
            ours[k].extend(v)
    theirs = collections.defaultdict(list)
    for n in pr_names:
        for k, v in pr_index().get(n.lower(), {}).items():
            theirs[k].extend(v)
    out = {}
    for k in ("msgs", "sets", "battles", "maps", "items", "party"):
        a, b = ours.get(k, []), theirs.get(k, [])
        if not a and not b:
            continue
        sa, sb = set(map(str, a)), set(map(str, b))
        out[k] = {"ours": a, "theirs": b, "share": round(len(sa & sb) / max(1, len(sb)), 2),
                  "extra": sorted(sa - sb)}
    if "msgs" in out:
        a = [m for m in ours["msgs"] if m in set(theirs["msgs"])]
        b = [m for m in theirs["msgs"] if m in set(a)]
        out["msgs"]["in_order"] = a == b
    return out


# vanilla scenes the PR also has, short to long (tests/test_snes_events.py): (SNES entry, its map)
VALIDATION = ["CC/33F4", "CA/7913", "CC/0B70", "CC/0B1E", "CA/8CBB", "CC/91C0", "CB/AADD", "CB/B7F8",
              "CB/E767", "CA/9749", "CA/BF4B", "CB/75BF"]


def validate(entries=VALIDATION, prog=None):
    """Translates each validation scene and compares it with the PR's own: -> [(entry, PR group,
    comparison, stubs by class, translated by class, instructions)]."""
    prog = prog or E.Program(E.load("us")).walk_all()
    by_off = {}
    for row in pairs(prog):
        by_off.setdefault(row[0], row)
    out = []
    for a in entries:
        off = E.parse_addr(a)
        row = by_off[off]
        sc, t = translate(prog.rom, off, f"sc_snes_{off:06x}", snes_map=row[2], prog=prog)
        res = compare([sc] + [x[1] for x in t.after], row[6])
        out.append((a, row[3], res, dict(t.stubs), dict(t.done), len(scene(prog, off))))
    return out


def _main(argv):
    argv = E.cli_modules(argv)          # --module <module>: a mod's ROMs for `translate`
    cmd = argv[0] if argv else "learn"
    if cmd == "learn":
        out = learn()
        print(f"pairs {out['pairs']}, flags {len(out['flags'])}, bgm {len(out['bgm'])}, se {len(out['se'])} -> {MAPS_FILE}")
    elif cmd == "pairs":
        n = int(argv[1]) if len(argv) > 1 else 40
        for row in pairs()[:n]:
            print(E.fmt(row[0]), row[1], row[2], row[3], f"{row[4]}/{row[5]}", ",".join(row[6]))
    elif cmd == "translate":
        rom = E.load(argv[2] if len(argv) > 2 else "us")
        off = E.parse_addr(argv[1])
        prog = E.Program(rom).walk_all()
        m = next((e[2] for e in prog.entries if e[0] == off), None)
        sc, t = translate(rom, off, f"sc_snes_{off:06x}", snes_map=m, prog=prog)
        print(S.dumps(sc))
        for name, s, where in t.after:
            print(f"--- {name} (runs on {where or 'this map'})")
            print(S.dumps(s))
        print("translated:", dict(t.done), "stubs:", dict(t.stubs))
    elif cmd == "compare":
        rom = E.load("us")
        off = E.parse_addr(argv[1])
        prog = E.Program(rom).walk_all()
        row = next(r for r in pairs(prog) if r[0] == off)
        sc, t = translate(rom, off, f"sc_snes_{off:06x}", snes_map=row[2], prog=prog)
        res = compare([sc] + [x[1] for x in t.after], row[6])
        print(json.dumps(res, ensure_ascii=False, indent=1))
    elif cmd == "validate":
        tot_s, tot_d = collections.Counter(), collections.Counter()
        for a, g, res, stubs, done, n in validate():
            tot_s.update(stubs)
            tot_d.update(done)
            line = f"{a} {g} ({n} SNES instructions)"
            for k, v in res.items():
                extra = f" in order: {v['in_order']}" if "in_order" in v else ""
                line += NL + f"    {k}: share {v['share']} ours {len(v['ours'])} theirs {len(v['theirs'])}{extra}"
                if k != "msgs":
                    line += f" {v['ours']} vs {v['theirs']}"
            print(line + NL + f"    stubs {stubs}")
        print("translated by class:", dict(tot_d))
        print("stubs by class:", dict(tot_s))
    elif cmd == "half-tied":
        prog = E.Program(E.load(argv[1])).walk_all()
        for bit, (at, given) in half_tied(prog, FlagAlloc(argv[2]).table, built_scripts(argv[3])).items():
            print(f"{bit:03X}: tested in {', '.join(at[:4])}{'...' if len(at) > 4 else ''}; set by "
                  + (", ".join(E.fmt(o) for o in given) or "no event"))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    _main(sys.argv[1:])
