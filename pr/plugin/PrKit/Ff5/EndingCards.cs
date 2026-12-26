using System.Collections.Generic;
using HarmonyLib;
using Native = Last.Interpreter.Instructions.SystemCall.Current;

namespace PrKit.Ff5
{
    // The ending's four closing cards (sc_e_0162_50-53, each a battle with one character, then the character's record):
    // Krile, Faris, Lenna, Bartz. A mod's game may end without one of them: another of the party stands in, Galuf and Krile
    // for each other (one place in the party). The cards name their character: every one opens by this one method.
    public static class EndingCards
    {
        const int Galuf = 3, Krile = 5;
        static readonly Dictionary<int, int[]> OnePlace = new() { [Krile] = new[] { Galuf }, [Galuf] = new[] { Krile } };

        public static void Enable(Harmony h)
        {
            if (!Game.Require(PrGame.FF5)) return;
            PartyStandIns.Enable(h, OnePlace);
            Hooks.Patch(h, typeof(Native), "OpenEndRollStatusCommon", typeof(EndingCards), prefix: nameof(Card_Prefix));
        }

        public static void Card_Prefix(ref int __0) => __0 = PartyStandIns.Current(__0);
    }
}
