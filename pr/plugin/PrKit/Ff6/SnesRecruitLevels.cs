using System;
using HarmonyLib;
using Last.Data.Master;
using Last.Data.User;
using Last.Management;
using Last.Systems;
using SysCall = Last.Interpreter.Instructions.SystemCall.Current;

namespace PrKit.Ff6
{
    public readonly struct RecruitLevelContext
    {
        internal RecruitLevelContext(int characterId, bool firstJoin)
        {
            CharacterId = characterId;
            FirstJoin = firstJoin;
        }

        public int CharacterId { get; }
        public bool FirstJoin { get; }
        public OwnedCharacterData Character => SnesRecruitLevels.Find(CharacterId);
        public int PartyAverage => SnesRecruitLevels.Average(CharacterId);

        public int NativeTarget
        {
            get
            {
                int target = PartyAverage;
                if (FirstJoin)
                {
                    var offsets = SysCall.correctLevelAtFirstTime;
                    if (offsets != null && CharacterId > 0 && CharacterId <= offsets.Length)
                        target += offsets[CharacterId - 1];
                }
                return Math.Max(Character?.Parameter?.ConfirmedLevel() ?? 0, Math.Clamp(target, 1, 99));
            }
        }
    }

    public static class SnesRecruitLevels
    {
        static Func<RecruitLevelContext, int?> choose;
        static Action<RecruitLevelContext, int, int, int> applied;

        // Null keeps the engine's calculation, zero keeps the current level, and a positive target raises only.
        // Applied receives the selected target and the levels before and after the kit's correction.
        public static bool Apply(Harmony harmony, Func<RecruitLevelContext, int?> chooseTarget,
                                 Action<RecruitLevelContext, int, int, int> onApplied = null)
        {
            choose = chooseTarget;
            applied = onApplied;
            return new HookGroup(harmony, typeof(SnesRecruitLevels), "recruit levels")
                .Add(typeof(SysCall), "CorrectLevel", prefix: nameof(Prefix))
                .Add(typeof(SysCall), "JoinGauInBattle", prefix: nameof(VeldtPrefix), postfix: nameof(VeldtPostfix)).Apply().Success;
        }

        // Gau back from the Veldt joins in the battle, where the game asks for no level: the mod's rule for who comes back
        // holds there too (on the SNES any return of his goes through the same command)
        const int Gau = 12;
        static bool asked;

        public static void VeldtPrefix() => asked = false;

        public static void VeldtPostfix()
        {
            if (!asked && Find(Gau, false) != null) Prefix(Gau, false);
        }

        public static bool Prefix(int characterStatusId, bool isFirstTimeJoin)
        {
            asked = true;
            var context = new RecruitLevelContext(characterStatusId, isFirstTimeJoin);
            int? target;
            try { target = choose?.Invoke(context); }
            catch (Exception e) { Hooks.WarnOnce("recruit-level-policy", e); return true; }
            if (target == null) return true;
            try
            {
                var owned = target > 0 || applied != null ? context.Character : null;
                int before = owned?.Parameter?.AddtionalLevel ?? 0;
                if (target > before) Raise(owned, target.Value, isFirstTimeJoin);
                if (applied != null)
                    applied(context, target.Value, before, context.Character?.Parameter?.AddtionalLevel ?? 0);
            }
            catch (Exception e) { Hooks.WarnOnce("recruit-level-apply", e); }
            return false;
        }

        public static OwnedCharacterData Find(int id, bool all = true)
        {
            var list = UserDataManager.Instance()?.GetOwnedCharactersClone(all);
            if (list != null) foreach (var c in list) if (c != null && c.characterStatusId == id) return c;
            return null;
        }

        // "KIT:level_avg <PR character id>": an event raises one character to the party's average level (the SNES's 77),
        // answered while isActive holds (the kit's event VM: while its package is loaded)
        public const string LevelAverage = "KIT:level_avg";
        // "KIT:level_least <PR character id> <level>": raises the character to that level, never lowers them (a mod's own
        // command on the SNES; needed wherever the remaster's scene keeps somebody in the party the SNES takes back in)
        public const string LevelLeast = "KIT:level_least";
        static readonly System.Collections.Generic.List<Func<bool>> levelGates = new();

        public static void EnableLevelAverage(Harmony h, Func<bool> mine)
        {
            levelGates.Add(mine);
            if (levelGates.Count > 1) return;
            Func<bool> isActive = () => levelGates.Exists(g => g());
            SysCalls.Register(h, LevelAverage, (args, mc) =>
            {
                if (args.Length == 1 && int.TryParse(args[0], out int who)) Raise(who, Average(who), false);
                return 0;
            }, isActive);
            SysCalls.Register(h, LevelLeast, (args, mc) =>
            {
                if (args.Length == 2 && int.TryParse(args[0], out int who) && int.TryParse(args[1], out int least)) Raise(who, least, false);
                return 0;
            }, isActive);
        }

        public static int Average(int excludingCharacterId)
        {
            int sum = 0, count = 0;
            var list = UserDataManager.Instance()?.GetOwnedCharactersClone(false);
            if (list != null)
                foreach (var c in list)
                {
                    if (c == null || c.characterStatusId == excludingCharacterId || c.characterStatusId >= 15 || c.Parameter == null)
                        continue;
                    sum += c.Parameter.AddtionalLevel;
                    count++;
                }
            return count == 0 ? 1 : sum / count;
        }

        public static void Raise(int id, int target, bool firstJoin) => Raise(Find(id), target, firstJoin);

        static void Raise(OwnedCharacterData owned, int target, bool firstJoin)
        {
            target = Math.Min(99, target);
            if (owned?.Parameter == null || target <= owned.Parameter.AddtionalLevel) return;
            var row = MasterManager.Instance?.GetData<ExpTable>(target);
            var current = StatusUpProviderInstanceManager.Instance()?.GetCurrentProvider();
            if (row == null || current == null) return;
            int exp = row.TotalExp, status = owned.CharacterStatusExp;
            if (status > 0 && !firstJoin) exp -= status;
            owned.AdditionalExp = exp;
            var provider = current.TryCast<StatusUpProvider>();
            int seed = DateTime.Now.Millisecond;
            var result = provider != null ? provider.Execution(owned, seed, null) : current.Execution(owned, seed, null);
            if (result != null) new OwnedCharacterClient().SetOwnedCharacter(result);
        }
    }
}
