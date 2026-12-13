"""An FF IV mod's monster AI for the kit's SNES AI host (PrKit/Ai SnesAiPort + PrKit/Ff4 SnesAiFf4): the mod's own
scripts, run the way the SNES runs them, with no plugin of the mod's own (docs/one-button-porting.md, phase 3).

    .venv/Scripts/python tools/ff4_ai.py MOD.sfc [--out DIR]     # snes_ai.json for a mod (report on stdout)
    .venv/Scripts/python tools/ff4_ai.py abilities               # the learned SNES attack -> PR ability map

port_ff4.py runs `port(...)` (port_ai): snes_ai.json beside the port's other files, a shim AI script (marked rows the
host answers) and the mod's changed monsters pointed at it (monster.script_id). Monsters whose SNES AI the mod left as
vanilla's keep the PR's own scripts (their staging and lines).

The package's "dialect" holds FF IV's AI tables as the mod has them (the disassembly's monsterScript,
monsterConditionScript, monsterCondition, monsterConditionHP, monsterAction, monsterActionMoon), each monster's
scripts, and the ties to the PR: SNES attack -> PR ability (data/ff4_idmap.json spells, then what the vanilla PR AI
scripts cast where the SNES scripts cast an attack the id map lacks), SNES status bits -> PR conditions, battle lines ->
the port's message keys. It is game data the mod made, read at port time; players need no ROM.
"""
import argparse
import collections
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ff4_events as E  # noqa: E402
import ff4snes as F4  # noqa: E402

PR = os.path.dirname(HERE)
AI_PATH = "Assets/GameAssets/Serial/Res/Battle/MonsterAI"
AI_DIR = os.path.join(E.GAME_DIR, "monster_ai", *AI_PATH.split("/"))
MASTER = os.path.join(E.GAME_DIR, "master", "Assets", "GameAssets", "Serial", "Data", "Master")
NOTHING, FIGHT = 226, 1                    # the PR AIs' idle act (Mist Dragon's mist turns) and the plain attack
# the shim takes the place of a script asset no vanilla monster uses: FF IV PR finds a monster's script through its
# AI group's key catalog, and an added key isn't in it (the battle waits for the script for good)
SHIM_ID, SHIM_NAME = 900, "sc_ai_008_dummy"
TABLES = {  # SNES address, count (terminated scripts) or (count, record size)
    "scripts": (0x0EE030, 254), "cond_scripts": (0x0EE600, 98), "actions": (0x0EE900, 254),
    "actions_moon": (0x0EB6C0, 89), "conds": (0x0EE700, (80, 4)), "cond_hp": (0x0EE000, (17, 2)),
}
# SNES status bits ("byte.bit": the unit's status bytes S1-S4 as the conditions read them, battle/ai_cond.asm) ->
# Last.Defaine.ConditionType names (the dialect resolves them; S4 bit 0, Critical, is read from HP instead)
STATUS = {"0.7": "UnableFight", "0.6": "Mineralization", "0.5": "Frog", "0.4": "Child", "0.3": "Pig", "0.2": "Silence",
          "0.1": "Blind", "0.0": "Poison",
          "1.7": "Curse", "1.6": "Leviteto", "1.5": "Paralysis", "1.4": "Sleep", "1.3": "Confusion", "1.2": "Bersak",
          "1.1": "SlowlyMineralization", "1.0": "SlowlyMineralization",
          "2.7": "MagneticForce", "2.6": "Stop", "2.5": "Mysteregg", "2.4": "Defend", "2.3": "Accumulate", "2.2": "Pair",
          "2.1": "Jump", "2.0": "Doom",
          "3.7": "Hide", "3.6": "Slip", "3.5": "Reflex", "3.3": "Blink", "3.2": "Blink", "3.1": "Protect"}


def tables(data, van):
    """{name: [bytes]} of the AI tables where the mod's code reads them."""
    out = {}
    for name, (addr, count) in TABLES.items():
        at = E.lorom(E.relocated(data, van, addr))
        if isinstance(count, tuple):
            n, size = count
            out[name] = [bytes(data[at + size * k:at + size * (k + 1)]) for k in range(n)]
        else:
            rows = []
            for _ in range(count):
                end = data.index(0xFF, at)
                rows.append(bytes(data[at:end + 1]))
                at = end + 1
            out[name] = rows
    return out


