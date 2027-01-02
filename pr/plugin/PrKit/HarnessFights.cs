#if FF4_BUILD || FF5_BUILD || FF6_BUILD   // test-only harness parts: the SNES-era games' builds
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using Last.Battle;
using Last.Data;
using Last.Defaine;
using Last.Management;
using UnityEngine;
using Object = UnityEngine.Object;

namespace PrKit
{
    // The harness's `fights`: a test run's battles fought to their own end and written down, so a runner (tools/audit/
    // fights.py) can say what a player would have seen: which monsters came, whether each was drawn and where, which
    // forms and scripts followed, how it ended and what it gave. It never ends a battle, and never touches a monster
    // unless it is asked to (wear).
    //   fights on [auto]     every battle from now on is written down; auto: the party fights by auto battle, asked for
    //                        again whenever a form or a script turned it off, with an attack on every monster at once
    //                        whenever its blows have hurt nobody for a while (a game that has one: Ff5/HarnessFights.cs)
    //   fights flee on|off   the party runs from each battle once it plays, the two escape keys held (off: it fights)
    //   fights skill <command>:<ability> ...   (auto) a monster left standing with its last point gets one of these from
    //                        whoever can act, in turn: one whose script waits for a certain skill. Till the next case
    //   fights skill first <command>:<ability> ...   (auto) ... from the battle's first turn on, and no blows with it: a
    //                        theft a scene asks about. After a dozen the party fights as always
    //   fights feed <monster>:<item content> ...   (auto) when that monster stands there alive, it gets the item from the
    //                        party, and no blows (Gau's stand-in on the Veldt). Till the next case
    //   fights wear on|off   a monster loses a sixteenth of its HP every half second once the battle has gone on for a while,
    //                        down to a twentieth, and lower the longer it lasts: a boss falls to a party of any level, by
    //                        the party's own blow, and its script still sees every HP it asks about
    //   fights lose          the next battle is one the story wants lost: nobody is kept from harm in it (keepalive), and its monsters keep their HP
    //   fights off           no more
    //   fights               the battle under way as JSON, else the last one ("none" before any)
    //   fights clear         the count starts again
    //   fights case NAME     the battles from here on belong to NAME ("case" in their lines; a line "[fight] case NAME" too);
    //                        one still under way then has not ended by itself, however it ends: its end is "Held", and
    //                        a `snesev walk` still under way is stopped, so the next one can start
    //   fights second on|off|draw   a battle command whose group has a second, rarer formation takes it, never takes it,
    //                        or draws as the game does (a port on the SNES event VM: SnesEventPackage.Pack)
    //   fights menu [load|title]   the menu a lost battle ends in: "game over menu: SaveLoadPopup line 0" (the last save?
    //                        0 yes, 1 no), "... CommandSelect line 1" (0 Load, 1 Return to Title), "... BackTitlePopup line
    //                        1" (sure? 0 yes, 1 no), "... none"; load, title: and the next key on the way there
    //   fights random off    no step starts a random battle, till `on` (a step after a case would be in its records)
    //   fights step          the party walks one cell, any way it can: "stepped down from 8,24"; "... (put there: no step from
    //                        8,40)" where only one of the cells near its own let it; "no step from ..." where none did
    // When a battle is over its line goes in the log: [fight] {"n":3,"party":454,"end":"Win",...}; one that lasts puts
    // its line there every 60 s with "over":false and the monsters it still has ("now").
    //   phases, scripts      the battle's phases and battle scripts, in the order seen
    //   forms                one per change in who is on the field: at (seconds), party (monster_party id), monsters
    //                        [{id, u, hp, max, x, y, w, h, drawn}]: x and y 0-1 across and up the picture, w and h its size
    //   unseen               {"unit:monster id": the longest time a living one stood undrawn while the battle ran} (not
    //                        the first 12 s after it was raised)
    //   outside              {"unit:monster id": the longest time a living one was drawn outside the picture} (not the
    //                        way in of one that slides into it: the last battle's second form takes 7 s)
    //   still                the longest time nobody acted
    //   all                  attacks on every monster at once the party made because its own blows hurt nobody, or because
    //                        the battle before ended "Restart" for them (a monster that begins the battle again at a blow
    //                        of a weapon: that case's next battle is fought with nothing else) (auto only)
    //   acts                 actions ended; down: party members seen down at the end
    //   exp, ap, gil, drops  what the victory window counts up
    //   secs, game           real seconds and the game's own clock's
    public static partial class HarnessFights
    {
        sealed class Watch { public float Now, Worst; }

