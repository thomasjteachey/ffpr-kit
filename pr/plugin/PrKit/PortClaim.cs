#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.IO;

namespace PrKit
{
    // Which kit copy hosts an installed port (the event VM, the monster AI, the battle engine, FF V's ATB). Every kit
    // plugin compiles its own copy of the kit, and any of them can run a port's data, but copies differ in age: the
    // plugin whose port it is should run it, with the kit it was built and tested with.
    //  - A plugin that ships a port names its Magicite folder: PortClaim.Own(folder) in Load, before
    //    FeatureHost.ApplyAll. Its copy claims that port's hosts at once.
    //  - Any other copy waits for the first frame (by then every plugin has loaded and every owner has claimed), then
    //    stands aside when a plugin owns the folder, or else hosts it (a data-only port that no plugin ships).
    //  - Copies built before this rule claim at load whoever owns the port; a newer copy coexists with them: whoever
    //    claimed first hosts, and an owner that finds its port taken says so in its log.
    // FeatureHost.Update calls Update every frame (a plugin without a FeatureHost calls it from its own Update).
    public static class PortClaim
    {
        const string OwnerKey = "prkit.port.owner/";    // + folder, lower case: the owning plugin's name (AppDomain)

        static readonly HashSet<string> owned = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        static readonly List<Action> waiting = new List<Action>();
        static readonly HashSet<string> told = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

        // the first frame has run: every plugin has loaded
        public static bool Settled { get; private set; }

        // This plugin ships the port in Magicite folder `folder` (its name, not a path).
        public static void Own(string folder)
        {
            if (string.IsNullOrEmpty(folder)) return;
            owned.Add(folder);
            var d = AppDomain.CurrentDomain;
            lock (d) d.SetData(OwnerKey + folder.ToLowerInvariant(), Kit.ModName);
            Kit.Info($"[kit] port owner: {folder}");
        }

        static string Name(string folder) => string.IsNullOrEmpty(folder) ? null : Path.GetFileName(folder.TrimEnd('/', '\\'));

        // this copy's plugin ships the port in that Magicite folder (a name or a path)
        public static bool Owns(string folder) { var n = Name(folder); return n != null && owned.Contains(n); }

        // the plugin that ships the port in that folder, or null
        public static string OwnerOf(string folder)
        {
            var n = Name(folder);
            return n == null ? null : AppDomain.CurrentDomain.GetData(OwnerKey + n.ToLowerInvariant()) as string;
        }

        public enum Turn { Claim, Wait, Owner }

        // May this copy claim a host for the port in `folder` now? Claim: yes (it still checks the host's own claim).
        // Wait: before the first frame, a copy that doesn't own the port; `retry` runs on the first frame. Owner:
        // another plugin owns the port. `why` is the host's state for Wait and Owner.
        public static Turn Check(string folder, Action retry, out string why)
        {
            why = null;
            if (Owns(folder)) return Turn.Claim;
            string n = Name(folder);
            if (!Settled)
            {
                if (retry != null) waiting.Add(retry);
                why = $"waiting for every plugin to load (a plugin that ships {n} hosts it)";
                return Turn.Wait;
            }
            string by = OwnerOf(folder);
            if (by != null && by != Kit.ModName)
            {
                why = $"left to {by}, which ships {n}";
                if (told.Add(n)) Kit.Info($"[kit] port {why}");   // once a folder (several hosts ask)
                return Turn.Owner;
            }
            return Turn.Claim;
        }

        // The state of a host another copy claimed first; logged when this copy owns the port (that copy is one built
        // before owners claimed first).
        public static string Taken(string tag, string by, string folder)
        {
            string state = "hosted by " + (by ?? "another plugin");
            if (Owns(folder))
            {
                state += $", which claimed {Name(folder)} before its owner could (an older kit copy: update {by ?? "it"})";
                Kit.Warn($"[{tag}] {state}");
            }
            return state;
        }

        public static void Update()
        {
            if (Settled) return;
            Settled = true;
            var now = waiting.ToArray();
            waiting.Clear();
            foreach (var retry in now)
            {
                try { retry(); }
                catch (Exception e) { Kit.Error($"[kit] port host: {e}"); }
            }
        }
    }
}
#endif
