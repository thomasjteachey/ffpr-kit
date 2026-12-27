#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System.Linq;
using HarmonyLib;
using Last.Data.Master;
using Last.Defaine;
using Last.Defaine.Audio;
using Last.Defaine.Master;
using Last.Management;
using PrKit.Events;

namespace PrKit.Ff5
{
    // A port whose four fighters must each have a job of their own before they leave the menu (its combat.json: "jobs":
    // "one_each"; CombatRules): FF V's Four Job Mode. While four are in the party and two share a job, the main menu
    // stays open with the error sound, and so do the things that leave it to run a scene on the field (the Tent, the
    // Cottage, an item event, Teleport), which are not used up. A party short of a member is never held.
    //
    // Every way out of the field's menu ends in FieldMap.OnCloseMenu (the main menu's OnCloseAction: decompiled,
    // tools/decomp_ff5 FieldMap.c); quick load and the title have their own. An item or a spell with a field script goes
    // through the client's non-target use, whose callback says whether it worked: false beeps and takes nothing.
    // Harness: `jobrule`.
    static class OneEachJobs
    {
        const string Setting = "jobs", OneEach = "one_each";
        const int Fighters = 4;

        static readonly PortRule rule = new PortRule("one job each", Setting);
        static int refused;
        static string last = "nothing refused yet";

        internal static void Start(Harmony harmony) => rule.Start(() =>
        {
            if (!Game.Require(PrGame.FF5)) return "not FF V";
            Harness.Register("jobrule", _ => $"jobrule: {(Held() ? "held" : "free")} ({Jobs()}); {rule.State}; refused {refused}; last: {last}",
                             "jobrule: whether two of the four share a job, which keeps a port's Four Job Mode in the menu, and what it refused");
            bool all = Hooks.Patch(harmony, typeof(global::FieldMap), "OnCloseMenu", typeof(OneEachJobs), prefix: nameof(Close_Prefix));
            all &= Hooks.Patch(harmony, typeof(OwnedItemClient), "UseNontargetFunction", typeof(OneEachJobs), prefix: nameof(Item_Prefix));
            all &= Hooks.Patch(harmony, typeof(OwnedCharacterClient), "UseNontarget", typeof(OneEachJobs), prefix: nameof(Spell_Prefix));
            return all ? null : "a way out of the menu isn't hooked";
        });

        static bool Held()
        {
            if (CombatRules.PortValue(Setting) != OneEach) return false;
            var jobs = PartyState.Members().Select(m => m.JobId).ToList();
            return jobs.Count >= Fighters && jobs.Distinct().Count() < jobs.Count;
        }

        static string Jobs() => "jobs " + string.Join(",", PartyState.Members().Select(m => m.JobId));

        static void Refuse(string what)
        {
            refused++;
            last = $"{what}, {Jobs()}";
            Kit.Info("[jobs] kept in the menu: " + last);
        }

        public static bool Close_Prefix()
        {
            if (!Held()) return true;
            Refuse("leaving it");
            AudioManager.Instance?.PlaySe(SystemSeDefine.BeepId, 0f, 0f, 0f);
            return false;
        }

        public static bool Item_Prefix(int __0, Il2CppSystem.Action<bool> __1) => Use("item", __0, ItemEvents.MenuFunctionOf(__0), __1);

        public static bool Spell_Prefix(int __1, Il2CppSystem.Action<bool> __2) =>
            Use("ability", __1, MasterManager.Instance?.GetData<Ability>(__1)?.MenuFunctionGroupId ?? 0, __2);

        // (the callback beeps on false, as for anything else that can't be used)
        static bool Use(string kind, int id, int group, Il2CppSystem.Action<bool> done)
        {
            if (group <= 0 || !Held()) return true;
            if (MasterManager.Instance?.GetData<FunctionGroup>(group)?.Function1Id != (int)FunctionType.ScriptExecution) return true;
            Refuse($"{kind} {id}");
            done?.Invoke(false);
            return false;
        }
    }
}
#endif
