using System;
using System.Collections.Generic;

namespace PrKit
{
    // Which plugin's art shows where two serve the same thing: a mod's own art for what the mod changed, an add-on's
    // (another look for the game's art) for everything else. Without a rule the last hook to run won.
    //  - A mod says its art is the mod's own: ArtClaims.Own() in Load, before its first ArtSwap.Load. What its layers
    //    serve is claimed from then on, layer by layer: a costume taken off gives its claim back.
    //  - Every other copy of the kit is an add-on: its ArtSwap leaves out what a mod claims, and takes it up again when
    //    the claim goes (ArtSwap.Tick, which such a plugin calls every frame).
    // A character is claimed whole, never frame by frame: every address of one battle or portrait group
    // (.../Res/Chara/Battle/BC_FF6_P001/Idle_00: the group) and every frame of one field atlas. Two artists' frames of
    // one character would flicker between looks. Any other address (a monster's picture, an icon) is claimed alone.
    // Kit copies share the claims through the AppDomain, in types every copy has. A copy older than this rule neither
    // claims nor stands aside.
    public static class ArtClaims
    {
        const string Key = "prkit.art.claims";
        const string Chara = "/Res/Chara/";

        // [0]: a count that moves with every change; the rest: what is claimed -> the mod
        static Dictionary<string, string> Table()
        {
            var d = AppDomain.CurrentDomain;
            lock (d)
            {
                if (d.GetData(Key) is Dictionary<string, string> t) return t;
                t = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase) { [""] = "0" };
                d.SetData(Key, t);
                return t;
            }
        }

        static string mod;

        // this plugin's art is a mod's own
        public static void Own() => mod = Kit.ModName;
        public static bool Owner => mod != null;

        public static string Of(string address)
        {
            int at = address.IndexOf(Chara, StringComparison.OrdinalIgnoreCase);
            int end = address.LastIndexOf('/');
            return at < 0 || end <= at + Chara.Length ? address : address.Substring(0, end);
        }

        // a field character's, or a map's tile sheet (RoomColors' `sheets`)
        public static string OfAtlas(string atlas) => "atlas:" + atlas;

        // a map's tiles, where the mod gives them colors of its own (RoomColors)
        public static string OfRoom(int map) => "room:" + map;

        // Changes with every claim made or given back.
        public static int Version
        {
            get { var t = Table(); lock (t) return int.Parse(t[""]); }
        }

        static readonly Dictionary<string, List<string>> parts = new Dictionary<string, List<string>>();

        // What this mod's art serves now, in place of what the same `part` of it claimed before (nothing for an add-on).
        public static void Serve(IEnumerable<string> claims, string part = "art")
        {
            if (mod == null) return;
            parts[part] = new List<string>(claims);
            var now = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (var p in parts.Values) now.UnionWith(p);
            var t = Table();
            lock (t)
            {
                bool changed = false;
                foreach (var k in new List<string>(t.Keys))
                    if (k != "" && t[k] == mod && !now.Contains(k)) { t.Remove(k); changed = true; }
                foreach (var k in now)
                    if (!t.ContainsKey(k)) { t[k] = mod; changed = true; }
                if (changed) t[""] = (int.Parse(t[""]) + 1).ToString();
            }
        }

        // the mod whose art an add-on leaves this to, or null (always null for a mod's own art)
        public static string By(string claim)
        {
            if (mod != null) return null;
            var t = Table();
            lock (t) return claim != "" && t.TryGetValue(claim, out var by) ? by : null;
        }

        // tests: a fresh table and an add-on's side
        internal static void Reset(string asMod = null, bool table = false)
        {
            mod = asMod;
            parts.Clear();
            if (table) AppDomain.CurrentDomain.SetData(Key, null);
        }
    }
}
