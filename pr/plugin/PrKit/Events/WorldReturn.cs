#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using Last.Data.Master;
using Last.Interpreter;
using Last.Interpreter.Instructions;
using Last.Management;
using Last.Map;

namespace PrKit.Events
{
    // Where Teleport takes the party in a hosted port. The SNES game keeps the world map and the spot the party last left
    // it from: a door always notes it, an event's map change only when the command says so (the dialect's "parent" arg).
    // The remaster keeps a list of its own (TelepoCache), filled from points it put beside some worlds' doors (FF V's
    // first world has none), and its Teleport scene never ends when the list is empty. So the spot is kept here, in the
    // VM's saved state, and becomes that list's one entry when the scene reads it. With no spot known (a save made on the
    // way by a version that didn't keep it) or no arrival point near it, the spell is refused in the menu, its MP kept.
    //
    // A package with no world arrivals leaves the remaster's Teleport alone. Game thread only. Harness: `worldreturn`.
    static class WorldReturn
    {
        static bool started, keep, loaded;
        static string last = "nothing yet";

        internal static void Start(Harmony harmony)
        {
            if (started) return;
            started = true;
            Hooks.Patch(harmony, AccessTools.DeclaredMethod(typeof(External.Telepo), "CastTelepo", new[] { typeof(MainCore) }),
                typeof(WorldReturn), prefix: nameof(Cast_Prefix));
            Hooks.Patch(harmony, typeof(OwnedCharacterClient), "UseNontarget", typeof(WorldReturn), prefix: nameof(Spell_Prefix));
            Harness.Register("worldreturn", args =>
            {
                if (args.Length > 0 && args[0] == "forget" && SnesEventRunner.State is { } state) state.Left = null;
                return $"worldreturn: {(On ? "on" : "off")}; left {Text(SnesEventRunner.State?.Left)}; lands " +
                    $"{(Spot() is { } s ? $"PR map {s.PrMap} point {s.Point}" : "nowhere")}; last: {last}";
            }, "worldreturn [forget]: the world spot a hosted port's Teleport goes back to (SNES map, cell), where that lands, and the last use; forget: as in a save that has none");
        }

        static bool On => SnesEventRunner.Package is { } p && p.WorldArrivals.Count > 0;

        static string Text((int SnesMap, int X, int Y)? left) => left is { } l ? $"SNES map {l.SnesMap} ({l.X},{l.Y})" : "none";

        // an event leaves a world map without noting the spot
        internal static void Keep() => keep = true;

        // another game is loaded or begun: the room it starts in wasn't walked to from the one before
        internal static void Loaded() => loaded = true;

        // a new room is on the field: the SNES map the party left for it, and the cell
        internal static void Arrived(int fromSnes, (int X, int Y)? cell)
        {
            bool noted = !keep && !loaded;
            keep = loaded = false;
            // (a spot that isn't known replaces the old one too: that one can be in another world)
            if (noted && SnesEventRunner.State is { } state && SnesEventRunner.Package?.WorldArrivals.ContainsKey(fromSnes) == true)
                state.Left = cell is { } c ? (fromSnes, c.X, c.Y) : null;
        }

        static (int PrMap, int Point)? Spot() =>
            SnesEventRunner.State?.Left is { } l ? SnesEventRunner.Package?.WorldArrival(l.SnesMap, l.X, l.Y) : null;

        public static void Cast_Prefix()
        {
            if (!On || Spot() is not { } to || FieldMaps.Controller?.telepoCache is not { } list) return;
            list.RemoveAll();
            list.Add(to.PrMap, to.Point);
            last = $"to PR map {to.PrMap} point {to.Point} for {Text(SnesEventRunner.State.Left)}";
            Kit.Info("[snesev] Teleport " + last);
        }

        // (the callback beeps on false, as for anything else that can't be used)
        public static bool Spell_Prefix(int __1, Il2CppSystem.Action<bool> __2)
        {
            if (!On || Spot() != null || !ItemEvents.RunsScene(MasterManager.Instance?.GetData<Ability>(__1)?.MenuFunctionGroupId ?? 0)) return true;
            last = $"ability {__1} refused: nowhere to land for {Text(SnesEventRunner.State?.Left)}";
            Kit.Info("[snesev] Teleport: " + last);
            __2?.Invoke(false);
            return false;
        }
    }
}
#endif
