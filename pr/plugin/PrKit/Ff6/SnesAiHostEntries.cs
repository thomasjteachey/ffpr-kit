using System;
using System.Collections.Generic;
using Last.Battle;
using UnityEngine;

namespace PrKit.Ff6
{
    // SnesAiHost, part 3: monsters coming and going: AI command F5 and the formations' hidden members.
    // F5 anim mode mask, as the SNES's action handler (MONSTER_ENTRY_EXIT, everything8215 action_2.asm)
    // does it: mode 0 restore (full HP, then show), 1 kill (untargetable, then hide), 2 show, 3 hide,
    // 4 hide with the battle kept from ending until a show, 5 hide with Wound; the mask is SNES monster
    // slots (0: the monster itself, resolved by the interpreter). A formation's byte 1 is its
    // shown-at-start mask: members outside it start hidden (the data's party_members: each slot's
    // monster, cell, shown at start, whether the PR party lists it).
    // The PR's way: a member the party doesn't list comes in with EventCommand.InBattleEnemy into its cell
    // (Square's AddEnemy abilities do the same: BattleFunction20 clears the cell's old enemy data first);
    // one that leaves gets the Gone condition (the PR's Escape), lifted when it comes back.
    public static partial class SnesAiHost
    {
        internal const int GoneCondition = 3;   // Escape: out of the battle
        const int NotTargetingCondition = 667;
        const int PresenterHead = 309;          // SNES monster id
        // the PR's own ways of keeping a member out (Hide, NoSelect, NotTargeting, Chadarnook's NoSelectChad,
        // EventFadeOut): a member a script shows comes back from all of them
        static readonly int[] OutConditions = { GoneCondition, 416, 625, NotTargetingCondition, 673, 675 };

        static void LiftOut(EventCommand ec, BattleEnemyData unit)
        {
            foreach (int c in OutConditions) Lift(ec, unit, c);   // by its condition id (they're types)
        }
        public static int Entries;             // for self-tests and the log
        public static string LastEntry = "";
        static int hiddenTurnLines;   // player-log lines for fights with a hidden member (a session's first 60)
        static int startHidesFor = -1;

        static BattleEnemyData UnitAt(Fight f, int slot)
        {
            var bm = BattlePlugManager.Instance();
            if (bm == null) return null;
            BattleEnemyData dead = null;   // a living one first: a cell can hold a dead one and its replacement
            foreach (var e in bm.GetEnemyUnits())
            {
                var ed = e?.TryCast<BattleEnemyData>();
                if (ed == null || !f.Slot.TryGetValue(ed.UniqueId, out int s) || s != slot) continue;
                if (!IsDead(f, ed)) return ed;
                dead = dead ?? ed;
            }
            return dead;
        }

        // the sprite (and its shadow) on or off: the Gone condition keeps a monster out of the battle (no
        // turns, no targeting: entry_exit_probe) but leaves it drawn
        static void SetVisible(int uniqueId, bool on, float fadeSeconds = 0f)
        {
            try
            {
                var ent = BattlePlugManager.Instance()?.EventCommand?.GetEnemyEntity(uniqueId);
                if (ent == null) return;
                string before = on ? BodyState(ent) : null;
                foreach (var r in ent.gameObject.GetComponentsInChildren<UnityEngine.Renderer>(true))
                    if (r != null) r.enabled = on;
                if (!on) return;
                // its renderers back on can still leave it unseen: the game's own show (the fade a hidden
                // formation member and an escape leave at zero) and its object active again
                if (!ent.gameObject.activeSelf) ent.gameObject.SetActive(true);
                if (fadeSeconds > 0f) ent.Hide(0f);   // prepare the native tint for the fade-in
                ent.Show(fadeSeconds);
                Undissolve(ent);
                if (visibleLines < 20) { visibleLines++; Log($" entry/exit: unique {uniqueId} shown: before [{before}], after [{BodyState(ent)}]"); }
            }
            catch (Exception e) { Hooks.WarnOnce("enemy-ai-visible", e); }
        }

        static int visibleLines;   // player-log lines for monsters shown again (a session's first 20)

        // the game's escape dissolves a monster away (its sprite material's _Alpha to -0.01) and lifting the
        // condition doesn't undo it: one the script brings back stayed unseen with its renderers on (a hidden part
        // of a monster, 2026-12-12). A shown monster's material keeps the dissolve on at _Alpha 1 (its death
        // fizzle runs through it), so only the alpha goes back
        static void Undissolve(Last.Battle.BattleSpriteEntity ent)
        {
            foreach (var r in ent.gameObject.GetComponentsInChildren<UnityEngine.Renderer>(true))
            {
                var m = r != null ? r.sharedMaterial : null;
                if (m != null && m.HasProperty("_Alpha") && m.GetFloat("_Alpha") < 1f) m.SetFloat("_Alpha", 1f);
            }
        }

