#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;
using Last.Battle;
using Last.Systems;
using PrKit.Engine;

namespace PrKit.Ff6
{
    // FF6's PR calculation points for a port's own battle-engine routines (PrKit/Engine; the FF6 dialect,
    // data/snes_engine_dialect_ff6.json, says where each named value sits in the SNES's battle RAM).
    //  - steal: the PR's GetStealStatus (SnesSteal). The mod's steal routine decides nothing / fail / common / rare;
    //    the PR then gives the item from its own steal slots. The slots the routine leaves (a theft empties them) are
    //    kept per monster for the rest of the battle (SnesEnginePort.Memory). Not mirrored yet: a steal-rate relic.
    public static class SnesEngineFf6
    {
        public static void Register()
        {
            SnesEnginePort.Bind("steal", (h, engine, routine) =>
                SnesSteal.Apply(h, attempt => Steal(engine, routine, attempt)));
        }

        const int Rare = 0xA1, Common = 0xC0, None = 0xFF;    // opaque item ids: the routine only compares them with FF

        static StealOutcome? Steal(SnesEngine engine, string routine, StealAttempt attempt)
        {
            if (!CombatRules.Snes) return null;                                                    // PR rules: the PR's
            var c = attempt.Calculator;
            if (c?.attack == null || c.target == null || c.userCharaData == null) return null;   // a monster's steal: the PR's
            if (!attempt.HasItemTarget) return null;                                               // nothing to steal: the PR's
            string key = "steal@" + c.target.Pointer.ToInt64();
            int rare = attempt.Rare != 0 ? Rare : None, common = attempt.Common != 0 ? Common : None;
            if (SnesEnginePort.Memory.TryGetValue(key, out int left)) { rare = left >> 8; common = left & 0xFF; }
            var values = new Dictionary<string, int>
            {
                ["attacker"] = 0, ["target"] = 8, ["attacker.bit"] = 1,
                ["attacker.level"] = c.attack.ConfirmedLevel(),
                ["target.level"] = c.target.ConfirmedLevel(),
                ["attacker.relics2"] = 0,
                ["target.rare"] = rare,
                ["target.common"] = common,
            };
            var run = engine.Run(routine, values);
            if (run.Ok && run.Outputs.TryGetValue("rare_after", out int ra) && run.Outputs.TryGetValue("common_after", out int ca))
                SnesEnginePort.Memory[key] = ra << 8 | ca;
            StealOutcome? outcome = null;
            string said;
            if (!run.Ok) said = "the PR's own (the routine stopped)";
            else
            {
                int message = run.Outputs.TryGetValue("message", out int m) ? m : 0;
                int item = run.Outputs.TryGetValue("item", out int i) ? i : 0;
                if (message == 1) { outcome = new StealOutcome(HitType.Non, 0); said = "nothing to steal"; }
                else if (message == 3 && (item == Rare || item == Common))
                {
                    outcome = new StealOutcome(HitType.Hit, item == Rare ? 2 : 1);
                    said = item == Rare ? "stole the rare item" : "stole the common item";
                }
                else if (message == 2) { outcome = new StealOutcome(HitType.Non, 0); said = "couldn't steal"; }
                else said = $"the PR's own (message {message})";
            }
            SnesEnginePort.Note(routine, run, said);
            return outcome;
        }
    }
}
#endif
