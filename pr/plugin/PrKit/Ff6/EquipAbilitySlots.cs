using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Data.Master;
using Last.Data.User;
using Last.Defaine;
using Last.Management;

namespace PrKit.Ff6
{
    // An item's wear function group has three function slots, but the game only gives the abilities of
    // the FIRST: Serial.FF6.Management.EquipmentAbilityData.AddAbility(ref character, item) reads
    // Function1Id and adds Function1Value1 when it is AddAbility (24) or AddEquipAbility (62)
    // (decompiled tools/decomp/relics + equip_abilities2). Vanilla never lists an ability past slot 1;
    // ported items do (for example a Fire Lance = HP +12.5% then the two-handed grip; katanas = grip then dual
    // wield; groups whose slot 1 is another function, e.g. 23, give none at all), so those abilities
    // were silently missing.
    //
    // How the game keeps them: one OwnedAbility per equipped item that grants it, in the character's
    // OwnedAbilityList (saved with the character). OwnedCharacterClient.FixedEquip removes the old
    // item's ability, calls OwnedCharacterData.SetEquip (-> UpdateEquipParameter), then adds the new
    // item's, skipping it when enough copies are already there. Loading a save runs AddFromJson ->
    // UpdateParameter -> UpdateEquipParameter; battle builds its characters through SetEquip, and a
    // battle equip change runs UpdateParameter. So after UpdateEquipParameter this tops up (or trims)
    // each ability that some group lists past slot 1 to one copy per equipped item granting it in any
    // slot, through the game's own AddAbility/RemoveAbility(ref character, id). Old saves are repaired
    // on load. Abilities no group lists past slot 1 are left to the game.
    //
    // skip: abilities the mod handles some other way (e.g. SnesEquipmentMax's HP/MP percentages,
    // which read every slot already and would stack in the game's own sum).
    public static class EquipAbilitySlots
    {
        const int FnAddAbility = 24, FnAddEquipAbility = 62;

        static Func<bool> enabled = () => true;
        static HashSet<int> skip = new HashSet<int>();
        static HashSet<int> later;   // abilities some group lists past slot 1 (null until master data is in)
        static readonly Dictionary<int, int[]> groupAbilities = new Dictionary<int, int[]>();
        static string tag = "[equip abilities]";

        public static bool Applied { get; private set; }

        public static void Apply(Harmony h, string modTag = null, IEnumerable<int> skipAbilities = null, Func<bool> on = null)
        {
            enabled = on ?? (() => true);
            if (modTag != null) tag = modTag + " equip abilities:";
            skip = skipAbilities != null ? new HashSet<int>(skipAbilities) : new HashSet<int>();
            Applied = Hooks.Patch(h, typeof(OwnedCharacterData), "UpdateEquipParameter",
                typeof(EquipAbilitySlots), postfix: nameof(UpdateEquipParameter_Postfix));
        }

        static IEnumerable<(int Fn, int Value)> Functions(FunctionGroup g)
        {
            yield return (g.Function1Id, g.Function1Value1);
            yield return (g.Function2Id, g.Function2Value1);
            yield return (g.Function3Id, g.Function3Value1);
        }

        static bool IsAbilityFn(int fn) => fn == FnAddAbility || fn == FnAddEquipAbility;

        static HashSet<int> Later()
        {
            if (later != null) return later;
            var mm = MasterManager.Instance;
            var groups = mm?.GetList<FunctionGroup>();
            if (groups == null || groups.Count == 0) return null;
            var set = new HashSet<int>();
            foreach (var g in groups.Values)
            {
                if (g == null) continue;
                int k = 0;
                foreach (var (fn, value) in Functions(g))
                    if (k++ > 0 && IsAbilityFn(fn) && value > 0 && !skip.Contains(value)) set.Add(value);
            }
            later = set;
            Kit.Info($"{tag} {set.Count} abilities listed past an item's first function slot " +
                     $"({(set.Count == 0 ? "none: nothing to add" : string.Join(" ", set))}), added by the kit");
            return later;
        }

