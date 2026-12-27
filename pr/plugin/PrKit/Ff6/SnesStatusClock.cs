using System;

namespace PrKit.Ff6
{
    [Flags]
    public enum SnesStatus
    {
        None = 0, Haste = 1, Slow = 2, Stop = 4, Poison = 8, Regen = 16, Sap = 32,
        Sleep = 64, Reflect = 128, Freeze = 256, Doom = 512,
    }

    // The SNES's status clock (vanilla FF6's; a mod doesn't change it), one per fighter. No game types,
    // so the offline tests (Wc.Tests) run it as the plugin does (SnesStatusTicks: the game's side).
    //  * C2/111B: battle time moves every 2 frames (NTSC 60.0988 Hz); each move C2/5A83 visits one of
    //    16 slots in turn: fighters 0-9 (party 0-3, monsters 4-9), so a fighter every 32 frames.
    //  * a visit adds $3ADD to the fighter's counter $3ADC: 64, Haste 84, Slow 32 (C2/09D2, Slow first);
    //    past 256 it makes a status step.
    //  * a step (C2/5AA3): a stopped fighter's only counts Stop down ($3AF1; at 0 Stop goes and the
    //    timers below count once, C2/5B06). Otherwise: Condemned counts down ($3B05, C2/5AB8: death as
    //    it reaches 1); then the tick flagged by an earlier step is sent (C2/5B4F: Poison's first;
    //    Regen's flag ticks Sap if the fighter has it, else Regen), unless a tick it sent hasn't landed
    //    yet; then the timers count (C2/5B06: Reflect $3F0C, Freeze $3F0D, Sleep $3CF9; each status goes
    //    at 0); then the step index $3AF0 (random at the battle's start, C2/2457) moves on and the
    //    8-step table at C2/5AEA flags Regen/Sap at 0 and 4, Poison at 2.
    //  * the timers start when a status is set (the on-set handlers, C2/46B0 table): Sleep 18 (C2/4634),
    //    Stop 18 (C2/467D), Reflect 26 (C2/4687), Freeze 34 (C2/4691); Condemned (C2/463F, then
    //    C2/09B4) from the attacker's level L: 81 - (L + random 0..L-1), or 20 past 60. A fighter's
    //    statuses at the battle's start (equipment, innate) are written directly: no timer.
    // So, normal speed: Regen/Sap every 512 frames (8.52 s), Poison every 1024 (17.04 s); a step
    // 128 frames (2.13 s): Sleep and Stop 38.3 s, Reflect 55.4, Freeze 72.4, Condemned 19-80 steps;
    // Haste x84/64, Slow x1/2; the battle speed setting has no part in it. Measured on the SNES
    // (vanilla ROM in the windowless harness, tools/snes_status_ticks.py, 2026-11-12): steps every
    // 128-131 frames, Regen and Sap 515-516, Poison 1031 (the engine's few lag frames); a jumping
    // character's ticks land in the air on time; a Stop of 18 steps holds every tick.
    // A mod's own per-fighter rules hook in per clock (none in vanilla, some mods; set each visit by
    // SnesStatusTicks.Configure): AddFilter, StepKind below. The offline tests: PrKit.Tests, Wc.Tests.
    public sealed class SnesStatusClock
    {
        public const double FramesPerSecond = 60.0988;
        public const double TickSeconds = 2 / FramesPerSecond;
        public const int Slots = 16, Fighters = 10, PartySlots = 4;
        // A mod whose SNES ROM changed these sets them before battle (Use(SnesClockRules.<mod>): each mod's
        // numbers read from its ROM, below); the defaults are vanilla's (some mods)
        public static int AddNormal = 64, AddHaste = 84, AddSlow = 32;
        public static string StepTable = "R-P-R---";   // C2/5AEA: $5B45 Regen, $5B3B Poison, $5AE8 nothing
        public static int SleepSteps = 18, StopSteps = 18, ReflectSteps = 26, FreezeSteps = 34;   // 0: no timer
        // Condemned's count (C2/09B4): e = (level, if added) + random 0..level-1; Base - e + Floor + 1, or
        // Floor once e passes Base
        public static int CondemnedBase = 60, CondemnedFloor = 20;
        public static bool CondemnedAddsLevel = true;

        public static void Use(SnesClockRules r)
        {
            AddNormal = r.AddNormal; AddHaste = r.AddHaste; AddSlow = r.AddSlow;
            StepTable = r.StepTable;
            SleepSteps = r.SleepSteps; StopSteps = r.StopSteps; ReflectSteps = r.ReflectSteps; FreezeSteps = r.FreezeSteps;
            CondemnedBase = r.CondemnedBase; CondemnedFloor = r.CondemnedFloor; CondemnedAddsLevel = r.CondemnedAddsLevel;
        }

