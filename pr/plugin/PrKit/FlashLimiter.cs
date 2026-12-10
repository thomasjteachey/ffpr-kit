using System;
using HarmonyLib;
using UnityEngine;

namespace PrKit
{
    // Flash limiter (photosensitivity): keeps the light out of the Pixel Remaster's screen flashes and leaves
    // their timing alone. Mods choose the level; the rules for what a flash is live here (decompiled 2026-12-09,
    // tools/decomp, pattern under pr/tools/ghidra):
    //  * battle effects: an ability's effect prefab runs EffectReactions. Those aimed at the battle background
    //    (EffectProperty.targetType Background) colour its material, the PR's form of the SNES's background
    //    palette flashes: EffectReactionAddColor (_TintColor = TintColor gradient at time, weighted by the
    //    reaction's curve: white/coloured flashes), EffectReactionNegativePositive (_NegaposiWeight: the
    //    inverted-colour flash) and EffectReactionMultiplicationColor (darkening). Skipping their UpdateReaction
    //    keeps the weight 0 while the reaction runs its time; StartReaction/EndReaction still save and restore.
    //    Reactions on the monsters and characters (a boss's death flash on the boss, a hit's white body) stay,
    //    like a SNES randomizer's reduced-flash options, which turn background flashes off and boss death's into a monster flash.
    //  * the critical-hit flash: ActFunctionBase.Flash (async void, nothing waits on it) fades the whole screen
    //    to BattleExtraDesc.critical_effect_info's colour and back.
    //  * event scripts: External.Fader.Flash (iValues RGBA 0-255, rValues[0] seconds) flashes the screen.
    //  * screen fills in the effect prefabs (found 2026-12-09 with a mod's flashes_scan test + pr/tools/flash_scan.py:
    //    the Pixel Remaster's white-outs, Ultima's "Screen", Force Field's "screen_white", 92% white pictures):
    //    a particle layer textured with a plain fill (EF_Square*) whose particles, once it has some, are at least
    //    as big as the effect camera's view (FillSize: the effect cameras are orthographic, 256 units high; fills
    //    fade in, so the frame it is judged on is a faint one). The same for a screen glow: one to four billboard
    //    particles of a light texture (EF_Sphere*, EF_Ring*, EF_Flash*) grown past the view's width (GlowSize;
    //    Ultima's "glow" and "domeGlow"), looked at every frame until they do; meshes (Ultima's dome), debris and
    //    pictures (Quake's crack, Confuse's stars) stay. Hidden by turning the renderer
    //    off (EffectController.Update postfix): the particles still run, so the effect keeps its timing. Layers
    //    textured EF_Flash* (bursts of light) count for Most.
    // Levels: Worst = the bright ones (an additive background flash whose brightest moment passes
    // WorstBrightness, an inverted-colour flash, a bright screen fill or glow, a bright white event flash);
    // Most = every background colour flash, every screen fill, glow and light burst, the critical-hit flash and
    // every event flash.
    public static class FlashLimiter
    {
        public enum Level { Off = 0, Worst = 1, Most = 2 }

        // what the mod sets: its current level (a seed mod: its reduced-flash flags; another mod: its setting)
        public static Func<Level> Current = () => Level.Off;
        public static float WorstBrightness = 0.45f;   // max(r,g,b) * alpha of the gradient's brightest sample
        public static string Tag = "[kit]";

        // what happened (tests, logs)
        public static int Seen, Removed, CriticalSeen, CriticalRemoved, EventSeen, EventRemoved, LayerSeen, LayerRemoved, Hooked;
        public const int HookCount = 6;
        public static string Last = "none yet";
        public static Action<string> OnFlash;   // a background flash reaction's first frame (tests take a picture)

        static bool applied;
        static string detail = "";
        // a reaction's decision and the frame it last updated (it updates every frame while it runs; an address
        // seen again after a gap is a new reaction: no hook on EffectReaction.End, whose native code throws at a
        // battle's end and must not pass through a managed trampoline)
        static readonly System.Collections.Generic.Dictionary<IntPtr, (bool Remove, int Frame)> decided = new System.Collections.Generic.Dictionary<IntPtr, (bool, int)>();

