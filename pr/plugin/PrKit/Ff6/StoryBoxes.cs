using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using HarmonyLib;
using Last.Interpreter;
using Mnemonic = Last.Interpreter.Instructions.Format.Mnemonic;

namespace PrKit.Ff6
{
    // Message boxes a mod's scenes have and the remaster's don't, and the other way round. The port (tools/dialog_boxes.py)
    // puts a Msg into the scripts for every turn of the mod's dialogue no line of the PR says, under keys of its own
    // (BOX_<dialogue>_<turn>); the plugin gives the keys their text, and says here which of them show and which of the
    // PR's lines don't: Show(...) again whenever the player picks another script or language. A box not named never shows, so
    // the game's own text comes with the game's own boxes.
    //
    // The window stays up between two messages: Msg asks the script's next instruction (Core.GetNextMnemonic) and closes
    // it, letting the field move again, unless that is another Msg. So a box that doesn't show is passed over there too,
    // and an added box answers with what follows its place in the scene, not the Jump that leads back.
    public static class StoryBoxes
    {
        const string Prefix = "BOX_";
        static readonly HashSet<string> shown = new HashSet<string>(), hidden = new HashSet<string>();
        static bool applied;

        public static bool Apply(Harmony harmony, string tag)
        {
            if (applied) return true;
            applied = Hooks.Patch(harmony, typeof(Last.Interpreter.Instructions.Message), "Msg", typeof(StoryBoxes),
                                  prefix: nameof(BeforeMessage), priority: Priority.First)
                    & Hooks.Patch(harmony, typeof(Core), "GetNextMnemonic", typeof(StoryBoxes), postfix: nameof(Next));
            Harness.UnsaidMessage = Hides;
            if (!applied) Kit.Warn($"{tag} story boxes: not hooked, the scenes have the remaster's boxes");
            return applied;
        }

        // the added boxes that have a text now, and the PR's lines that stay away
        public static void Show(IEnumerable<string> boxes, IEnumerable<string> lines)
        {
            shown.Clear();
            hidden.Clear();
            if (boxes != null) shown.UnionWith(boxes);
            if (lines != null) hidden.UnionWith(lines);
        }

        // Shows what a port from the ROM alone wrote (tools/port.py): {"boxes": [key], "hide": [key]} in its folder,
        // MagiciteDir.FolderPath("<Mod>"). Without the file: the game's own boxes.
        public static void Load(string folder)
        {
            var path = folder == null ? null : Path.Combine(folder, "story_boxes.json");
            if (path == null || !File.Exists(path)) { Show(null, null); return; }
            using var doc = JsonDocument.Parse(File.ReadAllText(path));
            IEnumerable<string> Keys(string name) =>
                doc.RootElement.TryGetProperty(name, out var list) ? list.EnumerateArray().Select(k => k.GetString()) : null;
            Show(Keys("boxes"), Keys("hide"));
            Kit.Info($"story boxes: {shown.Count} added, {hidden.Count} of the remaster's hidden");
        }

        internal static bool Hides(string key) => key != null && (hidden.Contains(key) || key.StartsWith(Prefix) && !shown.Contains(key));

        static string Said(Mnemonic m) => m?.mnemonic == "Msg" && m.operands?.sValues is { Length: > 0 } values ? values[0] : null;

        public static bool BeforeMessage(Core __0, ref int __result)
        {
            try
            {
                if (__0?.op?.sValues is not { Length: > 0 } values || !Hides(values[0])) return true;
                __result = Core.Next;
                return false;
            }
            catch (Exception e) { Hooks.WarnOnce("story-boxes", e); return true; }
        }

        public static void Next(Core __instance, ref string __result)
        {
            // most scripts ask for something else, or have no box of ours near: a Jump or a Msg is all there is to look at
            if (__result != "Msg" && __result != "Jump" && __result != "Nop") return;
            try
            {
                var lines = __instance?.mnemonics;
                if (lines == null || __instance.currentInstruction is not { } now) return;
                int at = __instance.programCounter.currentAddress;
                if (at < 0 || at >= lines.Length || lines[at]?.Pointer != now.Pointer) return;
                string here = Said(now);
                if (here == null) return;
                bool ours = here.StartsWith(Prefix);
                int n = at;
                for (int step = 0; step < 32; step++)
                {
                    if (++n >= lines.Length) return;
                    var m = lines[n];
                    string what = m?.mnemonic;
                    if (what == "Jump" && m.operands?.iValues is { Length: > 0 } to) { n = to[0]; continue; }
                    if (what == "Nop") continue;
                    string key = Said(m);
                    if (key != null && Hides(key)) { ours = true; continue; }
                    // the PR's own way of a script is left as it answers it, jumps and all
                    if (ours || key != null && key.StartsWith(Prefix) || Passed(lines, at)) __result = what ?? __result;
                    return;
                }
            }
            catch (Exception e) { Hooks.WarnOnce("story-boxes-next", e); }
        }

        // the line whose place now leads to a block with boxes: the one before it must keep the window up for it
        static bool Passed(Il2CppInterop.Runtime.InteropTypes.Arrays.Il2CppReferenceArray<Mnemonic> lines, int at)
        {
            if (at + 1 >= lines.Length || lines[at + 1] is not { mnemonic: "Jump" } jump || jump.operands?.iValues is not { Length: > 0 } to) return false;
            int block = to[0];
            return block > at && block < lines.Length && (lines[block]?.label ?? "").StartsWith("boxes_");
        }
    }
}
