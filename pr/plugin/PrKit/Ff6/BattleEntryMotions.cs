using System;
using HarmonyLib;
using Last.Battle;

namespace PrKit.Ff6
{
    // How a character comes into a battle (Locke flips, Mog spins, Umaro tumbles): FF VI picks the motion by character,
    // the SNES from a table by graphic slot (D0/9844), the PR in FF6BattlePlayerAnimatorBase.LoadActEffectData from the
    // animator's characterId (an effect, ef_ff6_startaction..., or for Terra and others a plain walk). A mod can give a
    // character someone else's, a costume's say: whose(character status id 1-14) answers with the character whose motion
    // to play. Only the entry is changed: the id is the character's own again once the motion is chosen.
    //
    //   BattleEntryMotions.Apply(harmony, id => id == 1 ? 7 : id, () => ModOn);
    public static class BattleEntryMotions
    {
        public const int Characters = 14;
        static Func<int, int> whose;
        static Func<bool> active = () => true;

        public static void Apply(Harmony h, Func<int, int> chooser, Func<bool> isActive = null)
        {
            bool first = whose == null;
            whose = chooser;
            active = isActive ?? (() => true);
            if (first)
                Hooks.Patch(h, typeof(FF6BattlePlayerAnimatorBase), "LoadActEffectData", typeof(BattleEntryMotions),
                    prefix: nameof(Choose), postfix: nameof(Chosen));
        }

        public static void Choose(FF6BattlePlayerAnimatorBase __instance, out int __state)
        {
            __state = 0;
            try
            {
                int own = (int)__instance.characterId;
                if (own < 1 || own > Characters || !active()) return;
                int other = whose(own);
                if (other < 1 || other > Characters || other == own) return;
                __state = own;
                __instance.characterId = (BattleConstants.CharacterStatusId)other;
            }
            catch (Exception e) { Hooks.WarnOnce("battleentry.choose", e); }
        }

        public static void Chosen(FF6BattlePlayerAnimatorBase __instance, int __state)
        {
            if (__state == 0) return;
            try
            {
                int other = (int)__instance.characterId, effect = __instance.BattleStartEffectId;
                __instance.characterId = (BattleConstants.CharacterStatusId)__state;
                if (TestRun.Running) Harness.Note($"[battle entry] character {__state} enters as {other}: effect {effect}, plain walk {__instance.isNormalStartAction}");
            }
            catch (Exception e) { Hooks.WarnOnce("battleentry.chosen", e); }
        }
    }
}
