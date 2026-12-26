using System;
using System.Collections.Generic;
using System.Linq;
using Last.Battle;
using Last.Management;
using UnityEngine;

namespace PrKit.Ff6
{
    // SnesAiHost: AI command F2, another formation in the same battle. The encounter and the field's return stay as they
    // are; the PR party the data names for the new formation comes in over the old one (SnesAiData.FormationChanges).
    // Third byte, bit 7: set, the new monsters come fresh (a boss's next form, asked for as the last one falls); clear,
    // each goes on with the HP its slot had (a living boss changing shape in its own turn).
    // What the script does around it is its staging, in this order: its acts and lines, F5 exits, FA 06 (the party runs
    // past the monster to the other side), then the new wave, by the F5 entrance written after the F2.
    public static partial class SnesAiHost
    {
        internal enum FormationStep { Acts, Cross, Crossing, Enter }

        internal sealed class NextFormation
        {
            public int Party, Source;       // the PR party to come, and the UniqueId of the monster whose script asked
            public bool KeepsHp, PartyCrosses;
            public int Entrance;            // the F5 animation it comes in with (0: none)
            public List<SnesAiAction> Exits = new List<SnesAiAction>();
            public int LinesBefore, Lines;  // the battle lines shown when it was asked for, and those the script filed with it
            public int[] Slots;             // the SNES slot of each cell once its members are on their way
            public readonly List<(int prId, int cell)> Late = new List<(int, int)>();   // they wait for the old wave's cells
            public EntityMeshRenderer.Direction? EnemiesFaced;   // the way the enemies looked before the party crossed
            public FormationStep Step;
            public double StepAt, GiveUpAt; // Clock: not before, and no longer than
        }

        const double FormationActsLimit = 14, FormationHold = 45;
        const double LateArrival = 2;   // after the rest of its wave: the old monsters' deaths have played by then

        // A monster whose own counter script asks for another formation decides at 0 HP what comes next; so does one
        // whose turns stay the PR's (SnesAiData.FormationFinalOnly).
        static bool HoldsFormationDeath(Fight f, int snesId) =>
            D.FormationChanges.ContainsKey(f.Formation) && (D.FormationFinalOnly.Contains(snesId) ||
                D.Scripts.TryGetValue(snesId, out var script) && SnesAi.CounterChangesFormation(script));

        // Its script ran at 0 HP and nothing keeps it: no formation to come, no death of its own under way, HP not restored.
        static void EndHeldForFormation(Fight f, BattleEnemyData ed, int snesId)
        {
            if (ed == null || f.Next != null || D.BossDeath.Contains(snesId) || !f.AtZero.ContainsKey(ed.UniqueId) ||
                f.EraseOnDeath.Contains(ed.UniqueId) || f.EndBattleRequested) return;
            f.PendingKill.Add(ed.UniqueId);
        }

        static bool QueueFormationChange(Fight f, SnesAiAction action, BattleEnemyData source, bool partyCrosses)
        {
            int formation = action.B2 | (action.B3 & 0x7F) << 8;
            var data = D;
            if (source == null || data == null || !data.FormationChanges.TryGetValue(f.Formation, out var routes) ||
                !routes.TryGetValue(formation, out int party) || !data.PartyMembers.TryGetValue(party, out var members) ||
                !data.PartySlots.ContainsKey(party) || !Array.Exists(members, member => member != null && member[2] == 1)) return false;
            if (f.Next != null) return true;
            f.Next = new NextFormation
            {
                Party = party,
                Source = source.UniqueId,
                KeepsHp = (action.B3 & 0x80) == 0,
                PartyCrosses = partyCrosses,
                Entrance = action.B1,
                LinesBefore = LinesShown,
                StepAt = f.Clock + 2,   // the departing monster's last act has time to start
                GiveUpAt = f.Clock + FormationActsLimit,
            };
            Hold(f, BattlePlugManager.Instance(), FormationHold);
            if (Verbose) Log($": formation change {f.Formation:x3} -> {formation:x3}, staging party {party}{(f.Next.KeepsHp ? ", HP kept" : "")}{(partyCrosses ? ", the party crosses" : "")}");
            return true;
        }

