using System;
using System.Collections.Generic;

namespace PrKit.Ff6
{
    // How BattleCalcs composes policies on one calculator result. Hit types are the game's HitType values as ints, so
    // this file builds without the game's interop for the offline tests.
    public static class BattleCalcRules
    {
        public const int Keep = int.MinValue;   // an override that leaves the hit type alone
        public static int MaxValue = 9999;      // the cap on a damage or recovery number: the game's own, or a mod's (HitLimit)

        // HitType: Hit 0, Critical 1, Miss 2, Zero 3, Recovery 4, MPHit 5, MPRecovery 6, RecoveryCondition 7,
        // HpAbs 8, MpAbs 9, Golem 10. These carry a number that reaches HP or MP.
        public static bool Lands(int hitType) => hitType is 0 or 1 or 4 or 5 or 6 or 8 or 9;

        public struct Composed
        {
            public int Value, HitType;
            public bool Changed;
            public double Factor;
            public string Base, Override;
            public int[] AddConditions;   // condition ids the override adds to the result, or null
        }

        // Policies come in descending priority, ties in registration order. Each function receives the current value.
        //  1. base: the first answer replaces the native value;
        //  2. multipliers: every finite, non-negative factor joins one product, applied once and rounded half to even;
        //  3. override: the first answer sets the value, optionally the hit type, and conditions to add;
        //  4. clamp: only when a policy changed the value or hit type. The first answer gives the limits; otherwise a
        //     positive native value that still lands stays at least 1, and nothing goes past MaxValue.
        // A policy that throws abstains. A value every policy left alone is not written back.
        public static Composed Compose(int native, int nativeHit,
            IReadOnlyList<(string Name, Func<int, int?> Choose)> bases,
            IReadOnlyList<(string Name, Func<int, double?> Factor)> factors,
            IReadOnlyList<(string Name, Func<int, (int Value, int HitType, int[] AddConditions)?> Choose)> overrides,
            IReadOnlyList<(string Name, Func<int, (int Min, int Max)?> Limits)> clamps,
            Action<string, Exception> onError = null)
        {
            var c = new Composed { Value = native, HitType = nativeHit, Factor = 1.0 };
            int value = native;
            foreach (var (name, choose) in bases)
            {
                int? v = Try(name, () => choose(native), onError);
                if (v is not int b || b < 0) continue;
                c.Base = name;
                value = b;
                break;
            }
            foreach (var (name, factor) in factors)
            {
                double? f = Try(name, () => factor(value), onError);
                if (f is double x && x >= 0 && !double.IsInfinity(x) && !double.IsNaN(x)) c.Factor *= x;
            }
            if (c.Factor != 1.0) value = (int)Math.Round(Math.Min(value * c.Factor, int.MaxValue));
            int hit = nativeHit;
            foreach (var (name, choose) in overrides)
            {
                int current = value;
                var o = Try(name, () => choose(current), onError);
                if (o is not (int v, int h, var add) || v < 0) continue;
                c.Override = name;
                value = v;
                if (h != Keep) hit = h;
                if (add != null && add.Length > 0) c.AddConditions = add;
                break;
            }
            c.Changed = value != native || hit != nativeHit || c.AddConditions != null;
            if (c.Changed)
            {
                int min = native > 0 && Lands(hit) ? 1 : 0, max = MaxValue;
                foreach (var (name, limits) in clamps)
                {
                    int current = value;
                    var l = Try(name, () => limits(current), onError);
                    if (l is not (int lo, int hi) || lo < 0 || lo > hi) continue;
                    (min, max) = (lo, hi);
                    break;
                }
                value = Math.Clamp(value, min, max);
                c.Changed = value != native || hit != nativeHit || c.AddConditions != null;
            }
            c.Value = value;
            c.HitType = hit;
            return c;
        }

        static T? Try<T>(string name, Func<T?> f, Action<string, Exception> onError) where T : struct
        {
            try { return f(); }
            catch (Exception e) { onError?.Invoke(name, e); return null; }
        }
    }
}