        // the abilities a wear function group grants in any slot (once each)
        static int[] GroupAbilities(int groupId)
        {
            if (groupId <= 0) return Array.Empty<int>();
            lock (groupAbilities)
                if (groupAbilities.TryGetValue(groupId, out var known)) return known;
            var g = MasterManager.Instance?.GetData<FunctionGroup>(groupId);
            if (g == null) return Array.Empty<int>();
            var list = new List<int>();
            foreach (var (fn, value) in Functions(g))
                if (IsAbilityFn(fn) && value > 0 && !list.Contains(value)) list.Add(value);
            var arr = list.ToArray();
            lock (groupAbilities) groupAbilities[groupId] = arr;
            return arr;
        }

        static int[] ItemAbilities(OwnedItemData item) =>
            GroupAbilities(item?.Weapon?.WearFunctionGroupId ?? item?.Armor?.WearFunctionGroupId ?? 0);

        internal static IEnumerable<int> EquippedAbilities(OwnedCharacterData character)
        {
            var equipment = character?.EquipmentData;
            if (equipment == null) yield break;
            foreach (var item in equipment.Values)
                foreach (int ability in ItemAbilities(item))
                    yield return ability;
        }

        // how many equipped items grant each of the given abilities (in any slot)
        static Dictionary<int, int> Wanted(OwnedCharacterData c, HashSet<int> ids)
        {
            var wanted = new Dictionary<int, int>();
            var eq = c.EquipmentData;
            if (eq == null) return wanted;
            for (int slot = 1; slot <= 6; slot++)
            {
                var key = (EquipSlotType)slot;
                if (!eq.ContainsKey(key)) continue;
                foreach (int id in ItemAbilities(eq[key]))
                    if (ids.Contains(id)) wanted[id] = (wanted.TryGetValue(id, out int n) ? n : 0) + 1;
            }
            return wanted;
        }

        static int Have(OwnedCharacterData c, int id)
        {
            int n = 0;
            var list = c?.OwnedAbilityList;
            if (list != null)
                foreach (var o in list)
                    if (o?.Ability != null && o.Ability.Id == id) n++;
            return n;
        }

        // Whether the character has an equipment ability (e.g. 251 the two-handed grip, 252 dual wield, 253
        // Offering): the game keeps them in OwnedAbilityList, one per granting item. OwnedCharacterData
        // .EquipmentAbilitys is a different list the game leaves empty ([0 0 0]); it's checked too, for tests
        // that put an ability there.
        public static bool Has(OwnedCharacterData c, int id)
        {
            if (c == null) return false;
            var extra = c.EquipmentAbilitys;
            return extra != null && extra.Contains(id) || Have(c, id) > 0;
        }

        // One character's abilities past slot 1 made right; returns what changed ("" when nothing did).
        public static string Sync(OwnedCharacterData c)
        {
            var ids = Later();
            if (c == null || ids == null || ids.Count == 0 || c.OwnedAbilityList == null) return "";
            var data = Serial.ProviderManager.Instance?.EquipmentAbilityProvider?.serialData
                ?.TryCast<Serial.FF6.Management.EquipmentAbilityData>();
            if (data == null) return "";
            var wanted = Wanted(c, ids);
            var changes = new List<string>();
            foreach (int id in ids)
            {
                int want = wanted.TryGetValue(id, out int w) ? w : 0;
                int have = Have(c, id);
                if (want == have) continue;
                var target = c;
                for (int i = have; i < want; i++) data.AddAbility(ref target, id);
                for (int i = want; i < have; i++) data.RemoveAbility(ref target, id);
                changes.Add($"{id} x{have} -> x{Have(c, id)}");
            }
            return string.Join(", ", changes);
        }

        public static void UpdateEquipParameter_Postfix(OwnedCharacterData __instance)
        {
            try
            {
                if (!enabled()) return;
                var done = Sync(__instance);
                if (done.Length > 0)
                    Hooks.NoteOnce("equip-ability-slots", () => $"{tag} {__instance.Name}: {done} (first fix this session)");
            }
            catch (Exception e) { Hooks.WarnOnce("equip-ability-slots", e); }
        }
    }
}