        public static void Apply(Harmony h, string logTag = "[kit]")
        {
            if (applied) return;
            applied = true;
            Tag = logTag;
            int n = 0;
            if (Hooks.Patch(h, typeof(global::Last.Battle.Effect.EffectReactionAddColor), "UpdateReaction", typeof(FlashLimiter), prefix: nameof(AddColor_Prefix))) n++;
            if (Hooks.Patch(h, typeof(global::Last.Battle.Effect.EffectReactionNegativePositive), "UpdateReaction", typeof(FlashLimiter), prefix: nameof(NegaPosi_Prefix))) n++;
            if (Hooks.Patch(h, typeof(global::Last.Battle.Effect.EffectReactionMultiplicationColor), "UpdateReaction", typeof(FlashLimiter), prefix: nameof(Multiply_Prefix))) n++;
            if (Hooks.Patch(h, typeof(global::Last.Battle.ActFunctionBase), "Flash", typeof(FlashLimiter), prefix: nameof(Critical_Prefix))) n++;
            if (Hooks.Patch(h, typeof(global::Last.Interpreter.Instructions.External.Fader), "Flash", typeof(FlashLimiter),
                            prefix: nameof(Event_Prefix), postfix: nameof(Event_Postfix))) n++;
            if (Hooks.Patch(h, typeof(global::Last.Battle.Effect.EffectController), "Update", typeof(FlashLimiter), postfix: nameof(Effect_Postfix))) n++;
            Hooked = n;
            Kit.Info($"{Tag} flash limiter: {n} of {HookCount} hooks");
        }

        static Level Now()
        {
            try { return Current(); } catch (Exception e) { Hooks.WarnOnce("flash.level", e); return Level.Off; }
        }

        static bool OnBackground(global::Last.Battle.Effect.EffectReaction r)
            => r.GetEffectProperty().targetType == global::Last.Battle.Effect.TargetType.Background;

        // the gradient's brightest sample: max(r,g,b) * alpha (the shader adds the premultiplied colour)
        public static float Peak(Gradient g)
        {
            if (g == null) return 0;
            float peak = 0;
            for (int i = 0; i <= 16; i++)
            {
                var c = g.Evaluate(i / 16f);
                peak = Math.Max(peak, Math.Max(c.r, Math.Max(c.g, c.b)) * c.a);
            }
            return peak;
        }

        // decided once per reaction (its first frame), forgotten at its End
        static bool Remove(global::Last.Battle.Effect.EffectReaction r, string kind, Func<bool> worst)
        {
            var level = Now();
            if (level == Level.Off && OnFlash == null) return false;
            if (!OnBackground(r)) return false;
            var key = r.Pointer;
            int frame = Time.frameCount;
            if (decided.TryGetValue(key, out var known) && frame - known.Frame <= 2)
            {
                decided[key] = (known.Remove, frame);
                return known.Remove;
            }
            if (decided.Count > 2000) decided.Clear();
            bool remove;
            detail = "";
            bool isWorst = worst();
            remove = level == Level.Most || (level == Level.Worst && isWorst);
            decided[key] = (remove, frame);
            Seen++;
            if (remove) Removed++;
            Last = $"{kind} on the background ({(isWorst ? "bright" : "mild")}{detail}): {(remove ? "removed" : "kept")} at {level}";
            Hooks.NoteOnce("flash." + kind + remove, () => $"{Tag} flash limiter: {Last}");
            try { OnFlash?.Invoke(Last); } catch (Exception e) { Hooks.WarnOnce("flash.onflash", e); }
            return remove;
        }

        public static bool AddColor_Prefix(global::Last.Battle.Effect.EffectReactionAddColor __instance)
        {
            try
            {
                return !Remove(__instance, "colour flash", () =>
                {
                    var p = Peak(__instance.GetEffectProperty().shaderProperty.TintColor);
                    detail = $", peak {p:0.00}";
                    return p >= WorstBrightness;
                });
            }
            catch (Exception e) { Hooks.WarnOnce("flash.addcolor", e); return true; }
        }

        public static bool NegaPosi_Prefix(global::Last.Battle.Effect.EffectReactionNegativePositive __instance)
        {
            try { return !Remove(__instance, "inverted-colour flash", () => true); }
            catch (Exception e) { Hooks.WarnOnce("flash.negaposi", e); return true; }
        }

