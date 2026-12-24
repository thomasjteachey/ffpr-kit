"""Seeds in a running game (any randomizer ported through the shared porter): what a seed may
change, and a mod folder's baseline. two mods' live-seed tools
build on this; the plugin side is the kit's seed library (plugin/PrKit/Seeds).

A seed is applied without restarting the game:
 * master tables and text are set in the running game (LiveData.cs). Each seed folder holds the
   FULL table for every table the porter can write (MANAGED_TABLES; vanilla rows where the seed
   changed nothing) and the full system_en text, so applying a seed also undoes the previous one;
 * map entities (chests) and monster AI scripts reach the game through Magicite, which reads a
   mod file each time the game loads that asset, but only for files that existed when the game
   started. So the mod folder ships every such file a seed could change (the baseline: vanilla
   chest maps, an AI script in each of the 384 sc_ai_<tag>_NNN slots (prdata.file_tag), battle_extra_data) and a
   seed only overwrites contents (seed folder "files/").
"""
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import kitpath  # noqa: E402,F401  (the modding kit's tools, when it's this repository's kit/ submodule)
except ImportError:   # the kit repository alone has none (its tools are already on the path)
    pass
import prdata as P  # noqa: E402

# every table the porter has written for any mod (some mods seeds)
MANAGED_TABLES = sorted({
    "ability", "ability_random_group", "armor", "attribute_group", "character_asset", "character_status", "condition",
    "condition_group", "content", "content_flag_group", "exp_table", "function_group", "game_constant_int",
    "growth_curve", "item",
    "job_group", "learning", "map", "monster", "monster_ai_script", "monster_party", "monster_set", "product",
    "weapon",
})
MESSAGE_FILES = ["system_en"]
AI_SLOTS = 384
MASTER_PATH = "master/Assets/GameAssets/Serial/Data/Master"
MESSAGE_PATH = "message/Assets/GameAssets/Serial/Data/Message"


def chest_files():
    """Vanilla PR map entity files holding a chest, relative to pr/vanilla (= mod folder paths)."""
    import port_chests
    return sorted({os.path.relpath(c["file"], P.VANILLA).replace("\\", "/") for c in port_chests.pr_chests()})


def ai_files():
    import port_ai
    return [f"monster_ai/{port_ai.AI_PATH}/sc_ai_{P.file_tag()}_{e:03d}.json" for e in range(AI_SLOTS)]


def battle_files():
    """The game's battle scripts, relative to pr/vanilla: a seed whose monsters run their SNES AI takes the vanilla AI out
    of the fights' own scripts (port_ai.drop_vanilla_ai_remnants), and an event rule may go (port_native_bits)."""
    import port_ai
    rel = os.path.relpath(port_ai.BATTLE_SCRIPTS, P.VANILLA).replace("\\", "/")
    return [f"{rel}/{f}" for f in sorted(os.listdir(port_ai.BATTLE_SCRIPTS)) if f.endswith(".json")]


def miab_files():
    """Monster-in-a-box chest scripts (a seed may change their battles), relative to pr/vanilla."""
    import port_chests
    import pr_script as S
    return sorted(S.rel(name) for name in port_chests.miab_scripts())


def extra_files():
    """Whole data files a seed may change: battle_extra_data (procs, metamorph sets: port_procs)."""
    import port_procs
    return [f"{port_procs.GROUP}/{port_procs.ASSET}.json"]


def empty_chest_files():
    """The scripts of the PR's empty chests, which a seed that fills one rewrites
    (port_chests.empty_chests / fill_empty), relative to pr/vanilla."""
    import port_chests
    return sorted({e["empty"].replace("\\", "/") for e in port_chests.empty_chests()})


def map_files():
    """Every map file a seed may change (chests, monster boxes, the PR's empty chests): cached,
    the map scans are the slow part."""
    import vcache
    return vcache.cached("managed_maps_v5", lambda: chest_files() + miab_files() + empty_chest_files())


def managed_files(more_maps=()):
    """Every file a seed may change: maps (+ a mod's own, e.g. a mod's re-skinned NPC maps), battle
    scripts, AI slots, whole data files."""
    maps = map_files()
    have = set(maps)
    return maps + [f for f in more_maps if f not in have] + battle_files() + ai_files() + extra_files()


def full_table(name, port_csv=None):
    """The vanilla table with the port's rows (a partial Magicite CSV) laid over it."""
    table = P.Table(name)
    if port_csv and os.path.exists(port_csv):
        part = P.Table(name, open(port_csv, encoding="utf-8", newline="").read())
        if part.columns != table.columns:
            raise SystemExit(f"{name}: the port's columns differ from vanilla's")
        table.rows.update(part.rows)
        return table, set(part.rows)
    return table, set()


