using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Entity.Field;
using Last.Interpreter;
using Last.Map;
using UnityEngine;

namespace PrKit.Events
{
    // The people of a scene in the game (SysCall "KIT:actors N": the plan SnesEventPrHost gathered, SnesActorPlan). Everyone
    // keeps the SNES game's time: a step is given what is left of its group's time, so nothing drifts however long a scene
    // goes on; a group is over when its time is up and everybody it moved has arrived.
    //   - somebody off the field takes their steps unseen, and stands there when they are shown;
    //   - a step an event orders is never blocked;
    //   - the hidden party stays the figure the camera follows: only its picture is taken away, in every script and room until
    //     the event shows it (the remaster shows the party again at the end of each script);
    //   - a thing has no sides: it is moved and jumps, and keeps its picture.
    public static class SnesActors
    {
        public const string Command = "KIT:actors";
        const int Leader = SnesActorPlan.Party;
        const double Patience = 2;          // seconds a step may be late before the figure is put where it goes

        sealed class Mover { public FieldEntity E; public Vector3 To; public double Until; }
        sealed class Show { public FieldEntity E; public SnesAct Act; public int Side = -1; public Transform Lifted; public Vector3 Floor; }

        static readonly Dictionary<int, SnesActorPlan> plans = new Dictionary<int, SnesActorPlan>();
        static int numbers;
        static double Rate => SnesEventRunner.Dialect?.FrameRate ?? 60;

        // the plan that plays
        static SnesActorPlan plan;
        static int playing = -1, at, tick;
        static bool begun;
        static double begin, now, over;
        static int overTick = -9;
        static readonly List<SnesAct> held = new List<SnesAct>();                 // whose figure still ends a step of its own
        static readonly List<Mover> movers = new List<Mover>();
        static readonly List<Show> shows = new List<Show>();
        static readonly List<FieldEntity> free = new List<FieldEntity>();         // whose collision is off meanwhile

        // the SNES's facing of who an event turned: 0 to 3, or the pose 4 to 7 they hold
        static readonly Dictionary<int, int> facings = new Dictionary<int, int>();
        static int visit = -1;

        static bool veiled, whirls;
        static int whirled = -1;
        static readonly List<Renderer> veil = new List<Renderer>();
        public static bool PartyHidden => veiled;
        public static string LastPlan = "";

        public static void Enable(Harmony h, Func<bool> active) => SysCalls.Register(h, Command, (args, _) => Run(args), active);

        public static int New(SnesActorPlan p)
        {
            plans[++numbers] = p;
            return numbers;
        }

        // the game the plans belong to is left, or the event stopped
        public static void Reset()
        {
            Finish();
            plans.Clear();
            Ended();
        }

        // the event is over: who it posed keeps the pose, the party is there again
        public static void Ended()
        {
            Unveil();
            whirls = false;
            foreach (int id in facings.Where(f => f.Value < 4).Select(f => f.Key).ToList()) facings.Remove(id);
        }

        // The way someone looks, for a talk to give back once its event is over (SnesEventRouter.EventDone); null: not here,
        // or one that turns to the party: the game itself turns them back (FieldNonPlayerController keeps their direction)
        public static int? Looks(int id) =>
            Body(id) is { } e && !(e.TryCast<FieldNonPlayer>()?.EyeContact ?? false) ? Facing(id, e) : null;

        public static void LookBack(int id, int facing)
        {
            if (Body(id) is not { } e || Facing(id, e) == facing) return;
            if (facing < 4) facings.Remove(id); else facings[id] = facing;
            Look(id, e, facing);
        }

        // each frame while an event runs
        public static void Update()
        {
            if (veiled) Veil();
            if (!whirls) return;
            int side = SnesActorPlan.Whirl((int)(Time.time * Rate));
            if (side == whirled || Body(Leader) is not { } e) return;
            whirled = side;
            Look(Leader, e, side);
        }

        static int Run(string[] args)
        {
            if (args.Length == 0 || !int.TryParse(args[0], out int id) || !plans.TryGetValue(id, out var p)) return 0;
            if (playing != id)
            {
                Finish();
                (plan, playing, at, begun, begin) = (p, id, 0, false, 0);
                // (right after another: the time that one ended late is this one's)
                now = Time.frameCount - overTick <= 1 ? over : 0;
                tick = Time.frameCount;
                LastPlan = $"{id}: {p}";
                Kit.Info($"[snesev] actors {LastPlan}");
                if (FieldMaps.Active?.Revision is int v && v != visit)
                {
                    visit = v;
                    foreach (int who in facings.Keys.Where(k => k != Leader).ToList()) facings.Remove(who);
                }
            }
            if (!Play()) return 1;
            (over, overTick) = (now - begin, Time.frameCount);
            plans.Remove(id);
            Finish();
            return 0;
        }

