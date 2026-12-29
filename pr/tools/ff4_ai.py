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
FLEE = 114                                 # the monsters' own retreat (attack 92): who uses it is gone
# the number of a boss's other picture (F0) -> the PR ability that shows it, from the vanilla scripts of both: the Mist Dragon as mist
# and back, the octopus with an arm less each time, Cagnazzo in the water and in his shell, Barbariccia's whirl, Rubicante's cape,
# Odin's raised sword, Leviathan under water, Asura's faces. The attack after which the SNES's animation puts the usual one back.
PICTURES = {0x00: 219, 0x01: 218, **{5 + k: 235 + k for k in range(7)}, 0x0D: 282, 0x10: 337, 0x11: 336, 0x12: 291, 0x13: 290, 0x14: 292,
            0x15: 317, 0x16: 318, 0x28: 330, 0x2B: 364, 0x2D: 368, 0x2E: 367, 0x35: 377, 0x36: 376, 0x37: 378, 0x74: 317}
PICTURES_AFTER = {0xA5: 366}
COMMANDS = {0xC5: 165, 0xC6: 166, 0xCE: 178}      # SNES battle commands a script gives: Dark, Jump, Kick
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

    def rows(table):
        with open(os.path.join(MASTER, table + ".csv"), encoding="utf-8") as f:
            return list(csv.DictReader(f))
    names = {r["id"]: r["script_name"] for r in rows("monster_ai_script")}
    out = {}
    for r in rows("monster"):
        fn = os.path.join(AI_DIR, names.get(r["script_id"], "") + ".json")
        if not os.path.exists(fn):
            continue
        acts = set()
        with open(fn, encoding="utf-8") as f:
            script = json.load(f)
        for m in script["Mnemonics"]:
            if m["mnemonic"] in ("Act", "CounterAct", "CounterActByForAiTypeId", "CounterActByHit", "ActForTarget"):
                acts.update((m.get("operands") or {}).get("iValues") or [])
        out[int(r["id"])] = acts
    return out


def users(game, monsters):
    """{(SNES attack, PR ability): (monsters that use both, their share of the monsters that use either)} over vanilla's
    monsters ({SNES monster: PR monster}): the SNES scripts beside the PR's own AI scripts."""
    t, prs = tables(game.data, game.data), pr_scripts()
    snes, pr = collections.defaultdict(set), collections.defaultdict(set)
    for m in game.monsters():
        pid = monsters.get(m.id)
        if not prs.get(pid):
            continue
        for a in attacks_of(t, m.props["script"]) | attacks_of(t, m.props["counter"]):
            if a < 0xC0:
                snes[a].add(pid)
        for a in prs[pid]:
            pr[a].add(pid)
    return {(a, b): (len(s & u), len(s & u) / len(s | u)) for a, s in snes.items() for b, u in pr.items() if s & u}


def abilities(van=None, idm=None, verbose=False):
    """{SNES attack: PR ability}: the id map's spells, then votes from the vanilla PR AI scripts."""
    import ff4_idmap as M4
    idm = idm or M4.load()
    if van is None:
        with open(F4.vanilla_rom_path(), "rb") as f:
            van = f.read()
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
    back to SyncAI hung the battle. ExecMsg, with these operands, stands after SyncAI in every script of the game that
    has an act with a line (all 47): it shows the line filed with the act and clears IsViewMes. Without it SyncAI is
    let through again and again in one frame, and the game hangs at the first line."""
    # the shape of the game's own scripts (sc_ai_019_Toadgre's main loop): the jump goes back to the Nop before SyncAI
    rows = [("Nop", None, None, None), ("SyncAI", [8], None, None), ("ExecMsg", [2, 0], [3], None),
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


def more(game, rows, species):
    """What the scripts need beside their own tables: the attacks' records, the numbers they give a monster, the songs, the
    kinds of creature, and how easily each monster runs from a stronger party (its defence rate; a boss never does)."""
    import ff4_battle as FB
    import ff4_song_map as SM
    return {
        "targeting": bytes(r[0] for r in FB.attack_records(game.data, game.rip)).hex(),
        "stats": [bytes((r["multiplier"], r["percent"], r["base"])).hex() for r in game.img.read("monsterAttackDefense")],
        "songs": {str(s): bgm for s, bgm in sorted(SM.load()[0].items())},
        "species": {str(bit): s for bit, s in sorted((species or {}).items())},
        "flees": {str(row): m.defense[1] for m in game.monsters() for row in rows(m.id) if not m.props["boss"] and m.defense[1]},
        "flee": FLEE, "commands": {str(c): a for c, a in COMMANDS.items()},
    }


def package(mod, van, idm, line_key, chars=None, port=None, species=None):
    """(snes_ai.json dict, PR monster ids whose SNES AI the mod changed). port: the porter, whose rows for the mod's own monsters
    and attacks count before the id map's; species: {creature bit: PR species}."""
    import ff4_battle as FB
    import ff4_helpers as HE
    t, vt = tables(mod, van), tables(van, van)
    game = F4.Game(mod)
    mm, vm = game.monsters(), F4.Game(van).monsters()
    changed, monsters = [], {}
    row_of = port.monster_row if port else idm.monster
    for m, v in zip(mm, vm):
        pid = row_of(m.id)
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
                parts += [tt[name][rows[k + 1]] for name in ("actions", "actions_moon") if rows[k + 1] < len(tt[name])]
            return b"|".join(parts)
        if body(t, s) != body(vt, v.props["script"]) or body(t, c) != body(vt, v.props["counter"]) or t["cond_hp"] != vt["cond_hp"]:
            changed.append(pid)
        egg = getattr(port, "eggs", {}).get(m.id)            # the same monster, met in its egg
        if egg:
            monsters[str(egg)] = monsters[str(pid)]
            changed += [egg] * (pid in changed)
    ab = abilities(van, idm)
    if port:
        ab.update({slot: port.spell_row(slot) for slot in range(0xC0) if port.spell_row(slot)})
    ab.update(HE.abilities(FB.attack_records(game.data, game.rip), ab, port))
    dialect = {
        "scripts": [r.hex() for r in t["scripts"]], "cond_scripts": [r.hex() for r in t["cond_scripts"]],
        "conds": [r.hex() for r in t["conds"]], "cond_hp": [int.from_bytes(r, "little") for r in t["cond_hp"]],
        "actions": [r.hex() for r in t["actions"]], "actions_moon": [r.hex() for r in t["actions_moon"]],
        "monsters": monsters, "abilities": {str(k): v for k, v in sorted(ab.items())},
        "scenes": sorted(HE.SHOWS), "scene_over": HE.GONE,
        "nothing": NOTHING, "fight": FIGHT, "status": dict(STATUS),
        "lines": {str(n): line_key(n) for n in range(256)},
        "characters": {str(k): v for k, v in (chars or {}).items()},
        "run": changed, "pictures": {str(n): a for n, a in PICTURES.items()},
        "pictures_after": {str(attack): a for attack, a in PICTURES_AFTER.items()}, **more(game, lambda i: [r for r in (row_of(i), getattr(port, "eggs", {}).get(i)) if r], species),
    }
    return {"version": 1, "game": "ff4", "dialect": dialect}, changed


