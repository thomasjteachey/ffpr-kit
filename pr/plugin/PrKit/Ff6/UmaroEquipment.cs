using System;
using HarmonyLib;
using Last.Data.User;
using Last.Defaine;
using Last.Interpreter;
using Last.Management;
using External = Last.Interpreter.Instructions.External;
using SysCall = Last.Interpreter.Instructions.SystemCall.Current;

namespace PrKit.Ff6
{
    // Umaro wearing weapons and armor, for a mod whose rules let him. The game treats him as relics-only in two places:
    //   - the Equip menu asks the character provider whether he changes accessories only. That answer is shared with
    //     other mods' rules through SnesEquipmentAccess; here Umaro is unlocked while the mod says so.
    //   - the airship's two unequip services (native script calls, below) skip him, so gear he wears would stay on him.
    //     While he is unlocked his gear goes back to the bag first, then the game's own service runs for the others.
    //
    //   UmaroEquipment.Apply(harmony, () => MyModOn && MyRule);
    //   UmaroEquipment.RetryWhenReady();   // every frame (the plugin's runner): the provider may not exist at startup
    public static class UmaroEquipment
    {
        public const int StatusId = 14;
        // the airship's services: everyone's equipment off; the equipment of those not in the party off
        public const string UnequipAll = "全員の装備を外す", UnequipReserve = "控えメンバーの装備を外す";

        static Func<bool> enabled;
        static bool airship;

        public static string State => $"equip menu {SnesEquipmentAccess.State}; airship unequip {(airship ? "on" : "off")}";

        public static bool Apply(Harmony harmony, Func<bool> isEnabled)
        {
            if (isEnabled == null) throw new ArgumentNullException(nameof(isEnabled));
            bool first = enabled == null;
            enabled = isEnabled;
            if (!first) return airship && SnesEquipmentAccess.Installed;
            SnesEquipmentAccess.Register(AccessoryPolicy);
            airship = EventSystemCalls.RegisterExact(harmony, UnequipAll, _ => Unequip(reserveOnly: false)) &&
                      EventSystemCalls.RegisterExact(harmony, UnequipReserve, _ => Unequip(reserveOnly: true));
            Harness.Register("umarogear", Probe, "umarogear [equip <weapon content id>|reserve]: put a weapon on Umaro or move him to the " +
                "reserve, then: his place, his weapon, and whether the Equip menu gives Umaro and Terra relics only");
            return airship && SnesEquipmentAccess.Installed;
        }

        public static bool RetryWhenReady() => SnesEquipmentAccess.RetryWhenReady();

        static bool Enabled
        {
            get
            {
                try { return enabled != null && enabled(); }
                catch (Exception e) { Hooks.WarnOnce("UmaroEquipment.Enabled", e); return false; }
            }
        }

        static bool? AccessoryPolicy(int characterStatusId, bool native) =>
            characterStatusId == StatusId && Enabled ? false : (bool?)null;

        // null: the game's own service runs next
        static int? Unequip(bool reserveOnly)
        {
            if (!Enabled) return null;
            var umaro = Owned();
            if (umaro == null || (reserveOnly && InParty(umaro))) return null;
            new OwnedCharacterClient().RemoveAllEquip(umaro.Id);
            Kit.Info($"[kit] airship unequip ({(reserveOnly ? "reserve" : "everyone")}): Umaro too");
            return null;
        }

        static OwnedCharacterData Owned()
        {
            var roster = UserDataManager.Instance()?.GetOwnedCharactersClone(false);
            if (roster != null)
                foreach (var member in roster)
                    if (member?.characterStatusId == StatusId) return member;
            return null;
        }

        static bool InParty(OwnedCharacterData who)
        {
            var party = UserDataManager.Instance()?.GetPartyMemberData();
            if (party != null)
                foreach (var member in party)
                    if (member?.Id == who.Id) return true;
            return false;
        }

        static string Probe(string[] args)
        {
            const EquipSlotType hand = EquipSlotType.Slot1;
            if (args.Length > 1 && args[0] == "equip" && int.TryParse(args[1], out int weapon))
            {
                var gear = new Il2CppSystem.Collections.Generic.Dictionary<EquipSlotType, int>();
                gear.Add(hand, weapon);
                if (!External.Character.SetEquipment(StatusId, gear)) return "error: could not equip Umaro";
            }
            else if (args.Length > 0 && args[0] == "reserve") SysCall.MoveReserveCommon(StatusId);
            else if (args.Length > 0) return "error: umarogear [equip <weapon content id>|reserve]";
            var provider = Serial.ProviderManager.Instance?.CharacterInfomationProvider;
            string menu = provider == null ? "provider pending"
                : $"relics only: Umaro {provider.IsChangeEquipmentOnlyAccessory(StatusId)}, Terra {provider.IsChangeEquipmentOnlyAccessory(1)}";
            var umaro = Owned();
            if (umaro == null) return $"umarogear: not recruited; {menu}";
            var worn = umaro.EquipmentData;
            int content = worn != null && worn.ContainsKey(hand) ? worn[hand]?.ContentId ?? 0 : 0;
            return $"umarogear: {(InParty(umaro) ? "party" : "reserve")}, weapon {content}; {menu}";
        }
    }
}
