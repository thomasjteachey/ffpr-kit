#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using HarmonyLib;
using Last.Battle;
using Last.Data.Master;
using Last.Systems;

namespace PrKit.Ff4
{
    // Salve by the SNES's rule ("salve" of the port's "ff4_battle"; the remaster shares one Potion among the party):
    //   {"heals": {"<content used up>": <content>}, "hits": 16, "among": 5, "command": 23, "one": [content..], "raises": [content..]}
    // heals: what is used up works on everyone like that item. hits, among: with so many hits, shared among so many places (the
    // SNES counts the empty ones too) less the fallen, when "spells" has that item; without them everyone gets what the item heals. command: a command that takes an item
    // from the list (a port gives Salve such a row once a switch is set) uses it on the whole party, but for the ones in "one";
    // the fallen are only in it for an item that raises, and always count among the places.
    public static class SnesSalve
    {
        static readonly Dictionary<int, int> heals = new Dictionary<int, int>();
        static HashSet<int> one = new HashSet<int>(), raises = new HashSet<int>();
        static int command, hits, among;

        public static string Apply(Harmony h)
        {
            if (SnesBattle.Part("salve") is not JsonElement r) return "the game's own";
            if (r.TryGetProperty("heals", out var list)) foreach (var p in list.EnumerateObject()) heals[int.Parse(p.Name)] = p.Value.GetInt32();
            (command, hits, among) = (SnesBattle.Number(r, "command"), SnesBattle.Number(r, "hits"), SnesBattle.Number(r, "among"));
            (one, raises) = (SnesBattle.Numbers(r, "one"), SnesBattle.Numbers(r, "raises"));
            bool spreads = command > 0 && BattleActCreation.Observe(h, Spread);
            return new HookGroup(h, typeof(SnesSalve), "FF IV SNES Salve")
                .Add(typeof(CalcControllerProvider), "GetFixedRecoveryStatus", postfix: nameof(Shared_Postfix), args: new[] { typeof(int) }).Apply() +
                (spreads ? $"; command {command} takes items for everyone" : "");
        }

        // an item the command used on the whole party: its hits, and among how many it is shared
        internal static (int Hits, int Among)? Spread(CalcControllerProvider calc) =>
            command > 0 && hits > 0 && among > 0 && calc.item != null && calc.numTarget > 1 && calc.userCharaData != null && SnesMonsters.IsHero(calc.target) ? (hits, among) : null;

        // the healing the game divides by the party's number: Salve's alone
        public static void Shared_Postfix(CalcControllerProvider __instance, ICalcResult __result)
        {
            try
            {
                int content = __instance.item?.ContentId ?? 0;
                if (__result == null || __result.GetHitType() == HitType.Miss || !heals.TryGetValue(content, out int like) || PrKit.Master.Get<Content>(like) is not Content c || PrKit.Master.Get<Item>(c.TypeValue) is not Item item) return;
                int before = __result.GetValue(true);
                int now = SnesRecords.OfItem(__instance, item.Id, hits, among - BattleProbes.Players().Count(SnesMonsters.OutOfReach)) is int n ? Math.Abs(n) : item.StandardValue;
                __result.SetValue(Math.Sign(before == 0 ? 1 : before) * now);
                SnesBattle.Tell(() => $"salve on {Harness.Who(SnesBattle.UnitOf(__instance.target))}: {before} -> {now}");
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 salve", e); }
        }

        static void Spread(BattleActData act)
        {
            var items = act?.itemList;
            if (act?.Command?.Id != command || items == null || items.Count == 0 || items[0] == null || one.Contains(items[0].ContentId)) return;
            var at = act.TargetUnitDatas;
            if (at == null || at.Length == 0 || at[0]?.TryCast<BattlePlayerData>() == null) return;      // on the monsters: as aimed
            var all = BattleProbes.Players().Where(u => SnesActs.Stands(u) || raises.Contains(items[0].ContentId)).ToList();
            if (all.Count < 2) return;
            act.ChangeTargetUnits(SnesActs.Array(all));
            act.SetTargetType(BattleActData.TargetType.AllMember);
            SnesBattle.Tell(() => $"salve: content {items[0].ContentId} on {all.Count}");
        }
    }
}
#endif
