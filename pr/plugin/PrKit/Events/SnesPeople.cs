using System;
using System.Collections.Generic;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Entity.Field;
using Last.Map;
using UnityEngine;

namespace PrKit.Events
{
    // The NPCs a port put into its rooms (package "added"), as the SNES game has them beside where they stand: SnesEventRouter
    // shows and hides them (ShowAdded), this gives
    //   - an NPC of several looks the one the story asks for when the room loads (AddedNpc.Rank, package "people"/"members"), and
    //     the SNES object is that one from then on, for talks and scenes;
    //   - a wanderer its ground, cell by cell (the remaster's own keep to a rectangle), its pace, and how it picks its way: on
    //     as it goes half the time, else to a side, back only where nothing else is open. It stands between two cells as long
    //     as a cell takes. One an event moved stands still until the room loads again;
    //   - a figure that holds a pose (a sprite the SNES has one picture of) its animation, again after the game turned it on.
    public static class SnesPeople
    {
        sealed class Walker { public FieldNonPlayer Npc; public FieldNonPlayerAreaMoveController By; public SnesEventPackage.Ground Ground; public Vector2 Way; public float Since; public bool Back; }

        const int EffectObject = 11;      // a PR map object's type: a picture of the effects'

        static int visit = -1;
        static readonly HashSet<int> bodies = new HashSet<int>();                     // the entities whose look the room's load chose
        static readonly Dictionary<IntPtr, Walker> walkers = new Dictionary<IntPtr, Walker>();
        static readonly Dictionary<int, FieldEntity> posed = new Dictionary<int, FieldEntity>();
        static readonly HashSet<int> stand = new HashSet<int>();                      // wanderers an event moved
        static readonly Dictionary<int, int> things = new Dictionary<int, int>();     // who has no sides -> the facing they count as
        static readonly Dictionary<int, Vector3> apart = new Dictionary<int, Vector3>();   // a picture that follows an object: how far from it
        static readonly Dictionary<int, bool> broken = new Dictionary<int, bool>();   // tiles that follow an object (their row's entity): played?
        static bool hooked, dressed;
        static Harmony own;
        public static void Enable(Harmony h) => own = h;

        // The room was loaded: who the NPCs of several looks are, by the flags as they stand now.
        public static void Entered(int revision, SnesEventPackage p, int prMap, int snesMap)
        {
            if (visit == revision) return;
            visit = revision;
            bodies.Clear(); walkers.Clear(); posed.Clear(); stand.Clear(); broken.Clear(); things.Clear(); apart.Clear();
            dressed = false;
            if (!p.Added.TryGetValue(prMap, out var list)) return;
            var room = p.ByPrMap(prMap, snesMap)?.Pr;
            foreach (var a in list)
            {
                if (a.Thing || a.Unseen) things[a.Entity] = a.Facing;
                if (a.Rank < 0 || a.SnesMap != snesMap || p.BodyOf(a.Rank, SnesEventRunner.State) != a.Member) continue;
                bodies.Add(a.Entity);
                int obj = (SnesEventRunner.Dialect?.NpcFirst ?? 0) + a.Npc;
                if (room != null && a.Follows <= 0) room.Entities[obj] = a.Entity;
            }
        }

        // whether an NPC of several looks has this one here (one of a single look always has)
        public static bool Is(SnesEventPackage.AddedNpc a) => a.Rank < 0 || bodies.Contains(a.Entity);

        // an event moves the object: a wanderer goes no way of its own any more
        public static void Moved(int entity) => stand.Add(entity);

        // the facing of an object that has no sides (null: somebody who has)
        public static int? Thing(int entity) => things.TryGetValue(entity, out int f) ? f : null;

