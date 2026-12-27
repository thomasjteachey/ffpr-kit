using System;
using System.Collections.Generic;
using System.Linq;
using PrKit.Events;

// PrKit/Events/PortChecks.cs: what Track says of a randomizer's reward places, without the game.
static class TrackChecks
{
    static void Eq<T>(T want, T got, string what)
    {
        if (!EqualityComparer<T>.Default.Equals(want, got)) throw new Exception($"{what}: want {want}, got {got}");
    }

    // two checks in one place (the mod names one), one elsewhere, one whose place isn't known; rewards of every kind
    const string Json = """
        {"key_items": [{"key": null, "text": "Tower Key", "content": 500, "locks": [{"key": "T", "text": "Tower"}]}],
         "checks": [
          {"slot": 7, "place": null, "place_text": "", "name": "The girl's gift", "reward": null, "reward_text": "9000 gil", "kind": "gil", "marks": []},
          {"slot": 3, "place": "S", "place_text": "Shrine", "name": null, "reward": "JOB", "reward_text": "Ranger", "kind": "job", "marks": [[63, 1]]},
          {"slot": 2, "place": "S", "place_text": "Shrine", "name": "Old Bird", "reward": null, "reward_text": "Excalibur", "kind": "item", "marks": [[40, 0], [41, 1]]},
          {"slot": 5, "place": "S", "place_text": "Shrine", "reward": null, "reward_text": "Control (+2 more)", "kind": "ability"},
          {"slot": 9, "place": "T", "place_text": "Tower", "reward": null, "reward_text": "Meteor", "kind": "spell", "marks": [[70, 1]]}],
         "copies": [200],
         "worlds": [{"name": "World 1", "pr_map": 1, "key_items": ["Tower Key"]}]}
        """;
    static readonly string[] Rewards = { "9000 gil", "gil", "Ranger", "Excalibur", "Control", "more", "Meteor" };

    static PortChecks Data(bool whole, HashSet<int> bits, params int[] taken)
    {
        var p = PortChecks.Parse(Json);
        p.Bit = bits.Contains;
        p.Record = new TrackRecord { Whole = whole };
        p.Record.Taken.UnionWith(taken);
        return p;
    }

    static readonly HashSet<int> Start = new HashSet<int> { 40 };     // bit 40 is set until check 2 is taken

    static string Page(PortChecks p) => string.Join("\n", p.CheckRows().Select(r => r.Header ? "# " + r.Label : (r.Dim ? "- " : "") + r.Label + (r.Value != "" ? " = " + r.Value : "")));

    // a multiworld's view: each place by its address, a chest by its treasure flags; no page lists the chests
    public static void Chests()
    {
        var p = PortChecks.Parse("""
            {"checks": [{"slot": 1, "address": 12647090, "flags": []}, {"slot": 2, "address": 12647092, "flags": [7]}],
             "chests": [{"chest": 0, "address": 13710866, "flags": [4], "place_text": "Cave"}, {"chest": 1, "address": 13710870, "flags": [5, 6]}]}
            """);
        p.Record = new TrackRecord { Whole = true };
        var flags = new HashSet<int> { 6 };
        p.Flag = flags.Contains;
        Eq("12647090,12647092", string.Join(",", p.Checks.Select(c => c.Address)), "the checks' addresses");
        Eq("13710866 False, 13710870 True", string.Join(", ", p.Chests.Select(c => $"{c.Address} {p.Opened(c)}")), "the chests");
        Eq(false, p.Taken(p.Checks[1]), "a check the game keeps in a chest, unopened");
        flags.Add(7);
        Eq(true, p.Taken(p.Checks[1]), "and opened");
        Eq(3, p.CheckRows().Count, "rows: a header and two checks");
        Eq(0, Data(true, Start).Chests.Count, "a port from before the chests were listed");
    }

