using System;
using HarmonyLib;
using Serial.FF6.Management;

namespace PrKit.Ff6
{
    public static class UmaroEquipment
    {
        public const int StatusId = 14;

        delegate byte OnlyAccessoryFn(IntPtr self, int characterStatusId, IntPtr method);
        static Func<bool> enabled;
        static bool installed, retried;

        public static string State { get; private set; } = "not applied";

        public static void Apply(Func<bool> isEnabled)
        {
            enabled = isEnabled;
            Install();
        }

        public static bool RetryWhenReady()
        {
            if (installed || retried || Serial.ProviderManager.Instance?.CharacterInfomationProvider == null)
                return false;
            retried = true;
            Install();
            return true;
        }

        static void Install()
        {
            // The provider calls this through its vtable. The original code is also used by battle
            // flag predicates, so a detour on the shared method body would change their answers.
            try
            {
                var method = AccessTools.Method(typeof(CharacterInfomationData), "IsChangeEquipmentOnlyAccessory",
                    new[] { typeof(int) });
                installed = Hooks.ReplaceVirtual<CharacterInfomationData>(method, (OnlyAccessoryFn)OnlyAccessory,
                    out var state, out _);
                State = state;
            }
            catch (Exception e)
            {
                State = "error: " + e.Message;
                Hooks.WarnOnce("UmaroEquipment.Install", e);
            }
        }

        static byte OnlyAccessory(IntPtr self, int characterStatusId, IntPtr method)
        {
            if (characterStatusId != StatusId) return 0;
            try { return enabled() ? (byte)0 : (byte)1; }
            catch (Exception e) { Hooks.WarnOnce("UmaroEquipment", e); return 1; }
        }
    }
}
