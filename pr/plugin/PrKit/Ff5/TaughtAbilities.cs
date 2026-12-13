#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Data.User;
using JobData = Serial.FF5.Management.JobInfomationData;

namespace PrKit.Ff5
{
    // FF V: abilities KIT:learn taught (LearnAbility's list) count as learned. FF V decides what a character may equip
    // from its job levels (JobInfomationData: CanEquipped per row, and the learned-id lists the ability screen and the
    // passive bonuses read); these postfixes add the taught content ids to those answers, and the ability screen's
    // confirm sets a taught row itself. Nothing is written to the save's job data: the list lives in LearnAbility's
    // sidecar (the equipped slots are the game's own, saved as usual).
    // Harness: `learned` shows the taught list and the ability screen's rows; test runs log "[kit] taught:" answers.
    public static class TaughtAbilities
    {
        static bool enabled;

        public static void Enable(Harmony h)
        {
            if (enabled || !Game.Require(PrGame.FF5)) return;
            enabled = true;
            LearnAbility.KnownByGame = KnownByJobLevel;
            var t = typeof(JobData);
            Hooks.Patch(h, AccessTools.Method(t, "CanEquipped"), typeof(TaughtAbilities), postfix: nameof(CanEquipped_Postfix));
            Hooks.Patch(h, AccessTools.Method(t, "GetLearnedAbilityAllIds"), typeof(TaughtAbilities), postfix: nameof(Ids_Postfix));
            Hooks.Patch(h, AccessTools.Method(t, "GetLearnedJobAbilitys"), typeof(TaughtAbilities), postfix: nameof(Ids_Postfix));
            // the ability screen (pad/keyboard): its list offers the learned ids above; choosing a taught row is refused by
            // the list's own job-level test, so the kit sets it (the base's ChangeAbility, then its Changed state)
            var screen = typeof(Serial.FF5.UI.KeyInput.AbilityChangeController);
            Hooks.Patch(h, AccessTools.Method(screen, "SelectCommand"), typeof(TaughtAbilities), prefix: nameof(SelectCommand_Prefix));
            Hooks.Patch(h, AccessTools.Method(typeof(Serial.FF5.UI.KeyInput.AbilityChangeController.__c__DisplayClass34_0),
                "_SelectListInit_b__1"), typeof(TaughtAbilities), prefix: nameof(Confirm_Prefix));
        }

        // the slot being changed (SelectCommand: 0 is the job's fixed command)
        static int lastSlot = -1;
        public static void SelectCommand_Prefix(int index) => lastSlot = index;

        // the list's confirm (index into allEquips): a taught row is set here and the game's own test skipped
        public static bool Confirm_Prefix(Serial.FF5.UI.KeyInput.AbilityChangeController.__c__DisplayClass34_0 __instance, int index)
        {
            var ctl = __instance.__4__this;
            var who = __instance.target;
            var all = ctl?.allEquips;
            var row = all == null || index < 0 || index >= all.Length ? null : all[index];
            if (row == null || who == null || lastSlot <= 0 || !LearnAbility.Taught(who.characterStatusId).Contains(row.ContentId))
                return true;
            ctl.ChangeAbility(index, lastSlot);
            ctl.isChangedAbility = true;
            ctl.SetNextState(Serial.Template.UI.AbilityChangeBaseController.State.Changed);
            if (TestRun.Running) Kit.Info($"[kit] taught: set {row.ContentId} in slot {lastSlot} ({who.characterStatusId})");
            return false;
        }

        // learned through a job's levels: a learning row (job, level, content) the character's level in that job reaches
        static bool KnownByJobLevel(OwnedCharacterData c, int content)
        {
            var jobs = c?.OwnedJobDataList;
            if (jobs == null) return false;
            foreach (var row in Master.All<Last.Data.Master.Learning>().Values)
            {
                if (row == null || row.ContentId != content) continue;
                foreach (var j in jobs)
                    if (j != null && j.Id == row.JobId && j.Level >= row.Value1) return true;
            }
            return false;
        }

        public static void CanEquipped_Postfix(OwnedCharacterData target, int contentId, ref bool __result)
        {
            if (__result || target == null) return;
            if (LearnAbility.Taught(target.characterStatusId).Contains(contentId))
            {
                __result = true;
                if (TestRun.Running) Kit.Info($"[kit] taught: can equip {contentId} ({target.characterStatusId})");
            }
        }

        public static void Ids_Postfix(OwnedCharacterData targetData,
            ref Il2CppSystem.Collections.Generic.IEnumerable<int> __result)
        {
            if (targetData == null) return;
            var mine = LearnAbility.Taught(targetData.characterStatusId);
            if (mine.Count == 0) return;
            var list = __result == null ? new Il2CppSystem.Collections.Generic.List<int>()
                : new Il2CppSystem.Collections.Generic.List<int>(__result);
            var had = new HashSet<int>();
            foreach (var id in list) had.Add(id);
            var added = mine.Where(had.Add).ToList();
            if (added.Count == 0) return;
            foreach (var id in added) list.Add(id);
            if (TestRun.Running) Kit.Info($"[kit] taught: {targetData.characterStatusId} learned ids [{string.Join(",", had.Take(12))}...] +[{string.Join(",", added)}]");
            __result = list.Cast<Il2CppSystem.Collections.Generic.IEnumerable<int>>();
        }
    }
}
#endif
