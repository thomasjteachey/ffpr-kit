using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Text.Json;

namespace PrKit.Events
{
    // A Pixel Remaster event script built in memory, in the PR's own format (tools/pr_script.py): the event VM's
    // primitives write the PR's own instructions (Msg, Move, FadeOut, GetItem ...) here and the game's interpreter
    // plays them (Integrator.Execute takes the script as JSON text, as EventProcedure.EventRunScript does after
    // loading a script file). So a primitive is the PR's presentation, written once for FF IV, V and VI.
    //
    // Jump targets are "@label" strings in the integer operands, resolved to the labelled Nop's index (the PR goes
    // on at target + 1). Puppet blocks (type 2) are separate segments, called from the main code.
    public sealed class PrScriptBuilder
    {
        public sealed class Op
        {
            public string Label = "", Mnemonic = "Nop", Comment = "";
            public object[] I = Array.Empty<object>();   // int or "@label"
            public string[] S = Array.Empty<string>();
            public double[] R = Array.Empty<double>();
            public int Kind = 1;
        }

        public readonly string Name;
        readonly List<Op> main = new List<Op>();
        readonly List<(string Label, List<Op> Ops)> blocks = new List<(string, List<Op>)>();
        int puppets;

        public PrScriptBuilder(string name) { Name = name; }

        public bool Empty => main.Count == 0;
        public int Count => main.Count;
        public IEnumerable<Op> Main => main;

        public static Op Make(string mnemonic, object[] i = null, string[] s = null, double[] r = null, int kind = 1, string label = "", string comment = "") =>
            new Op { Mnemonic = mnemonic, I = i ?? Array.Empty<object>(), S = s ?? Array.Empty<string>(), R = r ?? Array.Empty<double>(), Kind = kind, Label = label, Comment = comment };

        public void Add(string mnemonic, object[] i = null, string[] s = null, double[] r = null, string comment = "") =>
            main.Add(Make(mnemonic, i, s, r, 1, "", comment));

        // a puppet block: entity plays `body` (Move, LookAt, Wait, Show, Hide ... as type-2 ops); the main code calls it,
        // and goes on at once when not `wait` (an SNES queue without its wait bit; FinishPuppet waits for it later)
        public void Puppet(int entity, List<Op> body, bool wait, string comment = "")
        {
            if (body == null || body.Count == 0) return;
            string name = $"Puppet_{++puppets:0000}";
            var block = new List<Op>
            {
                Make("Nop", kind: 2, label: name),
                Make("SetPuppet", new object[] { 0, entity, $"@{name}_0" }, kind: 2),
                Make("ExecPuppet", kind: 2),
                Make("Return", kind: 2),
                Make("Nop", kind: 2, label: name + "_0"),
            };
            foreach (var o in body) { o.Kind = 2; block.Add(o); }
            block.Add(Make("Exit", kind: 2));
            blocks.Add((name, block));
            main.Add(Make("Call", wait ? new object[] { "@" + name } : new object[] { "@" + name, 1 }, comment: comment));
        }

        // ops made elsewhere (a package's per-command PR ops): copied in, their own blocks' labels made unique here
        public void AddRaw(IEnumerable<Op> ops, IEnumerable<(string Label, List<Op> Ops)> extra, string comment = "")
        {
            string tag = $"R{++raws:0000}_";
            object Fix(object v) => v is string s && s.StartsWith("@") ? "@" + tag + s.Substring(1) : v;
            Op Copy(Op o) => new Op
            {
                Label = string.IsNullOrEmpty(o.Label) ? "" : tag + o.Label, Mnemonic = o.Mnemonic, Kind = o.Kind,
                Comment = string.IsNullOrEmpty(o.Comment) ? comment : o.Comment,
                I = Array.ConvertAll(o.I, Fix), S = (string[])o.S.Clone(), R = (double[])o.R.Clone(),
            };
            foreach (var o in ops) main.Add(Copy(o));
            if (extra != null)
                foreach (var (label, b) in extra) blocks.Add((tag + label, b.ConvertAll(Copy)));
        }
        int raws;

        public void Clear()
        {
            main.Clear();
            blocks.Clear();
            puppets = 0;
            raws = 0;
        }

