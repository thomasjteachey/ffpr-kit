using System;
using System.Linq;
using HarmonyLib;
using Last.Battle;
using Last.Data.Master;
using Last.Defaine;
using Last.Defaine.Master;

namespace PrKit.Ff6
{
    // The game sweeps the targets of ability 58 off the field, whatever that ability is: DoEffectActFunction
    // (Reaction, StartPlayEffectParent), FightActFunctionFF6 and StealAttackActFunction set the reaction MoveDejong
    // by the id, and FF6BattlePlayerAnimatorBase.ExitMoveDejong then gives the party member UnableFight (decompile
    // tools/decomp/dejong). In the remaster's data 58 is X-Zone. A mod with another spell in that place (its effect
    // gives no Dejong status) knocks out every party member the spell hits: the whole party, HP full.
    //
    // What the ability's row does decides here: when it can't banish, its targets react as to any other ability of its
    // reaction type (ActFunctionProvider.GetReactionState). The Dejong status itself needs no such movement: the
    // game's other banishing abilities have none.
    public static class BanishReaction
    {
        const int SweepAbility = 58;
        static bool applied;
        static bool? sweeps;
        static int changed;
        static Func<bool> enabled = () => true;
        static string tag = "[kit]";

        public static bool Apply(Harmony h, string logTag = "[kit]", Func<bool> active = null)
        {
            if (applied) return true;
            if (!Game.Require(PrGame.FF6)) return false;
            tag = logTag;
            enabled = active ?? enabled;
            applied = Hooks.Patch(h, typeof(BattleUnitData), nameof(BattleUnitData.SetReactionDamageType), typeof(BanishReaction),
                prefix: nameof(Set_Prefix));
            Harness.Register("banishreaction", _ => State(), "banishreaction: whether ability 58 sweeps its targets away, and how often it was stopped");
            return applied;
        }

        static string State() =>
            $"banishreaction: ability {SweepAbility} {(Sweeps() ? "banishes: the game's own movement" : "doesn't banish: an ordinary reaction")}, {changed} reaction(s) changed";

        public static void Set_Prefix(BattleUnitData __instance, ref AnimStateController.ReactionDamageState reactionDamageState)
        {
            if (reactionDamageState != AnimStateController.ReactionDamageState.MoveDejong) return;
            try
            {
                if (!enabled() || Sweeps()) return;
                var ability = Master.Get<Ability>(SweepAbility);
                reactionDamageState = ActFunctionProvider.GetReactionState(__instance, (AbilityRectionType)(ability?.ReactionType ?? 0));
                if (changed++ == 0)
                    Kit.Info($"{tag} ability {SweepAbility} doesn't banish here: its targets stay (reaction {reactionDamageState})");
            }
            catch (Exception e) { Hooks.WarnOnce("banish-reaction", e); }
        }

        static bool Sweeps()
        {
            if (sweeps.HasValue) return sweeps.Value;
            var ability = Master.Get<Ability>(SweepAbility);
            if (ability == null) return true;   // the data isn't loaded: leave the game's way
            var group = Master.Get<FunctionGroup>(ability.BattleFunctionGroupId);
            return (sweeps = EquipmentEffects.Functions(group).Any(f => Gives(f.Id, f.Value1))).Value;
        }

        // whether a function gives the status that takes a unit off the field: alone, or as one of a group's
        static bool Gives(int function, int value)
        {
            switch ((FunctionType)function)
            {
                case FunctionType.AddCondition:
                    return IsDejong(value);
                case FunctionType.AddConditionMulti:
                    foreach (var row in Master.All<ConditionGroup>())
                        if (row.Value.GroupId == value && IsDejong(row.Value.ConditionId)) return true;
                    return false;
                default:
                    return false;
            }
        }

        static bool IsDejong(int condition) => (int)(Master.Get<Condition>(condition)?.ConditionType ?? 0) == (int)ConditionType.Dejong;
    }
}
