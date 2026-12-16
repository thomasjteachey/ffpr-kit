using System;
using System.Linq;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Data.Master;
using Last.Management;
using UnityEngine;

namespace PrKit.Ff6
{
    // The harness's `swdtech <1-8> [off] [p<n>]` (any FF6 mod that registers HarnessBattle; a mod's own check is
    // its bushido_charge test): in a battle, the party member's (p0 by default) ATB is filled, the monsters stopped and
    // kept alive, the other party members' gauges held at 0, and the technique queued through the ATB's own input (BattleProgressATB.SetActData); its charge is
    // timed from the queue to the act leaving the chant list, in game time, at Active and the battle speed x1. The
    // answer gives it beside the mod's SNES (SnesSwdTech: the gauge rule + the wait, SnesSwdTechRules' measured
    // frames) and "ok" within 0.1 s; `off` times the game's own chant (SnesSwdTech off). Oblivion (instant death)
    // acts as Fang once its chant is set, so the monsters stay.
    public static class HarnessSwdTech
    {
        static bool registered;
        static BattlePlayerData hero;
        static BattleActData act;
        static int n, phase, savedMode = -1, savedSpeed = -1;
        static bool off, wasEnabled;
        static float settle, tSet, chant, paused, frozen, actingSince;
        static bool quickfill;
        static float startReal, startGame;

        public static void Register()
        {
            if (registered) return;
            registered = true;
            Harness.Register("swdtech", Run, "swdtech <1-8> [off] [p<n>]: time that Bushido technique's charge in this battle against the mod's SNES (off: the game's own chant)");
        }

        static BattleProgressATB Atb() => BattlePlugManager.Instance()?.BattleProgress?.TryCast<BattleProgressATB>();

        static bool Has(BattleUnitData u, int type) =>
            u?.BattleUnitDataInfo?.Parameter?.CurrentConditionList?.ToArray().Any(c => c != null && c.ConditionType == type) ?? false;

        static void Hold()
        {
            var foes = BattlePlugManager.Instance()?.GetEnemyUnits();
            if (foes != null)
                foreach (var e in foes)
                {
                    if (e == null) continue;
                    var ep = e.BattleUnitDataInfo?.Parameter;
                    if (ep == null || ep.CurrentHP <= 0) continue;
                    if (!Has(e, 17)) BattleUtility.AddCondition(e, (Last.Defaine.ConditionType)17);   // Stop
                    if (ep.BaseMaxHp < 30000) ep.BaseMaxHp = 30000;
                    if (ep.CurrentHP < ep.ConfirmedMaxHp()) ep.CurrentHP = ep.ConfirmedMaxHp();
                }
            // the other party members' gauges held at 0 (as the SNES harness does): no turn of theirs stops the clock
            // (Wait, a mod's nATB) or acts in the middle of the timing
            var atb = Atb();
            var party = BattlePlugManager.Instance()?.GetPlayerUnits();
            if (atb != null && party != null)
                foreach (var u in party)
                    if (u != null && hero != null && u.Pointer != hero.Pointer && atb.GetAtbGaugeByUnitData(u) > 0f) atb.ChangeATBGaugeByUnitData(u, 0f);
            var hp = hero?.BattleUnitDataInfo?.Parameter;
            if (hp != null && hp.CurrentHP < hp.ConfirmedMaxHp()) hp.CurrentHP = hp.ConfirmedMaxHp();
        }

        static float ChantOf(BattleUnitData u)
        {
            var list = Atb()?.chantingInfo;
            if (list == null || u == null) return -1;
            for (int i = 0; i < list.Count; i++)
                if (list[i]?.actData?.AttackUnitData != null && list[i].actData.AttackUnitData.Pointer == u.Pointer) return list[i].time;
            return -1;
        }

        static void Restore()
        {
            SnesSwdTech.Enabled = wasEnabled;
            var cfg = UserDataManager.Instance()?.Config;
            if (cfg != null && savedMode >= 0) cfg.BattleModeIndex = savedMode;
            if (cfg != null && savedSpeed >= 0) cfg.BattleSpeed = savedSpeed;
            savedMode = savedSpeed = -1;
        }

        static string Done(string answer)
        {
            Restore();
            Kit.Info($"{SnesSwdTech.Tag} {answer}");
            return answer;
        }