        internal static string BodyState(Last.Battle.BattleSpriteEntity ent)
        {
            try
            {
                int n = 0, onCount = 0;
                var mats = new List<string>();
                foreach (var r in ent.gameObject.GetComponentsInChildren<UnityEngine.Renderer>(true))
                {
                    n++;
                    if (r != null && r.enabled) onCount++;
                    var m = r != null ? r.sharedMaterial : null;
                    if (m == null || !m.HasProperty("_Alpha")) continue;
                    string tint = m.HasProperty("_TintColor") ? $" tint a {m.GetColor("_TintColor").a:0.##}" : "";
                    string weight = m.HasProperty("_TintColorWeight") ? $" weight {m.GetFloat("_TintColorWeight"):0.##}" : "";
                    string dis = m.HasProperty("_IsDissovle") ? $" dissolve {m.GetFloat("_IsDissovle"):0.##}" : "";
                    mats.Add($"{r.name}: alpha {m.GetFloat("_Alpha"):0.##}{dis}{tint}{weight} [{string.Join(",", m.shaderKeywords)}] at {r.transform.position}");
                }
                return $"active {ent.gameObject.activeInHierarchy}, renderers {onCount}/{n}, fade {ent.fadeAlpha} {ent.currentFadeStatus}; {string.Join("; ", mats)}";
            }
            catch (Exception e) { return e.GetType().Name; }
        }

        // test: each enemy's sprite state (bodies)
        internal static string BodiesForTest()
        {
            var bm = BattlePlugManager.Instance();
            if (bm == null) return "no battle";
            var parts = new List<string>();
            foreach (var e in bm.GetEnemyUnits())
            {
                if (e == null) continue;
                var ent = bm.EventCommand?.GetEnemyEntity(e.UniqueId);
                parts.Add($"enemy {e.UniqueId}: " + (ent == null ? "no entity" : BodyState(ent)));
            }
            return string.Join(" | ", parts);
        }

        // "everyone dies like a boss" (F5 xx 01/05 FF): the PR's erase-all, which ends the fight
        static bool EraseAllIn(List<SnesAiAction> entries)
        {
            foreach (var e in entries) if ((e.B2 == 1 || e.B2 == 5) && e.B3 == 0xFF) return true;
            return false;
        }

        // no monster left shown and alive (and no F5 mode 4 holding the battle open): the SNES ends the
        // battle there; the PR's erase-all does it here
        // Monsters hidden with their AI core kept are still in the PR's battle: once every shown monster is dead (the
        // SNES counts a hidden one as out), they take Escape so the PR's win check ends it as it did when they
        // were hidden with Escape. Not while something is still on its way in or a hold keeps the battle open, nor
        // while a monster is held at 0 HP (its script decides), and only after a second of it: a hit to 0 HP shows as
        // dead for a moment before a boss whose script decides its death is held at 1 HP.
        static void EndWithOnlyHidden(Fight f)
        {
            if (f.HiddenKeepingCore.Count == 0 || f.ErasingAll || f.Creating.Count > 0 || f.InFlightCell != 0 ||
                f.Deferred.Count > 0 || f.AtZero.Count > 0 || f.FollowupParty != 0 || !AllGone(f)) { f.OnlyHiddenSince = -1; return; }
            if (f.OnlyHiddenSince < 0) { f.OnlyHiddenSince = f.Clock; return; }
            if (f.Clock - f.OnlyHiddenSince < 1.0) return;
            var ec = BattlePlugManager.Instance()?.EventCommand;
            if (ec == null) return;
            foreach (int uid in f.HiddenKeepingCore)
            {
                try { ec.AddConditionEnemy(uid, GoneCondition); }
                catch (Exception e) { Hooks.WarnOnce("enemy-ai-hidden-end", e); }
                Log($" entry/exit: unique {uid} out of the battle: only hidden monsters were left");
            }
            f.HiddenKeepingCore.Clear();
        }

        static bool AllGone(Fight f)
        {
            if (f.HoldEnd) return false;
            var bm = BattlePlugManager.Instance();
            if (bm == null) return false;
            foreach (var e in bm.GetEnemyUnits())
            {
                var ed = e?.TryCast<BattleEnemyData>();
                if (ed == null || IsDead(f, ed)) continue;
                if (f.Slot.TryGetValue(ed.UniqueId, out int s) && f.Hidden.Contains(s)) continue;
                return false;
            }
            return true;
        }

