#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using Il2CppInterop.Runtime.InteropTypes.Arrays;
using Last.Interpreter;

namespace PrKit.Events
{
    // A reward of a port given from a plugin, not from a script of the game: an item that arrives from elsewhere (a
    // multiworld). It is what the port's own scripts give that reward by: {"ops": [{"op", "i": [...], "s": [...]}],
    // "bits": [[story bit, 1|0], ...]}, the porter's commands (port_ff5 reward_command, key_item_reward). GetItem (an item,
    // gil, a spell) and SysCall (the game's own that opens a job; the kit's KIT:learn, KIT:get) are the engine's
    // instructions, called with their operands: no script is played, so the field needn't stop for it.
    // Give it on the main thread, with a game loaded.
    public sealed class PortGift
    {
        public sealed class Command { public string Name; public int[] I = Array.Empty<int>(); public string[] S = Array.Empty<string>(); }

        public readonly List<Command> Commands = new List<Command>();
        public readonly List<(int Bit, bool On)> Bits = new List<(int, bool)>();

        // null when it names no commands (nothing the remaster has)
        public static PortGift Read(JsonElement gift)
        {
            if (gift.ValueKind != JsonValueKind.Object || !gift.TryGetProperty("ops", out var ops) || ops.ValueKind != JsonValueKind.Array) return null;
            var g = new PortGift();
            foreach (var o in ops.EnumerateArray())
                g.Commands.Add(new Command
                {
                    Name = o.GetProperty("op").GetString(),
                    I = o.TryGetProperty("i", out var i) ? i.EnumerateArray().Select(v => v.GetInt32()).ToArray() : Array.Empty<int>(),
                    S = o.TryGetProperty("s", out var s) ? s.EnumerateArray().Select(v => v.GetString()).ToArray() : Array.Empty<string>(),
                });
            if (gift.TryGetProperty("bits", out var bits) && bits.ValueKind == JsonValueKind.Array)
                foreach (var b in bits.EnumerateArray()) g.Bits.Add((b[0].GetInt32(), b[1].GetInt32() != 0));
            return g;
        }

        // null, or what went wrong (a command this class can't call is refused before any is run)
        public string Give()
        {
            if (Commands.FirstOrDefault(c => c.Name != "Nop" && c.Name != "GetItem" && c.Name != "SysCall") is { } odd) return $"no way to run {odd.Name} here";
            if (Bits.Count > 0 && SnesEventRunner.State == null) return "no story state";
            foreach (var c in Commands.Where(c => c.Name != "Nop"))
            {
                // a script's command has 8 integers and 8 strings, used or not
                var core = new MainCore
                {
                    currentInstruction = new Last.Interpreter.Instructions.Format.Mnemonic
                    {
                        mnemonic = c.Name,
                        operands = new Last.Interpreter.Instructions.Format.Operands { iValues = Fill(c.I), sValues = Fill(c.S), rValues = new Il2CppStructArray<double>(8) },
                    },
                };
                if (c.Name == "GetItem") Last.Interpreter.Instructions.External.Item.GetItem(core);
                else Last.Interpreter.Instructions.External.Misc.SystemCall(core);
            }
            foreach (var (bit, on) in Bits) SnesEventRunner.State.SetBit(bit, on);
            return null;
        }

        static Il2CppStructArray<int> Fill(int[] v)
        {
            var a = new Il2CppStructArray<int>(Math.Max(8, v.Length));
            for (int n = 0; n < v.Length; n++) a[n] = v[n];
            return a;
        }

        static Il2CppStringArray Fill(string[] v)
        {
            var a = new Il2CppStringArray(Math.Max(8, v.Length));
            for (int n = 0; n < a.Length; n++) a[n] = n < v.Length ? v[n] : "";
            return a;
        }
    }
}
#endif
