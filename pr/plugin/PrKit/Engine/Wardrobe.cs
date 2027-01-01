#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System.Collections.Generic;
using System.Linq;
using Last.Data.Master;
using Last.Data.User;
using Last.Defaine;
using Last.Management;

namespace PrKit.Engine
{
    // What a character wears, changed by an event: put on, taken off into the bag, or exchanged for the gear of their own
    // record (the remaster's bag holds what is worn too).
    static class Wardrobe
    {
        // New gear on, what was worn is gone.
        internal static void Dress(OwnedCharacterData who, int[] gear)
        {
            var worn = Worn(who).Select(w => w.Item.ContentId).ToList();
            Undress(who);
            foreach (int content in worn) if (!Bare(content)) new OwnedItemClient().RemoveOwnedItem(content, 1);
            Put(who, gear);
        }

        internal static void Undress(OwnedCharacterData who) => new OwnedCharacterClient().RemoveAllEquip(who.Id);        // (into the bag)

        // new pieces on, by slot
        internal static void Put(OwnedCharacterData who, int[] gear)
        {
            for (int k = 0; k < gear.Length; k++)
            {
                if (gear[k] == 0 || Bare(gear[k])) continue;
                new OwnedItemClient().AddOwnedItem(gear[k], 1);
                Wear(who, (EquipSlotType)(k + 1), gear[k]);
            }
            who.UpdateEquipParameter();
        }

        internal static void Wear(OwnedCharacterData who, EquipSlotType slot, int content)
        {
            if (UserDataManager.Instance().SearchOwnedItem(content) is { } item) new OwnedCharacterClient().SetEquip(who.Id, slot, item);
            who.UpdateEquipParameter();
        }

        // what a slot holds with nothing in it: the game's own "Empty" pieces, which are no item of the bag's
        internal static bool Bare(int content) => UserDataManager.Instance().SearchOwnedItem(content) is { IsRemoveItem: true };

        internal static IEnumerable<(EquipSlotType Slot, OwnedItemData Item)> Worn(OwnedCharacterData who)
        {
            if (who.EquipmentData is not { } worn) yield break;
            for (var slot = EquipSlotType.Slot1; slot <= EquipSlotType.Slot6; slot++)
                if (worn.ContainsKey(slot) && worn[slot] is { IsRemoveItem: false } item) yield return (slot, item);
        }

        // as a new character comes: the gear of the game's record of them, by slot
        internal static int[] Own(OwnedCharacterData who) =>
            MasterManager.Instance?.GetData<CharacterStatus>(who.characterStatusId) is { } row
                ? new[] { row.ContentId1, row.ContentId2, row.ContentId3, row.ContentId4, row.ContentId5, row.ContentId6 } : new int[0];
    }
}
#endif
