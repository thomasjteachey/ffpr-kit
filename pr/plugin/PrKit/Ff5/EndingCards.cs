using System.Collections.Generic;
using HarmonyLib;
using Native = Last.Interpreter.Instructions.SystemCall.Current;

namespace PrKit.Ff5
{
    // The ending's four closing cards (sc_e_0162_50-53, each a battle with one character, then the character's record):
    // Krile, Faris, Lenna, Bartz. A mod's game may end without one of them: another of the party stands in, Galuf and Krile
    // for each other (one place in the party). Each battle's script names its character again: in an effect on that unit
    // (PlayBattleEffect [side, unit, ...], whose method can't be hooked here), and in the record, opened by one method.
    public static class EndingCards
    {
        const int Galuf = 3, Krile = 5, EffectUnit = 1;
        const string BeforeEffect = "HideBattleUI", AfterRecord = "戦績表示終了";     // calls of every card's script
        static readonly Dictionary<int, int[]> OnePlace = new() { [Krile] = new[] { Galuf }, [Galuf] = new[] { Krile } };
        static bool enabled;     // the port hosts start again with every seed taken in while the game runs

        public static void Enable(Harmony h)
        {
            if (enabled || !Game.Require(PrGame.FF5)) return;
            enabled = true;
            PartyStandIns.Enable(h, OnePlace);
            Hooks.Patch(h, typeof(Native), "OpenEndRollStatusCommon", typeof(EndingCards), prefix: nameof(Card_Prefix));
            EventSystemCalls.RegisterExact(h, BeforeEffect, script => { PartyStandIns.Retarget(script, "PlayBattleEffect", EffectUnit); return null; });
            EventSystemCalls.RegisterExact(h, AfterRecord, _ => { PartyStandIns.PutBack(); return null; });
        }

        public static void Card_Prefix(ref int __0) => __0 = PartyStandIns.Current(__0);
    }
}
