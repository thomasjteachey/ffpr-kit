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
        public Op Last => main.Count > 0 ? main[^1] : null;

        // what `add` adds goes before this op of the main code
        public void Before(Op op, Action add)
        {
            int n = main.Count, at = main.IndexOf(op);
            add();
            if (at < 0) return;
            var added = main.GetRange(n, main.Count - n);
            main.RemoveRange(n, added.Count);
            main.InsertRange(at, added);
        }

        public static Op Make(string mnemonic, object[] i = null, string[] s = null, double[] r = null, int kind = 1, string label = "", string comment = "") =>
            new Op { Mnemonic = mnemonic, I = i ?? Array.Empty<object>(), S = s ?? Array.Empty<string>(), R = r ?? Array.Empty<double>(), Kind = kind, Label = label, Comment = comment };

        public void Add(string mnemonic, object[] i = null, string[] s = null, double[] r = null, string comment = "")
        {
            if (!BesideMoves.Contains(mnemonic)) Arrive();
            main.Add(Make(mnemonic, i, s, r, 1, "", comment));
        }

        // the picture shaken for a moment; one more at once goes on with it
        public void Jolt(double seconds)
        {
            if (main.Count > 0 && ReferenceEquals(main[^1], jolted)) main.RemoveAt(main.Count - 1);
            else Add("Shake", new object[] { 1, 1 });
            Add("Wait", r: new[] { seconds });
            Add("Shake", new object[] { 0, 1 });
            jolted = main[^1];
        }
        Op jolted;

        // Ops a scene can run while its people still walk; before any other the walks are waited for (a battle, a map, the
        // scene's end). The same list as the translator's (tools/event_translate.py BESIDE_MOVES).
        static readonly HashSet<string> BesideMoves = new HashSet<string>
        {
            "Nop", "Wait", "Msg", "MsgClose", "MsgFinishWait", "ExecMsg", "Tag", "SetGilTag", "Select", "Jump", "Return",
            "PlaySE", "StopSE", "PlayEnvSe", "StopEnvSe", "PlayBGM", "StopBGM", "PauseBGM", "ReplayBgm", "SetVolume",
            "WaitBgmTiming", "SyncBGM", "SyncSE", "Flash", "ColorFade", "FadeIn", "FadeOut", "Shake", "BackdropColor",
            "SetFlag", "ResetFlag", "Calc", "VariableAssign", "SetRandomValue", "GetItem", "RemoveItem", "RemoveGil",
        };
        const int Tracks = 32;           // Last.Interpreter.Integrator.kPuppetCoreNum
        const int PartyPlace = -1001;    // the party's places from here down, its characters from -1 down
        readonly Dictionary<int, int> tracks = new Dictionary<int, int>();   // entity -> the puppet core it plays on
        readonly HashSet<int> walking = new HashSet<int>();                  // who may still play what nobody waited for

        // the same entity, or a place in the party that may be that character
        static bool MayBe(int a, int b) => a == b || a < 0 && b < 0 && (a <= PartyPlace) != (b <= PartyPlace);

        // the scripts' entity for what the screen shows: it starts where the party stands and moves like a figure. The
        // remaster's own scenes give it the party's steps; without them the party walks off the screen.
        public const int View = 0;

        // who still walks arrives
        void Arrive()
        {
            if (walking.Count == 0) return;
            main.Add(Make("FinishPuppet", comment: "who still walks arrives first"));
            walking.Clear();
        }

        // A puppet block: entity plays `body` (Move, LookAt, Wait, Show, Hide ... as type-2 ops); the main code calls it,
        // and goes on at once when not `wait` (an SNES queue without its wait bit): ExecPuppet's first operand (Call's
        // second one does nothing). Everybody has a track of their own, as SetPuppet fails on one in use, and whoever
        // may still walk arrives before their next order. A waited block waits for everybody.
        // `view`: what the view (entity 0) does meanwhile, on a track of its own
        public void Puppet(int entity, List<Op> body, bool wait, string comment = "", List<Op> view = null)
        {
            var parts = new List<(int Entity, List<Op> Body)>();
            if (body?.Count > 0) parts.Add((entity, body));
            if (view?.Count > 0) parts.Add((View, view));
            if (parts.Count == 0) return;
            foreach (var part in parts) Track(part.Entity);
            string name = $"Puppet_{++puppets:0000}";
            var block = new List<Op> { Make("Nop", kind: 2, label: name) };
            for (int k = 0; k < parts.Count; k++)
                block.Add(Make("SetPuppet", new object[] { tracks[parts[k].Entity], parts[k].Entity, $"@{name}_{k}" }, kind: 2));
            block.Add(Make("ExecPuppet", new object[] { wait ? 0 : 1 }, kind: 2));
            block.Add(Make("Return", kind: 2));
            for (int k = 0; k < parts.Count; k++)
            {
                block.Add(Make("Nop", kind: 2, label: $"{name}_{k}"));
                foreach (var o in parts[k].Body) { o.Kind = 2; block.Add(o); }
                block.Add(Make("Exit", kind: 2));
            }
            blocks.Add((name, block));
            main.Add(Make("Call", new object[] { "@" + name }, comment: comment));
            if (wait) walking.Clear();
            else foreach (var part in parts) walking.Add(part.Entity);
        }

        // the entity's track for its next order: who may still play on it, or be that entity, arrives first
        void Track(int entity)
        {
            foreach (int e in walking)
                if (MayBe(e, entity)) { Arrive(); break; }
            if (!tracks.TryGetValue(entity, out int track)) tracks[entity] = track = tracks.Count % Tracks;
            foreach (int e in walking)
                if (tracks[e] == track) { Arrive(); break; }
        }

        // a puppet block before all that gathered: nobody walks yet there, and who walks at the end still does
        public void First(int entity, List<Op> body)
        {
            var still = new List<int>(walking);
            int n = main.Count;
            walking.Clear();
            Puppet(entity, body, true);
            walking.UnionWith(still);
            if (main.Count == n) return;
            var call = main[n];
            main.RemoveAt(n);
            main.Insert(0, call);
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
            foreach (var o in ops)
            {
                if (!BesideMoves.Contains(o.Mnemonic)) Arrive();
                main.Add(Copy(o));
            }
            if (extra != null)
                foreach (var (label, b) in extra) blocks.Add((tag + label, b.ConvertAll(Copy)));
        }
        int raws;

        // the entities this script's puppet blocks play (the characters and the party's places are negative ids)
        public IEnumerable<int> Puppets
        {
            get
            {
                foreach (var (_, block) in blocks)
                    foreach (var o in block)
                        if (o.Mnemonic == "SetPuppet" && o.I.Length > 1 && o.I[1] is not string) yield return Convert.ToInt32(o.I[1]);
            }
        }

        // does it run this SysCall (its first word)?
        public bool Calls(string command) => main.Exists(o => o.Mnemonic == "SysCall" && o.S.Length > 0 &&
            (o.S[0] ?? "").StartsWith(command, StringComparison.Ordinal));

        public void Clear()
        {
            main.Clear();
            blocks.Clear();
            puppets = 0;
            raws = 0;
            tracks.Clear();
            walking.Clear();
        }

        // the script as the PR's JSON: Main (the ops, then Exit), then each puppet block
        public string ToJson()
        {
            Arrive();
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
