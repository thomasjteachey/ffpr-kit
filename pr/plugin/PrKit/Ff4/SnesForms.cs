#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Data.Master;
using Last.Interpreter;
using Last.Systems;
using Action = System.Action;

namespace PrKit.Ff4
{
    // Monsters that come and go in the middle of a battle, as the SNES's formations and attack effects have it
    // (battle/magic.asm $29-$32, init.asm). A formation seats up to eight monsters of three kinds and may hide some at first;
    // the port writes the hidden ones' places into the PR's party row without the monsters. "forms" of its "ff4_battle":
    //   "seats": {"<monster party>": [[slot of the PR's party, monster, kind 0-2]..]}      in the SNES's order
    //   "counts": {"<monster party>": [n, n, n, mode]}       how many of each kind the formation names, and which hide at
    //        first: 0 none, 1 the first of the second kind, 2 the second and third, 3 the third, which is the others joined
    //   "call": [ability..]        the first empty seat is filled: a reinforcement, or the hidden one
    //   "change": [ability..]      the kinds now there leave, the others come at full strength; nobody gets anything for those
    //                              who left. With no others the monster is just gone
    //   "end": [ability..]         the battle is over, without a winner
    //   "guard", "unguard": [ability..], "guarded": [monster party..], "through": {"items": [content..], "abilities": [ability..]}
    //        while guarded nothing the party does touches a monster but these; some battles begin so
    //   "ghosts": [monster party..]    the background shows through its monsters, half and half (btlgfx.asm FD24)
    //   "aim": [ability..]         whom this act was aimed at is whom its user aims the next one at
    // Everything happens when the act is over and before the next one is taken. The coming monsters' pictures are loaded with
    // the battle's. Harness: `ff4forms`.
    public static class SnesForms
    {
        sealed class Seat { public int Slot, Monster, Kind; }

        static readonly Dictionary<int, List<Seat>> battles = new Dictionary<int, List<Seat>>();
        static readonly Dictionary<int, int[]> counts = new Dictionary<int, int[]>();
        static HashSet<int> call = new HashSet<int>(), change = new HashSet<int>(), end = new HashSet<int>(), guard = new HashSet<int>(),
                            unguard = new HashSet<int>(), guarded = new HashSet<int>(), aim = new HashSet<int>(), ghosts = new HashSet<int>();
        static HashSet<int> items = new HashSet<int>(), spells = new HashSet<int>();       // what gets through
        static readonly Queue<Action> next = new Queue<Action>();
        static readonly Dictionary<IntPtr, List<BattleUnitData>> aims = new Dictionary<IntPtr, List<BattleUnitData>>();
        static List<Seat> seats;
        static int party, guards;

        public static bool Guarded => guards > 0;

        // The AI gets an item row, while the guard list holds content IDs.
        internal static bool PiercesGuard(int itemRow) => Guarded && itemRow > 0 &&
            items.Any(id => PrKit.Master.Get<Content>(id)?.TypeValue == itemRow);

        public static string Apply(Harmony h)
        {
            if (SnesBattle.Part("forms") is not JsonElement forms) return "none";
            foreach (var (id, of) in SnesBattle.Rows(forms, "seats"))
                battles[id] = of.EnumerateArray().Select(s => s.EnumerateArray().Select(x => x.GetInt32()).ToArray())
                                .Select(s => new Seat { Slot = s[0], Monster = s[1], Kind = s[2] }).ToList();
            foreach (var (id, c) in SnesBattle.Rows(forms, "counts")) counts[id] = c.EnumerateArray().Select(x => x.GetInt32()).ToArray();
            (call, change, end) = (SnesBattle.Numbers(forms, "call"), SnesBattle.Numbers(forms, "change"), SnesBattle.Numbers(forms, "end"));
            (guard, unguard) = (SnesBattle.Numbers(forms, "guard"), SnesBattle.Numbers(forms, "unguard"));
            (guarded, aim, ghosts) = (SnesBattle.Numbers(forms, "guarded"), SnesBattle.Numbers(forms, "aim"), SnesBattle.Numbers(forms, "ghosts"));
            if (forms.TryGetProperty("through", out var through)) (items, spells) = (SnesBattle.Numbers(through, "items"), SnesBattle.Numbers(through, "abilities"));
            var report = new HookGroup(h, typeof(SnesForms), "FF IV monsters coming and going")
                .Add(typeof(InstantiateManager), "LoadEnemyAssets", postfix: nameof(Load_Postfix))
                .Add(typeof(BattleActExection), "InitNone", postfix: nameof(Between_Postfix))
                .Add(typeof(BattleUtility), "CalcAverageMonsterRank", prefix: nameof(Rank_Prefix))
                .Apply();
            BattleLifecycle.Entered += Begin;
            BattleLifecycle.FormationReady += _ => Fade();
            BattleLifecycle.Exited += _ => Clear();
            Harness.Register("ff4forms", _ => $"ff4 forms: battle {party}: " + (seats == null ? "no seats" : string.Join(", ",
                seats.Select(s => $"slot {s.Slot} kind {s.Kind} monster {s.Monster} {(At(s) == null ? "empty" : "here")}"))) + $"; guards {guards}",
                "ff4forms: the battle's seats as the SNES's formation has them, and who stands there");
            return $"{report}; {battles.Count} battles, {counts.Values.Count(Hides)} with hidden monsters";
        }

