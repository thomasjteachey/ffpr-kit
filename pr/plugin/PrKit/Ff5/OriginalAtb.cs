#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;
using System.IO;
using HarmonyLib;
using Last.Battle;
using Last.Management;
using UnityEngine;
using R = PrKit.Ff5.OriginalAtbRules;

namespace PrKit.Ff5
{
    // FF V's SNES ATB in place of the PR's, for an installed SNES port whose combat.json says "atb": "snes" (a seed
    // option can turn it on or off later: Set). The numbers are in OriginalAtbRules.
    //  * After a turn a unit's gauge restarts part of the way up (the SNES's wait from Agility and Weight), and every
    //    gauge fills at one rate; Haste and Slow change the wait. Quick's full gauge is left full.
    //  * A battle starts each unit at its wait (the opening's extra wait for the surprised side; the Masamune's holder
    //    full), then moves every gauge on to the first turn. Monsters' Agility varies by -1..+1 per battle.
    //  * A character's turn starts with the SNES's short pause (by the battle-speed setting), skipped while running.
    //  * The SNES's command waits (Jump, Focus, Iainuki, Aim, Check, Scan, Recover, Revive, Mimic) and Sing's pace.
    // Works with a plugin that holds battle time (BattleTimeHooks, a Pause battle mode): the fill hook runs at normal
    // priority, before a hold's Priority.Last postfix zeroes it; the turn-start pause is dropped while time is held
    // (the whole turn is already stopped); Sing's extra count skips held frames.
    //
    // Ported from FF5PR.OriginalATB by Tranquilite0 (github.com/Tranquilite0/FF5PR.OriginalATB), under its license:
    //
    //   MIT License
    //
    //   Copyright (c) 2026 Joe S.
    //
    //   Permission is hereby granted, free of charge, to any person obtaining a copy
    //   of this software and associated documentation files (the "Software"), to deal
    //   in the Software without restriction, including without limitation the rights
    //   to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    //   copies of the Software, and to permit persons to whom the Software is
    //   furnished to do so, subject to the following conditions:
    //
    //   The above copyright notice and this permission notice shall be included in all
    //   copies or substantial portions of the Software.
    //
    //   THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    //   IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    //   FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    //   AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    //   LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    //   OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    //   SOFTWARE.
    public static class OriginalAtb
    {
        public const string PortKey = "atb";                 // combat.json: "snes" on, "pr" off
        const string ForcedKey = "prkit.ff5.atb.forced";      // "snes" / "pr" / null (AppDomain: any plugin's Set)
        const string ForcedByKey = "prkit.ff5.atb.forced_by";
        const string ClaimKey = "prkit.ff5.atb.host";

        public static string State = "not started";
        // what happened (harness `atb`, tests)
        public static int Resets, Fills, Openings, Advances, Delays, DelayFrames, DelaysDropped, Chants, Rescales, Songs;
        public static string LastOpening = "";

        static bool started;
        static int onFrame = -1;
        static bool onNow;

        // On this frame (asked once a frame: the fill hook runs per unit per frame)
        public static bool On
        {
            get
            {
                int f = Time.frameCount;
                if (f != onFrame) { onFrame = f; onNow = Decide(out _); }
                return onNow;
            }
        }

        // A mod's own switch (a seed option): true = the SNES's ATB, false = the PR's, null = back to the port's choice.
        public static void Set(bool? on, string by = null)
        {
            var d = AppDomain.CurrentDomain;
            lock (d)
            {
                d.SetData(ForcedKey, on == null ? null : on.Value ? "snes" : "pr");
                d.SetData(ForcedByKey, on == null ? null : by ?? Kit.ModName);
            }
            onFrame = -1;
            Kit.Info("[atb] " + Status());
        }

        public static string Status()
        {
            bool on = Decide(out string why);
            return $"{(on ? "the SNES's ATB" : "the PR's ATB")} ({why}); {State}";
        }

        static bool Decide(out string why)
        {
            var d = AppDomain.CurrentDomain;
            if (d.GetData(ForcedKey) is string f) { why = "set by " + (d.GetData(ForcedByKey) as string ?? "a mod"); return f == "snes"; }
            string p = CombatRules.PortValue(PortKey);
            if (p != null)
            {
                string folder = CombatRules.PortFolder;
                why = (folder != null ? Path.GetFileName(folder) + "'s " : "the port's ") + CombatRules.PackageFile;
                return p == "snes";
            }
            why = "no port asks for it";
            return false;
        }

