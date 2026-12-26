using System;
using HarmonyLib;
using Last.Battle;
using Last.Battle.Function;
using Last.Data;
using Last.Data.Master;
using Last.Data.User;

namespace PrKit.Ff6
{
    // A heal on a target that is undead and absorbs the heal's element heals. The SNES flips heal and damage once for
    // the undead (C2/0BAF) and once more for the absorbed element (C2/0BDF). The PR flips for the undead alone, after a
    // function's own Calc: FunctionBase.MainCalc -> DamageAggregater.CheckUndead -> BattleUtility.IsReverseRecovery (its
    // one caller). BNW's White-D is undead and absorbs Holy: its own Holy Wind heals it on the SNES (seen in the
    // emulator, 2026-12-24: 20000 HP to 29999) and hurt it in the port.
    public static class SnesUndeadAbsorb
    {
        const int Absorb = 4;   // ResistanceAttributeType
        public static int Applied;
        public static string Last = "";
        static Func<bool> enabled;
        static Action<string> log;
        [ThreadStatic] static Ability current;   // the ability MainCalc is working out

        public static bool Apply(Harmony h, Func<bool> on, Action<string> info = null)
        {
            enabled = on;
            log = info;
            bool main = Hooks.Patch(h, typeof(FunctionBase), "MainCalc", typeof(SnesUndeadAbsorb), prefix: nameof(Main_Prefix),
                finalizer: nameof(Main_Finalizer),
                args: new[] { typeof(CharacterParameterBase), typeof(CharacterParameterBase), typeof(Ability), typeof(OwnedItemData) });
            return Hooks.Patch(h, typeof(BattleUtility), "IsReverseRecovery", typeof(SnesUndeadAbsorb), postfix: nameof(Reverse_Postfix),
                args: new[] { typeof(CharacterParameterBase), typeof(CharacterParameterBase) }) && main;
        }

        public static void Main_Prefix(Ability __2) => current = __2;

        public static void Main_Finalizer() => current = null;

        public static void Reverse_Postfix(CharacterParameterBase __1, ref bool __result)
        {
            if (!__result || current == null || __1 == null) return;
            try
            {
                if (enabled?.Invoke() != true) return;
                int element = current.AttributeId;
                if (element <= 0) return;
                var resistance = __1.ConfirmedResistanceAttributeList();
                if (resistance == null || !resistance.TryGetValue(element, out int type) || type != Absorb) return;
                __result = false;
                Last = $"ability {current.Id}: the target is undead and absorbs element {element}: still a heal";
                if (Applied++ < 3) log?.Invoke(Last);
            }
            catch (Exception e) { Hooks.WarnOnce("SnesUndeadAbsorb", e); }
        }
    }
}
