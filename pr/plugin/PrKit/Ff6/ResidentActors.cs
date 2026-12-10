using System;

namespace PrKit.Ff6
{
    // Scene stand-ins back off the field. A scene's puppets -1..-N are resident actors
    // (FieldController.residentCharaEntityList): one per character, made when a scene first moves
    // them, whether or not that character is in the party. They outlive map changes. Unused ones wait
    // active at a far-off spot; a scene's Hide only turns one off where it stands, and the game can
    // turn it back on there. A vanilla scene's own ending puts them away; a mod that cuts the ending
    // calls Park after hiding them (Worlds Collide's Esper Mountain after Ultros: Terra and Locke were
    // left standing in the next rooms, WC GitHub issue 7). It is the game's own reset, which sends
    // every resident actor back to the far-off spot; the next scene places them again.
    public static class ResidentActors
    {
        // returns how many stand-ins there were
        public static int Park()
        {
            var fc = FieldMaps.Controller;
            if (fc == null) return 0;
            int n = 0;
            try { n = fc.residentCharaEntityList?.Count ?? 0; } catch (Exception) { }
            fc.ResetPositionResidentCharaEntityList();
            return n;
        }
    }
}
