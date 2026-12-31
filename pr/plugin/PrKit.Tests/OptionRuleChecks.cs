using System;
using System.Collections.Generic;
using PrKit;

// One mod's rules for another's settings (OptionRules): what is given, held, left to the player, and gone again.
static class OptionRuleChecks
{
    static void Is(bool ok, string what) { if (!ok) throw new Exception(what); }

    public static void Rules()
    {
        Is(OptionRules.Followed == 0, "nobody follows yet");
        OptionRules.Follow(new Dictionary<string, string> { ["TagIn"] = "false", ["Speed"] = "1", ["Order"] = "false", ["Retry"] = "false" });
        Is(OptionRules.Followed == 1, "followed");
        Is(!OptionRules.Poll() && !OptionRules.Active && !OptionRules.Locked("Speed") && OptionRules.Allows("Retry"), "no rules");

        OptionRules.Give(new Dictionary<string, string> { ["Order"] = OptionRules.Player, ["Speed"] = "1.5", ["Retry"] = "true", ["New"] = "2" }, "Set by this seed: 1=1.");
        Is(OptionRules.Poll() && !OptionRules.Poll(), "one change");
        Is(OptionRules.Held("Order") == null && OptionRules.Held("Speed") == "1.5", "the player's, and a value");
        Is(OptionRules.Held("TagIn") == "false" && OptionRules.Locked("TagIn"), "not named: the plain game's");
        Is(OptionRules.Held("Colour") == null, "not gameplay: never held");
        Is(OptionRules.Allows("Retry") && OptionRules.Help == "Set by this seed: 1=1.", "a feature and the help");
        Is(OptionRules.Describe().Contains("UNKNOWN here [New]"), "a setting this version doesn't have: " + OptionRules.Describe());

        int revision = OptionRules.Revision;
        OptionRules.Give(new Dictionary<string, string>());
        Is(OptionRules.Poll() && OptionRules.Active && OptionRules.Locked("Order") && !OptionRules.Allows("Retry"), "empty rules hold everything");
        OptionRules.Give(null);
        Is(OptionRules.Poll() && !OptionRules.Active && OptionRules.Revision == revision + 2 && OptionRules.Held("Speed") == null, "gone");

        foreach (var (key, value) in new[] { ("a;b", "1"), ("a=b", "1"), ("a", "1;b=2") })
        {
            bool refused = false;
            try { OptionRules.Give(new Dictionary<string, string> { [key] = value }); } catch (ArgumentException) { refused = true; }
            Is(refused, $"{key}={value} would read as something else");
        }
    }
}