        public int Counter, Step;
        public bool RegenFlag, PoisonFlag;
        public bool DueRegen, DueSap, DuePoison;
        public bool Waiting => DueRegen || DueSap || DuePoison;
        // the timers (0: none running); DoomLeft = steps to Condemned's end ($3B05 - 1; -1: not this
        // clock's: the game's own countdown)
        public int StopLeft, SleepLeft, ReflectLeft, FreezeLeft, DoomLeft = -1;
        public SnesStatus Expired;       // timers that ran out on this visit (the game takes the status off)
        public int DoomLevel = -1;       // the level of the last attacker that tried Condemned on this fighter
        public bool DoomSynced;          // the game's countdown has been set to DoomLeft

        // A mod's per-fighter rules (a mod's junctions; null by default, and then nothing changes):
        //  * AddFilter: this visit's add (64 / Haste 84 / Slow 32, or the mod's) -> the add used, kept to 0-255
        //    (the SNES's byte $3ADD): Time Font x1.25 / Time Sink x0.75 per net junction;
        //  * StepKind: at each status step that reaches the step table (not a stopped fighter's), after the
        //    tick is sent and the timers count, where the SNES reads the table (C2/5AD6: LDA $3AF0,X / AND #7):
        //    gets the clock and the table's kind for this step ('R' Regen/Sap, 'P' Poison, '-' none; the step
        //    index itself moves on as usual) and returns the kind to use, in place of the table's: 'P' (Miasma),
        //    'R' (Regenerator), so that tick goes out at the next step's send; or the mod does its own thing
        //    there and returns the kind unchanged (Juggernaut/Burst's battle level). Statuses is what this
        //    visit found.
        public Func<int, int> AddFilter;
        public Func<SnesStatusClock, char, char> StepKind;
        public SnesStatus Statuses => had;
        SnesStatus had;
        SnesStatus ended;                // timers that ran out on the last visit: the status is new if it is there again
        bool seen;

        // now: the statuses the fighter starts with (no timers); null: those of its first visit, which comes up to 32
        // frames later, so a Stop landing in between would count as one it started with and never end
        public SnesStatusClock(int step, SnesStatus? now = null)
        {
            Step = step & 0xFF;
            seen = now != null;
            had = now ?? SnesStatus.None;
        }

        // C2/09B4: Condemned's count from the attacker's level (C2/4B65: random 0..L-1)
        public static int CondemnedCount(int level, Random rng)
        {
            int l = Math.Clamp(level, 0, 255);
            int ee = (CondemnedAddsLevel ? l : 0) + (l > 0 ? rng.Next(l) : 0);
            return ee <= CondemnedBase ? CondemnedBase - ee + CondemnedFloor + 1 : CondemnedFloor;
        }

        // A visit (C2/5A97); true when it made a status step.
        public bool Visit(SnesStatus s, Random rng)
        {
            bool Has(SnesStatus f) => (s & f) != 0;
            had &= ~ended;
            ended = SnesStatus.None;
            var gained = seen ? s & ~had : SnesStatus.None;     // at the start or on arrival: no timers
            var lost = had & ~s;
            seen = true;
            had = s;
            if ((gained & SnesStatus.Stop) != 0) StopLeft = StopSteps;
            if ((gained & SnesStatus.Sleep) != 0) SleepLeft = SleepSteps;
            if ((gained & SnesStatus.Reflect) != 0) ReflectLeft = ReflectSteps;
            if ((gained & SnesStatus.Freeze) != 0) FreezeLeft = FreezeSteps;
            if ((gained & SnesStatus.Doom) != 0 && DoomLevel >= 0) { DoomLeft = CondemnedCount(DoomLevel, rng) - 1; DoomSynced = false; }
            DoomLevel = -1;     // a try that didn't land (the act is over by the next visit)
            if ((lost & SnesStatus.Stop) != 0) StopLeft = 0;
            if ((lost & SnesStatus.Sleep) != 0) SleepLeft = 0;
            if ((lost & SnesStatus.Reflect) != 0) ReflectLeft = 0;
            if ((lost & SnesStatus.Freeze) != 0) FreezeLeft = 0;
            if ((lost & SnesStatus.Doom) != 0) { DoomLeft = -1; DoomSynced = false; }
            // a tick whose status has gone lands on nothing (the SNES's queued action does nothing)
            if (DuePoison && !Has(SnesStatus.Poison)) DuePoison = false;
            if (DueRegen && !Has(SnesStatus.Regen)) DueRegen = false;
            if (DueSap && !Has(SnesStatus.Sap)) DueSap = false;

            int add = Has(SnesStatus.Slow) ? AddSlow : Has(SnesStatus.Haste) ? AddHaste : AddNormal;
            if (AddFilter != null) add = Math.Clamp(AddFilter(add), 0, 255);
            Counter += add;
            if (Counter < 256) return false;
            Counter -= 256;
            if (StopLeft > 0)
            {
                if (--StopLeft > 0) return true;
                End(SnesStatus.Stop);
                CountTimers();
                return true;
            }
            if (Has(SnesStatus.Stop)) return true;     // a Stop with no timer (there from the start) holds the clock
            if (DoomLeft > 0) DoomLeft--;
            if (!Waiting)
            {
                if (PoisonFlag)
                {
                    PoisonFlag = false;
                    if (Has(SnesStatus.Poison)) DuePoison = true;
                }
                else if (RegenFlag)
                {
                    RegenFlag = false;
                    if (Has(SnesStatus.Sap)) DueSap = true;
                    else if (Has(SnesStatus.Regen)) DueRegen = true;
                }
            }
            CountTimers();
            Step = (Step + 1) & 0xFF;
            char k = StepTable[Step & 7];
            if (StepKind != null) k = StepKind(this, k);
            if (k == 'R') RegenFlag = true;
            else if (k == 'P') PoisonFlag = true;
            return true;
        }

