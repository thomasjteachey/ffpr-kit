using System;
using HarmonyLib;
using Last.Battle;
using Last.Data;
using Last.Systems;

namespace PrKit.Ff6
{
    // FF6's native Sketch damage branch reads the monster's parameters even though the act is owned
    // by the player. Substitute just the parameters read by the damage formula during that call:
    //   Apply         the caster's level, attack and Magic in place of the monster's
    //   ApplyHigher   for the sketched monsters a mod picks: the higher of the two levels and of the two Magics
    public static class SketchDamageInputs
    {
        public readonly record struct Inputs(IntPtr Target, int Level, int? Attack, int? Magic, bool Higher = false);
        [ThreadStatic] static Inputs inputs;
        static Func<bool> enabled;
        static Func<CharacterParameterBase, bool> higher;
        static bool patched;

        public static void Apply(Harmony harmony, Func<bool> isEnabled)
        {
            enabled = isEnabled;
            Patch(harmony);
        }

        public static void ApplyHigher(Harmony harmony, Func<CharacterParameterBase, bool> sketchedMonster)
        {
            higher = sketchedMonster;
            Patch(harmony);
        }

        static void Patch(Harmony harmony)
        {
            if (patched) return;
            patched = true;
            var hooks = typeof(SketchDamageInputs);
            var calc = typeof(CalcExecuteFF6);
            Hooks.Patch(harmony, calc, nameof(CalcExecuteFF6.PhysicalExecution), hooks,
                prefix: nameof(Physical_Prefix), finalizer: nameof(Restore));
            Hooks.Patch(harmony, calc, nameof(CalcExecuteFF6.MagicExecution), hooks,
                prefix: nameof(Magic_Prefix), finalizer: nameof(Restore));

            var enemy = typeof(EnemyCharacterParameter);
            var player = typeof(PlayerCharacterParameter);
            foreach (var type in new[] { enemy, player })
            {
                Hooks.Patch(harmony, type, nameof(CharacterParameterBase.ConfirmedAttack), hooks, postfix: nameof(Attack_Postfix));
                Hooks.Patch(harmony, type, nameof(CharacterParameterBase.ConfirmedMagic), hooks, postfix: nameof(Magic_Postfix));
                Hooks.Patch(harmony, type, nameof(CharacterParameterBase.ConfirmedLevel), hooks, postfix: nameof(Level_Postfix));
            }
        }

        public static void Physical_Prefix(CharacterParameterBase user, CharacterParameterBase target, out Inputs __state) =>
            __state = Enter(user, target, physical: true);

        public static void Magic_Prefix(CharacterParameterBase user, CharacterParameterBase target, out Inputs __state) =>
            __state = Enter(user, target, physical: false);

        static Inputs Enter(CharacterParameterBase user, CharacterParameterBase target, bool physical)
        {
            var previous = inputs;
            inputs = default;
            try
            {
                if (user == null || target == null) return previous;
                var active = BattlePlugManager.Instance()?.BattleActExection?.InStagingBattleActData;
                if (active?.UseActAbilityType != BattleActData.ActAbilityType.Sketch) return previous;
                var caster = user.TryCast<PlayerCharacterParameter>();
                if (caster == null) return previous;
                bool best = higher?.Invoke(target) == true;
                if (!best && enabled?.Invoke() != true) return previous;
                int level = caster.ConfirmedLevel();
                if (best)
                {
                    inputs = new Inputs(target.Pointer, level, null, physical ? null : caster.ConfirmedMagic(), true);
                    return previous;
                }
                int stat = physical ? caster.GetArmConfirmedAttack(BattleActData.ArmType.Right) : caster.ConfirmedMagic();
                inputs = new Inputs(target.Pointer, level, physical ? stat : null, physical ? null : stat);
            }
            catch (Exception e) { Hooks.WarnOnce("sketch-damage-inputs", e); }
            return previous;
        }

        public static void Restore(Inputs __state) => inputs = __state;

        public static void Level_Postfix(CharacterParameterBase __instance, ref int __result)
        {
            if (__instance.Pointer != inputs.Target) return;
            if (TestRun.Running) Kit.Info($"[sketch] level {__result} -> {inputs.Level}");
            __result = inputs.Higher ? Math.Max(__result, inputs.Level) : inputs.Level;
        }

        public static void Attack_Postfix(CharacterParameterBase __instance, ref int __result)
        {
            if (__instance.Pointer != inputs.Target || inputs.Attack is not int attack) return;
            if (TestRun.Running) Kit.Info($"[sketch] battle power {__result} -> {attack}, caster level {inputs.Level}");
            __result = attack;
        }

        public static void Magic_Postfix(CharacterParameterBase __instance, ref int __result)
        {
            if (__instance.Pointer != inputs.Target || inputs.Magic is not int magic) return;
            if (TestRun.Running) Kit.Info($"[sketch] Magic {__result} -> {magic}, caster level {inputs.Level}");
            __result = inputs.Higher ? Math.Max(__result, magic) : magic;
        }
    }
}
