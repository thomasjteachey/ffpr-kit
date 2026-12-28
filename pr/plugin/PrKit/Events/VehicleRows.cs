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
        public static void Written(SnesEventPackage p, SnesEventState s, int bit)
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
                        if (v == null || !rows.Contains(v.Id)) continue;
                        Kit.Info($"[snesev] transportation {v.Id} is {now} now");
                        // (each has a flag of its own that says the player has it)
                        bool on = v.Enable;
                        v.SetDataStorageFlag(false);
                        v.Id = now;
                        v.SetFlagNumber(now);
                        v.SetDataStorageFlag(on);
                    }
                }
                catch (Exception e) { Hooks.WarnOnce("snesev-vehicle-rows", e); }
        }
    }
}
