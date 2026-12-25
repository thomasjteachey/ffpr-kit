using System;
using HarmonyLib;
using Il2CppSystem.Input;
using Last.Data.User;
using Last.Defaine.Audio;
using Last.Management;
using Controller = Serial.FF6.UI.KeyInput.BattleQuantityAbilityInfomationController;

namespace PrKit.Ff6
{
    // Changing a fighter's esper from the battle Magic menu: with the hand on the esper's line above the spells
    // (the menu's PhantomBeastSelect state, which the game opens even with no esper worn), Left and Right ask the mod
    // for another one:
    //
    //     BattleEsperLine.Register(harmony, (who, step) => id);     // step: -1 Left, +1 Right
    //                                                               // id: the esper's content id, 0 none, null no change
    //
    // The change is made on the owned character, so it lasts after the battle, and the menu is drawn again: the
    // line, its MP cost and the spells' costs and greying. Which espers may come up, and in what order, is the mod's.
    public static class BattleEsperLine
    {
        static Func<OwnedCharacterData, int, int?> choose;

        public static int Changes { get; private set; }

        public static bool Register(Harmony h, Func<OwnedCharacterData, int, int?> next)
        {
            bool first = choose == null;
            choose = next;
            return !first || Hooks.Patch(h, typeof(Controller), "PhantomBeastSelectUpdate", typeof(BattleEsperLine), postfix: nameof(Update_Postfix));
        }

        public static void Update_Postfix(Controller __instance)
        {
            if (choose == null || !Hooks.IsA<Controller>(__instance)) return;
            try
            {
                int step = MenuKeys.Pressed(Key.Right) ? 1 : MenuKeys.Pressed(Key.Left) ? -1 : 0;
                if (step != 0) Turn(__instance, step);
            }
            catch (Exception e) { Hooks.WarnOnce("battle esper line", e); }
        }

        // One step on an open menu. False: no menu state to change it in, or the mod left the esper as it is.
        public static bool Turn(Controller menu, int step)
        {
            var who = menu?.selectedBattlePlayerData?.ownedCharacterData;
            var states = menu?.battleAbilityStateMachine;
            if (who == null || states == null || choose == null || states.Current != Controller.BattleAbilityState.PhantomBeastSelect) return false;
            if (choose(who, step) is not int esper || esper == Worn(who) || !Wear(who, esper)) return false;
            Changes++;
            menu.ShowUseSelect(menu.selectedBattlePlayerData, menu.selectedCommand, menu.onSelected, menu.onCancel);
            states.Change(Controller.BattleAbilityState.PhantomBeastSelect);      // it opens on the spells: back to the line
            AudioManager.Instance?.PlaySe(SystemSeDefine.ChoiceId, 0f, 0f, 0f);
            return true;
        }

        public static int Worn(OwnedCharacterData who) => Math.Max(0, who?.MagicStoneId ?? 0);

        // The owned character's esper, 0 for none; an equip rule may refuse it.
        public static bool Wear(OwnedCharacterData who, int esper)
        {
            var client = new OwnedCharacterClient();
            if (esper > 0) client.SetMagicStone(who.Id, esper); else client.RemoveMagicStone(who.Id);
            var owned = UserDataManager.Instance()?.OwnedCharacterList;
            if (owned != null)
                foreach (var c in owned)
                    if (c != null && c.Id == who.Id)
                    {
                        if (Worn(c) != esper) return false;
                        if (c.Pointer != who.Pointer) who.MagicStoneId = esper;    // the battle's own copy, if it has one
                        return true;
                    }
            return Worn(who) == esper;
        }

        // worn by another owned character
        public static bool WornByOther(OwnedCharacterData who, int esper)
        {
            var owned = UserDataManager.Instance()?.OwnedCharacterList;
            if (owned != null)
                foreach (var c in owned)
                    if (c != null && c.Id != who.Id && c.MagicStoneId == esper) return true;
            return false;
        }

        public static bool Owned(int esper) => UserDataManager.Instance()?.OwnedMagicStoneList?.Contains(esper) == true;

        public static void RegisterHarness() => Harness.Register("esperline", Command,
            "esperline [left|right]: the open battle Magic menu's esper line (its state, the esper worn); left/right turns it");

        static string Command(string[] a)
        {
            try
            {
                var menu = Open();
                if (menu == null) return "esperline: error: no battle ability list open";
                string did = a.Length == 0 ? "" : Turn(menu, a[0] == "left" ? -1 : 1) ? "changed; " : "not changed; ";
                var who = menu.selectedBattlePlayerData?.ownedCharacterData;
                return $"esperline: {did}state {menu.battleAbilityStateMachine?.Current}, character {who?.characterStatusId ?? 0} wears {Worn(who)}, " +
                       $"{menu.dataList?.Count ?? 0} abilities, {Changes} changes so far";
            }
            catch (Exception e) { return $"esperline: FAILED: {e.GetType().Name}: {e.Message}"; }
        }

        static Controller Open()
        {
            foreach (var c in UnityEngine.Object.FindObjectsOfType<Controller>())
                if (c != null && c.gameObject.activeInHierarchy) return c;
            return null;
        }
    }
}
