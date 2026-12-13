#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;

namespace PrKit.Ff5
{
    // FF V's SNES ATB as numbers: no game types, so the offline tests (PrKit.Tests) run them. The hooks that read
    // the game and ask these are OriginalAtb.cs, which carries the notice of the code this is ported from.
    //
    // The SNES counts a unit's wait to its turn down from 120 - Agility + Weight / 8 (1-255; Haste and Slow divide
    // it), and a gauge reads full at 127 of its 255. Turned around for the PR's gauge (0 empty, MaxATBGauge full):
    // a unit starts each wait part of the way up, or below empty when its wait is longer than a full gauge, and
    // every gauge then fills at the same rate. Haste and Slow change the wait, not the fill.
    public static class OriginalAtbRules
    {
        public const int WaitMin = 1, WaitMax = 255;
        public const int WaitBase = 120;
        public const int BackAttackWait = 60;     // the party's extra wait in a back attack
        public const int PreemptiveWait = 90;     // the surprised side's extra wait in a preemptive strike
        // the SNES's gauge (127 = full) in the PR's (MaxATBGauge = full)
        public const float GaugeScale = 100f / 127f;

        // the PR's item id of the weapon whose holder starts every battle with a full gauge (the Masamune)
        public static int FirstTurnWeapon = 66;

        public static int Clamp(int v, int lo, int hi) => v < lo ? lo : v > hi ? hi : v;

        // the SNES's wait (1-255, lower is sooner); timeMagnification: 2 Haste, 0.5 Slow, 1 neither
        public static int Wait(int agility, int weight, float timeMagnification, int penalty)
        {
            int w = Clamp(WaitBase - agility + weight / 8, WaitMin, WaitMax);
            if (timeMagnification > 0f) w = Clamp((int)(w / timeMagnification), WaitMin, WaitMax);
            return Clamp(w + penalty, WaitMin, WaitMax);
        }

        // the gauge a unit starts that wait at, -max..max (never exactly 0: the game reads 0 as "not set")
        public static float StartGauge(int wait, float maxGauge)
        {
            int g = WaitMax - wait - WaitMax / 2;
            float f = g * maxGauge / (WaitMax / 2);
            return f == 0f ? 0.01f : f;
        }

        // the extra wait a battle's opening gives: the party's in a back attack or the enemies' preemptive strike,
        // the monsters' in the party's preemptive strike
        public static int OpeningWait(bool backAttack, bool partyPreemptive, bool enemyPreemptive, bool character, bool monster)
        {
            if (backAttack) return character ? BackAttackWait : 0;
            if (partyPreemptive) return monster ? PreemptiveWait : 0;
            if (enemyPreemptive) return character ? PreemptiveWait : 0;
            return 0;
        }

        // every gauge's fill per second: the game's frame rate term x its ATB speed, in the PR's gauge
        public static float FillPerSecond(float updateFps, float atbSpeed) => updateFps * atbSpeed * GaugeScale;

        // seconds until a gauge is full at that fill (0: full already)
        public static float SecondsToTurn(float gauge, float maxGauge, float perSecond) =>
            gauge >= maxGauge || perSecond <= 0f ? 0f : (maxGauge - gauge) / perSecond;

        // Haste or Slow taking hold mid-wait: what's left of the wait scaled by the new magnification
        public static float Rescale(float gauge, float maxGauge, float timeMagnification)
        {
            if (gauge >= maxGauge || timeMagnification == 1f || timeMagnification <= 0f) return gauge;
            float left = (maxGauge - gauge) / timeMagnification;
            return Math.Clamp(maxGauge - left, -maxGauge, maxGauge);
        }

        // The pause at the start of a character's turn (the SNES's only use of its battle-speed setting), seconds, by
        // the PR's battle speed 0-4 (slowest to fastest)
        public static readonly float[] TurnDelay = { 4f, 2f, 1f, 0.5f, 0.25f };

        public static float Delay(int battleSpeed) => TurnDelay[Clamp(battleSpeed, 0, TurnDelay.Length - 1)];

        // the game's chant time for an act, by its first ability's id: the SNES's command waits (the chant counts down
        // at twice real time): Jump's take-off 1/3 s and air 2 2/3 s, Focus and Iainuki 2 s, Aim, Check, Scan, Recover,
        // Revive and Mimic 1/6 s
        public static readonly Dictionary<int, float> ChantTime = new Dictionary<int, float>
        {
            [13] = 2f / 3f, [607] = 16f / 3f, [821] = 4f, [20] = 4f,
            [22] = 1f / 3f, [25] = 1f / 3f, [26] = 1f / 3f, [33] = 1f / 3f, [34] = 1f / 3f, [44] = 1f / 3f,
        };

        // Sing: a song's stat rise every 2 (the PR's 3) of its counts; Haste and Slow speed or slow the count
        public const int SongCycle = 2;

        public static float SongExtra(float atbSpeed, float deltaTime, float timeMagnification) =>
            2f * atbSpeed * deltaTime * (timeMagnification - 1f);
    }
}
#endif
