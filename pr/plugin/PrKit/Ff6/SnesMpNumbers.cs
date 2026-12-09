using System;
using System.Collections.Generic;
using HarmonyLib;
using Last.Battle;

namespace PrKit.Ff6
{
    // MP damage and MP healing in colours of their own (SNES hacks: SilentEnigma's "Decoupled Color-Coded MP Digits",
    // C2/63A8, in a mod's `magicnumbers`; a mod's MP digits). The PR shows MP like HP: BattleBasicFunction.
    // CreateDamageView(unit, value, hitType, isRecovery) passes hit type 5 (MPHit) as damage and 6 (MPRecovery) as
    // healing to BattleUtility.CreateDamageView(unit, value, isRecovery, isMiss), whose ViewDamageEntity has no MP
    // style. The hit type is caught on the first, the popup the second makes is remembered, and Update() tints its
    // digits' materials (_Color: the font shader ignores the Images' colour) every frame for Seconds after it shows.
    // Off unless a mod calls Apply; one mod's colours at a time (each plugin compiles its own kit copy). Every FF6 mod
    // calls it (the user, 2026-11-28): some mods with these defaults, a mod with its pink / blue.
    //
    //   SnesMpNumbers.Apply(harmony, new SnesMpNumbersMod { Name = "a mod", MpDamage = pink, MpHeal = blue,
    //                                                       Enabled = () => MyModOn });
    //   SnesMpNumbers.Update();   // every frame (the plugin's runner)
    public sealed class SnesMpNumbersMod
    {
        public string Name = "kit";
        public UnityEngine.Color MpDamage = new UnityEngine.Color(0.78f, 0.6f, 1f);
        public UnityEngine.Color MpHeal = new UnityEngine.Color(0.5f, 0.85f, 1f);
        public float Seconds = 2.5f;
        public Func<bool> Enabled = () => true;
    }

    public static class SnesMpNumbers
    {
        static SnesMpNumbersMod mod;
        static int hitType = -1;
        public static int Tinted { get; private set; }
        // a popup being tinted: made at Made; Shown once its object is first active (a Blitz's numbers are made before
        // its animation and appear seconds later); tinted until Shown + Seconds, and never past Made + 30 s
        sealed class Tint { public ViewDamageEntity View; public UnityEngine.Color Color; public float Made, Shown = -1; }
        static readonly List<Tint> views = new List<Tint>();

        // the hooks once (a second call only changes the colours); returns how many of the 2 hooks are in
        public static int Apply(Harmony h, SnesMpNumbersMod m)
        {
            bool first = mod == null;
            mod = m ?? new SnesMpNumbersMod();
            if (!first) return 2;
            int n = 0;
            if (Hooks.Patch(h, typeof(Last.Battle.Function.BattleBasicFunction), "CreateDamageView", typeof(SnesMpNumbers),
                            prefix: nameof(Damage_Prefix), postfix: nameof(Basic_Postfix))) n++;
            var view = AccessTools.Method(typeof(BattleUtility), "CreateDamageView",
                new[] { typeof(BattleUnitData), typeof(int), typeof(bool), typeof(bool) });
            if (view != null && Hooks.Patch(h, view, typeof(SnesMpNumbers), postfix: nameof(View_Postfix))) n++;
            Kit.Info($"[mp numbers] {mod.Name}: {n} of 2 hooks");
            Harness.Register("mpnumbers", Probe, "mpnumbers [make]: in a battle, make: an MP damage (123) and an MP healing (45) " +
                             "popup on the first living monster; then (a moment later) the tint state and how many of each popup's images have the colour");
            return n;
        }

        static ViewDamageEntity probeDamage, probeHeal;

        // harness: the popups made the way BattleBasicFunction makes MP ones (its hit type, then BattleUtility's view)
        static string Probe(string[] a) => a.Length > 0 && a[0] == "make" ? Make() : Report();

        // A mod's own headless test (mp_numbers): Make in a battle, Report a moment later
        public static string Make()
        {
            {
                var bm = BattlePlugManager.Instance();
                if (bm == null || !bm.IsBattle()) return "error: not in a battle";
                BattleUnitData target = null;
                foreach (var e in bm.GetEnemyUnits()) if (e != null && e.BattleUnitDataInfo?.Parameter?.CurrentHP > 0) { target = e; break; }
                if (target == null) return "error: no living monster";
                hitType = 5;
                try { probeDamage = BattleUtility.CreateDamageView(target, 123, false, false); } finally { hitType = -1; }
                hitType = 6;
                try { probeHeal = BattleUtility.CreateDamageView(target, 45, true, false); } finally { hitType = -1; }
                return $"mpnumbers: made (damage {(probeDamage != null)}, healing {(probeHeal != null)}); {State()}";
            }
        }

        public static string Report()
        {
            if (mod == null) return State();
            return $"{State()}; MP damage popup: {Coloured(probeDamage, mod.MpDamage)}; MP healing popup: {Coloured(probeHeal, mod.MpHeal)}" +
                   (LastRead.Length > 0 ? $"; last read as MP: {LastRead}" : "") + (LastShown.Length > 0 ? $"; {LastShown}" : "");
        }

