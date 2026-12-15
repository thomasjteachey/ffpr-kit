using System;
using System.Linq;
using Last.Management;

namespace PrKit.Ff5
{
    internal static class StartingJobs
    {
        internal static void Apply(int[] jobs, Action<string> log)
        {
            if (!Game.Require(PrGame.FF5)) return;
            var party = UserDataManager.Instance()?.GetPartyMemberData();
            if (party == null) return;
            foreach (int job in jobs.Distinct()) ShopRewards.ReleaseJob(job);
            var characters = new OwnedCharacterClient();
            int count = jobs.Length == 1 ? party.Count : Math.Min(jobs.Length, party.Count);
            for (int i = 0; i < count; i++)
                if (party[i] is { } member) characters.SwitchJob(member.Id, jobs.Length == 1 ? jobs[0] : jobs[i]);
            log?.Invoke("starting jobs: " + string.Join(",", jobs));
        }
    }
}