        sealed class Fight
        {
            public int N, Party, Acts, ActsThen, Raises, Down, All, Hp = -1;
            public string End = "None", Phase = "", Case = "";
            public float Began, Game, StillNow, StillSaid, Still, Said, HurtAt, SkillAt, WornAt, LastPointAt;
            public bool Over, Held, NoBlows, Lose;
            public int StandsAt = -1, Skilled;
            public readonly List<string> Phases = new List<string>(), Scripts = new List<string>();
            public readonly List<object> Forms = new List<object>();
            public string Who = "";
            public float ChangedAt = -1f;
            public readonly Dictionary<string, Watch> Unseen = new Dictionary<string, Watch>(), Outside = new Dictionary<string, Watch>();
            public readonly HashSet<string> Arrived = new HashSet<string>(), Dead = new HashSet<string>();
            public readonly Dictionary<string, float> Raised = new Dictionary<string, float>();
            public int Exp = -1, Ap = -1, Gil = -1;
            public readonly List<int[]> Drops = new List<int[]>();
            public float Secs;
        }

        const float FormSettle = 1f;        // game seconds a new line-up has to appear before it is written down
        // a battle that stands: why, in the words of the game's own part (it sets this)
        public static Func<string> WhyStill;
        const float StillLong = 45f;
        // The game starts the next act only in a frame between two status ticks. With regen, poison and haste on everybody that gap is
        // shorter than a frame of "turbo 3", and nobody ever acts: so the clock takes small frames until somebody does.
        const float StillEase = 15f;
        static bool eased;
#if FF6_BUILD
        // (FF VI's own auto battle repeats the last command: after a place where nobody can fight, all of them Defend from then on)
        const float Unhurt = 15f;
#else
        const float Unhurt = 40f;           // game seconds of blows that hurt nobody before the party hits everybody
#endif
        const float SlideIn = 12f;          // ... a monster may take to slide into the picture the first time
        const float RaiseShown = 12f;       // ... a monster raised in battle may stand undrawn (its HP is back before its raise is shown)
        const float Between = 4f;           // ... between two of those attacks in a battle fought without blows, once somebody else has acted
        const float Alone = 20f;            // ... and when nobody has: each attack takes the front of the queue, and a monster that is down
                                            // falls (or takes its next form) in a turn of its own
        const int Misses = 3;               // so many of those attacks, or monsters raised, and the rest of the battle is fought without blows
        const float WearFrom = 8f, WearEvery = 0.5f, WearLower = 40f, WearStep = 10f;       // game seconds
        static bool on, auto, flee, wear, registered, lose;
        static int count;
        static string caseName = "";
        static Fight now, last;
        static readonly List<string[]> skills = new List<string[]>();
        static readonly List<int[]> wanted = new List<int[]>();     // the battles a scene is to draw, in order: each the rows with the same monsters
        static bool draws, skillFirst;
        const int SkillTries = 12;
        const int Standing = 4;             // so many actions while a monster stands with its last point before it gets the skill, and
                                            // between two of them (a scene has none, and mustn't be broken into)