        // FeatureHost.ApplyAll (FF V builds): one plugin a process installs the hooks, when an installed port's
        // combat.json names the ATB (on or off: a seed option may switch it later)
        public static void Start(Harmony h)
        {
            if (started) return;
            started = true;
            // none: Start may look again (FeatureHost.ReloadPort, a port installed while the game runs)
            if (CombatRules.PortValue(PortKey) == null) { State = "no port's " + CombatRules.PackageFile + " names it: not hooked"; started = false; return; }
            // the plugin that ships the port hooks it (PortClaim); another copy only when none does
            string folder = CombatRules.PortFolder;
            var turn = PortClaim.Check(folder, () => Start(h), out string why);
            if (turn != PortClaim.Turn.Claim)
            {
                State = why;
                if (turn == PortClaim.Turn.Wait) started = false;   // the retry starts it again on the first frame
                return;
            }
            var d = AppDomain.CurrentDomain;
            lock (d)
            {
                if (d.GetData(ClaimKey) != null) { State = PortClaim.Taken("atb", d.GetData(ClaimKey) as string, folder); return; }
                d.SetData(ClaimKey, Kit.ModName);
            }
            var t = typeof(OriginalAtb);
            var missing = new List<string>();
            void Need(bool ok, string what) { if (!ok) missing.Add(what); }
            Need(Hooks.Patch(h, typeof(BattleProgressATBFF0), "ATBCalc", t, postfix: nameof(ATBCalc_Postfix)), "fill");
            Need(Hooks.Patch(h, typeof(BattleProgressATB), "ActExectionEndDelegate", t, postfix: nameof(ActEnd_Postfix)), "turn reset");
            Need(Hooks.Patch(h, typeof(BattleConditionController), "RemoveFunction", t, postfix: nameof(ConditionRemoved_Postfix)), "status reset");
            Need(Hooks.Patch(h, typeof(BattleProgressATB), "SetPreeMptive", t, prefix: nameof(SetPreeMptive_Prefix)), "opening");
            Need(Hooks.Patch(h, typeof(BattleController), "StartInBattle", t, prefix: nameof(StartInBattle_Prefix)), "first turn");
            Need(Hooks.Patch(h, typeof(BattleStatusControl), "CreateBattleEnemyData", t, postfix: nameof(CreateEnemy_Postfix)), "monster Agility");
            Need(Hooks.Patch(h, typeof(SongConditionFunction), "Start", t, postfix: nameof(SongStart_Postfix)), "Sing");
            Need(Hooks.Patch(h, typeof(SongConditionFunction), "Update", t, prefix: nameof(SongUpdate_Prefix)), "Sing pace");
            Need(PatchChant(h), "command waits");
            var info = typeof(Last.UI.KeyInput.BattleInfomationController);
            Need(Hooks.Patch(h, info, "NonInit", t, postfix: nameof(TurnEnded_Postfix)), "turn end");
            Need(Hooks.Patch(h, info, "CommandSelectInit", t, postfix: nameof(CommandSelect_Postfix)), "turn start");
            Need(Hooks.Patch(h, typeof(BattleProgressATB), "Update", t, prefix: nameof(Update_Prefix)), "turn pause");
            Need(Hooks.Patch(h, typeof(BattlePlugManager), "Start", t, postfix: nameof(BattleStart_Postfix)), "battle start");
            State = $"hooked in {Kit.ModName}" + (missing.Count > 0 ? "; missing: " + string.Join(", ", missing) : "");
            Harness.Register("atb", Command, "atb [status|snes|pr|port]: FF V's SNES ATB (OriginalAtb) and its counts");
            Kit.Info("[atb] " + Status());
        }

        // the act's chant time: the most derived GetChantingTime this game declares
        static bool PatchChant(Harmony h)
        {
            var args = new[] { typeof(BattleActData) };
            foreach (var type in new[] { typeof(BattleProgressATBFF0), typeof(BattleProgressATB), typeof(BattleProgress) })
            {
                var m = AccessTools.DeclaredMethod(type, "GetChantingTime", args);
                if (m != null) return Hooks.Patch(h, m, typeof(OriginalAtb), postfix: nameof(Chant_Postfix));
            }
            return false;
        }

        static BattleProgressATB Progress() => BattlePlugManager.Instance()?.BattleProgress?.TryCast<BattleProgressATB>();

        static float Max => BattleProgressATB.MaxATBGauge;

        static float PerSecond() =>
            R.FillPerSecond(BattleProgressATBFF0.UpdateFPSATB, BattlePlugManager.Instance()?.ATBSpeed ?? 1f);

        // the gauge a unit restarts at
        static float StartGauge(BattleUnitData u, int penalty = 0)
        {
            var p = u.BattleUnitDataInfo.Parameter;
            return R.StartGauge(R.Wait(p.ConfirmedAgility(), p.ConfirmedWeight(), u.timeMagnification, penalty), Max);
        }

