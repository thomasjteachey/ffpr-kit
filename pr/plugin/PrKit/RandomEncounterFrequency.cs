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
        static MethodInfo step;
        static PropertyInfo encounterMonitor;
        static Harmony harmony;
        static bool? available;
        static bool stockCounter;
        static Func<float> current;

        public static bool Available => step != null && (available ??= ConfigureCounter());
        public static string Counter => !Available ? "unavailable" : stockCounter ? "stock" : "SNES";
        public static float Rate => current?.Invoke() ?? 1f;

        public static bool Apply(Harmony owner, Func<float> rate)
        {
            harmony = owner;
            current = rate;
            encounterMonitor = AccessTools.Property(typeof(FootMonitoring), "encountMonitor");
            var method = AccessTools.Method(typeof(FootMonitoring), "ImmediatelyBeforeMoveingAction");
            if (encounterMonitor == null || !Hooks.Patch(harmony, method, typeof(RandomEncounterFrequency),
                prefix: nameof(BeforeStep), priority: Priority.First, finalizer: nameof(AfterStep))) return false;
            step = method;
            return true;
        }

        static bool ConfigureCounter()
        {
            // PrKit is source-built into each port. Use the provider registered on
            // the field step, which can belong to a different plugin's assembly.
            var provider = Harmony.GetPatchInfo(step)?.Prefixes.Select(p => p.PatchMethod.DeclaringType)
                .FirstOrDefault(t => t?.FullName == "PrKit.Ff6.SnesEncounters");
            stockCounter = provider == null;
            if (stockCounter) return true;
            var rate = AccessTools.Method(provider, "RateHere");
            if (rate == null || rate.ReturnType != typeof(int)) return false;
            try
            {
                harmony.Patch(rate, postfix: new HarmonyMethod(typeof(RandomEncounterFrequency), nameof(ScaleSnesRate)));
                return true;
            }
            catch (Exception e)
            {
                Hooks.WarnOnce("SNES encounter frequency", e);
                return false;
            }
        }

        public static void ScaleSnesRate(ref int __result)
        {
            float rate = Rate;
            if (rate == 0f) __result = 0;
            else if (__result > 0) __result = Math.Max(1, (int)Math.Round(__result * rate));
        }

        public static void BeforeStep(FootMonitoring __instance, out (EncounterLot Lot, int Original, int Scaled, bool Disabled) __state)
        {
            __state = default;
            float rate = Rate;
            if (rate == 1f || !Available || !stockCounter) return;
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