def full_messages(port_txt=None, name="system_en"):
    base, lang = name.rsplit("_", 1)
    text = P.messages(base, lang)
    changed = {}
    if port_txt and os.path.exists(port_txt):
        with open(port_txt, encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\r\n")
                if "\t" in line:
                    k, v = line.split("\t", 1)
                    changed[k] = v
    text.update(changed)
    return text, changed


def message_file(folder, name):
    return os.path.join(folder, *MESSAGE_PATH.split("/"), name + ".txt")


def added_lines(port_dir):
    """The story lines a port adds of its own (keys the game doesn't have, such as a scripted gil gift's "Obtained
    (KINGAKU) gil!") and their name boxes: {message file: {key: text}}. The port's scripts name them, so a seed that
    keeps only MESSAGE_FILES of its port needs these too, or the game shows the key itself."""
    game = P.messages("story_mes", "en")
    out = {}
    for name in ("story_mes_en", "story_cha_en"):
        lines = {k: v for k, v in read_messages(message_file(port_dir, name)).items() if k not in game}
        if lines:
            out[name] = lines
    return out


def read_messages(path):
    """{key: text} of a message file ({} without it)."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return dict(line.split("\t", 1) for line in f.read().splitlines() if "\t" in line)


def merge_messages(folder, name, lines):
    """{key: text} merged into the message file `name` of a seed folder (several steps may write the same file)."""
    path = message_file(folder, name)
    lines = {**read_messages(path), **lines}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write("".join(f"{k}\t{v}\r\n" for k, v in lines.items()))


def write_baseline(out, more_maps=(), extra=None, baseline_name="baseline.json", files=None):
    """A seed mod's Magicite folder: every file a seed may change, vanilla content. `more_maps`:
    the mod's own map files (copied like the chest maps); `extra(out, add)`: writes the mod's
    static files, calling add(rel) for each so its key lands in the group's key list.
    Writes `baseline_name` (tables, messages, files) and returns the file list."""
    import port_ai
    import port_chests
    import port_procs
    shutil.rmtree(out, ignore_errors=True)
    keys = port_chests.asset_keys()
    groups = {}

    def add(rel):
        group, path = rel.split("/", 1)
        stem = os.path.splitext(path)[0]
        groups.setdefault(group, []).append((keys.get((group, stem), stem.split("/")[-2] + "/" + stem.split("/")[-1]), stem))

    for rel in sorted(set(chest_files() + miab_files() + empty_chest_files() + battle_files() + list(more_maps))):
        dest = os.path.join(out, *rel.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copyfile(os.path.join(P.VANILLA, *rel.split("/")), dest)
        add(rel)
    if extra:
        extra(out, add)
    for group, items in groups.items():
        os.makedirs(os.path.join(out, group, "keys"), exist_ok=True)
        with open(os.path.join(out, group, "keys", f"{P.file_tag()}_chests.json"), "w", encoding="utf-8") as f:
            json.dump({"keys": [k for k, _ in items], "values": [v for _, v in items]}, f, indent=1)
    # AI slots: each starts as a copy of that monster's own PR script (no monster points at a
    # slot until a seed compiles one, so this only matters if something reads it anyway)
    monsters = P.Table("monster")
    scripts = {r["id"]: r["script_name"] for r in P.Table("monster_ai_script")}
    ai_dir = os.path.join(out, "monster_ai", *port_ai.AI_PATH.split("/"))
    os.makedirs(ai_dir, exist_ok=True)
    fallback = None
    ai_keys, ai_values = [], []
    for e in range(AI_SLOTS):
        name = f"sc_ai_{P.file_tag()}_{e:03d}"
        row = monsters.rows.get(e + 1)
        src = scripts.get(row["script_id"]) if row else None
        path = os.path.join(P.VANILLA, "monster_ai", *port_ai.AI_PATH.split("/"), f"{src}.json") if src else None
        if path and os.path.exists(path):
            doc = json.load(open(path, encoding="utf-8"))
            fallback = fallback or doc
        else:
            doc = dict(fallback) if fallback else {"Segments": [], "Mnemonics": []}
        doc["Name"] = name + ".json"
        with open(os.path.join(ai_dir, name + ".json"), "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
        ai_keys.append(name)
        ai_values.append(f"{port_ai.AI_PATH}/{name}")
    os.makedirs(os.path.join(out, "monster_ai", "keys"), exist_ok=True)
    with open(os.path.join(out, "monster_ai", "keys", f"{P.file_tag()}_ai.json"), "w", encoding="utf-8") as f:
        json.dump({"keys": ai_keys, "values": ai_values}, f, indent=1)
    # whole data files (battle_extra_data: metamorph sets, weapon procs), vanilla content, with
    # the key Magicite needs at startup (the seed's copy replaces the file)
    for rel in extra_files():
        dest = os.path.join(out, *rel.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copyfile(os.path.join(P.VANILLA, *rel.split("/")), dest)
    os.makedirs(os.path.join(out, port_procs.GROUP, "keys"), exist_ok=True)
    with open(os.path.join(out, port_procs.GROUP, "keys", "mod_battle_extra.json"), "w", encoding="utf-8") as f:
        json.dump({"keys": ["battle_extra_data"], "values": [port_procs.ASSET]}, f, indent=2)
    files = files if files is not None else managed_files(more_maps)
    with open(os.path.join(out, baseline_name), "w", encoding="utf-8") as f:
        json.dump({"tables": MANAGED_TABLES, "messages": MESSAGE_FILES, "files": files}, f, indent=1)
    size = sum(os.path.getsize(os.path.join(r, x)) for r, _, fs in os.walk(out) for x in fs)
    print(f"baseline: {len(files)} files ({len(files) - AI_SLOTS} chest maps, {AI_SLOTS} AI slots), "
          f"{size // 1024} KB -> {out}")
    return files
