#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System.Collections.Generic;
using HarmonyLib;
using Last.Entity.Field;
using Last.Interpreter;
using Last.Map;

namespace PrKit.Events
{
    // Who walks for the party on the field, inside a script too: the remaster keeps the place of one member (the player
    // picks them), and a script plays that member's puppet as the party. One who takes over in the middle of a script stands
    // where the one before them stood (the remaster places the figures of those who are there when a script starts).
    // SysCall "KIT:walks ID ..." (character status ids): the first of them who is with the party walks from then on.
    public static class PartyFigure
    {
        public const string Command = "KIT:walks";

        public static void Enable(Harmony h, System.Func<bool> active) => SysCalls.Register(h, Command, (args, _) =>
        {
            var places = PartyRecords.Places();
            foreach (var a in args)
            {
                if (!int.TryParse(a, out int who) || who == 0 || !places.Contains(who)) continue;
                if (Walks(places) == who) return 0;
                var before = Now();
                Integrator.Instance?.mapAccessor?.ChangePlayableCharacter(places.IndexOf(who));      // (FF V's own system call does this)
                Stand(before);
                Kit.Info($"[kit] {Command}: {who} walks");
                return 0;
            }
            return 0;
        }, active);

        // the member who walks: the remaster keeps their place (0: nobody stands there)
        public static int Walks(List<int> places) =>
            SaveMapManager.Instance?.SaveData is { } map && map.PlayableCharacterCorpsId is var at && at >= 0 && at < places.Count ? places[at] : 0;

        // the figure that is the party in the script that runs (null: nobody walks)
        public static FieldEntity Now() =>
            Walks(PartyRecords.Places()) != 0 && Integrator.Instance is { entityAccessor: { } field } script
                ? field.GetFieldEntity(script.GetPartyLeaderPuppetEntityID()) : null;

        // Whoever walks now stands where the figure of who walked before stands, as the remaster's scripts place them. ->
        // the figure that stays without anybody walking (null: somebody does)
        public static FieldEntity Stand(FieldEntity before)
        {
            var now = Now();
            if (now == null) return before;
            if (before == null || now.Pointer == before.Pointer) return null;
            now.OverwriteEntityPosition(before);
            Integrator.Instance.CopyEntityLayer(now, before);
            now.LookAt(before.GetNormalizedDirectionVector());
            if (!before.gameObject.activeInHierarchy) return null;
            now.Show();
            before.Hide();
            return null;
        }
    }
}
#endif
