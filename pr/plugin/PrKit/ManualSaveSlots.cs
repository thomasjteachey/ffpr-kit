using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using HarmonyLib;
using Il2CppSystems.Files;
using Last.Management;
using UnityEngine;

namespace PrKit
{
    // Manual slots in the active game's save list. These operations run on Unity's main thread.
    public static class ManualSaveSlots
    {
        static readonly System.Reflection.MethodInfo SaveFileName =
            AccessTools.Method(typeof(FileOperationUtility), "ConvertSha256");

        public static bool IsManual(int slot) => slot >= 1 && slot <= SaveSlotManager.SaveMaxSlotCount;

        public static bool HasSave(int slot)
        {
            if (!IsManual(slot)) return false;
            var manager = SaveSlotManager.Instance();
            string folder = manager?.GetSavePath();
            if (string.IsNullOrEmpty(folder)) return false;
            try
            {
                // Legacy slots can have data on disk with no entry in the system index.
                return File.Exists(FilePath(folder, manager.FileName + slot + manager.Extension));
            }
            catch (Exception e)
            {
                Hooks.WarnOnce("manual save filename", e);
                return false;
            }
        }

        public static bool CanEdit
        {
            get
            {
                if (!ModSaves.IsTestRun() && !TestRun.Running) return true;
                return TestRun.Running && TestRun.Settings.TryGetValue("saveactions", out var value) && value == "1" &&
                    !string.IsNullOrEmpty(ModSaves.Sandbox) &&
                    SameDirectory(ModSaves.Sandbox, SaveSlotManager.Instance()?.GetSavePath());
            }
        }

        public static void Copy(int source, int destination, bool overwrite)
        {
            if (!IsManual(source) || source == destination || !HasSave(source))
                throw new InvalidOperationException("Choose a saved file and a different destination.");
            Edit(source, destination, overwrite);
        }

        public static void Delete(int slot)
        {
            if (!HasSave(slot)) throw new InvalidOperationException("This file is empty.");
            Edit(null, slot, true);
        }

        static void Edit(int? source, int destination, bool overwrite)
        {
            if (!CanEdit || !IsManual(destination))
                throw new InvalidOperationException("This file cannot be changed.");
            if (source.HasValue && HasSave(destination) && !overwrite)
                throw new InvalidOperationException("The destination already has a save.");

            var manager = SaveSlotManager.Instance();
            var folder = manager.GetSavePath();
            if (string.IsNullOrEmpty(folder) || !Directory.Exists(folder))
                throw new IOException("The save folder is unavailable.");
            var slots = manager.SaveSlotDataList;
            int index = 0;
            while (index < slots.Count && slots[index]?.Id != destination) index++;
            if (index == slots.Count) throw new InvalidOperationException("The save list is still loading.");

            string fileName = manager.FileName + destination;
            string slotName = fileName + manager.Extension;
            string slotFile = FilePath(folder, slotName);
            string indexFile = FilePath(folder, manager.SystemFileName + manager.Extension);
            var newSlot = new SaveSlotData { Id = destination };
            byte[] slotBytes = null;
            if (source is int from)
            {
                string sourceFile = FilePath(folder, manager.FileName + from + manager.Extension);
                var original = manager.GetTargetSaveSlotData(from);
                if (!File.Exists(sourceFile) || original == null ||
                    string.IsNullOrEmpty(original.UserData) || string.IsNullOrEmpty(original.MapData))
                    throw new IOException("The source file could not be read.");
                newSlot = JsonUtility.FromJson<SaveSlotData>(JsonUtility.ToJson(original));
                newSlot.Id = destination;
                slotBytes = SerializeSlot(manager, folder, fileName, newSlot);
                newSlot.CreateSlotListData();
            }

            bool hadEntry = manager.ExistenceSaveSlots.TryGetValue(destination, out bool existed);
            var oldSlot = slots[index];
            var originals = new Dictionary<string, byte[]>();
            try
            {
                foreach (var (path, content) in Sidecars(folder, slotName, slotFile, source, destination))
                    Change(originals, path, content);
                Change(originals, slotFile, slotBytes);
                originals.Add(indexFile, ReadIfPresent(indexFile));
                manager.ExistenceSaveSlots[destination] = source.HasValue;
                if (manager.SaveSlot() != FileOperationUtility.ResultCode.Success)
                    throw new IOException("The game could not update its save list.");
                slots[index] = newSlot;
            }
            catch
            {
                slots[index] = oldSlot;
                if (hadEntry) manager.ExistenceSaveSlots[destination] = existed;
                else manager.ExistenceSaveSlots.Remove(destination);
                foreach (var entry in originals.Reverse())
                    try { Write(entry.Key, entry.Value); }
                    catch (Exception e) { Kit.Warn($"[saves] Could not restore {Path.GetFileName(entry.Key)}: {e.Message}"); }
                throw;
            }
        }

