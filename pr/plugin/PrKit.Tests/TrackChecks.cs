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
        Eq("# Shrine\nCheck 2\nOld Bird\nCheck 3\n# Tower\nCheck 1\n# Elsewhere\nThe girl's gift", Page(Data(true, Start)), "a new game");
        Eq("# Shrine\nCheck 2\nOld Bird\nCheck 3 = ?\n# Tower\nCheck 1\n# Elsewhere\nThe girl's gift = ?", Page(Data(false, Start)), "an older save");
        Eq("# Shrine\nCheck 2\n- Old Bird = Excalibur\nCheck 3\n# Tower\nCheck 1\n# Elsewhere\n- The girl's gift = 9000 gil", Page(Data(true, Start, 2, 7)), "two taken");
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

    public static void RecordText()
    {
        var r = new TrackRecord { Whole = true };
        r.Taken.UnionWith(new[] { 96, 2, 7 });
        var back = TrackRecord.Parse(r.Serialize());
        Eq("True 2 7 96", back.Whole + " " + string.Join(" ", back.Taken), "read back");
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
              "FF": {"name": "end", "prim": "return", "size": 1, "args": []}}}
            """);
        using var pd = System.Text.Json.JsonDocument.Parse(
            "{\"code\": \"" + Convert.ToBase64String(Convert.FromHexString("DE07A209DF05DE60FF")) + "\", \"events\": [0, 0]}");
        var d = SnesEventDialect.Parse(dd.RootElement);
        var given = new List<int>();
        var vm = new SnesEventVm(d, SnesEventPackage.Parse(pd.RootElement), new SnesEventState(d.BitCount, d.WordCount), new QuietHost()) { Rewarded = (slot, at) => { given.Add(slot); given.Add(at); } };
        vm.Start(0);
        for (int i = 0; i < 20 && vm.Running; i++) vm.Tick();
        Eq("7 0 96 6", string.Join(" ", given), "the slots given, and where");
    }
}
