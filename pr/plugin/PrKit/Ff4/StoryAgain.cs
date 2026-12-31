#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using HarmonyLib;
using Last.Interpreter;
using PrKit.Events;

namespace PrKit.Ff4
{
    // New Game+: a mod whose story begins again on the save it ended with. SysCall "KIT:story_again" (tools/ff4_again.py): every
    // chest is shut and none of the remaster's own story flags is set, as when a New Game begins. The SNES's switches are the
    // event package's own (the row's "bits"); levels, gear, spells and the bag stay. The story then begins as a New Game's does:
    // when an event leaves the package's "start" bit "again" on (a word with the Flame), the start event runs and the bit goes off.
    public static class StoryAgain
    {
        const string Command = "KIT:story_again";
        const DataStorage.Category First = DataStorage.Category.kScenarioFlag1, Last = DataStorage.Category.kTreasureFlag4;

        internal static void Enable(Harmony h, Func<bool> loaded)
        {
            SnesEventPrHost.AfterEvent += Begin;
            SysCalls.Register(h, Command, Clear, loaded);
        }

        internal static bool Pending => SnesEventRunner.Package?.Start is { Again: >= 0 } start &&
                                        SnesEventRunner.State?.Bit(start.Again) == true;

        static void Begin()
        {
            if (!Pending) return;
            var start = SnesEventRunner.Package.Start;
            SnesEventRunner.State.SetBit(start.Again, false);
            Kit.Info($"[again] the story begins: event {start.Event}");
            SnesEventRunner.Ask(start.Event);
        }

        static int Clear(string[] args, MainCore mc)
        {
            if (mc != null && !mc.IsFirstClock()) return 0;
            if (DataStorage.Instance is not { } store) { Kit.Error("[again] no story to clear"); return 0; }
            int gone = 0;
            for (var kind = First; kind <= Last; kind++)
                for (int i = 0; i < DataStorage.kFlagSegment; i++)
                    if (store.Get(kind, i) != 0) { store.Set(kind, i, 0); gone++; }
            Kit.Info($"[again] the story begins again: {gone} chests and story flags cleared");
            return 0;
        }
    }
}
#endif