        static byte[] SerializeSlot(SaveSlotManager manager, string folder, string name, SaveSlotData slot)
        {
            // Let the game's local save writer produce the file before touching the destination.
            string staging = Path.Combine(folder, ".prkit-save-" + Guid.NewGuid().ToString("N"));
            string stagedFile = FilePath(staging, name + manager.Extension);
            Directory.CreateDirectory(staging);
            try
            {
                var result = FileOperationUtility.FileWrite(name, staging + Path.DirectorySeparatorChar,
                    manager.Extension, Encoding.UTF8.GetBytes(JsonUtility.ToJson(slot)),
                    SaveSlotManager.Password, SaveSlotManager.Salt, SaveSlotManager.IterationCount);
                if (result != FileOperationUtility.ResultCode.Success)
                    throw new IOException("The game could not write the copy.");
                return File.ReadAllBytes(stagedFile);
            }
            finally
            {
                File.Delete(stagedFile);
                Directory.Delete(staging);
            }
        }

        // Sidecar registries are local to each mod's embedded PrKit. Match the namespace against
        // the game's resolved filename so a different mod's files never travel with this slot.
        static IEnumerable<(string Path, byte[] Content)> Sidecars(string folder, string slotName, string slotPath,
            int? source, int destination)
        {
            string activeName = Path.GetFileName(slotPath);
            var files = new Dictionary<string, byte[]>();
            if (source is int from)
                foreach (var path in FindSidecars(folder, slotName, activeName, from))
                    files[path.Substring(0, path.LastIndexOf('_') + 1) + destination + ".txt"] = File.ReadAllBytes(path);
            foreach (var path in FindSidecars(folder, slotName, activeName, destination))
                files.TryAdd(path, null);
            return files.Select(pair => (pair.Key, pair.Value));
        }

        static IEnumerable<string> FindSidecars(string folder, string slotName, string activeName, int slot)
        {
            foreach (var path in Directory.EnumerateFiles(folder, $"*_{slot}.txt"))
            {
                string name = Path.GetFileName(path);
                for (int split = name.IndexOf('_'); split > 0 && split < name.LastIndexOf('_');
                    split = name.IndexOf('_', split + 1))
                {
                    string tag = name.Substring(0, split);
                    string candidate = tag == "game" ? slotName : tag + "_" + slotName;
                    if (ModSaves.FileName(candidate) != activeName) continue;
                    yield return path;
                    break;
                }
            }
        }

        static string FilePath(string folder, string name)
        {
            // Call the same resolver as the game so existing ModSaves patches select the active namespace.
            string file = (string)SaveFileName?.Invoke(null, new object[] { name });
            if (string.IsNullOrEmpty(file) || Path.GetFileName(file) != file)
                throw new IOException("The game could not resolve a save filename.");
            return Path.Combine(folder, file);
        }

        static bool SameDirectory(string first, string second) => !string.IsNullOrEmpty(second) &&
            string.Equals(Path.TrimEndingDirectorySeparator(Path.GetFullPath(first)),
                Path.TrimEndingDirectorySeparator(Path.GetFullPath(second)), StringComparison.OrdinalIgnoreCase);

        static byte[] ReadIfPresent(string path) => File.Exists(path) ? File.ReadAllBytes(path) : null;

        static void Change(Dictionary<string, byte[]> originals, string path, byte[] content)
        {
            originals.Add(path, ReadIfPresent(path));
            Write(path, content);
        }

        static void Write(string path, byte[] content)
        {
            if (content == null)
            {
                File.Delete(path);
                return;
            }
            string temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.WriteAllBytes(temp, content);
                File.Move(temp, path, overwrite: true);
            }
            finally { File.Delete(temp); }
        }
    }
}
