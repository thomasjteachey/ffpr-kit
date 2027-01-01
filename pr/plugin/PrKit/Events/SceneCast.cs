#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using Last.Interpreter;
using UnityEngine;

namespace PrKit.Events
{
    // Who of the characters takes part in a scene, for a stop that is played beside the SNES game (Events/SnesEventStory.cs,
    // tools/duet/compare.py): each character's own actor (the scripts' -1, -2, ...) that was shown beside the party's leader,
    // how long and how far it walked. What a stop leaves behind doesn't tell of a party that splits up and comes together again.
    //   [cast] ID {"2": [seconds shown, cells walked, [x, y] first, [x, y] last, seconds shown as a second one of the leader]}
    static class SceneCast
    {
        const int Characters = 16, Leader = -1001, Parked = 1000;       // (actors nobody uses wait far outside the room)
        sealed class One { public float Shown, Twice; public int Cells; public (int X, int Y) First, Last; }
        static readonly SortedDictionary<int, One> cast = new SortedDictionary<int, One>();

        public static void Clear() => cast.Clear();

        public static void Look()
        {
            try { LookAround(); }
            catch (Il2CppInterop.Runtime.Il2CppException) { }           // (the room is still on its way: it has no cells yet)
        }

        static void LookAround()
        {
            var fc = FieldMaps.Controller;
            var acc = Integrator.Instance?.entityAccessor;
            if (fc == null || fc.player == null || acc == null) return;
            var lead = acc.GetFieldEntity(Leader);
            IntPtr a = lead?.Pointer ?? IntPtr.Zero, b = fc.player.Pointer;
            bool leads = lead != null && SnesEventWalker.Shows(lead) || SnesEventWalker.Shows(fc.player);
            int leader = PartyState.Members().FirstOrDefault()?.characterStatusId ?? 0;
            for (int c = 1; c <= Characters; c++)
            {
                var e = acc.GetFieldEntity(-c);
                if (e == null || e.Pointer == a || e.Pointer == b || !SnesEventWalker.Shows(e)) continue;
                var at = SnesEventRunner.CellOf(fc, e.transform.position);
                if (at.X < 0 || at.Y < 0 || at.X > Parked || at.Y > Parked) continue;
                if (!cast.TryGetValue(c, out var one)) cast[c] = one = new One { First = at, Last = at };
                one.Shown += Time.deltaTime;
                if (c == leader && leads) one.Twice += Time.deltaTime;
                int step = Math.Abs(at.X - one.Last.X) + Math.Abs(at.Y - one.Last.Y);
                if (step <= 2) one.Cells += step;                                       // (further in a frame: put there)
                one.Last = at;
            }
        }

        public static void Log(string id)
        {
            if (cast.Count > 0)
                Kit.Info($"[cast] {id} " + JsonSerializer.Serialize(cast.ToDictionary(k => k.Key.ToString(), k => new object[]
                { Math.Round(k.Value.Shown, 1), k.Value.Cells, new[] { k.Value.First.X, k.Value.First.Y }, new[] { k.Value.Last.X, k.Value.Last.Y }, Math.Round(k.Value.Twice, 1) })));
        }
    }
}
#endif
