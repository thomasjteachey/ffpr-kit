using System;
using System.Linq;
using Last.Management;

namespace PrKit.Events
{
    // The remaster has a transportation (transportation.csv) for each state of one SNES vehicle: an airship, the same one once
    // it carries a hook, or a drill. The package says by which story bits it is which (SnesEventPackage.VehicleRows): an
    // event's ops name the first, and get the one it is now; when an event sets such a bit, the vehicle the player has becomes
    // the other one where it stands.
    //
    // Game thread only.
    public static class VehicleRows
    {
        // an event wrote a story bit
        public static void Written(SnesEventPackage p, SnesEventState s, int bit, PrScriptBuilder script)
        {
            foreach (int first in p.VehicleRows.Where(r => r.Bit == bit).Select(r => r.Row).Distinct())
                try
                {
                    int now = p.Vehicle(s, first);
                    var rows = p.VehicleRows.Where(r => r.Row == first).Select(r => r.Then).Append(first).Where(r => r != now).ToList();
                    var owned = UserDataManager.Instance()?.OwnedTransportationList;
                    if (owned == null) return;
                    foreach (var v in owned)
                    {
                        if (v == null || !rows.Contains(v.Id) || !v.Enable || v.MapId < 0) continue;
                        // The save already has a slot for every form. Renaming the old one
                        // duplicates the ID and the empty slot wins when the game loads.
                        // Use the game's commands so the field and the save both change.
                        int x = (int)Math.Round(v.Position.x), y = (int)Math.Round(v.Position.y);
                        script.Add("SetVehicle", new object[] { now, v.MapId, x, y, 2, 3 });
                        script.Add("LoseVehicle", new object[] { v.Id });
                        Kit.Info($"[snesev] transportation {v.Id} becomes {now} on map {v.MapId} at {x},{y}");
                    }
                }
                catch (Exception e) { Hooks.WarnOnce("snesev-vehicle-rows", e); }
        }
    }
}
