using System;

namespace PrKit.Ff6
{
    // Scene stand-ins back off the field. A scene's puppets -1..-N are resident actors
    // (FieldController.residentCharaEntityList): one per character, made when a scene first moves
    // them, whether or not that character is in the party. They outlive map changes, and the game
    // shows them again on the next map where they were left. A vanilla scene's own ending puts them
    // away; a mod that cuts the ending calls Park after hiding them (a mod's Esper Mountain
    // after Ultros: Terra and Locke stood in every room, GitHub a mod issue 7). It is the game's own
    // reset: the list empties, and the next scene makes them again.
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
