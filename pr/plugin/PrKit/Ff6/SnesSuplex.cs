using System;
using System.Collections.Generic;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Battle;
using Last.Battle.Function;
using Last.Data.Master;
using Last.Systems;

namespace PrKit.Ff6
{
    // Suplex misses a monster that can't be suplexed, as on the SNES, for any FF6 mod (2026-11-20,
    // pr/SNES_PR_DISCREPANCIES.md; found in a battle test). SNES: monster byte $13 bit 2 makes Suplex miss. The PR's
    // Suplex (ability 134, function 2, a plain physical hit) has a list of its own for it: battle_extra_data.json's
    // monster_meteor_list (monster_id, meteor_flg 0 = Suplex misses; 132 monsters), which
    // CalcControllerProvider.GetFightStatus reads for ability 134 and no other. It leaves out 52 of the SNES's monsters
    // (Coliseum copies and unnamed slots among them) and has 7 the SNES lets Suplex hit, and a mod that changes the bit
    // changes nothing there. So, two halves:
    // - before the mod's Suplex is worked out, the game's list gets the mod's word: meteor_flg 1 (Suplex hits) for a
    //   monster off the mod's list, 0 for one on it (2026-12-27: a seed whose Suplex should hit everyone missed every
    //   monster of the game's list);
    // - BattleFunction2.HitCalc's postfix turns a hit on a monster of the mod's list (SnesSuplexRules) into a miss: for
    //   the monsters the game's list lacks, and for a seed's command that is this Suplex under another ability id.
    // Off unless a mod calls Apply, and while its Enabled is false (the game's list then has its own values back).
    // The list includes the PR's Coliseum copies of those monsters (ids 500+). A mod can use vanilla's list with copies, turn it
    // off for a seed whose code clears the bit on every monster, or supply its own.
    public sealed class SnesSuplexMod
    {
        public string Name = "";
        public ICollection<int> NoSuplex = SnesSuplexRules.VanillaWithCopies;   // PR monster ids (regulars + Coliseum copies)
        public int Ability = SnesSuplexRules.SuplexAbility;
        public Func<int, bool> Copies;               // other abilities that are this Suplex too (a seed's command with its own targeting)
        public Func<bool> Everyone = () => false;    // the seed cleared the flag on every monster: Suplex misses nobody
        public Func<bool> Enabled = () => true;
        // the mod's Suplex runs a function without its own HitCalc (BattleBasicFunction's, e.g. a mod's Suplex is function
        // 3, function group 469; QA 2026-11-21: 0 of 30 hits turned): hook that HitCalc too. Off for mods
        // (vanilla's Suplex, function 2, which has its own).
        public bool BasicFunctions;
    }

    public static class SnesSuplex
    {
        public const int BlitzCommand = 15;   // the PR's Blitz command (its ability group 4 holds Suplex)
        static SnesSuplexMod mod;
        static HashSet<int> ids = new HashSet<int>();
        public static int Misses;             // tests
        static readonly HashSet<int> nobody = new HashSet<int>();

        static bool On => mod != null && mod.Enabled();
        static ICollection<int> Listed => mod.Everyone() ? nobody : ids;
        // the act's ability as the rules know it: a copy of the mod's Suplex counts as Suplex
        static int Known(int ability) => ability != mod.Ability && mod.Copies != null && mod.Copies(ability) ? mod.Ability : ability;

        public static void Apply(Harmony h, SnesSuplexMod m)
        {
            mod = m;
            ids = new HashSet<int>(m.NoSuplex ?? Array.Empty<int>());
            Hooks.Patch(h, typeof(BattleFunction2), "HitCalc", typeof(SnesSuplex), prefix: nameof(HitCalc_Prefix), postfix: nameof(HitCalc_Postfix));
            if (m.BasicFunctions)
                Hooks.Patch(h, typeof(BattleBasicFunction), "HitCalc", typeof(SnesSuplex), prefix: nameof(BasicHitCalc_Prefix), postfix: nameof(BasicHitCalc_Postfix));
            Kit.Info($"[suplex] {m.Name}: Suplex (ability {m.Ability}) misses the {ids.Count} monsters that can't be suplexed (the SNES's monster flag)" +
                     (m.BasicFunctions ? "; hooked in function 2 and the basic functions" : ""));
        }

        public static void HitCalc_Prefix(BattleFunction2 __instance) => Tell(__instance);
        public static void HitCalc_Postfix(BattleFunction2 __instance) => Turn(__instance);

        public static void BasicHitCalc_Prefix(BattleBasicFunction __instance) => Tell(__instance);
        public static void BasicHitCalc_Postfix(BattleBasicFunction __instance) => Turn(__instance);

