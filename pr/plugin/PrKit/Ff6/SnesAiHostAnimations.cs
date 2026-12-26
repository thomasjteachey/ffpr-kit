using Last.Battle;
using UnityEngine;

namespace PrKit.Ff6
{
    public static partial class SnesAiHost
    {
        const float FormFadeSeconds = 32 * 6f / (float)SnesFps;   // D0/0356: 32 steps, six frames per step

        // Seconds of battle time for the form changes and entry animations: they hold while the battle is paused
        // (the game's pause, or another mod holding battle time), as on the SNES, where they run in the battle's
        // frame loop. Advanced once a frame, on the first ask.
        static float animationClock;
        static int animationFrame = -1;

        static float AnimationTime()
        {
            if (Time.frameCount != animationFrame)
            {
                animationFrame = Time.frameCount;
                animationClock += SnesBattleClock.PausableDt();
            }
            return animationClock;
        }

        internal sealed class FormChange
        {
            public BattleSpriteEntity Outgoing;
            public int IncomingId, OutgoingId;
            public float Start;
            public bool FadingOut;
        }

        // The SNES F5 morph first fades the incoming form over the outgoing one, then fades out the
        // outgoing form. The battle's own entry and exit rules still determine which form can act.
        static int MorphOutgoing(Fight f, SnesAiAction enter, SnesAiAction exit)
        {
            if (enter.B1 != SnesAi.MorphAnimation || exit.B1 != SnesAi.MorphAnimation ||
                !SnesAi.IsMorphPair(enter.B2, enter.B3, exit.B2, exit.B3)) return 0;
            int incomingSlot = SingleSlot(enter.B3);
            int outgoingSlot = SingleSlot(exit.B3);
            if (!f.Hidden.Contains(incomingSlot) || f.Hidden.Contains(outgoingSlot)) return 0;
            var outgoing = UnitAt(f, outgoingSlot);
            return outgoing != null && !IsDead(f, outgoing) ? outgoing.UniqueId : 0;
        }

        static int SingleSlot(int mask) => mask switch
        {
            1 => 0, 2 => 1, 4 => 2, 8 => 3, 16 => 4, 32 => 5, _ => -1,
        };

        static void BeginFormChange(Fight f, EventCommand ec, int incomingId, int outgoingId)
        {
            for (int i = f.Morphs.Count - 1; i >= 0; i--)
            {
                var previous = f.Morphs[i];
                if (previous.IncomingId == incomingId || previous.OutgoingId == incomingId ||
                    previous.IncomingId == outgoingId || previous.OutgoingId == outgoingId)
                    EndFormChange(f, i);
            }
            CancelEntryAnimation(f, incomingId);
            CancelEntryAnimation(f, outgoingId);
            f.Morphs.Add(new FormChange
            {
                IncomingId = incomingId,
                OutgoingId = outgoingId,
                Outgoing = ec.GetEnemyEntity(outgoingId),
                Start = AnimationTime(),
            });
            SetVisible(incomingId, true, FormFadeSeconds);
            if (Verbose) Log($" morph: {outgoingId} to {incomingId}, visible overlap {FormFadeSeconds:0.0} s");
        }

        static void UpdateFormChanges(Fight f)
        {
            for (int i = f.Morphs.Count - 1; i >= 0; i--)
            {
                var morph = f.Morphs[i];
                float elapsed = AnimationTime() - morph.Start;
                if (elapsed >= 2 * FormFadeSeconds || morph.Outgoing == null)
                    EndFormChange(f, i);
                else if (!morph.FadingOut && elapsed >= FormFadeSeconds)
                {
                    morph.FadingOut = true;
                    morph.Outgoing.Hide(2 * FormFadeSeconds - elapsed);
                    if (Verbose) Log($" morph: {morph.OutgoingId} fading out");
                }
            }
        }

        static void EndFormChange(Fight f, int index)
        {
            var morph = f.Morphs[index];
            SetVisible(morph.OutgoingId, false);
            if (Verbose) Log($" morph: {morph.IncomingId} alone");
            f.Morphs.RemoveAt(index);
        }

        enum EntryMotion { Still, Smoke, Ceiling, Side, Water, Float, Sand, Down, Up, Ripple }