        // the battle kept from ending (F5 mode 4; a death that brings others in), for at most `seconds`
        static void Hold(Fight f, BattlePlugManager bm, double seconds)
        {
            bm?.BattleEndJugment?.SetEnabled(false);
            f.HoldEnd = true;
            f.HoldUntil = Math.Max(f.HoldUntil, f.Clock + seconds);
        }

        // Death-triggered F2 00 replaces the enemy wave while the native encounter and its field return stay active.
        static bool HoldsFormationDeath(Fight f, BattleEnemyData self, int snesId)
        {
            if (!D.FormationChanges.ContainsKey(f.Formation)) return false;
            if (D.FormationFinalOnly.Contains(snesId)) return true;
            foreach (var enemy in BattlePlugManager.Instance().GetEnemyUnits())
                if (enemy != null && enemy.UniqueId != self.UniqueId && !IsDead(f, enemy)) return false;
            return true;
        }

        static bool QueueFormationChange(Fight f, SnesAiAction action, BattleEnemyData source)
        {
            int formation = action.B2 | (action.B3 & 0x7F) << 8;
            var data = D;
            if (action.B1 != 0 || source == null || data == null || !data.FormationChanges.TryGetValue(f.Formation, out var routes) ||
                !routes.TryGetValue(formation, out int party) || !data.PartyMembers.TryGetValue(party, out var members) ||
                !data.PartySlots.ContainsKey(party) || !Array.Exists(members, member => member != null && member[2] == 1)) return false;
            if (f.FollowupParty != 0) return true;
            f.FollowupParty = party;
            f.FollowupSource = source.UniqueId;
            f.FollowupAt = f.Clock + 2; // Give the departing enemy's final action time to start.
            Hold(f, BattlePlugManager.Instance(), 15);
            if (Verbose) Log($": formation change {f.Formation:x3} -> {formation:x3}, staging party {party}");
            return true;
        }

        static void RunFormationChange(Fight f, BattlePlugManager bm)
        {
            if (f.FollowupParty == 0 || f.Clock < f.FollowupAt) return;
            int party = f.FollowupParty;
            var enemies = bm.GetEnemyUnits();
            BattleEnemyData source = null;
            foreach (var enemy in enemies)
                if (enemy != null && enemy.UniqueId == f.FollowupSource) source = enemy;
            if (!f.HoldEnd)
            {
                f.FollowupParty = 0;
                if (source != null && f.AtZero.ContainsKey(source.UniqueId)) Kill(f, source, "formation change timed out");
                if (Verbose) Log($": formation change to party {party} timed out");
                return;
            }
            if (f.FollowupSlots == null)
            {
                QueueFormationMembers(f, party, source, bm);
                return;
            }
            if (f.Creating.Count != 0 || f.InFlightCell != 0) return;
            bool arrived = false;
            foreach (var enemy in enemies)
            {
                if (enemy == null || enemy.UniqueId == f.FollowupSource || IsDead(f, enemy)) continue;
                int cell = enemy.UniqueId;
                int slot = cell > 0 && cell < f.FollowupSlots.Length ? f.FollowupSlots[cell] : -1;
                if (slot >= 0 && enemy.GetMonster()?.Id == PrMonsterOf(D.PartyMembers[party][slot][0])) arrived = true;
            }
            if (!arrived) return;

            // Keep the last enemy in the native roster at 1 HP until a member of the next wave is active.
            // A native battle script can otherwise end its main core and commit victory during the load.
            if (source != null && f.AtZero.ContainsKey(source.UniqueId)) Kill(f, source, "its formation changed");

            var data = D;
            var next = new Fight
            {
                Formation = data.Formations[party],
                Members = data.PartyMembers[party],
                CellSlots = f.FollowupSlots,
                Clock = f.Clock,
                BattleTime = f.BattleTime,
                Rng = f.Rng
            };
            Array.Copy(f.Vars, next.Vars, f.Vars.Length);
            // The native AI can still execute SyncAI while a defeated unit's death animation plays.
            // The game keeps those units for cleanup, while the SNES interpreter moves on to the new slots.
            foreach (var enemy in enemies)
                if (enemy != null && IsDead(f, enemy)) next.RetiredWaveUnits.Add(enemy.Pointer);
            Current = next;
            for (int slot = 0; slot < next.Members.Length; slot++)
            {
                var member = next.Members[slot];
                if (member != null && member[2] == 0) next.Hidden.Add(slot);
            }
            bm.BattleEndJugment?.SetEnabled(true);
            if (Verbose) Log($": formation {next.Formation:x3}, party {party} is entering");
        }

