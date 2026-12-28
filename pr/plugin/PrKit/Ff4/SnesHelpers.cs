#if PRKIT_PORTS
using System.Collections.Generic;
using System.Linq;
using Last.Management;
using UnityEngine;

namespace PrKit.Ff4
{
    // Who appears to help in the last fight, where a mod lets whoever isn't in the party do it. "helpers" of the port's
    // "ff4_battle" is everyone it can be, in the order they are counted: [[<event bit: in the party>, "<battle frames>"]..].
    // The effects that show them (EffectLooks) ask for "away 2", the second whose bit is off, or for a group of frames by name.
    public static class SnesHelpers
    {
        const string Standing = "Default_00";
        static readonly List<(int Bit, string Group)> all = new List<(int, string)>();
        static readonly HashSet<string> asked = new HashSet<string>();
        static readonly Dictionary<string, Sprite> got = new Dictionary<string, Sprite>();      // the game lets them go with the battle

        public static string Apply()
        {
            if (SnesBattle.Part("helpers") is { } rows) foreach (var e in rows.EnumerateArray()) all.Add((e[0].GetInt32(), e[1].GetString()));
            if (all.Count == 0) return "the remaster's";
            EffectLooks.Shown = Picture;
            return $"whoever is away of {all.Count}";
        }

        // the n-th of those who are not in the party; the last of all when fewer are away (21/8D40 ends with one who isn't asked)
        internal static string Away(int n)
        {
            foreach (var (bit, group) in all) if (!SnesBattle.Switch(bit) && --n == 0) return group;
            return all.Count > 0 ? all[all.Count - 1].Group : null;
        }

        static Sprite Picture(string name)
        {
            var group = name.StartsWith("away ") && int.TryParse(name.Substring(5), out int n) ? Away(n) : name;
            var rm = ResourceManager.Instance;
            if (group == null || rm == null) return null;
            if (got.TryGetValue(group, out var s) && s != null) return s;
            if (asked.Add(group))
            {
                rm.RequestLoadAssetBundle<Sprite>(group, Standing, false);
                SnesBattle.Tell(() => $"helper {name}: {group}");
            }
            else if (rm.CheckLoadAssetCompleted(group, Standing))
            {
                asked.Remove(group);
                return got[group] = rm.GetAssetData<Sprite>(group, Standing);
            }
            return null;
        }
    }
}
#endif