        // Script selectors and movement phases from FF6's monster entry/exit animation scripts.
        // The puff, splash and sand effects use their FF6 Pixel Remaster battle-effect assets.
        static (EntryMotion motion, int frames, bool fade, int effect) EntryEffect(int code, bool show) => code switch
        {
            0x01 => (EntryMotion.Smoke, 45, true, 1066),           // Echo Screen smoke
            0x02 => (EntryMotion.Ceiling, 20, false, 0),
            0x03 or 0x07 => (EntryMotion.Side, show ? 16 : 32, false, 0),
            0x04 => (EntryMotion.Water, 40, true, 1037),           // water splash
            0x05 => (EntryMotion.Float, show ? 80 : 20, false, 0),
            0x06 => (EntryMotion.Sand, 36, true, show ? 1157 : 2917),
            0x08 => (EntryMotion.Down, show ? 128 : 137, true, 0),
            0x09 => (EntryMotion.Up, show ? 129 : 104, true, 0),
            0x0A => (EntryMotion.Ripple, 32, true, 0),
            0x0B => (EntryMotion.Side, show ? 129 : 128, true, 0),
            SnesAi.MorphAnimation => (EntryMotion.Still, 32 * 6, true, 0),  // unpaired reveal or hide
            _ => default,                                        // instant or handled by the native encounter
        };

        internal sealed class EntryAnimation
        {
            public int UniqueId;
            public Transform Picture;
            public Vector3 Displacement, Sway, Applied;
            public float Started, Duration;
            public int Oscillations;
            public bool Showing, EscapeAfter;
        }

        static void AnimateEntry(Fight f, EventCommand ec, BattleEnemyData unit, int code, bool show)
        {
            if (!BeginEntryAnimation(f, ec, unit, code, show))
            {
                CancelEntryAnimation(f, unit.UniqueId);
                SetVisible(unit.UniqueId, show);
            }
        }

        static bool BeginEntryAnimation(Fight f, EventCommand ec, BattleEnemyData unit, int code, bool show, bool escapeAfter = false)
        {
            var (motion, frames, fade, effect) = EntryEffect(code, show);
            if (frames == 0) return false;
            int uid = unit.UniqueId;
            var ent = ec.GetEnemyEntity(uid);
            var body = ent?.CharacterSR;
            var renderer = body?.GetComponent<Renderer>();
            if (renderer == null) return false;

            CancelEntryAnimation(f, uid);
            var bounds = renderer.bounds;
            var camera = Camera.main;
            float pixel = camera != null && camera.orthographic ? 2f * camera.orthographicSize / 224f : 1f;
            float h = bounds.size.y, w = bounds.size.x;
            float away = unit.CurrentDirection == BattleUnitData.SideAttackDirection.Left ? 1f : -1f;
            float side = away * Mathf.Max(256f * pixel, 3f * w);
            float above = Mathf.Max(160f * pixel, 2f * h);
            Vector3 shift = motion switch
            {
                EntryMotion.Ceiling or EntryMotion.Float => Vector3.up * above,
                EntryMotion.Side => Vector3.right * side,
                EntryMotion.Water => Vector3.down * Mathf.Max(32f * pixel, h / 3f),
                EntryMotion.Sand => Vector3.down * Mathf.Max(16f * pixel, h / 6f),
                EntryMotion.Down => Vector3.up * (show ? h : -h),
                EntryMotion.Up => Vector3.up * (show ? -h : h),
                _ => Vector3.zero,
            };
            float sway = motion == EntryMotion.Float ? w / 4f : motion == EntryMotion.Ripple ? w / 10f : 0f;
            var picture = body.transform;
            var movement = new EntryAnimation
            {
                UniqueId = uid,
                Picture = picture,
                Displacement = ToPictureSpace(picture, shift),
                Sway = ToPictureSpace(picture, Vector3.right * sway),
                Oscillations = motion == EntryMotion.Ripple ? 3 : 2,
                Started = AnimationTime(),
                Duration = frames / (float)SnesFps,
                Showing = show,
                EscapeAfter = escapeAfter,
            };
            f.EntryAnimations.Add(movement);

            if (show) SetVisible(uid, true, fade ? movement.Duration : 0f);
            else if (fade) ent.Hide(movement.Duration);
            MoveEntryPicture(movement, 0f);
            if (effect != 0)
            {
                try { ec.PlayEffectToEnemy(new Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStructArray<int>(new[] { uid }), effect); }
                catch (System.Exception ex) { Hooks.WarnOnce("enemy-ai-entry-effect", ex); }
            }
            if (Verbose) Log($" entry animation: {uid} {(show ? "appears" : "retreats")} {motion.ToString().ToLowerInvariant()} (F5 {code:x2}, {movement.Duration:0.00} s)");
            return true;
        }