        static void QueueFormationMembers(Fight f, int party, BattleEnemyData source, BattlePlugManager bm)
        {
            var data = D;
            var cells = (int[])data.PartySlots[party].Clone();
            var members = data.PartyMembers[party];
            for (int slot = 0; slot < members.Length; slot++)
            {
                var member = members[slot];
                if (member == null || member[2] == 0) continue;
                int cell = member[1];
                if (source != null && cell == source.UniqueId)
                {
                    // InBattleEnemy cannot replace a living cell. Use an empty cell for an overlapping entrance.
                    int free = Array.FindIndex(cells, 1, value => value < 0);
                    if (free < 1) continue;
                    cells[cell] = -1;
                    cells[free] = slot;
                    cell = free;
                }
                f.Creating.Enqueue((PrMonsterOf(member[0]), cell, false, 0, 0));
            }
            f.FollowupSlots = cells;
            Hold(f, bm, 15);
        }

        static void RunDeferred(Fight f)
        {
            var bm = BattlePlugManager.Instance();
            if (bm == null) return;
            if (f.HoldEnd && f.Clock > f.HoldUntil)
            {
                bm.BattleEndJugment?.SetEnabled(true);   // nothing came: the battle may end again
                f.HoldEnd = false;
            }
            if (f.Deferred.Count == 0) return;
            for (int i = f.Deferred.Count - 1; i >= 0; i--)
            {
                var d = f.Deferred[i];
                bool gone = true;
                foreach (var e in bm.GetEnemyUnits())
                    if (e != null && d.unit != null && e.Pointer == d.unit.Pointer) gone = false;
                if (!gone && f.Clock < d.by) continue;
                f.Deferred.RemoveAt(i);
                try { ApplyEntries(f, d.slot, d.snesId, d.entries); }
                catch (Exception e) { Hooks.WarnOnce("enemy-ai-deferred", e); }
            }
        }

        static void Refill(Fight f, BattleEnemyData u)
        {
            var p = u?.BattleUnitDataInfo?.Parameter;
            if (p == null) return;
            // A mod boss's next life, or a held one its script hid and now restores: the PR may have marked it
            // knocked out at 0 HP meanwhile
            f.AtZero.Remove(u.UniqueId);
            foreach (int c in new[] { 5, 11 })
                if (HasCondition(u, c)) BattlePlugManager.Instance()?.EventCommand?.RecoveryConditionEnemy(u.UniqueId, c);
            p.CurrentHP = p.ConfirmedMaxHp();
        }

        // dead, unless a mod boss held at 0 HP (alive for its script, whatever the PR marked)
        static bool IsDead(Fight f, BattleUnitData u)
        {
            var ed = u?.TryCast<BattleEnemyData>();
            if (ed != null && f.AtZero.ContainsKey(ed.UniqueId)) return false;
            return IsDead(u);
        }