        // the game's own list and the values it came with (it is read again with the battle's data: a new object, new values)
        static Il2CppReferenceArray<BattleExtraDesc.MonsterMeteorList> gameList;
        static int[] gameFlags;

        // before the game's Suplex is worked out: its own list says what the mod's rules say
        static void Tell(BattleBaseFunction f)
        {
            if (mod == null || f == null) return;
            try
            {
                var abilities = f.battleActData?.abilityList;
                if (abilities == null || abilities.Count == 0 || abilities[0] == null || abilities[0].Id != SnesSuplexRules.SuplexAbility) return;
                var list = BattlePlugManager.Instance()?.BattleExtraDescController?.desc?.monster_meteor_list;
                if (list == null) return;
                if (gameList == null || gameList.Pointer != list.Pointer)
                {
                    gameList = list;
                    gameFlags = new int[list.Length];
                    for (int i = 0; i < gameFlags.Length; i++) gameFlags[i] = list[i]?.meteor_flg ?? 0;
                }
                bool on = On && mod.Ability == SnesSuplexRules.SuplexAbility;
                int freed = 0;
                for (int i = 0; i < gameFlags.Length; i++)
                {
                    var e = list[i];
                    if (e == null) continue;
                    int flag = on ? SnesSuplexRules.GameFlag(e.monster_id, Listed) : gameFlags[i];
                    if (e.meteor_flg == flag) continue;
                    e.meteor_flg = flag;
                    if (flag != 0) freed++;
                }
                if (freed > 0) Kit.Info($"[suplex] {mod.Name}: {freed} monsters of the game's own no-Suplex list can be suplexed (the SNES's flag)");
            }
            catch (Exception e) { Hooks.WarnOnce("SnesSuplex", e); }
        }

        // a hit of the mod's Suplex on a listed monster becomes a miss (a miss already stays: running twice is harmless)
        static void Turn(BattleBaseFunction f)
        {
            if (!On || f == null) return;
            try
            {
                var abilities = f.battleActData?.abilityList;
                if (abilities == null || abilities.Count == 0 || abilities[0] == null || Known(abilities[0].Id) != mod.Ability) return;
                var dic = f.ICalcResultDic;
                if (dic == null) return;
                var keys = new List<BattleUnitData>();
                foreach (var k in dic.Keys) keys.Add(k);
                foreach (var unit in keys)
                {
                    int monster = unit?.TryCast<BattleEnemyData>()?.GetMonster()?.Id ?? 0;
                    if (!SnesSuplexRules.Misses(mod.Ability, monster, Listed, mod.Ability)) continue;
                    var r = dic[unit];
                    if (!Landed(r.GetHitType())) continue;
                    r.SetStatus(0, HitType.Miss, r.GetHitCount(), new Il2CppSystem.Collections.Generic.List<Condition>(), false);
                    Misses++;
                    Hooks.NoteOnce("snes-suplex-" + monster, () => $"[suplex] {mod.Name}: Suplex on monster {monster} missed (it can't be suplexed, the SNES's flag)");
                }
            }
            catch (Exception e) { Hooks.WarnOnce("SnesSuplex", e); }
        }

        // a blow that lands for no damage is HitType.Zero, not Hit
        static bool Landed(HitType hit) => hit != HitType.Miss && hit != HitType.Non;

        // In a battle (a mod's test run decides when): the first party member's Suplex on the first monster through
        // the game's own functions (nothing applied), 30 times with that monster on the list and 30 times off it.
        // On the list every hit turns into a miss; off it, Suplex hits. Null until a battle.
        public static string SelfTest()
        {
            if (!On || mod.Everyone()) return "[suplex] SNES Suplex self-test: off";
            var battle = BattlePlugManager.Instance();
            if (battle == null || !battle.IsBattle()) return null;
            var players = battle.GetPlayerUnits();
            var enemies = battle.GetEnemyUnits();
            var mm = MasterManager.Instance;
            var suplex = mm?.GetData<Ability>(mod.Ability);
            var blitz = mm?.GetData<Command>(BlitzCommand);
            if (players == null || players.Count == 0 || enemies == null || enemies.Count == 0 || suplex == null || blitz == null) return null;
            BattleUnitData p = players[0], e = enemies[0];
            int monster = e.TryCast<BattleEnemyData>()?.GetMonster()?.Id ?? 0;
            if (monster == 0) return null;
            string who = p.TryCast<BattlePlayerData>()?.ownedCharacterData?.Name ?? "the first party member";
            bool listed = ids.Contains(monster);
            try
            {
                ids.Add(monster);
                int before = Misses;
                int hitsOn = Hits(p, e, blitz, suplex, 30);
                int turned = Misses - before;
                ids.Remove(monster);
                int hitsOff = Hits(p, e, blitz, suplex, 30);
                if (listed) ids.Add(monster);
                string copy = CopyCheck(out bool copyOk);
                bool ok = hitsOn == 0 && (turned > 0 || GameLists(monster)) && hitsOff > 0 && copyOk;
                return $"[suplex] {mod.Name} SNES Suplex self-test {(ok ? "ok" : "FAILED")}: {who}'s Suplex on monster {monster} " +
                       $"({(listed ? "on" : "not on")} the mod's list of {ids.Count}): counted as can't-suplex {hitsOn}/30 hits " +
                       $"({turned} hits turned to misses), counted as suplexable {hitsOff}/30 hits; {copy}";
            }
            finally
            {
                if (listed) ids.Add(monster); else ids.Remove(monster);
            }
        }