    public static void Hidden()
    {
        // a new game, and a save from before the record: neither names a reward, in a row's text or its help
        foreach (bool whole in new[] { true, false })
            foreach (var r in Data(whole, Start).CheckRows())
                foreach (var word in Rewards)
                    if ((r.Label + "|" + r.Value + "|" + r.Help).Contains(word)) throw new Exception($"{word} is told by the row {r.Label} = {r.Value} ({r.Help})");
        string Text(string page) => page.Replace(", no rule", "").Replace(" = no rule", "");      // this data has no rules (Ways has)
        Eq("# Shrine\nCheck 2\nOld Bird\nCheck 3\n# Tower\nCheck 1\n# Elsewhere\nThe girl's gift", Text(Page(Data(true, Start))), "a new game");
        Eq("# Shrine\nCheck 2\nOld Bird\nCheck 3 = ?\n# Tower\nCheck 1\n# Elsewhere\nThe girl's gift = ?", Text(Page(Data(false, Start))), "an older save");
        Eq("# Shrine\nCheck 2\n- Old Bird = Excalibur\nCheck 3\n# Tower\nCheck 1\n# Elsewhere\n- The girl's gift = 9000 gil", Text(Page(Data(true, Start, 2, 7))), "two taken");
        // another seed: the same names over other rewards
        var other = PortChecks.Parse(Json.Replace("Excalibur", "Ranger").Replace("9000 gil", "Meteor").Replace("\"kind\": \"job\"", "\"kind\": \"gil\""));
        Eq(string.Join(",", Data(true, Start).Checks.Select(c => c.Name)), string.Join(",", other.Checks.Select(c => c.Name)), "the names in another seed");
    }

    public static void Taken()
    {
        string Say(PortChecks p) => string.Join(" ", p.Checks.OrderBy(c => c.Slot).Select(c => c.Slot + (p.Taken(c) switch { true => "+", false => "-", _ => "?" }) + (p.MayShowReward(c) ? "!" : "")));
        Eq("2- 3- 5- 7- 9-", Say(Data(true, Start)), "a new game: every check not yet");
        Eq("2- 3- 5+! 7- 9-", Say(Data(true, Start, 5)), "one in the record");
        Eq("2- 3- 5? 7? 9-", Say(Data(false, Start)), "an older save: only the checks with a bit of their own can say not yet");
        Eq("2+! 3+! 5? 7? 9-", Say(Data(false, new HashSet<int> { 63 })), "an older save: a bit set, a bit cleared");
        Eq("2+! 3- 5? 7+! 9-", Say(Data(false, new HashSet<int> { 40, 41 }, 7)), "an older save played on: the record adds to it");
        // the event VM's rewards: a check's own event, the same again, a copy of its reward elsewhere, no such check
        var p = Data(true, Start);
        Eq(null, p.Give(3, 200), "a copy of check 3's reward");
        Eq(false, p.Taken(p.BySlot(3)), "it takes no check");
        Eq(3, p.Give(3, 100)?.Slot, "its own event");
        Eq(null, p.Give(3, 100), "only once");
        Eq(null, p.Give(99, 100), "no such check");
        Eq("2- 3+! 5- 7- 9-", Say(p), "one given");
    }

