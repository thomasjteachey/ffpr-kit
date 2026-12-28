#if PRKIT_PORTS   // the SNES-era games' result builder and its input (FF IV-VI)
using System;
using System.Collections.Generic;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes;
using Last.Battle;
using Last.Data;
using Last.Data.User;
using Last.Management;
using RewardTargets = Il2CppSystem.Collections.Generic.IEnumerable<Last.Data.User.OwnedCharacterData>;

namespace PrKit
{
    // What a won battle gives, before the game hands it out and after. The game's result builder
    // (IBattleResultProvider.Genelate) gets the battle's EXP total, gil, items and skill points (ABP, magic points),
    // divides the EXP among the fighters still standing and makes the result the win screen shows; a mod's policy
    // (BattleRewardMod) sees and changes what goes in. Each game's folder names its own classes for the builder and for
    // the level-up step: Ff5/BattleRewards.cs, Ff6/SnesBattleRewards.cs.
    public sealed class BattleRewardContext
    {
        internal BattleRewardContext(RewardTargets targets, int experience, int gil, BattleSkillUpInformation skillUp)
        {
            Targets = targets;
            Experience = experience;
            Gil = gil;
            SkillUp = skillUp;
        }

        public RewardTargets Targets { get; }
        public int Experience { get; set; }
        public int Gil { get; }
        public int? MagicPoints => SkillUp?.MagicPoint;
        // the battle's ability points (null: a battle without them)
        public int? AbilityPoints
        {
            get => abilityPoints ?? SkillUp?.AP;
            set => abilityPoints = value;
        }
        int? abilityPoints;

        // The result builder also uses its MP input for Morph. Esper learning and the result display
        // can take separate amounts without permanently modifying the game's skill-up object.
        public void SetMagicPoints(int morph, int learning, int display) =>
            MagicPointPlan = (morph, learning, display);

        internal BattleSkillUpInformation SkillUp { get; }
        internal (int Morph, int Learning, int Display)? MagicPointPlan { get; private set; }
        internal int? OriginalMagicPoints, OriginalAbilityPoints;
        internal BattleRewardContext Previous;
        internal Action<BattleResultData> Completed;
    }

    public sealed class BattleRewardMod
    {
        public Func<int, int> ExperienceTotal { get; set; }
        public Func<int, int> GilTotal { get; set; }

        // what one character gets of the divided EXP (the character as the new level is worked out, the share given)
        public Func<OwnedCharacterData, int, int> ExperienceShare { get; set; }

        // Runs before the game distributes rewards. The returned callback sees the actual result.
        public Func<BattleRewardContext, Action<BattleResultData>> Prepare { get; set; }
        public bool SeparateMagicPoints { get; set; }
        public Action<int> ObserveLearning { get; set; }
    }

    public static class BattleResultHooks
    {
        static BattleRewardMod policy;
        static bool learningHook, totalAtBuilder;
        static Func<Il2CppObjectBase, bool> isResult, isStatus;
        [ThreadStatic] static BattleRewardContext current;

        // this kit copy has a policy already (one plugin, one policy)
        public static bool Applied => policy != null;

        // TResult: the game's result builder; TStatus: its level-up step (StatusUpProvider). experienceAtBuilder: this
        // game copies BattleAddExpPlug.GetExp into the code that calls the builder (nothing calls the method), so
        // ExperienceTotal is applied to the total as the builder gets it.
        public static bool Apply<TResult, TStatus>(Harmony harmony, BattleRewardMod mod, int gilPriority = Priority.Normal,
                                                   bool experienceAtBuilder = false)
            where TResult : Il2CppObjectBase where TStatus : Il2CppObjectBase
        {
            policy = mod ?? throw new ArgumentNullException(nameof(mod));
            isResult = Hooks.IsA<TResult>;
            isStatus = Hooks.IsA<TStatus>;
            totalAtBuilder = experienceAtBuilder && mod.ExperienceTotal != null;
            var hooks = new HookGroup(harmony, typeof(BattleResultHooks), "battle rewards");
            if (mod.Prepare != null || totalAtBuilder)
                hooks.Add(typeof(TResult), "Genelate", prefix: nameof(ResultPrefix),
                    postfix: nameof(ResultPostfix), finalizer: nameof(ResultCleanup));
            if (mod.ExperienceTotal != null && !totalAtBuilder)
                // hook-audit: only where StartWinResult really calls it (FF VI); FF V passes experienceAtBuilder
                hooks.Add(typeof(BattleAddExpPlug), "GetExp", postfix: nameof(ExperiencePostfix));
            if (mod.GilTotal != null)
                hooks.Add(typeof(BattleAddExpPlug), "GetGil", postfix: nameof(GilPostfix), priority: gilPriority);
            bool ready = hooks.Apply().Success;
            learningHook = mod.Prepare != null && mod.SeparateMagicPoints &&
                new HookGroup(harmony, typeof(BattleResultHooks), "reward learning")
                    .Add(typeof(TStatus), "Execution", prefix: nameof(LearningPrefix),
                        finalizer: nameof(LearningCleanup)).Apply().Success;
            if (mod.ExperienceShare != null)
                ready &= new HookGroup(harmony, typeof(BattleResultHooks), "reward shares")
                    .Add(typeof(TResult), "Genelate", prefix: nameof(SharesPrefix), finalizer: nameof(SharesCleanup))
                    .Add(typeof(TStatus), "Execution", prefix: nameof(SharePrefix)).Apply().Success;
            return ready && (!mod.SeparateMagicPoints || learningHook);
        }