        static bool Hides(int[] of) => of[3] > 0;

        static void Clear() { next.Clear(); aims.Clear(); seats = null; party = guards = 0; }

        static void Begin(BattlePlugManager battle)
        {
            Clear();
            party = BattleLedger.PartyId(battle) ?? 0;
            seats = battles.TryGetValue(party, out var s) ? s.Select(x => new Seat { Slot = x.Slot, Monster = x.Monster, Kind = x.Kind }).ToList() : null;
            guards = guarded.Contains(party) ? 1 : 0;
        }

        // the hidden ones' pictures with the others'
        public static void Load_Postfix(InstantiateManager __instance)
        {
            try
            {
                int id = __instance.battleEnemyInstanceData?.monsterParty?.Id ?? 0;
                if (!counts.TryGetValue(id, out var n) || !Hides(n) || !battles.TryGetValue(id, out var all)) return;
                foreach (int row in all.Select(s => s.Monster).Distinct())
                    if (PrKit.Master.Get<Monster>(row) is Monster m) __instance.LoadEnemyAsset(m);
                Kit.Info($"[ff4battle] battle {id}: monsters {string.Join(", ", all.Select(s => s.Monster).Distinct())} are ready to come");
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 forms load", e); }
        }

        // ---- what the port's AI asks ------------------------------------------------------------------------------------
        // the kind and the place in the SNES's order of the monster in a slot; -1 where the port says nothing
        internal static int Kind(int slot) => seats?.FirstOrDefault(s => s.Slot == slot)?.Kind ?? -1;
        internal static int Order(int slot) => seats?.FindIndex(s => s.Slot == slot) ?? -1;

        // whom the monster's last act singled out for this one
        internal static List<BattleUnitData> Aimed(BattleUnitData who)
        {
            if (who == null || !aims.Remove(who.Pointer, out var at)) return null;
            at = at.Where(SnesActs.Stands).ToList();
            return at.Count > 0 ? at : null;
        }

        // while they are guarded nothing touches the monsters: the result is a miss
        internal static bool Untouched(CalcControllerProvider calc, ICalcResult result)
        {
            if (guards == 0 || calc?.target == null || items.Contains(calc.item?.ContentId ?? 0) || spells.Contains(calc.ability?.Id ?? 0)
                || calc.attack?.Pointer == calc.target.Pointer || SnesBattle.UnitOf(calc.target)?.TryCast<BattleEnemyData>() == null) return false;
            SnesMonsters.Miss(result);
            return true;
        }

        // ---- the acts ----------------------------------------------------------------------------------------------------
        internal static void Acted(BattleUnitData who, int ability, List<BattleUnitData> targets)
        {
            if (call.Contains(ability)) next.Enqueue(Call);
            else if (change.Contains(ability)) next.Enqueue(() => Change(who));
            else if (end.Contains(ability)) next.Enqueue(End);
            else if (guard.Contains(ability)) guards++;
            else if (unguard.Contains(ability)) guards = Math.Max(0, guards - 1);
            else if (aim.Contains(ability)) aims[who.Pointer] = targets;
            else return;
            SnesBattle.Tell(() => $"forms: ability {ability} of {Harness.Who(who)}, guards {guards}");
        }

        public static void Between_Postfix()
        {
            while (next.Count > 0)
            {
                try { next.Dequeue()(); }
                catch (Exception e) { Hooks.WarnOnce("ff4 forms", e); }
            }
            Fade();
        }

        // Standing monsters only: the game fades the fallen by the same number.
        static void Fade()
        {
            if (!ghosts.Contains(party)) return;
            try
            {
                foreach (var u in BattleProbes.Enemies().Where(SnesActs.Stands))
                    if (u.BattleUnitDataInfo?.BattleSpriteEntity?.CharacterSR is { } picture && picture.GetFloat("_Alpha") > 0.5f)
                    {
                        picture.SetFloat("_Alpha", 0.5f);
                        SnesBattle.Tell(() => $"{Harness.Who(u)} is seen through");
                    }
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 see-through monsters", e); }
        }

        static BattleEnemyData At(Seat s) => BattleProbes.Enemies().Select(u => u.TryCast<BattleEnemyData>()).FirstOrDefault(e => e != null && e.UniqueId == s.Slot && SnesActs.Stands(e));

        static void Call()
        {
            var seat = seats?.FirstOrDefault(s => At(s) == null);
            if (seat == null) { Kit.Info($"[ff4battle] battle {party}: nobody left to call"); return; }
            // it is one of the second kind, whoever sat there
            if (counts.TryGetValue(party, out var n) && n[1] > 0 && n[0] < seats.Count) seat.Monster = seats[n[0]].Monster;
            seat.Kind = 1;
            Come(seat);
            Minds();
        }

        static void Change(BattleUnitData who)
        {
            var here = seats?.Where(s => At(s) != null).ToList();
            if (here == null || !counts.TryGetValue(party, out var n))
            {
                // no other form: only gone
                if (who?.TryCast<BattleEnemyData>() is BattleEnemyData self)
                {
                    Leave(self.UniqueId);
                    Minds();
                }
                return;
            }
            bool joined = n[3] == 3;
            bool turned = here.Any(s => joined ? s.Kind == 2 : s.Kind > 0);
            // the kinds that come sit behind each other, from the first seat or behind the first form's
            int from = turned ? 0 : joined ? n[0] + n[1] : n[0];
            var kinds = turned ? (joined ? new[] { 0, 1 } : new[] { 0 }) : joined ? new[] { 2 } : new[] { 1, 2 };
            var go = here.Where(s => joined ? s.Kind == 2 == turned : s.Kind > 0 == turned).ToList();
            var come = new List<Seat>();
            foreach (int kind in kinds)
                for (int i = 0; i < n[kind] && from < seats.Count; i++, from++) { seats[from].Kind = kind; come.Add(seats[from]); }
            foreach (var s in come) Come(s);
            foreach (var s in go) if (!come.Contains(s)) Leave(s.Slot);
            if (come.Count > 0 || go.Count > 0) Minds();
        }

        static void End()
        {
            Kit.Info($"[ff4battle] battle {party}: over, by a monster's script");
            BattlePlugManager.Instance()?.BattleEndJugment?.Force();
        }

        static void Come(Seat s)
        {
            var battle = BattlePlugManager.Instance();
            var row = PrKit.Master.Get<Monster>(s.Monster);
            var stage = battle?.EventCommand;
            if (row == null || stage == null) return;
            battle.BattleStatusControl.BattleStatusControlInfo.RemoveEnemyData(s.Slot);           // who fell there
            if (stage.EnemyTransform == null) stage.EnemyTransform = battle.EnemyTransform;
            stage.EndLoadCreateEnemy(row, s.Slot);
            if (BattleProbes.Enemies().Select(u => u.TryCast<BattleEnemyData>()).FirstOrDefault(e => e?.UniqueId == s.Slot) is BattleEnemyData unit)
            {
                if (battle.BattlePopPlug?.fixedPreeMptiveState == BattlePopPlug.PreeMptiveState.BackAttack) unit.BattleUnitDataInfo?.BattleSpriteEntity?.CharacterSR?.SetBackAttack();
                Kit.Info($"[ff4battle] battle {party}: monster {s.Monster} comes, slot {s.Slot}, {unit.BattleUnitDataInfo?.Parameter?.CurrentHP} HP");
            }
            else Kit.Warn($"[ff4battle] battle {party}: monster {s.Monster} did not come");
        }

        // the scripts of those who stand there now
        static void Minds()
        {
            var minds = Integrator.Instance;
            // Match BattleFunction37. Entry alone leaves the old form's core running
            // SyncAI after its act controller has gone (Mom Bomb splitting up).
            minds?.PurgeBattleAI();
            minds?.BattleAICoreEntry();
            minds?.ExecuteBattleAICores();
        }

        // a battle won because its last monster went away has none to take the average of: the game divided by zero and stood still
        public static bool Rank_Prefix(Il2CppReferenceArray<Monster> __0, ref int __result)
        {
            if (__0 == null || __0.Length > 0) return true;
            __result = 0;
            return false;
        }

        static void Leave(int slot)
        {
            var info = BattlePlugManager.Instance()?.BattleStatusControl?.BattleStatusControlInfo;
            if (info == null) return;
            info.RemoveEnemyData(slot);
            // the game keeps who was replaced for the spoils: there are none for these
            var gone = info.DustBattleEnemyDataList;
            for (int i = (gone?.Count ?? 0) - 1; i >= 0; i--) if (gone[i]?.UniqueId == slot) { gone.RemoveAt(i); break; }
            Kit.Info($"[ff4battle] battle {party}: slot {slot} leaves");
        }
    }
}
#endif
