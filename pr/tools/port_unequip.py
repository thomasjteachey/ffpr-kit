"""The gear of whoever leaves goes back to the bag (FF VI).

Where a character leaves for good or for long, the SNES's event takes their gear off (8D <character>): Locke off to South
Figaro, Celes as Maria, everybody when the world ends. The remaster's scenes leave it on, so what they wore is out of the
party's reach until they are back. SCENES pairs each such command of the unmodified game with the remaster's scene; a mod
whose events still run the command there gets it into its copy of the script, as the kit's "KIT:unequip <character>"
(plugin/PrKit/Ff6/FieldEquip.cs, which the mod's plugin enables) or the game's own calls for the reserve and for everybody.

    port(out_dir, rom, log, others)     rom: a snes_events.Rom, None: the events are the unmodified game's. After the mod's own
                                scenes, before dialog_boxes.port. -> the files written, from out_dir on.
                                others: more folders of the mod's that are merged with out_dir: a scene one of them ships is
                                changed there (it is in their own asset lists already)
    game_files()                the game's scripts it reads (for a bundle that takes them from the player's game)

The "Unequip those who aren't in your party" people (SNES map 189, and in the airships) work in the remaster as they are.
"""
import json
import os

import event_layout
import port_chests as C
import pr_script as S
import prdata as P
import snes_events as E

KEYS = "unequip.json"                              # the asset list of the scripts changed here, a file per map folder
RESERVE, ALL = "控えメンバーの装備を外す", "全員の装備を外す"
JP = -0xA                                          # how far the Japanese game's events are from the American one's, up to there
# (where the scene's first 8D is in the event code, whose gear, the remaster's script, the line it comes after). RESERVE: each of the SNES's
# commands there asks first that the character isn't in the party
SCENES = [
    (0xABB8, RESERVE, "sc_e_0307_1", "E0307_01_383_a_12"),         # Zozo: Ramuh's tower, those who stay behind
    (0xB0DE, [6], "sc_e_0315", "E0315_00_112_a_22"),               # the opera: Celes becomes Maria
    (0xB41F, [6], "sc_e_0322", "E0322_00_112_a_02"),               # ... and again after a lost try
    (0xB41F, [6], "sc_e_0325", "E0322_00_112_a_02"),
    (0xB41F, [6], "sc_e_0327", "E0322_00_112_a_02"),
    (0xE3EF, [3], "sc_e_0594_2", "E0594_02_431_a_10"),             # the Floating Continent: Shadow holds the statues
    (0x4F51, ALL, "sc_e_0607_6", "E0607_01_119_a_01"),             # the world ends
    (0xFFBB, [1], "sc_e_0062_1", "E0062_01_067_a_45"),             # Locke off to South Figaro (Terra said no)
    (0x103EC, [1], "sc_e_0062_2", "E0062_01_067_a_45"),             # ... (she said yes)
    (0x1ECAE, [3], "sc_e_0540_1", "E0540_00_180_a_01"),             # Thamasa: Shadow after the fire
    (0x249D9, [0], "sc_e_0650", "E0650_00_212_a_01"),               # Mobliz: Terra against Humbaba
    (0x27E6A, [6], "sc_e_0402", "E0402_00_403_a_22"),               # the Magitek factory: Celes stays behind
    (0x29040, [11, 10, 2, 4, 5, 9], "sc_e_0504", "E0504_00_177_a_16"),      # Vector: those Gestahl keeps
]


def calls(who):
    """The script commands for whose gear comes off."""
    return [S.op("SysCall", s=[x]) for x in ([who] if isinstance(who, str) else [f"KIT:unequip {c + 1}" for c in who])]


def insert(sc, key, who):
    """Puts the commands after the line `key` of a script and the lines that go straight on from it (the window stays up from
    one to the next). False: no such line."""
    ms = sc["Mnemonics"]
    at = [n for n, m in enumerate(ms) if m["mnemonic"] == "Msg" and m["operands"]["sValues"][0] == key]
    if not at:
        return False
    for n in at:
        n += 1
        while ms[n]["mnemonic"] in ("Msg", "Select"):
            n += 1
        if ms[n].get("label"):
            return False
        S.hook(sc, n, f"unequip_{n}", calls(who))
    return True


def game_files():
    """The scenes' scripts, relative to prdata.VANILLA."""
    return sorted({os.path.relpath(S.path(name), P.VANILLA).replace("\\", "/") for _, _, name, _ in SCENES})


def port(out_dir, rom, log=print, others=()):
    """The scenes the ROM's events still run the command in. A script an earlier step changed is changed further."""
    akeys, registered, done, gone, wrote = C.asset_keys(), {}, [], [], []
    if rom is not None:
        event_layout.grow_code_ranges(rom)                          # (a mod's events go on in banks of their own)
    runs = {at for at, *_ in SCENES} if rom is None else \
        {off for (off, _), i in E.Program(rom).walk_all().code.items() if i.name == "char_unequip"}
    shift = max((0, JP), key=lambda by: sum(at + by in runs for at, *_ in SCENES))
    for at, who, name, key in SCENES:
        if at + shift not in runs:
            continue
        rel = os.path.relpath(S.path(name), P.VANILLA)
        home = next((d for d in others if os.path.exists(os.path.join(d, rel))), out_dir)
        mine = os.path.join(home, rel)
        with open(mine if os.path.exists(mine) else os.path.join(P.VANILLA, rel), encoding="utf-8") as f:
            sc = json.load(f)
        if any(str(s).startswith("KIT:unequip") or s in (RESERVE, ALL) for m in sc["Mnemonics"] if m["mnemonic"] == "SysCall" for s in m["operands"]["sValues"]):
            continue                                                # (the mod's own step did it)
        if not insert(sc, key, who):
            gone.append(name)                                       # (the mod's own scene stands there)
            continue
        S.save_path(sc, home, os.path.join(P.VANILLA, rel))
        done.append(name)
        if home != out_dir:
            continue
        group, value = rel.replace("\\", "/").split("/", 1)
        value = os.path.splitext(value)[0]
        registered.setdefault(group, {})[akeys[group, value]] = value
        wrote.append(rel.replace("\\", "/"))
    for group, kv in registered.items():
        folder = os.path.join(out_dir, group, "keys")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, KEYS), "w", encoding="utf-8") as fh:
            json.dump({"keys": list(kv), "values": list(kv.values())}, fh, indent=1)
        wrote.append(f"{group}/keys/{KEYS}")
    log(f"gear of those who leave: back to the bag in {len(done)} scenes" + (f"; not in {', '.join(gone)}: another scene there" if gone else ""))
    return wrote
