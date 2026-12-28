#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using Last.Battle;
using Last.Data;
using Last.Defaine;

namespace PrKit.Ff4
{
    // The SNES's monsters have a front and a back row, as the party has; the remaster stands them all in front. Before every
    // attack (01/E988) the rightmost monster still there and everyone whose picture reaches to its left edge are the front
    // row, the others the back. A blow on the back row, or from it, has half the chance to hit unless its weapon reaches every
    // row, and finds twice the defence. The port's "ff4_battle" "forms" has, in the SNES's tiles:
    //   "left": {"<monster party>": [x..]}      where each monster's picture begins, in the order of "seats"
    //   "widths": {"<monster>": tiles}          how wide it is; one in its egg, or changed by a status, has that picture's width
    // Harness: `ff4rows`.
    public static class SnesRanks
    {
        const int Small = 2, Round = 4, Egg = 437;

        static readonly Dictionary<int, int[]> left = new Dictionary<int, int[]>();
        static readonly Dictionary<int, int> widths = new Dictionary<int, int>();
        static int[] here;

        public static string Apply()
        {
            if (SnesBattle.Part("forms") is not JsonElement forms) return "none";
            foreach (var (party, of) in SnesBattle.Rows(forms, "left")) left[party] = of.EnumerateArray().Select(x => x.GetInt32()).ToArray();
            foreach (var (monster, w) in SnesBattle.Rows(forms, "widths")) widths[monster] = w.GetInt32();
            if (left.Count == 0) return "the game's own (one row)";
            BattleLifecycle.Entered += b => here = left.TryGetValue(BattleLedger.PartyId(b) ?? 0, out var x) ? x : null;
            BattleLifecycle.Exited += _ => here = null;
            Harness.Register("ff4rows", _ => "ff4 rows: " + (here == null ? "one" : string.Join(", ", Enemies().Select(e =>
                $"{Harness.Who(e)} slot {e.UniqueId} x {Left(e)} wide {Width(e)} {(Behind(e) ? "back" : "front")}"))), "ff4rows: the row each monster stands in");
            return $"{left.Count} battles, {widths.Count} monsters";
        }

        static IEnumerable<BattleEnemyData> Enemies() =>
            BattleProbes.Enemies().Where(SnesActs.Stands).Select(u => u.TryCast<BattleEnemyData>()).Where(e => e != null && Left(e) >= 0);

        static int Left(BattleEnemyData e) => SnesForms.Order(e.UniqueId) is int n and >= 0 && n < here.Length ? here[n] : -1;

        static int Width(BattleEnemyData e)
        {
            var has = SnesFight.Statuses(e.BattleUnitDataInfo?.Parameter);
            return has.Contains(Egg) ? Round : has.Contains(SnesFight.Frog) || has.Contains(SnesFight.Mini) ? Small : has.Contains(SnesFight.Pig) ? Round
                 : widths.TryGetValue(e.GetMonster()?.Id ?? 0, out int w) ? w : Round;
        }

        static bool Behind(BattleEnemyData e)
        {
            int first = -1;
            foreach (var other in Enemies()) first = Math.Max(first, Left(other));
            return SnesFightRules.InBackRow(Left(e), Width(e), first);
        }

        // whether the attacker or the target of a blow stands in the back row: the party's own row, or a monster's as above
        internal static bool Back(CharacterParameterBase who, Last.Defaine.User.CorpsId party)
        {
            if (party == Last.Defaine.User.CorpsId.Back) return true;
            return here != null && SnesBattle.UnitOf(who)?.TryCast<BattleEnemyData>() is { } e && Left(e) >= 0 && Behind(e);
        }

        // the first place in the party (the middle one) hits a quarter better, and so does the first monster of the formation
        internal static bool First(CharacterParameterBase who, bool leader) =>
            SnesBattle.UnitOf(who)?.TryCast<BattleEnemyData>() is { } e && SnesForms.Order(e.UniqueId) is int n and >= 0 ? n == 0 : leader;
    }
}
#endif
