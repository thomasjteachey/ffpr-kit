#if PRKIT_PORTS
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using Last.Battle;

namespace PrKit
{
    // Rows of the game's tables and texts that follow the story: an SNES mod's code often asks an event switch before it
    // reads a number, and the Pixel Remaster keeps such numbers in a table (a command's ability, what a random draw holds, the
    // highest level). A port's combat.json lists them under "switch_rows":
    //   [{"about": "..", "choices": [{"when": 230, "rows": {"<table>": ["<csv line>", ..]}, "texts": {"<key>": ".."}}, ..],
    //     "else": {"rows": .., "texts": ..}}, ..]
    // Of each entry the first choice whose switch is set counts, else the last part; "unless" is a switch that must be clear.
    // The lines are whole rows in the table's own columns (tools/switch_rows.py writes both sides), set through LiveData when
    // the choice changes, never inside a battle. Harness: `switchrows`.
    public static class SwitchRows
    {
        public const string Setting = "switch_rows";

        sealed class Choice
        {
            public int When = -1, Unless = -1;
            public Dictionary<string, List<string>> Rows = new Dictionary<string, List<string>>();
            public Dictionary<string, string> Texts = new Dictionary<string, string>();
            public bool Holds(Func<int, bool> on) => (When < 0 || on(When)) && (Unless < 0 || !on(Unless));
            public override string ToString() => (When < 0 ? "" : $"{When:X2} ") + (Unless < 0 ? "" : $"not {Unless:X2} ");
        }

        sealed class Entry
        {
            public string About;
            public List<Choice> Choices = new List<Choice>();
            public int Now = -1;
        }

        static readonly PortRule rule = new PortRule("switch rows", Setting);
        static readonly List<Entry> entries = new List<Entry>();
        static bool on;

        public static string State => rule.State;

        public static void Start() => rule.Start(() =>
        {
            if (CombatRules.PortSetting(Setting) is not { ValueKind: JsonValueKind.Array } list) return $"{Setting} is no list";
            entries.Clear();
            foreach (var e in list.EnumerateArray())
            {
                var entry = new Entry { About = e.TryGetProperty("about", out var a) ? a.GetString() : "" };
                if (e.TryGetProperty("choices", out var choices)) entry.Choices.AddRange(choices.EnumerateArray().Select(Read));
                entry.Choices.Add(e.TryGetProperty("else", out var rest) ? Read(rest) : new Choice());
                entries.Add(entry);
            }
            on = true;
            Harness.Register("switchrows", _ => Report(), "switchrows: the port's rows that follow an event switch, and which hold now");
            return null;
        });

        static Choice Read(JsonElement e)
        {
            var c = new Choice();
            if (e.TryGetProperty("when", out var w)) c.When = w.GetInt32();
            if (e.TryGetProperty("unless", out var u)) c.Unless = u.GetInt32();
            if (e.TryGetProperty("rows", out var rows))
                foreach (var t in rows.EnumerateObject()) c.Rows[t.Name] = t.Value.EnumerateArray().Select(x => x.GetString()).ToList();
            if (e.TryGetProperty("texts", out var texts))
                foreach (var t in texts.EnumerateObject()) c.Texts[t.Name] = t.Value.GetString();
            return c;
        }

        // which part of an entry holds: the first choice whose switches say so (the last one asks for none)
        static int Pick(Entry e, Func<int, bool> bit)
        {
            int i = e.Choices.FindIndex(c => c.Holds(bit));
            return i < 0 ? e.Choices.Count - 1 : i;
        }

        // every frame, from the plugin's runner; a battle keeps the rows it began with
        public static void Update()
        {
            if (!on || !Master.Ready || BattlePlugManager.Instance()?.IsBattle() == true) return;
            var state = Events.SnesEventRunner.State;
            foreach (var e in entries)
            {
                int pick = Pick(e, b => state?.Bit(b) == true);
                if (pick == e.Now) continue;
                e.Now = pick;
                var c = e.Choices[pick];
                var done = new LiveData.Result();
                foreach (var (table, lines) in c.Rows) LiveData.SetRows(table, lines, ref done);
                LiveData.SetTexts(c.Texts, ref done);
                Kit.Info($"[switch rows] {e.About}: {(pick == e.Choices.Count - 1 ? "the plain ones" : "switch " + c)}: {done}");
            }
        }

        static string Report() => "switchrows: " + State + string.Concat(entries.Select(e =>
            $"; {e.About}: {(e.Now < 0 ? "not set yet" : e.Now == e.Choices.Count - 1 ? "plain" : e.Choices[e.Now].ToString().Trim())}"));
    }
}
#endif