        // the script as the PR's JSON: Main (the ops, then Exit), then each puppet block
        public string ToJson()
        {
            var ops = new List<Op> { Make("Nop", label: "Main") };
            ops.AddRange(main);
            ops.Add(Make("Exit"));
            var segs = new List<(string, int, int)> { ("Main", 0, ops.Count) };
            foreach (var (label, block) in blocks)
            {
                segs.Add((label, ops.Count, block.Count));
                ops.AddRange(block);
            }
            var at = new Dictionary<string, int>();
            for (int n = 0; n < ops.Count; n++)
                if (ops[n].Mnemonic == "Nop" && !string.IsNullOrEmpty(ops[n].Label) && !at.ContainsKey(ops[n].Label)) at[ops[n].Label] = n;
            using var ms = new MemoryStream();
            using (var w = new Utf8JsonWriter(ms, new JsonWriterOptions { Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping }))
            {
                w.WriteStartObject();
                w.WriteStartObject("SystemFlag");
                foreach (var k in new[] { "SkipInitialize", "KeepPlayerPuppet", "KeepBadStatusVisual", "RidingVehicle" }) w.WriteNumber(k, 0);
                w.WriteEndObject();
                w.WriteStartArray("Segments");
                foreach (var (label, entry, count) in segs)
                {
                    w.WriteStartObject();
                    w.WriteString("Label", label); w.WriteNumber("EntryPoint", entry); w.WriteNumber("Count", count);
                    w.WriteEndObject();
                }
                w.WriteEndArray();
                // PlaySE keeps the sound's handle in a script-local variable: a script that declares none hangs the
                // interpreter (tools/pr_script.py append, 2026-11-05); vanilla declares "なし" (none)
                w.WriteStartArray("ScriptLocal"); w.WriteStringValue("なし"); w.WriteEndArray();
                w.WriteStartArray("ScriptLocalValue"); w.WriteNumberValue(0); w.WriteEndArray();
                w.WriteStartArray("Mnemonics");
                foreach (var o in ops)
                {
                    w.WriteStartObject();
                    w.WriteString("label", o.Label ?? "");
                    w.WriteString("mnemonic", o.Mnemonic);
                    w.WriteStartObject("operands");
                    w.WriteStartArray("iValues");
                    for (int k = 0; k < 8; k++)
                    {
                        object v = k < o.I.Length ? o.I[k] : 0;
                        if (v is string s && s.StartsWith("@"))
                        {
                            if (!at.TryGetValue(s.Substring(1), out var idx)) throw new InvalidOperationException($"{Name}: no label {s}");
                            w.WriteNumberValue(idx);
                        }
                        else w.WriteNumberValue(Convert.ToInt32(v));
                    }
                    w.WriteEndArray();
                    w.WriteStartArray("rValues");
                    for (int k = 0; k < 8; k++) w.WriteNumberValue(k < o.R.Length ? o.R[k] : 0.0);
                    w.WriteEndArray();
                    w.WriteStartArray("sValues");
                    for (int k = 0; k < 8; k++) w.WriteStringValue(k < o.S.Length ? o.S[k] ?? "" : "");
                    w.WriteEndArray();
                    w.WriteEndObject();
                    w.WriteNumber("type", o.Kind);
                    w.WriteString("comment", o.Comment ?? "");
                    w.WriteEndObject();
                }
                w.WriteEndArray();
                w.WriteStartArray("Animations"); w.WriteEndArray();
                w.WriteString("Name", Name);
                w.WriteStartObject("Title"); w.WriteString("main", "SNES event VM (PrKit/Events)"); w.WriteString("sub", ""); w.WriteEndObject();
                w.WriteEndObject();
            }
            return Encoding.UTF8.GetString(ms.ToArray());
        }

        // one line per op, for logs
        public string Dump()
        {
            var sb = new StringBuilder();
            foreach (var o in main) sb.Append(o.Mnemonic).Append(o.I.Length > 0 ? "[" + string.Join(",", o.I) + "]" : "")
                .Append(o.S.Length > 0 ? "[" + string.Join(",", o.S) + "]" : "").Append("; ");
            return sb.ToString();
        }
    }
}
