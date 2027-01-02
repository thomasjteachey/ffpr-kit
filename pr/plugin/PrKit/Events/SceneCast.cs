#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using Last.Entity.Field;
using Last.Interpreter;
using UnityEngine;

namespace PrKit.Events
{
    // Who of the characters takes part in a scene, for a stop that is played beside the SNES game (Events/SnesEventStory.cs,
    // tools/duet/compare.py): each character's own actor (the scripts' -1, -2, ...) that was shown beside the party's leader,
    // how long and how far it walked. What a stop leaves behind doesn't tell of a party that splits up and comes together again.
    //   [cast] ID {"2": [seconds shown, cells walked, [x, y] first, [x, y] last, seconds shown as a second one of the leader]}
    //   [crowd] ID {"people": [how many of the room's own people a scene walks about, cells in all], "leader": cells}
    static class SceneCast
    {
        const int Characters = 16, Leader = -1001, Parked = 1000;       // (actors nobody uses wait far outside the room)
        sealed class One { public float Shown, Twice; public int Cells; public (int X, int Y) First, Last; }
        static readonly SortedDictionary<int, One> cast = new SortedDictionary<int, One>();

        static readonly Dictionary<IntPtr, ((int X, int Y) At, int Cells)> crowd = new();
        static int leaderCells, looks;
        static (int X, int Y)? leaderAt;

        public static void Clear()
        {
            cast.Clear();
            crowd.Clear();
            leaderCells = 0;
            leaderAt = null;
        }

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
            var own = new HashSet<IntPtr> { a, b };
            for (int c = 1; c <= Characters; c++)
                if (acc.GetFieldEntity(-c) is { } one) own.Add(one.Pointer);
            Crowd(fc, lead != null && SnesEventWalker.Shows(lead) ? lead : fc.player, own);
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

        // how far the scene walks the room's own people (not those who stroll by themselves) and the leader: a scene the port
        // plays without them leaves no other trace
        static void Crowd(Last.Map.FieldController fc, FieldEntity leader, HashSet<IntPtr> own)
        {
            if (looks++ % 3 != 0 || fc.entityList == null) return;
            static int Far((int X, int Y) p, (int X, int Y) q) => Math.Abs(p.X - q.X) + Math.Abs(p.Y - q.Y);
            static bool Out((int X, int Y) p) => p.X < 0 || p.Y < 0 || p.X > Parked || p.Y > Parked;
            if (SnesEventWalker.Shows(leader))
            {
                var at = SnesEventRunner.CellOf(fc, leader.transform.position);
                if (leaderAt is { } was && !Out(at) && Far(was, at) <= 3) leaderCells += Far(was, at);
                leaderAt = at;
            }
            foreach (var e in fc.entityList)
            {
                if (e?.TryCast<FieldNonPlayer>() == null || own.Contains(e.Pointer) || !SnesEventWalker.Shows(e)
                    || e.Property?.TryCast<Last.Map.PropertyNpc>() is { MoveType: > 0 }) continue;
                var at = SnesEventRunner.CellOf(fc, e.transform.position);
                if (Out(at)) { crowd.Remove(e.Pointer); continue; }
                crowd[e.Pointer] = crowd.TryGetValue(e.Pointer, out var one) ? (at, one.Cells + (Far(one.At, at) <= 3 ? Far(one.At, at) : 0)) : (at, 0);
            }
        }

        public static void Log(string id)
        {
            var walked = crowd.Values.Where(x => x.Cells > 0).ToArray();
            Kit.Info($"[crowd] {id} " + JsonSerializer.Serialize(new Dictionary<string, object> { ["people"] = new[] { walked.Length, walked.Sum(x => x.Cells) }, ["leader"] = leaderCells }));
            if (cast.Count > 0)
                Kit.Info($"[cast] {id} " + JsonSerializer.Serialize(cast.ToDictionary(k => k.Key.ToString(), k => new object[]
                { Math.Round(k.Value.Shown, 1), k.Value.Cells, new[] { k.Value.First.X, k.Value.First.Y }, new[] { k.Value.Last.X, k.Value.Last.Y }, Math.Round(k.Value.Twice, 1) })));
        }
    }
}
#endif
