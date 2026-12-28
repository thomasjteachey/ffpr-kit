#if FF4_BUILD || FF5_BUILD || FF6_BUILD
using System;
using HarmonyLib;

namespace PrKit
{
    // Shops an event opens: the SNES's shop command (FF V A1, FF VI 9B <shop>) as SysCall "KIT:shop <product group>", which the
    // shared event translator (tools/event_translate.py, Translator.shop_ops) writes for a shop the porter matched to a
    // PR product group. The PR's own scripts open each shop through a named SysCall ("ショップを開く:<place>"), one game
    // method per shop that calls SystemCall.Current.OpenShopCommon(group, isFirstClock); this command calls that opener
    // with the group from the line. It returns 1 while the shop is open (the script engine repeats the call) and 0 once
    // it is closed and the field is back. A plugin opts in once: FieldShops.Enable(harmony, () => modActive). FF V and
    // FF VI's engines have that opener; FF IV's shops are its people's own (EventActionShop), and its event procedure has
    // the call a script would make (ShowShopInScript).
    //
    // TestNoShops (harness `kitshops off`): a headless run can't close the PR's shop, so a test that only checks a
    // script's way to its shop logs the group it reached and goes on.
    public static class FieldShops
    {
        public const string Command = "KIT:shop";

        public static int Opened;
        public static bool TestNoShops;
        static bool enabled;

        public static void Enable(Harmony h, Func<bool> isActive)
        {
            if (enabled) return;
            enabled = true;
            SysCalls.Register(h, Command, Open, isActive);
            Harness.Register("kitshops", args =>
            {
                if (args.Length == 1 && (args[0] == "on" || args[0] == "off")) TestNoShops = args[0] == "off";
                return $"kitshops: {Command} {(TestNoShops ? "logs the shop it reached and goes on (not opened)" : "opens the shop")}, {Opened} opened";
            }, "kitshops on|off: off = KIT:shop logs '[kit shop] N reached' and goes on without opening it (a headless run can't close a shop)");
        }

        // The shop counts as closed some frames before the game goes from its Shop state back to Event. A script that ended in
        // between would have its field back (Player), and then lose it to that Event for good.
        static float leaving;
        static bool Leaving()
        {
            if (leaving == 0) leaving = UnityEngine.Time.realtimeSinceStartup;
            return FieldMaps.MainGameState == global::Last.Management.SubSceneManagerMainGame.State.Shop &&
                UnityEngine.Time.realtimeSinceStartup - leaving < 10;
        }

        static int Open(string[] args, global::Last.Interpreter.MainCore mc)
        {
            if (args.Length != 1 || !int.TryParse(args[0], out int group) || mc == null) return 0;
            bool first = mc.IsFirstClock();
            if (TestNoShops)
            {
                if (first) Kit.Info($"[kit shop] {group} reached (test run: not opened)");
                return 0;
            }
            int result = OpenCommon(group, first);
            if (first)
            {
                Opened++;
                leaving = 0;
                Hooks.NoteOnce("kit-shop-" + group, () => $"[kit shop] {group} opened");
            }
            return result != 0 || Leaving() ? 1 : 0;
        }

#if FF4_BUILD
        static float asked;
        static bool entered;

        // -> 1 until the shop has come and gone
        static int OpenCommon(int group, bool first)
        {
            if (first)
            {
                var ep = MapScripts.Game?.eventProcedure;
                if (ep == null) return 0;
                entered = false;
                asked = UnityEngine.Time.realtimeSinceStartup;
                ep.ShowShopInScript(group);
                return 1;
            }
            bool inShop = FieldMaps.MainGameState == global::Last.Management.SubSceneManagerMainGame.State.Shop;
            if (inShop) { entered = true; return 1; }
            if (entered) return 0;
            if (UnityEngine.Time.realtimeSinceStartup - asked < 10) return 1;
            Hooks.NoteOnce("kit-shop-none-" + group, () => $"[kit shop] {group} never opened");
            return 0;
        }
#else
        static int OpenCommon(int group, bool first) => global::Last.Interpreter.Instructions.SystemCall.Current.OpenShopCommon(group, first);
#endif
    }
}
#endif