        public static bool Multiply_Prefix(global::Last.Battle.Effect.EffectReactionMultiplicationColor __instance)
        {
            try { return !Remove(__instance, "darkening flash", () => false); }
            catch (Exception e) { Hooks.WarnOnce("flash.multiply", e); return true; }
        }

        public static bool Critical_Prefix()
        {
            CriticalSeen++;
            if (Now() != Level.Most) return true;
            CriticalRemoved++;
            Hooks.NoteOnce("flash.critical", () => $"{Tag} flash limiter: critical-hit screen flash removed");
            return false;
        }

        public static void Event_Prefix(global::Last.Interpreter.MainCore mc, out int __state)
        {
            __state = -1;
            try
            {
                var level = Now();
                var iv = mc?.op?.iValues;
                if (iv == null || iv.Length < 4 || iv[3] == 0) return;
                EventSeen++;
                bool bright = iv[0] >= 200 && iv[1] >= 200 && iv[2] >= 200 && iv[3] >= 150;
                bool remove = level == Level.Most || (level == Level.Worst && bright);
                string what = $"event screen flash RGBA {iv[0]} {iv[1]} {iv[2]} {iv[3]}: {(remove ? "light removed" : "kept")} at {level}";
                Hooks.NoteOnce("flash.event" + remove, () => $"{Tag} flash limiter: {what}");
                if (!remove) return;
                EventRemoved++;
                __state = iv[3];
                iv[3] = 0;
            }
            catch (Exception e) { Hooks.WarnOnce("flash.event", e); }
        }

        public static void Event_Postfix(global::Last.Interpreter.MainCore mc, int __state)
        {
            if (__state < 0) return;
            try { mc.op.iValues[3] = __state; } catch (Exception e) { Hooks.WarnOnce("flash.event-restore", e); }
        }

        // ---- screen fills and light bursts in the effect prefabs ----
        // class per renderer: 0 not a flash, 1 a dim screen fill, 2 a bright screen fill, 3 a light burst, -1 not yet known
        // (a plain-fill layer before its particles appear)
        static readonly System.Collections.Generic.Dictionary<IntPtr, int> layers = new System.Collections.Generic.Dictionary<IntPtr, int>();
        // hidden renderers and their own max particle size (restored when the level lets them show again)
        static readonly System.Collections.Generic.Dictionary<IntPtr, (ParticleSystemRenderer R, float Max)> hidden =
            new System.Collections.Generic.Dictionary<IntPtr, (ParticleSystemRenderer, float)>();
        public static float FillBrightness = 0.5f;   // max(r,g,b) * alpha of a fill's start colour that counts as bright
        public static float FillSize = 256f;         // drawn size (world units) from which a fill covers the screen
        public static float GlowSize = 512f;         // drawn size from which one big billboard glow covers it (the view is 512 wide)

        static int Classify(ParticleSystemRenderer r, out string what)
        {
            what = "";
            var ps = r.GetComponent<ParticleSystem>();
            if (ps == null) return 0;
            int count = ps.particleCount;
            if (count == 0) return -1;
            var m = r.sharedMaterial;
            if (m == null || !m.HasProperty("_MainTex")) return 0;
            string tex = m.GetTexture("_MainTex")?.name ?? "";
            var b = r.bounds.size;
            float size = Math.Max(b.x, b.y);
            bool fill = tex.StartsWith("EF_Square", StringComparison.Ordinal);
            bool light = tex.StartsWith("EF_Sphere", StringComparison.Ordinal) || tex.StartsWith("EF_Ring", StringComparison.Ordinal) ||
                         tex.StartsWith("EF_Flash", StringComparison.Ordinal);
            bool glow = light && r.renderMode == ParticleSystemRenderMode.Billboard && count <= 4 && size >= GlowSize;
            if (fill && size < FillSize) return 0;
            if (fill || glow)
            {
                var c = ps.main.startColor.color;
                float lum = Math.Max(c.r, Math.Max(c.g, c.b)) * c.a;
                bool odd = float.IsNaN(lum) || lum < 0 || lum > 1.01f;   // a gradient start colour: assume bright
                bool subtract = m.HasProperty("_Subtract") && m.GetFloat("_Subtract") > 0;
                bool bright = !subtract && (odd || lum >= FillBrightness);
                what = $"{(fill ? "screen fill" : "screen glow")} {r.name} ({tex}, size {size:0}, {(odd ? "gradient colour" : $"light {lum:0.00}")}{(subtract ? ", subtractive" : "")})";
                return bright ? 2 : 1;
            }
            if (tex.StartsWith("EF_Flash", StringComparison.Ordinal))
            {
                what = $"light burst {r.name} ({tex})";
                return 3;   // (looked at again: it may still grow into a screen glow)
            }
            return -1;   // may still grow into one
        }