    // three worlds (bits 200 and 201 open the last two), a rule for most checks, two weapons that share two seals
    const string Rules = """
        {"key_items": [{"id": 1, "text": "Tower Key", "content": 500, "bits": [90]}, {"id": 2, "text": "Stone", "content": 501, "bits": [91]},
                       {"id": 3, "text": "Radar", "content": 502, "bits": [92]},
                       {"id": 8, "text": "First Seal", "content": 508, "bits": [98]}, {"id": 9, "text": "Second Seal", "content": 509, "bits": [99]}],
         "checks": [
          {"slot": 1, "place_text": "A", "name": "Free", "reward_text": "GOLD", "needs": [], "worlds": [1]},
          {"slot": 2, "place_text": "A", "name": "Tower", "reward_text": "GOLD", "needs": [1], "worlds": [1]},
          {"slot": 3, "place_text": "B", "name": "Second world", "reward_text": "GOLD", "needs": [], "worlds": [2]},
          {"slot": 4, "place_text": "B", "name": "Third world", "reward_text": "GOLD", "needs": [1, 3], "worlds": [3]},
          {"slot": 5, "place_text": "C", "name": "Townsman", "reward_text": "GOLD", "needs": null, "worlds": [1, 3]},
          {"slot": 6, "place_text": "C", "name": "Far townsman", "reward_text": "GOLD", "needs": null, "worlds": [2, 3]},
          {"slot": 7, "place_text": "D", "name": "Weapon 1", "reward_text": "GOLD", "needs": [], "worlds": [2, 3], "marks": [[60, 1]]},
          {"slot": 8, "place_text": "D", "name": "Weapon 2", "reward_text": "GOLD", "needs": [], "worlds": [2, 3]}],
         "shares": [{"slots": [7, 8], "items": [8, 9], "each": 1, "first": "a Seal", "next": "another Seal"}],
         "worlds": [{"name": "World 1", "pr_map": 1}, {"name": "World 2", "pr_map": 2, "open": 200, "needs": [2]},
                    {"name": "World 3", "pr_map": 3, "open": 201, "needs": [2, 3], "then": "beat the boss in World 2"}]}
        """;

    static PortChecks Ruled(int[] bits, int[] taken = null, string json = Rules, params int[] held)
    {
        var p = PortChecks.Parse(json);
        p.Bit = bits.Contains;
        p.Holds = held.Contains;
        p.Record = new TrackRecord { Whole = true };
        p.Record.Taken.UnionWith(taken ?? Array.Empty<int>());
        return p;
    }

    static string Ways(PortChecks p) => string.Join("; ", p.Checks.Select(c => p.Taken(c) == true ? "taken" : PortChecks.WayText(p.WayTo(c))));
    static string Help(PortChecks p, int slot) => p.WayHelp(p.BySlot(slot), p.WayTo(p.BySlot(slot)));

    public static void Reachable()
    {
        const string shut = "in reach; needs Tower Key; needs Stone; needs Tower Key and 2 more; no rule; needs Stone; needs Stone and 1 more; needs Stone and 1 more";
        Eq(shut, Ways(Ruled(Array.Empty<int>())), "a new game with the worlds locked");
        Eq(shut.Replace("needs Tower Key;", "in reach;").Replace("needs Tower Key and 2 more", "needs Stone and 1 more"), Ways(Ruled(new[] { 90 })), "the Tower Key's own bit");
        Eq(Ways(Ruled(new[] { 90 })), Ways(Ruled(Array.Empty<int>(), held: 500)), "the same with the item held and no bit (an item found elsewhere)");
        Eq("in reach; needs Tower Key; in reach; needs Tower Key and 1 more; no rule; no rule; needs a Seal; needs a Seal", Ways(Ruled(new[] { 91, 200 })), "World 2 open");
        Eq("in reach; in reach; in reach; World 3 is shut; no rule; no rule; needs a Seal; needs a Seal", Ways(Ruled(new[] { 90, 91, 92, 200 })), "all key items, World 3 still shut");
        Eq("in reach; in reach; in reach; in reach; no rule; no rule; needs a Seal; needs a Seal", Ways(Ruled(new[] { 90, 91, 92, 200, 201 })), "every world open");
        // the seals: one is good for one weapon, a second for the other
        int[] open = { 200, 201 };
        Eq("in reach; in reach", Tail(Ruled(open.Append(98).ToArray())), "a seal");
        Eq("taken; needs another Seal", Tail(Ruled(open.Append(98).ToArray(), new[] { 7 })), "it is used");
        Eq("taken; needs another Seal", Tail(Ruled(open.Append(98).Append(60).ToArray())), "used, as a story bit tells");
        Eq("taken; in reach", Tail(Ruled(open.Append(98).Append(99).ToArray(), new[] { 7 })), "both seals");
        string Tail(PortChecks p) => string.Join("; ", Ways(p).Split("; ").Skip(6));
        // a port without rules says none
        Eq(true, Data(true, Start).Checks.All(c => Data(true, Start).WayTo(c).Reach == Reach.Unknown), "no rules");
    }

