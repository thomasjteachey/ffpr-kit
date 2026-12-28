using System;
using System.Collections.Generic;
using System.Linq;

namespace PrKit.Events
{
    // One thing a figure of a scene does: a step, a turn, a pose, a jump ... (SnesEventAction with whom it is about).
    public struct SnesAct
    {
        public int Entity;                  // the PR entity id (the party: SnesActorPlan.Party)
        public string Name;
        public int[] Args;
        public int Frames;                  // how long it lasts, in the SNES game's frames
        public bool Still;                  // a step that doesn't turn the figure
        public int Arg => Args != null && Args.Length > 0 ? Args[0] : 0;
        public override string ToString() => $"{(Entity == SnesActorPlan.Party ? "party" : "e" + Entity)} {Name}" +
            (Args != null && Args.Length > 0 ? $"({string.Join(",", Args)})" : "") + (Still ? " still" : "");
    }

    // What the people of a scene do between two other commands, in the SNES game's own time: groups one after the other,
    // each of things that begin together and are waited for together (the longest). For a game whose event commands name one
    // action each (the dialect's "actors"): the remaster's script would start a puppet block for each and lose frames
    // between them. SnesActors plays it in the game; this half is free of the game.
    public sealed class SnesActorPlan
    {
        public const int Party = -1001;     // the entity id of the party's figure in the remaster's scripts

        public sealed class Group
        {
            public int Frames;
            public readonly List<SnesAct> Acts = new List<SnesAct>();
        }

        public readonly List<Group> Groups = new List<Group>();
        bool open;                          // the last group takes more

        // frames: the time it takes, whether or not whom it is about is there
        public void Add(IEnumerable<SnesAct> acts, int frames, bool last)
        {
            if (!open) Groups.Add(new Group());
            var g = Groups[^1];
            g.Acts.AddRange(acts);
            g.Frames = Math.Max(g.Frames, frames);
            open = !last;
        }

        public void Wait(int frames)
        {
            Groups.Add(new Group { Frames = frames });
            open = false;
        }

        public int Frames => Groups.Sum(g => g.Frames);
        public bool Moves(int entity) => Groups.Exists(g => g.Acts.Exists(a => a.Entity == entity));
        public override string ToString() => string.Join("; ", Groups.Select(g => $"{g.Frames}f" + (g.Acts.Count > 0 ? " " + string.Join(", ", g.Acts) : "")));

        // --- the SNES game's numbers (FF IV's field/npc.asm; facings 0 up, 1 right, 2 down, 3 left, then the poses 4 to 7) ----

        // where a figure jumps: two cells to the side it faces (a pose counts by its low bits), or on the spot (-1)
        public static int JumpTo(int facing) => (facing & 1) == 0 ? -1 : (facing & 2) == 0 ? 1 : 3;

        // how high it is at `t` (0 to 1) of the way, in pixels: NPCJumpYTbl
        public static double Height(double t) => t <= 0 || t >= 1 ? 0 : 100 * t * (1 - t);

        static readonly int[] Turn = { 3, 0, 1, 2 }, FastTurn = { 2, 2, 3, 0, 1, 2, 2, 2 };
        // the side a turning figure shows at `t` of the time
        public static int Side(bool fast, double t)
        {
            var sides = fast ? FastTurn : Turn;
            return sides[Math.Max(0, Math.Min(sides.Length - 1, (int)(t * sides.Length)))];
        }

        // the side the party shows while it whirls, by the game's frame count
        public static int Whirl(int frame) => frame + 16 >> 3 & 3;
    }
}
