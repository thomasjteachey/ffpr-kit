using System.Collections.Generic;
using Last.Map;

namespace PrKit.Events
{
    // What the field is still loading (`snesev loads`). A room that never opens waits for one of these: the game
    // checks each load again and again and says nothing about one that can't finish.
    internal static class FieldLoads
    {
        public static string Describe()
        {
            var tasks = MapLoadProcessor.GetMapManager()?.loadTaskList;
            if (tasks == null) return "no map manager";
            var said = new List<string>();
            for (int i = 0; i < tasks.Count; i++) said.Add(One(tasks[i]));
            return tasks.Count == 0 ? "none waiting" : $"{tasks.Count} waiting: {string.Join("; ", said)}";
        }

        static string One(IAssetLoadTask task)
        {
            if (task == null) return "null";
            string done = task.IsCompleted() ? "done" : "NOT done";
            if (task.TryCast<AssetLoader>() is { } asset) return Asset(asset);
            if (task.TryCast<FieldCharacterLoader>() is { } figure)
            {
                var parts = new List<string>();
                if (figure.loadTasks != null) foreach (var a in figure.loadTasks) parts.Add(a == null ? "null" : Asset(a));
                return $"figure {figure.state} [{string.Join(", ", parts)}]";
            }
            if (task.TryCast<MapAssetLoader>() is { } room)
            {
                var parts = new List<string>();
                if (room.completeThreadCheckList != null)
                    foreach (var kv in room.completeThreadCheckList) if (!kv.Value) parts.Add(kv.Key);
                int left = 0;
                if (room.loadTaskList != null)
                    for (int i = 0; i < room.loadTaskList.Count; i++) if (!room.loadTaskList[i].IsCompleted()) left++;
                return $"room {room.mapAsset?.MapName} {room.state}, {left} files left, unread [{string.Join(", ", parts)}]";
            }
            return $"{task.Cast<Il2CppSystem.Object>().GetIl2CppType().Name} {done}";
        }

        static string Asset(AssetLoader a) => $"{a.AssetGroupName}/{a.AssetName} {a.state}";
    }
}