    public static void WaysInWords()
    {
        var p = Ruled(Array.Empty<int>());
        Eq("It takes no key item.", Help(p, 1), "a free one");
        Eq("Missing: Tower Key.", Help(p, 2), "a lock");
        Eq("World 2 isn't open yet: get Stone.", Help(p, 3), "a shut world");
        Eq("World 3 isn't open yet: get Stone, Radar, then beat the boss in World 2. Missing there: Tower Key.", Help(p, 4), "a lock in a shut world");
        Eq("The seed's rules don't say what this one takes; it is in World 1 or 3.", Help(p, 5), "no rule");
        Eq("World 2 isn't open yet: get Stone. The seed's rules don't say what this one takes; it is in World 2 or 3.", Help(p, 6), "no rule, both its worlds shut");
        Eq("You have what it takes: Tower Key.", Help(Ruled(new[] { 90 }), 2), "a lock with its key");
        var ends = Rules.Replace("\"then\": \"beat the boss in World 2\"", "\"never\": \"the seed ends in World 2\"").Replace("201, \"needs\": [2, 3]", "201");
        p = Ruled(new[] { 200 }, json: ends);
        Eq("World 3 stays shut", PortChecks.WayText(p.WayTo(p.BySlot(4))), "a world that never opens");
        Eq("World 3 stays shut: the seed ends in World 2.", Help(p, 4), "and why");
        // the In Reach page: only what a rule says can be had, and the count of the rest; no reward anywhere
        string Rows(PortChecks q) => string.Join("\n", q.ReachRows().Select(r => (r.Header ? "# " : "") + r.Label));
        Eq("# A\nFree\nAnd 1 the rules don't tell", Rows(Ruled(Array.Empty<int>())), "In Reach at the start");
        Eq("# A\nTower\n# B\nSecond world\nAnd 2 the rules don't tell", Rows(Ruled(new[] { 90, 200 }, new[] { 1 })), "In Reach later");
        Eq("Nothing the seed's rules know of", Rows(Ruled(Array.Empty<int>(), new[] { 1, 5 })), "In Reach with nothing left");
        foreach (var r in Ruled(Array.Empty<int>(), new[] { 1 }).CheckRows().Concat(p.ReachRows()))
            if ((r.Label + r.Value + r.Help).Contains("GOLD") && r.Label != "Free") throw new Exception("a reward is told: " + r.Label);
    }

    public static void Hints()
    {
        const string json = """
            {"checks": [], "hints": [
              {"lines": [12, 40], "who": "The bartender", "place": "T", "place_text": "Tule", "text": "They say the Tower holds a KEY."},
              {"lines": [7], "keys": ["N1_02", "S7_01"], "who": "A dwarf", "place": null, "place_text": "Dwarves' Kingdom", "text": "They say deserts hold NOTHING."}]}
            """;
        string Rows(PortChecks q) => string.Join("\n", q.HintRows().Select(r => (r.Header ? "# " : "") + r.Label + (r.Value != "" ? " = " + r.Value : "")));
        var p = PortChecks.Parse(json);
        p.Record = new TrackRecord { Whole = true };
        Eq("Hints heard = 0 / 2", Rows(p), "none heard: only their number is told");
        if (p.HintRows().Any(r => r.Help.Contains("KEY") || r.Help.Contains("NOTHING") || r.Help.Contains("dwarf"))) throw new Exception("an unheard hint is told in the help");
        Eq(null, p.Hear(99), "a line that is no hint");
        Eq("The bartender", p.Hear(40)?.Who, "heard, by the second of the lines that say it");
        Eq(null, p.Hear(12), "the same hint again");
        Eq("Hints heard = 1 / 2\n# Tule: The bartender\nThey say the Tower holds a KEY.", Rows(p), "one heard");
        // saved, loaded, and another game's record
        var saved = p.Record.Serialize();
        p.Hear(7);
        Eq("Hints heard = 2 / 2\n# Dwarves' Kingdom: A dwarf\nThey say deserts hold NOTHING.\n# Tule: The bartender\nThey say the Tower holds a KEY.", Rows(p), "both");
        p.Record = TrackRecord.Parse(saved);
        Eq("True False", p.Heard(p.Hints[0]) + " " + p.Heard(p.Hints[1]), "the save has the one heard before it");
        p.Record = new TrackRecord { Whole = true };
        Eq("Hints heard = 0 / 2", Rows(p), "a new game has none");
        Eq(null, p.Hear("N1_01"), "another message of the game's own");
        Eq("A dwarf", p.Hear("S7_01")?.Who, "heard from the game's own people and scripts, by a message of theirs");
        Eq(null, p.Hear(7), "the same hint from the event VM");
        Eq("Hints heard = 1 / 2\n# Dwarves' Kingdom: A dwarf\nThey say deserts hold NOTHING.", Rows(p), "that one heard");
        Eq(0, PortChecks.Parse(Json).Hints.Count, "a seed without hints");
    }

