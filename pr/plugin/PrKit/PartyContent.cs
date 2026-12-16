#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Linq;
using Last.Data.User;
using Last.Defaine.Content;
using Last.Management;

namespace PrKit
{
    // "Does the party have this content?" by the content's own type (content.csv type_id), wherever the engine keeps it:
    //  Item/Weapon/Armor   held (SearchOwnedItem: the bag and important items), the important list, or worn by a member
    //  Ability             a spell or skill: the party's magic (UserDataManager.AbilityDictionary by command and the
    //                      learned-id set: where GetItem puts a bought or found spell), a member's own ability list,
    //                      or LearnAbility's answer (taught by KIT:learn, or the game's own rules)
    //  MagicStone          the owned magicite list
    // A reward given by the engine's GetItem shows up here whatever its kind: a tracker's "taken", a progressive
    // reward's "already has it" (KIT:get). Gil, commands and unknown contents can't tell: null from Know.
    public static class PartyContent
    {
        public static bool Has(int content) => Know(content) == true;

        // true / false, or null where the content's type can't be told owned (gil, a command, no such content)
        public static bool? Know(int content)
        {
            if (content <= 0) return null;
            Last.Data.Master.Content c;
            try { c = Master.Get<Last.Data.Master.Content>(content); }
            catch (Exception) { return null; }
            if (c == null) return null;
            try
            {
                switch ((ContentType)c.TypeId)
                {
                    case ContentType.Item:
                    case ContentType.Weapon:
                    case ContentType.Armor:
                        return HasItem(content);
                    case ContentType.Ability:
                        return KnowsAbility(content, c.TypeValue);
                    case ContentType.MagicStone:
                        return UserDataManager.Instance()?.OwnedMagicStoneList?.Contains(c.TypeValue) ?? false;
                    default:
                        return null;
                }
            }
            catch (Exception) { return false; }
        }

        public static bool HasItem(int content)
        {
            var udm = UserDataManager.Instance();
            if (udm == null) return false;
            if ((udm.SearchOwnedItem(content)?.Count ?? 0) > 0) return true;
            var important = udm.GetImportantOwnedItemsClone();
            if (important != null)
                foreach (var it in important) if (it != null && it.ContentId == content && it.Count > 0) return true;
            var owned = udm.OwnedCharacterList;
            if (owned != null)
                foreach (var ch in owned.ToArray())
                {
                    var worn = ch?.EquipmentData;
                    if (worn == null) continue;
                    foreach (var kv in worn) if (kv.Value != null && kv.Value.ContentId == content) return true;
                }
            return false;
        }

        // an ability content (abilityId = its content row's type_value)
        public static bool KnowsAbility(int content, int abilityId)
        {
            var udm = UserDataManager.Instance();
            if (udm == null) return false;
            if (udm.AbilityDictionary != null)
                foreach (var kv in udm.AbilityDictionary)
                    if (kv.Value != null)
                        foreach (var a in kv.Value)
                            if (a != null && (a.Content?.Id == content || a.Ability?.Id == abilityId)) return true;
            var learned = udm.LearnedAbilityList;
            if (learned != null && (learned.Contains(abilityId) || learned.Contains(content))) return true;
            var owned = udm.OwnedCharacterList;
            if (owned != null)
                foreach (var ch in owned.ToArray())
                    if (ch?.OwnedAbilityList != null)
                        foreach (var a in ch.OwnedAbilityList)
                            if (a?.Ability != null && (a.Content?.Id == content || a.Ability.Id == abilityId)) return true;
            return LearnAbility.KnownByAnyone(content);
        }
    }
}
#endif
