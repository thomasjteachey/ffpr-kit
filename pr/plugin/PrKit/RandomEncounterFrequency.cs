using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using HarmonyLib;
using Last.Entity.Field;
using Last.Map;

namespace PrKit
{
    // Adjust the stock field threshold or the SNES counter's positive per-step
    // increment. The game or port still owns eligibility, equipment and formation rolls.
    public static class RandomEncounterFrequency
    {
        // PrKit is source-built into each plugin, so the setting and the SNES counter can sit in different
        // assemblies: the rate is shared through the AppDomain (a Func<float>, a system type), and the SNES
        // counter (Ff6/SnesEncounters) marks itself active there and scales its own per-step increment.
        const string RateKey = "prkit.encounterFrequency.rate";
        const string SnesCounterKey = "prkit.encounterFrequency.snesCounter";
        static MethodInfo step;
        static PropertyInfo encounterMonitor;
        static Harmony owner;
        static Func<bool> everyStep;
        static bool counterChecked, snesCounter, forcingEncounter;

        static bool StockCounter => !FindSnesCounter();
        public static bool Available => step != null;
        public static string Counter => !Available ? "unavailable" : StockCounter ? "stock" : "SNES";
        public static float Rate
        {
            get
            {
                try { return AppDomain.CurrentDomain.GetData(RateKey) is Func<float> rate ? rate() : 1f; }
                catch (Exception e) { Hooks.WarnOnce("random encounter frequency rate", e); return 1f; }
            }
        }

        // The SNES counter's step rate with the setting applied (0 stops random battles).
        public static int ScaleSnesRate(int stepRate)
        {
            float rate = Rate;
            if (rate == 1f) return stepRate;
            if (rate == 0f) return 0;
            return stepRate > 0 ? Math.Max(1, (int)Math.Round(stepRate * rate)) : stepRate;
        }

        // called by a plugin that runs the SNES counter, so the stock threshold is left to it
        public static void MarkSnesCounter() => AppDomain.CurrentDomain.SetData(SnesCounterKey, true);

        // rate null: this caller leaves the rate to whoever sets it (another plugin's option)
        public static bool Apply(Harmony harmony, Func<float> rate, Func<bool> forceEveryStep = null)
        {
            owner = harmony;
            everyStep = forceEveryStep;
            if (rate != null) AppDomain.CurrentDomain.SetData(RateKey, rate);
            encounterMonitor = AccessTools.Property(typeof(FootMonitoring), "encountMonitor");
            var method = AccessTools.Method(typeof(FootMonitoring), "ImmediatelyBeforeMoveingAction");
            if (encounterMonitor == null || !Hooks.Patch(harmony, method, typeof(RandomEncounterFrequency),
                prefix: nameof(BeforeStep), priority: Priority.First, finalizer: nameof(AfterStep))) return false;
            step = method;
            if (everyStep != null)
                Hooks.Patch(harmony, AccessTools.Method(typeof(EncounterLot), "RandomFraction",
                    new[] { typeof(EncountTable), typeof(bool) }), typeof(RandomEncounterFrequency),
                    postfix: nameof(PickFormation));
            return true;
        }

        // Locate the counter in the port's assembly after all plugins have loaded.
        static bool FindSnesCounter()
        {
            if (counterChecked) return snesCounter;
            if (step == null || owner == null) return false;
            counterChecked = true;
            var provider = Harmony.GetPatchInfo(step)?.Prefixes.Select(p => p.PatchMethod.DeclaringType)
                .FirstOrDefault(t => t?.FullName == "PrKit.Ff6.SnesEncounters");
            snesCounter = AppDomain.CurrentDomain.GetData(SnesCounterKey) is true;
            if (provider == null) return snesCounter;

            // Older kit copies need help applying the multiplier to their per-step increments.
            if (!snesCounter)
            {
                var rateHere = AccessTools.Method(provider, "RateHere");
                snesCounter = rateHere?.ReturnType == typeof(int) && Hooks.Patch(owner, rateHere,
                    typeof(RandomEncounterFrequency), postfix: nameof(LegacyRate));
            }

            if (snesCounter && everyStep != null)
            {
                var rules = provider.Assembly.GetType("PrKit.Ff6.SnesEncounterRules");
                var advance = AccessTools.Method(rules ?? provider, "Advance");
                Hooks.Patch(owner, advance, typeof(RandomEncounterFrequency), postfix: nameof(EveryStepBattle));
            }
            return snesCounter;
        }

