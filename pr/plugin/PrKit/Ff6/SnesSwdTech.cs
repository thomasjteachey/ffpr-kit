using System;
using HarmonyLib;
using Last.Battle;
using Last.Management;

namespace PrKit.Ff6
{
    // Bushido's charge = the mod's SNES SwdTech (players of a mod reported 2026-12-03: "swdtek 7 though is much
    // slower" than on the SNES with its fast-SwdTech option; fixed since, so every mod times it by its ROM).
    // The PR picks the technique from a list and charges it as the act's chant (BattleProgressATBFF6.
    // GetChantingTime: ability_wait seconds for a Bushido command, 1-4 s, no Speed, Haste or Slow term); the
    // SNES fills a gauge first and then waits the command's $322C (SnesSwdTechRules). Here the chant becomes
    // that gauge for the technique picked + the wait. A copied (Mimic) or manipulated Bushido keeps its chant.
    // A mod sets On, its Gauge rule and Tag, then Patch (a postfix after the kit's SnesAtb), or calls Retime
    // from a chant postfix of its own (a mod's wait gauge, which draws the chant as a bar).
    public static class SnesSwdTech
    {
        public const int Command = SnesSwdTechRules.Command, FirstAbility = SnesSwdTechRules.FirstAbility;

        public static Func<bool> On = () => false;
        public static Func<SnesSwdTechRules.Gauge> Gauge = () => SnesSwdTechRules.Gauge.Vanilla;
        // SwdTech's $322C: the kit's command table by default (a mod's own values overwrite it there)
        public static Func<int> Wait = () => SnesAtbRules.CommandWait.TryGetValue(Command, out var w) ? w : 16;
        public static string Tag = "[kit]";
        public static bool Enabled = true;          // a headless check turns it off to measure the game's own
        // A mod's 24 still frames after the pick (SnesSwdTechRules' wait-still constant) held as stopped time by the mod
        // (SnesActionFreeze.HoldFor after every pick): the chant leaves them out, the charge stays the SNES's
        public static Func<bool> StillHeld = () => false;
        public static int Retimed;

        public static void Patch(Harmony h)
        {
            var m = AccessTools.Method(typeof(BattleProgressATBFF6), "GetChantingTime");
            if (m == null) throw new MissingMethodException("BattleProgressATBFF6.GetChantingTime");
            // after the kit's SnesAtb postfix (it sets the command wait; this sets the whole charge)
            h.Patch(m, postfix: new HarmonyMethod(typeof(SnesSwdTech), nameof(Chanting_Postfix)) { priority = Priority.Last });
            Kit.Info($"{Tag} SwdTech: Bushido charges as the SNES's gauge (the mod's rule) + its wait");
        }

        public static void Chanting_Postfix(BattleActData battleActData, ref float __result) => Retime(battleActData, ref __result);

        // the techniques the unit knows (1-8; a mod's gauge may step by it)
        public static int KnownOf(BattleUnitData u)
        {
            int n = 0;
            var list = u?.TryCast<BattlePlayerData>()?.ownedCharacterData?.OwnedAbilityList;
            if (list != null)
                foreach (var o in list)
                {
                    int id = o?.Ability?.Id ?? 0;
                    if (id >= FirstAbility && id < FirstAbility + SnesSwdTechRules.Techniques) n++;
                }
            return Math.Max(1, Math.Min(SnesSwdTechRules.Techniques, n));
        }

        // the SNES's charge for technique index n (0-7) by this unit: its Speed, Haste and Slow, the techniques it knows
        public static double SnesSeconds(BattleUnitData u, int n, bool quickfill = false)
        {
            var p = u.BattleUnitDataInfo.Parameter;
            bool haste = false, slow = false;
            var list = p.CurrentConditionList;
            if (list != null)
                foreach (var c in list)
                {
                    if (c == null) continue;
                    if (c.ConditionType == SnesAtbRules.HasteType) haste = true;
                    else if (c.ConditionType == SnesAtbRules.SlowType) slow = true;
                }
            var g = Gauge();
            int known = g == SnesSwdTechRules.Gauge.ByTechsKnown ? KnownOf(u) : SnesSwdTechRules.Techniques;
            return SnesSwdTechRules.ChargeSeconds(n, g, known, Wait(), p.ConfirmedAgility(), haste, slow, quickfill);
        }

        // A mod's Quickfill factor once this unit's command is chosen: the other characters waiting for a command (the
        // chant is asked for while the chooser may still be in the queue; the queue empties right after)
        public static int QuickfillAfter(BattleUnitData u)
        {
            if (!SnesQuickfill.On()) return 1;
            var p = BattlePlugManager.Instance()?.BattleProgress?.TryCast<BattleProgressATB>();
            var stack = p?.battleATBOrderUiStack?.orderUiStack;
            int others = 0;
            if (stack != null)
                foreach (var w in stack)
                    if (w != null && (u == null || w.Pointer != u.Pointer)) others++;
            return SnesAtbRules.QuickfillFactor(others);
        }

        // true when the act is a character's Bushido and `chant` is now its SNES charge
        public static bool Retime(BattleActData act, ref float chant)
        {
            try
            {
                if (!Enabled || !On() || act == null || !SnesAtb.CommandWaits) return false;
                if ((act.Command?.Id ?? 0) != Command || act.isCopiedAct || act.isManipulateAttack) return false;
                var abilities = act.abilityList;
                var ab = abilities != null && abilities.Count > 0 ? abilities[0] : null;
                int n = (ab?.Id ?? 0) - FirstAbility;
                if (n < 0 || n >= SnesSwdTechRules.Techniques) return false;
                var u = act.AttackUnitData;
                if (u?.BattleUnitDataInfo?.Parameter == null || u.TryCast<BattlePlayerData>() == null) return false;
                double secs = SnesSeconds(u, n);
                // the chant counts down on the battle clock, which a mod's Quickfill runs x2 (SnesQuickfill) while no one's
                // turn is up: the gauge's real frames are given x that factor, so only the wait part goes double
                int q = QuickfillAfter(u);
                if (q > 1) secs += SnesSwdTechRules.RealSeconds(n, Gauge(), Gauge() == SnesSwdTechRules.Gauge.ByTechsKnown ? KnownOf(u) : SnesSwdTechRules.Techniques) * (q - 1);
                if (Gauge() == SnesSwdTechRules.Gauge.ByTechsKnown && StillHeld()) secs -= SnesSwdTechRules.KnownWaitStill / SnesSwdTechRules.Fps * q;
                float speed = BattleUtility.GetBattleSpeedByConfigValue(UserDataManager.Instance()?.Config?.BattleSpeed ?? 2);
                float was = chant;
                chant = (float)(secs * speed);               // the chant counts down at the battle speed
                Retimed++;
                if (Retimed <= 3)
                    Kit.Info($"{Tag} Bushido: technique {n + 1} charges {secs:0.00} s (the SNES's gauge, {Gauge()}, + its wait; the chant was {was:0.00})");
                return true;
            }
            catch (Exception e) { Hooks.WarnOnce("swdtech", e); return false; }
        }
    }
}