        static List<BattleUnitData> Units(BattleProgressATB atb)
        {
            var list = new List<BattleUnitData>();
            var g = atb?.gaugeStatusDictionary;
            if (g == null) return list;
            foreach (var kv in g) if (kv.Key != null) list.Add(kv.Key);
            return list;
        }

        // Every gauge fills at one rate (a unit the game gives no fill, stopped or fallen, still gets none).
        // Haste or Slow taking hold mid-wait scales the rest of the wait. The game's setter (SetTimeMagnification) is
        // too short to hook, so a unit's magnification is watched here and the change goes into this frame's fill,
        // which holds whether the game reads the gauge before or after asking for it.
        static readonly Dictionary<IntPtr, float> magnifications = new Dictionary<IntPtr, float>();

        public static void ATBCalc_Postfix(BattleUnitData __0, ref float __result)
        {
            try
            {
                if (__0 == null || !On) return;
                if (BattleTimeHooks.TimeHeld()) return;      // a held frame's fill is zeroed: the change waits for the next one
                float rescale = 0f, tm = __0.timeMagnification;
                if (magnifications.TryGetValue(__0.Pointer, out float was) && was != tm)
                {
                    var atb = Progress();
                    if (atb != null)
                    {
                        float cur = atb.GetAtbGaugeByUnitData(__0);
                        rescale = R.Rescale(cur, Max, tm) - cur;
                        if (rescale != 0f) Rescales++;
                    }
                }
                magnifications[__0.Pointer] = tm;
                if (__result <= 0f) return;
                float v = PerSecond() * Time.deltaTime;
                __result = (v == 0f ? 0.01f : v) + rescale;
                Fills++;
            }
            catch (Exception e) { Hooks.WarnOnce("atb.fill", e); }
        }

        // after a turn the gauge restarts at the unit's wait (Quick's full gauge stays full)
        public static void ActEnd_Postfix(BattleProgressATB __instance, BattleUnitData __0)
        {
            try
            {
                if (__0 == null || __instance == null || !On) return;
                if (__instance.GetAtbGaugeByUnitData(__0) >= Max) return;
                __instance.ChangeATBGaugeByUnitData(__0, StartGauge(__0));
                Resets++;
            }
            catch (Exception e) { Hooks.WarnOnce("atb.reset", e); }
        }

        // a status that emptied the gauge (Stop, Paralyze...) ending: the gauge restarts at the wait
        public static void ConditionRemoved_Postfix(BattleUnitData __0)
        {
            try
            {
                if (__0 == null || !On) return;
                var atb = Progress();
                if (atb == null || atb.GetAtbGaugeByUnitData(__0) != 0f) return;
                atb.ChangeATBGaugeByUnitData(__0, StartGauge(__0));
                Resets++;
            }
            catch (Exception e) { Hooks.WarnOnce("atb.status", e); }
        }

        static BattlePopPlug.PreeMptiveState opening;

        // the opening read for the first turn's waits; the PR's own opening gauges skipped
        public static bool SetPreeMptive_Prefix()
        {
            try
            {
                opening = BattlePlugManager.Instance()?.BattlePopPlug?.GetResult() ?? BattlePopPlug.PreeMptiveState.Normal;
                return !On;
            }
            catch (Exception e) { Hooks.WarnOnce("atb.opening", e); return true; }
        }

        public static void StartInBattle_Prefix()
        {
            try
            {
                if (!On) return;
                var atb = Progress();
                if (atb == null) return;
                var units = Units(atb);
                bool back = opening == BattlePopPlug.PreeMptiveState.BackAttack;
                bool party = opening == BattlePopPlug.PreeMptiveState.PreeMptive;
                bool enemy = opening == BattlePopPlug.PreeMptiveState.EnemyPreeMptive;
                foreach (var u in units)
                {
                    if (FirstTurnWeapon(u)) { atb.ChangeATBGaugeByUnitData(u, Max); continue; }
                    int penalty = R.OpeningWait(back, party, enemy, u.GetOwnedCharacterData() != null, u.GetMonster() != null);
                    atb.ChangeATBGaugeByUnitData(u, StartGauge(u, penalty));
                }
                Openings++;
                LastOpening = opening.ToString();
                // on to the first turn: every gauge gains the time the fullest one needs
                float rate = PerSecond(), soonest = float.MaxValue;
                foreach (var u in units) soonest = Math.Min(soonest, R.SecondsToTurn(atb.GetAtbGaugeByUnitData(u), Max, rate));
                if (soonest <= 0f || soonest == float.MaxValue) return;
                foreach (var u in units) atb.ChangeATBGaugeByUnitData(u, atb.GetAtbGaugeByUnitData(u) + rate * soonest);
                Advances++;
            }
            catch (Exception e) { Hooks.WarnOnce("atb.first", e); }
        }

