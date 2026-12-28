#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using HarmonyLib;
using Last.Battle;
using Last.Data.Master;
using Library = Serial.FF4.ExtraLibrary.Library;

namespace PrKit.Ff4
{
    // A monster beaten while it is still in its egg (condition 437) counts in the bestiary as monster 224, the remaster's own
    // "Mystery Egg" page (Library.CheckHuntCount). That number is in the game's code, so in a mod whose monsters use row 224
    // for something else, or that has no such page, the count finds no entry and the battle's end stops for good
    // (PictureBookUtility.GetGroupCounts). Without the page the monster counts as itself, as on the SNES.
    static class EggCount
    {
        const int MysteryEgg = 224;
        const string Name = "MSG_MON_NAME_210";

        public static void Enable(Harmony h)
        {
            if (Hooks.Patch(h, typeof(Library), "_CheckHuntCount_b__12_0", typeof(EggCount), prefix: nameof(InItsEgg)))
                Kit.Info("[ff4] monsters beaten in their egg count as themselves when the bestiary has no Mystery Egg");
        }

        // (the filter that picks the monsters still in their egg)
        static bool InItsEgg(ref bool __result)
        {
            try
            {
                if (HasPage()) return true;
                __result = false;
                return false;
            }
            catch (Exception e) { Hooks.WarnOnce("ff4 egg count", e); return true; }
        }

        static bool HasPage()
        {
            var pages = Master.All<PictureBook>();
            if (pages == null) return true;
            if (Master.Get<Monster>(MysteryEgg)?.MesIdName != Name) return false;
            foreach (var p in pages)
                if (p.Value.MonsterId == MysteryEgg) return true;
            return false;
        }
    }
}
#endif
