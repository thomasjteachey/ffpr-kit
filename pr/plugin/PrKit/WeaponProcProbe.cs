#if FF4_BUILD || FF5_BUILD || FF6_BUILD   // test-only harness parts: the SNES-era games' builds
using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using HarmonyLib;
using Last.Battle;

namespace PrKit
{
    // Test runs: which weapon procs fired (battle_extra_data add_ability_weapon: the weapon casts an ability
    // ability_per % of the time). Off until `procs on`, so players never carry the hook. FF VI flags a weapon's
    // follow-up act in SetBattleActData's third argument (BattleActQueue). The other games' follow-up never passes
    // SetBattleActData(act) with BattleActData.isAddAbilityByWeapon set, so they're seen as acts are built
    // (FunctionProvider.CreateActFunction): a player's act with no command whose ability a proc entry names.
    // Harness: `procs [on|clear]`: on installs the hook; the reply counts procs by ability id.
    // `procs weapon <id>`: that weapon as the game has it (attack) and its entry in the live add_ability_weapon (an
    // installed port's data is live when these are the port's). `procs equip <character status id> <slot 1-6> <content id>`:
    // put that item on (OwnedCharacterClient.SetEquip by its master content: Optimize may pass a test weapon over).
    public static class WeaponProcProbe
    {
        static bool registered, on;
        static Harmony harmony;
        static PropertyInfo flag;
        static readonly Dictionary<int, int> fired = new Dictionary<int, int>();
        static int total, flagged;
        static HashSet<int> procAbilities;

        public static void Register()
        {
            if (registered) return;
            registered = true;
            Harness.Register("procs", Command, "procs [on|clear] | procs weapon <id>: weapon procs fired this run, by ability id " +
                "(on: start counting); a weapon's attack and live proc entry");
        }

        static string Command(string[] a)
        {
            string sub = a.Length > 0 ? a[0].ToLowerInvariant() : "";
            if (sub == "equip") return a.Length > 3 && int.TryParse(a[1], out int who) && int.TryParse(a[2], out int slot) &&
                                       int.TryParse(a[3], out int content) ? Equip(who, slot, content) : "error: procs equip <character> <slot> <content>";
            if (sub == "weapon") return a.Length > 1 && int.TryParse(a[1], out int wid) ? Weapon(wid) : "error: procs weapon <id>";
            if (sub == "clear") { fired.Clear(); total = flagged = 0; }
            if (sub == "on" && !on)
            {
                string why = Install();
                if (why != null) return "procs: error: " + why;
                on = true;
            }
            if (!on) return "procs: off (procs on)";
            return $"procs: {total}" + (total == 0 ? "" : " (" + string.Join(", ", fired.OrderBy(k => k.Key).Select(k => $"ability {k.Key} x{k.Value}")) + ")") +
                   (Game.Is(PrGame.FF6) ? "" : $"; {flagged} carried the weapon flag");
        }

        static string Weapon(int id)
        {
            var w = Master.Get<Last.Data.Master.Weapon>(id);
            if (w == null) return $"procs weapon {id}: no such weapon";
            string entry = "no battle data loaded yet";
            var list = BattlePlugManager.Instance()?.BattleExtraDescController?.desc?.add_ability_weapon;
            if (list != null)
            {
                entry = $"no proc ({list.Length} weapons have one)";
                foreach (var e in list)
                    if (e != null && e.weapon_id == id) entry = $"proc ability {e.ability_id} at {e.ability_per}% ({list.Length} weapons have one)";
            }
            return $"procs weapon {id}: attack {w.Attack}; {entry}";
        }

        static string Equip(int who, int slot, int contentId)
        {
            var udm = Last.Management.UserDataManager.Instance();
            Last.Data.User.OwnedCharacterData c = null;
            if (udm?.OwnedCharacterList != null)
                foreach (var x in udm.OwnedCharacterList)
                    if (x?.characterStatusId == who) c = x;
            if (c == null) return $"procs equip: no character {who}";
            var content = Master.Get<Last.Data.Master.Content>(contentId);
            if (content == null) return $"procs equip: no content {contentId}";
            // by reflection: the overload taking a master content isn't in every game's build
            var m = AccessTools.Method(typeof(Last.Management.OwnedCharacterClient), "SetEquip",
                new[] { typeof(Last.Data.User.OwnedCharacterData).MakeByRefType(), typeof(Last.Defaine.EquipSlotType),
                        typeof(Last.Data.Master.Content), typeof(bool) });
            if (m == null) return $"procs equip: {Game.Current} has no SetEquip(character, slot, content)";
            var args = new object[] { c, (Last.Defaine.EquipSlotType)slot, content, false };
            m.Invoke(new Last.Management.OwnedCharacterClient(), args);
            var eq = c.EquipmentData;
            var key = (Last.Defaine.EquipSlotType)slot;
            int now = eq != null && eq.ContainsKey(key) && eq[key] != null ? eq[key].ContentId : 0;
            return $"procs equip: {c.Name} slot {slot} = content {now}" + (now == contentId ? "" : $" (asked {contentId})");
        }

        static string Install()
        {
            harmony ??= new Harmony("prkit.procprobe");
            if (Game.Is(PrGame.FF6))
                return BattleActQueue.ObserveSubmission(harmony, (b, add, weapon) => { if (weapon) Count(add); })
                    ? null : "no act-submission hook";
            flag = AccessTools.Property(typeof(BattleActData), "isAddAbilityByWeapon");
            var provider = Hooks.TypeByName($"Serial.FF{(int)Game.Current}.Calc.FunctionProvider");
            var m = provider == null ? null : AccessTools.Method(provider, "CreateActFunction");
            if (m == null) return $"no FunctionProvider.CreateActFunction in {Game.Current}";
            harmony.Patch(m, prefix: new HarmonyMethod(typeof(WeaponProcProbe), nameof(Create_Prefix)));
            return null;
        }

        public static void Create_Prefix(BattleActData battleActData)
        {
            var act = battleActData;
            try
            {
                if (act == null) return;
                bool flaggedAct = flag != null && flag.GetValue(act) is bool b && b;
                if (flaggedAct) flagged++;
                var list = act.abilityList;
                int id = list != null && list.Count > 0 && list[0] != null ? list[0].Id : 0;
                if (flaggedAct || (act.Command == null && act.AttackUnitData is BattlePlayerData && ProcAbilities().Contains(id)))
                    Count(act);
            }
            catch (Exception e) { Hooks.WarnOnce("procprobe", e); }
        }

        // the abilities the live proc table casts (read once per battle data: the table doesn't change mid-battle)
        static HashSet<int> ProcAbilities()
        {
            var list = BattlePlugManager.Instance()?.BattleExtraDescController?.desc?.add_ability_weapon;
            if (procAbilities == null || procAbilities.Count == 0)
            {
                procAbilities = new HashSet<int>();
                if (list != null) foreach (var e in list) if (e != null) procAbilities.Add(e.ability_id);
            }
            return procAbilities;
        }

        static void Count(BattleActData act)
        {
            var list = act?.abilityList;
            int id = list != null && list.Count > 0 && list[0] != null ? list[0].Id : 0;
            fired[id] = fired.TryGetValue(id, out int n) ? n + 1 : 1;
            total++;
            if (total == 1) Kit.Info($"[procs] first weapon proc this run: ability {id}");
        }
    }
}
#endif
