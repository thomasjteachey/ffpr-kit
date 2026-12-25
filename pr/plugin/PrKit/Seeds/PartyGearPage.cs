using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using Last.Data.User;
using Last.Defaine;
using Last.Management;

namespace PrKit.Seeds
{
    // The whole party's equipment on one page of the seed screen (SeedScreen.ShowPages): each member with the magic stone
    // they carry, then their six slots, two to a row. The game itself shows one character's at a time.
    public static class PartyGearPage
    {
        static readonly EquipSlotType[] Slots =
            { EquipSlotType.Slot1, EquipSlotType.Slot2, EquipSlotType.Slot3, EquipSlotType.Slot4, EquipSlotType.Slot5, EquipSlotType.Slot6 };

        // beside: what a mod writes after a member's name ("" or null: nothing)
        public static SeedScreen.ListPage Page(string title, Func<OwnedCharacterData, string> beside = null)
        {
            List<SeedScreen.Row> rows = null;
            float read = -1;
            return new SeedScreen.ListPage
            {
                Title = title,
                Rows = () =>
                {
                    // (the party can't change under an open screen; read again now and then all the same)
                    if (rows == null || UnityEngine.Time.unscaledTime - read > 2) { rows = Rows(beside); read = UnityEngine.Time.unscaledTime; }
                    return rows;
                },
            };
        }

        public static List<SeedScreen.Row> Rows(Func<OwnedCharacterData, string> beside)
        {
            var rows = new List<SeedScreen.Row>();
            var party = UserDataManager.Instance()?.GetOwnedCharactersClone(false);
            for (int i = 0; party != null && i < party.Count; i++)
            {
                var who = party[i];
                if (who == null) continue;
                var more = beside?.Invoke(who);
                rows.Add(new SeedScreen.Row
                {
                    Label = Plain(who.Name) + (string.IsNullOrEmpty(more) ? "" : $" ({more})"),
                    Value = who.MagicStoneId > 0 ? NameOf(who.MagicStoneId) : "",
                });
                var worn = who.EquipmentData;
                for (int s = 0; s < Slots.Length; s += 2)
                    rows.Add(new SeedScreen.Row { Label = In(worn, Slots[s]), Value = In(worn, Slots[s + 1]), Indent = 1 });
            }
            if (rows.Count == 0) rows.Add(new SeedScreen.Row { Header = true, Label = "No party yet." });
            return rows;
        }

        static string In(Il2CppSystem.Collections.Generic.Dictionary<EquipSlotType, OwnedItemData> worn, EquipSlotType slot) =>
            worn != null && worn.ContainsKey(slot) && worn[slot] != null ? Plain(worn[slot].Name) : "-";

        static string NameOf(int content) => Plain(GameText.Get(Master.Get<Last.Data.Master.Content>(content)?.MesIdName ?? ""));

        // a name without the game's icon tags
        static string Plain(string text) => Regex.Replace(text ?? "", "<[^>]*>", "").Trim();
    }
}
