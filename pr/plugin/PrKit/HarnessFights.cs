#if FF4_BUILD || FF5_BUILD || FF6_BUILD   // test-only harness parts: the SNES-era games' builds
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using Last.Battle;
using Last.Management;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit
{
    // The harness's `fights`: a test run's battles fought to their own end and written down, so a runner (tools/audit/
    // fights.py) can say what a player would have seen: which monsters came, whether each was drawn and where, which
    // forms and scripts followed, how it ended and what it gave. It never ends a battle, and never touches a monster.
    //   fights on [auto]     every battle from now on is written down; auto: the party fights by auto battle, asked for
    //                        again whenever a form or a script turned it off
    //   fights flee on|off   the party runs from each battle once it plays, as with the escape keys held (off: it fights)
    //   fights off           no more
    //   fights               the battle under way as JSON, else the last one ("none" before any)
    //   fights clear         the count starts again
    //   fights case NAME     the battles from here on belong to NAME ("case" in their lines; a line "[fight] case NAME" too)
    //   fights second on|off|draw   a battle command whose group has a second, rarer formation takes it, never takes it,
    //                        or draws as the game does (a port on the SNES event VM: SnesEventPackage.Pack)
    //   fights step          the party walks one cell, any way it can: "stepped down 12,3 -> 12,4", or "no step from ..."
    // When a battle is over its line goes in the log: [fight] {"n":3,"party":454,"end":"Win",...}; one that lasts puts
    // its line there every 60 s with "over":false and the monsters it still has ("now").
    //   phases, scripts      the battle's phases and battle scripts, in the order seen
    //   forms                one per change in who is on the field: at (seconds), party (monster_party id), monsters
    //                        [{id, u, hp, max, x, y, w, h, drawn}]: x and y 0-1 across and up the picture, w and h its size
    //   unseen               {"unit:monster id": the longest time a living one stood undrawn while the battle ran}
    //   outside              {"unit:monster id": the longest time a living one was drawn outside the picture}
    //   still                the longest time nobody acted
    //   acts                 actions ended; down: party members seen down at the end
    //   exp, ap, gil, drops  what the victory window counts up
    //   secs, game           real seconds and the game's own clock's
    public static class HarnessFights
    {
        sealed class Watch { public float Now, Worst; }

        sealed class Fight
        {
            public int N, Party, Acts, Down;
            public string End = "None", Phase = "", Case = "";
            public float Began, Game, StillNow, Still, Said;
            public bool Over;
            public readonly List<string> Phases = new List<string>(), Scripts = new List<string>();
            public readonly List<object> Forms = new List<object>();
            public string Who = "";
            public float ChangedAt = -1f;
            public readonly Dictionary<string, Watch> Unseen = new Dictionary<string, Watch>(), Outside = new Dictionary<string, Watch>();
            public int Exp = -1, Ap = -1, Gil = -1;
            public readonly List<int[]> Drops = new List<int[]>();
            public float Secs;
        }

        const float FormSettle = 1f;        // game seconds a new line-up has to appear before it is written down
        static bool on, auto, flee, registered;
        static int count;
        static string caseName = "";
        static Fight now, last;

        public static void Register()
        {
            if (registered) return;
            registered = true;
            Harness.Register("fights", Run, "fights [on [auto] | off | clear | case NAME | flee on|off | second on|off|draw | step]: every battle from now on written down (who came, " +
                "whether each was drawn, forms, scripts, the end, what it gave) as a [fight] line in the log; auto: the party fights by auto " +
                "battle; case: whose battles the next ones are; flee: the party runs from each battle; second: which formation of a battle group is fought; step: the party walks one cell; no argument: the last battle");
            BattleLifecycle.Entered += _ => { if (on) now = new Fight { N = ++count, Case = caseName, Began = Time.realtimeSinceStartup, Said = Time.realtimeSinceStartup }; };
            BattleLifecycle.Exited += r => Close(r.ToString());
        }

        static string Run(string[] a, int tick)
        {
            string sub = a.Length > 0 ? a[0].ToLowerInvariant() : "";
            switch (sub)
            {
                case "": return "fights: " + (now != null ? Text(now) : last != null ? Text(last) : on ? "none" : "off");
                case "on": on = true; auto = a.Length > 1 && a[1] == "auto"; return "fights: on" + (auto ? ", auto battle" : "");
                case "off": on = auto = flee = false; now = null; return "fights: off";
                case "clear": count = 0; last = null; return "fights: clear";
                case "case":
                    caseName = a.Length > 1 ? a[1] : "";
                    Kit.Info("[fight] case " + caseName);
                    return "fights: case " + caseName;
                case "flee":
                    flee = a.Length < 2 || a[1] != "off";
                    return "fights: " + (flee ? "the party runs" : "the party fights");
                case "step": return StepAway(tick);
#if PRKIT_PORTS
                case "second":
                    if (a.Length < 2 || a[1] is not ("on" or "off" or "draw")) return "error: fights second on|off|draw";
                    Events.SnesEventPackage.Pack.Second = a[1] == "draw" ? (bool?)null : a[1] == "on";
                    return "fights: second formations " + a[1];
#endif
                default: return "error: fights [on [auto] | off | clear | case NAME | flee on|off | second on|off|draw | step]";
            }
        }

        static string Text(Fight f) => JsonSerializer.Serialize(new Dictionary<string, object>
        {
            ["n"] = f.N, ["case"] = f.Case, ["party"] = f.Party, ["end"] = f.End, ["over"] = f.Over, ["phase"] = f.Phase,
            ["phases"] = f.Phases, ["scripts"] = f.Scripts, ["forms"] = f.Forms,
            ["unseen"] = f.Unseen.Where(p => p.Value.Worst > 0f).ToDictionary(p => p.Key, p => Round(p.Value.Worst)),
            ["outside"] = f.Outside.Where(p => p.Value.Worst > 0f).ToDictionary(p => p.Key, p => Round(p.Value.Worst)),
            ["still"] = Round(f.Still), ["acts"] = f.Acts, ["down"] = f.Down,
            ["exp"] = f.Exp, ["ap"] = f.Ap, ["gil"] = f.Gil, ["drops"] = f.Drops,
            ["secs"] = Round(f.Over ? f.Secs : Time.realtimeSinceStartup - f.Began), ["game"] = Round(f.Game),
            ["now"] = f.Over ? null : (BattlePlugManager.Instance()?.GetEnemyUnits() ?? new BattleEnemyData[0]).Where(u => u != null)
                .Select(u => new[] { u.MonsterMaster?.Id ?? 0, u.BattleUnitDataInfo?.Parameter?.CurrentHP ?? -1 }).ToList(),
        });

        static double Round(float v) => Math.Round(v, 2);

        static void Close(string end)
        {
            if (now == null) return;
            var f = now;
            now = null;
            f.Over = true;
            if (end != "None") f.End = end;
            f.Secs = Time.realtimeSinceStartup - f.Began;
            last = f;
            Kit.Info("[fight] " + Text(f));
        }

        // an action of either side ended (Harness.ActEnd_Postfix)
        internal static void Acted()
        {
            if (now == null) return;
            now.Acts++;
            now.StillNow = 0f;
        }

        // each frame (Harness.Update)
        internal static void Update()
        {
            if (!on) return;
            BattleLifecycle.Update();
            var f = now;
            if (f == null) return;
            try { Look(f, BattlePlugManager.Instance()); }
            catch (Exception e) { Hooks.WarnOnce("harness-fights", e); }
        }

        static void Look(Fight f, BattlePlugManager battle)
        {
            var bc = Object.FindObjectOfType<BattleController>();
            string phase = bc?.stateMachine?.Current.ToString() ?? "";
            if (phase != f.Phase && phase.Length > 0) { f.Phase = phase; f.Phases.Add(phase); }
            f.Game += Time.deltaTime;
            float real = Time.realtimeSinceStartup;
            if (real - f.Said > 60f) { f.Said = real; Kit.Info("[fight] " + Text(f)); }
            if (auto && (phase is "WinWait" or "WinResult" or "LoseWait" or "LoseResult") && Time.frameCount % 12 == 0) Harness.HoldKey("action", 2);
            var end = battle.BattleEndJugment?.GetEndJugment().ToString();
            if (end != null && end != "None") f.End = end;
            if (phase == "WinResult" && f.Exp < 0) Spoils(f, battle);
            if (phase != "Play") return;

            var integ = Last.Interpreter.Integrator.Instance;
            string script = MapScripts.MainCoreAlive(integ) ? integ.scriptName ?? "" : "";
            if (script.Length > 0 && !f.Scripts.Contains(script)) f.Scripts.Add(script);
            if (flee) Last.UI.BattleUIManager.Instance?.SetIsAEscape(true);
            else if (auto && Time.frameCount % 20 == 0) FightOn();
            f.StillNow += Time.deltaTime;
            f.Still = Math.Max(f.Still, f.StillNow);
            f.Down = (battle.GetPlayerUnits() ?? new BattlePlayerData[0]).Count(u => (u?.BattleUnitDataInfo?.Parameter?.CurrentHP ?? 1) <= 0);

            var units = battle.GetEnemyUnits() ?? new BattleEnemyData[0];
            string who = string.Join(" ", units.Where(u => u != null).Select(u => $"{u.UniqueId}:{u.MonsterMaster?.Id}"));
            if (who != f.Who) { f.Who = who; f.ChangedAt = f.Game; }
            var seen = units.Where(u => u != null).Select(u => (Unit: u, Look: Drawn(battle, u))).ToList();
            foreach (var (u, look) in seen)
            {
                int id = u.MonsterMaster?.Id ?? 0;
                bool alive = (u.BattleUnitDataInfo?.Parameter?.CurrentHP ?? 0) > 0;
                Count(f.Unseen, $"{u.UniqueId}:{id}", alive && !look.Drawn);
                Count(f.Outside, $"{u.UniqueId}:{id}", alive && look.Drawn && !look.Inside);
            }
            if (f.ChangedAt >= 0f && f.Game - f.ChangedAt >= FormSettle && units.Length > 0)
            {
                f.ChangedAt = -1f;
                int party = 0;
                try { party = BattleLedger.PartyId(battle) ?? 0; } catch (Exception) { }
                if (f.Party == 0) f.Party = party;
                f.Forms.Add(new Dictionary<string, object>
                {
                    ["at"] = Round(f.Game), ["party"] = party,
                    ["monsters"] = seen.Select(s => new Dictionary<string, object>
                    {
                        ["id"] = s.Unit.MonsterMaster?.Id ?? 0, ["u"] = s.Unit.UniqueId,
                        ["hp"] = s.Unit.BattleUnitDataInfo?.Parameter?.CurrentHP ?? -1,
                        ["max"] = s.Unit.BattleUnitDataInfo?.Parameter?.ConfirmedMaxHp() ?? -1,
                        ["x"] = Round(s.Look.At.x), ["y"] = Round(s.Look.At.y), ["w"] = Round(s.Look.At.width), ["h"] = Round(s.Look.At.height),
                        ["drawn"] = s.Look.Drawn,
                    }).ToList(),
                });
                Harness.Note($"fight {f.N} form {f.Forms.Count}: {who}");
            }
        }

        static void Count(Dictionary<string, Watch> of, string key, bool holds)
        {
            if (!of.TryGetValue(key, out var w)) of[key] = w = new Watch();
            w.Now = holds ? w.Now + Time.deltaTime : 0f;
            w.Worst = Math.Max(w.Worst, w.Now);
        }

        static void FightOn()
        {
            var ui = Last.UI.BattleUIManager.Instance;
            if (ui == null || ui.IsAuto()) return;
            var cfg = UserDataManager.Instance()?.Config;
            if (cfg != null) cfg.BattleModeIndex = 0;
            ui.SetIsAuto(true);
        }

        // what the victory window is about to count up
        static void Spoils(Fight f, BattlePlugManager battle)
        {
            var add = battle.BattleAddExpPlug;
            if (add == null) return;
            f.Exp = Counted(add, "GetExp", f.Party);
            f.Ap = Counted(add, "GetAp", f.Party);
            f.Gil = Counted(add, "GetGil", f.Party);
            var drops = battle.BattleItemDropPlug?.dropItemList;
            if (drops != null) foreach (var d in drops) if (d != null) f.Drops.Add(new[] { d.ContentId, d.DropValue });
        }

        // a total of the victory window's (its methods take nothing in one game, the battle's party or a switch in another)
        static int Counted(BattleAddExpPlug add, string name, int party)
        {
            var m = typeof(BattleAddExpPlug).GetMethod(name);
            return m?.Invoke(add, m.GetParameters().Select(p => p.ParameterType == typeof(int) ? party : p.ParameterType == typeof(bool) ? (object)false : null)
                .ToArray()) as int? ?? -1;
        }

        // whether a monster's picture is there for the player: its object on, a renderer on, a sprite in it, and its
        // material not faded out; and where on the picture its body is
        static (bool Drawn, bool Inside, Rect At) Drawn(BattlePlugManager battle, BattleEnemyData u)
        {
            var ent = battle.EventCommand?.GetEnemyEntity(u.UniqueId);
            var body = ent?.CharacterSR;
            var mesh = body?.MeshRenderer;
            if (mesh == null) return (false, false, default);
            var m = mesh.sharedMaterial;
            bool drawn = ent.gameObject.activeInHierarchy && mesh.enabled && body.gameObject.activeInHierarchy && body.Sprite != null
                         && (m == null || !m.HasProperty("_Alpha") || m.GetFloat("_Alpha") > 0.05f);
            var at = Place(mesh.bounds, ent.gameObject);
            bool inside = at.x > 0f && at.x < 1f && at.y > 0f && at.y < 1f;
            return (drawn, inside, at);
        }

        // a box of the world on the picture of the camera that draws it (its layer; the camera of its own scene first,
        // since the field's cameras stay on under a battle): the middle (0-1 across, 0-1 up) and size
        static Rect Place(Bounds b, GameObject of)
        {
            var draws = Camera.allCameras.Where(c => c != null && (c.cullingMask & (1 << of.layer)) != 0).ToList();
            var cam = draws.FirstOrDefault(c => c.gameObject.scene.name == of.scene.name) ?? draws.FirstOrDefault();
            if (cam == null) return default;
            var mid = cam.WorldToViewportPoint(b.center);
            Vector3 lo = cam.WorldToViewportPoint(b.min), hi = cam.WorldToViewportPoint(b.max);
            return new Rect(mid.x, mid.y, Math.Abs(hi.x - lo.x), Math.Abs(hi.y - lo.y));
        }

        // --- step: the party can walk ----------------------------------------------------------------------------------

        static string Said(string step) { Kit.Info("[fight] step " + step); return "fights: " + step; }

        static readonly string[] Ways = { "down", "up", "left", "right" };
        static int way, wayFrame;
        static Vector3 from;

        static string StepAway(int tick)
        {
            var player = FieldMaps.Controller?.player;
            if (player == null || Harness.InBattle) return "error: fights step: not on the field";
            var at = player.transform.position;
            if (tick == 0) { way = -1; from = at; wayFrame = 0; }
            if (Vector3.Distance(at, from) > 0.5f) return Said($"stepped {Ways[Math.Max(way, 0)]} from {from.x:0},{from.y:0}, field state {Harness.FieldState()}");
            if (way >= 0 && Time.frameCount - wayFrame < 40) return null;
            if (++way >= Ways.Length) return Said($"no step from {from.x:0},{from.y:0} ({Harness.FieldBusy() ?? "the field is free"}, field state {Harness.FieldState()})");
            Harness.HoldKey(Ways[way], 16);
            wayFrame = Time.frameCount;
            return null;
        }
    }
}
#endif