        // FA: the monster's own movement or flash, or a sound. Returns the PR ability to queue for it (the same in the PR,
        // so the turn's lines and attacks wait for it), or 0 when nothing is to queue: a monster that can't act (falling, out
        // of reach) shows the ability's effect at once.
        static int Animate(Fight f, BattleEnemyData unit, int slot, SnesAiAction a)
        {
            if (a.B1 == SnesAi.AnimationSound)
            {
                if (D.Cues.TryGetValue(a.B3, out int se) && se > 0) BattleUtility.PlaySe(se, 0f);
                else if (Seen.Add($"cue:{a.B3:x2}")) Log($": sound {a.B3:x2} (FA 09) has no PR sound");
                return 0;
            }
            int ability = SnesAi.AnimationAbility(a.B1);
            var row = ability > 0 ? Master.Get<Last.Data.Master.Ability>(ability) : null;
            if (row == null || unit == null || f.Hidden.Contains(slot)) return 0;
            if (!IsDead(unit) && !f.AtZero.ContainsKey(unit.UniqueId) && !HasCondition(unit, NotTargetingCondition)) return ability;
            try
            {
                BattlePlugManager.Instance()?.EventCommand?.PlayEffectToEnemy(
                    new Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppStructArray<int>(new[] { unit.UniqueId }), row.BattleEffectAssetId);
                if (Verbose) Log($": unique {unit.UniqueId} shows FA {a.B1:x2} (effect {row.BattleEffectAssetId})");
            }
            catch (System.Exception ex) { Hooks.WarnOnce("enemy-ai-animation", ex); }
            return 0;
        }

        static Vector3 ToPictureSpace(Transform picture, Vector3 shift) =>
            picture.parent == null ? shift : picture.parent.InverseTransformVector(shift);

        static void MoveEntryPicture(EntryAnimation movement, float progress)
        {
            float phase = movement.Showing ? 1f - progress : progress;
            var next = movement.Displacement * phase;
            if (movement.Sway != Vector3.zero)
                next += movement.Sway * (Mathf.Sin(progress * movement.Oscillations * 2f * Mathf.PI) * phase);
            movement.Picture.localPosition += next - movement.Applied;
            movement.Applied = next;
        }

        static void CancelEntryAnimation(Fight f, int uid)
        {
            for (int i = f.EntryAnimations.Count - 1; i >= 0; i--)
            {
                var movement = f.EntryAnimations[i];
                if (movement.UniqueId == uid) RemoveEntryAnimation(f, i);
            }
        }

        static void RemoveEntryAnimation(Fight f, int index)
        {
            var movement = f.EntryAnimations[index];
            if (movement.Picture != null) movement.Picture.localPosition -= movement.Applied;
            f.EntryAnimations.RemoveAt(index);
        }

        static void UpdateEntryAnimations(Fight f)
        {
            for (int i = f.EntryAnimations.Count - 1; i >= 0; i--)
            {
                var movement = f.EntryAnimations[i];
                if (movement.Picture != null && AnimationTime() < movement.Started + movement.Duration)
                {
                    MoveEntryPicture(movement, (AnimationTime() - movement.Started) / movement.Duration);
                    continue;
                }
                if (movement.Picture != null && !movement.Showing)
                {
                    SetVisible(movement.UniqueId, false);
                    if (movement.EscapeAfter)
                        BattlePlugManager.Instance()?.EventCommand?.AddConditionEnemy(movement.UniqueId, GoneCondition);
                }
                RemoveEntryAnimation(f, i);
            }
        }
    }
}