def attacks_of(t, script, moon=False):
    """The attack bytes (< 0xC0) and commands (0xC0-0xE7) a script's action scripts use."""
    out = set()
    s = t["scripts"][script] if script < len(t["scripts"]) else b"\xff"
    acts = t["actions_moon"] if moon else t["actions"]
    for k in range(1, len(s) - 1, 2):
        a = s[k]
        if a < len(acts):
            row = acts[a]
            i = 0
            while i < len(row) and row[i] != 0xFF:
                b = row[i]
                if b < 0xE8:
                    out.add(b)
                i += 2 if 0xE8 <= b <= 0xF9 else 1
    return out


def pr_scripts():
    """{PR monster id: set of abilities its vanilla PR AI acts with}."""
    import csv
    names = {r["id"]: r["script_name"] for r in csv.DictReader(open(os.path.join(MASTER, "monster_ai_script.csv"), encoding="utf-8"))}
    out = {}
    for r in csv.DictReader(open(os.path.join(MASTER, "monster.csv"), encoding="utf-8")):
        fn = os.path.join(AI_DIR, names.get(r["script_id"], "") + ".json")
        if not os.path.exists(fn):
            continue
        acts = set()
        for m in json.load(open(fn, encoding="utf-8"))["Mnemonics"]:
            if m["mnemonic"] in ("Act", "CounterAct", "CounterActByForAiTypeId", "CounterActByHit", "ActForTarget"):
                acts.update((m.get("operands") or {}).get("iValues") or [])
        out[int(r["id"])] = acts
    return out


def abilities(van=None, idm=None, verbose=False):
    """{SNES attack: PR ability}: the id map's spells, then votes from the vanilla PR AI scripts."""
    import ff4_idmap as M4
    idm = idm or M4.load()
    van = van or open(F4.vanilla_rom_path(), "rb").read()
    t = tables(van, van)
    out = {k: v for k, v in idm.spells.items()}
    prs = pr_scripts()
    votes = collections.defaultdict(collections.Counter)
    for m in F4.Game(van).monsters():
        pid = idm.monster(m.id)
        pr = prs.get(pid)
        if not pr:
            continue
        sn = attacks_of(t, m.props["script"]) | attacks_of(t, m.props["counter"])
        loose = {a for a in sn if a < 0xC0 and a not in out}
        cand = pr - set(out.values()) - {NOTHING, FIGHT}
        if len(loose) == 1 and len(cand) == 1:
            votes[next(iter(loose))][next(iter(cand))] += 2
        elif loose and cand:
            for a in loose:
                for c in cand:
                    votes[a][c] += 1.0 / len(cand)
    for a, c in votes.items():
        ab, n = c.most_common(1)[0]
        if n >= 1:
            out[a] = ab
    if verbose:
        print(f"[ff4_ai] {len(idm.spells)} attacks from the id map, {len(out) - len(idm.spells)} learned from the PR AIs")
    return out


def shim():
    """The PR script every SNES-run monster gets: one turn row and one counter row, each naming only the idle act
    (the PR's own pick if the host stands aside). The host knows its monsters by id (the package's ties), so the rows
    carry no marker. Checked in game (tools/ff4_vm_check.py --battle 3): this shape runs; a loop that jumps straight
    back to SyncAI, or an extra ExecMsg row, hung the battle."""
    # the shape of the game's own scripts (sc_ai_019_Toadgre's main loop): the jump goes back to the Nop before SyncAI
    rows = [("Nop", None, None, None), ("SyncAI", [7], None, None),
            ("StartTable", [0], None, None), ("Act", [NOTHING], None, None),
            ("CounterAct", [NOTHING], None, None), ("EndTable", None, None, None),
            ("JumpBattleAI", [0], None, None), ("Nop", None, None, None), ("Exit", None, None, None)]
    mn = []
    for k, (name, iv, rv, sv) in enumerate(rows):
        row = {"label": f"{k:04d}", "mnemonic": name}   # FF IV PR's own form: no rValues on Act rows, a comment each
        ops = {}
        if iv is not None:
            ops["iValues"] = iv
        if rv is not None:
            ops["rValues"] = rv
        if sv is not None:
            ops["sValues"] = sv
        if ops:
            row["operands"] = ops
        row["comment"] = ""
        mn.append(row)
    return {"Name": "BattleAI-monster-template", "Title": {"main": "SNES AI (kit host)"}, "EntryPoint": 0, "Count": 1,
            "Mnemonics": mn}