        static void ApplyEntries(Fight f, int self, int snesId, List<SnesAiAction> entries)
        {
            if (entries.Count == 0) return;
            var bm = BattlePlugManager.Instance();
            var ec = bm?.EventCommand;
            if (ec == null) return;
            int morphExitIndex = -1, morphOutgoingId = 0;
            for (int i = 0; i < entries.Count; i++)
            {
                var a = entries[i];
                int mode = a.B2, mask = a.B3 & 0x3F;
                int morphFrom = i + 1 < entries.Count ? MorphOutgoing(f, a, entries[i + 1]) : 0;
                // Presenter's F5 08/09 is a temporary retreat. Escape ends the native AI core and can
                // prevent the head's final attack. Let the SNES script keep its slot while it is untargetable.
                bool presenterRetreat = snesId == PresenterHead && (a.B1 == 8 && mode == 3 || a.B1 == 9 && mode == 2);
                var did = new List<string>();
                for (int s = 0; s < 6; s++)
                {
                    if ((mask >> s & 1) == 0) continue;
                    var unit = UnitAt(f, s);
                    bool alive = unit != null && !IsDead(f, unit);
                    if (mode == 0 || mode == 2)
                    {
                        f.HiddenByScript.Remove(s);
                        bool dormant = f.Dormant.Remove(s);
                        if (alive && !f.Hidden.Contains(s) && !OutByPr(unit))
                        {
                            if (mode == 0) Refill(f, unit);
                            did.Add($"{s}:here");
                        }
                        else if (alive)
                        {
                            LiftOut(ec, unit);
                            f.HiddenKeepingCore.Remove(unit.UniqueId);
                            if (morphFrom == 0) AnimateEntry(f, ec, unit, a.B1, true);
                            else
                            {
                                BeginFormChange(f, ec, unit.UniqueId, morphFrom);
                                morphExitIndex = i + 1;
                                morphOutgoingId = morphFrom;
                            }
                            if (mode == 0) Refill(f, unit);
                            f.Hidden.Remove(s);
                            // Hiding ends the PR battle AI core. Lifting its out condition only shows the sprite:
                            // CounterModule skips even final attacks while that core is inactive. Re-enter the
                            // same monster's AI when its SNES script brings it back (Whelk's head, Number 128's arms).
                            var integrator = Last.Interpreter.Integrator.Instance;
                            if (integrator != null && !integrator.IsBattleAICoreAlive(unit.UniqueId))
                            {
                                bool entered = integrator.BattleAICoreEntry(unit.UniqueId);
                                if (Verbose) Log($" entry/exit: unique {unit.UniqueId} AI core re-entered: {entered}");
                            }
                            did.Add($"{s}:back");
                        }
                        else if (!dormant && HiddenLater(entries, i, s))
                        {
                            // restored and hidden at once (vanilla Number 128's arms: their death's F5 00 then F5 03):
                            // alive and out of sight for the script, nothing brought in until its script shows it
                            f.Hidden.Add(s);
                            f.Dormant.Add(s);
                            f.HiddenByScript.Add(s);
                            f.HiddenTurnAt[s] = f.Clock + HiddenTurnSeconds;
                            did.Add($"{s}:dormant");
                        }
                        else
                        {
                            bool queued = Bring(f, bm, s, unit, (a.UntargetableEntrySlots & (1 << s)) != 0, a.B1, morphFrom, out string result);
                            did.Add(result);
                            if (queued && morphFrom != 0)
                            {
                                morphExitIndex = i + 1;
                                morphOutgoingId = morphFrom;
                            }
                        }
                        if (f.HoldEnd && f.Creating.Count == 0 && f.InFlightCell == 0)
                        {
                            bm.BattleEndJugment?.SetEnabled(true);
                            f.HoldEnd = false;
                        }
                    }
                    else
                    {
                        if (mode != 3 && mode != 4) { f.HiddenByScript.Remove(s); f.Dormant.Remove(s); }
                        if (!alive || f.Hidden.Contains(s)) continue;
                        // These entries apply in one pass. Hiding the active monster before showing it
                        // again can dispose the native AI interpreter while it is queuing this counter.
                        if (s == self && (mode == 3 || mode == 4) && ShownNext(entries, i, s)) continue;
                        // The game ends the battle as soon as its last enemy is out, before any replacement this
                        // pass asked for exists: the leaving one is only hidden until one arrives (within a second).
                        // Not made untargetable: its own act this pass (its lines) aims at itself, and the game's
                        // act set-up throws on an untargetable self-target.
                        bool morphing = i == morphExitIndex && unit.UniqueId == morphOutgoingId;
                        bool selfExit = false;
                        if (!morphing && !presenterRetreat && (f.Creating.Count > 0 || f.InFlightCell != 0) && !OthersShown(f, unit))
                            f.GoneOnArrival.Add((unit.UniqueId, mode == 1 || mode == 5));
                        else if (presenterRetreat || s != self || morphing)
                        {
                            // A temporarily hidden monster leaves the party's targets but keeps its PR AI
                            // core: Escape ends that core, and the one re-entered when it is shown again took no turns
                            // and never ran its death (2026-12-12: a returned part's death left it drawn while the rest
                            // dissolved). Its turns out of sight are the host's idle ones; the battle still ends when
                            // only hidden monsters are left (EndWithOnlyHidden)
                            ec.AddConditionEnemy(unit.UniqueId, NotTargetingCondition);
                            if (!presenterRetreat) f.HiddenKeepingCore.Add(unit.UniqueId);
                        }
                        else selfExit = true;
                        if (!morphing)
                        {
                            bool animated = BeginEntryAnimation(f, ec, unit, a.B1, false, escapeAfter: selfExit);
                            if (selfExit) ec.AddConditionEnemy(unit.UniqueId, animated ? NotTargetingCondition : GoneCondition);
                            if (!animated)
                            {
                                CancelEntryAnimation(f, unit.UniqueId);
                                SetVisible(unit.UniqueId, false);
                            }
                        }
                        f.Hidden.Add(s);
                        f.AtZero.Remove(unit.UniqueId);
                        if (mode == 3 || mode == 4)
                        {
                            f.HiddenByScript.Add(s);
                            f.HiddenTurnAt[s] = f.Clock + HiddenTurnSeconds;
                        }
                        did.Add($"{s}:gone");
                        if (mode == 4) Hold(f, bm, 30);
                    }
                }
                Entries++;
                LastEntry = $"monster {snesId} slot {self}: {a} -> {string.Join(" ", did)}";
                if (Verbose) Log(" entry/exit: " + LastEntry);
                else if (hiddenTurnLines < 60) { hiddenTurnLines++; Log(" entry/exit: " + LastEntry); }   // players' logs too
            }
        }

