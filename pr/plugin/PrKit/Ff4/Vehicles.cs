#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using HarmonyLib;
using PrKit.Events;
using Serial.Template.Map;

namespace PrKit.Ff4
{
    // FF IV's chocobos in a mod where they stay: the game's yellow chocobo runs off as soon as the party gets down. In a
    // port whose package names it ("vehicles_stay") it waits there, as any other vehicle.
    public static class Vehicles
    {
        public static void Enable(Harmony h) =>
            Hooks.Patch(h, typeof(TransportationEvent), "EscapeMoveChocobo", typeof(Vehicles), prefix: nameof(Escape_Prefix));

        public static bool Escape_Prefix(int __0) => SnesEventRunner.Package?.VehiclesStay.Contains(__0) != true;
    }
}
#endif