        // each frame on the field
        public static void Update(SnesEventPackage p, int prMap)
        {
            if (!p.Added.TryGetValue(prMap, out var list)) return;
            var fc = FieldMaps.Controller;
            if (fc?.entityList == null) return;
            if (!dressed)
            {
                dressed = true;
                foreach (var e in fc.entityList)
                {
                    int id = e?.Property?.EntityId ?? 0;
                    var a = id > 0 ? list.Find(x => x.Entity == id) : null;
                    if (a == null) continue;
                    if (a.Pose != null) posed[id] = e;
                    if (a.Ground < 0 || a.Ground >= p.Grounds.Count) continue;
                    var npc = e.TryCast<FieldNonPlayer>();
                    var by = npc == null ? null : fc.nonPlayerControllerManager?.GetTargetController(npc)?.TryCast<FieldNonPlayerAreaMoveController>();
                    if (by == null) { Hooks.WarnOnce("snes-walker", new InvalidOperationException($"entity {id} on map {prMap} has no area controller")); continue; }
                    Hook();
                    walkers[by.Pointer] = new Walker { Npc = npc, By = by, Ground = p.Grounds[a.Ground] };
                    var (speed, cell) = Pace(a.Speed);
                    by.speedId = speed;
                    by.moveIntervalSecBase = cell;
                    by.moveIntervalSec = cell * UnityEngine.Random.Range(0.1f, 1.2f);     // (they don't all set off at once)
                }
            }
            if (Time.frameCount % 5 == 0) Follow(list, fc);
            foreach (var w in walkers.Values) Steer(w);
            if (Time.frameCount % 6 == 0)
                foreach (var (id, e) in posed)
                {
                    if (e == null || e.gameObject == null || !e.gameObject.activeInHierarchy) continue;
                    string pose = list.Find(x => x.Entity == id).Pose;
                    if (e.GetCurrentAnimKey() != pose) e.CueAnimation(pose);
                }
        }

        // the pictures that are there while another object is (a fire over the spot one bumps into), and the room's own tiles
        // that lie one way while it is and another while it isn't (a bridge and what is left of it)
        public static void Follow(List<SnesEventPackage.AddedNpc> list, FieldController fc)
        {
            if (!list.Exists(a => a.Follows > 0) || fc.entityList == null) return;
            var there = SnesEventRouter.OnField(true);
            foreach (var e in fc.entityList)
            {
                if (e == null || e.gameObject == null) continue;
                if (e.TryCast<FieldTileAnimRegionEntity>() is { } tiles)
                {
                    var (x, y) = SnesEventRunner.CellOf(fc, e.transform.position);
                    var t = list.Find(r => r.Tiles && r.X == x && r.Y == y);
                    if (t == null || (broken.TryGetValue(t.Entity, out var was) && was) == there.Contains(t.Follows)) continue;
                    broken[t.Entity] = !was;
                    tiles.CueAnimation("", was ? 0 : 1);
                    continue;
                }
                int id = e.Property?.EntityId ?? 0;
                var a = id > 0 ? list.Find(r => r.Entity == id && r.Follows > 0) : null;
                if (a == null) continue;
                if (e.gameObject.activeSelf != there.Contains(a.Follows)) e.gameObject.SetActive(there.Contains(a.Follows));
                FieldEntity led = null;
                foreach (var o in fc.entityList) if (o?.Property != null && o.Property.EntityId == a.Follows) { led = o; break; }
                if (led == null) continue;
                if (!apart.TryGetValue(id, out var off)) apart[id] = off = e.transform.position - led.transform.position;
                if ((led.transform.position + off - e.transform.position).sqrMagnitude > .01f) e.transform.position = led.transform.position + off;
            }
        }

        // the SNES's four speeds: 64, 32, 16, 8 frames a cell. -> the remaster's nearest, and the seconds a cell takes
        static (FieldEntityConstants.FieldSpriteSpeedID, float) Pace(int speed)
        {
            float cell = 64f / (1 << speed) / 60f;
            return (speed switch
            {
                0 => FieldEntityConstants.FieldSpriteSpeedID.Quarter,
                1 => FieldEntityConstants.FieldSpriteSpeedID.Half,
                2 => FieldEntityConstants.FieldSpriteSpeedID.FieldPlayer,
                _ => FieldEntityConstants.FieldSpriteSpeedID.Double,
            }, cell);
        }

        // The ways a wanderer may pick next: the game draws one of the list, and another when that one is shut.
        static void Steer(Walker w)
        {
            if (w.Npc == null || w.Npc.gameObject == null || !w.Npc.gameObject.activeInHierarchy) return;
            if (w.Npc.IsMoving) { w.Since = 0; return; }
            w.Since += Time.deltaTime;
            var way = w.Npc.GetNormalizedDirectionVector();
            bool back = w.Since > 1.6f * w.By.moveIntervalSecBase;      // (it found nothing open)
            if (way == w.Way && back == w.Back || way == Vector2.zero) return;
            (w.Way, w.Back) = (way, back);
            var on = new Vector3(way.x, way.y, 0);
            var side = new Vector3(way.y, way.x, 0);
            var ways = back ? new[] { on, on, side, -side, -on } : new[] { on, on, side, -side };
            w.By.candidateDirections = new Il2CppStructArray<Vector3>(ways);
        }