        static bool FirstTurnWeapon(BattleUnitData u)
        {
            var c = u.GetOwnedCharacterData();
            if (c?.EquipmentData == null) return false;
            foreach (var kv in c.EquipmentData)
                if (kv.Value != null && kv.Value.Weapon != null && kv.Value.ItemId == R.FirstTurnWeapon) return true;
            return false;
        }

        public static void CreateEnemy_Postfix(BattleEnemyData __result)
        {
            try
            {
                if (__result == null || !On) return;
                __result.BattleUnitDataInfo.Parameter.BaseAgility += UnityEngine.Random.Range(-1, 2);
            }
            catch (Exception e) { Hooks.WarnOnce("atb.agility", e); }
        }

        public static void SongStart_Postfix(SongConditionFunction __instance)
        {
            try { if (__instance != null && On) __instance.updateCycle = R.SongCycle; }
            catch (Exception e) { Hooks.WarnOnce("atb.song", e); }
        }

        public static void SongUpdate_Prefix(SongConditionFunction __instance)
        {
            try
            {
                if (__instance == null || !On) return;
                var u = __instance.BattleUnitData;
                if (u == null || __instance.currentTime >= __instance.updateCycle || u.timeMagnification == 1f) return;
                if (BattleTimeHooks.TimeHeld()) return;
                __instance.currentTime += R.SongExtra(BattlePlugManager.Instance()?.ATBSpeed ?? 1f, Time.deltaTime, u.timeMagnification);
                Songs++;
            }
            catch (Exception e) { Hooks.WarnOnce("atb.songpace", e); }
        }

        public static void Chant_Postfix(BattleActData __0, ref float __result)
        {
            try
            {
                if (__0 == null || !On) return;
                var list = __0.abilityList;
                if (list == null || list.Count == 0 || list[0] == null) return;
                if (!R.ChantTime.TryGetValue(list[0].Id, out float t)) return;
                __result = t;
                Chants++;
            }
            catch (Exception e) { Hooks.WarnOnce("atb.chant", e); }
        }

        // the turn-start pause
        static float delay;
        static bool newTurn = true;

        public static void TurnEnded_Postfix() { delay = 0f; newTurn = true; }

        public static void BattleStart_Postfix() { delay = 0f; newTurn = true; magnifications.Clear(); }

        public static void CommandSelect_Postfix()
        {
            try
            {
                if (!newTurn || !On) return;
                newTurn = false;
                delay = R.Delay(UserDataManager.Instance()?.Config?.BattleSpeed ?? 2);
                Delays++;
            }
            catch (Exception e) { Hooks.WarnOnce("atb.turnstart", e); }
        }

        // false: this frame's ATB update skipped (the pause counting down)
        public static bool Update_Prefix(BattleProgressATB __instance)
        {
            try
            {
                if (delay <= 0f) return true;
                if (!On) { delay = 0f; return true; }
                if (BattleTimeHooks.TimeHeld()) { delay = 0f; DelaysDropped++; return true; }   // the turn is held already
                if (__instance == null || !__instance.isEnabled) return true;
                var bm = BattlePlugManager.Instance();
                if (bm?.BattleActExection != null && bm.BattleActExection.GetStatingAct()) return true;
                if (!BattleUtility.IsStagingEnd()) return true;
                var ui = Last.UI.BattleUIManager.Instance;
                if (ui != null)
                {
                    var sys = SystemConfig.Instance();
                    if (sys != null && sys.ATBBattleType == ATBBattleType.Wait && ui.IsWaiting()) return true;
                    if (ui.IsForceWaiting() || ui.IsEscape()) return true;
                }
                delay -= Time.deltaTime;
                DelayFrames++;
                return false;
            }
            catch (Exception e) { Hooks.WarnOnce("atb.pause", e); delay = 0f; return true; }
        }

        static string Command(string[] a)
        {
            string sub = a.Length > 0 ? a[0].ToLowerInvariant() : "status";
            switch (sub)
            {
                case "snes": Set(true, "harness"); break;
                case "pr": Set(false, "harness"); break;
                case "port": Set(null); break;
                case "status": break;
                default: return "usage: atb [status|snes|pr|port]";
            }
            return $"atb: {Status()} | resets {Resets} fills {Fills} openings {Openings} ({LastOpening}) advances {Advances} " +
                   $"turn pauses {Delays} (frames {DelayFrames}, dropped while held {DelaysDropped}) chants {Chants} " +
                   $"haste/slow {Rescales} songs {Songs} | pause {delay:0.00}s";
        }
    }
}
#endif