        // the script's F5 commands around its F2 (`before`: how many of them came first)
        static void StageFormationChange(Fight f, List<SnesAiAction> entries, int before)
        {
            var next = f.Next;
            if (next == null || next.Step != FormationStep.Acts) return;
            next.Exits.AddRange(entries.Take(before).Where(x => x.Op == SnesAiOp.EntryExit && x.B2 != 0 && x.B2 != 2));
            foreach (var shown in entries.Skip(before))
                if (shown.Op == SnesAiOp.EntryExit && (shown.B2 == 0 || shown.B2 == 2)) next.Entrance = shown.B1;
        }

        static BattleEnemyData EnemyOf(BattlePlugManager bm, int uid)
        {
            foreach (var enemy in bm.GetEnemyUnits())
                if (enemy != null && enemy.UniqueId == uid) return enemy;
            return null;
        }

        static void RunFormationChange(Fight f, BattlePlugManager bm)
        {
            var next = f.Next;
            if (next == null) return;
            var source = EnemyOf(bm, next.Source);
            if (!f.HoldEnd)
            {
                f.Next = null;
                if (source != null && f.AtZero.ContainsKey(source.UniqueId)) Kill(f, source, "formation change timed out");
                if (Verbose) Log($": formation change to party {next.Party} timed out");
                return;
            }
            if (next.KeepsHp && next.Slots == null && (source == null || IsDead(f, source)))
            {
                // the living monster that asked fell before anything came: it just dies
                f.Next = null;
                bm.BattleEndJugment?.SetEnabled(true);
                f.HoldEnd = false;
                return;
            }
            if (f.Clock < next.StepAt) return;
            switch (next.Step)
            {
                case FormationStep.Acts:
                    if (f.Clock < next.GiveUpAt && (LinesShown - next.LinesBefore < next.Lines || ActStaged(bm) || ActWaiting(bm, source))) return;
                    next.StepAt = f.Clock + TakeOut(f, bm, next);
                    next.GiveUpAt = next.StepAt + 4;
                    next.Step = next.PartyCrosses && !PartyOnTheLeft(bm) ? FormationStep.Cross : FormationStep.Enter;
                    return;
                case FormationStep.Cross:
                    if (f.Clock < next.GiveUpAt && (ActStaged(bm) || !PartyStands(bm))) return;
                    MoveParty(bm, BattleAnimatorBase.SpriteEntityState.BehemothPlayerMove);
                    next.StepAt = f.Clock + 0.3;
                    next.GiveUpAt = f.Clock + 5;
                    next.Step = FormationStep.Crossing;
                    return;
                case FormationStep.Crossing:
                    if (f.Clock < next.GiveUpAt && !PartyCrossed(bm)) return;
                    next.EnemiesFaced = Body(source)?.direction;
                    TurnField(bm);
                    next.Step = FormationStep.Enter;
                    return;
            }
            if (next.Slots == null) QueueFormationMembers(f, next, source, bm);
            else if (f.Creating.Count == 0 && f.InFlightCell == 0) EnterFormation(f, next, bm);
        }

        static bool ActStaged(BattlePlugManager bm) => bm.BattleActExection?.GetStatingAct() == true;

        // An act of its own still to play: many aim at the monster itself, which the game can't set up once nothing may target it.
        static bool ActWaiting(BattlePlugManager bm, BattleEnemyData unit)
        {
            var stack = bm.BattleActExection?.BattleActDataStack;
            if (stack == null || unit == null) return false;
            foreach (var act in stack)
                if (act?.AttackUnitData != null && act.AttackUnitData.Pointer == unit.Pointer) return true;
            return false;
        }

        // The script's exits before its F2: each leaves by its own animation, out of the party's reach. The seconds they take.
        static double TakeOut(Fight f, BattlePlugManager bm, NextFormation next)
        {
            double longest = 0;
            var ec = bm.EventCommand;
            foreach (var exit in next.Exits)
                for (int s = 0; ec != null && s < 6; s++)
                {
                    if ((exit.B3 >> s & 1) == 0 || f.Hidden.Contains(s)) continue;
                    var unit = UnitAt(f, s);
                    if (unit == null || IsDead(f, unit)) continue;
                    ec.AddConditionEnemy(unit.UniqueId, NotTargetingCondition);
                    f.Hidden.Add(s);
                    if (BeginEntryAnimation(f, ec, unit, exit.B1, false))
                        longest = Math.Max(longest, EntryEffect(exit.B1, false).frames / SnesFps);
                    else SetVisible(unit.UniqueId, false);
                    if (Verbose) Log($": slot {s} (unique {unit.UniqueId}) leaves before the next formation (F5 {exit.B1:x2})");
                }
            return longest;
        }

