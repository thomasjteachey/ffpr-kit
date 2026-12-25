using System;
using HarmonyLib;
using Last.Data.User;
using Last.Defaine;
using Last.Management;
using Last.UI;
using CharacterRules = Serial.FF6.Management.CharacterInfomationData;
using KeyEntry = Serial.FF6.UI.KeyInput.AbilityWindowController.AbilityWindowCommandData;
using KeyWindow = Serial.FF6.UI.KeyInput.AbilityWindowController;
using StatusRules = Serial.FF6.Management.StatusDetailsData;
using TouchEntry = Serial.FF6.UI.Touch.AbilityWindowController.AbilityWindowCommandData;
using TouchWindow = Serial.FF6.UI.Touch.AbilityWindowController;

namespace PrKit.Ff6
{
    // Espers for Gogo and Umaro, for a mod whose rules let everyone wear them. The game keeps the two out in code:
    //   - the Abilities window builds its Espers entry for anyone but Gogo, once the party owns an esper;
    //   - the main menu lists Umaro (with the guests) among those who can't open Abilities at all;
    //   - the Status screen shows no esper for either.
    // What the game does after a battle stays: neither learns an esper's spells, both get its level-up bonus.
    //
    //   EsperAccess.Apply(harmony, () => MyModOn);
    //
    // Harness: esperaccess (what the game answers for Gogo, Umaro and Terra).
    public static class EsperAccess
    {
        const int Terra = 1, Gogo = 13, Umaro = 14;     // character_status ids
        static Func<bool> on;

        public static bool Apply(Harmony harmony, Func<bool> isOn)
        {
            if (!Game.Require(PrGame.FF6)) return false;
            bool first = on == null;
            on = isOn ?? throw new ArgumentNullException(nameof(isOn));
            if (!first) return true;
            Harness.Register("esperaccess", _ => Probe(), "esperaccess: who the menus let near an esper: Gogo, Umaro and Terra");
            return new HookGroup(harmony, typeof(EsperAccess), "esper access")
                .Add(typeof(StatusRules), "CanEquipMagicStone", postfix: nameof(Wears))
                .Add(typeof(CharacterRules), "CanOpenRestrictionMenuWindow", postfix: nameof(Opens))
                .Add(typeof(CharacterRules), "GetDisplayRestrictionCharaIdList", postfix: nameof(Greyed))
                .Add(typeof(KeyWindow), "CreateCommandList", postfix: nameof(KeyEspers))
                .Add(typeof(TouchWindow), "CreateCommandList", postfix: nameof(TouchEspers))
                .Apply().Success;
        }

        static bool On
        {
            get
            {
                try { return on != null && on(); }
                catch (Exception e) { Hooks.WarnOnce("esperaccess", e); return false; }
            }
        }

        public static void Wears(OwnedCharacterData __0, ref bool __result)
        {
            if (!__result && On && __0 != null && (__0.characterStatusId == Gogo || __0.characterStatusId == Umaro)) __result = true;
        }

        public static void Opens(MenuCommandId __0, int __1, ref bool __result)
        {
            if (!__result && __0 == MenuCommandId.Magic && __1 == Umaro && On) __result = true;
        }

        public static void Greyed(MenuCommandId __0, ref Il2CppSystem.Collections.Generic.List<int> __result)
        {
            if (__0 != MenuCommandId.Magic || __result == null || !__result.Contains(Umaro) || !On) return;
            var others = new Il2CppSystem.Collections.Generic.List<int>();       // the game's own list stays as it is
            foreach (var id in __result) if (id != Umaro) others.Add(id);
            __result = others;
        }

        static bool Missing(OwnedCharacterData who) =>
            who != null && who.characterStatusId == Gogo && On && UserDataManager.Instance()?.OwnedMagicStoneList?.Count > 0;

        public static void KeyEspers(OwnedCharacterData __0, Il2CppSystem.Collections.Generic.List<KeyEntry> __result)
        {
            if (__result == null || !Missing(__0)) return;
            foreach (var entry in __result) if (entry?.CurrentType == KeyEntry.Type.MagicStone) return;
            __result.Insert(0, new KeyEntry { CurrentType = KeyEntry.Type.MagicStone });
        }

        public static void TouchEspers(OwnedCharacterData __0, Il2CppSystem.Collections.Generic.List<TouchEntry> __result)
        {
            if (__result == null || !Missing(__0)) return;
            foreach (var entry in __result) if (entry?.CurrentType == TouchEntry.Type.MagicStone) return;
            __result.Insert(0, new TouchEntry { CurrentType = TouchEntry.Type.MagicStone });
        }

        static string Probe()
        {
            var rules = Serial.ProviderManager.Instance?.CharacterInfomationProvider;
            if (rules == null) return "esperaccess: the game isn't ready";
            string Of(string name, int id) => $"{name} {(rules.CanOpenRestrictionMenuWindow(MenuCommandId.Magic, id) ? "opens Abilities" : "is kept out")}";
            var greyed = rules.GetDisplayRestrictionCharaIdList(MenuCommandId.Magic);
            return $"esperaccess: {(On ? "on" : "off")}; {Of("Gogo", Gogo)}, {Of("Umaro", Umaro)}, {Of("Terra", Terra)}; " +
                   $"Umaro greyed {greyed != null && greyed.Contains(Umaro)}; {UserDataManager.Instance()?.OwnedMagicStoneList?.Count ?? 0} espers owned";
        }
    }
}