        static bool Play()
        {
            if (Time.frameCount != tick) { now += Time.deltaTime; tick = Time.frameCount; }
            for (; at < plan.Groups.Count; at++, begun = false)
            {
                var g = plan.Groups[at];
                double time = g.Frames / Rate;
                if (!begun)
                {
                    begun = true;
                    // who appears or goes does so first
                    foreach (var a in g.Acts.OrderBy(a => a.Name == "show" || a.Name == "hide" ? 0 : 1)) Start(a, g);
                }
                else
                    foreach (var a in held.ToList())
                        if (Ready(Body(a.Entity))) { held.Remove(a); Start(a, g); }
                foreach (var s in shows) Turn(s, time > 0 ? (now - begin) / time : 1);
                if (now < begin + time || held.Count > 0 || !Arrived()) return false;
                foreach (var s in shows) Turn(s, 1);
                shows.Clear();
                begin = Math.Max(begin + time, now - .1);       // (held up: on from here)
            }
            return true;
        }

        // the plan is over, or was cut short
        static void Finish()
        {
            foreach (var s in shows) Turn(s, 1);
            foreach (var e in free) if (e != null) e.SetCollisionEnabled(true);
            shows.Clear(); free.Clear(); movers.Clear(); held.Clear();
            plan = null; playing = -1;
        }

        // --- whom it is about ---------------------------------------------------------------------------------------------

        static FieldEntity Body(int id)
        {
            if (id == Leader) return Party();
            var all = FieldMaps.Controller?.entityList;
            if (all == null || id <= 0) return null;
            foreach (var e in all)
                if (e?.Property != null && e.Property.EntityId == id && e.gameObject != null) return e;
            return null;
        }

        // the party's figure: the puppet the script that runs has for it, else the player
        internal static FieldEntity Figure() => Party();
        static FieldEntity Party()
        {
            foreach (var e in new[] { Puppet(), FieldMaps.Controller?.player?.TryCast<FieldEntity>() })
                if (e != null && e.gameObject != null && e.gameObject.activeInHierarchy) return e;
            return null;
        }

        static FieldEntity Puppet() =>
            Integrator.Instance is { entityAccessor: { } field } script ? field.GetFieldEntity(script.GetPartyLeaderPuppetEntityID()) : null;

        static bool Ready(FieldEntity e) => e == null || e.gameObject == null || !e.gameObject.activeInHierarchy || e.MoveTime <= 0;

        static int Facing(int id, FieldEntity e)
        {
            if (facings.TryGetValue(id, out int f)) return f;
            if (SnesPeople.Thing(id) is { } thing) return thing;
            var v = e.GetNormalizedDirectionVector();
            return Mathf.Abs(v.x) > Mathf.Abs(v.y) ? (v.x > 0 ? 1 : 3) : v.y > 0 ? 0 : 2;
        }

        static Vector2 Way(int side) => side switch { 0 => new Vector2(0, 1), 1 => new Vector2(1, 0), 2 => new Vector2(0, -1), _ => new Vector2(-1, 0) };

        // --- what they do -------------------------------------------------------------------------------------------------

        static void Start(SnesAct a, SnesActorPlan.Group g)
        {
            var e = Body(a.Entity);
            bool party = a.Entity == Leader;
            switch (a.Name)
            {
                case "show" when party: Unveil(); return;
                case "hide" when party: veiled = true; Veil(); return;
                case "whirl":
                    whirls = a.Arg != 0;
                    whirled = -1;
                    if (!whirls && e != null) Look(a.Entity, e, Facing(a.Entity, e));
                    return;
            }
            if (e == null) return;
            if (a.Name == "show" || a.Name == "hide")
            {
                SnesEventRouter.Brought(a.Entity, a.Name == "show");
                if (a.Name == "show") e.Show(0f); else e.Hide(0f);
                return;
            }
            if (!Ready(e)) { held.Add(a); return; }         // (it ends the step it is taking first)
            int facing = Facing(a.Entity, e);
            bool turns = g.Acts.Exists(b => b.Entity == a.Entity && b.Name.StartsWith("spin", StringComparison.Ordinal));
            if (a.Name.StartsWith("face_", StringComparison.Ordinal))
            {
                int side = Array.IndexOf(SnesEventRunner.Dialect.Dirs, a.Name.Substring(5));
                if (side < 0) return;
                facings[a.Entity] = side;
                if (!turns) Look(a.Entity, e, side);
                return;
            }
            switch (a.Name)
            {
                case "move":
                    if (!a.Still) facings[a.Entity] = facing = a.Arg;
                    Go(a, e, a.Arg, 1, a.Frames, g, a.Still || turns ? facing : -1);
                    break;
                case "pose":
                    facings[a.Entity] = a.Arg;
                    if (!turns) Look(a.Entity, e, a.Arg);
                    break;
                case "jump":
                    {
                        int to = SnesActorPlan.JumpTo(facing);
                        if (to >= 0)
                        {
                            facings[a.Entity] = to;
                            Go(a, e, to, 2, a.Frames, g, -1);
                        }
                        Play(a, e);
                        break;
                    }
                case "spin": case "spin_fast": Play(a, e); break;
            }
        }

