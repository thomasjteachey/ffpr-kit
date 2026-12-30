using System;
using HarmonyLib;
using Last.Interpreter;

namespace PrKit
{
    public static partial class Kit
    {
        static partial void InitGame()
        {
            if (!Game.Is(PrGame.FF6)) return;
            try { Ff6.ChoicePrompts.Install(); }
            catch (Exception e) { Hooks.WarnOnce("choice prompts", e); }
        }
    }
}

namespace PrKit.Ff6
{
    // Several field scripts print a question twice. The Msg immediately before Select
    // displays the choices with the question, so only the earlier Msg should be skipped.
    internal static class ChoicePrompts
    {
        const string Owner = "prkit.ff6.choice-prompts";

        internal static void Install()
        {
            // Plugins compile separate copies of the kit. Install once, before message observers.
            var domain = AppDomain.CurrentDomain;
            if (domain.GetData(Owner) != null) return;
            if (Hooks.Patch(new Harmony(Owner), typeof(Last.Interpreter.Instructions.Message), "Msg",
                            typeof(ChoicePrompts), prefix: nameof(BeforeMessage), priority: Priority.First))
                domain.SetData(Owner, Kit.ModName);
        }

        internal static bool Repeated(string first, string second, string following) =>
            following == "Select" && first == second && first is
                "S9999_999_a_04" or "S9998_999_a_01" or "E0077_00_048_c_01" or
                "E0218_00_375_a_01" or "E0474_00_999_a_25" or "E0781_00_020_a_01" or "S0012_999_a_01";

        public static bool BeforeMessage(Core __0, ref int __result)
        {
            try
            {
                if (__0?.type != 1 || __0.GetNextMnemonic() != "Msg") return true;
                var lines = __0.mnemonics;
                int at = __0.programCounter.currentAddress;
                if (lines == null || at < 0 || at + 2 >= lines.Length ||
                    lines[at]?.Pointer != __0.currentInstruction?.Pointer) return true;
                var next = lines[at + 1];
                if (next?.mnemonic != "Msg" || __0.op?.sValues is not { Length: > 0 } first ||
                    next.operands?.sValues is not { Length: > 0 } second ||
                    !Repeated(first[0], second[0], lines[at + 2]?.mnemonic)) return true;
                __result = Core.Next;
                return false;
            }
            catch (Exception e) { Hooks.WarnOnce("choice prompt", e); return true; }
        }
    }
}