        // another enemy alive and shown besides `unit`
        static bool OthersShown(Fight f, BattleEnemyData unit)
        {
            var bm = BattlePlugManager.Instance();
            if (bm == null) return true;
            foreach (var e in bm.GetEnemyUnits())
            {
                var ed = e?.TryCast<BattleEnemyData>();
                if (ed == null || ed.UniqueId == unit.UniqueId || IsDead(f, ed)) continue;
                if (f.Slot.TryGetValue(ed.UniqueId, out int s) && f.Hidden.Contains(s)) continue;
                return true;
            }
            return false;
        }

        // kept out by one of the PR's own ways (a PR party's member it hides itself: Chadarnook's other form under
        // NoSelectChad, a QA batch): a script's show brings it in from there too
        static bool OutByPr(BattleEnemyData unit)
        {
            foreach (int c in OutConditions) if (HasCondition(unit, c)) return true;
            return false;
        }

        // a later entry of the same list hides slot s (F5 mode 3/4)
        static bool ShownNext(List<SnesAiAction> entries, int i, int slot)
        {
            int mask = 1 << slot;
            for (int j = i + 1; j < entries.Count; j++)
            {
                if ((entries[j].B3 & mask) == 0) continue;
                return entries[j].B2 == 0 || entries[j].B2 == 2;
            }
            return false;
        }

        static bool HiddenLater(List<SnesAiAction> entries, int i, int s)
        {
            for (int j = i + 1; j < entries.Count; j++)
                if ((entries[j].B2 == 3 || entries[j].B2 == 4) && ((entries[j].B3 & 0x3F) >> s & 1) != 0) return true;
            return false;
        }

        // A member its script hid (F5 hide) keeps running its script out of sight, as the SNES's hidden monsters do:
        // their timers and AI go on, and what they pick can't act. Number 128's arms (vanilla's and a mod's) bring
        // themselves back that way ("if I'm gone and the timer has passed: restore me"); the host gave hidden members
        // no turns, so a hidden arm never came back (the user's Deck, 2026-11-29). Its attacks are dropped; its
        // variables, timers, entries and misc effects apply. A turn every HiddenTurnSeconds of the host's clock.
        internal const double HiddenTurnSeconds = 2.5;
        public static int HiddenTurnsRun;   // self-tests and the log

        static void HiddenTurns(Fight f)
        {
            if (f.HiddenByScript.Count == 0) return;
            BattleUnitData[] units = null;
            foreach (int s in new List<int>(f.HiddenByScript))
            {
                if (f.Clock < f.HiddenTurnAt[s]) continue;
                f.HiddenTurnAt[s] = f.Clock + HiddenTurnSeconds;
                var unit = UnitAt(f, s);
                bool dormant = f.Dormant.Contains(s);
                int uid = unit?.UniqueId ?? -1;
                if (uid < 0 && dormant)   // the PR may drop a dead one from its list: its script by its slot
                    foreach (var kv in f.Slot) if (kv.Value == s) { uid = kv.Key; break; }
                if (uid < 0 || !f.Hidden.Contains(s) || (!dormant && IsDead(f, unit)) || !f.Monsters.TryGetValue(uid, out var m))
                {
                    f.HiddenByScript.Remove(s);
                    f.Dormant.Remove(s);
                    continue;
                }
                int snesId = f.SnesId.TryGetValue(uid, out int sid) ? sid : -1;
                try
                {
                    units ??= Units();
                    var acts = SnesAi.RunMain(m, 4 + s, new View(f, units));
                    var entries = new List<SnesAiAction>();
                    Plan(f, m, snesId, s, acts, units, new List<string>(), entries);   // its attacks go nowhere
                    if (!EraseAllIn(entries)) ApplyEntries(f, s, snesId, entries);
                    HiddenTurnsRun++;
                    if (Verbose) Log($" hidden turn: monster {snesId} slot {s}{(dormant ? " (dormant)" : "")}: {string.Join("; ", acts)}");
                }
                catch (Exception e) { Hooks.WarnOnce("enemy-ai-hidden-turn", e); }
            }
        }

