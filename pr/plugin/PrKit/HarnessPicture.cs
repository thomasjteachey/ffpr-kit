#if FF4_BUILD || FF5_BUILD || FF6_BUILD   // test-only harness parts: the SNES-era games' builds
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using Last.Data.User;
using Last.Defaine;
using Last.Interpreter;
using Last.Management;

namespace PrKit
{
    // The game's state as data, for a run played beside the SNES game (tools/duet_run.py, docs/duet.md): where the party
    // is, the story and chest flags, gil, items, espers, and each character's level, experience, stats, gear, commands
    // and abilities. Ids are the game's own; the tool turns the SNES game's into them.
    //   picture              one line of JSON
    //   picture note NAME    the same, logged as "[picture] NAME note {...}"
    //   picture sheet WHO CONTENT:SLOT [...]
    //                        what gear makes of a character (status id): each item put on in turn (equip slots 1-6), its Status
    //                        page logged as "[sheet] {...}", what the slot held put back. Memory only, for a run of its own
    // The story player (Events/SnesEventStory.cs) logs one before and one after each stop: "[picture] ID before {...}".
    public static class HarnessPicture
    {
        const int Segments = 4, Segment = 256;
        static bool registered;

        public static void Register()
        {
            if (registered) return;
            registered = true;
            Harness.Register("picture", a => a.Length > 0 && a[0] == "sheet" ? Sheet(a) : a.Length == 2 && a[0] == "note" ? Note(a[1]) : "picture " + Text(),
                "picture: the game's state as a line of JSON: map, cell, flags, chests, gil, items, party, characters; picture note NAME: the same in the log; " +
                "picture sheet WHO CONTENT:SLOT ..: each item worn in turn by the character with that status id, and the Status page then ([sheet] lines)");
        }

        static string Note(string name) { Log(name, "note"); return "picture note " + name; }

        internal static void Log(string id, string when) => Kit.Info($"[picture] {id} {when} {Text()}");

        // "category:index" of every flag that is set (a chest's: its number)
        static List<string> Flags(DataStorage ds, int first)
        {
            var on = new List<string>();
            if (ds != null)
                for (int s = 0; s < Segments; s++)
                    for (int i = 0; i < Segment; i++)
                        if (ds.Get((DataStorage.Category)(first + s), i) != 0) on.Add(first == 0 ? $"{s + 1}:{i}" : $"{s * Segment + i}");
            return on;
        }

        static Dictionary<string, object> Character(OwnedCharacterData c)
        {
            var p = c.Parameter;
            var gear = new SortedDictionary<int, int>();
            if (c.EquipmentData != null)
                foreach (var kv in c.EquipmentData)
                    if (kv.Value != null) gear[(int)kv.Key] = kv.Value.ContentId;
            var skills = new SortedDictionary<int, int>();
            if (c.OwnedAbilityList != null)
                foreach (var a in c.OwnedAbilityList)
                    if (a?.Ability != null) skills[a.Ability.Id] = Math.Max(a.SkillLevel, skills.TryGetValue(a.Ability.Id, out int had) ? had : 0);
            var row = new Dictionary<string, object>
            {
                ["name"] = c.Name, ["job"] = c.JobId, ["exp"] = c.CurrentExp, ["esper"] = c.MagicStoneId, ["gear"] = gear.Select(kv => new[] { kv.Key, kv.Value }).ToArray(),
                ["commands"] = c.CommandList == null ? Array.Empty<int>() : c.CommandList.ToArray().Where(x => x != null).Select(x => x.Id).ToArray(),
                ["skills"] = skills.Select(kv => new[] { kv.Key, kv.Value }).ToArray(),
            };
            if (p == null) return row;
            row["level"] = p.ConfirmedLevel();
            row["hp"] = p.CurrentHP; row["max_hp"] = p.ConfirmedMaxHp();
            row["mp"] = p.CurrentMP; row["max_mp"] = p.ConfirmedMaxMp();
            // own: without gear; the rest is what the Status page shows
            row["own"] = new[] { p.BasePower + p.AddtionalPower, p.BaseAgility + p.AddtionalAgility, p.BaseVitality + p.AddtionalVitality, p.BaseMagic + p.AddtionalMagic };
            row["shown"] = new[] { p.ConfirmedPower(), p.ConfirmedAgility(), p.ConfirmedVitality(), p.ConfirmedMagic() };
#if FF6_BUILD
            row["attack"] = new[] { p.GetArmConfirmedAttack(Last.Battle.BattleActData.ArmType.Right), p.GetArmConfirmedAttack(Last.Battle.BattleActData.ArmType.Left) };
#else
            row["attack"] = new[] { p.ConfirmedAttack() };
#endif
            row["evasion"] = p.ConfirmedEvasionRate(false); row["magic_evasion"] = p.ConfirmedAbilityEvasionRate(false);
            row["defense"] = p.ConfirmedDefense(); row["magic_defense"] = p.ConfirmedAbilityDefense();
            row["conditions"] = p.CurrentConditionList == null ? Array.Empty<int>() : p.CurrentConditionList.ToArray().Where(x => x != null).Select(x => x.Id).ToArray();
            return row;
        }

