using System;
using System.Collections.Generic;
using System.Linq;
using Last.Battle;
using Last.UI;
using UnityEngine;

namespace PrKit.Ff6
{
    // Read the executor and the animation it is running when a watchdog reports a long hold.
    // Read fields only where the engine's completion checks also advance timers or effects.
    internal static class BattleActionDiagnostics
    {
        internal static string Describe(BattleActExection execution)
        {
            if (execution == null) return "action executor unavailable";
            string summary = "action executor";
            try
            {
                var state = execution.stateMachine?.Current;
                summary = $"executor {state}{(Last.Management.MessageWindowClient.Instance()?.IsPlaying() == true ? ", which waits for an open message window" : "")}, auto-battle {BattleUIManager.Instance?.IsAuto()}, scale {Time.timeScale:0.00}, " +
                          $"queue {execution.BattleActDataStack?.Count}, interrupts {execution.BattleActDataStackInterrupt?.Count}";
                var function = execution.GetActFunction();
                var action = function?.BattleActData ?? execution.InStagingBattleActData;
                if (action == null) return summary + "; no current action";

                var actor = action?.AttackUnitData;
                var abilities = action?.abilityList;
                var targets = action?.TargetUnitDatas;
                var abilityIds = new List<int>();
                if (abilities != null)
                    foreach (var ability in abilities)
                        if (ability != null) abilityIds.Add(ability.Id);

                summary += $"; {Name(actor)} command {action.Command?.Id} abilities [{string.Join(",", abilityIds)}] " +
                           $"({action.CurrentActType}, {action.UseArmType}, strike {action.ContinuousFight}, auto act {action.IsAutoBattleAct})";
                if (function != null)
                {
                    summary += $"; {function.GetIl2CppType()?.Name}, attack started {function.IsAttackStart}, " +
                               $"finishing {function.IsFinishing}, finished {function.IsFinishedState}";
                }
                var effect = function?.TryCast<DoEffectActFunction>();
                if (effect != null)
                {
                    var phase = state switch
                    {
                        BattleActExection.ActState.InPrepare => effect.stateMachinePrepare?.Current.ToString(),
                        BattleActExection.ActState.InAction => effect.stateMachineAction?.Current.ToString(),
                        BattleActExection.ActState.InAfterAction or BattleActExection.ActState.InFinishing =>
                            effect.stateMachineFinishing?.Current.ToString(),
                        _ => null
                    };
                    if (phase != null) summary += $", phase {phase}";
                    if (phase == "LoadEffect") summary += " (" + Loads(effect.ActEffectData) + ")";
                    summary += $", effect timer {effect.coolTime:0.00}s, action timer {execution.mesViewTime:0.00}s";
                }
                summary += "; actor " + Animation(actor);
                var targetNames = targets == null ? "-" : string.Join(", ", targets.Select(DescribeTarget));
                return summary + $"; targets [{targetNames}]";
            }
            catch (Exception error) { return $"{summary}; action details unread: {error.GetType().Name}"; }
        }

        // what an attack that never begins is still loading
        static string Loads(ActEffectData data)
        {
            if (data == null) return "no effects";
            string One(string what, Last.Data.EffectAssetLoader loader) =>
                loader == null || loader.IsCompleted() ? "" : $"{what} {(string.IsNullOrEmpty(loader.AssetName) ? "without a name" : loader.AssetName)} ";
            string open = One("chant before", data.ChantingBeforeEffectAsset) + One("chant", data.ChantingEffectAsset) + One("attack", data.AttackEffectAsset) +
                          One("left attack", data.LeftAttackEffectAsset) + One("reflect", data.ReflectEffectAsset) + One("battle", data.BattleEffectAsset);
            return open.Length > 0 ? "not loaded: " + open.Trim() : $"effects {data.AttackEffectAssetId}/{data.LeftAttackEffectAssetId} loaded, so a weapon's pictures are not";
        }

        static string Name(BattleUnitData unit)
        {
            var enemy = unit?.TryCast<BattleEnemyData>();
            return enemy != null ? $"monster {enemy.GetMonster()?.Id}#{enemy.UniqueId}" :
                unit?.GetOwnedCharacterData()?.Name ?? "-";
        }

        static string DescribeTarget(BattleUnitData unit)
        {
            if (unit == null) return "empty";
            var hp = unit.BattleUnitDataInfo?.Parameter?.CurrentHP;
            return $"{Name(unit)} HP {hp}, {Animation(unit)}";
        }

        static string Animation(BattleUnitData unit)
        {
            try
            {
                var animator = unit?.GetAnimStateController()?.GetAnimator();
                if (animator == null) return "animator unavailable";
                var motion = animator.GetState().ToString();
                var summary = $"animation {motion} ({animator.time:0.00}s, hit callback {(animator.HitEffectHandler != null ? "pending" : "none")})";
                if (animator.TryCast<FF6BattlePlayerAnimatorBase>() is { } player)
                {
                    if (motion.Contains("Boomerang")) summary += $", boomerang {player.boomerangThrowingAttackState}";
                    else if (motion.Contains("DartsThrowing")) summary += $", darts {player.dartsThrowingAttackState}";
                    else if (motion.Contains("Throwing")) summary += $", throw {player.throwingAttackState}";
                    else if (motion.Contains("Hopping")) summary += $", hop {player.hoppingAttackState}";
                }
                return summary;
            }
            catch (Exception error) { return $"animator unread: {error.GetType().Name}"; }
        }
    }
}
