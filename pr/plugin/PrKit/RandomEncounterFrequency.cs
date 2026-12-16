using System;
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
        static bool legacyChecked, legacyCounter;

        static bool StockCounter => AppDomain.CurrentDomain.GetData(SnesCounterKey) is not true && !LegacySnesCounter();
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

        public static bool Apply(Harmony harmony, Func<float> rate)
        {
            owner = harmony;
            AppDomain.CurrentDomain.SetData(RateKey, rate);
            encounterMonitor = AccessTools.Property(typeof(FootMonitoring), "encountMonitor");
            var method = AccessTools.Method(typeof(FootMonitoring), "ImmediatelyBeforeMoveingAction");
            if (encounterMonitor == null || !Hooks.Patch(harmony, method, typeof(RandomEncounterFrequency),
                prefix: nameof(BeforeStep), priority: Priority.First, finalizer: nameof(AfterStep))) return false;
            step = method;
            return true;
        }

        // An SNES counter built before MarkSnesCounter (a mod on an older kit) doesn't scale itself: find it on
        // the field step and scale its RateHere. Looked up on the first step, after every plugin has loaded.
        static bool LegacySnesCounter()
        {
            if (legacyChecked) return legacyCounter;
            if (step == null || owner == null) return false;
            legacyChecked = true;
            var provider = Harmony.GetPatchInfo(step)?.Prefixes.Select(p => p.PatchMethod.DeclaringType)
                .FirstOrDefault(t => t?.FullName == "PrKit.Ff6.SnesEncounters");
            var rateHere = provider == null ? null : AccessTools.Method(provider, "RateHere");
            if (rateHere == null || rateHere.ReturnType != typeof(int)) return false;
            try
            {
                owner.Patch(rateHere, postfix: new HarmonyMethod(typeof(RandomEncounterFrequency), nameof(LegacyRate)));
                legacyCounter = true;
            }
            catch (Exception e) { Hooks.WarnOnce("SNES encounter frequency", e); }
            return legacyCounter;
        }

        public static void LegacyRate(ref int __result) => __result = ScaleSnesRate(__result);

        public static void BeforeStep(FootMonitoring __instance, out (EncounterLot Lot, int Original, int Scaled, bool Disabled) __state)
        {
            __state = default;
            float rate = Rate;
            if (rate == 1f || !Available || !StockCounter) return;
            try
            {
                var lot = (encounterMonitor.GetValue(__instance) as Il2CppInterop.Runtime.InteropTypes.Il2CppObjectBase)
                    ?.TryCast<EncounterLot>();
                if (lot == null || !lot.Enable || lot.IsReady()) return;
                if (rate == 0f)
                {
                    lot.SetEnable(false);
                    __state = (lot, 0, 0, true);
                    return;
                }
                int original = lot.GetSubtractSteps();
                if (original <= 0) return;
                int scaled = Math.Max(1, (int)Math.Round(original / rate));
                lot.SetRestoreData(lot.GetMoveCount(), scaled);
                __state = (lot, original, scaled, false);
            }
            catch (Exception e) { Hooks.WarnOnce("random encounter frequency", e); }
        }

        public static void AfterStep((EncounterLot Lot, int Original, int Scaled, bool Disabled) __state)
        {
            // Keep the progress made by the game's single step and any new threshold it
            // generated. The save always sees the game's unscaled threshold.
            var (lot, original, scaled, disabled) = __state;
            if (lot == null) return;
            try
            {
                if (disabled) lot.SetEnable(true);
                else if (lot.GetSubtractSteps() == scaled) lot.SetRestoreData(lot.GetMoveCount(), original);
            }
            catch (Exception e) { Hooks.WarnOnce("restore encounter threshold", e); }
        }
    }
}