        // what's drawn: the digits are Images whose material (one clone per popup, shader Last/LastDamageFontShader)
        // holds the colour in _Color (damage white, healing pure green); the shader ignores the Image's own colour
        static string Coloured(ViewDamageEntity v, UnityEngine.Color want)
        {
            if (v == null || v.WasCollected) return "none";
            int all = 0, tinted = 0;
            string seen = "";
            foreach (var g in v.GetComponentsInChildren<UnityEngine.UI.Graphic>(true))
            {
                var m = g?.materialForRendering;
                if (m == null || !m.HasProperty(ColorId)) continue;
                all++;
                var c = m.GetColor(ColorId);
                seen = $"({c.r:0.00},{c.g:0.00},{c.b:0.00})";
                if (Math.Abs(c.r - want.r) < 0.01f && Math.Abs(c.g - want.g) < 0.01f && Math.Abs(c.b - want.b) < 0.01f) tinted++;
            }
            return $"{tinted} of {all} digit materials coloured {seen}";
        }

        static readonly int ColorId = UnityEngine.Shader.PropertyToID("_Color");

        static bool On => mod != null && mod.Enabled();

        // HitType 5 = MPHit (MP damage), 6 = MPRecovery (MP healing)
        public static void Basic_Prefix(Last.Systems.HitType hitType) => SnesMpNumbers.hitType = (int)hitType;
        public static void Basic_Postfix() => hitType = -1;

        // Two more MP popups the game draws without an MP hit type (the user 2026-11-28: a mod's Chakra healed MP in green):
        //  * a recovery function's result is HitType 4 (Recovery) whatever it restores; function type 1 (BattleFunction1)
        //    restores HP with value 2 2 and MP with value 2 3 (function_group.csv: Tincture / Ether / X-Ether, Elixir's
        //    second function, a mod's Chakra (1,1,3,0)). Its CreateViewEntity passes the result's hit type and isRecovery.
        //  * MP drain (Osmose) is HitType 9 (MpAbs): the target's popup is MP damage, the drainer's (isRecovery) MP healing.
        public static void Damage_Prefix(Last.Battle.Function.BattleBasicFunction __instance, Last.Systems.HitType hitType, bool isRecovery)
        {
            int t = (int)hitType;
            try
            {
                if (t == 4 && __instance != null && __instance.TryCast<Last.Battle.Function.BattleFunction1>() != null && __instance.Value2 == 3) t = 6;
                else if (t == 9) t = isRecovery ? 6 : 5;
                if (t != (int)hitType) LastRead = $"hit type {(int)hitType} from {__instance?.GetIl2CppType()?.Name} (values {__instance?.Value1} {__instance?.Value2} {__instance?.Value3}) as MP {(t == 5 ? "damage" : "healing")}";
            }
            catch (Exception e) { Hooks.WarnOnce("SnesMpNumbers.Damage", e); }
            SnesMpNumbers.hitType = t;
        }

        public static string LastRead { get; private set; } = "";
        public static string LastShown { get; private set; } = "";

        public static void View_Postfix(ViewDamageEntity __result)
        {
            try
            {
                if (__result == null || (hitType != 5 && hitType != 6) || !On) return;
                views.Add(new Tint { View = __result, Color = hitType == 5 ? mod.MpDamage : mod.MpHeal, Made = UnityEngine.Time.realtimeSinceStartup });
                Tinted++;
                Hooks.NoteOnce("mp-numbers-" + mod.Name, () => $"[mp numbers] {mod.Name}: MP {(hitType == 5 ? "damage" : "healing")} tinted");
            }
            catch (Exception e) { Hooks.WarnOnce("SnesMpNumbers.View", e); }
        }

        // every frame: the remembered popups' images take their colour
        public static void Update()
        {
            if (views.Count == 0) return;
            float now = UnityEngine.Time.realtimeSinceStartup;
            for (int i = views.Count - 1; i >= 0; i--)
            {
                var tint = views[i];
                var v = tint.View;
                var col = tint.Color;
                try
                {
                    if (v == null || v.WasCollected || now > tint.Made + 30f || (tint.Shown >= 0 && now > tint.Shown + mod.Seconds)) { views.RemoveAt(i); continue; }
                    if (tint.Shown < 0 && v.gameObject.activeInHierarchy)
                    {
                        tint.Shown = now;
                        LastShown = $"last MP popup shown {now - tint.Made:0.00} s after it was made";
                    }
                    foreach (var g in v.GetComponentsInChildren<UnityEngine.UI.Graphic>(true))
                    {
                        var m = g?.materialForRendering;
                        if (m == null || !m.HasProperty(ColorId)) continue;
                        var c = m.GetColor(ColorId);
                        if (c.r != col.r || c.g != col.g || c.b != col.b) m.SetColor(ColorId, new UnityEngine.Color(col.r, col.g, col.b, c.a));
                    }
                }
                catch (Exception e) { views.RemoveAt(i); Hooks.WarnOnce("SnesMpNumbers.Tint", e); }
            }
        }

        public static string State() => mod == null ? "[mp numbers] off" : $"[mp numbers] {mod.Name}: {(On ? "on" : "off")}, {Tinted} popups tinted";
    }
}
