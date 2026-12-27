using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Reflection;
using HarmonyLib;

namespace PrKit
{
    // The harness's `hooktime`: time the game's own methods in a test run, to find what a hitch is made of
    // (2026-12-03: the first open of Sabin's Abilities > Blitz page, one ~0.5 s frame on the PC).
    //   hooktime add <Type> [method,...]   every overload of those methods (all the type's own methods when none
    //                                      are named) gets a stopwatch; <Type> is a class name, with or without
    //                                      its namespace, looked up in the game's interop assemblies
    //   hooktime                           the timed methods so far, the costliest first, then the counts reset
    // Nested calls of one method count once (the outer call). Test runs only: it patches at run time.
    public static class HarnessHookTime
    {
        sealed class Cost { public long Ticks, Max; public int Calls, Depth; public long Start; }

        static readonly Dictionary<MethodBase, Cost> costs = new Dictionary<MethodBase, Cost>();
        static Harmony harmony;
        static bool registered;

        public static void Register()
        {
            if (registered) return;
            registered = true;
            Harness.Register("hooktime", Run, "hooktime add <Type> [method,...] | hooktime: time the game's methods " +
                "(total, calls, longest call), costliest first; reading resets the counts");
            Harness.Register("hooks", Patched, "hooks: log every game method patched with Harmony in this run, " +
                "one `[hooks] Type::Method owners` line each (hook_sites.py --patched reads them)");
        }

        // What Harmony really patched, against what tools/ghidra/hook_sites.py read from the source: a hook
        // written in a way the reader doesn't know shows up here. Full names, so one line is one method.
        static string Patched(string[] a)
        {
            var lines = new List<string>();
            foreach (var m in Harmony.GetAllPatchedMethods())
            {
                var owners = Harmony.GetPatchInfo(m)?.Owners;
                lines.Add($"[hooks] {m.DeclaringType?.FullName}::{m.Name} {string.Join(",", owners ?? Enumerable.Empty<string>())}");
            }
            lines.Sort(StringComparer.Ordinal);
            foreach (var line in lines) Kit.Info(line);
            return $"hooks: {lines.Count} patched methods logged";
        }

        static string Run(string[] a)
        {
            if (a.Length >= 2 && a[0] == "add") return Add(a[1], a.Length > 2 ? a[2].Split(',') : null);
            if (a.Length > 0) return "error: hooktime add <Type> [method,...] | hooktime";
            double ms = 1000.0 / Stopwatch.Frequency;
            var rows = costs.Where(c => c.Value.Calls > 0).OrderByDescending(c => c.Value.Ticks).Take(25)
                .Select(c => $"{c.Key.DeclaringType?.Name}.{c.Key.Name} {c.Value.Ticks * ms:0.0} ms/{c.Value.Calls} (max {c.Value.Max * ms:0.0})").ToList();
            foreach (var c in costs.Values) { c.Ticks = c.Max = 0; c.Calls = 0; }
            return rows.Count == 0 ? $"hooktime: no calls ({costs.Count} methods timed)" : "hooktime: " + string.Join("; ", rows);
        }

        static string Add(string typeName, string[] names)
        {
            var type = AppDomain.CurrentDomain.GetAssemblies()
                .Where(asm => !asm.IsDynamic)
                .SelectMany(asm => { try { return asm.GetTypes(); } catch (ReflectionTypeLoadException e) { return e.Types.Where(t => t != null); } })
                .FirstOrDefault(t => t.FullName == typeName || t.Name == typeName);
            if (type == null) return $"error: no type {typeName}";
            harmony ??= new Harmony("prkit.hooktime");
            var methods = type.GetMethods(BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly)
                .Where(m => !m.IsAbstract && !m.IsGenericMethodDefinition && !m.Name.StartsWith("get_") && !m.Name.StartsWith("set_")
                            && (names == null ? !m.IsSpecialName : names.Contains(m.Name)))
                .ToList();
            int done = 0;
            var failed = new List<string>();
            foreach (var m in methods)
            {
                if (costs.ContainsKey(m)) continue;
                try
                {
                    // hook-audit: times whatever methods a test command names
                    harmony.Patch(m, prefix: new HarmonyMethod(typeof(HarnessHookTime), nameof(Before)),
                                  postfix: new HarmonyMethod(typeof(HarnessHookTime), nameof(After)));
                    costs[m] = new Cost();
                    done++;
                }
                catch (Exception e) { failed.Add($"{m.Name} ({e.GetType().Name})"); }
            }
            return $"hooktime: {done} methods of {type.FullName} timed" + (failed.Count > 0 ? $"; not patched: {string.Join(", ", failed)}" : "");
        }

        static void Before(MethodBase __originalMethod)
        {
            if (__originalMethod != null && costs.TryGetValue(__originalMethod, out var c) && c.Depth++ == 0) c.Start = Stopwatch.GetTimestamp();
        }

        static void After(MethodBase __originalMethod)
        {
            if (__originalMethod == null || !costs.TryGetValue(__originalMethod, out var c) || c.Depth == 0 || --c.Depth > 0) return;
            long t = Stopwatch.GetTimestamp() - c.Start;
            c.Ticks += t;
            c.Calls++;
            if (t > c.Max) c.Max = t;
        }
    }
}
