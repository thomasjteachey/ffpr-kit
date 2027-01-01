using System;
using HarmonyLib;
using Last.Management;
using Last.Map;

namespace PrKit
{
    // The remaster's own boosters held at the plain game while `On`: the EXP, gil, ability point, magic and stat multipliers
    // at 1x and random battles on. For a randomizer whose seed says how a run plays (OptionRules does the same for an
    // options mod beside it).
    //  * the Config menu's Boost entry is taken out, and its random battles row where a menu has it itself (ConfigRows.Hide);
    //  * the field's button for random battles (FieldMap.UpdatePlayerStatePlay: CheatSettingsClient.SetIsEnableEncount, then
    //    MapUIManager's notice) does nothing;
    //  * a save made with boosters: Update puts the values back, once a frame. They are the running game's
    //    (UserDataManager.CheatSettingsData), so its next save has them plain too.
    // Not touched: FF II's HP growth by battles fought, which is on in the plain game and not a booster.
    public static class BoosterLock
    {
        const int GameBooster = 29, EnableEncount = 30;   // ConfigCommandType
        static Func<bool> on = () => false;
        static bool patched, freed;

        public static bool On
        {
            get { try { return !freed && on(); } catch (Exception e) { Hooks.WarnOnce("boosters.on", e); return false; } }
        }

        public static void Patch(Harmony h, Func<bool> when)
        {
            on = when;
            if (patched) return;
            patched = true;
            bool set = Hooks.Patch(h, typeof(CheatSettingsClient), nameof(CheatSettingsClient.SetIsEnableEncount), typeof(BoosterLock),
                                   prefix: nameof(Encounters_Prefix));
            bool notice = Hooks.Patch(h, typeof(MapUIManager), nameof(MapUIManager.EncountChangeOperationSwitch), typeof(BoosterLock),
                                      prefix: nameof(Notice_Prefix));
            ConfigRows.Hide(h, GameBooster, () => On);
            ConfigRows.Hide(h, EnableEncount, () => On);
            Harness.Register("boosters", Command, "boosters [exp|gil|abp|magic <rate>] | free | lock: the game's own boosters and whether " +
                "they are locked; with a rate, sets one as the Boost menu does (random battles: randomfights); free: no lock in this run, until lock");
            Kit.Info($"[boosters] lock: random battles {(set ? "hooked" : "NOT hooked")}, the field's notice {(notice ? "hooked" : "NOT hooked")}");
        }

        // once a frame
        public static void Update()
        {
            if (!patched || !On) return;
            try
            {
                var data = UserDataManager.Instance()?.CheatSettingsData;
                if (data == null) return;
                bool encounters = data.IsEnableEncount;
                if (encounters && data.ExpRate == 1f && data.GilRate == 1f && data.AbpRate == 1f && data.LearningProficiencyRate == 1f &&
                    data.MagicProficiencyRate == 1f && data.MagicLearningProficiencyRate == 1f && data.ParameterUpRate == 1f) return;
                Kit.Info($"[boosters] put back to the plain game's: {Describe()}");
                data.ExpRate = data.GilRate = data.AbpRate = data.LearningProficiencyRate = 1f;
                data.MagicProficiencyRate = data.MagicLearningProficiencyRate = data.ParameterUpRate = 1f;
                // (the client also sets the switch the field reads)
                if (!encounters) CheatSettingsClient.Instance().SetIsEnableEncount(true);
            }
            catch (Exception e) { Hooks.WarnOnce("boosters.update", e); }
        }

        public static void Encounters_Prefix(ref bool __0) { if (On) __0 = true; }

        public static bool Notice_Prefix() => !On;

        public static string Describe()
        {
            var d = UserDataManager.Instance()?.CheatSettingsData;
            return d == null ? "no game loaded"
                : FormattableString.Invariant($"random battles {(d.IsEnableEncount ? "on" : "off")}, EXP x{d.ExpRate}, gil x{d.GilRate}, ABP x{d.AbpRate}, ") +
                  FormattableString.Invariant($"magic x{d.MagicProficiencyRate}, magic learning x{d.MagicLearningProficiencyRate}, ") +
                  FormattableString.Invariant($"proficiency x{d.LearningProficiencyRate}, stats x{d.ParameterUpRate}");
        }

        static string Command(string[] a)
        {
            var client = CheatSettingsClient.Instance();
            if (UserDataManager.Instance()?.CheatSettingsData == null) return "error: no game loaded";
            if (a.Length == 1 && a[0] is ("free" or "lock")) freed = a[0] == "free";
            else if (a.Length == 2)
            {
                float rate = float.Parse(a[1], System.Globalization.CultureInfo.InvariantCulture);
                switch (a[0])
                {
                    case "exp": client.SetExpRate(rate); break;
                    case "gil": client.SetGilRate(rate); break;
                    case "abp": client.SetAbpRate(rate); break;
                    case "magic": client.SetMagicProficiencyRate(rate); break;
                    default: return $"error: no booster {a[0]}";
                }
            }
            return $"boosters: {(On ? "locked" : "the player's")}: {Describe()}";
        }
    }
}