        public static void ExperiencePostfix(BattleAddExpPlug __instance, ref int __result)
        {
            if (!Hooks.IsA<BattleAddExpPlug>(__instance)) return;
            try { __result = policy.ExperienceTotal(__result); }
            catch (Exception e) { Hooks.WarnOnce("reward-experience", e); }
        }

        public static void GilPostfix(BattleAddExpPlug __instance, ref int __result)
        {
            if (!Hooks.IsA<BattleAddExpPlug>(__instance)) return;
            try { __result = policy.GilTotal(__result); }
            catch (Exception e) { Hooks.WarnOnce("reward-gil", e); }
        }

        public static void ResultPrefix(Il2CppObjectBase __instance, RewardTargets targets, ref int expValue,
                                        int gilValue, BattleSkillUpInformation battleSkillUpInformation,
                                        out BattleRewardContext __state)
        {
            __state = null;
            if (!isResult(__instance)) return;
            try
            {
                if (totalAtBuilder) expValue = policy.ExperienceTotal(expValue);
                if (policy.Prepare == null) return;
                var reward = new BattleRewardContext(targets, expValue, gilValue, battleSkillUpInformation);
                reward.Completed = policy.Prepare(reward);
                expValue = reward.Experience;
                bool points = battleSkillUpInformation != null && reward.AbilityPoints != battleSkillUpInformation.AP;
                if (reward.Completed == null && !reward.MagicPointPlan.HasValue && !points) return;
                reward.Previous = current;
                current = __state = reward;
                if (points)
                {
                    reward.OriginalAbilityPoints = battleSkillUpInformation.AP;
                    battleSkillUpInformation.AP = reward.AbilityPoints.Value;
                }
                if (learningHook && battleSkillUpInformation != null && reward.MagicPointPlan is { } plan)
                {
                    int original = battleSkillUpInformation.MagicPoint;
                    if (plan.Morph == original) return;
                    reward.OriginalMagicPoints = original;
                    battleSkillUpInformation.MagicPoint = plan.Morph;
                }
            }
            catch (Exception e) { Hooks.WarnOnce("reward-prepare", e); }
        }

        public static void ResultPostfix(BattleResultData __result, BattleRewardContext __state)
        {
            if (__state == null) return;
            ResultCleanup(__state);
            try
            {
                if (__result != null && learningHook && __state.SkillUp != null &&
                    __state.MagicPointPlan is { } plan && plan.Display != plan.Morph)
                {
                    var cheat = CheatSettingsClient.Instance();
                    __result.GetMp = cheat != null ? cheat.GetResultMagicProficiency(plan.Display) : plan.Display;
                }
            }
            catch (Exception e) { Hooks.WarnOnce("reward-display", e); }
            try { __state.Completed?.Invoke(__result); }
            catch (Exception e) { Hooks.WarnOnce("reward-completed", e); }
        }

        public static void ResultCleanup(BattleRewardContext __state)
        {
            if (__state == null || current != __state) return;
            current = __state.Previous;
            try
            {
                if (__state.OriginalMagicPoints is int magic) __state.SkillUp.MagicPoint = magic;
                if (__state.OriginalAbilityPoints is int ability) __state.SkillUp.AP = ability;
            }
            catch (Exception e) { Hooks.WarnOnce("reward-restore", e); }
        }

        // the EXP everyone had before the builder adds the shares, while it runs: the level-up step also runs outside battles
        [ThreadStatic] static Dictionary<int, int> before;

        public static void SharesPrefix(Il2CppObjectBase __instance)
        {
            if (!isResult(__instance)) return;
            try
            {
                var had = new Dictionary<int, int>();
                foreach (var c in UserDataManager.Instance().GetOwnedCharactersClone(false)) if (c != null) had[c.Id] = c.AdditionalExp;
                before = had;
            }
            catch (Exception e) { Hooks.WarnOnce("reward-shares", e); }
        }

        public static void SharesCleanup() => before = null;

        public static void SharePrefix(Il2CppObjectBase __instance, OwnedCharacterData target)
        {
            if (before == null || target == null || !isStatus(__instance)) return;
            try
            {
                if (!before.TryGetValue(target.Id, out int had) || target.AdditionalExp <= had) return;
                int share = target.AdditionalExp - had, given = policy.ExperienceShare(target, share);
                if (given != share) target.AdditionalExp = had + given;
            }
            catch (Exception e) { Hooks.WarnOnce("reward-share", e); }
        }

        public static void LearningPrefix(Il2CppObjectBase __instance, BattleSkillUpInformation battleSkillUpInformation,
                                          out int? __state)
        {
            __state = null;
            if (!isStatus(__instance) || current?.SkillUp == null ||
                battleSkillUpInformation == null || battleSkillUpInformation.Pointer != current.SkillUp.Pointer ||
                !(current.MagicPointPlan is { } plan)) return;
            try
            {
                int original = battleSkillUpInformation.MagicPoint;
                if (original != plan.Learning)
                {
                    __state = original;
                    battleSkillUpInformation.MagicPoint = plan.Learning;
                }
                policy.ObserveLearning?.Invoke(plan.Learning);
            }
            catch (Exception e) { Hooks.WarnOnce("reward-learning", e); }
        }

        public static void LearningCleanup(BattleSkillUpInformation battleSkillUpInformation, int? __state)
        {
            if (!(__state is int original)) return;
            try { battleSkillUpInformation.MagicPoint = original; }
            catch (Exception e) { Hooks.WarnOnce("reward-learning-restore", e); }
        }
    }
}
#endif