        static string Run(string[] a, int tick)
        {
            try
            {
                var battle = BattlePlugManager.Instance();
                var atb = Atb();
                if (tick == 0)
                {
                    if (a.Length < 1 || !int.TryParse(a[0], out n) || n < 1 || n > 8) return "error: swdtech <1-8> [off] [p<n>]";
                    off = a.Contains("off");
                    var who = a.FirstOrDefault(x => x.StartsWith("p"));
                    hero = HarnessBattle.Unit(who ?? "p0")?.TryCast<BattlePlayerData>();
                    var cfg = UserDataManager.Instance()?.Config;
                    if (battle == null || !battle.IsBattle() || atb == null || hero == null || cfg == null) return "error: swdtech: no battle with that party member";
                    wasEnabled = SnesSwdTech.Enabled;
                    SnesSwdTech.Enabled = !off;
                    savedMode = cfg.BattleModeIndex; savedSpeed = cfg.BattleSpeed;
                    cfg.BattleModeIndex = 0;                      // Active
                    cfg.BattleSpeed = 2;                          // x1 (GetBattleSpeedByConfigValue)
                    phase = 0;
                    settle = Time.time + 0.3f;
                    actingSince = Time.time;
                    startReal = Time.unscaledTime; startGame = Time.time;
                    act = null;
                    Hold();
                    return null;
                }
                if (battle == null || !battle.IsBattle() || atb == null) return Done("swdtech: FAIL the battle ended");
                Hold();
                float now = Time.time;
                if (Time.unscaledTime - startReal > 100f)                    // before the harness's own 120 s
                    return Done($"swdtech: FAIL stuck in phase {phase}: gauge {atb.GetAtbGaugeByUnitData(hero):0.0}, chanting {atb.IsChantTimeActDataByUnit(hero)}, " +
                                $"acting {SnesActionFreeze.Acting}, paused {SnesBattleClock.Paused()}, game time {now - startGame:0.0} s of {Time.unscaledTime - startReal:0.0} real, timeScale {Time.timeScale}");
                if (phase == 0)                                   // the last act done and the gauge full, then queue
                {
                    if (now < settle) return null;
                    if (atb.IsChantTimeActDataByUnit(hero) && now < settle + 10f) return null;
                    if (!SnesActionFreeze.Acting) actingSince = now;
                    // no action playing (a mod's / a mod's nATB hold time through one: SnesActionFreeze; 20 s at most)
                    if (SnesActionFreeze.Acting && now < actingSince + 20f) { settle = now + 0.3f; return null; }
                    if (atb.GetAtbGaugeByUnitData(hero) < 100f) { atb.ChangeATBGaugeByUnitData(hero, 100f); settle = now + 0.3f; return null; }
                    var enemy = battle.GetEnemyUnits()?.ToArray().FirstOrDefault(e => e != null && e.BattleUnitDataInfo?.Parameter?.CurrentHP > 0);
                    var cmd = Master.Get<Command>(SnesSwdTech.Command);
                    var ab = Master.Get<Ability>(SnesSwdTech.FirstAbility + n - 1);
                    if (enemy == null || cmd == null || ab == null) return Done($"swdtech: FAIL monster {enemy != null}, command {cmd != null}, ability {ab != null}");
                    var abilities = new Il2CppSystem.Collections.Generic.List<Ability>();
                    abilities.Add(ab);
                    var targets = new Il2CppReferenceArray<BattleUnitData>(1);
                    targets[0] = enemy;
                    act = new BattleActData(hero, targets, cmd, abilities, BattleActData.ActType.Normal,
                        BattleActData.TargetType.SingleEnemy, BattleActData.ArmType.Right, (BattleActData.ActAbilityType)0, 1, false);
                    atb.SetActData(act);
                    tSet = now;
                    chant = -1;
                    paused = frozen = 0;
                    quickfill = SnesSwdTech.QuickfillAfter(hero) > 1;   // a mod's: the other gauges held at 0, no one else's turn up
                    phase = 1;
                    return null;
                }
                float c = ChantOf(hero);
                if (SnesBattleClock.Paused()) paused += Time.deltaTime;          // the game's own pause (Wait's menus)
                else if (SnesActionFreeze.Held()) frozen += Time.deltaTime;      // an action holding time (nATB)
                if (c >= 0)
                {
                    if (chant < 0 || c > chant) chant = c;
                    if (n == 8 && act?.abilityList != null && act.abilityList.Count > 0 && act.abilityList[0]?.Id == SnesSwdTech.FirstAbility + 7)
                        act.abilityList[0] = Master.Get<Ability>(SnesSwdTech.FirstAbility);
                    if (now - tSet > 60f) return Done($"swdtech: FAIL technique {n} still charging after 60 s");
                    return null;
                }
                if (chant < 0 && now - tSet < 1f) return null;    // not in the list yet (or no chant at all)
                float measured = now - tSet;
                string held = paused + frozen > 0.01f ? $" (the clock held {paused:0.00} s paused, {frozen:0.00} s for actions)" : "";
                var p = hero.BattleUnitDataInfo.Parameter;
                double snes = SnesSwdTech.SnesSeconds(hero, n - 1, quickfill);
                int wait = Master.Get<Ability>(SnesSwdTech.FirstAbility + n - 1)?.AbilityWait ?? -1;
                bool ok = off || Math.Abs(measured - snes) < 0.1;
                return Done($"swdtech: technique {n} charged {measured:0.00} s{held}{(off ? " (the game's own chant)" : "")}; the SNES's {snes:0.00} s " +
                            $"({SnesSwdTech.Gauge()}, {SnesSwdTech.KnownOf(hero)} known, wait ${SnesSwdTech.Wait():X2}, Speed {p.ConfirmedAgility()}{(quickfill ? ", Quickfill" : "")}); " +
                            $"chant {chant:0.00}, ability_wait {wait} {(ok ? "ok" : "FAIL")}");
            }
            catch (Exception e) { return Done($"swdtech: FAIL {e.GetType().Name}: {e.Message}"); }
        }
    }
}
