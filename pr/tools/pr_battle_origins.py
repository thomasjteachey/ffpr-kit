"""Where each line and forced act of the PR's battle scripts comes from in the SNES game (FF6).

The PR moved part of some monsters' AI into their fights' battle scripts (pr/vanilla/battle_script):
lines the SNES AI shows (its monster messages, F3, and its battle events, F7) and acts it makes
(system calls that make a monster act, e.g. the opening Doom of the monster in SNES slot 280). A port
that runs those monsters' own SNES scripts in the plugin gets the vanilla AI twice: the PR's copy plays
the vanilla lines beside the mod's and casts the vanilla ability by its id, i.e. whatever the mod put
in that ability slot, at the mod's monster's level and Magic. port_ai.drop_vanilla_ai_remnants removes
that copy, from this file's data.

Each battle script that some party uses, its ops with an SNES origin:
  line  Msg key -> ["event", e]: a battle dialogue (dialog_map's BATTLE + n) that SNES battle event e
                   shows (snes_battle_events), or ["message", n, m]: monster m's AI message n, matched
                   through the Japanese (the PR's ja text against the JP ROM's monster messages,
                   CF/E000, decoded with dialog_map's learned table), m one of the fight's monsters;
                   null: no origin found (left alone, reported)
  act   SysCall -> the monster whose act it makes (ACT_CALLS)
plus each fight monster's vanilla F7 events (the events its vanilla AI calls). No text is written: the
data is ids only, so a port made on a player's machine (no ROM) can read it.

    .venv/Scripts/python tools/pr_battle_origins.py      (writes data/pr_battle_origins_ff6.json)
"""
import collections
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import kitpath  # noqa: F401
except ImportError:
    pass

import prdata as P  # noqa: E402

OUT = os.path.join(P.ROOT, "data", "pr_battle_origins_ff6.json")
BATTLE_SCRIPTS = os.path.join(P.VANILLA, "battle_script", "Assets", "GameAssets", "Serial", "Res", "Battle", "BattleScript")
JP_MONSTER_PTRS, JP_MONSTER_BANK = 0x0FE000, 0x0F0000   # CF/E000 (the US ROM's CF/DFE0)
# PR system calls that make a fight's monster act in place of its vanilla AI (decompiled: tools/decomp/
# syscalls_all, Last.Interpreter.Instructions.SystemCall.Current; the name table, Current..cctor, doesn't
# decompile, so each name is paired with its method by hand): call -> method. Found by what queues an act:
# BattleActExection.SetBattleActData, or Current.InstanseActAbility. Calls that queue acts as part of a
# routine that decides who is on screen (ChadarnookSwich, CurlaxsBattle, TentacleBattle, Orthrus*,
# KingBehemahInBattle: it brings King Behemoth in) belong to port_ai's routine policy, not here.
ACT_CALLS = {
    "ネラパ死の宣告": "NerapaDoomAttack",        # the opening Doom on every party member, and the laugh
    "魔神のカウンター処理": "FiendCounterAttack",  # the statue's counterattack
    "敵バトル行動：ヒューリー": "BattleActFury",   # the forced Fury (SNES battle event 1F); no engine call of
                                               # its own: its controller waits for the act (a Nop alone stalls)
}


def jp_monster_messages(rom, table):
    """The JP ROM's 256 monster messages, decoded with dialog_map's table (one string each)."""
    import dialog_map as DM
    d = rom.data
    out = []
    for i in range(256):
        k = JP_MONSTER_BANK | d[JP_MONSTER_PTRS + 2 * i] | d[JP_MONSTER_PTRS + 2 * i + 1] << 8
        s, n = [], 0
        while d[k] != 0x00 and n < 400:
            c = d[k]
            k += 1
            n += 1
            if 0x1C <= c <= 0x1F:
                s.append(table.get(f"{c:02x}{d[k]:02x}", "□"))
                k += 1
            elif c in (0x01, 0x05, 0x10, 0x12, 0xFF):
                pass
            elif 0x02 <= c <= 0x0F:
                s.append(DM.NAME)
            else:
                s.append(table.get(f"{c:02x}", "□"))
        out.append("".join(s))
    return out


def build():
    import dialog_map as DM
    import ff6snes as S
    import snes_ai as A
    import snes_battle_events as E
    import port_ai as PA
    us = S.Rom(P.VANILLA_ROM)
    table = json.load(open(os.path.join(DM.OUT, "jp_table.json"), encoding="utf-8"))
    dmap = json.load(open(os.path.join(DM.OUT, "dialog_map.json"), encoding="utf-8"))
    jmsg = jp_monster_messages(S.Rom(DM.jp_rom_path()), table)
    ja = {k: DM.clean_ja(v) for k, v in DM.pr_lines("ja").items()}
    shows = E.shown_by(E.dialogues(us.data))
    bosses = PA.BossPolicy()
    by_script = collections.defaultdict(set)
    for (m, s), _ in bosses.script_parties.items():
        if 0 < m <= 384:
            by_script[s].add(m - 1)
    out, unknown = {}, 0
    for f in sorted(glob.glob(os.path.join(BATTLE_SCRIPTS, "*.json"))):
        name = os.path.basename(f)[:-5]
        mons = sorted(by_script.get(name, ()))
        if not mons:
            continue
        msgs, events = {}, {}
        for m in mons:
            main, counter = A.script(us, m)
            for op, a in main + counter:
                if op == "message":
                    msgs.setdefault(a[0], m)
                elif op == "event":
                    events.setdefault(m, set()).add(a[0])
        ops = []
        doc = json.load(open(f, encoding="utf-8"))
        for at, x in enumerate(doc["Mnemonics"]):
            sv = (x["operands"].get("sValues") or [""])[0]
            if x["mnemonic"] == "SysCall" and sv in ACT_CALLS:
                ops.append({"at": at, "call": sv, "act": ACT_CALLS[sv]})
            if x["mnemonic"] != "Msg" or not sv.startswith("E"):
                continue
            origin = None
            hit = dmap.get(sv)
            if hit and hit[0] >= DM.BATTLE and shows.get(hit[0] - DM.BATTLE):
                origin = ["event", sorted(shows[hit[0] - DM.BATTLE])]
            elif ja.get(sv):
                g = DM.grams(ja[sv])
                best = max(((len(g & DM.grams(jmsg[n])) / max(1, len(g)), n) for n in msgs), default=(0, None))
                if best[0] >= 0.7:
                    origin = ["message", best[1], msgs[best[1]]]
            ops.append({"at": at, "key": sv, "origin": origin})
        # a line with no match of its own takes its scene's origin when the scene's matched lines agree
        # (a long event's later turns, a message's last line that the PR split differently)
        found = collections.defaultdict(set)
        for o in ops:
            if o.get("origin"):
                found[DM.scene(o["key"])].add(json.dumps(o["origin"]))
        for o in ops:
            if "key" in o and o["origin"] is None and len(found.get(DM.scene(o["key"]), ())) == 1:
                o["origin"] = json.loads(next(iter(found[DM.scene(o["key"])])))
                o["by"] = "scene"
            unknown += "key" in o and o["origin"] is None
        if ops:
            out[name] = {"monsters": mons, "events": {str(m): sorted(e) for m, e in sorted(events.items())}, "ops": ops}
    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(out, fh, indent=1)
    lines = sum(1 for s in out.values() for o in s["ops"] if "key" in o)
    print(f"{OUT}: {len(out)} battle scripts, {lines} lines ({unknown} of unknown origin), "
          f"{sum(1 for s in out.values() for o in s['ops'] if 'act' in o)} acts")


if __name__ == "__main__":
    build()
