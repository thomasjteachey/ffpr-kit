#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using HarmonyLib;
using Last.Data.Master;
using Last.Data.User;
using Last.Interpreter;
using Last.Management;
using Native = Last.Interpreter.Instructions.SystemCall.Current;

namespace PrKit.Ff5
{
    // What the airship can do besides fly, by the SNES's own two flags ($0A53). There it is one airship: bit 2 lets it climb
    // to the flying Ronka Ruins (the Adamantite), bit 1 lets it dive as a ship (the third world). The remaster has a
    // vehicle row per form, handed out by its own scenes, and turns the airship into a ship and back by its own story
    // flags. A hosted event package plays neither the scenes nor the flags, so without this the airship stayed the first
    // world's plain one: no way up to the ruins, and no way under the third world's sea.
    //   - the climb: the plain airship's row takes the climbing row's script while the flag is on, on the first world, and
    //     once the party is off that world the airship left there is the climbing row (the way back down looks for that one);
    //   - each form is left where it lands: the field's record says which map a vehicle stays on, and only a scene's own
    //     "put it there" writes it, so a form the airship took in the air or on the sea would be nowhere once the party
    //     is off it (the way down from the ruins looks for the climbing one on the world map too);
    //   - on the sea and off it again: the call the remaster's script makes for the plain airship goes to the form the
    //     flags and the world say.
    public static class AirshipForms
    {
        const int Climbs = 506, Dives = 505;            // the SNES's event bits
        const int World1 = 1, World3 = 19;              // the remaster's maps
        const int Plain = 6, Climbing = 11;             // rows of its transportation table
        static readonly int[] Forms = { Plain, 7, Climbing, 14, 15, 17, 18, 19, 20 };   // the airship's, in the air and on the sea
        const string ToShip = "乗り換え：飛空艇から船（第一世界）", ToAir = "乗り換え：船から飛空艇（第一世界）";

        const int World1Layer = 3;  // SetVehicle's layer: the one the party walks on there (0 is the one it stands on now: from
                                    // some rooms the airship came to stand where the world map neither shows nor boards it)

        const int Left = 3;         // and its facing, the one its own scenes park it with

        static bool enabled;        // repeated seed loads share the hooks, which consult the current event state
        static int shown = -1;      // the climb script the plain row has now (-1: not looked at yet)
        static bool warned;
        static int looked = -1;     // the room visit whose parked airship was looked at

        public static void Enable(Harmony h)
        {
            if (enabled || !Game.Require(PrGame.FF5)) return;
            enabled = true;
#if FF5_BUILD
            FlightShadows.Enable(h);
#endif
            EventSystemCalls.RegisterExact(h, ToShip, mc => Form() switch
            {
                Kind.Climbing => Native.TransfarAirShipOfAerialFortress(mc),
                Kind.Third => Native.TransfarAirShipOfThirdWorld(mc),
                Kind.Diving => Native.TransfarAirShipOfAmphibious(mc),
                _ => null,
            });
            EventSystemCalls.RegisterExact(h, ToAir, mc => Form() switch
            {
                Kind.Climbing => Native.TransfarShipOfAerialFortress(mc),
                Kind.Third => Native.TransfarShipOfThirdWorld(mc),
                Kind.Diving => Native.TransfarShipOfAmphibious(mc),
                _ => null,
            });
        }

        enum Kind { Plain, Climbing, Third, Diving }

        static Kind Form()
        {
            var state = Events.SnesEventRunner.Package == null ? null : Events.SnesEventRunner.State;
            if (state == null) return Kind.Plain;
            return MapScripts.MapId switch
            {
                World1 when state.Bit(Climbs) => Kind.Climbing,
                World3 => state.Bit(Dives) ? Kind.Diving : Kind.Third,
                _ => Kind.Plain,
            };
        }

        // each frame: the table is only written when the answer changes, the save's vehicles once per room
        public static void Update()
        {
            try
            {
                Parked();
                Ridden();
                var masters = MasterManager.Instance;
                var plain = masters?.GetData<Transportation>(Plain);
                var climbing = masters?.GetData<Transportation>(Climbing);
                if (plain == null || climbing == null) return;
                int want = Form() == Kind.Climbing ? climbing.UpScript : 0;
                if (want == shown) return;
                plain.UpScript = want;
                if (shown >= 0 || want != 0) Kit.Info($"[kit] the airship {(want != 0 ? "can climb to the ruins in the sky" : "no longer climbs")} (script {plain.UpScript})");
                shown = want;
            }
            catch (Exception e)     // (once: it runs each frame)
            {
                if (warned) return;
                warned = true;
                Kit.Warn($"[kit] the airship's climb: {e}");
            }
        }

        // the form the party rides stays on this world
        static void Ridden()
        {
            if (Events.SnesEventRunner.Package == null || MapScripts.MapId is not (World1 or World3)) return;
            var now = FieldMaps.Controller?.transportation?.CurrentTransportation;
            if (now == null || Array.IndexOf(Forms, now.Id) < 0 || now.StayMapId == MapScripts.MapId || MapScripts.Busy ||
                Events.SnesEventRunner.Host.Quantity(null, "riding") != now.Id) return;
            Kit.Info($"[kit] airship form {now.Id} stays on map {MapScripts.MapId} (it was on {now.StayMapId})");
            now.StayMapId = MapScripts.MapId;
        }

        static void Parked()
        {
            if (Events.SnesEventRunner.Package == null || FieldMaps.Active is not { } room || room.Revision == looked || MapScripts.Busy) return;
            looked = room.Revision;
            if (room.MapId == World1 || Events.SnesEventRunner.State?.Bit(Climbs) != true) return;
            OwnedTransportationData plain = null, climbing = null;
            foreach (var v in UserDataManager.Instance().OwnedTransportationList.ToArray())
                if (v?.Id == Plain) plain = v;
                else if (v?.Id == Climbing) climbing = v;
            if (plain == null || climbing == null || !plain.Enable || plain.MapId != World1) return;
            // (by a script's own commands: the save and the field each have a record of the vehicles, and the field's, made
            // when the room loaded, is written over the save's at the next landing)
            int x = (int)Math.Round(plain.Position.x), y = (int)Math.Round(plain.Position.y);
            var swap = new Events.PrScriptBuilder("kit_airship_climbs");
            swap.Add("SetVehicle", new object[] { Climbing, World1, x, y, World1Layer, Left });
            swap.Add("LoseVehicle", new object[] { Plain });
            Integrator.Instance.Execute(swap.ToJson(), new Last.Battle.EventCallBacks().Cast<ICallbacks>(), true);
            Kit.Info($"[kit] the airship at {x},{y} is the one that climbs");
        }
    }
}
#endif
