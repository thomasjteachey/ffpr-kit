#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System.Linq;
using HarmonyLib;
using Last.Data.User;
using Last.Management;

namespace PrKit
{
    // SysCall "KIT:redeem <item content> learn <ability content>" | "KIT:redeem <item content> job <job id>": a reward a
    // SNES shop sells that the PR's shops can't (an ability, a job). The porter sells a stand-in item in the PR's own
    // shop (the price the mod asks) and writes this call after the shop's KIT:shop line: once the shop has closed, every
    // stand-in the party bought is taken and its reward given: an ability taught to every owned character (LearnAbility),
    // a job released as a job crystal releases it (the game's list of released jobs, then each owned character's). A
    // reward the party has already is not given twice (the stand-in still goes). Nothing bought: nothing happens.
    // Any kit plugin answers it: only a port's scripts write it.
    public static class ShopRewards
    {
        public const string Command = "KIT:redeem";
        static bool enabled;

        public static void Enable(Harmony h)
        {
            if (enabled) return;
            enabled = true;
            SysCalls.Register(h, Command, (args, mc) =>
            {
                string r = Run(args);
                if (r != null) Kit.Info("[kit] " + r);
                return 0;
            });
        }

        // what the call did, or null when the party bought none of that stand-in
        public static string Run(string[] args)
        {
            if (args.Length != 3 || !int.TryParse(args[0], out int item) || !int.TryParse(args[2], out int value))
                return $"{Command} {string.Join(" ", args)}: expected <item content> learn|job <id>";
            var udm = UserDataManager.Instance();
            int have = udm?.SearchOwnedItem(item)?.Count ?? 0;
            if (have <= 0) return null;
            new OwnedItemClient().RemoveOwnedItem(item, have);
            switch (args[1])
            {
                case "learn":
                    return $"{Command} {item} (x{have}) -> {LearnAbility.Run(new[] { value.ToString() })}";
                case "job":
                    return $"{Command} {item} (x{have}) -> job {value}: {ReleaseJob(value)}";
                default:
                    return $"{Command} {item}: unknown reward '{args[1]}'";
            }
        }

        internal static string ReleaseJob(int job)
        {
            var master = Master.Get<Last.Data.Master.Job>(job);
            if (master == null) return "no such job";
            var udm = UserDataManager.Instance();
            var released = udm.ReleasedJobs;
            bool had = false;
            foreach (var j in released) if (j != null && j.Id == job) had = true;
            if (!had) released.Add(master);
            var chars = new OwnedCharacterClient();
            int n = 0;
            foreach (var c in udm.OwnedCharacterList.ToArray().Where(c => c != null)) { chars.ReleaseJob(c.Id, job); n++; }
            return had ? "already released" : $"released ({n} characters)";
        }
    }
}
#endif