        public static void Register()
        {
            if (registered) return;
            registered = true;
            Harness.Register("fights", Run, "fights [on [auto] | off | clear | case NAME | flee on|off | second on|off|draw | step]: every battle from now on written down (who came, " +
                "whether each was drawn, forms, scripts, the end, what it gave) as a [fight] line in the log; auto: the party fights by auto " +
                "battle; case: whose battles the next ones are; flee: the party runs from each battle; second: which formation of a battle group is fought; next: which of its battles a scene draws, one after another (each by its rows with the same monsters); step: the party walks one cell; no argument: the last battle");
            BattleLifecycle.Entered += _ =>
            {
                if (!on) return;
                now = new Fight { N = ++count, Case = caseName, Began = Time.realtimeSinceStartup, Said = Time.realtimeSinceStartup, Lose = lose };
                lose = false;
                if (last?.End == "Restart" && last.Case == caseName) PreferHitAll(now);
            };
            BattleLifecycle.Exited += r => Close(r.ToString());
        }

        static string Run(string[] a, int tick)
        {
            string sub = a.Length > 0 ? a[0].ToLowerInvariant() : "";
            switch (sub)
            {
                case "": return "fights: " + (now != null ? Text(now) : last != null ? Text(last) : on ? "none" : "off");
                case "on": on = true; auto = a.Length > 1 && a[1] == "auto"; return "fights: on" + (auto ? ", auto battle" : "");
                case "off": on = auto = flee = wear = false; now = null; return "fights: off";
                case "clear": count = 0; last = null; return "fights: clear";
                case "case":
                    caseName = a.Length > 1 ? a[1] : "";
                    skills.Clear();
                    feeds.Clear();
                    skillFirst = false;
                    wanted.Clear();
                    lose = false;
                    if (now != null) now.Held = true;
#if PRKIT_PORTS && (FF4_BUILD || FF5_BUILD)
                    Events.SnesEventWalker.Command(new[] { "walk", "stop" });      // (the case before never came to its end)
#endif
                    Kit.Info("[fight] case " + caseName);
                    return "fights: case " + caseName;
                case "flee":
                    flee = a.Length < 2 || a[1] != "off";
                    return "fights: " + (flee ? "the party runs" : "the party fights");
                case "lose": lose = true; return "fights: the next one is to be lost";
                case "wear":
                    wear = a.Length < 2 || a[1] != "off";
                    return "fights: monsters " + (wear ? "wear down" : "keep their HP");
                case "feed":
                    feeds.Clear();
                    foreach (var x in a.Skip(1).Select(x => x.Split(':')).Where(x => x.Length == 2)) feeds[int.Parse(x[0])] = x[1];
                    return "fights: feeds " + string.Join(" ", feeds.Select(x => x.Key + ":" + x.Value));
                case "skill":
                    skills.Clear();
                    skillFirst = a.Length > 1 && a[1] == "first";
                    skills.AddRange(a.Skip(1).Select(x => x.Split(':')).Where(x => x.Length == 2));
                    return "fights: skills " + (skillFirst ? "first " : "") + string.Join(" ", skills.Select(x => string.Join(":", x)));
                case "next":
                    if (!draws) draws = ScriptedEncounters.Register(new HarmonyLib.Harmony("prkit.harness.draws"), Drawn, int.MaxValue).Installed > 0;
                    if (!draws) return "error: fights next: a scene's battles can't be hooked";
                    wanted.Clear();
                    foreach (var x in a.Skip(1)) wanted.Add(x.Split(',').Select(int.Parse).ToArray());
                    return "fights: next " + string.Join(" ", a.Skip(1));
                case "step": return StepAway(tick);
                case "menu": return GameOverMenu(a.Length > 1 ? a[1] : null);
                case "random":
                    if (a.Length < 2 || a[1] is not ("on" or "off")) return "error: fights random on|off";
                    // (a build whose own options never asked for the rate: the test hooks the step itself)
                    if (!RandomEncounterFrequency.Shared && !RandomEncounterFrequency.Apply(new HarmonyLib.Harmony("prkit.harness.random"), null)) return "error: fights random: the game's step can't be hooked";
                    RandomEncounterFrequency.Silence(a[1] == "off");
                    return "fights: random battles " + a[1];
#if PRKIT_PORTS
                case "second":
                    if (a.Length < 2 || a[1] is not ("on" or "off" or "draw")) return "error: fights second on|off|draw";
                    Events.SnesEventPackage.Pack.Second = a[1] == "draw" ? (bool?)null : a[1] == "on";
                    return "fights: second formations " + a[1];
#endif
                default: return "error: fights [on [auto] | off | clear | case NAME | flee on|off | wear on|off | skill [first] C:A .. | next P[,P] .. | second on|off|draw | random on|off | step | menu [load|title]]";
            }
        }

