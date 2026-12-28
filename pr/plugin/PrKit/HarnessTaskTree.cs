using System;
using System.Collections.Generic;
using System.Text;
using Il2CppSystem.Reflection;
using Last.Management;

namespace PrKit
{
    // The harness's `tasks`: what the game's TaskManager still runs, as a tree: which coroutine at which step, which method
    // it asks each frame. For a map change (or a battle's start) that never ends: the first line of a chain is what it
    // waits for. Test runs only.
    public static class HarnessTaskTree
    {
        const int Deepest = 12;

        public static void Register()
        {
            Harness.Register("tasks", _ => Run(), "tasks: what the game's TaskManager still runs (what a map change that never ends waits for)");
        }

        static string Run()
        {
            var text = new StringBuilder();
            foreach (var (name, value) in Fields(TaskManager.Instance))
                if (name == "runningTaskList") Tell(text, value, 1, new HashSet<IntPtr>());
            return text.Length == 0 ? "tasks: none" : $"tasks:{text}";
        }

        static void Tell(StringBuilder text, Il2CppSystem.Object it, int depth, HashSet<IntPtr> told)
        {
            if (it == null || depth > Deepest || !told.Add(it.Pointer)) return;
            var list = it.TryCast<Il2CppSystem.Collections.Generic.List<ITask>>();
            if (list != null)
            {
                for (int i = 0; i < list.Count; i++) Tell(text, list[i].Cast<Il2CppSystem.Object>(), depth, told);
                return;
            }
            var type = it.GetIl2CppType();
            var asks = it.TryCast<Il2CppSystem.Delegate>();
            var inside = new List<Il2CppSystem.Object>();
            var values = new List<string>();
            if (asks == null)
                foreach (var (name, value) in Fields(it))
                {
                    if (value == null) continue;
                    string kind = value.GetIl2CppType().Name;
                    if (name == "trashTaskList" || name == "<>4__this") continue;
                    if (kind is "Int32" or "Single" or "Boolean" or "String" or "State" or "TaskRunType") values.Add($"{name}={value.ToString()}");
                    else if (value.TryCast<ITask>() != null || value.TryCast<TaskMachine>() != null || value.TryCast<Il2CppSystem.Delegate>() != null
                             || value.TryCast<Il2CppSystem.Collections.IEnumerator>() != null || name is "runningTaskList" or "requestTaskQueue") inside.Add(value);
                }
            string what = asks == null ? type.Name : $"asks {asks.Method?.DeclaringType?.Name}.{asks.Method?.Name}";
            text.Append('\n').Append(' ', depth * 2).Append(what).Append(values.Count == 0 ? "" : $" ({string.Join(", ", values)})");
            foreach (var one in inside) Tell(text, one, depth + 1, told);
        }

        static IEnumerable<(string, Il2CppSystem.Object)> Fields(Il2CppSystem.Object it)
        {
            for (var type = it?.GetIl2CppType(); type != null && type.FullName != "System.Object"; type = type.BaseType)
                foreach (var field in type.GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly))
                    yield return (field.Name, field.GetValue(it));
        }
    }
}
