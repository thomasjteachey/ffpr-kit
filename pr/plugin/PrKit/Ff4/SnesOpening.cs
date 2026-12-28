#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using HarmonyLib;
using Last.Battle;
using Last.Data.Master;

namespace PrKit.Ff4
{
    // How a battle begins, where a mod's code on the SNES changes it ("ff4_battle" of the port; ids are the PR's):
    //   "late": {"<monster party>": 511}
    //        the monsters act at once, the party's first turns come after that many ticks of the SNES's timers
    //   "opening": [{"ability": 457, "who": 4, "job": 4, "chance": 64, "when": 8, "off": [condition type..]}]
    //        in a battle one can run from and without a boss: that character casts it on every monster before anyone's turn,
    //        `chance` of 256, while the event switch is set and none of the conditions is on them
    public static class SnesOpening
    {
        const float Full = 100f;

        static Dictionary<int, int> late = new Dictionary<int, int>();
        static List<JsonElement> openings = new List<JsonElement>();

        public static string Apply(Harmony h)
        {
            var said = new List<string>();
            if (SnesBattle.Part("late") is JsonElement parties)
            {
                foreach (var p in parties.EnumerateObject()) late[int.Parse(p.Name)] = p.Value.GetInt32();
                said.Add($"{late.Count} battles begun late: " + new HookGroup(h, typeof(SnesOpening), "FF IV late starts")
                    .Add(typeof(BattleController), "InitBattleFormation", postfix: nameof(Formation_Postfix)).Apply());
            }
            if (SnesBattle.Part("opening") is JsonElement { ValueKind: JsonValueKind.Array } list)
            {
                openings = list.EnumerateArray().ToList();
                BattleLifecycle.FormationReady += Open;
                said.Add($"{openings.Count} opening acts");
            }
            return said.Count == 0 ? "the game's own" : string.Join("; ", said);
        }

        // The game has just set everyone's gauge by the kind of attack.
        public static void Formation_Postfix()
        {
            try
            {
                var battle = BattlePlugManager.Instance();
                int party = BattleLedger.PartyId(battle) ?? 0;
                if (!late.TryGetValue(party, out int ticks) || battle.BattleProgress?.TryCast<BattleProgressATB>() is not BattleProgressATB atb) return;
                var players = BattleProbes.Players().ToList();
                foreach (var u in players)
                {
                    float turn = SnesTimers.Turn(u, players), gauge = Full - Full * ticks / turn;
                    atb.ChangeATBGaugeByUnitData(u, gauge);                  // the gauge fills from below nothing
                    Kit.Info($"[ff4battle] battle {party}: {Harness.Who(u)} starts {ticks} ticks late, a turn is {turn:0.0}: gauge {gauge:0}");
                }
                foreach (var u in BattleProbes.Enemies()) atb.ChangeATBGaugeByUnitData(u, Full);
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 late start", e); }
        }

        static void Open(BattlePlugManager battle)
        {
            try
            {
                var foes = BattleProbes.Enemies().Where(SnesActs.Stands).ToList();
                if (foes.Count == 0 || SnesMonsters.NoEscape || foes.Any(u => u.GetMonster()?.Boss > 0)) return;
                foreach (var o in openings)
                {
                    int when = SnesBattle.Number(o, "when", -1), job = SnesBattle.Number(o, "job"), chance = SnesBattle.Number(o, "chance");
                    if (when >= 0 && !SnesBattle.Switch(when)) continue;
                    var off = SnesBattle.Numbers(o, "off");
                    var who = BattleProbes.Players().FirstOrDefault(u => SnesActs.Hero(u) is { } hero && hero.characterStatusId == SnesBattle.Number(o, "who")
                        && (job == 0 || hero.JobId == job) && SnesActs.Stands(u) && !off.Any(c => SnesActs.Has(u, c)));
                    if (who == null) continue;
                    int roll = SnesBattle.Dice(0, 255), ability = SnesBattle.Number(o, "ability");
                    Kit.Info($"[ff4battle] opening act {ability} of {Harness.Who(who)}: {roll} under {chance} of 256{(roll < chance ? "" : ": not this time")}");
                    if (roll < chance) SnesActs.Queue(who, foes, PrKit.Master.Get<Ability>(ability), null);
                }
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 opening act", e); }
        }
    }
}
#endif
