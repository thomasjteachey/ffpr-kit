#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System.IO;

namespace PrKit.Seeds
{
    // A port (a whole Magicite folder: tables, texts, map files, the port hosts' packages) installed while the game
    // runs and taken into it without a restart: a seed mod whose every seed is a new port.
    //   if (LivePort.Possible) LivePort.Before(folder);   // before the folder's files are replaced
    //   ... copy the new port into the folder ...
    //   var error = LivePort.After(features, folder, vanillaDir);   // null: the game plays the new port now
    // After: Magicite's registry made again (MagiciteLive: new and dropped files), the port's tables and texts set and
    // what the folder had before put back to the game's own (LiveData with the mod's copy of the game's tables and
    // texts, same layout: master/..., message/...), and the port hosts look again (FeatureHost.ReloadPort: the event
    // VM's package read again, hosts that found nothing at load start). On an error the game keeps part of the old
    // port: tell the player to restart.
    public static class LivePort
    {
        public static string LastResult { get; private set; } = "not run";

        // between games: the title screen (no field map up)
        public static bool Possible => LiveData.Ready && FieldMaps.Active == null;

        public static void Before(string folder)
        {
            if (Directory.Exists(folder)) LiveData.Note(folder);
        }

        public static string After(FeatureHost host, string folder, string vanillaDir)
        {
            if (string.IsNullOrEmpty(vanillaDir) || !Directory.Exists(vanillaDir))
                return LastResult = "no copy of the game's tables to put back what the last port changed";
            var error = MagiciteLive.Refresh();
            if (error != null) return LastResult = "Magicite: " + error;
            var r = LiveData.Apply(folder, vanillaDir);
            if (r.Failed != 0) return LastResult = "tables: " + r;
            if (Directory.Exists(folder))
            {
                error = host.ReloadPort();
                if (error != null) return LastResult = "port hosts: " + error;
            }
            LastResult = $"files: {MagiciteLive.LastResult}; tables: {r}; event VM: {Events.SnesEventHost.State}";
            Kit.Info("[live] port taken in: " + LastResult);
            return null;
        }
    }
}
#endif
