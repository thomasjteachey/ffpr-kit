using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;

namespace PrKit
{
    // The battle ledger's game-free parts: a row, the ring that keeps the newest rows, and their CSV form.
    // BattleLedger.cs fills them from the game's battle hooks; PrKit.Tests runs these without a game.

    // One line of the ledger. Kind says what it records:
    //   battle  a battle began or ended (Result: start / end; Text: who is in it, or how it ended)
    //   act     an action started executing (who, which command and ability, on whom)
    //   hit     one damage / healing / miss popup, i.e. one resolved hit on one target
    //   status  a unit's statuses changed with no hit row to carry the change
    //   a mod's own kind (BattleLedger.Record)
    // A number the game didn't give stays null and its CSV cell stays empty.
    public sealed class LedgerEntry
    {
        public long Seq;
        public DateTime Time;
        public int Frame;
        public int Battle;              // the nth battle of this session (0: outside one)
        public int? Party;              // the monster party (formation) id
        public string Kind = "";
        public string Source = "";      // how a hit found its attacker: function / act / "" (none: a status tick)
        public string AtkSide = "";     // P / E
        public int? AtkId;              // a character's id, a monster's id
        public int? AtkSlot;            // an enemy's unique id in the formation
        public string Atk = "";
        public int? Command, Ability, AbilityType, Element, Power, Accuracy, Hits, Item;
        public string TgtSide = "";
        public int? TgtId, TgtSlot;
        public string Tgt = "";
        public string Result = "";      // hit / crit / miss / heal (hit rows); start / end (battle rows)
        public string HitType = "";     // the game's own hit type, when the popup carried one
        public int? Value;              // the number the popup was given
        public string ValueKind = "";   // hp / mp
        public int? HpBefore, HpAfter, HpMax;
        public string StAdded = "", StRemoved = "";
        public string Flags = "";
        public string Text = "";
        public Dictionary<string, string> Notes;   // a mod's columns and notes (BattleLedger.Note)

        public void Note(string key, string value)
        {
            if (string.IsNullOrEmpty(key)) return;
            (Notes ??= new Dictionary<string, string>())[key] = value ?? "";
        }
    }

    // The newest `capacity` rows, oldest first. Add numbers each row (Seq: 1, 2, ... over the whole session).
    public sealed class LedgerRing
    {
        readonly LedgerEntry[] items;
        int start, count;
        long total;

        public LedgerRing(int capacity)
        {
            if (capacity < 1) throw new ArgumentOutOfRangeException(nameof(capacity));
            items = new LedgerEntry[capacity];
        }

        public int Capacity => items.Length;
        public int Count { get { lock (items) return count; } }
        public long Total { get { lock (items) return total; } }   // rows ever added

        public LedgerEntry Add(LedgerEntry entry)
        {
            if (entry == null) throw new ArgumentNullException(nameof(entry));
            lock (items)
            {
                entry.Seq = ++total;
                if (count < items.Length) items[(start + count++) % items.Length] = entry;
                else
                {
                    items[start] = entry;
                    start = (start + 1) % items.Length;
                }
            }
            return entry;
        }

        public LedgerEntry Last
        {
            get { lock (items) return count == 0 ? null : items[(start + count - 1) % items.Length]; }
        }

        // the newest `max` rows, oldest first
        public LedgerEntry[] Snapshot(int max = int.MaxValue)
        {
            lock (items)
            {
                int n = Math.Max(0, Math.Min(count, max));
                var result = new LedgerEntry[n];
                for (int i = 0; i < n; i++) result[i] = items[(start + count - n + i) % items.Length];
                return result;
            }
        }

        // rows numbered above `seq`, oldest first (the CSV file's writer asks for what it hasn't written)
        public LedgerEntry[] Since(long seq)
        {
            lock (items)
            {
                long oldest = total - count + 1;
                int skip = (int)Math.Max(0, Math.Min(count, seq - oldest + 1));
                var result = new LedgerEntry[count - skip];
                for (int i = 0; i < result.Length; i++) result[i] = items[(start + skip + i) % items.Length];
                return result;
            }
        }

        public void Clear()
        {
            lock (items)
            {
                Array.Clear(items, 0, items.Length);
                start = count = 0;
            }
        }
    }