    public static void RecordText()
    {
        var r = new TrackRecord { Whole = true };
        r.Taken.UnionWith(new[] { 96, 2, 7 });
        r.Heard.UnionWith(new[] { 543, 31 });
        var back = TrackRecord.Parse(r.Serialize());
        Eq("True 2 7 96 / 31 543", back.Whole + " " + string.Join(" ", back.Taken) + " / " + string.Join(" ", back.Heard), "read back");
        back = TrackRecord.Parse("track 1\r\nwhole 1\r\nlater words here\r\ntaken 4 x 5\r\n");
        Eq("True 4 5", back.Whole + " " + string.Join(" ", back.Taken), "a later kit's words, and noise");
        foreach (var text in new[] { null, "", "v1;00;00;00", "whole 1" })
            Eq("False 0", TrackRecord.Parse(text).Whole + " " + TrackRecord.Parse(text).Taken.Count, "no record: " + text);
    }

    sealed class QuietHost : ISnesEventHost
    {
        public SnesEventWait Run(SnesEventVm vm, SnesEventInstr ins) => null;
        public int CaseWord(SnesEventVm vm, SnesEventInstr ins) => 0;
    }

    public static void RewardCommand()
    {
        using var dd = System.Text.Json.JsonDocument.Parse("""
            {"game": "t", "bit_count": 256, "ops": {
              "A2": {"name": "bit_set", "prim": "event_bit", "size": 2, "args": [["bit", "b"]]},
              "DE": {"name": "reward", "prim": "unsupported", "size": 2, "args": [["slot", "b"]]},
              "DF": {"name": "tint", "prim": "unsupported", "size": 2, "args": [["slot", "b"]]},
              "C8": {"name": "message", "prim": "message", "size": 2, "args": [["dlg", "b"]]},
              "FF": {"name": "end", "prim": "return", "size": 1, "args": []}}}
            """);
        using var pd = System.Text.Json.JsonDocument.Parse(
            "{\"code\": \"" + Convert.ToBase64String(Convert.FromHexString("DE07A209DF05DE60C82AFF")) + "\", \"events\": [0, 0]}");
        var d = SnesEventDialect.Parse(dd.RootElement);
        var given = new List<int>();
        var said = new List<int>();
        var vm = new SnesEventVm(d, SnesEventPackage.Parse(pd.RootElement), new SnesEventState(d.BitCount, d.WordCount), new QuietHost()) { Rewarded = (slot, at) => { given.Add(slot); given.Add(at); }, Said = said.Add };
        vm.Start(0);
        for (int i = 0; i < 20 && vm.Running; i++) vm.Tick();
        Eq("7 0 96 6", string.Join(" ", given), "the slots given, and where");
        Eq("42", string.Join(" ", said), "the line shown");
    }
}
