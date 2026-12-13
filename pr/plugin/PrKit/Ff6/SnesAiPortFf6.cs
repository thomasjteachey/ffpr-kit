#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using HarmonyLib;
using System.Text.Json;
using PrKit.Ai;

namespace PrKit.Ff6
{
    // FF VI's SNES monster AI for an installed one-button port (docs/one-button-porting.md). The port's snes_ai.json
    // holds {"game": "ff6", "snes_ai": the data from the porter's tools/port_ai.py snes_ai_data}, and it runs on
    // SnesAiHost: the same host a mod's own plugin starts with its own data. The kit's AI port (Ai/SnesAiPort) finds
    // the package and claims it once per process; this module turns it into a SnesAiMod. A mod plugin with rules
    // of its own registers them by name (SnesAiRules.Register), and the data's "rules" picks them; a port with
    // none runs vanilla's.
    public static class SnesAiPortFf6
    {
        sealed class Port : SnesAiMod
        {
            public SnesAiData D;
            public override SnesAiData Data => D;
            public override bool Active => D != null && CombatRules.Snes;   // PR rules: the PR's own AI
            public override string Tag => "snesai";
        }

        public static void Register() => SnesAiPort.RegisterHost("ff6", Start, SnesAiHost.Update);

        static string Start(Harmony h, JsonElement package, string folder)
        {
            if (!package.TryGetProperty("snes_ai", out var sai) || sai.ValueKind != JsonValueKind.Object) return null;
            var data = SnesAiData.Parse(sai);
            SnesAiHost.Patch(h, new Port { D = data });
            return $"{data.Plugin.Count} monsters on their SNES scripts ({data.Rules.Name} rules), " +
                   $"{data.BossDeath.Count} bosses die by script";
        }
    }
}
#endif