        // a monster of the game's own list: the game itself makes Suplex miss it, nothing is left to turn
        static bool GameLists(int monster)
        {
            for (int i = 0; gameList != null && i < gameList.Length; i++) if (gameList[i]?.monster_id == monster) return true;
            return false;
        }

        // a Coliseum copy on the list (ids 500+) names a listed regular in the game's own monster table (by name key:
        // a seed may change a regular's stats while its copy keeps vanilla's)
        static string CopyCheck(out bool ok)
        {
            ok = true;
            int copy = 0, copies = 0;
            foreach (var id in ids) if (id >= 500) { copies++; if (copy == 0 || id < copy) copy = id; }
            if (copy == 0) return "no Coliseum copies on the list";
            var mm = MasterManager.Instance;
            var c = mm?.GetData<Monster>(copy);
            if (c == null) { ok = false; return $"Coliseum copy {copy} isn't in the game's monster table"; }
            foreach (var r in ids)
            {
                if (r >= 500) continue;
                var m = mm.GetData<Monster>(r);
                if (m != null && m.MesIdName == c.MesIdName)
                    return $"{copies} Coliseum copies on the list; copy {copy} names listed monster {r} ({c.MesIdName})";
            }
            ok = false;
            return $"Coliseum copy {copy} is on the list but names no listed monster ({c.MesIdName})";
        }

        // n acts through every function of the ability (nothing applied): how many hit the target
        internal static int Hits(BattleUnitData attacker, BattleUnitData target, Command cmd, Ability ab, int n)
            => Tries(attacker, target, cmd, ab, n, null);

        // With said it asks about any skill: said gets how each of its functions came out ("BattleFunction2 Hit":
        // the damage, "BattleFunction4 Miss": the status), and the game's two reasons for a sure miss, and a try hits when any of them does, as a blow whose
        // status misses has still hit. Without it the last function speaks.
        internal static int Tries(BattleUnitData attacker, BattleUnitData target, Command cmd, Ability ab, int n, SortedDictionary<string, int> said)
        {
            var fns = ParameterActFunctionManagment.GetFunction(ab);
            if (fns == null) return 0;
            int hits = 0;
            for (int i = 0; i < n; i++)
            {
                var abilities = new Il2CppSystem.Collections.Generic.List<Ability>();
                abilities.Add(ab);
                var targets = new Il2CppReferenceArray<BattleUnitData>(1);
                targets[0] = target;
                var act = new BattleActData(attacker, targets, cmd, abilities, BattleActData.ActType.Normal,
                    (BattleActData.TargetType)0, BattleActData.ArmType.Right, (BattleActData.ActAbilityType)0, 1, false);
                var results = new Il2CppSystem.Collections.Generic.Dictionary<BattleUnitData, ICalcResult>();
                var attacks = new Il2CppSystem.Collections.Generic.Dictionary<BattleUnitData, ICalcResult>();
                HitType last = HitType.Non;
                bool any = false;
                foreach (var f in fns)
                {
                    if (f == null) continue;
                    f.Init(act, results, attacks);
                    f.FixedTarget();
                    f.HitCalc();
                    var dic = f.ICalcResultDic ?? results;
                    if (dic != null && dic.ContainsKey(target)) {
                        last = dic[target].GetHitType();
                        any |= Landed(last);
                        if (said != null)
                        {
                            var k = $"{f.TryCast<Il2CppSystem.Object>()?.GetIl2CppType()?.Name} {last}";
                            said[k] = said.TryGetValue(k, out int c) ? c + 1 : 1;
                        }
                    }
                    if (said != null && i == 0)
                    {
                        var basic = f.TryCast<BattleBasicFunction>();
                        if (basic != null && basic.IsMissTarget(target)) said["miss target"] = 1;
                        if (basic != null && basic.IsInvalidBoss(target)) said["invalid boss"] = 1;
                    }
                }
                if (said != null && last == HitType.Non) said["Non"] = said.TryGetValue("Non", out int none) ? none + 1 : 1;
                if (said != null ? any : Landed(last)) hits++;
            }
            return hits;
        }
    }
}