        // a scene that draws one of several battles: the first wanted one that is among them (those before it were another scene's)
        static (int[] Parties, Action Completed)? Drawn(bool boss, IReadOnlyList<int> parties)
        {
            var own = parties.Where(p => p > 0).Distinct().ToArray();
            int n = own.Length < 2 ? -1 : wanted.FindIndex(w => w.Any(own.Contains));
            if (n < 0) return null;
            int party = wanted[n].First(own.Contains);
            wanted.RemoveRange(0, n + 1);
            Kit.Info($"[fight] next {party} of {string.Join(" ", own)}");
            return (Enumerable.Repeat(party, parties.Count).ToArray(), null);
        }

        static int menuAsked;
        static string GameOverMenu(string way)
        {
            var menu = Object.FindObjectOfType<Last.UI.KeyInput.GameOverPopupController>();
            string at = menu != null && menu.IsOpen ? menu.stateMachine?.Current.ToString() ?? "" : "none";
            var cursor = at switch
            {
                "SaveLoadPopup" => menu.view?.LoadPopup?.selectCursor, "CommandSelect" => menu.selectPopup?.selectCursor,
                "BackTitlePopup" => menu.commonPopup?.selectCursor, _ => null,
            };
            if (cursor == null) return $"game over menu: {at}";
            int line = cursor.Index, want = (way == "title") == (at == "BackTitlePopup") ? 0 : 1;
            string key = way == null ? "" : line == want ? "action" : ++menuAsked % 2 == 1 ? "down" : "right";     // (two lines, below or beside each other)
            if (key != "") Harness.HoldKey(key, 3);
            return $"game over menu: {at} line {line}" + (key == "" ? "" : ", " + key);
        }

