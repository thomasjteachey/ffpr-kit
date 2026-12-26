using System;
using HarmonyLib;
using Last.Battle;
using Last.Battle.Function;
using Last.Data;
using Last.Data.Master;
using Last.Data.User;

namespace PrKit.Ff6
{
    // A monster's heal on a monster that is undead and absorbs the heal's element heals. The SNES flips heal and damage
    // once for the undead (C2/0BAF) and once more for the absorbed element (C2/0BDF), whoever casts. The PR flips for
    // the absorbed element too, but BattleUtility.IsReverseRecovery (asked by DamageAggregater.CheckUndead, after a
    // function's own Calc) leaves the undead flip out when a monster heals a monster, so one flip is left: damage.
    // A party member's heal gets both and needs nothing. BNW's White-D is undead and absorbs Holy: its own Holy Wind
    // heals it on the SNES (seen in the emulator, 2026-12-24: 20000 HP to 29999) and hurt it in the port.
    // A monster's heal on an undead monster that does not absorb the element is left as the PR has it; on the SNES it
    // would hurt, but no BNW enemy group has that pair.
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

        public static void Reverse_Postfix(CharacterParameterBase __0, CharacterParameterBase __1, ref bool __result)
        {
            if (__result || current == null || __0 == null || __1 == null) return;
            try
            {
                if (enabled?.Invoke() != true) return;
                int element = current.AttributeId;
                if (element <= 0 || __0.TryCast<EnemyCharacterParameter>() == null
                    || __1.TryCast<EnemyCharacterParameter>() == null || !__1.IsUndead()) return;
                var resistance = __1.ConfirmedResistanceAttributeList();
                if (resistance == null || !resistance.TryGetValue(element, out int type) || type != Absorb) return;
                __result = true;
                Last = $"ability {current.Id}: a monster heals an undead one that absorbs element {element}: both flips, a heal";
                if (Applied++ < 3) log?.Invoke(Last);
            }
            catch (Exception e) { Hooks.WarnOnce("SnesUndeadAbsorb", e); }
        }
    }
}