        public static void LegacyRate(ref int __result) => __result = ScaleSnesRate(__result);

        // Zero increments include safe tiles and encounter-blocking equipment.
        public static void EveryStepBattle(int __1, ref bool __result)
        {
            if (__1 > 0 && everyStep?.Invoke() == true) __result = true;
        }

        public static void PickFormation(EncountTable __0, ref int __result)
        {
            if (!forcingEncounter || __0 == null || (__result > 0 && __0.GetEncountData(__result) != null)) return;

            // Some native tables cover only part of the game's roll range. If the original
            // draw came up empty, choose a valid formation before the game caches the result.
            var fractions = __0.fractionDic;
            if (fractions == null) return;
            var formations = new List<(int Index, int CumulativeWeight)>();
            int total = 0;
            int previous = 0;
            foreach (var fraction in fractions)
            {
                int weight = fraction.Key - previous;
                previous = fraction.Key;
                if (weight <= 0 || __0.GetEncountData(fraction.Value) == null) continue;
                total += weight;
                formations.Add((fraction.Value, total));
            }
            if (total == 0) return;
            int roll = UnityEngine.Random.Range(0, total);
            foreach (var formation in formations)
            {
                if (roll >= formation.CumulativeWeight) continue;
                __result = formation.Index;
                return;
            }
        }

        public static void BeforeStep(FootMonitoring __instance, out (EncounterLot Lot, int Original, int Scaled, int SavedProgress, bool Disabled) __state)
        {
            __state = default;
            float rate = Rate;
            bool force = everyStep?.Invoke() == true;
            if (!Available) return;
            // Look for the SNES counter (and patch its Advance) on the first step, whatever the setting:
            // once its caller has run often, the JIT may inline that tiny method and a later patch is skipped.
            bool stock = StockCounter;
            if (rate == 1f && !force) return;
            forcingEncounter = force && rate != 0f;
            if (!stock) return;
            try
            {
                var lot = (encounterMonitor.GetValue(__instance) as Il2CppInterop.Runtime.InteropTypes.Il2CppObjectBase)
                    ?.TryCast<EncounterLot>();
                if (lot == null || (!force && !lot.Enable) || lot.IsReady()) return;
                if (rate == 0f)
                {
                    lot.SetEnable(false);
                    __state = (lot, 0, 0, 0, true);
                    return;
                }
                int original = lot.GetSubtractSteps();
                if (original <= 0) return;
                int scaled = force ? 1 : Math.Max(1, (int)Math.Round(original / rate));
                int progress = lot.GetMoveCount();
                // Every Step still needs the game to add progress on this step.
                lot.SetRestoreData(force ? 0 : progress, scaled);
                __state = (lot, original, scaled, force ? progress : 0, false);
            }
            catch (Exception e) { Hooks.WarnOnce("random encounter frequency", e); }
        }

        public static void AfterStep((EncounterLot Lot, int Original, int Scaled, int SavedProgress, bool Disabled) __state)
        {
            // Keep the progress made by the game's single step and any new threshold it
            // generated. The save always sees the game's unscaled threshold.
            forcingEncounter = false;
            var (lot, original, scaled, savedProgress, disabled) = __state;
            if (lot == null) return;
            try
            {
                if (disabled) lot.SetEnable(true);
                else if (lot.GetSubtractSteps() == scaled) lot.SetRestoreData(savedProgress + lot.GetMoveCount(), original);
            }
            catch (Exception e) { Hooks.WarnOnce("restore encounter threshold", e); }
        }
    }
}
