using System;
using System.Collections.Generic;
using System.Linq;

namespace PrKit
{
    // One mod's say over another's settings: a randomizer whose seed decides how the run plays, and an options mod installed
    // beside it, so that everyone on that seed plays the same game. Both compile the kit in, so this file is the whole of
    // what the two have to agree on: the names the rules go by (AppDomain data, plain strings and numbers, because each
    // assembly has its own copy of this class) and how their text reads. Neither needs the other's code or name.
    //
    //   the mod whose run it is:  OptionRules.Give(settings, help), again whenever they change; Give(null) takes them back.
    //                             OptionRules.Followed: 0 while no options mod is there that follows rules
    //   the options mod:          OptionRules.Follow(gameplay) as it loads, Poll() once a frame, then Held(key) for a value
    //
    // A setting is the options mod's own key for it, and its value reads as in that mod's config file, or is Player: theirs
    // to choose, as without rules. A gameplay setting the rules don't name is held at the plain game's value, so one added
    // to the options mod later is off under every mod's rules until that mod names it. The player's config file is never
    // written, so their own choices are back as soon as the rules are gone.
    public static class OptionRules
    {
        public const string Player = "player";
        const string RulesKey = "pr.options.rules", VersionKey = "pr.options.rules.version", HelpName = "*";
        const int Version = 1;   // of the text; an options mod that reads more than this raises it

        // --- the mod whose run it is ----------------------------------------------------------------------------------------

        // help: what the options mod says on a row the player can't change
        public static void Give(IEnumerable<KeyValuePair<string, string>> settings, string help = null) =>
            AppDomain.CurrentDomain.SetData(RulesKey, settings == null ? null : Text(settings, help));

        public static int Followed => AppDomain.CurrentDomain.GetData(VersionKey) is int version ? version : 0;

        // "TurnOrder=player;PartyMaxHP=150;*=Set by this seed."
        internal static string Text(IEnumerable<KeyValuePair<string, string>> settings, string help)
        {
            var parts = settings.Select(s => (s.Key, s.Value)).ToList();
            if (!string.IsNullOrEmpty(help)) parts.Add((HelpName, help));
            foreach (var (key, value) in parts)
                if (key.Contains(';') || key.Contains('=') || value.Contains(';'))
                    throw new ArgumentException($"a rule can't hold ';' (or '=' in its name): {key}={value}");
            return string.Join(";", parts.Select(p => p.Key + "=" + p.Value));
        }

        // --- the options mod ------------------------------------------------------------------------------------------------

        static IReadOnlyDictionary<string, string> gameplay = new Dictionary<string, string>();
        static Dictionary<string, string> rules;   // null: none, every setting is the player's
        static string text;

        // goes up with every change of the rules, for what is worked out from them
        public static int Revision { get; private set; }
        public static bool Active => rules != null;
        public static string Help => rules != null && rules.TryGetValue(HelpName, out var help) ? help : "Set by the installed mod.";

        // plain: every setting that changes how a run plays or tells what the game doesn't, with the plain game's value.
        // A setting that isn't here is never held.
        public static void Follow(IReadOnlyDictionary<string, string> plain)
        {
            gameplay = plain;
            AppDomain.CurrentDomain.SetData(VersionKey, Version);
        }

        // once a frame, before anything reads a setting; true when the rules changed
        public static bool Poll()
        {
            var now = AppDomain.CurrentDomain.GetData(RulesKey) as string;
            if (now == text) return false;
            text = now;
            rules = Parse(now);
            Revision++;
            return true;
        }

        internal static Dictionary<string, string> Parse(string from)
        {
            if (from == null) return null;
            var made = new Dictionary<string, string>();
            foreach (var part in from.Split(';', StringSplitOptions.RemoveEmptyEntries))
            {
                int at = part.IndexOf('=');
                if (at > 0) made[part[..at].Trim()] = part[(at + 1)..].Trim();
            }
            return made;
        }

        // the value the rules hold a setting at, or null while it is the player's
        public static string Held(string key)
        {
            if (rules == null || !gameplay.TryGetValue(key, out var plain)) return null;
            return !rules.TryGetValue(key, out var value) ? plain : value == Player ? null : value;
        }

        public static bool Locked(string key) => Held(key) != null;

        // a feature with no setting of its own: on unless the rules hold it off
        public static bool Allows(string key) => Held(key) != "false";

        // for the log and for tests
        public static string Describe()
        {
            if (rules == null) return "no rules: every setting is the player's";
            var free = new List<string>();
            var set = new List<string>();
            foreach (var (key, plain) in gameplay)
                if (Held(key) is not { } value) free.Add(key);
                else if (value != plain) set.Add($"{key}={value}");
            var unknown = rules.Keys.Where(k => k != HelpName && !gameplay.ContainsKey(k)).ToList();
            return $"rules: player's [{string.Join(", ", free)}], set [{string.Join(", ", set)}], " +
                   $"{gameplay.Count - free.Count - set.Count} at the game's own" +
                   (unknown.Count > 0 ? $"; UNKNOWN here [{string.Join(", ", unknown)}]" : "");
        }

        // a test's own rules, as text ("a=1;b=player"), or null for none
        public static void GiveText(string rulesText) => AppDomain.CurrentDomain.SetData(RulesKey, rulesText);
    }
}