        void CountTimers()
        {
            if (ReflectLeft > 0 && --ReflectLeft == 0) End(SnesStatus.Reflect);
            if (FreezeLeft > 0 && --FreezeLeft == 0) End(SnesStatus.Freeze);
            if (SleepLeft > 0 && --SleepLeft == 0) End(SnesStatus.Sleep);
        }

        void End(SnesStatus status) { Expired |= status; ended |= status; }
    }

    // The 16-slot round of visits in real time (the battle's own clock: it waits while the game's does).
    public sealed class SnesStatusRound
    {
        double carry;
        public int Tick;

        // Moves the round on by `seconds`; visit(slot) for each fighter slot (0-9) visited.
        public void Advance(double seconds, Action<int> visit)
        {
            carry += Math.Max(0, seconds);
            while (carry >= SnesStatusClock.TickSeconds)
            {
                carry -= SnesStatusClock.TickSeconds;
                int slot = Tick++ & (SnesStatusClock.Slots - 1);
                if (slot < SnesStatusClock.Fighters) visit(slot);
            }
        }

        public void Reset() { carry = 0; Tick = 0; }
    }

    // Each mod's status clock, read from its SNES ROM (2026-12-04, the user: "make sure the tick timings
    // are in the pr shared kit and fixed across all mods"): the adds (C2/09D3: LDY Slow / Normal / Haste),
    // the 8-step table (C2/5AEA; a mod's moved to C2/5AD2, same pattern), the timers' starts (Sleep
    // C2/4634, Stop C2/467D, Reflect C2/4687, Freeze C2/4691) and Condemned's count (C2/09B4).
    //   vanilla, a mod version 1.4.3, a mod version 6.1.3: 32/64/84, R-P-R---, 18/18/26/34, 60+20 + level
    //   A mod version 3.0.7 and EX 2.0.6: Haste 96, Stop 9, the rest vanilla's
    //   A mod version 3.0: 60/75/90, RPR-RPR- ("double frequency of Regen and Poison"), Sleep 9, Stop 9,
    //     no Reflect timer (C2/4687 rewritten), Freeze 10, Condemned 30+10 without the level (NOPs at C2/09BB)
    // Normal speed: a step every 256/add visits of 32 frames: vanilla Regen/Sap 8.52 s and Poison 17.04 s;
    // A mod Regen/Sap 3.64 s and Poison 7.27 s (Haste x90/75, Slow x60/75).
    public sealed class SnesClockRules
    {
        public int AddNormal = 64, AddHaste = 84, AddSlow = 32;
        public string StepTable = "R-P-R---";
        public int SleepSteps = 18, StopSteps = 18, ReflectSteps = 26, FreezeSteps = 34;
        public int CondemnedBase = 60, CondemnedFloor = 20;
        public bool CondemnedAddsLevel = true;

        public static SnesClockRules Vanilla => new SnesClockRules();
        public static SnesClockRules BraveNewWorld => new SnesClockRules
        {
            AddNormal = 75, AddHaste = 90, AddSlow = 60, StepTable = "RPR-RPR-",
            SleepSteps = 9, StopSteps = 9, ReflectSteps = 0, FreezeSteps = 10,
            CondemnedBase = 30, CondemnedFloor = 10, CondemnedAddsLevel = false,
        };
    }
}