    // The ledger as CSV (RFC 4180): the fixed columns, then the columns mods declared (BattleLedger.Column), then
    // "notes" with every other note as key=value pairs.
    public static class LedgerCsv
    {
        public static readonly string[] FixedColumns =
        {
            "seq", "time", "frame", "battle", "party", "kind", "src",
            "atk_side", "atk_id", "atk_slot", "atk", "command", "ability", "ability_type", "element", "power", "accuracy",
            "hits", "item", "tgt_side", "tgt_id", "tgt_slot", "tgt", "result", "hit_type", "value", "value_kind",
            "tgt_hp_before", "tgt_hp_after", "tgt_hp_max", "st_added", "st_removed", "flags", "text",
        };
        public const string NotesColumn = "notes";

        // A cell: quoted when it holds a comma, a quote, a line break or outer spaces. Text a player or a mod wrote
        // that a spreadsheet would run as a formula (=, +, -, @ first) gets a leading apostrophe.
        public static string Escape(string value, bool text = true)
        {
            if (string.IsNullOrEmpty(value)) return "";
            if (text && "=+-@\t\r".IndexOf(value[0]) >= 0) value = "'" + value;
            bool quote = value.IndexOfAny(new[] { ',', '"', '\n', '\r' }) >= 0 || value[0] == ' ' || value[value.Length - 1] == ' ';
            return quote ? "\"" + value.Replace("\"", "\"\"") + "\"" : value;
        }

        public static string Header(IReadOnlyList<string> extra = null)
        {
            var sb = new StringBuilder(string.Join(",", FixedColumns));
            if (extra != null) foreach (var column in extra) sb.Append(',').Append(Escape(column));
            return sb.Append(',').Append(NotesColumn).ToString();
        }

        public static string Row(LedgerEntry e, IReadOnlyList<string> extra = null)
        {
            var sb = new StringBuilder(160);
            void N(long? v) { if (v.HasValue) sb.Append(v.Value.ToString(CultureInfo.InvariantCulture)); sb.Append(','); }
            void S(string v) => sb.Append(Escape(v)).Append(',');
            N(e.Seq);
            sb.Append(e.Time.ToString("yyyy-MM-dd'T'HH:mm:ss.fff", CultureInfo.InvariantCulture)).Append(',');
            N(e.Frame); N(e.Battle); N(e.Party); S(e.Kind); S(e.Source);
            S(e.AtkSide); N(e.AtkId); N(e.AtkSlot); S(e.Atk);
            N(e.Command); N(e.Ability); N(e.AbilityType); N(e.Element); N(e.Power); N(e.Accuracy); N(e.Hits); N(e.Item);
            S(e.TgtSide); N(e.TgtId); N(e.TgtSlot); S(e.Tgt);
            S(e.Result); S(e.HitType); N(e.Value); S(e.ValueKind);
            N(e.HpBefore); N(e.HpAfter); N(e.HpMax); S(e.StAdded); S(e.StRemoved); S(e.Flags); S(e.Text);
            if (extra != null)
                foreach (var column in extra)
                    S(e.Notes != null && e.Notes.TryGetValue(column, out var v) ? v : "");
            sb.Append(Escape(OtherNotes(e, extra)));
            return sb.ToString();
        }

        static string OtherNotes(LedgerEntry e, IReadOnlyList<string> extra)
        {
            if (e.Notes == null || e.Notes.Count == 0) return "";
            var parts = new List<string>();
            foreach (var kv in e.Notes)
            {
                bool declared = false;
                if (extra != null) for (int i = 0; i < extra.Count && !declared; i++) declared = extra[i] == kv.Key;
                if (!declared) parts.Add(kv.Key + "=" + kv.Value);
            }
            return string.Join("; ", parts);
        }

        public static void Write(TextWriter writer, IEnumerable<LedgerEntry> rows, IReadOnlyList<string> extra = null)
        {
            writer.Write(Header(extra));
            writer.Write("\r\n");
            foreach (var row in rows)
            {
                writer.Write(Row(row, extra));
                writer.Write("\r\n");
            }
        }

        public static string Text(IEnumerable<LedgerEntry> rows, IReadOnlyList<string> extra = null)
        {
            var writer = new StringWriter(CultureInfo.InvariantCulture);
            Write(writer, rows, extra);
            return writer.ToString();
        }
    }
}
