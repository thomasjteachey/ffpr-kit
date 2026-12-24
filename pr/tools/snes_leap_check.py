"""Is Leap greyed in a formation on the SNES? Measured in the windowless harness (snes_harness.py) on a mod's ROM.
Written 2026-12-10 for a report that a mod's Stray Cat battle (formation 42: Cricket, Stray Cat, Beakor) greys Leap
in the port: prove what the SNES game does.

    python tools/snes_leap_check.py ROM FORMATION [FORMATION...] [--shots DIR]

New Game (the ROM is only read), A mashed and up held to the first battle. While on the field, every frame:
every character's commands ($1616 + 37 n, 4 bytes) are Fight / Rage / Leap / Item, its Magitek status
($1614 bit 3) cleared, and the next battle's formation ($11E0) is FORMATION. In battle, once character 0's menu is built,
the script reads its menu ($202E + 3 k: command, then the flags byte; bit 7 = greyed, as the battle menu's
builder sets it) and saves a screenshot of the open menu.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from snes_harness import Snes  # noqa: E402

RAGE, LEAP = 0x10, 0x11   # vanilla command ids
COMMANDS = (0x00, RAGE, LEAP, 0x01)   # Fight, Rage, Leap, Item
NAMES = {0x00: "Fight", 0x01: "Item", 0x02: "Magic", LEAP: "Leap", RAGE: "Rage", 0xFF: "-"}


def run(rom, formation, shot=None, frames=200000):
    s = Snes(rom)
    rd, wr = s.rd, s.wr
    try:
        while rd(0x1503) != 0xC1:                  # to the first battle (NMI jump bank C1)
            for ch in range(16):                   # every character (the first battle's are Terra, Biggs, Wedge)
                for i, c in enumerate(COMMANDS):
                    wr(0x1600 + 37 * ch + 0x16 + i, c)
                wr(0x1600 + 37 * ch + 0x14, rd(0x1600 + 37 * ch + 0x14) & ~0x08)
            wr(0x11E0, formation & 0xFF)
            wr(0x11E1, formation >> 8)
            k = s.frame % 40
            if k < 2:
                s.press("a")
            elif 10 <= k < 30 and (s.frame // 2000) % 2:
                s.press("up")
            else:
                s.release()
            s.run(1)
            if s.frame > frames:
                raise RuntimeError(f"no battle by frame {frames}")
        s.release()
        start = s.frame
        menu = None
        while s.frame - start < 3000:              # until the command menu holds character 0's commands
            s.run(1)
            m = [(rd(0x202E + 3 * k), rd(0x202F + 3 * k)) for k in range(4)]
            if [c for c, _ in m][:2] == [0x00, RAGE]:
                menu = m
                break
        if menu is None:
            m = [(rd(0x202E + 3 * k), rd(0x202F + 3 * k)) for k in range(12)]
            raise RuntimeError(f"character 0's menu never showed Fight/Rage/Leap/Item: menus {m}, "
                               f"formation {rd(0x11E0) | rd(0x11E1) << 8}, actors {[rd(0x1600 + 37 * i) for i in range(4)]}")
        s.run(240)                                 # the gauge fills, the menu opens
        menu = [(rd(0x202E + 3 * k), rd(0x202F + 3 * k)) for k in range(4)]
        if shot:
            s.screenshot(shot)
        return {"formation": formation, "loaded": rd(0x11E0) | rd(0x11E1) << 8,
                "menu": [(NAMES.get(c, hex(c)), "greyed" if f & 0x80 else "on", hex(f)) for c, f in menu],
                "flags_11E4": hex(rd(0x11E4))}
    finally:
        s.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("rom")
    ap.add_argument("formations", type=int, nargs="+")
    ap.add_argument("--shots")
    a = ap.parse_args()
    for f in a.formations:
        shot = os.path.join(a.shots, f"leap_f{f}.png") if a.shots else None
        if shot:
            os.makedirs(a.shots, exist_ok=True)
        print(run(a.rom, f, shot), shot or "")


if __name__ == "__main__":
    main()