        // test runs ("snesev people"): the NPCs of the SNES map this room stands for against what is on the field. Each has one
        // object if the state says it is there, on its cell, with a picture, and none if not; nobody else is here.
        public static string Check(SnesEventPackage p, int prMap)
        {
            var fc = FieldMaps.Controller;
            if (fc?.entityList == null || SnesEventRunner.State == null) return "error: not on the field";
            if (SnesEventRouter.Current() is not { } now) return $"people: map {prMap}: no SNES map here";
            var rows = p.Added.TryGetValue(prMap, out var list) ? list.FindAll(a => a.SnesMap == now.SnesMap) : new List<SnesEventPackage.AddedNpc>();
            var there = new Dictionary<int, FieldEntity>();
            var wrong = new List<string>();
            foreach (var e in fc.entityList)
            {
                if (e?.Property == null || e.gameObject == null || !e.gameObject.activeInHierarchy) continue;
                int id = e.Property.EntityId;
                if (rows.Exists(a => a.Entity == id)) there[id] = e;
                else if (e.TryCast<FieldNonPlayer>() != null) wrong.Add($"e{id} is nobody of the map's");
            }
            int first = SnesEventRunner.Dialect?.NpcFirst ?? 0, on = 0, off = 0;
            foreach (var npc in now.Room.Npcs)
            {
                var mine = rows.FindAll(a => a.Npc == npc.Index && a.Follows <= 0);
                if (mine.Count == 0) continue;                                  // (in the map's other room)
                bool shown = SnesEventRunner.State.Stands(first + npc.Index, npc.ShowBit);
                var here = mine.FindAll(a => there.ContainsKey(a.Entity));
                if (shown) on++; else off++;
                if (here.Count != (shown ? 1 : 0)) { wrong.Add($"npc {npc.Index}: {here.Count} here, its switch is {(shown ? "on" : "off")}"); continue; }
                if (!shown || here[0].Off) continue;
                var e = there[here[0].Entity];
                var cell = SnesEventRunner.CellOf(fc, e.transform.position);
                if (here[0].Ground < 0 ? cell != (here[0].X, here[0].Y) : !p.Grounds[here[0].Ground].Has(cell.X, cell.Y))
                    wrong.Add($"npc {npc.Index} at {cell}, not ({here[0].X}, {here[0].Y})");
                if (!here[0].Unseen && e.TryCast<FieldSpriteEntity>()?.SpriteRenderer?.sprite == null && (int)e.Property.ObjectType != EffectObject)
                    wrong.Add($"npc {npc.Index}: no picture");
            }
            return $"people: map {prMap}: SNES map {now.SnesMap}: {on} here, {off} not, {walkers.Count} walk, {posed.Count} posed, faults {wrong.Count}" +
                   (wrong.Count > 0 ? ": " + string.Join("; ", wrong) : "");
        }

        static void Hook()
        {
            if (hooked || own == null) return;
            hooked = true;
            if (!Hooks.Patch(own, typeof(FieldNonPlayerAreaMoveController), "WithinRange", typeof(SnesPeople), postfix: nameof(WithinRange_Postfix)))
                Kit.Warn("[snesev] FieldNonPlayerAreaMoveController.WithinRange not hooked: wanderers keep to a rectangle");
        }

        public static void WithinRange_Postfix(FieldNonPlayerAreaMoveController __instance, Vector2 __0, ref bool __result)
        {
            if (__instance == null || !walkers.TryGetValue(__instance.Pointer, out var w)) return;
            var fc = FieldMaps.Controller;
            if (fc == null) return;
            var (x, y) = SnesEventRunner.CellOf(fc, new Vector3(__0.x, __0.y, 0));
            __result = !stand.Contains(w.Npc?.Property?.EntityId ?? 0) && w.Ground.Has(x, y);
        }
    }
}