        // a member brought in the PR's way: into its cell, a dead one's data there cleared first (AddEnemy's
        // CreateEnemy does the same); the new unit joins the fight as that slot when it appears
        static bool Bring(Fight f, BattlePlugManager bm, int s, BattleEnemyData dead, bool untargetable,
            int animation, int morphFrom, out string result)
        {
            var m = f.Members != null && s < f.Members.Length ? f.Members[s] : null;
            int cell = m != null ? m[1] : dead?.UniqueId ?? 0;
            int id = m != null ? m[0] : dead != null && f.SnesId.TryGetValue(dead.UniqueId, out int sid) ? sid : -1;
            if (cell <= 0 || id < 0)
            {
                result = $"{s}:unknown";
                return false;
            }
            CancelEntryAnimation(f, cell);
            f.Slot.Remove(cell);
            f.SnesId.Remove(cell);
            if (f.CellSlots != null && cell < f.CellSlots.Length) f.CellSlots[cell] = s;
            int prId = PrMonsterOf(id);
            f.Creating.Enqueue((prId, cell, untargetable, animation, morphFrom));
            // The old unit can leave this pass, before the game's asynchronous replacement exists.
            Hold(f, bm, 15);
            f.Hidden.Remove(s);
            result = $"{s}:in({prId}@{cell})";
            return true;
        }

        // the PR monster for an SNES monster brought in: e + 1, or for one past the SNES's 384 (a mod's grown table:
        // A mod 1000 + e, EX 1512-1539) the PR row the data's copies {PR id: SNES id} name for it. Copies of a
        // monster under 384 are the PR's own copies of a regular (the Coliseum's), so they never decide (2026-11-20).
        static int PrMonsterOf(int snes)
        {
            int best = 0;
            if (snes >= 384 && D?.Copies != null)
                foreach (var kv in D.Copies)
                    if (kv.Value == snes && (best == 0 || kv.Key < best)) best = kv.Key;
            return best > 0 ? best : snes + 1;
        }

        // the queued members, one at a time: the next once the last is on the field (or 3 s on)
        static void PumpCreations(Fight f)
        {
            var bm = BattlePlugManager.Instance();
            var ec = bm?.EventCommand;
            if (ec == null) return;
            if (f.InFlightCell > 0)
            {
                BattleEnemyData arrived = null;
                foreach (var e in bm.GetEnemyUnits())
                {
                    var ed = e?.TryCast<BattleEnemyData>();
                    if (ed != null && ed.UniqueId == f.InFlightCell && !IsDead(ed)) arrived = ed;
                }
                if (arrived == null && f.Clock - f.InFlightSince < 3) return;
                if (arrived != null && f.InFlightAnimation != 0)
                {
                    if (ec.GetEnemyEntity(arrived.UniqueId)?.CharacterSR == null && f.Clock - f.InFlightSince < 3) return;
                    if (f.InFlightMorphFrom != 0) BeginFormChange(f, ec, arrived.UniqueId, f.InFlightMorphFrom);
                    else BeginEntryAnimation(f, ec, arrived, f.InFlightAnimation, true);
                }
                else if (arrived == null && f.InFlightMorphFrom != 0) SetVisible(f.InFlightMorphFrom, false);
                if (arrived != null && f.InFlightUntargetable)
                    ec.AddConditionEnemy(arrived.UniqueId, NotTargetingCondition);
                f.InFlightCell = 0;
                foreach (var (uid, dies) in f.GoneOnArrival)
                {
                    // F5's kill: the game's own death (no death script: it left by its script), so the party's
                    // targets lose it too; an escaped unit held at 1 HP stays among them
                    BattleEnemyData left = null;
                    foreach (var e in bm.GetEnemyUnits())
                    {
                        var ed = e?.TryCast<BattleEnemyData>();
                        if (ed != null && ed.UniqueId == uid) left = ed;
                    }
                    if (dies && left != null && !IsDead(left))
                    {
                        f.Erased.Add(uid);
                        Kill(f, left, "left at a hand-off, its replacement here");
                    }
                    else
                    {
                        ec.AddConditionEnemy(uid, GoneCondition);
                        ec.AddConditionEnemy(uid, NotTargetingCondition);   // out of the party's targets too
                    }
                }
                if (Verbose && f.GoneOnArrival.Count > 0) Log($" entry/exit: unique {string.Join(", ", f.GoneOnArrival.ConvertAll(x => x.uid))} out (a replacement arrived)");
                f.GoneOnArrival.Clear();
                if (f.Creating.Count == 0 && f.HoldEnd && f.FollowupParty == 0)
                {
                    bm.BattleEndJugment?.SetEnabled(true);
                    f.HoldEnd = false;
                }
            }
            if (f.Creating.Count == 0) return;
            var (prId, cell, untargetable, animation, morphFrom) = f.Creating.Dequeue();
            if (f.FollowupParty == 0)
            {
                try { bm.BattleStatusControl?.BattleStatusControlInfo?.RemoveEnemyData(cell); }
                catch (Exception e) { Hooks.WarnOnce("enemy-ai-remove", e); }
            }
            ec.InBattleEnemy(prId, cell);
            f.InFlightCell = cell;
            f.InFlightUntargetable = untargetable;
            f.InFlightAnimation = animation;
            f.InFlightMorphFrom = morphFrom;
            f.InFlightSince = f.Clock;
        }