        static void Play(SnesAct a, FieldEntity e)
        {
            var s = new Show { E = e, Act = a };
            if (a.Name != "spin")           // (the slow turn stays on the ground)
            {
                s.Lifted = e.VisualParent ?? e.TryCast<FieldSpriteEntity>()?.SpriteRenderer?.transform;
                if (s.Lifted != null) s.Floor = s.Lifted.localPosition;
            }
            shows.Add(s);
        }

        // a figure on the way through its jump or turn; at 1 it is over
        static void Turn(Show s, double t)
        {
            if (s.E == null || s.E.gameObject == null) return;
            if (s.Lifted != null) s.Lifted.localPosition = s.Floor + new Vector3(0, (float)SnesActorPlan.Height(t), 0);
            if (s.Act.Name == "jump") return;
            int side = t >= 1 ? Facing(s.Act.Entity, s.E) : SnesActorPlan.Side(s.Act.Name == "spin_fast", t);
            if (side == s.Side) return;
            s.Side = side;
            Look(s.Act.Entity, s.E, side);
        }

        // so many cells to a side in so many frames, turned that way (keep < 0) or with the look of a facing it keeps
        static void Go(SnesAct a, FieldEntity e, int side, int cells, int frames, SnesActorPlan.Group g, int keep)
        {
            var fc = FieldMaps.Controller;
            if (fc == null) return;
            if (a.Entity > 0) SnesPeople.Moved(a.Entity);
            var way = new Vector3(side == 1 ? cells : side == 3 ? -cells : 0, side == 2 ? cells : side == 0 ? -cells : 0, 0);
            var to = e.transform.position + fc.ConvertCellPositionToWorldPosition(way) - fc.ConvertCellPositionToWorldPosition(Vector3.zero);
            if (!e.gameObject.activeInHierarchy) { e.transform.position = to; return; }
            if (e.IsOnCollision) { e.SetCollisionEnabled(false); free.Add(e); }
            string look = a.Entity != Leader && SnesPeople.Thing(a.Entity) != null ? e.GetCurrentAnimKey() : keep < 0 ? "" : Key(e, keep) ?? "";
            var speed = (frames / cells) switch
            {
                >= 64 => FieldEntityConstants.FieldSpriteSpeedID.Quarter,
                >= 32 => FieldEntityConstants.FieldSpriteSpeedID.Half,
                >= 16 => FieldEntityConstants.FieldSpriteSpeedID.FieldPlayer,
                _ => FieldEntityConstants.FieldSpriteSpeedID.Double,
            };
            double left = Math.Max(begin + frames / Rate - now, .001);
            e.MoveTo(to, new Il2CppSystem.Nullable<FieldEntityConstants.FieldSpriteSpeedID>(speed), look, false,
                     new Il2CppSystem.Nullable<Vector2>(), (float)left);
            movers.Add(new Mover { E = e, To = to, Until = now + left + Patience });
        }

        static bool Arrived()
        {
            movers.RemoveAll(m =>
            {
                if (m.E == null || m.E.gameObject == null) return true;
                bool here = m.E.gameObject.activeInHierarchy;
                if (here && m.E.MoveTime > 0 && now < m.Until) return false;
                if (!here || m.E.MoveTime > 0)
                {
                    if (here) Kit.Warn($"[snesev] a step of {m.E.name} didn't end in its time");
                    m.E.transform.position = new Vector3(m.To.x, m.To.y, m.E.transform.position.z);
                }
                return true;
            });
            return movers.Count == 0;
        }

        // the look of a facing: a side, or the pose of the dialect's list
        static void Look(int id, FieldEntity e, int facing)
        {
            if (!e.gameObject.activeInHierarchy || id != Leader && SnesPeople.Thing(id) != null) return;
            if (facing < 4) { e.LookAt(Way(facing), true); return; }
            if (Key(e, facing) is { } key) e.CueAnimation(key, SnesEventRunner.Dialect.Poses[facing].Frame);
        }

        static string Key(FieldEntity e, int facing)
        {
            var s = e.TryCast<FieldSpriteEntity>();
            if (s == null) return null;
            if (facing < 4) return s.GetMovingAnimName(Way(facing));
            if (!SnesEventRunner.Dialect.Poses.TryGetValue(facing, out var pose)) return null;
            return new[] { pose.Key, pose.Key.ToLowerInvariant() }.FirstOrDefault(s.ContainsAnimationKey);
        }

        // --- the hidden party ---------------------------------------------------------------------------------------------

        static void Veil()
        {
            foreach (var e in new[] { Puppet(), FieldMaps.Controller?.player?.TryCast<FieldEntity>() })
            {
                if (e == null || e.gameObject == null) continue;
                foreach (var r in e.GetComponentsInChildren<Renderer>(true))
                    if (r != null && r.enabled) { r.enabled = false; veil.Add(r); }
            }
        }

        static void Unveil()
        {
            veiled = false;
            foreach (var r in veil) if (r != null) r.enabled = true;
            veil.Clear();
        }
    }
}
