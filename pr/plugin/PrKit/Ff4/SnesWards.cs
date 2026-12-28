#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Text.Json;
using HarmonyLib;
using Last.Data;
using Il2CppLevels = Il2CppSystem.Collections.Generic.Dictionary<int, int>;

namespace PrKit.Ff4
{
    // Armor that keeps one element off lays its wearer open to the opposite one (03/9A69, 03/9DA8): fire and ice, dark and
    // holy. What it halves or turns into healing makes the other twice as strong, what it shuts out makes it four times as
    // strong. A spell asks for the protection first (03/D378), a blow for the weakness (03/C64D): who is kept from both dark
    // and holy takes half of a holy spell and twice a holy blow. The game's rows know no such rule. The ring that turns halves
    // into healing leaves alone what is shut out.
    //   "opposites": [[element, element]..]       the remaster's attributes
    public static class SnesWards
    {
        const int Weak = 1, Half = 2, Absorbs = 4, VeryWeak = 0x191, Immune = 0x192;

        static readonly Dictionary<int, int> opposite = new Dictionary<int, int>();

        public static string Apply(Harmony h)
        {
            if (SnesBattle.Part("opposites") is JsonElement pairs)
                foreach (var pair in pairs.EnumerateArray())
                    (opposite[pair[0].GetInt32()], opposite[pair[1].GetInt32()]) = (pair[1].GetInt32(), pair[0].GetInt32());
            if (opposite.Count == 0) return "none";
            return new HookGroup(h, typeof(SnesWards), "opposite elements")
                .Add(typeof(PlayerCharacterParameter), "ConfirmedResistanceAttributeList", postfix: nameof(Levels_Postfix))
                .Apply().ToString();
        }

        // how open to this element the wearer of what gave these levels is (0: not at all)
        internal static int Open(Il2CppLevels levels, int element) =>
            levels != null && opposite.TryGetValue(element, out int other) && levels.ContainsKey(other) ? Against(levels[other]) : 0;

        static int Open(Dictionary<int, int> levels, int element) =>
            opposite.TryGetValue(element, out int other) && levels.TryGetValue(other, out int level) ? Against(level) : 0;

        static int Against(int level) => level switch { Immune => VeryWeak, Half or Absorbs => Weak, _ => 0 };

        public static void Levels_Postfix(PlayerCharacterParameter __instance, ref Il2CppLevels __result)
        {
            try
            {
                if (__result == null || __result.Count == 0) return;
                var all = new Dictionary<int, int>();
                foreach (var e in __result) all[e.Key] = e.Value;
                var pieces = __instance.EquipResistanceAttributeList;
                bool changed = false;
                foreach (int element in new List<int>(all.Keys))
                    if (all[element] == Absorbs && pieces != null && pieces.ContainsKey(element) && pieces[element] == Immune) { all[element] = Immune; changed = true; }
                var worn = new Dictionary<int, int>(all);
                foreach (int element in opposite.Keys)
                    if (Open(worn, element) is int open and > 0 && worn.GetValueOrDefault(element) == 0) { all[element] = open; changed = true; }
                if (!changed) return;
                var levels = new Il2CppLevels();
                foreach (var e in all) levels[e.Key] = e.Value;
                __result = levels;
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 opposite elements", e); }
        }
    }
}
#endif