def package(mod, van, idm, line_key, chars=None):
    """(snes_ai.json dict, PR monster ids whose SNES AI the mod changed)."""
    t, vt = tables(mod, van), tables(van, van)
    mm, vm = F4.Game(mod).monsters(), F4.Game(van).monsters()
    changed, monsters = [], {}
    for m, v in zip(mm, vm):
        pid = idm.monster(m.id)
        if pid is None:
            continue
        s, c = m.props["script"], m.props["counter"]
        monsters[str(pid)] = [m.id, s, c]

        def body(tt, script):
            rows = tt["scripts"][script] if script < len(tt["scripts"]) else b""
            parts = [rows]
            for k in range(0, len(rows) - 1, 2):
                if rows[k] < len(tt["cond_scripts"]):
                    cs = tt["cond_scripts"][rows[k]]
                    parts.append(cs)
                    parts += [tt["conds"][x] for x in cs[:-1] if x < len(tt["conds"])]
                if rows[k + 1] < len(tt["actions"]):
                    parts.append(tt["actions"][rows[k + 1]])
            return b"|".join(parts)
        if body(t, s) != body(vt, v.props["script"]) or body(t, c) != body(vt, v.props["counter"]) or t["cond_hp"] != vt["cond_hp"]:
            changed.append(pid)
    ab = abilities(van, idm)
    dialect = {
        "scripts": [r.hex() for r in t["scripts"]], "cond_scripts": [r.hex() for r in t["cond_scripts"]],
        "conds": [r.hex() for r in t["conds"]], "cond_hp": [int.from_bytes(r, "little") for r in t["cond_hp"]],
        "actions": [r.hex() for r in t["actions"]], "actions_moon": [r.hex() for r in t["actions_moon"]],
        "monsters": monsters, "abilities": {str(k): v for k, v in sorted(ab.items())},
        "nothing": NOTHING, "fight": FIGHT, "status": dict(STATUS),
        "lines": {str(n): line_key(n) for n in range(256)},
        "characters": {str(k): v for k, v in (chars or {}).items()},
        "run": changed,
    }
    return {"version": 1, "game": "ff4", "dialect": dialect}, changed


def port(mod, van, idm, mm, name, log=print):
    """The AI step of port_ff4 (before the Magicite folder is written): the shim script and its master row, the changed
    monsters on it. Returns the snes_ai.json dict (written beside the port after: port_ff4.run)."""
    import port_ff4 as PF
    pkg, changed = package(mod, van, idm, lambda n: PF.dialogue_key(name, ("battle", n)),
                           chars={idm.character(k): k + 1 for k in range(F4.CHAR_COUNT) if idm.character(k) is not None})
    pkg["dialect"]["moon_maps"] = moon_maps()
    mm.asset("monster_ai", f"{AI_PATH}/{SHIM_NAME}.json",
             json.dumps(shim(), ensure_ascii=False, separators=(",", ":")), key=SHIM_NAME)   # compact, as the game's
    scripts = mm.table("monster_ai_script")
    if SHIM_ID not in scripts.rows:
        scripts.add({"script_name": SHIM_NAME}, id=SHIM_ID)
    mt = mm.table("monster")
    for pid in changed:
        if pid in mt.rows:
            mt.set(pid, "script_id", SHIM_ID)
    log(f"monster AI: {len(changed)} monsters run the mod's SNES scripts on the kit host ({SHIM_NAME}); "
        f"{len(pkg['dialect']['abilities'])} SNES attacks tied to PR abilities")
    return pkg


def moon_maps():
    """PR map ids where FF IV's battles read the moon action table (Cave Bahamut, the Lunar Subterrane and Core:
    SNES maps 256 + 0x5A-0x5C, 0x67-0x7E)."""
    al = E.alignment()
    snes = list(range(256 + 0x5A, 256 + 0x5D)) + list(range(256 + 0x67, 256 + 0x7F))
    return sorted({pid for m in snes for pid, *_ in al.get(m, [])})


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    import ff4_idmap as M4
    van = open(F4.vanilla_rom_path(), "rb").read()
    if a.rom == "abilities":
        ab = abilities(van, verbose=True)
        print(json.dumps({k: v for k, v in sorted(ab.items()) if k not in M4.load().spells}))
        return
    pkg, changed = package(open(a.rom, "rb").read(), van, M4.load(), lambda n: f"B{n}")
    print(f"[ff4_ai] {len(changed)} monsters with changed SNES AI: {changed[:40]}")
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(pkg, f)


if __name__ == "__main__":
    main()
