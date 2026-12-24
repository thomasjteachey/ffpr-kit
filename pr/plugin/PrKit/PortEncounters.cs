#if PRKIT_PORTS
using System.Text.Json;
using HarmonyLib;

namespace PrKit
{
    // A port whose every step on dangerous ground starts a battle (its combat.json: "encounters": "every_step";
    // CombatRules). The rest stays the game's: safe ground, equipment and the player's own encounter switch.
    public static class PortEncounters
    {
        public const string Setting = "encounters";
        const string EveryStep = "every_step";

        static readonly PortRule rule = new PortRule("encounters", Setting);

        public static string State => rule.State;

        public static void Start(Harmony harmony) => rule.Start(() =>
            RandomEncounterFrequency.Apply(harmony, null, () => CombatRules.PortValue(Setting) == EveryStep) ? null : "the step isn't hooked");
    }
}
#endif
