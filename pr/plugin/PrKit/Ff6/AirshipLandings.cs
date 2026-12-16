using System.Collections.Generic;
using HarmonyLib;
using Last.Map;

namespace PrKit.Ff6
{
    public static class AirshipLandings
    {
        public sealed record Site(int MapId, int TransportationId, int X, int Y, string Script);

        static readonly Dictionary<(int Map, int Transportation, int X, int Y), string> scripts = new();

        public static void Apply(Harmony harmony, IEnumerable<Site> sites)
        {
            bool patch = scripts.Count == 0;
            foreach (var site in sites)
                scripts[(site.MapId, site.TransportationId, site.X, site.Y)] = site.Script;
            if (patch && scripts.Count != 0)
            {
                Hooks.Patch(harmony, typeof(FieldController), nameof(FieldController.BoardingTransportationAction),
                            typeof(AirshipLandings), prefix: nameof(Land));
                if (Harness.Active) Kit.Info($"[landing] {scripts.Count} scripted landing sites");
            }
        }

        // A scripted landing can run over terrain where the ordinary disembark would be refused.
        public static bool Land(FieldController __instance, ref bool __result)
        {
            var player = __instance.player;
            var transport = __instance.transportation?.CurrentTransportation;
            if (!__instance.IsBirdView || player == null || transport == null) return true;

            var cell = __instance.ConvertWorldPositionToCellPosition(player.transform.position);
            if (!scripts.TryGetValue((MapScripts.MapId, transport.Id, (int)cell.x, (int)cell.y), out string script)
                || MapScripts.Busy) return true;

            string error = MapScripts.Start(script);
            if (Harness.Active) Kit.Info($"[landing] {error ?? $"started {script}"}");
            if (error != null) return true;

            __result = true;
            return false;
        }
    }
}