        static string Sheet(string[] a)
        {
            if (a.Length < 3 || !int.TryParse(a[1], out int who) || PartyRecords.Of(who) is not { } c) return "error: picture sheet <status id> <content>:<slot> ...";
            var udm = UserDataManager.Instance();
            int worn = 0;
            foreach (string one in a.Skip(2))
            {
                var parts = one.Split(':');
                int content = int.Parse(parts[0]);
                var slot = (EquipSlotType)int.Parse(parts[1]);
                var had = c.EquipmentData != null && c.EquipmentData.ContainsKey(slot) ? c.EquipmentData[slot] : null;
                bool own = udm.SearchOwnedItem(content) != null;
                if (!own) new OwnedItemClient().AddOwnedItem(content, 1);
                Wear(c, slot, udm.SearchOwnedItem(content));
                var row = Character(c);
                bool on = ((int[][])row["gear"]).Any(g => g[0] == (int)slot && g[1] == content);
                if (on) worn++;
                foreach (string k in new[] { "name", "commands", "skills", "exp", "job", "hp", "mp" }) row.Remove(k);
                row["who"] = who; row["content"] = content; row["slot"] = (int)slot; row["worn"] = on;
                Kit.Info("[sheet] " + JsonSerializer.Serialize(row));
                if (had != null) Wear(c, slot, had);
            }
            return $"sheet: {worn} of {a.Length - 2} worn by {c.Name}";
        }

        static void Wear(OwnedCharacterData c, EquipSlotType slot, OwnedItemData item)
        {
#if FF6_BUILD
            new OwnedCharacterClient().SetEquip(c.Id, slot, item, false, false);
#else
            new OwnedCharacterClient().SetEquip(c.Id, slot, item);
#endif
            c.UpdateEquipParameter();
        }

        // The characters of every party the game keeps at once (FF VI's three): those who aren't walking about wear their gear too.
        internal static Func<int[][]> Parties;

        public static string Text()
        {
            try
            {
                var udm = UserDataManager.Instance();
                if (udm == null) return "{}";
                var items = new SortedDictionary<int, int>();
                foreach (var list in new[] { udm.GetOwnedItemsClone(), udm.GetImportantOwnedItemsClone() })
                    if (list != null)
                        foreach (var it in list)
                            if (it != null) items[it.ContentId] = items.TryGetValue(it.ContentId, out int n) ? n + it.Count : it.Count;
#if FF6_BUILD
                if (udm.OwnedMagicStoneList != null) foreach (int stone in udm.OwnedMagicStoneList) items[stone] = 1;      // (the espers are in a list of their own)
#endif
                var ds = DataStorage.Instance;
#if PRKIT_PORTS
                var cell = Events.SnesEventRunner.PlayerCell() ?? (-1, -1);
                var party = Events.PartyState.Members().Select(c => c.characterStatusId).ToArray();
#else
                var cell = (X: -1, Y: -1);
                var party = Array.Empty<int>();
#endif
                return JsonSerializer.Serialize(new Dictionary<string, object>
                {
                    ["map"] = udm.CurrentMapId, ["cell"] = new[] { cell.Item1, cell.Item2 }, ["flags"] = Flags(ds, 0), ["chests"] = Flags(ds, Segments),
                    ["gil"] = udm.OwendGil, ["items"] = items.Select(kv => new[] { kv.Key, kv.Value }).ToArray(), ["party"] = party,
                    ["parties"] = Parties?.Invoke() ?? new[] { party },
                    ["characters"] = PartyRecords.Met().GroupBy(c => c.characterStatusId).ToDictionary(g => g.Key.ToString(), g => Character(g.First())),
                });
            }
            catch (Exception e) { return JsonSerializer.Serialize(new Dictionary<string, object> { ["error"] = $"{e.GetType().Name}: {e.Message}" }); }
        }
    }
}
#endif
