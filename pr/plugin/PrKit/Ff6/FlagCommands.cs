using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Data.Master;
using Last.Data.User;
using Last.Defaine;
using Last.Management;
using UnityEngine;

namespace PrKit.Ff6
{
    // Command swaps that follow a story flag instead of an item. The SNES menu reads a character's relic
    // effects ($11D6) to swap commands (Runic -> Shock, Steal -> Capture ...); a mod can force one of those
    // effects on everyone while an event bit is set (its hook at C3/6176 sets the effect bit before the
    // swap table runs). The PR keeps the swapped command in the character's own command list: equipping
    // an item with wear function 61 (command change, value1 -> value2) runs
    // Serial.FF6.Management.EquipmentAbilityData.ChangeCommand(ref character, before, after), and taking
    // it off swaps back (decompiled tools/decomp/relics). Here the same call follows the flag: while it is
    // set, every owned character with `From` gets `To`; once it is clear, `To` goes back to `From` unless
    // an equipped item still gives that swap or `To` is one of the character's own commands
    // (CharacterStatus.CommandId1-6: a character born with the command keeps it).
    //
    // When: after OwnedCharacterData.UpdateEquipParameter (a loaded save, every battle's party build, an
    // equipment change) and twice a second on the field (a scene that sets the flag); never inside a
    // battle. The data comes from the porter (port_effects.flag_commands: the mod's own hook, its event bit
    // on the PR flag the event port gave it).
    public static class FlagCommands
    {
        public sealed class Swap
        {
            public string Category;   // DataStorage category, e.g. "ScenarioFlag4"
            public int Index, From, To;
            public override string ToString() => $"{Category}:{Index} {From}->{To}";
        }

        const int FnCommandChange = 61;
        static readonly List<Swap> swaps = new List<Swap>();
        static Func<bool> enabled = () => true;
        static string tag = "[flag commands]";
        static float next;

        public static bool Applied { get; private set; }
        public static IReadOnlyList<Swap> Swaps => swaps;
        public static string LastNote { get; private set; } = "";

        public static void Apply(Harmony h, IEnumerable<Swap> data, string modTag = null, Func<bool> on = null)
        {
            swaps.Clear();
            if (data != null) swaps.AddRange(data.Where(s => s != null && s.From > 0 && s.To > 0 && !string.IsNullOrEmpty(s.Category)));
            if (swaps.Count == 0) return;
            enabled = on ?? (() => true);
            if (modTag != null) tag = modTag + " flag commands:";
            Applied = Hooks.Patch(h, typeof(OwnedCharacterData), "UpdateEquipParameter",
                typeof(FlagCommands), postfix: nameof(UpdateEquipParameter_Postfix));
            Harness.Register("flagcommands", _ => Report(), "flagcommands: the story-flag command swaps, their flags and who has which command");
        }

        // Call from the mod's per-frame runner (as BattleLifecycle.Update).
        public static void Update()
        {
            if (swaps.Count == 0 || Time.realtimeSinceStartup < next) return;
            next = Time.realtimeSinceStartup + 0.5f;
            try
            {
                if (!enabled() || InBattle()) return;
                var owned = UserDataManager.Instance()?.OwnedCharacterList;
                if (owned == null) return;
                foreach (var c in owned.ToArray())
                    Sync(c);
            }
            catch (Exception e) { Hooks.WarnOnce("flag-commands-update", e); }
        }

        public static void UpdateEquipParameter_Postfix(OwnedCharacterData __instance)
        {
            try
            {
                if (swaps.Count > 0 && enabled()) Sync(__instance);
            }
            catch (Exception e) { Hooks.WarnOnce("flag-commands", e); }
        }

        static bool InBattle()
        {
            var b = Last.Battle.BattlePlugManager.Instance();
            return b != null && b.IsBattle();
        }

        static bool FlagOn(Swap s)
        {
            var ds = Last.Interpreter.DataStorage.Instance;
            return ds != null && ds.Get(s.Category, s.Index) != 0;
        }

        static bool Has(OwnedCharacterData c, int command)
        {
            var list = c.CommandList;
            if (list == null) return false;
            foreach (var x in list)
                if (x != null && x.Id == command) return true;
            return false;
        }

        static bool OwnCommand(OwnedCharacterData c, int command)
        {
            var st = MasterManager.Instance?.GetData<CharacterStatus>(c.characterStatusId);
            return st != null && (st.CommandId1 == command || st.CommandId2 == command || st.CommandId3 == command ||
                                  st.CommandId4 == command || st.CommandId5 == command || st.CommandId6 == command);
        }

        static bool WornSwap(OwnedCharacterData c, Swap s)
        {
            var eq = c.EquipmentData;
            var mm = MasterManager.Instance;
            if (eq == null || mm == null) return false;
            for (int slot = 1; slot <= 6; slot++)
            {
                var key = (EquipSlotType)slot;
                if (!eq.ContainsKey(key)) continue;
                var item = eq[key];
                int gid = item?.Weapon?.WearFunctionGroupId ?? item?.Armor?.WearFunctionGroupId ?? 0;
                var g = gid > 0 ? mm.GetData<FunctionGroup>(gid) : null;
                if (g == null) continue;
                if (g.Function1Id == FnCommandChange && g.Function1Value1 == s.From && g.Function1Value2 == s.To ||
                    g.Function2Id == FnCommandChange && g.Function2Value1 == s.From && g.Function2Value2 == s.To ||
                    g.Function3Id == FnCommandChange && g.Function3Value1 == s.From && g.Function3Value2 == s.To)
                    return true;
            }
            return false;
        }

        // One character's swaps made right for the flags now; returns what changed ("" when nothing did).
        public static string Sync(OwnedCharacterData c)
        {
            if (c == null) return "";
            var data = Serial.ProviderManager.Instance?.EquipmentAbilityProvider?.serialData
                ?.TryCast<Serial.FF6.Management.EquipmentAbilityData>();
            if (data == null) return "";
            var done = new List<string>();
            foreach (var s in swaps)
            {
                bool on = FlagOn(s);
                var target = c;
                if (on && Has(c, s.From) && !Has(c, s.To))
                {
                    data.ChangeCommand(ref target, s.From, s.To);
                    done.Add($"{s.From} -> {s.To} ({s.Category} {s.Index} set)");
                }
                else if (!on && Has(c, s.To) && !Has(c, s.From) && !OwnCommand(c, s.To) && OwnCommand(c, s.From) && !WornSwap(c, s))
                {
                    data.ChangeCommand(ref target, s.To, s.From);
                    done.Add($"{s.To} -> {s.From} ({s.Category} {s.Index} clear)");
                }
            }
            if (done.Count == 0) return "";
            LastNote = $"{c.Name}: {string.Join(", ", done)}";
            Kit.Info($"{tag} {LastNote}");
            return LastNote;
        }

        static string Report()
        {
            var owned = UserDataManager.Instance()?.OwnedCharacterList?.ToArray().Where(c => c != null).ToList();
            var parts = swaps.Select(s => $"{s} flag {(FlagOn(s) ? "set" : "clear")}: " +
                string.Join(" ", (owned ?? new List<OwnedCharacterData>()).Where(c => Has(c, s.From) || Has(c, s.To))
                    .Select(c => $"{c.Name}={(Has(c, s.To) ? s.To : s.From)}")));
            return "flagcommands: " + (swaps.Count == 0 ? "none" : string.Join("; ", parts)) + (LastNote.Length > 0 ? $" (last: {LastNote})" : "");
        }
    }
}
