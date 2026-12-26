"""When a chosen command's wait timer starts on the SNES, per command, measured in the windowless harness
(snes_harness.py). Written 2026-12-03 for a mod whose wait timer stood still 24 frames after a SwdTech pick
(tools/snes_swdtech_charge.py): is it every command's?

    python tools/snes_command_wait.py [ROM] [--slot-taken] [--json]

Like snes_swdtech_charge.py: New Game (the ROM is only read), A mashed and up held to the first battle; in
battle the monsters held with Stop and full HP, the other party members' gauges held at 0. Before the
battle slot 0's character knows every spell and the inventory's first slot is 99 of item $E8 (a Tonic/Potion);
in battle MP is kept full. Each turn slot 0's commands are all one command, A is pressed every 4 frames
until the pick sets the command's wait ($322C, C2/067B), and from then on the script records each frame's
wait timer ($3AB4, gaining $3AC8 / 2 a move: C2/1193), the battle loop's holds ($2F41 menu, $3A8F a mod's
nATB animation count; C2/1124 `LDA $2F41 : ORA $3A8F` in that mod, `AND` in vanilla) until the act is ready
($322C back to $FF/$FE). `still` = frames after the wait was set before the timer's first gain.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prdata as P  # noqa: E402
from snes_harness import Snes  # noqa: E402

NAMES = {0x00: "Fight", 0x01: "Item", 0x02: "Magic", 0x07: "SwdTech", 0x08: "Throw", 0x09: "Tools"}
ORDER = [0x00, 0x00, 0x01, 0x02, 0x00, 0x01, 0x02]   # the first turn a warm-up


def run(rom, order=ORDER, slot_taken=False, frames=40000):
    s = Snes(rom)
    rd, rd16, wr = s.rd, s.rd16, s.wr

    def wr16(a, v):
        wr(a, v & 0xFF)
        wr(a + 1, v >> 8 & 0xFF)
    try:
        while rd(0x1503) != 0xC1:              # to the first battle (NMI jump bank C1)
            for i in range(54):                  # character 0 (Terra) knows every spell
                wr(0x1A6E + i, 0xFF)
            wr(0x1869, 0xE8)
            wr(0x1969, 99)
            k = s.frame % 40
            if k < 2:
                s.press("a")
            elif 10 <= k < 30 and (s.frame // 2000) % 2:
                s.press("up")
            else:
                s.release()
            s.run(1)
            if s.frame > 200000:
                raise RuntimeError("no battle by frame 200000")
        s.release()
        while not rd(0x3AA0) & 1:
            s.run(1)
        s.run(240)
        monsters = [x for x in range(8, 20, 2) if rd(0x3AA0 + x) & 1]
        out = {"rom": os.path.basename(rom), "speed": rd(0x3B19), "atb": rd16(0x3AC8), "turns": []}
        k, state, t_set, t_turn, last_w = 0, "menu", None, s.frame, rd(0x322C)
        trace, gains, last_t = [], [], 0

        def set_cmd(c):
            for i in range(4):
                wr(0x202E + 3 * i, c)
                wr(0x202F + 3 * i, 0)
        set_cmd(order[0])
        for _ in range(frames):
            for x in monsters:
                wr(0x3EF8 + x, rd(0x3EF8 + x) | 0x10)
                wr(0x3AF1 + x, 0x12)
                wr16(0x3BF4 + x, 20000)
            for x in (2, 4, 6):
                wr16(0x3218 + x, 0)
            wr16(0x3BF4, rd16(0x3C1C))
            wr16(0x3C08, rd16(0x3C30))           # MP full
            if slot_taken:
                wr(0x4002, 0x01 if state == "wait" else 0xFF)
            if state == "menu":
                s.press("a") if s.frame % 4 < 2 else s.release()
            else:
                s.release()
            s.run(1)
            w = rd(0x322C)
            if state == "wait":
                t = rd16(0x3AB4)
                f = s.frame - t_set
                trace.append((f, t, rd(0x2F41), rd(0x3A8F), rd(0x7BC2)))
                if t != last_t:
                    gains.append((f, (t - last_t) & 0xFFFF))
                last_t = t
            if w != last_w:
                if state == "menu" and w not in (0xFF, 0xFE):
                    state, t_set, trace, gains, last_t = "wait", s.frame, [], [], rd16(0x3AB4)
                    hold0 = (rd(0x2F41), rd(0x3A8F))
                elif state == "wait" and w in (0xFF, 0xFE):
                    still = gains[0][0] - 1 if gains else None
                    holds = sorted({(a, b) for f, _, a, b, _ in trace if not gains or f < gains[0][0]})
                    rec = {"command": NAMES.get(order[k], hex(order[k])), "act_wait": last_w,
                           "menu_frames": t_set - t_turn, "wait_frames": s.frame - t_set, "still": still,
                           "first_gain": gains[0] if gains else None, "gains": len(gains),
                           "gain_values": sorted({g for _, g in gains}),
                           "apart": sorted({b[0] - a[0] for a, b in zip(gains, gains[1:])}),
                           "hold_at_set": hold0, "holds_while_still": holds,
                           "still_trace": [x for x in trace if not gains or x[0] <= gains[0][0]]}
                    if k > 0:
                        out["turns"].append(rec)
                    k += 1
                    if k >= len(order):
                        break
                    state, rest_until = "rest", s.frame + 120
            if state == "rest" and s.frame >= rest_until:
                set_cmd(order[k])
                state, t_turn = "menu", s.frame
            last_w = w
        return out
    finally:
        s.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("rom", nargs="?", default=P.VANILLA_ROM)
    ap.add_argument("--slot-taken", action="store_true", help="a menu slot held during the wait (a mod without Quickfill)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--trace", action="store_true", help="the still frames' (frame, timer, $2F41, $3A8F, $7BC2)")
    a = ap.parse_args()
    r = run(a.rom, slot_taken=a.slot_taken)
    if a.json:
        print(json.dumps(r, indent=1))
        return
    print(f"{r['rom']}: Speed {r['speed']}, $3AC8 {r['atb']}")
    for t in r["turns"]:
        print(f"  {t['command']:8} wait ${t['act_wait']:02X}: ready {t['wait_frames']} frames after the wait was set; "
              f"timer still {t['still']} frames, then {t['gains']} gains {t['gain_values']} {t['apart']} frames apart; "
              f"holds ($2F41,$3A8F) at set {t['hold_at_set']}, while still {t['holds_while_still']}")
        if a.trace:
            print("    " + " ".join(f"{f}:{h:02X}/{n:02X}/{m:02X}" for f, _, h, n, m in t["still_trace"]))


if __name__ == "__main__":
    main()
