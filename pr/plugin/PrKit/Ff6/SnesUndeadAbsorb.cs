using System;
using HarmonyLib;
using Last.Systems;

namespace PrKit.Ff6
{
    // A heal on a target that is undead and absorbs the heal's element heals. The SNES flips heal and damage once for
    // the undead (C2/0BAF) and once more for the absorbed element (C2/0BDF); the PR's recovery calculator flips for the
    // undead alone (DamageLog.CheckUndead). BNW's White-D is undead and absorbs Holy: its own Holy Wind heals it on
    // the SNES (seen in the emulator, 2026-12-24: 20000 HP to 29999) and hurt it in the port.
    public static class SnesUndeadAbsorb
    {
        const int Absorb = 4;   // ResistanceAttributeType
        public static int Applied;
        public static string Last = "";
        static Func<bool> enabled;
        static Action<string> log;

        public static bool Apply(Harmony h, Func<bool> on, Action<string> info = null)
        {
            enabled = on;
            log = info;
            return BattleCalcs.RegisterOverride(h, "undead absorbs the heal", Reflip);
        }

        static CalcOverride? Reflip(BattleCalc calc)
        {
            if (enabled?.Invoke() != true || calc.Kind != CalcSite.RecoveryKind) return null;
            if (calc.NativeHitType != HitType.Hit && calc.NativeHitType != HitType.Critical) return null;   // not flipped
            try
            {
                var target = calc.Provider?.target;
                int element = calc.Provider?.ability?.AttributeId ?? 0;
                if (target == null || element <= 0 || !target.IsUndead()) return null;
                var resistance = target.ConfirmedResistanceAttributeList();
                if (resistance == null || !resistance.TryGetValue(element, out int type) || type != Absorb) return null;
                int value = Math.Abs(calc.Value);
                Last = $"ability {calc.Provider.ability.Id}: the target is undead and absorbs element {element}: heals {value} (the PR: damage)";
                if (Applied++ < 3) log?.Invoke(Last);
                return new CalcOverride(value, HitType.Recovery);
            }
            catch (Exception e) { Hooks.WarnOnce("SnesUndeadAbsorb", e); return null; }
        }
    }
}