        static string Text(Fight f) => JsonSerializer.Serialize(new Dictionary<string, object>
        {
            ["n"] = f.N, ["case"] = f.Case, ["party"] = f.Party, ["end"] = f.End, ["over"] = f.Over, ["phase"] = f.Phase,
            ["phases"] = f.Phases, ["scripts"] = f.Scripts, ["forms"] = f.Forms,
            ["unseen"] = f.Unseen.Where(p => p.Value.Worst > 0f).ToDictionary(p => p.Key, p => Round(p.Value.Worst)),
            ["outside"] = f.Outside.Where(p => p.Value.Worst > 0f).ToDictionary(p => p.Key, p => Round(p.Value.Worst)),
            ["still"] = Round(f.Still), ["acts"] = f.Acts, ["all"] = f.All, ["down"] = f.Down,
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
            Ease(false);
            f.Over = true;
            if (end != "None") f.End = end;
            if (f.Held) f.End = "Held";
            f.Secs = Time.realtimeSinceStartup - f.Began;
            last = f;
            Kit.Info("[fight] " + Text(f));
        }

        // an action of either side ended (Harness.ActEnd_Postfix)
        internal static void Acted()
        {
            if (now == null) return;
            now.Acts++;
            now.StillNow = now.StillSaid = 0f;
            Ease(false);
        }

        static void Ease(bool on)
        {
            if (on == eased || !Harness.EaseTurbo(on) && on) return;
            eased = on;
            Kit.Info(on ? "[fight] nobody acts: turbo eased to small frames: " + (WhyStill?.Invoke() ?? "?") : "[fight] somebody acts: turbo at its own pace again");
        }

        // the battle under way is one to lose
        internal static bool ToLose => now?.Lose == true;

        // the last battle was lost for good: its menu waits for an answer, and the game still calls that a battle
        internal static bool GameOver => now == null && last?.Phase == "GameOverPopup" && Harness.InBattle;

        // each frame (Harness.Update)
        static void WearDown(Fight f, IEnumerable<BattleEnemyData> units)
        {
            foreach (var p in units.Select(u => u?.BattleUnitDataInfo?.Parameter))
            {
                if (p == null) continue;
                int hp = p.CurrentHP, most = p.ConfirmedMaxHp(), mark = most / 20 >> Math.Min(16, (int)(Math.Max(0f, f.Game - WearLower) / WearStep));
                int worn = Math.Max(hp - Math.Max(1, most / 16), mark + 1);
                if (hp <= worn) continue;
                p.CurrentHP = worn;
                if (hp > 0) f.Hp -= hp - worn;      // (what the test itself takes is nobody's blow)
            }
        }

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
            // (a lost battle's last words wait for a key, whoever fought it)
            if ((auto && phase is ("WinWait" or "WinResult") || phase is "LoseWait" or "LoseResult") && Time.frameCount % 12 == 0) Harness.HoldKey("action", 2);
            var end = battle.BattleEndJugment?.GetEndJugment().ToString();
            if (end != null && end != "None") f.End = end;
            if (phase == "WinResult" && f.Exp < 0) Spoils(f, battle);
            if (phase == "GameOverPopup") { Close(f.End); return; }      // (the fight is over; the menu waits for an answer)
            if (f.Party == 0) try { f.Party = BattleLedger.PartyId(battle) ?? 0; } catch (Exception) { }    // (a short fight has no line-up written down)
            if (phase != "Play") return;

            var integ = Last.Interpreter.Integrator.Instance;
            string script = MapScripts.MainCoreAlive(integ) ? integ.scriptName ?? "" : "";
            if (script.Length > 0 && !f.Scripts.Contains(script)) f.Scripts.Add(script);
            if (flee) { if (Time.frameCount % 20 == 0) Harness.HoldKey("switchleft+switchright", 24); }   // (BattleMenuController.UpdateController; not with auto battle on)
            else if (auto && feeds.Count > 0 && Feed(f)) { }
            else if (auto && Time.frameCount % 20 == 0 && !SkillsFirst(f)) FightOn(!f.NoBlows);
            if (auto && !flee && skills.Count > 0) UseSkill(f);
            f.StillNow += Time.deltaTime;
            if (f.StillNow > StillEase) Ease(true);
            if (f.StillNow > f.StillSaid + StillLong) { f.StillSaid = f.StillNow; Kit.Info($"[fight] nobody has acted for {f.StillNow:0} s of the game's clock: {WhyStill?.Invoke() ?? "?"}"); }
            f.Still = Math.Max(f.Still, f.StillNow);
            f.Down = (battle.GetPlayerUnits() ?? new BattlePlayerData[0]).Count(u => (u?.BattleUnitDataInfo?.Parameter?.CurrentHP ?? 1) <= 0);

            var units = battle.GetEnemyUnits() ?? new BattleEnemyData[0];
            if (auto && !flee) HitAllWhenNobodyIsHurt(f, battle, units);
            if (wear && !f.Lose && f.Game >= WearFrom && f.Game - f.WornAt >= WearEvery) { f.WornAt = f.Game; WearDown(f, units); }
            if (wear && auto && !flee && !f.Lose) EndUnhittable(f, units);
            string who = string.Join(" ", units.Where(u => u != null).Select(u => $"{u.UniqueId}:{u.MonsterMaster?.Id}"));
            if (who != f.Who) { f.Who = who; f.ChangedAt = f.Game; }
            var seen = units.Where(u => u != null).Select(u => (Unit: u, Look: Drawn(battle, u))).ToList();
            foreach (var (u, look) in seen)
            {
                int id = u.MonsterMaster?.Id ?? 0;
                string key = $"{u.UniqueId}:{id}";
                bool alive = (u.BattleUnitDataInfo?.Parameter?.CurrentHP ?? 0) > 0;
                if (!alive) f.Dead.Add(key);
                else if (f.Dead.Remove(key)) { f.Raised[key] = f.Game; if (++f.Raises >= Misses) PreferHitAll(f); }
                bool raising = f.Raised.TryGetValue(key, out float at) && f.Game - at < RaiseShown;
                Count(f.Unseen, key, alive && !look.Drawn && !raising);
                Count(f.Outside, key, alive && look.Drawn && !look.Inside);
                if (look.Inside && f.Arrived.Add(key) && f.Outside[key] is { Worst: <= SlideIn } way) way.Worst = 0f;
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

        // Only a game with an alternative attack can turn off normal auto attacks.
        // Otherwise a split that revives several enemies strands the party at the command menu.
        static partial void PreferHitAll(Fight fight);

        // the party's blows hurt nobody: one attack on everybody
        static partial void HitAll(BattlePlugManager battle, BattlePlayerData who, BattleUnitData[] foes, ref bool done);

        static void HitAllWhenNobodyIsHurt(Fight f, BattlePlugManager battle, BattleEnemyData[] units)
        {
            var foes = units.Where(u => (u?.BattleUnitDataInfo?.Parameter?.CurrentHP ?? 0) > 0).ToArray();
            int hp = foes.Sum(u => u.BattleUnitDataInfo.Parameter.CurrentHP);
            if (hp != f.Hp && !f.NoBlows) { f.Hp = hp; f.HurtAt = f.Game; }
            bool falling = units.Any(u => (u?.BattleUnitDataInfo?.Parameter?.CurrentHP ?? 9) <= 1 && (u?.BattleUnitDataInfo?.Parameter?.ConfirmedMaxHp() ?? 0) > 1);
            if (f.Game - f.HurtAt < (!f.NoBlows ? Unhurt : f.Acts != f.ActsThen && !falling ? Between : Alone) || foes.Length == 0) return;
            f.HurtAt = f.Game;
            f.ActsThen = f.Acts;
            var who = (battle.GetPlayerUnits() ?? new BattlePlayerData[0]).FirstOrDefault(u => (u?.BattleUnitDataInfo?.Parameter?.CurrentHP ?? 0) > 0);
            bool done = false;
            if (who != null) HitAll(battle, who, foes, ref done);
            if (!done) return;
            if (++f.All >= Misses) f.NoBlows = true;
            Harness.Note($"fight {f.N}: {(f.NoBlows ? "no blows" : $"nobody hurt for {Unhurt:0} s")}, an attack on all");
        }

        // the foes stand with their last point and nothing the party does reaches them (one of the party takes every blow
        // meant for a boss, for as long as that one lives, and nobody dies here): after a good while they are felled
        const float Unhittable = 40f;

        static void EndUnhittable(Fight f, BattleEnemyData[] units)
        {
            var left = units.Select(u => u?.BattleUnitDataInfo?.Parameter?.CurrentHP ?? 0).Where(hp => hp > 0).ToArray();
            if (left.Length == 0 || left.Any(hp => hp > 1)) { f.LastPointAt = f.Game; return; }
            if (f.Game - f.LastPointAt < Unhittable || HarnessUnits.KillAll == null) return;
            f.LastPointAt = f.Game;
            Harness.Note($"fight {f.N}: nothing has reached the last point for {Unhittable:0} s: " + HarnessUnits.KillAll());
        }

        // a monster stands with its last point, and no blow ends it: the skill its script waits for
        static void UseSkill(Fight f)
        {
            var foes = HarnessUnits.Enemies();
            bool first = SkillsFirst(f);
            int k = first ? foes.FindIndex(Alive)
                          : foes.FindIndex(u => u?.BattleUnitDataInfo?.Parameter is { } p && p.CurrentHP <= 1 && !Has(p, ConditionType.UnableFight));
            if (k < 0) { f.StandsAt = -1; return; }
            if (first)
            {
                if (f.Game < f.SkillAt) return;
                f.SkillAt = f.Game + Between * 2;
            }
            if (f.StandsAt < 0) f.StandsAt = f.Acts;
            if (!first && f.Acts - f.StandsAt < Standing) return;
            var skill = skills[f.Skilled % skills.Count];
            var party = HarnessUnits.Players();
            int who = party.FindIndex(u => Alive(u) && Knows(u, skill[0]));
            if (who < 0) who = party.FindIndex(Alive);
            if (who < 0) return;
            f.StandsAt = f.Acts;
            f.Skilled++;
            Harness.Note($"fight {f.N}: {(first ? "the skill first" : "it stands with its last point")}: " + HarnessUnits.Act(new[] { "p" + who, skill[0], skill[1], "e" + k, "turn" }));
        }

        static readonly Dictionary<int, string> feeds = new Dictionary<int, string>();

        // somebody the party feeds stands there: the item goes to them, and nobody strikes. -> whether that is so
        static bool Feed(Fight f)
        {
            var foes = HarnessUnits.Enemies();
            int k = foes.FindIndex(u => Alive(u) && u.TryCast<BattleEnemyData>()?.MonsterMaster is { } m && feeds.ContainsKey(m.Id));
            if (k < 0) return false;
            if (Time.frameCount % 20 == 0) FightOn(false);
            if (f.Game < f.SkillAt) return true;
            f.SkillAt = f.Game + Between * 2;
            int who = HarnessUnits.Players().FindIndex(Alive);
            string item = feeds[foes[k].TryCast<BattleEnemyData>().MonsterMaster.Id];
            if (who >= 0) Harness.Note($"fight {f.N}: fed: " + HarnessUnits.Act(new[] { "p" + who, "3", "item:" + item, "e" + k, "turn" }));
            return true;
        }

        static bool SkillsFirst(Fight f) => skillFirst && skills.Count > 0 && f.Skilled < SkillTries;

        static bool Alive(BattleUnitData u) => (u?.BattleUnitDataInfo?.Parameter?.CurrentHP ?? 0) > 0;

        static bool Knows(BattleUnitData u, string command)
        {
            var list = u.TryCast<BattlePlayerData>()?.ownedCharacterData?.CommandList;
            if (list != null) foreach (var c in list) if (c != null && c.Id.ToString() == command) return true;
            return false;
        }

        static bool Has(CharacterParameterBase p, ConditionType what)
        {
            if (p.CurrentConditionList != null)
                foreach (var c in p.CurrentConditionList)
                    if (c != null && (ConditionType)c.ConditionType == what) return true;
            return false;
        }

        static void FightOn(bool byBlows)
        {
            var ui = Last.UI.BattleUIManager.Instance;
            if (ui == null || ui.IsAuto() == byBlows) return;
            var cfg = UserDataManager.Instance()?.Config;
            if (cfg != null) cfg.BattleModeIndex = 0;
            ui.SetIsAuto(byBlows);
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

        // a box of the world on the picture of the camera that draws it: the middle (0-1 across, 0-1 up) and size. Several
        // cameras have its layer (the field's stay on under a battle, a battle has more than one): the one with the box in
        // its picture, else the one of its own scene
        static Rect Place(Bounds b, GameObject of)
        {
            var draws = Camera.allCameras.Where(c => c != null && (c.cullingMask & (1 << of.layer)) != 0).ToList();
            Rect On(Camera cam)
            {
                var mid = cam.WorldToViewportPoint(b.center);
                Vector3 lo = cam.WorldToViewportPoint(b.min), hi = cam.WorldToViewportPoint(b.max);
                return new Rect(mid.x, mid.y, Math.Abs(hi.x - lo.x), Math.Abs(hi.y - lo.y));
            }
            var own = draws.Where(c => c.gameObject.scene.name == of.scene.name).Concat(draws).ToList();
            var sees = own.FirstOrDefault(c => { var at = On(c); return at.x > 0f && at.x < 1f && at.y > 0f && at.y < 1f; }) ?? own.FirstOrDefault();
            return sees == null ? default : On(sees);
        }

        // --- step: the party can walk (from the cell beside it, where it stands on one nobody can leave: a walk puts the
        // party on the chest it opens) ------------------------------------------------------------------------------------

        static string Said(string step) { Kit.Info("[fight] step " + step); return "fights: " + step; }

        static readonly string[] Ways = { "down", "up", "left", "right" };
        static readonly (int X, int Y)[] Beside = { (0, 1), (0, -1), (-1, 0), (1, 0), (0, 2), (0, -2), (-2, 0), (2, 0) };
        const float LandSettle = 1f, LandWait = 30f;      // s: the field free this long after the step; given up after
        static int way, wayFrame, side;
        static float landedAt, freeSince;                  // when the step was made (0 = not yet), and since when the field is free
        static string landed;
        static Vector3 from, stood;

        // the game's own gate: may the party step there
        static bool Free(Vector3 at) => FieldMaps.Controller.IsCanMoveToDestPosition(FieldMaps.Controller.player, ref at);

        // the cells around the party, as the game would let it walk them ("" in a build without the ports' field code)
        static string Around()
        {
#if PRKIT_PORTS && (FF4_BUILD || FF5_BUILD)
            if (Events.SnesEventRunner.PlayerCell() is { } at) return "; " + Events.SnesEventRunner.WalkGrid(at.X, at.Y, 4);
#endif
            return "";
        }

        // What the step set off (a way out of the room, the map's own script) comes to its end before the next case: a warp
        // sent into a map change leaves the field without a player, and every case after it fails.
        static string Landed()
        {
            float now = Time.realtimeSinceStartup;
            string busy = Harness.InBattle ? "a battle" : Harness.FieldBusy() ?? (FieldMaps.Controller?.player == null ? "no player" : null);
            if (busy != null) freeSince = 0f;
            else if (freeSince == 0f) freeSince = now;
            else if (now - freeSince > LandSettle) return Said($"{landed}, field state {Harness.FieldState()}");
            return now - landedAt > LandWait ? Said($"{landed}, and the field didn't come back in {LandWait:0} s ({busy})") : null;
        }

        static string StepAway(int tick)
        {
            if (tick == 0) landedAt = 0f;
            if (landedAt > 0f) return Landed();
            var player = FieldMaps.Controller?.player;
            if (player == null || Harness.InBattle) return "error: fights step: not on the field";
            var at = player.transform.position;
            if (tick == 0) { way = side = -1; from = at; wayFrame = 0; }
            if (Vector3.Distance(at, from) > 0.5f)
            {
                landed = $"stepped {Ways[Math.Max(way, 0)]} from {from.x:0},{from.y:0}" + (side < 0 ? "" : $" (put there: no step from {stood.x:0},{stood.y:0})");
                landedAt = Time.realtimeSinceStartup;
                freeSince = 0f;
                return null;
            }
            if (way >= 0 && Time.frameCount - wayFrame < 40) return null;
            if (++way >= Ways.Length)
            {
                if (side < 0) stood = from;
                do side++; while (side < Beside.Length && !Free(stood + new Vector3(16 * Beside[side].X, 16 * Beside[side].Y)));
                if (side >= Beside.Length)
                    return Said($"no step from {stood.x:0},{stood.y:0} nor from the cells beside it ({Harness.FieldBusy() ?? "the field is free"}, field state {Harness.FieldState()}, player {FieldMaps.Current?.playerStateMachine?.Current}){Around()}");
                from = player.transform.position = stood + new Vector3(16 * Beside[side].X, 16 * Beside[side].Y);
                way = 0;
            }
            Harness.HoldKey(Ways[way], 16);
            wayFrame = Time.frameCount;
            return null;
        }
    }
}
#endif