        static void QueueFormationMembers(Fight f, NextFormation next, BattleEnemyData source, BattlePlugManager bm)
        {
            var data = D;
            var cells = (int[])data.PartySlots[next.Party].Clone();
            var members = data.PartyMembers[next.Party];
            // InBattleEnemy cannot replace a unit that is still in the battle: a cell the old wave holds passes its member
            // to the nearest free one. Six after six don't fit the nine cells: the rest come once the old wave is out.
            var held = new HashSet<int>();
            foreach (var enemy in bm.GetEnemyUnits())
                if (enemy != null && !f.RetiredWaveUnits.Contains(enemy.Pointer)) held.Add(enemy.UniqueId);
            int coming = 0;
            for (int slot = 0; slot < members.Length; slot++)
            {
                var member = members[slot];
                if (member == null || member[2] == 0) continue;
                int cell = member[1];
                if (held.Contains(cell))
                {
                    int free = SnesAi.NearestCell(cell, k => k < cells.Length && cells[k] < 0 && !held.Contains(k));
                    if (free < 1)
                    {
                        next.Late.Add((PrMonsterOf(member[0]), cell));
                        continue;
                    }
                    cells[cell] = -1;
                    cells[free] = slot;
                    cell = free;
                }
                f.Creating.Enqueue((PrMonsterOf(member[0]), cell, false, next.Entrance, 0));
                coming++;
            }
            next.Slots = cells;
            if (next.KeepsHp && source != null && bm.EventCommand != null)
            {
                // alive: out of reach while its next shape is made, so that nothing hits a monster about to be another
                bm.EventCommand.AddConditionEnemy(source.UniqueId, NotTargetingCondition);
                if (f.Slot.TryGetValue(source.UniqueId, out int at)) f.Hidden.Add(at);
            }
            Hold(f, bm, 15 + 3 * coming);
        }

        // a unit of a wave that has left still in the cell
        static bool LeftBehind(Fight f, BattlePlugManager bm, int cell)
        {
            foreach (var enemy in bm.GetEnemyUnits())
                if (enemy != null && enemy.UniqueId == cell && f.RetiredWaveUnits.Contains(enemy.Pointer)) return true;
            return false;
        }

        static void EnterFormation(Fight f, NextFormation next, BattlePlugManager bm)
        {
            var data = D;
            var members = data.PartyMembers[next.Party];
            var old = new List<BattleEnemyData>();
            var arrived = new List<(BattleEnemyData unit, int slot)>();
            foreach (var enemy in bm.GetEnemyUnits())
            {
                if (enemy == null || f.RetiredWaveUnits.Contains(enemy.Pointer)) continue;
                int cell = enemy.UniqueId, slot = cell > 0 && cell < next.Slots.Length ? next.Slots[cell] : -1;
                if (slot >= 0 && !IsDead(f, enemy) && !next.Late.Exists(late => late.cell == cell) && enemy.GetMonster()?.Id == PrMonsterOf(members[slot][0])) arrived.Add((enemy, slot));
                else old.Add(enemy);
            }
            if (arrived.Count == 0) return;   // (the hold's limit ends the wait)

            var keptHp = new Dictionary<int, int>();
            foreach (var enemy in old)
            {
                if (IsDead(f, enemy)) continue;
                if (next.KeepsHp)
                {
                    // it goes on as another monster: no death of its own
                    int hp = enemy.BattleUnitDataInfo?.Parameter?.CurrentHP ?? 0;
                    if (hp > 0 && f.Slot.TryGetValue(enemy.UniqueId, out int slot)) keptHp[slot] = hp;
                    bm.EventCommand?.AddConditionEnemy(enemy.UniqueId, GoneCondition);
                    SetVisible(enemy.UniqueId, false);
                    continue;
                }
                // The old wave stayed in the native roster until one of the next was active: a native battle script can
                // otherwise end its main core and commit victory during the load.
                f.Erased.Add(enemy.UniqueId);
                Kill(f, enemy, "its formation changed");
                if (f.Slot.TryGetValue(enemy.UniqueId, out int s) && f.Hidden.Contains(s)) SetVisible(enemy.UniqueId, false);
            }

            var wave = new Fight
            {
                Formation = data.Formations[next.Party],
                Members = members,
                CellSlots = next.Slots,
                Clock = f.Clock,
                ZeroClock = f.ZeroClock,
                BattleTime = f.BattleTime,
                Rng = f.Rng
            };
            Array.Copy(f.Vars, wave.Vars, f.Vars.Length);
            if (next.KeepsHp) Array.Copy(f.MonsterTime, wave.MonsterTime, f.MonsterTime.Length);
            wave.EntryAnimations.AddRange(f.EntryAnimations);
            // The native AI can still execute SyncAI while a defeated unit's death animation plays.
            // The game keeps those units for cleanup, while the SNES interpreter moves on to the new slots.
            wave.RetiredWaveUnits.UnionWith(f.RetiredWaveUnits);
            foreach (var enemy in old) wave.RetiredWaveUnits.Add(enemy.Pointer);
            for (int slot = 0; slot < members.Length; slot++)
                if (members[slot] != null && members[slot][2] == 0) wave.Hidden.Add(slot);
            foreach (var (unit, slot) in arrived)
            {
                var p = unit.BattleUnitDataInfo?.Parameter;
                if (p != null && keptHp.TryGetValue(slot, out int hp)) p.CurrentHP = Math.Min(hp, p.ConfirmedMaxHp());
                var body = next.EnemiesFaced == null ? null : Body(unit);
                if (body != null && body.direction == next.EnemiesFaced) body.SetBackAttack();
            }
            foreach (var (prId, cell) in next.Late) wave.Creating.Enqueue((prId, cell, false, next.Entrance, 0));
            wave.CreateAt = wave.Clock + LateArrival;
            Current = wave;
            if (next.Late.Count > 0) Hold(wave, bm, LateArrival + 3 + 3 * next.Late.Count);
            else bm.BattleEndJugment?.SetEnabled(true);
            if (Verbose) Log($": formation {wave.Formation:x3}, party {next.Party} is entering ({arrived.Count} monsters{(next.Late.Count > 0 ? $", {next.Late.Count} to follow" : "")}{(keptHp.Count > 0 ? $", HP {string.Join(" ", keptHp.Values)}" : "")})");
        }