        // the battle's opening, the other way round: a member the mod's formation shows from the start that the
        // PR's battle script hides (sc_b_2009 puts NoSelect on Shiva, who comes in later in vanilla; a mod's
        // Ifrit and Shiva fight together): lifted for the battle's first 4 seconds (the script's own
        // BattleCondition may come a few frames in). The PR's NotTargeting stays (the mod's AI decides it: FB 06).
        // CombatIneffective (669) goes too: the PR keeps Ifrit and Shiva at it all fight (its routine ends the
        // battle, the win check skips them), so the game never killed them at 0 HP: Ifrit's "I sense a kindred
        // spirit..." / FB 02 left him standing at 0 HP and the battle went on (the user, 2026-11-29)
        static readonly int[] HideConditions = { 416, 625, 669, 673, 675 };

        static void StartShows(Fight f)
        {
            var d = D;
            if (d == null || d.StartShows.Count == 0 || f.Members == null || f.Clock > 4) return;
            if (!d.StartShows.Contains(battleParty)) return;
            var ec = BattlePlugManager.Instance()?.EventCommand;
            for (int s = 0; s < f.Members.Length; s++)
            {
                var m = f.Members[s];
                if (m == null || m[2] != 1) continue;
                var unit = UnitAt(f, s);
                if (unit == null || IsDead(f, unit)) continue;
                foreach (int c in HideConditions)
                    if (HasCondition(unit, c))
                    {
                        Lift(ec, unit, c);
                        if (Verbose) Log($": slot {s} (monster {m[0]}) shown from the start: the PR's condition {c} lifted");
                    }
            }
        }

        // the battle's opening: members the PR party lists but the SNES formation hides from the start
        // (Chadarnook's demon, one of Ifrit's Shivas, the three hidden Ultroses) leave at once
        static void StartHides()
        {
            if (!Active || startHidesFor == battleSerial) return;
            var bm = BattlePlugManager.Instance();
            if (bm == null || !bm.IsBattle() || bm.GetEnemyUnits().Length == 0) return;
            startHidesFor = battleSerial;
            var f = EnsureFight();
            if (f.Members == null || bm.EventCommand == null || f.PrEntrances) return;
            // only where the mod's scripts run the fight (a fight on the PR's own AI expects its members)
            var plugin = D?.Plugin;
            int morphForms = 0;
            for (int s = 0; s < f.Members.Length; s++)
            {
                var member = f.Members[s];
                if (member == null) continue;
                if (plugin == null || !plugin.Contains(member[0])) return;
                if (D.Scripts.TryGetValue(member[0], out var script))
                    morphForms |= SnesAi.MorphReveals(script, s);
            }
            bool keepAi = D?.PreloadedParties.Contains(battleParty) == true;
            for (int s = 0; s < f.Members.Length; s++)
            {
                var m = f.Members[s];
                if (m == null || m[2] != 0 || m[3] != 1) continue;
                var unit = UnitAt(f, s);
                if (unit == null) continue;
                // Escape detaches the native AI when an opening is set up. Re-entering the
                // interpreter when shown can leave the unit without a scheduled turn.
                if (keepAi || (morphForms & (1 << s)) != 0)
                    f.HiddenKeepingCore.Add(unit.UniqueId);
                else
                    bm.EventCommand.AddConditionEnemy(unit.UniqueId, GoneCondition);
                bm.EventCommand.AddConditionEnemy(unit.UniqueId, NotTargetingCondition);
                SetVisible(unit.UniqueId, false);
                if (Verbose) Log($": slot {s} (monster {m[0]}, cell {m[1]}) hidden from the start");
            }
        }
    }
}
