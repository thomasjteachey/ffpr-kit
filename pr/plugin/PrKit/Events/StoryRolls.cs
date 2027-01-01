#if PRKIT_PORTS
using System.Collections.Generic;
using System.Linq;
using Last.Interpreter;
using Last.Interpreter.Instructions;

namespace PrKit.Events
{
    // `snesev play rolls 2 1`: what the remaster's scripts draw next (their SetRandomValue), for a stop that is played beside
    // the SNES game where the SNES event drew something: the lot of an auction. With none told a script draws as ever.
    static class StoryRolls
    {
        static readonly Queue<int> told = new();
        static bool hooked;

        internal static string Tell(IEnumerable<string> rolls)
        {
            if (!hooked)
                hooked = new HookGroup(new HarmonyLib.Harmony("prkit.storyrolls." + typeof(StoryRolls).Assembly.GetName().Name), typeof(StoryRolls), "story rolls")
                    .Add(typeof(External.Misc), "SetRandomValue", postfix: nameof(Drawn), args: new[] { typeof(MainCore) }).Apply().Installed == 1;
            told.Clear();
            foreach (var r in rolls.Select(int.Parse)) told.Enqueue(r);
            return hooked ? "play rolls " + string.Join(" ", told) : "error: play rolls: the scripts' draws aren't hooked";
        }

        public static void Drawn(MainCore __0)
        {
            var op = __0?.op;
            if (told.Count == 0 || op == null) return;
            if (op.sValues?[0] != "MapLocalVariable") { SnesEventStory.Note($"a draw into {op.sValues?[0]} isn't told"); return; }
            int value = told.Dequeue();
            DataStorage.Instance.Set(DataStorage.Category.kMapLocalVariable, op.iValues[0], value);
            SnesEventStory.Note($"drawn {value} of {op.iValues[1]}");
        }
    }
}
#endif
