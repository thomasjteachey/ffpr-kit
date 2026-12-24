"""SwdTech's charge per technique on the SNES, measured in the windowless harness (snes_harness.py),
for the port's Bushido (a mod's bushido_charge test; players, 2026-12-03: "swdtek 7 though is much
slower" in the PR port than on the SNES with the fast-SwdTech patch).

    python tools/snes_swdtech_charge.py [ROM] [--json]

The gauge (C1/7D80): `LDA $0E : AND #mask : BNE + : INC $7B82`; technique = $7B82 / 32 (wraps after
the last one known, $2020 + 1). The mask is $03 in vanilla (a step every 4 frames), $00 with the fast-SwdTech patch
(swdtechs.py enable_fast_swdtech, ROM 0x17D87: every frame). Each mod's ROM steps it its own way (RULES
below, found by their bytes; the kit's PrKit/Ff6/SnesSwdTechRules.cs models them and PrKit.Tests holds the
model to the frames measured here). After the pick, the act waits the SwdTech command's $322C (C2/067B) on
the wait timer ($3AB4 gaining $3AC8 / 2, C2/1193); the timer's gains are listed per technique.

New Game (the ROM is only read), A mashed and up held until the first battle; then in battle RAM:
monsters held with Stop and full HP, the other party members' gauges held at 0, slot 0's first
command SwdTech ($07), all eight techniques known ($1CF7 = FF before the battle). For techniques 1-8:
A on the command menu, the gauge's first step, A once $7B82 / 32 reaches the technique, then the frame
the wait is set ($322C = $10) and the frame it's ready (C2/11B2: $322C back to $FF/$FE).
Charge = ready - the A press that opened the gauge (SwdTech chosen on the command menu): the soonest a
player can have technique N.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prdata as P  # noqa: E402
from snes_harness import Snes  # noqa: E402

FPS = 60.0988
TRACE = int(os.environ.get("SWD_TRACE") or 0)   # state changes to stderr (2: and the presses)
MASK = 0x17D87          # the gauge's frame mask (ROM offset)

# The gauge's step in each mod's ROM (bank C1, by byte pattern; the kit's PrKit.Ff6.SnesSwdTech models them):
#   vanilla / mods that leave it alone: `LDA $0E : AND #mask : BNE +3 : INC $7B82` (mask $03; fast patch $00)
#   a ROM hack that moved the code (to 0x17D1D): `... AND #$03 : BNE +0 : INC $7B52`: +1 every frame on $7B52
#   a randomizer, by the seed's swdtechspeed (patches.change_swdtech_speed at C1/7D84): fast = the fast patch's,
#     faster `LDA $7B82 : CLC : ADC #$02 : STA $7B82 : BRA +1` (no mask): +2 every frame, fastest ADC #$04: +4
#   a ROM hack with a technique-count gauge: `AND #$03 : BNE +3 : JSR $FFEA` = `LDA #$07 : CMP $36 : BCC + : LDA $36 : + INC : ADC $7B82 :
#     STA $7B82` ($36 = techs known, 1-8): every 4 frames +known + 2 (7 known: 9), all 8 known: +8
RULES = [
    ("moved", bytes.fromhex("A50E2903D000EE527B"), 0x7B52, "+1 every frame ($7B52)"),
    ("faster", bytes.fromhex("AD827B1869028D827B"), 0x7B82, "+2 every frame"),
    ("fastest", bytes.fromhex("AD827B1869048D827B"), 0x7B82, "+4 every frame"),
    ("techs-known", bytes.fromhex("A50E2903D00320EAFF"), 0x7B82, "every 4 frames +known+2 (8 known: +8)"),
    ("fast", bytes.fromhex("A50E2900D003EE827B"), 0x7B82, "+1 every frame"),
    ("vanilla", bytes.fromhex("A50E2903D003EE827B"), 0x7B82, "+1 every 4 frames"),
]


def gauge_rule(rom):
    with open(rom, "rb") as f:
        d = f.read()
    for name, pat, counter, what in RULES:
        if d.find(pat, 0x10000, 0x20000) >= 0:
            return name, counter, what
    raise RuntimeError(f"{os.path.basename(rom)}: no SwdTech gauge code known")


def run(rom, frames=60000, slot_taken=False):
    """slot_taken: a battle-menu slot ($4002) held taken while the wait runs, so the mod's Quickfill (EF/FBC8: the battle
    loop every frame while $4001-$4004 are all $FF) stays off, as when another character's turn is up."""
    s = Snes(rom)
    rd, rd16, wr = s.rd, s.rd16, s.wr

    def wr16(a, v):
        wr(a, v & 0xFF)
        wr(a + 1, v >> 8 & 0xFF)
    rule, CTR, what = gauge_rule(rom)
    try:
        while rd(0x1503) != 0xC1:              # to the first battle (NMI jump bank C1)
            wr(0x1CF7, 0xFF)                     # every SwdTech known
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
        for i in range(4):                       # slot 0's commands: all SwdTech (the randomizer mod shuffles the menu's cursor)
            wr(0x202E + 3 * i, 0x07)
            wr(0x202F + 3 * i, 0)
        out = {"rom": os.path.basename(rom), "rule": rule, "gauge": what, "known": rd(0x2020), "speed": rd(0x3B19),
               "atb": rd16(0x3AC8), "techs": []}
        order = [1, 1, 2, 3, 4, 5, 6, 7, 8]   # the first turn a warm-up (its wait timer reads oddly)
        k, tech, state, t_open, t_step, t_pick, t_set, c_step, t_inc = 0, 1, "menu", None, None, None, None, None, None
        last_c, last_w, last_state = rd(CTR), rd(0x322C), state
        for _ in range(frames):
            for x in monsters:
                wr(0x3EF8 + x, rd(0x3EF8 + x) | 0x10)
                wr(0x3AF1 + x, 0x12)
                wr16(0x3BF4 + x, 20000)
            for x in (2, 4, 6):
                wr16(0x3218 + x, 0)
            wr16(0x3BF4, rd16(0x3C1C))
            if slot_taken:
                wr(0x4002, 0x01 if state == "wait" else 0xFF)
            press = False
            if state == "menu":                  # A every 24 frames until the gauge moves
                press = s.frame % 24 < 2
            elif state == "gauge" and t_inc is not None and rd(CTR) >> 5 == tech - 1:
                press = True
                state, t_pick = "picked", s.frame
            s.press("a") if press else s.release()
            if state == "menu" and press and s.frame % 24 == 0:
                t_open = s.frame                 # the press that opens the gauge (its first frame)
            s.run(1)
            c, w = rd(CTR), rd(0x322C)
            if state == "wait":                  # the wait timer's gains (C2/1193: $3AB4 += its add a move)
                t = rd16(0x3AB4)
                if t != last_t:
                    gains.append((s.frame - t_set, (t - last_t) & 0xFFFF))
                last_t = t
            if state == "menu" and c != last_c:
                state, t_step, c_step, t_inc = "gauge", s.frame, c, None
                s.release()
            elif state == "gauge" and t_inc is None and c != last_c:
                t_inc = s.frame                  # the gauge's first step up
            if w != last_w:
                if w not in (0xFF, 0xFE) and state == "picked":
                    t_set, state = s.frame, "wait"
                    gains, last_t = [], rd16(0x3AB4)
                elif w in (0xFF, 0xFE) and state == "wait":
                    start = t_open
                    rec = {"tech": tech, "a_press": start, "gauge_reset": t_step, "first_step": t_inc,
                           "picked": t_pick, "wait_set": t_set, "ready": s.frame,
                           "gauge_frames": t_pick - start, "wait_frames": s.frame - t_set,
                           "charge_frames": s.frame - start, "charge_s": round((s.frame - start) / FPS, 3),
                           "first_count": c_step, "act_wait": last_w, "timer_gains": gains}
                    if k > 0:
                        out["techs"].append(rec)
                    k += 1
                    state = "rest"
                    rest_until = s.frame + 90
                    if k >= len(order):
                        break
                    tech = order[k]
            if state == "rest" and s.frame >= rest_until:
                state, t_step = "menu", None
            if TRACE and (state != last_state or w != last_w or c != last_c or (TRACE > 1 and press)):
                print(f"  [{s.frame}] {state} counter {c} wait ${w:02X} press {press} menu ${rd(0x7BC2):02X}", file=sys.stderr)
            last_c, last_w, last_state = c, w, state
        return out
    finally:
        s.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("rom", nargs="?", default=P.VANILLA_ROM)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--slot-taken", action="store_true", help="a menu slot held during the wait (a mod without Quickfill)")
    a = ap.parse_args()
    r = run(a.rom, slot_taken=a.slot_taken)
    if a.json:
        print(json.dumps(r, indent=1))
        return
    print(f"{r['rom']}: gauge {r['rule']} ({r['gauge']}), techs known index {r['known']}, "
          f"Speed {r['speed']}, $3AC8 {r['atb']}")
    for t in r["techs"]:
        print(f"  tech {t['tech']}: gauge {t['gauge_frames']} frames, wait {t['wait_frames']} (${t['act_wait']:02X}), "
              f"first step +{t['first_step'] - t['a_press']}, charge {t['charge_frames']} frames = {t['charge_s']:.2f} s (first count {t['first_count']})")
        g = t["timer_gains"]
        if g:
            print(f"    wait timer: {len(g)} gains {sorted(set(x for _, x in g))}, frames apart {sorted(set(b[0] - a[0] for a, b in zip(g, g[1:])))}, "
                  f"the first {g[0][0]} and the last {g[-1][0]} frames after the wait was set")


if __name__ == "__main__":
    main()
