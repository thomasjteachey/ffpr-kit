using System;
using System.Collections.Generic;
using System.Linq;

namespace PrKit.Events
{
    // The room an event warped to, while nobody sees it (the dialect's "rooms_open_black"). The SNES loads a room behind a black
    // screen or a closed window; the remaster fades each one in by itself before the event's next command has played: for half
    // a second the room stood there with everyone in their usual places, or a world with the party outside the castle.
    // Down: the picture is black. What an event does first is mostly setting up: it stays unseen, whatever is to be seen lifts.
    // This half is free of the game.
    public sealed class SnesEventCurtain
    {
        public bool Down { get; private set; }
        readonly HashSet<(int, string)> done = new HashSet<(int, string)>();

        public void Lower() { Down = true; done.Clear(); }
        public void Lift() { Down = false; done.Clear(); }

        static readonly HashSet<string> Seen = new HashSet<string>
        {
            "message", "ask", "offer", "choice", "item_ask", "name_check", "starting_jobs", "naming", "shop", "battle", "wait", "shake", "flash", "mosaic", "open_door", "tiles",
        };

        // a command the player answers: never in the dark, whatever the event says of the screen
        public static bool Asks(SnesEventInstr ins) => ins.Prim is "message" or "ask" or "offer" or "choice" or "item_ask" or "naming" or "name_check"
            or "starting_jobs" or "shop" or "battle";

        // whether a command is to be seen. Turning, showing or hiding somebody is setting up, once each: who does so again
        // looks around or blinks
        public bool Shows(SnesEventInstr ins, ICollection<string> setUp = null)
        {
            if (ins.Prim != "actor") return Seen.Contains(ins.Prim) && setUp?.Contains(ins.Prim) != true;
            var kinds = (ins.Actions ?? Array.Empty<SnesEventAction>()).Select(a => (ins.Object, Kind(a.Name))).ToList();
            if (kinds.Any(k => k.Item2 == null || k.Item2 != "" && done.Contains(k))) return true;
            foreach (var k in kinds) done.Add(k);
            return false;
        }

        static string Kind(string action) => action switch
        {
            "show" or "hide" or "toggle" => "there",
            "pose" => "look",
            "whirl" or "walk_anim_toggle" => "",
            _ => action.StartsWith("face_", StringComparison.Ordinal) ? "look" : null,
        };
    }
}