def members(porter):
    """{member number: PR character}: whom a script means by a character (the low five bits of their record's first byte,
    which a member who comes back has anew: Kain is 2, then 15; ff4_party)."""
    return porter.party_members().characters() if porter is not None else {}


def flag_group(t, flags):
    """The monster_flag_group of exactly these flags."""
    have = {}
    for r in t.rows.values():
        have.setdefault(int(r["group_id"]), set()).add(int(r["monster_flag_id"]))
    for g, fs in sorted(have.items()):
        if fs == set(flags):
            return g
    if not flags:
        return 0
    g = max(have) + 1
    for f in sorted(flags):
        t.add({"group_id": g, "monster_flag_id": f})
    return g


def assign_scripts(mm, changed):
    """Only the SNES-controlled monsters lose the PR script's one-HP floor."""
    mt = mm.table("monster")
    groups = mm.table("monster_flag_group")
    floor = 18  # BattleConditionController.UpdateConditionHp restores a defeated monster to 1 HP
    flags = {}
    for r in groups.rows.values():
        flags.setdefault(int(r["group_id"]), set()).add(int(r["monster_flag_id"]))
    for pid in changed:
        if pid not in mt.rows:
            continue
        mt.set(pid, "script_id", SHIM_ID)
        old = flags.get(int(mt[pid]["monster_flag_group_id"]), set())
        if floor in old:
            # The original PR script is gone. Other monsters may still rely on that group's flags.
            mt.set(pid, "monster_flag_group_id", flag_group(groups, old - {floor}))


def port(mod, van, idm, mm, name, log=print, porter=None):
    """The AI step of port_ff4 (before the Magicite folder is written): the shim script and its master row, the changed
    monsters on it. Returns the snes_ai.json dict (written beside the port after: port_ff4.run)."""
    import ff4_battle as FB
    import port_ff4 as PF
    pkg, changed = package(mod, van, idm, lambda n: PF.dialogue_key(name, ("battle", n)),
                           chars=members(porter),
                           port=porter, species=porter and FB.species_of_bits(porter))
    pkg["dialect"]["moon_maps"] = moon_maps()
    mm.asset("monster_ai", f"{AI_PATH}/{SHIM_NAME}.json",
             json.dumps(shim(), ensure_ascii=False, separators=(",", ":")), key=SHIM_NAME)   # compact, as the game's
    scripts = mm.table("monster_ai_script")
    if SHIM_ID not in scripts.rows:
        scripts.add({"script_name": SHIM_NAME}, id=SHIM_ID)
    assign_scripts(mm, changed)
    log(f"monster AI: {len(changed)} monsters run the mod's SNES scripts on the kit host ({SHIM_NAME}); "
        f"{len(pkg['dialect']['abilities'])} SNES attacks tied to PR abilities")
    return pkg


def moon_maps():
    """The remaster's own rooms (a mod's have other numbers: port_ff4.write_ai) where FF IV's battles read the moon action table (Cave Bahamut, the Lunar Subterrane and Core:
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