        // ---- the party runs past the monster (FA 06) ---------------------------------------------------------
        // The game has this staging for one fight of its own (SystemCall.KingBehemahInBattle): every member runs to the
        // mirrored place, then the members go back to their places and the whole field is mirrored instead, and the rest
        // of the fight is a back attack.

        static IEnumerable<AnimStateController> PartyAnimations(BattlePlugManager bm)
        {
            foreach (var player in bm.GetPlayerUnits())
            {
                var animation = player?.GetAnimStateController();
                if (animation?.GetAnimator() != null) yield return animation;
            }
        }

        static Transform Field(BattlePlugManager bm) => bm.battleSceneTransform;

        static bool PartyOnTheLeft(BattlePlugManager bm) => Field(bm) == null || Field(bm).localScale.x < 0f;

        static bool PartyStands(BattlePlugManager bm) => PartyAnimations(bm).All(a =>
            a.currentActAnimState != AnimStateController.ActAnimState.Attack && a.currentActAnimState != AnimStateController.ActAnimState.LeftAttack);

        static void MoveParty(BattlePlugManager bm, BattleAnimatorBase.SpriteEntityState state)
        {
            foreach (var animation in PartyAnimations(bm)) animation.GetAnimator().ChangeState(state);
        }

        static bool PartyCrossed(BattlePlugManager bm) => PartyAnimations(bm).All(a =>
        {
            var animator = a.GetAnimator();
            return animator.GetState() != BattleAnimatorBase.SpriteEntityState.BehemothPlayerMove || animator.time >= animator.maxTime;
        });

        static void TurnField(BattlePlugManager bm)
        {
            MoveParty(bm, BattleAnimatorBase.SpriteEntityState.BehemothBattlePositionReset);
            var field = Field(bm);
            var scale = field.localScale;
            field.localScale = new Vector3(-1f, scale.y, scale.z);
            if (bm.BattlePopPlug != null) bm.BattlePopPlug.fixedPreeMptiveState = BattlePopPlug.PreeMptiveState.BackAttack;
            foreach (var unit in bm.GetUnits()) Body(unit)?.SetBackAttack();   // (turns a picture round each time it's called)
            if (Verbose) Log(": the party has run past the monster: a back attack from here");
        }

        static EntityMeshRenderer Body(BattleUnitData unit) => unit?.BattleUnitDataInfo?.BattleSpriteEntity?.CharacterSR;
    }
}
