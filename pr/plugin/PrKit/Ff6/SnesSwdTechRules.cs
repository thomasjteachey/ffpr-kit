using System;

namespace PrKit.Ff6
{
    // SwdTech's charge on the SNES, game-free (the hooks: SnesSwdTech; offline tests: PrKit.Tests). SwdTech opens
    // a gauge (C1/7D80) 16 frames after the command is chosen; its counter steps on some frames, technique N
    // (index n = N - 1) is up while counter / 32 = n (wrapping after the last one known), and the pick sets the
    // command's wait ($322C, C2/067B) 2 frames later; the act is ready when the wait timer runs out
    // (SnesAtbRules.WaitSeconds). The step differs by ROM (bank C1, read from each; tools/snes_swdtech_charge.py
    // finds them by their bytes and times them in the windowless harness):
    //   vanilla (and mods that leave it alone): `LDA $0E : AND #$03 : BNE + : INC $7B82`: +1 every 4 frames
    //   a fast-SwdTech patch (0x17D87=0): +1 every frame
    //   a ROM hack that moved the code (0x17D1D) with `BNE +0` and the counter at $7B52: +1 every frame
    //   a randomizer's swdtechspeed option (C1/7D84): fast = the patch above; faster `LDA $7B82 : CLC :
    //                         ADC #$02 : STA $7B82`, no mask: +2 every frame; fastest ADC #$04: +4 every frame
    //   a ROM hack with a technique-count gauge: every 4 frames JSR C1/FFEA `LDA #$07 : CMP $36 : BCC +3 : LDA $36 : INC : + ADC $7B82`
    //                         ($36 = techs known, 1-8): +known + 2 (CMP's carry), all eight known +7 (the BCC skips
    //                         the INC). Its first step comes 18-20 frames after SwdTech (vanilla's 16), and its
    //                         wait timer stands still for 24 frames after the pick (nATB's hold after any command's pick,
    //                         the whole battle clock stopped: tools/snes_command_wait.py), then gains $3AC8 / 2 (C0/D990)
    //                         every other frame, or every frame under its Quickfill (no character's turn up).
    // Measured (tools/snes_swdtech_charge.py, Speed 33 unless noted; frames from SwdTech chosen to the act ready):
    //   vanilla 67 193 321 447 577 705 833 959; fast patch 67 99 131 161 195 227 259 289; moved-code hack ($40 wait) 223 253 285 .. 445;
    //   randomizer faster 67 83 99 113 131 147 163 177, fastest 67 75 83 89 99 107 115 121; technique-count gauge (Speed 30, $20 wait, all
    //   eight known) 132 148 168 182 206 218 240 256, under Quickfill 89 104 125 139 162 175 197 212.
    public static class SnesSwdTechRules
    {
        public const int Command = 12, FirstAbility = 124, Techniques = 8;
        public const int OpenFrames = 16, PickFrames = 2;      // the gauge opens 16 frames after SwdTech; the wait is set 2 after the pick

        public enum Gauge
        {
            Vanilla,       // +1 every 4 frames (vanilla, and any mod without the fast patch)
            EveryFrame,    // +1 every frame (the fast patch, moved-code hacks)
            TwoEveryFrame, // +2 every frame (a randomizer's swdtechspeed:faster)
            FourEveryFrame,// +4 every frame (a randomizer's swdtechspeed:fastest)
            ByTechsKnown,  // every 4 frames +known + 2, eight known +7 (a mod's technique-count gauge), and its wait timer
        }

        // the counter's add and how many frames apart, with `known` techniques (1-8)
        public static (int Add, int Every) Step(Gauge g, int known)
        {
            known = Math.Max(1, Math.Min(Techniques, known));
            switch (g)
            {
                case Gauge.EveryFrame: return (1, 1);
                case Gauge.TwoEveryFrame: return (2, 1);
                case Gauge.FourEveryFrame: return (4, 1);
                case Gauge.ByTechsKnown: return (known >= 8 ? 7 : known + 2, 4);
                default: return (1, 4);
            }
        }

        public const int KnownOpenFrames = 19, KnownWaitStill = 24;
        // vanilla's wait timer after a pick: the SNES's act was ready 48-51 frames after a $10 wait was set at Speed 33 and
        // 204-205 after $40 (the harness), where SnesAtbRules.WaitSeconds counts 52 and 208 (2 frames a move): 3 sooner
        public const int WaitEarly = 3;

        // frames from SwdTech chosen to the wait set, for technique index n (0-7): the gauge's first step comes
        // as it opens, technique n's at the step that brings the counter to 32 n
        public static int GaugeFrames(int n, Gauge g, int known)
        {
            var (add, every) = Step(g, known);
            int steps = n <= 0 ? 0 : (32 * n + add - 1) / add;
            return (g == Gauge.ByTechsKnown ? KnownOpenFrames : OpenFrames) + (steps <= 0 ? 0 : (steps - 1) * every) + PickFrames;
        }

        public const double Fps = SnesAtbRules.TicksPerSecond * 2;

        public static double GaugeSeconds(int n, Gauge g, int known) => GaugeFrames(n, g, known) / Fps;

        // the part of the charge that runs on real frames: the gauge (menu code), and a technique-count mod's still frames before its wait
        // timer moves (the same with Quickfill on or off: the harness, 2026-12-03)
        public static double RealSeconds(int n, Gauge g, int known) =>
            (GaugeFrames(n, g, known) + (g == Gauge.ByTechsKnown ? KnownWaitStill : 0)) / Fps;

        // the command's wait (`wait`: its $322C) on the battle clock: SnesAtbRules.WaitSeconds (a move every other
        // frame; SnesAtbRules holds such a mod's numbers), less WaitEarly but not for it, since its last move lands on the 2 N'th
        // frame after its still ones (C2/112C: its battle loop every other frame, every frame under Quickfill)
        public static double WaitSeconds(Gauge g, int wait, int speed, bool haste, bool slow)
        {
            if (wait <= 0) return 0;
            double s = SnesAtbRules.WaitSeconds(wait, speed, false, 0, haste, slow);
            return g == Gauge.ByTechsKnown ? s : s - WaitEarly / Fps;
        }

        // the whole charge: the gauge to technique n, then the command's wait; `quickfill`: a mod's battle clock at x2
        // (no character's turn up: EF/FBC8), which halves the wait only
        public static double ChargeSeconds(int n, Gauge g, int known, int wait, int speed, bool haste, bool slow, bool quickfill = false) =>
            RealSeconds(n, g, known) + WaitSeconds(g, wait, speed, haste, slow) / (quickfill ? 2 : 1);
    }
}
