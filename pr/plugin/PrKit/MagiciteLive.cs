using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.Serialization;
using Last.Management;

namespace PrKit
{
    // Magicite's file registry made again while the game runs, after a mod's Magicite folder changed (a new seed's
    // port copied in): files and folders that weren't there at startup take effect without a restart.
    //  - Magicite reads every folder's keys/*.json once at startup (ResourceCreator.GenOurFiles) and records each
    //    address's file (FillOurFiles: OurFilePaths; .csv/.txt merged into PartialAssets then). Refresh empties those
    //    and runs the same two methods again (they use only Magicite's static state, so no component is needed).
    //  - A file Magicite serves is read from disk each time the game checks for it (its CheckCompleteAsset patch), so
    //    a changed .json takes effect at its next load. An address an earlier folder had and the new one doesn't is
    //    dropped from the game's loaded assets: the game loads its own file next time.
    //  - Tables and texts (.csv/.txt) the game read at startup aren't read again: LiveData sets those.
    // Call it between games (the title screen), not while a map that uses the files is up.
    public static class MagiciteLive
    {
        public static string LastResult { get; private set; } = "not run";

        public static string Refresh()
        {
            try
            {
                var type = AppDomain.CurrentDomain.GetAssemblies()
                    .FirstOrDefault(a => a.GetName().Name == "Magicite")?.GetType("Magicite.ResourceCreator");
                if (type == null) return LastResult = "Magicite isn't loaded";
                var gen = type.GetMethod("GenOurFiles", BindingFlags.Public | BindingFlags.Instance);
                var fill = type.GetMethod("FillOurFiles", BindingFlags.Public | BindingFlags.Instance);
                if (gen == null || fill == null) return LastResult = "this Magicite has no GenOurFiles/FillOurFiles";
                object Prop(string name) => type.GetProperty(name, BindingFlags.Public | BindingFlags.Static)?.GetValue(null);
                var paths = Prop("OurFilePaths");
                if (paths == null || Prop("PartialAssets") == null) return LastResult = "Magicite hasn't read its folders yet";
                var before = Pairs(paths);
                foreach (var name in new[] { "OurFilePaths", "PartialAssets", "OutputPartials" }) Clear(Prop(name));
                var self = FormatterServices.GetUninitializedObject(type);
                gen.Invoke(self, null);
                fill.Invoke(self, null);
                var after = Pairs(Prop("OurFilePaths"));
                int dropped = 0;
                var dic = ResourceManager.Instance?.completeAssetDic;
                if (dic != null)
                    foreach (var kv in before)
                        if (!after.ContainsKey(kv.Key) && !Table(kv.Value) && dic.ContainsKey(kv.Key))
                        {
                            dic.Remove(kv.Key);
                            dropped++;
                        }
                int added = after.Keys.Count(k => !before.ContainsKey(k));
                LastResult = $"{after.Count} files ({added} new, {before.Keys.Count(k => !after.ContainsKey(k))} gone, " +
                             $"{dropped} of the game's loaded copies dropped)";
                Kit.Info("[magicite] registry made again: " + LastResult);
                return null;
            }
            catch (Exception e)
            {
                LastResult = "failed: " + (e.InnerException ?? e).Message;
                Kit.Warn("[magicite] registry: " + (e.InnerException ?? e));
                return LastResult;
            }
        }

        static bool Table(string file)
        {
            var ext = Path.GetExtension(file ?? "");
            return ext == ".csv" || ext == ".txt";
        }

        // a string -> string dictionary's pairs, the runtime's or the game's (Il2Cpp) kind
        static Dictionary<string, string> Pairs(object d)
        {
            var r = new Dictionary<string, string>();
            if (d == null) return r;
            if (d is IDictionary sys)
            {
                foreach (DictionaryEntry e in sys) r[e.Key as string ?? ""] = e.Value as string ?? "";
                return r;
            }
            var t = d.GetType();
            var keys = t.GetProperty("Keys").GetValue(d);
            var en = keys.GetType().GetMethod("GetEnumerator", Type.EmptyTypes).Invoke(keys, null);
            var move = en.GetType().GetMethod("MoveNext");
            var cur = en.GetType().GetProperty("Current");
            var item = t.GetMethod("get_Item");
            while ((bool)move.Invoke(en, null))
            {
                var k = cur.GetValue(en) as string;
                if (k != null) r[k] = item.Invoke(d, new object[] { k }) as string ?? "";
            }
            return r;
        }

        static void Clear(object d) => d?.GetType().GetMethod("Clear", Type.EmptyTypes)?.Invoke(d, null);
    }
}