        public static void Effect_Postfix(global::Last.Battle.Effect.EffectController __instance)
        {
            try
            {
                var level = Now();
                if (level == Level.Off && hidden.Count == 0 && OnFlash == null) return;
#if FF4_BUILD || FF5_BUILD || FF6_BUILD
                var root = __instance?.EffectObj;
#else
                var root = __instance?.gameObject;   // FF I-III: no EffectObj (their prefabs play under the controller)
#endif
                if (root == null) return;
                if (layers.Count > 4000) layers.Clear();
                if (hidden.Count > 200)
                    foreach (var k in new System.Collections.Generic.List<IntPtr>(hidden.Keys))
                        if (hidden[k].R == null) hidden.Remove(k);
                foreach (var r in root.GetComponentsInChildren<ParticleSystemRenderer>(true))
                {
                    if (r == null) continue;
                    var key = r.Pointer;
                    bool known = layers.TryGetValue(key, out int c);
                    if (!known || c < 0 || c == 3)
                    {
                        int was = known ? c : -1;
                        c = Classify(r, out string what);
                        if (was == 3 && c != 2) c = 3;
                        layers[key] = c;
                        if (c < 0) continue;
                        if (c > 0 && c != was)
                        {
                            bool rm = level == Level.Most || (level == Level.Worst && c == 2);
                            if (was <= 0) LayerSeen++;
                            if (rm && !(was == 3 && level == Level.Most)) LayerRemoved++;
                            Last = $"{what}: {(rm ? "hidden" : "kept")} at {level}";
                            Hooks.NoteOnce("flash.layer" + r.name + rm, () => $"{Tag} flash limiter: {Last}");
                            try { OnFlash?.Invoke(Last); } catch (Exception e) { Hooks.WarnOnce("flash.onflash", e); }
                        }
                    }
                    if (c == 0) continue;
                    bool remove = level == Level.Most || (level == Level.Worst && c == 2);
                    if (remove)
                    {
                        // off, and its particles no bigger than nothing (in case an animation turns the renderer back on)
                        if (!hidden.ContainsKey(key)) hidden[key] = (r, r.maxParticleSize);
                        if (r.enabled) r.enabled = false;
                        if (r.maxParticleSize != 0) r.maxParticleSize = 0;
                    }
                    else if (hidden.TryGetValue(key, out var was))
                    {
                        hidden.Remove(key);
                        r.enabled = true;
                        r.maxParticleSize = was.Max;
                    }
                }
            }
            catch (Exception e) { Hooks.WarnOnce("flash.effect", e); }
        }

        // hidden layers that are drawing anyway (enabled again, or still with particles of some size): tests
        public static string HiddenDrawing()
        {
            var on = new System.Collections.Generic.List<string>();
            foreach (var kv in hidden)
            {
                try
                {
                    var r = kv.Value.R;
                    if (r == null || !r.gameObject.activeInHierarchy) continue;
                    if (r.enabled || r.maxParticleSize != 0) on.Add($"{r.name} (enabled {r.enabled}, max size {r.maxParticleSize:0.00})");
                }
                catch (Exception) { }
            }
            return on.Count == 0 ? "none" : string.Join(", ", on);
        }

        public static string Report() =>
            $"flash limiter {Now()}: background flashes {Removed} of {Seen} removed, screen fills and bursts {LayerRemoved} of {LayerSeen} hidden, " +
            $"critical {CriticalRemoved} of {CriticalSeen}, event {EventRemoved} of {EventSeen}; hooks {Hooked} of {HookCount}; last: {Last}";
    }
}
