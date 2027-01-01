using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using BepInEx.Configuration;
using HarmonyLib;
using PrKit;
using PrKit.Ff6;
using PrKit.Snes;

// Tiny test runner (as Rules.Tests): each Test() prints PASS/FAIL; exit code = number of failures.
// Only the kit's parts that need no game run here: which PR a process name is, request files,
// feature switches and isolation. The rest is checked in game (kit.py run: [kit]/[check] lines).
static class Program
{
    static int failures, passes;

    static int Main(string[] args)
    {
        if (args.Length == 2 && args[0] == "snesai") return SnesAiFf5Checks.Judge(args[1]);      // tools/romjudge/ai_ff5.py
        if (args.Length == 2 && args[0] == "snesblow") return SnesBlowFf5Checks.Judge(args[1]);  // tools/romjudge/blow_ff5.py
        Test("game from process name", GameNames);
        Test("field choices keep the message beside Select", ChoiceQuestions);
        Test("area music gives a reused track its volume back once", AreaMusic);
        Test("request file parsing", Requests);
        Test("request file is taken once", RequestTakenOnce);
        Test("feature switches and isolation", FeatureSwitches);
        Test("snake_case table to master type name", Pascal);
        Test("art new groups: art.json parsing, keys and the atlas address", ArtNewGroupsPlan);
        Test("whose art shows: a mod's own over an add-on's, a character whole", ArtChecks.Claims);
        Test("event scripts: who walks beside whom", ScriptBuilderChecks.Walks);
        Test("color tables: a picture repainted in another palette", ArtChecks.Grades);
        Test("effect layers in a ramp's colors, by name", ArtChecks.Ramps);
        Test("weapon sprites: the mod's colors and pixels over the game's", ArtChecks.Weapons);
        Test("rooms in a mod's colors: the file", ArtChecks.Rooms);
        Test("the map menu's worlds in a mod's land", ArtChecks.Worlds);
        Test("SNES encounter rules: vanilla", EncountersVanilla);
        Test("SNES esper bonuses", EsperBonuses);
        Test("SNES encounter rules: a mod's own roll and tables", EncountersOwn);
        Test("SNES battle openings: weighted layouts, relics and forced layouts", BattleOpenings);
        Test("monster images: recipe, pixels, thumbnail", MonsterImagesRecipe);
        Test("monster images: files, keys, marker", MonsterImagesWrite);
        Test("monster images: slot-form color tables", MonsterImagesSlots);
        Test("FF V's SNES ATB rules (OriginalAtbRules)", Ff5AtbRules);
        Test("FF V: what stays on after a job or ability change (ReequipRules)", Ff5ReequipRules);
        Test("world map travel speeds (WorldTravelRules)", WorldTravelFactors);
        Test("SNES Suplex: the monsters it misses", SuplexRules);
        Test("ability lists kept in order", AbilityOrders);
        Test("SNES party commands: assignments, an emptied party, the shown order", PartyPlans);
        Test("SNES ATB: fill rates, waits, Jump's air time", AtbRules);
        Test("SNES SwdTech: each mod's gauge + wait against the harness", SwdTechRules);
        Test("SNES ATB: which acts wait", AtbChants);
        Test("SNES ATB: a mod's Speed Balance, Quickfill, time held for actions", AtbOwn);
        Test("SNES status clock on a fake clock: steps, Regen, Poison, Haste", StatusClockTimes);
        Test("SNES status clock: a Stop set early, or again as it runs out, still ends", StatusClockStops);
        Test("SNES status clock: a mod's add filter and step kind (BC's junctions)", StatusClockHooks);
        Test("Track: an untaken check shows its neutral name, never its reward", TrackChecks.Hidden);
        Test("Track: taken by the record, by a story bit, or not known", TrackChecks.Taken);
        Test("Track: in reach, blocked by what, or no rule", TrackChecks.Reachable);
        Test("Track: the way to a check in words, and the In Reach page", TrackChecks.WaysInWords);
        Test("Track: the record's text, and a save without one", TrackChecks.RecordText);
        Test("Track: a hint is shown once it is heard, and kept with the save", TrackChecks.Hints);
        Test("Track: the reward command and the line shown tell the record", TrackChecks.RewardCommand);
        Test("Track: chests by their treasure flags, and every address", TrackChecks.Chests);
        Test("event package: a room's cut objects and moved parts", EventPackageRooms);
        Test("event package: the people a port put in", PeopleChecks.Reads);
        Test("event package: a timed line of several speakers and pages lasts as long as on the SNES", () =>
        {
            string[] said = { "Yes, Elder.", "Where is he?<P>\nAgain!", "" };
            int letters = said.Sum(t => t.Length);
            double all = PrKit.Events.SnesEventPackage.PageSeconds(9, said[0], letters) + 2 * PrKit.Events.SnesEventPackage.PageSeconds(9, said[1], letters);
            Eq("9.00 9", $"{all.ToString("0.00", System.Globalization.CultureInfo.InvariantCulture)} {PrKit.Events.SnesEventPackage.PageSeconds(9, "One.", 4)}", "seconds in all");
        });
        Test("event package: who stands for whoever is away", PeopleChecks.WhoIsAway);
        Test("event actors: what each action takes, together and one after the other", ActorChecks.Times);
        Test("event actors: jumps and turns by the game's numbers", ActorChecks.Numbers);
        Test("event scenes: played for a command, the room back when it is needed", SceneChecks.Plays);
        Test("event tiles: shared gate routine and ambiguous switches", SceneChecks.TileChanges);
        Test("event scenes and vehicles by the story", SceneChecks.ByTheStory);
        Test("event rooms: set up behind the curtain, seen from the first thing to see", SceneChecks.Curtain);
        Test("event rooms: a warp out of the dark lights the room, or leaves that to the curtain", SceneChecks.WarpFromBlack);
        Test("event rooms: a game whose commands each say what they do to the light", SceneChecks.LightByCommand);
        Test("where Teleport returns to on a world map, and its place in the save", WorldReturnSpot);
        Test("event VM: the bits the game clears itself at a step and a map load", EventVmOwnClears);
        Test("event VM: a leap makes the object's next step two cells long", EventVmLeap);
        Test("event VM: an offer, a table by who is fit, amounts, words, a trigger's own writes", EventVmCommands);
        Test("event VM: where 'no' goes on, a lost battle, a black screen, operands by the map", EventVmFf4);
        Test("event VM: tells which events begin", EventVmBegan);
        Test("event package: what the party must ride for a step trigger", EventPackageRiding);
        Test("event package: the way back after a step off a room", EventPackageReturns);
        Test("event package: a battle group's second formation", EventPackageRareBattle);
        Test("event package: the SNES map a door leads to, by its cell and the story", EventPackageLeadsTo);
        Test("seed runs: the clock, its record and how it ends", RunChecks.Clock);
        Test("seed runs: LiveSplit against a stand-in server", RunChecks.LiveSplit);
        Test("seed runs: the tracker's web server and overlay", RunChecks.Tracker);
        Test("seed runs: a run file, and which seed it fits", RunChecks.RaceFiles);
        Test("seed runs: broken, huge and hostile run files", RunChecks.BrokenRaceFiles);
        Test("seed runs: ahead or behind a friend's run", RunChecks.RaceGaps);
        Test("self-tests: found by name, selected", SelfTestsChecks.Discovery);
        Test("self-tests: run on a fake clock (waits, timeouts, errors, fixtures)", SelfTestsChecks.Running);
        Test("battle calcs: base, multipliers, override and clamp in order", BattleCalcPhases);
        Test("spell effects: a mod's list, and one it can't mean", SpellEffectChecks.Reading);
        Test("spell effects: hits, targets, statuses and amounts by the rules", SpellEffectChecks.Math);
        Test("damage increments: the attacker's bonuses summed", SpellEffectChecks.Increments);
        Test("SNES dice: the faces of one number, a pair and three alike", SpellEffectChecks.Dice);
        Test("FF IV: a blow's arithmetic, against the ROM's routine", FightChecks.Blows);
        Test("FF IV: spells, attacks and items, against the ROM's code", SpellChecks.Acts);
        Test("FF IV: the attack on every monster, and a thief's chance", FightChecks.Sweeps);
        Test("FF IV: the attack of what two hands hold", FightChecks.Arms);
        Test("FF IV: consecutive scripted turns with the command menu still open", FightChecks.ScriptedTurns);
        Test("a number that moved in a battle goes back, a level gained stays", FightChecks.Moved);
        Test("SNES morph selectors: revealed slots and valid pairs", SnesMorphSelectors);
        Test("SNES AI: target a member just revealed by the same script", SnesRevealTargets);
        Test("SNES AI: a possession used twice in a turn counts once, with its last victim", SnesOwnCasts);
        Test("SNES AI: a formation change, animation commands, a free cell", SnesFormationChange);
        Test("recorded sounds: once, endless, stopped", RecordedVoices);
        Test("battle phases: first answer, vote, priority order", BattlePhasePolicies);
        Test("SNES AI extra lives: a counter script run ahead at 0 HP", ExtraLives);
        Test("a port's reward rules: multiplied, capped, absent", PortRewardRules);
        Test("seed options: a typed value's spelling", FlagSpelling);
        Test("multiworld: addresses, items by index", MultiworldChecks.Protocol);
        Test("multiworld: the client against a room's server", MultiworldChecks.Client);
        Test("multiworld: what a slot holds, read for a generator", MultiworldChecks.SlotReader);
        Test("multiworld: joining a room by its server and slot", MultiworldChecks.Join);
        Test("multiworld: a port's places (taken, closed, given by the plugin) and a save's record", MultiworldChecks.Room_Places);
        Test("multiworld: a session (offline checks, busy game, older save, goal)", MultiworldChecks.Session);
        Test("multiworld: the web host's room page", MultiworldChecks.WebRoom);
        Test("PR scripts: the view goes with the party", PrScriptChecks.View);
        Test("PR scripts: a block before all that gathered", PrScriptChecks.First);
        Test("battle ledger: the ring keeps the newest rows", LedgerChecks.Ring);
        Test("battle ledger: CSV cells, columns and notes", LedgerChecks.Csv);
        Test("bug report: zip names, the file plan, a log's tail", LedgerChecks.BundlePlan);
        Test("bug report: the zip written and read back", LedgerChecks.BundleZip);
        Test("battle ledger and bug report: config keys, no game needed to bind", LedgerChecks.Config);
        Test("item tables: a port's list, read", ItemTablesRead);
        Test("item tables: the relic readers' arithmetic", RelicArithmetic);
        Test("battle Item list: a twin's count follows its item's", ItemTwins);
        Test("FF V monster scripts: sets, steps and what they leave", SnesAiFf5Checks.Turns);
        Test("FF V monster scripts: berserk, confused, targets, lines, forms", SnesAiFf5Checks.Acts);
        Test("FF V monster scripts: what a monster reacts to, and its fall", SnesAiFf5Checks.Reactions);
        Test("colors: a randomizer's palette rule", ColorChecks.Swaps);
        Test("colors: one change after another, a weapon's", ColorChecks.Chains);
        Test("numbers too long for their places: digits, texts, sizes", WideNumberChecks.Rules);
        Test("one mod's rules for another's settings: given, held, gone again", OptionRuleChecks.Rules);
        Console.WriteLine($"\n{passes} passed, {failures} failed");
        return failures;
    }

    // tools/item_tables.py writes the list, PrKit/Ff6/ItemTables.cs reads it
    static void ItemTablesRead()
    {
        const string json = "[{\"effect\":\"dash\",\"type\":\"A.B\",\"member\":\"M\",\"kind\":\"id\",\"key\":null,"
            + "\"game\":[{\"item_id\":5,\"content_id\":201,\"name\":\"Sprint Shoes\"}],\"mod\":[]},"
            + "{\"effect\":\"breaks\",\"type\":\"A.C\",\"member\":\"L\",\"kind\":\"dict\",\"key\":7,\"game\":[],"
            + "\"mod\":[{\"item_id\":0,\"content_id\":93,\"name\":\"Dirk\"}]}]";
        var list = ItemTables.Read(System.Text.Json.JsonDocument.Parse(json).RootElement);
        Expect(2, list.Count, "tables");
        if (list[0].Effect != "dash" || list[0].TypeName != "A.B" || list[0].Member != "M" || list[0].Key != null
            || list[0].Kind != ItemTableKind.Id) throw new Exception("the first table");
        Expect(5, list[0].Expected[0].ItemId, "the game's item"); Expect(201, list[0].Expected[0].ContentId, "its content");
        Expect(0, list[0].Replacement.Length, "no item with the effect");
        if (list[1].Kind != ItemTableKind.Dict || list[1].Key != 7) throw new Exception("the second table");
        Expect(0, list[1].Replacement[0].ItemId, "an item the list can't name"); Expect(93, list[1].Replacement[0].ContentId, "its content");
        Expect(0, ItemTables.Read(default).Count, "no list");
    }

    static void ItemTwins()
    {
        Expect(3, BattleItemCasts.InStep(3, 3, 3), "nothing used");
        Expect(2, BattleItemCasts.InStep(2, 3, 3), "one queued on the twin");
        Expect(2, BattleItemCasts.InStep(3, 2, 3), "one of the item thrown");
        Expect(1, BattleItemCasts.InStep(2, 2, 3), "one of each");
        Expect(0, BattleItemCasts.InStep(0, 0, 1), "the last one, both ways");
    }

    static void RelicArithmetic()
    {
        Expect(3, RelicMath.HalfCost(5), "half of 5 MP"); Expect(4, RelicMath.HalfCost(8), "half of 8 MP");
        Expect(0, RelicMath.UmaroSet(false, false), "no relic"); Expect(1, RelicMath.UmaroSet(false, true), "the ring");
        Expect(2, RelicMath.UmaroSet(true, false), "the orb"); Expect(3, RelicMath.UmaroSet(true, true), "both");
        // a chance of n in 100, doubled or halved through the roll it is compared with
        for (int n = 0; n <= 50; n++)
        {
            Expect(2 * n, Enumerable.Range(0, 100).Count(r => RelicMath.ScaleRoll(r, 1) < n), $"{n} doubled");
            Expect(n, Enumerable.Range(0, 100).Count(r => RelicMath.ScaleRoll(r, -1) < 2 * n), $"{2 * n} halved");
        }
        Expect(1, RelicMath.RollScale(false, true), "due only"); Expect(-1, RelicMath.RollScale(true, false), "given only");
        Expect(0, RelicMath.RollScale(true, true), "both agree"); Expect(100, RelicMath.ScaleRoll(100, 1), "not that roll");
        Expect(64, RelicMath.HalvedHits(0), "half of 128 in 128"); Expect(74, RelicMath.HalvedHits(20), "54 left of 108");
        Expect(28, RelicMath.DearCritical(0), "the least MP"); Expect(35, RelicMath.DearCritical(255), "the most");
        Expect(128, RelicMath.HalvedHits(128), "never hit"); Expect(59, RelicMath.HalvedHits(-10), "a clumsy one");
    }

    static void PortRewardRules()
    {
        using var doc = System.Text.Json.JsonDocument.Parse(
            "{\"experience\": {\"times\": 4, \"max\": 65535}, \"ability_points\": {\"times\": 2}, \"bad\": 3}");
        var experience = RewardScale.Read(doc.RootElement, "experience");
        Eq(400, experience.Value.Of(100), "four times");
        Eq(65535, experience.Value.Of(40000), "no more than the counter holds");
        Eq(65535, experience.Value.Of(int.MaxValue), "no overflow on the way");
        Eq(0, experience.Value.Of(-5), "a negative total is none");
        Eq(600, RewardScale.Read(doc.RootElement, "ability_points").Value.Of(300), "no cap named: none");
        Eq(false, RewardScale.Read(doc.RootElement, "bad").HasValue, "not a rule");
        Eq(false, RewardScale.Read(doc.RootElement, "gil").HasValue, "none named");
        Eq(false, RewardScale.Read(default, "experience").HasValue, "no rules at all");
    }

    static void FlagSpelling()
    {
        var set = PrKit.Seeds.FlagSet.Load("{\"style\": \"colon\", \"flags\": {\"who\": {\"type\": \"str\"}, "
            + "\"boss\": {\"type\": \"str\", \"choices\": [\"Random\", \"BigOne\"]}, "
            + "\"rate\": {\"type\": \"int\", \"min\": 1, \"max\": 9, \"special\": \"random\"}, \"fast\": {\"type\": \"bool\"}}, "
            + "\"sections\": [{\"title\": \"All\", \"rows\": [{\"kind\": \"flag\", \"flag\": \"who\"}, {\"kind\": \"flag\", \"flag\": \"boss\"}, "
            + "{\"kind\": \"flag\", \"flag\": \"rate\"}, {\"kind\": \"flag\", \"flag\": \"fast\"}]}]}");
        var values = new PrKit.Seeds.FlagValues(set);
        values.Parse("fast rate:RANDOM boss:bigone who:LeNa other:X");
        Eq("who:LeNa boss:BigOne rate:random fast other:X", values.Serialize(), "choices as listed, text as typed");
        values.Parse("\"who:Le Na\"");
        Eq("\"who:Le Na\"", values.Serialize(), "text with a space is quoted");
    }

    static void SnesMorphSelectors()
    {
        // F5 in the first command's operands, then a self-reveal, a masked reveal, an exit, and a truncated command.
        byte[] script = { 0xF0, 0xF5, 0x0E, 0x02, 0xF5, 0x0E, 0x02, 0x00, 0xFE,
            0xF5, 0x0E, 0x00, 0x12, 0xF5, 0x0E, 0x01, 0x08, 0xF5, 0x0E };
        if (PrKit.Ff6.SnesAi.MorphReveals(script, 2) != 0x16) throw new Exception("unexpected reveal mask");
        if (!PrKit.Ff6.SnesAi.IsMorphPair(2, 4, 1, 8) || !PrKit.Ff6.SnesAi.IsMorphPair(0, 16, 3, 1))
            throw new Exception("valid morph was missed");
        if (PrKit.Ff6.SnesAi.IsMorphPair(2, 4, 1, 4) || PrKit.Ff6.SnesAi.IsMorphPair(2, 3, 1, 8))
            throw new Exception("invalid morph was accepted");
    }

    static void SnesRevealTargets()
    {
        var battle = new QuietBattle(3);
        byte[] script = { 0xF5, 0x04, 0x00, 0x08, 0xF1, 0x33, 0xD9, 0xFF };
        var spell = SnesAi.RunMain(SnesAiMonster.FromScript(script), 4, battle).Single(a => a.Op == SnesAiOp.Attack);
        Expect(SnesAi.MaskOf(7), spell.Targets, "the spell targets the member that F5 just revealed");
    }

    static void SnesOwnCasts()
    {
        // Wrexsoul's first turn: event 1F, a possession of a monster of its own side, then one of its default target
        byte[] script = { 0xF7, 0x1F, 0xF1, 0x39, 0xDA, 0xF1, 0x44, 0xDA, 0x0E, 0x0E, 0xFF };
        var acts = SnesAi.RunMain(SnesAiMonster.FromScript(script), 4, new QuietBattle(3));
        var kept = SnesAi.LastOwnCasts(acts, attack => attack == 0xDA).Where(a => a.Op == SnesAiOp.Attack).ToList();
        Eq((3, 0xDA, 0x0E, 0x0E), (kept.Count, kept[0].Attack, kept[1].Attack, kept[2].Attack), "one possession; other attacks keep their repeats");
        Expect(0, kept[0].Targets & 0xFF00, "the last possession's victim is of the party");
        Eq((true, false), (SnesAi.HasEvent(acts, new HashSet<int> { 0x1F }), SnesAi.HasEvent(acts, new HashSet<int> { 0x20 })), "the turn's event");
    }

    static void SnesFormationChange()
    {
        // main script (attack, end), then the counter: at 0 HP it brings in formation 0x1BB (F2), or only plays F5
        byte[] next = { 0xF0, 0x33, 0x33, 0x33, 0xFF, 0xFC, 0x12, 0x00, 0x00, 0xF2, 0x00, 0xBB, 0x01, 0xFF };
        byte[] none = { 0xF0, 0x33, 0x33, 0x33, 0xFF, 0xFC, 0x12, 0x00, 0x00, 0xF5, 0x01, 0x00, 0xFF, 0xFF };
        byte[] inMain = { 0xF2, 0x00, 0xBB, 0x01, 0xFF, 0xFF };
        Eq((true, false, false), (SnesAi.CounterChangesFormation(next), SnesAi.CounterChangesFormation(none),
                                  SnesAi.CounterChangesFormation(inMain)), "only a counter script's F2");
        Eq((1180, 1541, 0), (SnesAi.AnimationAbility(0x00), SnesAi.AnimationAbility(0x07), SnesAi.AnimationAbility(0x0D)),
           "FA's animations by ability row; Kefka's death has none");
        Eq((4, 1, 5, 0), (SnesAi.NearestCell(4, c => true), SnesAi.NearestCell(4, c => c != 4), SnesAi.NearestCell(4, c => c == 5 || c == 9),
                          SnesAi.NearestCell(4, c => false)), "its own cell, else the nearest free one, else none");
    }

    static void RecordedVoices()
    {
        static PrKit.Snes.RecordedSounds.Voice Voice(int loop) => new PrKit.Snes.RecordedSounds.Voice
        {
            Right = 0.5f,
            Clip = new PrKit.Snes.RecordedSounds.Clip { LoopFrom = loop, Samples = new short[] { 10, 100, 20, 200, 30, 300 } },
        };
        static string Play(PrKit.Snes.RecordedSounds.Voice v, int frames)
        {
            var got = new List<string>();
            for (int i = 0; i < frames; i++)
            {
                float left = 0, right = 0;
                bool on = v.Next(1f, ref left, ref right);
                got.Add($"{left:0}/{right:0}" + (on ? "" : "."));
                if (!on) break;
            }
            return string.Join(" ", got);
        }
        Eq("10/50 20/100 30/150.", Play(Voice(-1), 9), "once, the right side at half");
        Eq("10/50 20/100 30/150 20/100 30/150 20/100", Play(Voice(1), 6), "endless from its second frame");
        var stopped = Voice(0);
        stopped.Fade(2);
        Eq("5/25 0/0 0/0.", Play(stopped, 9), "a stop fades out and ends it");
        var clip = new PrKit.Snes.RecordedSounds.Clip { File = "x.pcm", LoopFrom = 1 };
        Eq(4, PrKit.Snes.RecordedSounds.Pcm(new byte[8], clip).Length, "stereo frames");
        try { PrKit.Snes.RecordedSounds.Pcm(new byte[4], clip); throw new Exception("a loop past the end was accepted"); }
        catch (System.IO.InvalidDataException) { }
    }

    // PrKit/Ff6/BattleCalcRules.cs: the phase order BattleCalcs applies to one calculator result
    static void BattleCalcPhases()
    {
        var none = new List<(string, Func<int, int?>)>();
        var noF = new List<(string, Func<int, double?>)>();
        var noO = new List<(string, Func<int, (int, int, int[])?>)>();
        var noC = new List<(string, Func<int, (int, int)?>)>();
        const int Hit = 0, Miss = 2, Recovery = 4;
        var c = PrKit.Ff6.BattleCalcRules.Compose(500, Hit, none, noF, noO, noC);
        Eq(false, c.Changed, "every policy absent: native stands");
        c = PrKit.Ff6.BattleCalcRules.Compose(500, Hit, none,
            new List<(string, Func<int, double?>)> { ("a", v => null), ("b", v => 1.0) }, noO, noC);
        Eq(false, c.Changed, "abstaining and x1 multipliers: native stands");
        // base, then the product rounded once (500 x 1.5 x 0.75 = 562.5 -> 562, half to even), then the clamp
        c = PrKit.Ff6.BattleCalcRules.Compose(400, Hit,
            new List<(string, Func<int, int?>)> { ("high", v => 500), ("low", v => 1) },
            new List<(string, Func<int, double?>)> { ("x1.5", v => v == 500 ? 1.5 : 9), ("x0.75", v => 0.75), ("bad", v => double.NaN) }, noO, noC);
        Eq((true, 562, "high", 1.125), (c.Changed, c.Value, c.Base, c.Factor), "base then one product");
        // a positive hit stays at least 1 and nothing passes 9999 unless a clamp policy says so
        c = PrKit.Ff6.BattleCalcRules.Compose(10, Hit, none, new List<(string, Func<int, double?>)> { ("tiny", v => 0.01) }, noO, noC);
        Eq(1, c.Value, "a landing hit keeps 1");
        c = PrKit.Ff6.BattleCalcRules.Compose(9000, Recovery, none, new List<(string, Func<int, double?>)> { ("big", v => 3) }, noO, noC);
        Eq(9999, c.Value, "capped at 9999");
        PrKit.Ff6.BattleCalcRules.MaxValue = 32000;
        c = PrKit.Ff6.BattleCalcRules.Compose(9000, Hit, none, new List<(string, Func<int, double?>)> { ("big", v => 3) }, noO, noC);
        Eq(27000, c.Value, "a mod's higher limit (HitLimit)");
        PrKit.Ff6.BattleCalcRules.MaxValue = 9999;
        c = PrKit.Ff6.BattleCalcRules.Compose(9000, Hit, none, new List<(string, Func<int, double?>)> { ("big", v => 3) }, noO,
            new List<(string, Func<int, (int, int)?>)> { ("none", v => null), ("mp", v => (0, 999)), ("later", v => (0, 5)) });
        Eq(999, c.Value, "the first clamp answer");
        // a heal inside a hit is negative (a healing weapon, an absorbed element): factors and limits keep its sign
        List<(string, Func<int, double?>)> By(double f) => new List<(string, Func<int, double?>)> { ("f", v => f) };
        c = PrKit.Ff6.BattleCalcRules.Compose(-119, Hit, none, By(1.5), noO, noC);
        Eq((true, -178), (c.Changed, c.Value), "a scaled heal stays a heal");
        Eq(-1, PrKit.Ff6.BattleCalcRules.Compose(-10, Hit, none, By(0.01), noO, noC).Value, "a landing heal keeps 1");
        Eq(-9999, PrKit.Ff6.BattleCalcRules.Compose(-9000, Hit, none, By(3), noO, noC).Value, "a heal capped at 9999");
        Eq(-9999, PrKit.Ff6.BattleCalcRules.Compose(-9000, Hit, none, By(1e9), noO, noC).Value, "a huge heal capped too");
        Eq(-999, PrKit.Ff6.BattleCalcRules.Compose(-9000, Hit, none, By(3), noO,
            new List<(string, Func<int, (int, int)?>)> { ("mp", v => (0, 999)) }).Value, "a clamp answer holds for a heal's size");
        Eq(false, PrKit.Ff6.BattleCalcRules.Compose(-500, Hit, none, noF, noO, noC).Changed, "an untouched heal stands");
        // the override sees the multiplied value; a miss keeps 0; a throwing policy abstains
        int seen = -1;
        var errors = new List<string>();
        c = PrKit.Ff6.BattleCalcRules.Compose(100, Recovery, none, new List<(string, Func<int, double?>)> { ("x2", v => 2) },
            new List<(string, Func<int, (int, int, int[])?>)> { ("throws", v => throw new Exception("x")), ("miss", v => { seen = v; return (0, Miss, null); }), ("never", v => (7, Hit, null)) },
            noC, (n, e) => errors.Add(n));
        Eq((200, 0, Miss, "miss", "throws"), (seen, c.Value, c.HitType, c.Override, string.Join(",", errors)), "override after multipliers");
        c = PrKit.Ff6.BattleCalcRules.Compose(100, Hit, none, noF,
            new List<(string, Func<int, (int, int, int[])?>)> { ("same", v => (100, PrKit.Ff6.BattleCalcRules.Keep, null)) }, noC);
        Eq((false, "same"), (c.Changed, c.Override), "an override that matches the native value writes nothing");
        c = PrKit.Ff6.BattleCalcRules.Compose(100, Hit, none, noF,
            new List<(string, Func<int, (int, int, int[])?>)> { ("ko", v => (v, PrKit.Ff6.BattleCalcRules.Keep, new[] { 1 })) }, noC);
        Eq((true, 100, "1"), (c.Changed, c.Value, string.Join(",", c.AddConditions ?? new int[0])), "an override adding a condition is a change");
    }

    // PrKit/Ff6/SnesAiLives.cs: lives left from a counter script, as an add-on shows them after the HP
    static void ExtraLives()
    {
        // a mod's Yeti (SNES monster 272): at 0 HP it restores itself and counts the death in its own
        // byte ($24); with one death counted, everyone dies like a boss
        byte[] main = { 0xF0, 0xEE, 0xEE, 0xFE, 0xFF };
        byte[] Script(int deaths) => main.Concat(new byte[] { 0xFC, 0x06, 0x36, 0x00, 0xF5, 0x00, 0x00, 0x01, 0xF8, 0x24, 0x81,
            0xFC, 0x0D, 0x24, (byte)deaths, 0xF5, 0x0C, 0x05, 0xFF, 0xFE, 0xFC, 0x05, 0x00, 0x00, 0xF0, 0xEF, 0xFE, 0xFE, 0xFF }).ToArray();
        var b = new QuietBattle();
        var vars = new byte[0x24];
        var yeti = SnesAiMonster.FromScript(Script(1));
        Expect(2, SnesAiLives.Left(yeti, 4, b, vars), "Yeti at the start");
        Expect(0, yeti.Var, "the run-ahead leaves its byte alone");
        yeti.Var = 1;
        Expect(1, SnesAiLives.Left(yeti, 4, b, vars), "Yeti after its first death");
        Expect(4, SnesAiLives.Left(SnesAiMonster.FromScript(Script(3)), 4, b, vars), "three deaths counted");
        // in slot 2 its F5 names slot 0: not itself, so no extra life
        Expect(1, SnesAiLives.Left(SnesAiMonster.FromScript(Script(1)), 6, b, vars), "a restore of another slot");
        // a restore with no end: capped
        byte[] forever = main.Concat(new byte[] { 0xFC, 0x06, 0x36, 0x00, 0xF5, 0x00, 0x00, 0x01, 0xFE, 0xFF }).ToArray();
        Expect(SnesAiLives.Max, SnesAiLives.Left(SnesAiMonster.FromScript(forever), 4, b, vars), "a restore every time");
        Expect(1, SnesAiLives.Left(SnesAiMonster.FromScript(main), 4, b, vars), "no counter section");
    }

    static void Expect(int want, int got, string what)
    {
        if (want != got) throw new Exception($"{what}: {got}, expected {want}");
    }

    // a battle where nothing is known: everyone present, alive, at full HP
    sealed class QuietBattle : ISnesAiBattle
    {
        readonly int hiddenSlot;
        public QuietBattle(int hiddenSlot = -1) => this.hiddenSlot = hiddenSlot;
        public int Rand(int n) => 0;
        public int CharActor(int slot) => slot;
        public bool MonsterPresent(int slot) => slot != hiddenSlot;
        public int TargetableMask() => 0x3F0F;
        public bool Dead(int unit) => false;
        public int Status(int unit, int word) => 0;
        public int Hp(int unit) => 9999;
        public int Mp(int unit) => 999;
        public int Level(int unit) => 30;
        public int WeakElements(int unit) => 0;
        public bool CharPresentFlag(int slot) => true;
        public int BattleTimer() => 0;
        public int MonsterTimer(int unit) => 0;
        public int Formation() => 0;
        public int CharsAlive() => 4;
        public int MonstersAlive() => 6;
        public int MonsterTypesAlive() => 1;
        public int MonstersInBattleMask() => 0x3F;
        public int MonstersAliveMask() => 0x3F;
        public bool GauRecruited() => false;
        public byte BattleVar(int i) => 0;
        public int RetalTarget(int unit) => -1;
        public int RetalCmdTarget(int unit) => -1;
        public int RetalCommand(int unit) => 0;
        public int RetalAttack(int unit) => 0;
        public int RetalItem(int unit) => 0;
        public int RetalElemTarget(int unit) => -1;
        public int RetalElements(int unit) => 0;
        public int RetalFlags(int unit) => 0;
        public int PrevAttacker(int unit) => -1;
        public int TargettingTarget(int unit) => -1;
        public void ClearTargettingTarget(int unit) { }
    }

    static void ChoiceQuestions()
    {
        const string rest = "S9999_999_a_04";
        foreach (string key in new[] { rest, "S9998_999_a_01", "E0077_00_048_c_01", "E0218_00_375_a_01",
                                       "E0474_00_999_a_25", "E0781_00_020_a_01", "S0012_999_a_01" })
            Eq(true, ChoicePrompts.Repeated(key, key, "Select"), key);
        Eq(false, ChoicePrompts.Repeated("intro", rest, "Select"), "two different lines");
        Eq(false, ChoicePrompts.Repeated(rest, rest, "Wait"), "no choice");
        Eq(false, ChoicePrompts.Repeated("story", "story", "Select"), "unrelated dialogue");
    }

    static void Test(string name, Action body)
    {
        try { body(); passes++; Console.WriteLine($"PASS  {name}"); }
        catch (Exception e)
        {
            failures++;
            Console.WriteLine($"FAIL  {name}: {e.Message}");
            for (var inner = e.InnerException; inner != null; inner = inner.InnerException)
                Console.WriteLine($"      because {inner.GetType().Name}: {inner.Message}");
        }
    }

    // PrKit/Ff6/BattlePhaseRules.cs: how targets, cover and Black Belt policies pick one answer
    static void BattlePhasePolicies()
    {
        var errors = new List<string>();
        var first = new List<(int, string, Func<string>)> { (5, "abstain", () => null), (5, "throws", () => throw new Exception("x")), (2, "a", () => "A"), (1, "b", () => "B") };
        Eq(("A", "a", "throws"), (PrKit.Ff6.BattlePhaseRules.First(first, (n, e) => errors.Add(n)) is var r ? (r.Answer, r.By, string.Join(",", errors)) : default), "the first non-null answer; a throw abstains");
        Eq((null, null), PrKit.Ff6.BattlePhaseRules.First(new List<(int, string, Func<string>)> { (0, "n", () => null) }), "all abstain: native");
        var vote = new List<(int, string, Func<bool?>)> { (3, "yes", () => true), (3, "no", () => false), (1, "low", () => true) };
        Eq(((bool?)false, "no"), PrKit.Ff6.BattlePhaseRules.Vote(vote), "a refusal wins at equal priority");
        vote = new List<(int, string, Func<bool?>)> { (3, "no", () => false), (3, "yes", () => true), (1, "low", () => true) };
        Eq(((bool?)false, "no"), PrKit.Ff6.BattlePhaseRules.Vote(vote), "a later yes at equal priority doesn't undo it");
        vote = new List<(int, string, Func<bool?>)> { (3, "skip", () => null), (1, "low", () => true), (1, "low2", () => false) };
        Eq(((bool?)false, "low2"), PrKit.Ff6.BattlePhaseRules.Vote(vote), "the highest priority that answers");
        Eq(((bool?)null, (string)null), PrKit.Ff6.BattlePhaseRules.Vote(new List<(int, string, Func<bool?>)>()), "no policy: native");
        var list = new List<(int Priority, string Name, int Decide)> { (5, "a", 0), (0, "b", 0), (0, "c", 0), (-2, "d", 0) };
        Eq((1, 3, 4, 0), (PrKit.Ff6.BattlePhaseRules.InsertAt(list, 5), PrKit.Ff6.BattlePhaseRules.InsertAt(list, 0),
            PrKit.Ff6.BattlePhaseRules.InsertAt(list, -9), PrKit.Ff6.BattlePhaseRules.InsertAt(list, 9)), "after equal priorities, in order");
    }

    static void Eq<T>(T want, T got, string what)
    {
        if (!EqualityComparer<T>.Default.Equals(want, got)) throw new Exception($"{what}: want {want}, got {got}");
    }

    static void AreaMusic()
    {
        var rules = BgmRules.Load("""{"maps":{"12":{"from":[3],"slot":42}}}""");
        var channels = new BgmChannels { Rules = rules };
        bool Enter(int map, int serial)
        {
            var choice = rules.Resolve(3, 0, map, int.MinValue, channels.PlayingSlot(0), _ => true);
            Eq(3, channels.Play(0, 3, 0, choice), "native track");
            var field = channels.Chans[0];
            bool restore = field.FinishPlay(serial);
            if (field.Ours) field.MutedSerial = serial;
            return restore;
        }
        Eq(false, Enter(12, 71), "area override");
        Eq(false, Enter(12, 71), "override continues");
        Eq(false, channels.Chans[1].FinishPlay(72), "battle channel");
        Eq(true, Enter(13, 71), "same instance after leaving");
        Eq(false, Enter(13, 71), "native volume left alone");
        Eq(false, Enter(12, 71), "back in the area");
        Eq(false, Enter(13, 73), "new instance keeps its fade");
    }

    static void BattleOpenings()
    {
        var rules = new SnesBattleOpeningRules(208, 8, 8, 31, 256, 32, 4, 3);
        const BattleOpeningTypes front = BattleOpeningTypes.Front, back = BattleOpeningTypes.Back,
            pincer = BattleOpeningTypes.Pincer, side = BattleOpeningTypes.Side, preemptive = BattleOpeningTypes.Preemptive;
        const BattleOpeningTypes all = front | back | pincer | side | preemptive;
        void Check(string expected, BattleOpeningTypes allowed, int partyCount, bool guard = false, bool hairpin = false) =>
            Eq(expected, string.Join(",", rules.Weights(allowed, partyCount, guard, hairpin)),
                $"{allowed}, party {partyCount}, guard {guard}, preemptive gear {hairpin}");

        Check("46592,6656,2048,0,2048,7936", all, 4);
        Check("26624,26624,2048,0,2048,7936", all, 4, hairpin: true);
        Check("46592,6656,0,0,0,7936", all, 4, guard: true);
        Check("26624,26624,0,0,0,0", all, 2, guard: true, hairpin: true);
        Check("0,0,2048,0,2048,0", back | pincer | side, 2);
        Check("0,0,2048,0,0,0", back | pincer, 2, guard: true);
        Check("0,0,0,0,2048,0", pincer, 4, guard: true);
        Check("0,0,0,0,0,7936", back | pincer | side, 2, guard: true);
        Check("0,0,0,0,0,7936", side | preemptive, 3, hairpin: true);
        Check("53248,0,0,0,0,0", front, 4, hairpin: true);
        Check("0,1,0,0,0,0", preemptive, 4);
        Check("1,0,0,0,0,0", 0, 4);
    }

    // PrKit/Ff6/PartyPlan.cs (the SNES's 3F and 3C)
    static void PartyPlans()
    {
        var stay = new List<int>();
        List<int>[] P(string text)
        {
            var out_ = new List<int>[3];
            var parts = text.Split('/');
            for (int k = 0; k < 3; k++)
            {
                out_[k] = new List<int>();
                foreach (var id in parts[k].Split(',', StringSplitOptions.RemoveEmptyEntries)) out_[k].Add(int.Parse(id));
            }
            return out_;
        }
        string S(List<int>[] parties) => string.Join("/", new[] { string.Join(",", parties[0]), string.Join(",", parties[1]), string.Join(",", parties[2]) });
        string Go(string from, int active, params (int, int)[] changes) => S(PrKit.Ff6.PartyPlan.Assign(P(from), active, changes, stay));

        Eq("1,2,3//", Go("1,2//", 0, (3, 1)), "a new member goes last");
        Eq("1,2//", Go("1,2//", 0, (2, 1)), "one already there keeps the place");
        Eq("1,2,3,4//", Go("1,2,3,4//", 0, (5, 1)), "a full party takes nobody");
        Eq("1/2/", Go("1,2//", 0, (2, 2)), "to party 2");
        Eq("1//", Go("1,2//", 0, (2, 7)), "SNES party 7: out of the parties");
        Eq("10//", Go("1,2,3,4//", 0, (1, 0), (2, 0), (3, 0), (4, 0), (10, 1)), "everybody out, one in, in one run");
        Eq("", string.Join(",", stay), "nobody left over");

        Eq("1,2//", Go("1,2//", 0, (1, 0), (2, 0)), "a run that empties the party keeps it");
        Eq("1,2", string.Join(",", stay), "as leftovers");
        Eq("7//", Go("1,2//", 0, (7, 1)), "the next one in replaces them");
        Go("1,2//", 0, (1, 0), (2, 0));
        Eq("9,2//", Go("1,2,9//", 0, (9, 1), (2, 1)), "one the game's own join added meanwhile stays, a leftover can come back");
        Go("1,2//", 0, (1, 0), (2, 0));
        Eq("3,4,5//", Go("3,4//", 0, (5, 1)), "a lineup changed by something else has no leftovers");
        Eq("1/2/", Go("1,2//", 0, (1, 2), (2, 2)), "the party on the field never empties by a split either");

        Eq("3,1,2//", S(PrKit.Ff6.PartyPlan.Order(P("1,2,3//"), 0, new[] { 3, 9 })), "3C: those shown first, nobody in or out");
    }

    // PrKit/Ff6/SnesSuplexRules.cs (tests/test_snes_rules.py checks the list against the US ROM)
    static void AbilityOrders()
    {
        Eq(true, AbilityOrder.InOrder(new int?[0]), "an empty list is in order");
        Eq(true, AbilityOrder.InOrder(new int?[] { 142, 155, 159 }), "sorted");
        Eq(false, AbilityOrder.InOrder(new int?[] { 142, 155, 159, 149 }), "one learned at the end");
        Eq(false, AbilityOrder.InOrder(new int?[] { 142, null, 159 }), "an empty place: the player's own order");
        Eq("0,3,1,2", string.Join(",", AbilityOrder.Order(new int?[] { 142, 155, 159, 149 })), "the learned one goes to its place");
        Eq("1,0,2", string.Join(",", AbilityOrder.Order(new int?[] { 7, 5, 7 })), "the same sort id: as they stood");
    }

    static void SuplexRules()
    {
        var v = PrKit.Ff6.SnesSuplexRules.VanillaNoSuplex;
        Eq(159, v.Length, "vanilla's can't-suplex monsters (146 named + 13 unnamed slots)");
        Eq(v.Length, v.Distinct().Count(), "no id twice");
        if (v.Any(id => id < 1 || id > 384)) throw new Exception("an id outside the PR's 1-384 SNES rows");
        var set = new HashSet<int>(v);
        const int suplex = PrKit.Ff6.SnesSuplexRules.SuplexAbility, whisper = 15, ghostTrain = 263, vargas = 260;
        Eq(true, PrKit.Ff6.SnesSuplexRules.Misses(suplex, whisper, set), "Whisper can't be suplexed");
        Eq(true, PrKit.Ff6.SnesSuplexRules.Misses(suplex, vargas, set), "Vargas can't be suplexed");
        Eq(false, PrKit.Ff6.SnesSuplexRules.Misses(suplex, ghostTrain, set), "the Phantom Train can be");
        Eq(false, PrKit.Ff6.SnesSuplexRules.Misses(1, whisper, set), "only Suplex misses (Attack doesn't)");
        Eq(false, PrKit.Ff6.SnesSuplexRules.Misses(suplex, 0, set), "not a monster (a character)");
        Eq(false, PrKit.Ff6.SnesSuplexRules.Misses(suplex, whisper, new HashSet<int>()), "a mod with an empty list");
        Eq(true, PrKit.Ff6.SnesSuplexRules.Misses(200, whisper, set, 200), "a mod's own Suplex ability id");
        Eq(0, PrKit.Ff6.SnesSuplexRules.GameFlag(whisper, set), "the game's own list: Suplex misses Whisper");
        Eq(1, PrKit.Ff6.SnesSuplexRules.GameFlag(ghostTrain, set), "... and may hit the Phantom Train");
        Eq(1, PrKit.Ff6.SnesSuplexRules.GameFlag(whisper, new HashSet<int>()), "... and everyone for a mod with an empty list");
        var copies = PrKit.Ff6.SnesSuplexRules.VanillaNoSuplexCopies;
        Eq(18, copies.Length, "Coliseum copies of can't-suplex monsters");
        if (copies.Any(id => id < 500 || set.Contains(id))) throw new Exception("a copy below 500 or already a regular");
        Eq(177, PrKit.Ff6.SnesSuplexRules.VanillaWithCopies.Length, "regulars + copies");
        Eq(true, PrKit.Ff6.SnesSuplexRules.Misses(suplex, 500, new HashSet<int>(PrKit.Ff6.SnesSuplexRules.VanillaWithCopies)),
           "Suplex misses a flagged monster's Coliseum copy");
    }

    // the porter's room rows (tools/snes_event_common.py FrontEnd.maps): "cut" and "parts"
    static void EventPackageRooms()
    {
        const string json = @"{""code"":"""",""entries"":{},""maps"":{""315"":{""tiles"":[],""npcs"":[],""rooms"":[
            {""id"":7,""name"":""Map_30230"",""dx"":-32,""dy"":52,""copy"":false,""entities"":{},""triggers"":[[""tile"",46,42,9,-1,-1,8]],
             ""cut"":[5,6],""shows"":{""8"":[""sc_wall"",[1327,1628]]},""parts"":[[-32,52,32,0,63,63],[0,0,0,0,31,63]]},
            {""id"":8,""name"":""Map_1"",""dx"":2,""dy"":-3,""copy"":false,""entities"":{},""triggers"":[]}]}}}";
        using var doc = System.Text.Json.JsonDocument.Parse(json);
        var rooms = PrKit.Events.SnesEventPackage.Parse(doc.RootElement).Maps[315].PrRooms;
        void Cell(PrKit.Events.SnesEventPackage.PrRoom r, int x, int y, int px, int py)
        {
            var got = r.Cell(x, y);
            if (got.X != px || got.Y != py) throw new Exception($"SNES ({x},{y}): want ({px},{py}), got ({got.X},{got.Y})");
        }
        Cell(rooms[0], 46, 42, 14, 94);     // the bridge's south half, drawn below the north
        Cell(rooms[0], 15, 46, 15, 46);     // the north half
        Cell(rooms[1], 10, 10, 12, 7);      // one part: the row's own offset
        foreach (var (px, py, x, y) in new[] { (14, 94, 46, 42), (15, 46, 15, 46) })
            if (rooms[0].SnesCell(px, py) != (x, y)) throw new Exception($"PR ({px},{py}): got {rooms[0].SnesCell(px, py)}");
        if (rooms[1].SnesCell(12, 7) != (10, 10)) throw new Exception("one part backwards");
        if (rooms[0].Shows[8].Script != "sc_wall" || !rooms[0].Shows[8].Events.SetEquals(new[] { 1327, 1628 }) || rooms[1].Shows.Count != 0)
            throw new Exception("the scripts that show a room change");
        if (!rooms[0].Cut.SetEquals(new[] { 5, 6 }) || rooms[1].Cut.Count != 0) throw new Exception("cut objects");
    }

    sealed class QuietHost : PrKit.Events.ISnesEventHost
    {
        public PrKit.Events.SnesEventWait Run(PrKit.Events.SnesEventVm vm, PrKit.Events.SnesEventInstr ins) => null;
        public int CaseWord(PrKit.Events.SnesEventVm vm, PrKit.Events.SnesEventInstr ins) => 0;
    }

    // a dialect's step_clears and load_clears (FF V's rows, as tools/ff5_events.py writes them): an event's own party
    // step and its warp clear what the SNES clears there, and a bit set after them stays for the player's next step
    static void EventPackageRareBattle()
    {
        using var doc = System.Text.Json.JsonDocument.Parse("""
            {"code": "", "events": [], "entries": {}, "packs": {"12": {"formation": 449, "party": 450, "rare": {"formation": 450, "party": 451, "odds": 64}},
                       "13": {"formation": 7, "party": 8}, "14": {"formation": 9, "party": null}}}
            """);
        var packs = PrKit.Events.SnesEventPackage.Parse(doc.RootElement).Packs;
        var rng = new Random(5);
        int rare = 0;
        for (int i = 0; i < 4000; i++)
        {
            int party = packs[12].Choose(rng);
            if (party == 451) rare++; else Eq("450", party.ToString(), "the first formation's party");
        }
        Eq("True", (rare > 850 && rare < 1150).ToString(), "one time in four: " + rare);
        Eq("8 -1", $"{packs[13].Choose(rng)} {packs[14].Choose(rng)}", "one formation; no PR party");
    }

    static void EventPackageLeadsTo()
    {
        // map 73: a door to 72, one to 76, a trigger over a door (the event of entry 9 warps to 76 or 80), one to itself
        using var doc = System.Text.Json.JsonDocument.Parse("""
            {"code": "", "events": [], "entries": {"9": {"cases": [[[[43, 1]], 5], [[], 6]]}}, "maps": {},
             "exits": {"73": [[33, 57, 72], [20, 20, 76], [40, 10, -1, 9], [40, 10, 72], [50, 50, 73]], "5": [156, 190]},
             "lands": {"5": [79, 76], "6": [80]}}
            """);
        var p = PrKit.Events.SnesEventPackage.Parse(doc.RootElement);
        string To(int from, (int, int)? at, int ev, params int[] among) =>
            string.Join(",", p.LeadsTo(from, at, among, _ => ev).OrderBy(m => m));
        Eq("72", To(73, (33, 56), 0, 72, 76, 80), "the door beside the cell");
        Eq("76", To(73, (20, 20), 0, 72, 76, 80), "the other door");
        Eq("76", To(73, (40, 10), 5, 72, 76, 80), "the trigger comes before the exit: the event's room among these");
        Eq("80", To(73, (40, 10), 6, 72, 76, 80), "the same door at another point of the story");
        Eq("72", To(73, (40, 10), 0, 72, 76, 80), "no event: the exit");
        Eq("73", To(73, (50, 50), 0, 72, 73), "a door back into the map itself");
        Eq("72,73,76,80", To(73, (1, 1), 0, 72, 73, 76, 80, 90), "no door there: every way out, and the map itself");
        Eq("72,76", To(73, null, 0, 72, 76), "the cell unknown");
        Eq("156", To(5, (0, 0), 0, 156, 210), "a package with maps only");
        Eq("", To(1, null, 0, 72), "no way known");
    }

    static void WorldReturnSpot()
    {
        using var pd = System.Text.Json.JsonDocument.Parse(
            @"{""code"":"""",""entries"":{},""maps"":{},""world_arrivals"":{""0"":[[100,51,1,7],[104,50,1,8]],""1"":[[9,9,12,3]]}}");
        var p = PrKit.Events.SnesEventPackage.Parse(pd.RootElement);
        Eq((1, 7), p.WorldArrival(0, 100, 50), "the point below the door");
        Eq((1, 8), p.WorldArrival(0, 104, 50), "the nearest point");
        Eq(null, p.WorldArrival(1, 100, 50), "none in reach");
        Eq(null, p.WorldArrival(2, 9, 9), "a world without points");
        using var songs = System.Text.Json.JsonDocument.Parse(
            @"{""code"":"""",""entries"":{},""maps"":{},""world_songs"":{""2"":[127,35,63]}}");
        Eq((127, 35, 63), PrKit.Events.SnesEventPackage.Parse(songs.RootElement).WorldSongs[2], "a world map's songs");

        var a = new PrKit.Events.SnesEventState { Left = (1, 9, 8) };
        var b = new PrKit.Events.SnesEventState();
        if (!b.Deserialize(a.Serialize()) || b.Left != (1, 9, 8)) throw new Exception("the world spot was not kept in a save");
        a.Left = null;
        if (!b.Deserialize(a.Serialize()) || b.Left != null) throw new Exception("a save without a world spot kept the old one");
    }

    static void EventVmOwnClears()
    {
        const string rows = @"""queue"":{""first"":-1,""last"":-1,""party_first"":32,""camera"":-1,""npc_first"":0},
            ""byte_actions"":{""first"":0,""last"":111,""obj_shift"":8,""action_mask"":255,""obj_add"":32,
                ""tables"":{""default"":[[],[""move"",0,1],[""move"",1,1],[""move"",2,1],[""move"",3,1],[""pose"",5]]}},
            ""ops"":{""A4"":{""name"":""bit_hi_set"",""flow"":""next"",""cls"":"""",""prim"":""event_bit"",""size"":2,""args"":[[""bit"",""b"",{""add"":256}]]},
                ""E1"":{""name"":""map_cut"",""flow"":""next"",""cls"":"""",""prim"":""warp"",""size"":6,
                    ""args"":[[""map"",""w"",{""mask"":1023}],[""x"",""b"",{""at"":3,""mask"":63}],[""y"",""b"",{""at"":4}]]},
                ""FF"":{""name"":""end"",""flow"":""end"",""cls"":"""",""prim"":""return"",""size"":1,""args"":[]}}}";
        // set 1FC 1FD 1F1 188; the party: a pose, a step up; set 1FD; warp to map 40 (7,8); set 1FC; end
        const string package = @"{""code"":""pPyk/aTxpIgMAaT94SgABwgApPz/"",""entries"":{},""maps"":{}}";
        List<string> Run(string clears)
        {
            using var dd = System.Text.Json.JsonDocument.Parse(@"{""game"":""t"",""bit_count"":1536," + clears + rows);
            using var pd = System.Text.Json.JsonDocument.Parse(package);
            var dialect = PrKit.Events.SnesEventDialect.Parse(dd.RootElement);
            var state = new PrKit.Events.SnesEventState(dialect.BitCount, dialect.WordCount);
            var vm = new PrKit.Events.SnesEventVm(dialect, PrKit.Events.SnesEventPackage.Parse(pd.RootElement), state, new QuietHost());
            vm.Start(0);
            for (int i = 0; i < 100 && vm.Running; i++) vm.Tick();
            if (vm.Running || vm.Error != null) throw new Exception("the event did not end: " + vm.Error);
            var bits = vm.Trace.Lines.Where(l => l.StartsWith("bit ")).Select(l => l.Substring(4)).ToList();
            bits.Add(string.Join(",", new[] { 0x188, 0x1F1, 0x1FC, 0x1FD }.Where(state.Bit).Select(b => b.ToString("X3"))));
            return bits;
        }
        Eq("+1FC +1FD +1F1 +188 -1FC -1FD +1FD -1F1 -1FD +1FC 188,1FC",
           string.Join(" ", Run(@"""step_clears"":[508,509],""load_clears"":[497,509],")), "FF V's clears");
        // a game with none (FF IV, FF VI): every bit stays as the event left it
        Eq("+1FC +1FD +1F1 +188 188,1F1,1FC,1FD", string.Join(" ", Run("")), "no clears");
    }

    // a host that keeps the steps it was given: object, direction, cells
    sealed class StepHost : PrKit.Events.ISnesEventHost
    {
        public readonly List<string> Steps = new List<string>();
        public PrKit.Events.SnesEventWait Run(PrKit.Events.SnesEventVm vm, PrKit.Events.SnesEventInstr ins)
        {
            foreach (var a in ins.Actions ?? Array.Empty<PrKit.Events.SnesEventAction>())
                if (a.Name == "move") Steps.Add($"{ins.Object:X2}:{a.Args[0]}x{a.Args[1]}");
            return null;
        }
        public int CaseWord(PrKit.Events.SnesEventVm vm, PrKit.Events.SnesEventInstr ins) => 0;
    }

    // a leap makes the same object's next step, and only that one, two cells long
    static void EventVmLeap()
    {
        using var dd = System.Text.Json.JsonDocument.Parse(@"{""game"":""t"",""bit_count"":256,
            ""queue"":{""first"":-1,""last"":-1,""party_first"":32,""camera"":-1,""npc_first"":0},
            ""byte_actions"":{""first"":0,""last"":111,""obj_shift"":8,""action_mask"":255,""obj_add"":32,
                ""tables"":{""default"":[[],[""move"",0,1],[""move"",1,1],[""move"",2,1],[""move"",3,1],[""pose"",5],[""leap""]]}},
            ""operand_actions"":{""first"":128,""last"":159,""obj_add"":0},
            ""ops"":{""FF"":{""name"":""end"",""flow"":""end"",""cls"":"""",""prim"":""return"",""size"":1,""args"":[]}}}");
        // the party: leap, up, up; object 1: leap; the party: right; object 1: down, down; the party ends on a leap
        string code = Convert.ToBase64String(Convert.FromHexString("06010181060281038103" + "06FF"));
        using var pd = System.Text.Json.JsonDocument.Parse("{\"code\":\"" + code + "\",\"entries\":{},\"maps\":{}}");
        var dialect = PrKit.Events.SnesEventDialect.Parse(dd.RootElement);
        var host = new StepHost();
        var vm = new PrKit.Events.SnesEventVm(dialect, PrKit.Events.SnesEventPackage.Parse(pd.RootElement),
                                              new PrKit.Events.SnesEventState(dialect.BitCount, dialect.WordCount), host);
        for (int run = 0; run < 2; run++)
        {
            host.Steps.Clear();
            vm.Start(0);
            for (int i = 0; i < 100 && vm.Running; i++) vm.Tick();
            if (vm.Running || vm.Error != null) throw new Exception("the event did not end: " + vm.Error);
            // the second run too: a leap an event ended on is not kept for the next
            Eq("20:0x2 20:0x1 20:1x1 01:2x2 01:2x1", string.Join(" ", host.Steps), "run " + run);
        }
    }

    // a host that answers quantities from a table and records what it was asked to do
    sealed class TableHost : PrKit.Events.ISnesEventHost, PrKit.Events.ISnesEventQuantities
    {
        public readonly Dictionary<string, int> Values = new Dictionary<string, int>();
        public PrKit.Events.SnesEventWait Run(PrKit.Events.SnesEventVm vm, PrKit.Events.SnesEventInstr ins)
        {
            if (ins.Prim == "gil") Values["gil"] += (ins.Name.EndsWith("remove") ? -1 : 1) * ins.Arg("gil");
            return null;
        }
        public int CaseWord(PrKit.Events.SnesEventVm vm, PrKit.Events.SnesEventInstr ins) => 0;
        public int? Quantity(PrKit.Events.SnesEventVm vm, string name) => Values.TryGetValue(name, out int v) ? v : null;
    }

    // event 1 (at 0) calls event 2 (at 4); a trigger's case at 100 runs event 1
    static void EventVmBegan()
    {
        using var dd = System.Text.Json.JsonDocument.Parse("""
            {"game": "t", "bit_count": 256, "word_count": 1, "ops": {
              "CD": {"name": "call", "prim": "call", "size": 3, "args": [["event", "e"]]},
              "FF": {"name": "end", "prim": "return", "size": 1, "args": []}}}
            """);
        using var pd = System.Text.Json.JsonDocument.Parse(
            "{\"code\": \"" + Convert.ToBase64String(Convert.FromHexString("CD0200FFFF")) + "\", \"events\": [0, 0, 4], " +
            "\"entries\": {\"100\": {\"cases\": [[[], 1]]}}}");
        var d = PrKit.Events.SnesEventDialect.Parse(dd.RootElement);
        var vm = new PrKit.Events.SnesEventVm(d, PrKit.Events.SnesEventPackage.Parse(pd.RootElement),
                                              new PrKit.Events.SnesEventState(d.BitCount, d.WordCount), new TableHost());
        var began = new List<int>();
        vm.Began = began.Add;
        vm.Start(100);
        for (int i = 0; i < 20 && vm.Running; i++) vm.Tick();
        Eq("1 2", string.Join(" ", began), "the trigger's event, then the one it calls");
    }

    static void EventVmCommands()
    {
        const string dialect = """
            {"game": "t", "bit_count": 256, "word_count": 1, "ops": {
              "A2": {"name": "bit_set", "prim": "event_bit", "size": 2, "args": [["bit", "b"]]},
              "AD": {"name": "inn", "prim": "offer", "size": 2, "args": [["price", "b"]]},
              "AF": {"name": "gil_add", "prim": "gil", "size": 2, "args": [["gil", "b", {"mask": 127, "mul": 10, "mul_if": [128, 1000]}]]},
              "B1": {"name": "party_gfx", "prim": "word", "size": 2, "args": [["word", "b", {"at": 0, "mask": 0}], ["value", "b"]]},
              "E7": {"name": "by_fit", "prim": "fit_skip", "size": 1, "stride": 2, "fit": [[1, 1], [2, 2], [3, 4], [5, 4]], "args": []},
              "FF": {"name": "end", "prim": "return", "size": 1, "args": []}}}
            """;
        List<string> Run(string code, int at, Dictionary<string, int> values, int[] answers, string more = "")
        {
            using var dd = System.Text.Json.JsonDocument.Parse(dialect);
            using var pd = System.Text.Json.JsonDocument.Parse(
                "{\"code\": \"" + Convert.ToBase64String(Convert.FromHexString(code)) + "\", \"events\": [0, 0]" + more + "}");
            var d = PrKit.Events.SnesEventDialect.Parse(dd.RootElement);
            var host = new TableHost();
            foreach (var kv in values) host.Values[kv.Key] = kv.Value;
            var vm = new PrKit.Events.SnesEventVm(d, PrKit.Events.SnesEventPackage.Parse(pd.RootElement),
                                                  new PrKit.Events.SnesEventState(d.BitCount, d.WordCount), host);
            foreach (int a in answers) vm.Answers.Enqueue(a);
            vm.Start(at);
            for (int i = 0; i < 100 && vm.Running; i++) vm.Tick();
            if (vm.Running || vm.Error != null) throw new Exception("the event did not end: " + vm.Error);
            return vm.Trace.Lines.Where(l => !l.StartsWith("start ") && !l.StartsWith("compare ")).Append("gil=" + (host.Values.TryGetValue("gil", out int g) ? g : 0)).ToList();
        }
        string Text(List<string> l) => string.Join(", ", l);
        const string inn = ", \"pr_ops\": {\"0\": {\"ops\": [], \"offer\": {\"price\": 40, \"ask\": 13, \"paid\": 14, \"poor\": 15}}}";
        var rich = new Dictionary<string, int> { ["gil"] = 40 };
        Eq("line 13, choice 0 of 2, line 14, gil -40, bit +007, end return, gil=0", Text(Run("AD01A207FF", 0, rich, new[] { 0 }, inn)), "an inn: yes");
        Eq("line 13, choice 1 of 2, end answer 1, gil=40", Text(Run("AD01A207FF", 0, rich, new[] { 1 }, inn)), "an inn: no ends the event");
        Eq("line 13, choice 0 of 2, line 15, end 39 gil of 40, gil=39",
           Text(Run("AD01A207FF", 0, new Dictionary<string, int> { ["gil"] = 39 }, new[] { 0 }, inn)), "an inn: too little gil ends it");
        Eq("line 13, choice 0 of 2, line 14, bit +007, end return, gil=40",
           Text(Run("AD01A207FF", 0, rich, new[] { 0 }, inn.Replace("15}", "15, \"free\": true}"))), "an offer the event charges for itself");
        Eq("gil +500, gil +2000, end return, gil=2500", Text(Run("AF32AF82FF", 0, new Dictionary<string, int> { ["gil"] = 0 }, Array.Empty<int>())),
           "an amount in tens, or in thousands with its high bit");
        // a table of (set a bit, ...) by the fit members: characters 3 and 5 share a bit
        string Fit(params int[] who) => Text(Run("E7" + "A201" + "A202" + "A203" + "A204" + "FF", 0, who.ToDictionary(c => "fit:" + c, _ => 1), Array.Empty<int>()));
        Eq("fit 1, bit +001, bit +002, bit +003, bit +004, end return, gil=0", Fit(1), "one member fit: the first entry");
        Eq("fit 4, bit +004, end return, gil=0", Fit(5), "the character who shares a bit");
        Eq("fit 3, bit +003, bit +004, end return, gil=0", Fit(1, 2), "two members");
        Eq("fit 0, bit +001, bit +002, bit +003, bit +004, end return, gil=0", Fit(), "nobody: the first entry");
        // a trigger whose case writes a bit and asks for the word another command keeps
        const string trigger = ", \"entries\": {\"500\": {\"cases\": [[[[\"word:0\", \"==\", [8]]], 0], [[[5, 0]], 1]], \"sets\": [[], [[9, 1]]]}}";
        Eq("entry 0001F4 case 1 -> event 1, bit +009, word 0 8, end return, gil=0", Text(Run("B108FF", 500, new Dictionary<string, int>(), Array.Empty<int>(), trigger)),
           "a trigger's own writes; a word kept");
    }

    // a host whose battles are lost when told so, and whose fades are kept
    sealed class LosingHost : PrKit.Events.ISnesEventHost
    {
        public bool Lose;
        public readonly List<string> Done = new List<string>();
        public PrKit.Events.SnesEventWait Run(PrKit.Events.SnesEventVm vm, PrKit.Events.SnesEventInstr ins)
        {
            Done.Add(ins.Prim == "actor" ? $"{ins.Object}.{ins.Actions[0].Name}" : ins.Name);
            return ins.Prim == "battle" ? new PrKit.Events.SnesEventWait(() => true) { Value = Lose ? 1 : 0 } : null;
        }
        public int CaseWord(PrKit.Events.SnesEventVm vm, PrKit.Events.SnesEventInstr ins) => 0;
    }

    // FF IV's rows, as tools/ff4_events.py writes them
    static void EventVmFf4()
    {
        const string dialect = """
            {"game": "t", "bit_count": 1024, "map_set_keeps": [507], "npc_switches_at_load": true, "party_stays_hidden": true,
             "queue": {"first": -1, "last": -1, "party_first": 12, "camera": -1, "npc_first": 0},
             "byte_actions": {"first": 0, "last": 207, "obj_shift": 4, "action_mask": 15,
                              "tables": {"default": [["move", 0, 1], ["toggle"]], "12": [["hide"], ["show"]]}},
             "ops": {
              "DA": {"name": "fade_toggle", "prim": "fade_toggle", "size": 1, "args": []},
              "EC": {"name": "battle", "prim": "battle", "size": 2, "args": [["pack", "b"]]},
              "F2": {"name": "bit_set", "prim": "event_bit", "size": 2, "args": [["bit", "b"]]},
              "F4": {"name": "npc_bit_set", "prim": "event_bit", "size": 2, "args": [["bit", "b", {"add": 256, "map_set": ["second", 256]}]]},
              "F8": {"name": "ask", "prim": "ask", "size": 2, "no_after": 255, "no_from": 1, "args": [["dlg", "b"]]},
              "FC": {"name": "skip_if", "prim": "skip_if", "size": 3, "lost_ends": true,
                     "args": [["bit", "b", {"at": 1, "mask": 127}], ["set", "b", {"at": 1, "mask": 128, "shift": 7}], ["skip", "b", {"at": 2}]]},
              "FD": {"name": "scene", "prim": "unsupported", "size": 2, "leaves_dark": [1], "leaves_lit": [2], "args": [["scene", "b"]]},
              "FE": {"name": "map", "prim": "warp", "size": 5,
                     "args": [["map", "b", {"at": 1, "plus": [[4, 128, 256]], "means": {"251": 507}}], ["x", "b", {"at": 2, "mask": 63, "whole_if": [1, 251]}],
                              ["y", "b", {"at": 3}], ["fades", "b", {"at": 4, "mask": 32, "shift": 5}]]},
              "FF": {"name": "end", "flow": "end", "prim": "end", "size": 1, "args": []}}}
            """;
        (string Trace, string Done) Run(string code, int map, bool lose, params int[] answers)
        {
            using var dd = System.Text.Json.JsonDocument.Parse(dialect);
            using var pd = System.Text.Json.JsonDocument.Parse(
                "{\"code\": \"" + Convert.ToBase64String(Convert.FromHexString(code)) + "\", \"events\": [0, 0], \"map_sets\": {\"second\": [88, 300], \"second_kept\": [88]}, " +
                "\"maps\": {\"5\": {\"npcs\": [[0, 1, 1, 0, 256], [1, 2, 2, 0, 257]], \"rooms\": []}}}");
            var d = PrKit.Events.SnesEventDialect.Parse(dd.RootElement);
            var host = new LosingHost { Lose = lose };
            var vm = new PrKit.Events.SnesEventVm(d, PrKit.Events.SnesEventPackage.Parse(pd.RootElement),
                                                  new PrKit.Events.SnesEventState(d.BitCount, d.WordCount), host) { SnesMap = map };
            foreach (int a in answers) vm.Answers.Enqueue(a);
            vm.Start(0);
            for (int i = 0; i < 100 && vm.Running; i++) vm.Tick();
            if (vm.Running || vm.Error != null) throw new Exception("the event did not end: " + vm.Error);
            return (string.Join(", ", vm.Trace.Lines.Where(l => !l.StartsWith("start "))), string.Join(" ", host.Done));
        }
        Eq("line 1, choice 0 of 2, bit +009, end end", Run("F801F209FFF208FF", 1, false, 0).Trace, "yes: the next command");
        Eq("line 1, choice 1 of 2, bit +008, end end", Run("F801F209FFF208FF", 1, false, 1).Trace, "no: past the next end");
        Eq("line 1, choice 1 of 2, bit +008, end end", Run("F801FFFF" + "F208FF", 1, false, 1).Trace, "the byte after the command isn't looked at");
        Eq("skip 005 -> 000005, bit +008, end end", Run("FC0502F209F208FF", 1, false).Trace, "a skip while its switch is off");
        Eq("battle 3, result won, bit +001, end end", Run("EC03FC8502F201FF", 1, false).Trace, "a battle won");
        Eq("battle 3, result lost, end the battle was lost", Run("EC03FC8502F201FF", 1, true).Trace, "a battle lost");
        // room 88 has the second bank, room 5 the first; the overworld keeps the last room's
        Eq("bit +201, end end", Run("F401FF", 88, false).Trace, "the second bank");
        Eq("bit +101, end end", Run("F401FF", 5, false).Trace, "the first bank");
        Eq("warp 507 200 9, bit +201, end end", Run("FEFBC80900" + "F401FF", 88, false).Trace, "a world map after a room of the second bank");
        Eq("warp 300 8 9, bit +201, end end", Run("FE2CC80980" + "F401FF", 5, false).Trace, "a room of the other half of the numbers");
        Eq("warp 507 200 9, bit +101, end end", Run("FEFBC80900" + "F401FF", 300, false).Trace, "a world map after one that is in the second bank by its number alone");
        // a black screen: a warp that fades in lights it, any other leaves it as it was
        Eq("fade_out map fade_in fade_out", Run("DAFE05010120DAFF", 5, false).Done, "lit on arrival: the next toggle is a fade out");
        Eq("fade_out map fade_in", Run("DAFE05010100DAFF", 5, false).Done, "black through the warp");
        Eq("fade_out map fade_in", Run("FD01FE05010100DAFF", 5, false).Done, "a scene that ends black");
        // people: switch 101 (NPC 1's) counts as the map loads, the event's toggles from then on
        Eq("0.show 0.hide 1.show", Run("0101" + "F401" + "11FF", 5, false).Done.Replace("npc_bit_set ", ""), "off, toggled on and off; a switch set meanwhile shows nobody");
        Eq("1.show map 1.hide", Run("F40111FE05010100" + "11FF", 5, false).Done.Replace("npc_bit_set ", ""), "the next map reads the switch");
        Eq("12.hide map 12.hide 12.show map", Run("C0FE05010100C1FE05010100FF", 5, false).Done, "the party's figure stays hidden");
        Eq("fade_out fade_in fade_out", Run("FD01FD02DAFF", 5, false).Done, "one that ends lit");
    }

    // a step off the room's edge: the way back by the SNES map the event began on; the state's map sets follow the party
    static void EventPackageReturns()
    {
        using var doc = System.Text.Json.JsonDocument.Parse("""
            {"code": "", "returns": {"30": {"7": [470, 3], "9": [471, 1]}}, "map_sets": {"second": [300], "second_kept": []}}
            """);
        var p = PrKit.Events.SnesEventPackage.Parse(doc.RootElement);
        Eq("(470, 3) (471, 1) 1", $"{p.Returns[30][7]} {p.Returns[30][9]} {p.Returns.Count}", "a room for each map the event begins on");
        using var dd = System.Text.Json.JsonDocument.Parse("""{"game": "t", "bit_count": 16, "ops": {}}""");
        var d = PrKit.Events.SnesEventDialect.Parse(dd.RootElement);
        var vm = new PrKit.Events.SnesEventVm(d, p, new PrKit.Events.SnesEventState(d.BitCount, d.WordCount), new LosingHost()) { SnesMap = 300 };
        vm.State.OnMap[5] = true;
        vm.Moved(7);
        Eq("7 0", $"{vm.SnesMap} {vm.State.OnMap.Count}", "the party on the map it came from, whose people are read again");
    }

    static void EventPackageRiding()
    {
        using var doc = System.Text.Json.JsonDocument.Parse("""
            {"code": "", "step_riding": {"maps": [0, 1], "riding": [0, 2, 3], "cells": [[0, 170, 88, [14, 15]]]}}
            """);
        var p = PrKit.Events.SnesEventPackage.Parse(doc.RootElement);
        Eq("True False True False True True",
           $"{p.Answers(0, 5, 5, 0)} {p.Answers(0, 5, 5, 14)} {p.Answers(0, 170, 88, 14)} {p.Answers(1, 170, 88, 14)} {p.Answers(7, 1, 1, 14)} {p.HasRidingRule(0)}",
           "on foot; a flying ship; its own cell; not another map's; a map with no rule");
    }

    static void GameNames()
    {
        Eq(PrGame.FF6, Game.FromProcessName("FINAL FANTASY VI"), "FF6");
        Eq(PrGame.FF5, Game.FromProcessName("FINAL FANTASY V.exe"), "FF5 with .exe");
        Eq(PrGame.FF4, Game.FromProcessName("final fantasy iv"), "lower case");
        Eq(PrGame.FF1, Game.FromProcessName("FINAL FANTASY"), "FF1 (no numeral)");
        Eq(PrGame.FF2, Game.FromProcessName("FINAL FANTASY II PR"), "folder name");
        Eq(PrGame.FF3, Game.FromProcessName(@"D:\Games\FINAL FANTASY III.exe"), "a path");
        Eq(PrGame.Unknown, Game.FromProcessName("FINAL FANTASY VII"), "not a PR");
        Eq(PrGame.Unknown, Game.FromProcessName(""), "empty");
        Eq(PrGame.Unknown, Game.FromProcessName(null), "null");
        Eq(1173810, Game.SteamAppId(PrGame.FF5), "FF5 app id");
        Eq("FINAL FANTASY VI", Game.Title(PrGame.FF6), "FF6 title");
    }

    static void Requests()
    {
        var d = RequestFile.Parse("harness=1\nport = 47900\r\n# a comment\nflags=-eer 2 4 -scan;preset=moogle cup\nverbose\nx=a=b\n=skipped\n");
        Eq("1", d["harness"], "harness");
        Eq(47900, RequestFile.Int(d, "port", 0), "port");
        Eq("-eer 2 4 -scan", d["flags"], "flags with spaces");
        Eq("moogle cup", d["preset"], "';' separates lines");
        Eq(true, RequestFile.Flag(d, "verbose"), "a bare word is a switch");
        Eq("a=b", d["x"], "value keeps its '='");
        Eq(false, d.ContainsKey(""), "no empty key");
        Eq(true, RequestFile.Flag(d, "HARNESS"), "keys ignore case");
        Eq(5, RequestFile.Int(d, "missing", 5), "fallback");
        Eq(false, RequestFile.Flag(null, "x"), "no request");
    }

    static void RequestTakenOnce()
    {
        var path = Path.Combine(Path.GetTempPath(), $"prkit_test_{Guid.NewGuid():N}.request");
        File.WriteAllText(path, "minutes=5\n");
        var first = RequestFile.Take(path);
        Eq("5", first?["minutes"], "first read");
        Eq(false, File.Exists(path), "deleted after reading");
        Eq(null, RequestFile.Take(path), "second read finds none");
    }

    class On : Feature { public bool Applied; public On() : base("Battle", "On", true, "on by default") { } public override void Apply(Harmony h) => Applied = true; }
    class Off : Feature { public bool Applied; public Off() : base("Battle", "Off", false, "off by default") { } public override void Apply(Harmony h) => Applied = true; }
    class Broken : Feature { public Broken() : base("Battle", "Broken", true, "throws") { } public override void Apply(Harmony h) => throw new InvalidOperationException("no such method"); }
    class Always : Feature
    {
        public bool Applied;
        public ConfigEntry<int> Extra;
        public override void Bind() => Extra = Setting("Extra", 7, "an extra setting");
        public override void Apply(Harmony h) => Applied = true;
    }

    static void FeatureSwitches()
    {
        var cfgPath = Path.Combine(Path.GetTempPath(), $"prkit_test_{Guid.NewGuid():N}.cfg");
        try
        {
            File.WriteAllText(cfgPath, "[Battle]\nOn = false\n");   // the player turned "On" off
            var host = new FeatureHost(new ConfigFile(cfgPath, true), null) { TestRuns = false };
            var on = host.Add(new On());
            var off = host.Add(new Off());
            var broken = host.Add(new Broken());
            var always = host.Add(new Always());
            host.ApplyAll();
            Eq(false, on.Enabled, "config turned On off");
            Eq(false, on.Applied, "a feature off isn't applied");
            Eq(false, off.Enabled, "default off");
            Eq(false, broken.Enabled, "a feature that throws is turned off");
            Eq(true, always.Enabled && always.Applied, "no switch: always on, applied after the broken one");
            Eq(7, always.Extra.Value, "its extra setting");
            Eq(always, host.Get<Always>(), "Get<T>");
            var text = File.ReadAllText(cfgPath);
            foreach (var key in new[] { "On = false", "Off = false", "Broken = true", "Extra = 7", "PerfLog = false" })
                if (!text.Contains(key)) throw new Exception($"config file lacks '{key}'");
        }
        finally { File.Delete(cfgPath); }
    }

    // PrKit/ArtNewGroups.cs: a field NPC group the game never shipped, made from one it has (ArtSwap's game side)
    static void ArtNewGroupsPlan()
    {
        using var doc = System.Text.Json.JsonDocument.Parse(
            "{\"new_groups\": {\"mo_ted_s183\": {\"like\": \"mo_ff6_n001_c00\"}, \"mo_x\": {\"like\": \"mo_ff6_n004_c00\", \"atlas\": \"MO_X_ATLAS\"}, " +
            "\"bad\": {}}, \"atlases\": {}}");
        var gs = ArtNewGroups.Parse(doc.RootElement);
        Eq(2, gs.Count, "groups (one without like skipped)");
        Eq("MO_TED_S183", gs[0].Atlas, "default atlas name: the group in capitals");
        Eq("MO_X_ATLAS", gs[1].Atlas, "an atlas name given");
        using var none = System.Text.Json.JsonDocument.Parse("{\"sprites\": {}}");
        Eq(0, ArtNewGroups.Parse(none.RootElement).Count, "no new_groups: nothing");
        Eq(null, gs[0].Grade, "no grade: like's colors");
        using var graded = System.Text.Json.JsonDocument.Parse(
            "{\"new_groups\": {\"mo_x\": {\"like\": \"mo_ff6_n001_c00\", \"grade\": \"" + ArtChecks.Swapped() + "\"}}}");
        var px = new byte[] { 255, 0, 0, 255, 9, 9, 9, 0 };
        ArtNewGroups.Parse(graded.RootElement)[0].Grade.Apply(px);
        Eq("0,0,255,255,9,9,9,0", string.Join(",", px), "a grade: like's colors moved, what is see-through left alone");
        using var tall = System.Text.Json.JsonDocument.Parse(
            "{\"new_groups\": {\"mo_x\": {\"like\": \"mo_ff4_b053_c00\", \"pieces\": {\"Default_00\": {\"size\": [1, 3], " +
            "\"parts\": [[1, 0, 1, 1, 0, 0], [1, 1, 1, 1, 0, 1], [1, 1, 1, 1, 0, 2], [5, 5, 1, 1, 0, 0]]}}}}}");
        var floors = ArtNewGroups.Parse(tall.RootElement)[0].Frames["Default_00"];
        var two = new byte[] { 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4 };        // 2 x 2, the bottom row first
        Eq("2,2,2,2,2,2,2,2,4,4,4,4", string.Join(",", floors.Assemble(two, 2, 2)), "a frame from parts of the game's: its right column, the lower floor twice");
        const string dir = "Assets/GameAssets/Serial/Res/Chara/Map/MO_FF6_N001_C00/";
        var like = new Dictionary<string, string>
        {
            ["anim_info"] = dir + "anim_info", ["Default_00"] = dir + "Default_00",
            ["MO_FF6_N001_C00"] = dir + "MO_FF6_N001_C00",
        };
        var plan = ArtNewGroups.Keys(gs[0], like);
        Eq("Assets/GameAssets/Serial/Res/Chara/Map/MO_TED_S183/MO_TED_S183", plan.NewAtlasAddress, "the new atlas address");
        Eq(dir + "MO_FF6_N001_C00", plan.LikeAtlasAddress, "like's atlas");
        Eq(dir + "anim_info", plan.Keys["anim_info"], "anim_info: like's (same frame names)");
        Eq(dir + "Default_00", plan.Keys["Default_00"], "a frame: like's address");
        Eq(plan.NewAtlasAddress, plan.Keys["MO_TED_S183"], "the group's atlas key: the new address");
        Eq(dir + "MO_FF6_N001_C00", plan.Keys["MO_FF6_N001_C00"], "like's atlas key kept: loading the group loads it");
        Eq(null, ArtNewGroups.Keys(gs[0], new Dictionary<string, string> { ["anim_info"] = "x" }), "no atlas key in like: none");
    }

    static void Pascal()
    {
        Eq("MonsterParty", LiveData.Pascal("monster_party"), "monster_party");
        Eq("Item", LiveData.Pascal("item"), "item");
        Eq("AbilityRandomGroup", LiveData.Pascal("ability_random_group"), "ability_random_group");
    }

    // PrKit/Ff6/SnesEsperBonus.cs: the esper that answers for one whose bonus isn't the PR's
    static void EsperBonuses()
    {
        var was = (PrKit.Ff6.SnesEsperBonus.Seed, PrKit.Ff6.SnesEsperBonus.Vanilla);
        try
        {
            var vanilla = new Dictionary<int, int> { [77] = 255, [84] = 11, [82] = 255, [88] = 10, [67] = 255, [73] = 10, [64] = 0 };
            string Donor(int esper) => PrKit.Ff6.SnesEsperBonus.Donor(esper)?.ToString() ?? "the PR's own";
            PrKit.Ff6.SnesEsperBonus.Vanilla = () => vanilla;
            PrKit.Ff6.SnesEsperBonus.Seed = () => null;
            Eq("the PR's own", Donor(77), "no seed");
            var seed = new Dictionary<int, int>();
            PrKit.Ff6.SnesEsperBonus.Seed = () => seed;
            Eq("(67, 1, 255)", Donor(77), "no bonus on the SNES, Speed +1 in the PR");
            Eq("(67, 1, 255)", Donor(82), "no bonus on the SNES, Strength +2 in the PR");
            Eq("(77, 1, 11)", Donor(84), "Speed +1 on the SNES, +2 in the PR");
            Eq("(82, 1, 10)", Donor(88), "Strength +2 on the SNES, Speed +2 in the PR: as Alexander");
            Eq("the PR's own", Donor(64), "the same in both");
            seed[64] = 255; seed[67] = 12; seed[73] = 11; seed[84] = 12; seed[77] = 6; seed[88] = 7;
            Eq("(67, 1, 255)", Donor(64), "a bonus taken away");
            Eq("(84, 1, 12)", Donor(67), "Speed +2");
            Eq("(77, 1, 11)", Donor(73), "Speed +1");
            Eq("the PR's own", Donor(84), "the seed's is the PR's own");
            Eq("(64, 10, 6)", Donor(77), "HP +100%");
            Eq("(67, 1, 7)", Donor(88), "a mod's LV -1");
        }
        finally { (PrKit.Ff6.SnesEsperBonus.Seed, PrKit.Ff6.SnesEsperBonus.Vanilla) = was; }
    }

    // PrKit/Ff6/SnesEncounterRules.cs: vanilla's numbers (a mod's headless encounters check expects these means),
    // a step's danger, the relics
    static void EncountersVanilla()
    {
        var r = PrKit.Ff6.SnesEncounterRules.Vanilla;
        Eq(23.35, Math.Round(r.MeanSteps(0xC0), 2), "world normal");
        Eq(33.61, Math.Round(r.MeanSteps(0x60), 2), "world low");
        Eq(31.1, Math.Round(r.MeanSteps(0x70), 2), "other maps normal");
        Eq(13.86, Math.Round(r.MeanSteps(0x200), 2), "other maps very high");
        Eq(0x60, r.Rate(true, 0, true, false), "the Charm Bangle halves");
        Eq(0, r.Rate(false, 2, false, true), "the Moogle Charm stops");
        Eq(0, r.Rate(true, 3, false, false), "world code 3: none");
        Eq(0, r.Rate(false, PrKit.Ff6.SnesEncounterRules.NoBattles, false, false), "no battles");
        Eq(200, r.Roll(200), "the roll is the random byte");
        Eq(false, PrKit.Ff6.SnesEncounterRules.Advance(0xFE00, 0x200, 255, out int after), "roll 255 at $FF: never");
        Eq(0xFF00, after, "the danger stops at $FF00");
        Eq(true, PrKit.Ff6.SnesEncounterRules.Advance(0x100, 0x70, 0, out after), "roll 0 at $01");
        Eq(-2, r.WorldCode(1, 0, 0), "no tables: the mod's own RateCode");
        var four = new[] { (11, 80), (12, 80), (13, 80), (14, 16), (0, 0) };
        Eq(256, PrKit.Ff6.SnesEncounterRules.Total(four), "four parties: the random byte");
        Eq("11 12 14 0", string.Join(" ", new[] { 79, 80, 255, 256 }.Select(x => PrKit.Ff6.SnesEncounterRules.Draw(four, x))), "a roll's party");
        var sixteen = Enumerable.Range(0, 16).Select(i => (100 + i, i < 12 ? 80 : 16)).ToArray();
        Eq(1024, PrKit.Ff6.SnesEncounterRules.Total(sixteen), "sixteen parties");
        Eq(16, Enumerable.Range(0, 1024).Select(x => PrKit.Ff6.SnesEncounterRules.Draw(sixteen, x)).Distinct().Count(), "each of the sixteen comes");
        var ev = PrKit.Ff6.SnesEncounterRules.Parse(System.Text.Json.JsonDocument.Parse("{\"event_groups\": {\"66\": [66, 2066, 2067], \"67\": [2070]}}").RootElement);
        Eq("2067 2070 0 0", string.Join(" ", ev.DrawEvent(new[] { 66, 67, 0, 0 }, n => n - 1)), "a scene's two parties, each drawn from its own");
        Eq(true, ev.DrawEvent(new[] { 5 }, n => 0) == null, "a scene's own battle stays");
        Eq(true, r.DrawEvent(new[] { 66 }, n => 0) == null, "no event groups");
    }

    // a mod's (its ROM, tools/port_encounter_rates.py): the roll 4 + random x 233 / 256, so no battle until
    // the danger's high byte passes 4; a zone byte's terrain groups; the data as a mod's data file has it
    static void EncountersOwn()
    {
        var r = PrKit.Ff6.SnesEncounterRules.Parse(System.Text.Json.JsonDocument.Parse(
            "{\"name\":\"mod\",\"roll\":{\"add\":4,\"range\":233},\"world_zones\":{\"1\":[" + string.Join(",", new int[64].Select((_, i) => i == 1 ? 0x23 : 0xFF)) + "]}," +
            "\"foot_group\":{\"1\":{\"4\":0,\"9\":1,\"15\":2}},\"set_codes\":{\"144\":-1,\"219\":2},\"map_codes\":{\"318\":1}," +
            "\"place_sets\":{\"world\":{\"1\":{\"11\":{\"405\":3001}}},\"maps\":{\"318\":{\"138\":3012}}}}").RootElement);
        Eq("mod", r.Name, "name");
        Eq(4, r.Roll(0), "the lowest roll");
        Eq(236, r.Roll(255), "the highest roll");
        Eq(0.0, r.BattleChance(0x4FF), "no battle at $04FF");
        Eq(true, r.BattleChance(0x500) > 0, "a chance at $0500");
        Eq(37.76, Math.Round(r.MeanSteps(0x70), 2), "other maps normal");
        Eq(26.97, Math.Round(r.MeanSteps(0xC0), 2), "world normal");
        Eq(0, r.WorldCode(1, 1, 4), "zone 1 ($23) grass: normal");
        Eq(2, r.WorldCode(1, 1, 9), "zone 1 forest: high");
        Eq(0, r.WorldCode(1, 1, 15), "zone 1 desert: normal");
        Eq(3, r.WorldCode(1, 0, 4), "zone 0 ($FF): none");
        Eq(0, r.WorldCode(1, 1, 99), "an unknown ground: group 0");
        Eq(-1, r.MapCode(144), "set 144: no battles");
        Eq(2, r.MapCode(219), "set 219: high");
        Eq(0, r.MapCode(5), "a set not listed: normal");
        Eq(0x180, r.Rate(true, r.WorldCode(1, 1, 9), false, false), "the rate");
        Eq(1, r.MapCode(318, 138), "PR map 318: its own code");
        Eq(2, r.MapCode(400, 219), "a PR map not listed: its set's code");
        Eq(3001, r.PlaceSet(new PrKit.Ff6.SnesEncounterStep { World = 1, Zone = 11, Set = 405 }), "WoB zone 11, set 405: its own set");
        Eq(0, r.PlaceSet(new PrKit.Ff6.SnesEncounterStep { World = 1, Zone = 10, CellZone = 10, Set = 405 }), "zone 10, set 405: the cell's");
        Eq(3001, r.PlaceSet(new PrKit.Ff6.SnesEncounterStep { World = 1, Zone = 10, CellZone = 11, Set = 405 }), "loaded in zone 10, a zone-11 cell: zone 11's");
        Eq(3012, r.PlaceSet(new PrKit.Ff6.SnesEncounterStep { MapId = 318, Set = 138 }), "PR map 318: its own set");
        Eq(0, r.PlaceSet(new PrKit.Ff6.SnesEncounterStep { MapId = 320, Set = 138 }), "PR map 320: the cell's");
    }

    // MonsterImages (game-free): a synthetic recipe with one new-art image (palette + pixels, a
    // thumbnail at 3x) built into a scratch Magicite folder: pixels, PNG, sprite data, keys, marker.
    static string MonsterRecipeJson()
    {
        // 3x2 sprite: slots 0 (clear), 1 (red), 2 (blue)
        var idx = new byte[] { 0, 1, 2, 1, 1, 0 };
        string b64;
        using (var ms = new MemoryStream())
        {
            using (var z = new System.IO.Compression.ZLibStream(ms, System.IO.Compression.CompressionLevel.Optimal, true)) z.Write(idx, 0, idx.Length);
            b64 = Convert.ToBase64String(ms.ToArray());
        }
        return "{\"imgs\": {\"id\": \"test1\", \"version\": 1, \"images\": [{\"monster\": 7, \"name\": \"Test\", \"key\": \"MN_FF6_001_B007\", " +
               "\"group\": \"mn_ff6_001\", \"w\": 3, \"h\": 2, \"palette\": [\"000000\", \"ff0000\", \"0000ff\"], \"pixels\": \"" + b64 + "\", " +
               "\"thumb\": {\"group\": \"mt_ff6_001_b007\", \"x\": 100, \"y\": 110, \"scale\": 3}}]}}";
    }

    static void MonsterImagesRecipe()
    {
        Eq(null, MonsterImageRecipe.FromJson("{\"x\": 1}", "imgs"), "no recipe");
        var r = MonsterImageRecipe.FromJson(MonsterRecipeJson(), "imgs");
        Eq("test1", r.Id, "id");
        var img = r.Images.Single();
        Eq(7, img.Monster, "monster");
        Eq("mt_ff6_001_b007", img.Thumb.Group, "thumb group");
        Eq(3, img.Thumb.Scale, "thumb scale");
        var px = MonsterImages.Build(".", img, new Dictionary<string, Dictionary<string, BundleTexture>>(), _ => { });
        Eq(3 * 2 * 4, px.Length, "rgba size");
        Eq(0, (int)px[3], "slot 0 is clear");
        Eq("255,0,0,255", $"{px[4]},{px[5]},{px[6]},{px[7]}", "slot 1 red");
        Eq("0,0,255,255", $"{px[8]},{px[9]},{px[10]},{px[11]}", "slot 2 blue");
        var th = MonsterImages.BuildThumb(".", img, px, null, _ => { });
        Eq(MonsterThumb.Size * MonsterThumb.Size * 4, th.Length, "thumb size");
        int at(int x, int y) => 4 * (y * MonsterThumb.Size + x);
        Eq(255, (int)th[at(103, 110) + 0], "thumb: art (1,0) at 3x is red");
        Eq(255, (int)th[at(108, 112) + 2], "thumb: art (2,0) at 3x is blue");
        Eq(0, (int)th[at(100, 110) + 3], "thumb: art (0,0) clear");
        Eq(0, (int)th[at(99, 110) + 3], "thumb: outside the art clear");
    }

    // A recolor's table as slots (the k-th distinct opaque color of the player's source image, sorted) resolved
    // against that image; refused when the image isn't the one the table was made on (sha1, color count).
    static void MonsterImagesSlots()
    {
        var json = "{\"imgs\": {\"id\": \"s\", \"images\": [{\"monster\": 7, \"key\": \"K\", \"group\": \"g\", \"w\": 2, \"h\": 2, " +
                   "\"from\": \"F\", \"colors\": 3, \"map_slots\": [\"0:111111\", \"2:333333\"]}]}}";
        var img = MonsterImageRecipe.FromJson(json, "imgs").Images.Single();
        Eq(2, img.SlotMap.Count, "slots read");
        // the source: 0x0000ff, 0xff0000, a clear pixel, 0x00ff00 -> sorted 0000ff (0), 00ff00 (1), ff0000 (2)
        var src = new byte[] { 0, 0, 255, 255, 255, 0, 0, 255, 9, 9, 9, 0, 0, 255, 0, 255 };
        var warnings = new List<string>();
        Eq(true, MonsterImages.ResolveSlots(img, src, warnings.Add), "resolved");
        Eq(0x111111, img.Map[0x0000ff], "slot 0 = the lowest color");
        Eq(0x333333, img.Map[0xff0000], "slot 2 = the highest");
        Eq(false, img.Map.ContainsKey(0x00ff00), "slot 1 unchanged");
        var other = MonsterImageRecipe.FromJson(json, "imgs").Images.Single();
        Eq(false, MonsterImages.ResolveSlots(other, new byte[] { 1, 1, 1, 255 }, warnings.Add), "another image: refused");
        var sha = MonsterImageRecipe.FromJson(json.Replace("\"colors\"", "\"from_sha1\": \"00\", \"colors\""), "imgs").Images.Single();
        Eq(false, MonsterImages.ResolveSlots(sha, src, warnings.Add), "another sha1: refused");
        Eq(2, warnings.Count, "two warnings");
        // both forms in one recipe: the slots still resolve (on top of the map), once
        var both = MonsterImageRecipe.FromJson(json.Replace("\"colors\"", "\"map\": [\"0000ff:444444\", \"00ff00:555555\", \"ff0000:666666\"], \"colors\""), "imgs").Images.Single();
        Eq(true, MonsterImages.ResolveSlots(both, src, warnings.Add), "both forms: resolved");
        Eq(0x111111, both.Map[0x0000ff], "both forms: slot 0 over the map");
        Eq(0x555555, both.Map[0x00ff00], "both forms: the map's own entry kept");
        Eq(true, both.SlotsResolved, "marked resolved");
    }

    static void MonsterImagesWrite()
    {
        var r = MonsterImageRecipe.FromJson(MonsterRecipeJson(), "imgs");
        var dir = Path.Combine(Path.GetTempPath(), $"prkit_monster_images_test_{Guid.NewGuid():N}");   // its own: two runs at once
        if (Directory.Exists(dir)) Directory.Delete(dir, true);
        var warn = new List<string>();
        var line = MonsterImages.Ensure(dir, dir, r, warn.Add);
        Eq(0, warn.Count, "warnings: " + string.Join("; ", warn));
        var img = r.Images[0];
        var png = File.ReadAllBytes(MonsterImages.PngPath(dir, img));
        Eq("89-50-4E-47-0D-0A-1A-0A", BitConverter.ToString(png, 0, 8), "PNG signature");
        Eq(3, png[16] << 24 | png[17] << 16 | png[18] << 8 | png[19], "PNG width");
        Eq(2, png[20] << 24 | png[21] << 16 | png[22] << 8 | png[23], "PNG height");
        var sd = File.ReadAllText(Path.ChangeExtension(MonsterImages.PngPath(dir, img), ".spriteData"));
        if (!sd.Contains("Rect = [0,0,3,2]") || !sd.Contains("Pivot = [0.5,0]")) throw new Exception("sprite data: " + sd);
        var keys = File.ReadAllText(Path.Combine(dir, "mn_ff6_001", "keys", "Export.json"));
        if (!keys.Contains("\"MN_FF6_001_B007\"") || !keys.Contains("Assets/GameAssets/Serial/Res/Battle/Monster/MN_FF6_001/MN_FF6_001_B007"))
            throw new Exception("keys: " + keys);
        if (!File.Exists(MonsterImages.ThumbPngPath(dir, img.Thumb))) throw new Exception("no thumbnail");
        var tkeys = File.ReadAllText(Path.Combine(dir, "mt_ff6_001_b007", "keys", "Export.json"));
        if (!tkeys.Contains("Res/UI/Common/Library/Thumbnail/MT_FF6_001_B007/Thumbnail")) throw new Exception("thumb keys: " + tkeys);
        if (!line.StartsWith("monster images: made 1 of 1 (+1")) throw new Exception(line);
        if (!MonsterImages.Ensure(dir, dir, r, warn.Add).EndsWith("up to date")) throw new Exception("second run should skip");
        // a new recipe id: the old groups go, the new ones are made
        var r2 = MonsterImageRecipe.FromJson(MonsterRecipeJson().Replace("\"test1\"", "\"test2\""), "imgs");
        if (MonsterImages.UpToDate(dir, r2)) throw new Exception("a new id isn't up to date");
        MonsterImages.Ensure(dir, dir, r2, warn.Add);
        Eq("test2", File.ReadAllLines(Path.Combine(dir, MonsterImages.Marker))[0], "marker id");
        Directory.Delete(dir, true);
    }

    // ---- the SNES's battle timing, game-free (architecture roadmap item 3): PrKit/Ff6/SnesAtbRules.cs and
    // SnesStatusClock.cs on a fake clock. The reference numbers are the mods' own (their test projects'
    // status-clock line, headless atb timing measured against the SNES).

    static void Near(double want, double got, double tol, string what)
    {
        if (double.IsNaN(got) || Math.Abs(want - got) > tol) throw new Exception($"{what}: want {want} (+-{tol}), got {got:0.0000}");
    }

    // SwdTech's charge per technique (PrKit/Ff6/SnesSwdTechRules.cs) against tools/snes_swdtech_charge.py's frames from
    // SwdTech chosen to the act ready (2026-12-03), within 3 frames (0.05 s)
    static void SwdTechRules()
    {
        void Charge(string what, PrKit.Ff6.SnesSwdTechRules.Gauge g, int known, int wait, int speed, int[] frames)
        {
            for (int n = 0; n < 8; n++)
                Near(frames[n] / 60.0988, PrKit.Ff6.SnesSwdTechRules.ChargeSeconds(n, g, known, wait, speed, false, false), 3 / 60.0988,
                     $"{what}: technique {n + 1}");
        }
        Charge("vanilla", PrKit.Ff6.SnesSwdTechRules.Gauge.Vanilla, 8, 16, 33, new[] { 67, 193, 321, 447, 577, 705, 833, 959 });
        Charge("fast patch", PrKit.Ff6.SnesSwdTechRules.Gauge.EveryFrame, 8, 16, 33, new[] { 67, 99, 131, 161, 195, 227, 259, 289 });
        Charge("moved code (wait $40)", PrKit.Ff6.SnesSwdTechRules.Gauge.EveryFrame, 8, 64, 33, new[] { 223, 253, 285, 317, 349, 381, 413, 445 });
        Charge("a randomizer's swdtechspeed:faster", PrKit.Ff6.SnesSwdTechRules.Gauge.TwoEveryFrame, 8, 16, 33, new[] { 67, 83, 99, 113, 131, 147, 163, 177 });
        Charge("a randomizer's swdtechspeed:fastest", PrKit.Ff6.SnesSwdTechRules.Gauge.FourEveryFrame, 8, 16, 33, new[] { 67, 75, 83, 89, 99, 107, 115, 121 });
        Eq((7, 4), PrKit.Ff6.SnesSwdTechRules.Step(PrKit.Ff6.SnesSwdTechRules.Gauge.ByTechsKnown, 8), "by techniques, eight known: +7 every 4 frames (the BCC skips the INC)");
        Eq((9, 4), PrKit.Ff6.SnesSwdTechRules.Step(PrKit.Ff6.SnesSwdTechRules.Gauge.ByTechsKnown, 7), "by techniques, seven known: +9");
        Eq((3, 4), PrKit.Ff6.SnesSwdTechRules.Step(PrKit.Ff6.SnesSwdTechRules.Gauge.ByTechsKnown, 1), "by techniques, one known: +3");
        int nk = PrKit.Ff6.SnesAtbRules.NormalK, cb = PrKit.Ff6.SnesAtbRules.CharBias;
        try
        {
            PrKit.Ff6.SnesAtbRules.NormalK = 75; PrKit.Ff6.SnesAtbRules.CharBias = 51;     // a mod's own ATB numbers
            Charge("by techniques (Speed 30, wait $20)", PrKit.Ff6.SnesSwdTechRules.Gauge.ByTechsKnown, 8, 32, 30, new[] { 132, 148, 168, 182, 206, 218, 240, 256 });
            for (int n = 0; n < 8; n++)
                Near(new[] { 89, 104, 125, 139, 162, 175, 197, 212 }[n] / 60.0988,
                     PrKit.Ff6.SnesSwdTechRules.ChargeSeconds(n, PrKit.Ff6.SnesSwdTechRules.Gauge.ByTechsKnown, 8, 32, 30, false, false, true), 3 / 60.0988,
                     $"by techniques, under Quickfill: technique {n + 1}");
        }
        finally { PrKit.Ff6.SnesAtbRules.NormalK = nk; PrKit.Ff6.SnesAtbRules.CharBias = cb; }
    }

    static void AtbRules()
    {
        Eq(96, PrKit.Ff6.SnesAtbRules.NormalK, "vanilla's normal multiplier");
        Eq(126, PrKit.Ff6.SnesAtbRules.HasteK, "vanilla's Haste multiplier");
        Eq(48, PrKit.Ff6.SnesAtbRules.SlowK, "vanilla's Slow multiplier");
        Eq(24, PrKit.Ff6.SnesAtbRules.MonsterSpeedTerm, "vanilla's monster battle-speed term");
        Near(19.2577, PrKit.Ff6.SnesAtbRules.Rate(50, false, 2, false, false), 0.00005, "Speed 50's fill per second (in the game)");
        Near(25.2643, PrKit.Ff6.SnesAtbRules.Rate(50, false, 2, true, false), 0.00005, "Speed 50 with Haste");
        Near(9.6289, PrKit.Ff6.SnesAtbRules.Rate(50, false, 2, false, true), 0.00005, "Speed 50 with Slow");
        Near(9.6289, PrKit.Ff6.SnesAtbRules.Rate(50, false, 2, true, true), 0.00005, "Slow wins over Haste (C2/09D2)");
        Eq(PrKit.Ff6.SnesAtbRules.Rate(50, false, 0, false, false), PrKit.Ff6.SnesAtbRules.Rate(50, false, 5, false, false),
           "a character's fill ignores the battle speed");
        Eq(336, PrKit.Ff6.SnesAtbRules.AtbAdd(50, true, 2, false, false), "a Speed 50 monster at the default battle speed: 70 x 207 / 256 = 56, x 96 / 16");
        Eq(420, PrKit.Ff6.SnesAtbRules.AtbAdd(50, false, 2, false, false), "a character's add at Speed 50: 70 x 96 / 16");
        // Jump's air time: 224 x 256 at half the ATB's add a move: Speed 43 = 189 a move, 304 moves
        Near(304 / PrKit.Ff6.SnesAtbRules.TicksPerSecond, PrKit.Ff6.SnesAtbRules.JumpSeconds(43, false, 2, false, false), 1e-9, "Jump at Speed 43: 304 moves");
        Near(10.10, PrKit.Ff6.SnesAtbRules.JumpSeconds(43, false, 2, false, false), 0.02, "Jump at Speed 43 (in the game: 10.10 s)");
        Near(52 / 60.0988, PrKit.Ff6.SnesAtbRules.WaitSeconds(16, 33, false, 0, false, false), 2 / 60.0988, "Fight's wait at Speed 33 (harness: 51-57 frames, 52 by the rule)");
        Near(104 / 60.0988, PrKit.Ff6.SnesAtbRules.WaitSeconds(32, 33, false, 0, false, false), 1e-9, "Magic's wait at Speed 33: 52 moves (1.73 s; the harness saw the act at 136 frames)");
        Eq(0.0, PrKit.Ff6.SnesAtbRules.WaitSeconds(0, 33, false, 0, false, false), "no wait");
        Eq(2, PrKit.Ff6.SnesAtbRules.BattleSpeedOf(2), "the PR's middle battle speed is the SNES's default");
        Eq(5, PrKit.Ff6.SnesAtbRules.BattleSpeedOf(0), "the PR's slowest is Bat.Speed 6");
        Eq(2, PrKit.Ff6.SnesAtbRules.BattleSpeedOf(9), "an unknown setting: the default");
        // a mod's own values (e.g. HasteK 144) take, and go back
        int was = PrKit.Ff6.SnesAtbRules.HasteK;
        try
        {
            PrKit.Ff6.SnesAtbRules.HasteK = 144;
            Eq(70 * 144 >> 4, PrKit.Ff6.SnesAtbRules.AtbAdd(50, false, 2, true, false), "a mod's Haste multiplier");
        }
        finally { PrKit.Ff6.SnesAtbRules.HasteK = was; }
    }

    // a mod's ATB (its c2.asm C2/09D2 ATBMultipliers, ef.asm EF/FBC8 Quickfill, C2/1124 nATB): the kit's
    // settings for it give a mod's numbers, and the vanilla defaults (some mods) are untouched once put back.
    static void AtbOwn()
    {
        var R = typeof(PrKit.Ff6.SnesAtbRules);
        int nk = PrKit.Ff6.SnesAtbRules.NormalK, hk = PrKit.Ff6.SnesAtbRules.HasteK, sk = PrKit.Ff6.SnesAtbRules.SlowK;
        int cb = PrKit.Ff6.SnesAtbRules.CharBias, mb = PrKit.Ff6.SnesAtbRules.MonsterBias;
        bool mbs = PrKit.Ff6.SnesAtbRules.MonsterBattleSpeed, mhm = PrKit.Ff6.SnesAtbRules.MonsterHalfMore;
        Eq(20, cb, "vanilla's character bias");
        Eq(20, mb, "vanilla's monster bias");
        Eq(true, mbs, "vanilla's monsters go through the battle-speed term");
        Eq(false, mhm, "vanilla's monster multiplier is k");
        try
        {
            PrKit.Ff6.SnesAtbRules.NormalK = 75; PrKit.Ff6.SnesAtbRules.HasteK = 90; PrKit.Ff6.SnesAtbRules.SlowK = 60;
            PrKit.Ff6.SnesAtbRules.CharBias = 51; PrKit.Ff6.SnesAtbRules.MonsterBattleSpeed = false;
            PrKit.Ff6.SnesAtbRules.MonsterHalfMore = true;
            Eq(75 * 81 >> 4, PrKit.Ff6.SnesAtbRules.AtbAdd(30, false, 2, false, false), "a Speed 30 character: 75 x (30 + 51) / 16 = 379");
            Near(17.38, PrKit.Ff6.SnesAtbRules.Rate(30, false, 2, false, false), 0.01, "a Speed 30 character: 17.38 %/s (plan_atb.md)");
            Eq(90 * 81 >> 4, PrKit.Ff6.SnesAtbRules.AtbAdd(30, false, 2, true, false), "with Haste: 90");
            Eq(60 * 81 >> 4, PrKit.Ff6.SnesAtbRules.AtbAdd(30, false, 2, true, true), "Slow wins: 60");
            Eq(50 * 112 >> 4, PrKit.Ff6.SnesAtbRules.AtbAdd(30, true, 2, false, false), "a Speed 30 monster: (30 + 20) x (75 + 37) / 16 = 350");
            Near(16.05, PrKit.Ff6.SnesAtbRules.Rate(30, true, 2, false, false), 0.01, "a Speed 30 monster: 16.05 %/s");
            Eq(PrKit.Ff6.SnesAtbRules.AtbAdd(30, true, 0, false, false), PrKit.Ff6.SnesAtbRules.AtbAdd(30, true, 5, false, false),
               "no battle-speed term for monsters");
            Eq(50 * 135 >> 4, PrKit.Ff6.SnesAtbRules.AtbAdd(30, true, 2, true, false), "a hasted monster: 90 + 45 = 135");
            Eq(50 * 90 >> 4, PrKit.Ff6.SnesAtbRules.AtbAdd(30, true, 2, false, true), "a slowed monster: 60 + 30 = 90");
            Eq((210 + 51 & 0xFF) * 75 >> 4, PrKit.Ff6.SnesAtbRules.AtbAdd(210, false, 2, false, false), "Speed + 51 is 8-bit (ADC), as on the SNES");
        }
        finally
        {
            PrKit.Ff6.SnesAtbRules.NormalK = nk; PrKit.Ff6.SnesAtbRules.HasteK = hk; PrKit.Ff6.SnesAtbRules.SlowK = sk;
            PrKit.Ff6.SnesAtbRules.CharBias = cb; PrKit.Ff6.SnesAtbRules.MonsterBias = mb;
            PrKit.Ff6.SnesAtbRules.MonsterBattleSpeed = mbs; PrKit.Ff6.SnesAtbRules.MonsterHalfMore = mhm;
        }
        Eq(336, PrKit.Ff6.SnesAtbRules.AtbAdd(50, true, 2, false, false), "vanilla's monster add again once put back");
        Eq(420, PrKit.Ff6.SnesAtbRules.AtbAdd(50, false, 2, false, false), "vanilla's character add again once put back");

        Eq(2, PrKit.Ff6.SnesAtbRules.QuickfillFactor(0), "Quickfill: no one waiting for a command, x2");
        Eq(1, PrKit.Ff6.SnesAtbRules.QuickfillFactor(1), "Quickfill: a turn up, x1");
        Eq(1, PrKit.Ff6.SnesAtbRules.QuickfillFactor(4), "Quickfill: all four up, x1");

        var hold = new PrKit.Ff6.TimeHold { GiveUp = 20f };
        Eq(false, hold.Update(false, 0f), "no action: time runs");
        Eq(true, hold.Update(true, 1f), "an action starts: time held");
        Eq(true, hold.Update(true, 3.5f), "still playing: held");
        Eq(false, hold.Update(false, 4f), "it ends: time runs");
        Eq(1, hold.Holds, "one hold");
        Near(3.0, hold.LastHeld, 1e-6, "held 3 s");
        Eq(true, hold.Update(true, 10f), "the next action: held");
        Eq(true, hold.Update(true, 30f), "20 s in: still held");
        Eq(false, hold.Update(true, 30.5f), "over 20 s: given up, time runs");
        Eq(false, hold.Update(true, 60f), "given up until that state ends");
        Eq(false, hold.Update(false, 61f), "it ends");
        Eq(true, hold.Update(true, 62f), "a new action is held again");
        _ = R;
    }

    static void AtbChants()
    {
        PrKit.Ff6.SnesAtbRules.Chant C(int type, int cmd, bool monster = false, bool manip = false, bool wild = false,
                                       bool rampage = false, bool dance = false, bool copied = false) =>
            PrKit.Ff6.SnesAtbRules.ChantOf(type, cmd, monster, manip, wild, rampage, dance, copied, out _);
        Eq(PrKit.Ff6.SnesAtbRules.Chant.Landing, C(16, 1, monster: true), "Jump's landing, a monster's too");
        Eq(PrKit.Ff6.SnesAtbRules.Chant.Game, C(1, 1, monster: true), "a monster's act: the game's");
        Eq(PrKit.Ff6.SnesAtbRules.Chant.Game, C(1, 1, manip: true), "a manipulated act: the game's");
        Eq(PrKit.Ff6.SnesAtbRules.Chant.Now, C(15, 1), "going up (Jump): at once");
        Eq(PrKit.Ff6.SnesAtbRules.Chant.Now, C(1, 1, wild: true), "Berserk / Muddle: at once");
        Eq(PrKit.Ff6.SnesAtbRules.Chant.Now, C(1, 1, rampage: true), "Rage: at once");
        Eq(PrKit.Ff6.SnesAtbRules.Chant.Now, C(1, 22, dance: true), "a Dance: at once");
        Eq(PrKit.Ff6.SnesAtbRules.Chant.Command, C(1, 22), "Dance chosen while not dancing: the table");
        PrKit.Ff6.SnesAtbRules.ChantOf(1, 7, false, false, false, false, false, false, out int magic);
        Eq(32, magic, "Magic waits $20");
        PrKit.Ff6.SnesAtbRules.ChantOf(1, 1, false, false, false, false, false, true, out int mimic);
        Eq(16, mimic, "a copied act waits Mimic's own ($10)");
        Eq(25, PrKit.Ff6.SnesAtbRules.WaitCommand(1, true), "a copied act's command is Mimic's");
        Eq(PrKit.Ff6.SnesAtbRules.Chant.Unknown, C(1, 99), "a command the table doesn't have");
        Eq(false, PrKit.Ff6.SnesAtbRules.IsExtraJump(0), "a Jump's first landing (act type 0) keeps its air time");
        Eq(true, PrKit.Ff6.SnesAtbRules.IsExtraJump(15), "a Dragon Horn extra jump (ContinuousJump) lands at once");
        Eq(true, PrKit.Ff6.SnesAtbRules.IsExtraJump(16), "the last extra jump (ContinuousJumpEnd) lands at once");
    }

    // one fighter (slot 0) on a fake clock: SnesStatusRound frame by frame, the statuses fixed, ticks landing
    // at once; events: "step" (a status step), "Regen", "Sap", "Poison"
    static List<(double T, string Kind)> RunClock(double seconds, int step, PrKit.Ff6.SnesStatus s,
                                                  Func<int, int> addFilter = null, Func<PrKit.Ff6.SnesStatusClock, char, char> stepKind = null)
    {
        var c = new PrKit.Ff6.SnesStatusClock(step) { AddFilter = addFilter, StepKind = stepKind };
        var round = new PrKit.Ff6.SnesStatusRound();
        var rng = new Random(1);
        var ev = new List<(double, string)>();
        double t = 0, frame = 1 / PrKit.Ff6.SnesStatusClock.FramesPerSecond;
        while (t < seconds)
        {
            t += frame;
            round.Advance(frame, slot => { if (slot == 0 && c.Visit(s, rng)) ev.Add((t, "step")); });
            if (c.DueRegen) { c.DueRegen = false; ev.Add((t, "Regen")); }
            if (c.DueSap) { c.DueSap = false; ev.Add((t, "Sap")); }
            if (c.DuePoison) { c.DuePoison = false; ev.Add((t, "Poison")); }
        }
        return ev;
    }

    static List<double> Gaps(List<(double T, string Kind)> ev, string kind)
    {
        var ts = ev.Where(x => x.Kind == kind).Select(x => x.T).ToList();
        return ts.Zip(ts.Skip(1), (a, b) => b - a).ToList();
    }

    static double MeanGap(List<(double T, string Kind)> ev, string kind)
    {
        var g = Gaps(ev, kind);
        if (g.Count < 5) throw new Exception($"only {g.Count + 1} {kind} events");
        return g.Average();
    }

    static void EveryGap(List<(double T, string Kind)> ev, string kind, double want, string what)
    {
        var g = Gaps(ev, kind);
        if (g.Count < 5 || g.Any(x => Math.Abs(x - want) > 0.02))
            throw new Exception($"{what}: want every {want:0.000} s, got {string.Join(" ", g.Take(8).Select(x => x.ToString("0.000")))}");
    }

    const PrKit.Ff6.SnesStatus Po = PrKit.Ff6.SnesStatus.Poison, Re = PrKit.Ff6.SnesStatus.Regen, Sa = PrKit.Ff6.SnesStatus.Sap,
                               Ha = PrKit.Ff6.SnesStatus.Haste, Sl = PrKit.Ff6.SnesStatus.Slow, St = PrKit.Ff6.SnesStatus.Stop;

    // visits until Stop runs out (0: not within `most`)
    static int VisitsToStopEnd(PrKit.Ff6.SnesStatusClock clock, int most = 200)
    {
        var rng = new Random(1);
        for (int i = 1; i <= most; i++)
        {
            clock.Expired = PrKit.Ff6.SnesStatus.None;
            clock.Visit(PrKit.Ff6.SnesStatus.Stop, rng);
            if ((clock.Expired & PrKit.Ff6.SnesStatus.Stop) != 0) return i;
        }
        return 0;
    }

    static void StatusClockStops()
    {
        int whole = 4 * PrKit.Ff6.SnesStatusClock.StopSteps;    // 4 visits a step
        Eq(0, VisitsToStopEnd(new PrKit.Ff6.SnesStatusClock(0)), "statuses unknown: a Stop on the first visit was there from the start");
        Eq(0, VisitsToStopEnd(new PrKit.Ff6.SnesStatusClock(0, PrKit.Ff6.SnesStatus.Stop)), "stopped from the start: no timer");
        var clock = new PrKit.Ff6.SnesStatusClock(0, PrKit.Ff6.SnesStatus.None);
        Eq(whole, VisitsToStopEnd(clock), "a Stop between the battle's start and the first visit ends");
        // the game takes it off, and an act sets it again before the next visit
        Eq(whole, VisitsToStopEnd(clock), "a Stop set again as the last one ran out ends too");
    }

    static void StatusClockTimes()
    {
        Eq(64, PrKit.Ff6.SnesStatusClock.AddNormal, "vanilla's add");
        Eq(84, PrKit.Ff6.SnesStatusClock.AddHaste, "vanilla's Haste add");
        Eq(32, PrKit.Ff6.SnesStatusClock.AddSlow, "vanilla's Slow add");
        Eq((18, 18, 26, 34), (PrKit.Ff6.SnesStatusClock.SleepSteps, PrKit.Ff6.SnesStatusClock.StopSteps,
                              PrKit.Ff6.SnesStatusClock.ReflectSteps, PrKit.Ff6.SnesStatusClock.FreezeSteps), "vanilla's timers");
        var normal = RunClock(200, 0, Po | Re);
        EveryGap(normal, "step", 2.130, "a status step (128 frames)");
        EveryGap(normal, "Regen", 8.519, "Regen (512 frames)");
        EveryGap(normal, "Poison", 17.039, "Poison (1024 frames)");
        EveryGap(RunClock(100, 0, Re | Sa), "Sap", 8.519, "Sap (Regen's flag, C2/5B74)");
        Near(6.487, MeanGap(RunClock(400, 0, Ha | Po | Re), "Regen"), 0.01, "Haste's Regen, on average (12-13 visits)");
        EveryGap(RunClock(300, 0, Sl | Re), "Regen", 2 * 8.519, "Slow's Regen");
        // a mod's own add (e.g. AddHaste 96) takes, and goes back
        int was = PrKit.Ff6.SnesStatusClock.AddHaste;
        try
        {
            PrKit.Ff6.SnesStatusClock.AddHaste = 96;
            Near(4 * 256.0 / 96 * 32 / PrKit.Ff6.SnesStatusClock.FramesPerSecond, MeanGap(RunClock(400, 0, Ha | Re), "Regen"), 0.02, "a mod's Haste add");
        }
        finally { PrKit.Ff6.SnesStatusClock.AddHaste = was; }
        StatusClockMods();
    }

    // each mod's clock from its ROM (SnesClockRules): twice-as-often ticks on a faster clock
    static void StatusClockMods()
    {
        double fps = PrKit.Ff6.SnesStatusClock.FramesPerSecond;
        var mod = new PrKit.Ff6.SnesClockRules { AddHaste = 96, StopSteps = 9 };
        Eq((96, 9, 18, 64), (mod.AddHaste, mod.StopSteps, mod.SleepSteps, mod.AddNormal), "a mod sets its own numbers, the rest stay vanilla's");
        try
        {
            PrKit.Ff6.SnesStatusClock.Use(PrKit.Ff6.SnesClockRules.BraveNewWorld);
            double step = 256.0 / 75 * 32 / fps;   // 1.82 s on average
            Near(2 * step, MeanGap(RunClock(400, 0, Po | Re), "Regen"), 0.02, "faster clock: Regen: 2 steps (3.64 s)");
            Near(4 * step, MeanGap(RunClock(400, 0, Po | Re), "Poison"), 0.03, "faster clock: Poison: 4 steps (7.27 s)");
            Near(2 * step, MeanGap(RunClock(400, 0, Re | Sa), "Sap"), 0.02, "faster clock: Sap: Regen's flag");
            Near(2 * 256.0 / 90 * 32 / fps, MeanGap(RunClock(400, 0, Ha | Re), "Regen"), 0.02, "faster clock: Haste's Regen (add 90)");
            Near(2 * 256.0 / 60 * 32 / fps, MeanGap(RunClock(400, 0, Sl | Re), "Regen"), 0.02, "faster clock: Slow's Regen (add 60)");
            // Poison ticks between Regen's (steps 1 and 5), both keep their pace together
            var both = RunClock(200, 0, Po | Re);
            Eq(true, Math.Abs(both.Count(x => x.Kind == "Regen") - 2 * both.Count(x => x.Kind == "Poison")) <= 2, "faster clock: two Regens to a Poison");
            Eq((9, 9, 0, 10), (PrKit.Ff6.SnesStatusClock.SleepSteps, PrKit.Ff6.SnesStatusClock.StopSteps,
                               PrKit.Ff6.SnesStatusClock.ReflectSteps, PrKit.Ff6.SnesStatusClock.FreezeSteps), "faster clock: timers");
            var rng = new Random(3);
            for (int i = 0; i < 200; i++)
            {
                int lv = rng.Next(1, 100), n = PrKit.Ff6.SnesStatusClock.CondemnedCount(lv, rng);
                if (n < 10 || n > 41 || (lv <= 1 && n != 41)) throw new Exception($"faster clock: Condemned at level {lv}: {n}");
            }
            var r1 = new Random(0);
            Eq(true, Enumerable.Range(0, 50).Any(_ => PrKit.Ff6.SnesStatusClock.CondemnedCount(99, r1) == 10), "faster clock: Condemned floor 10 (random past 30)");
            Eq(41, PrKit.Ff6.SnesStatusClock.CondemnedCount(1, r1), "faster clock: Condemned at level 1: 41 (no level added)");
            // a Reflect with no timer never runs out
            var c = new PrKit.Ff6.SnesStatusClock(0);
            var r2 = new Random(1);
            c.Visit(PrKit.Ff6.SnesStatus.None, r2);
            for (int i = 0; i < 2000; i++) c.Visit(PrKit.Ff6.SnesStatus.Reflect, r2);
            Eq(PrKit.Ff6.SnesStatus.None, c.Expired, "faster clock: Reflect: no timer");
        }
        finally { PrKit.Ff6.SnesStatusClock.Use(PrKit.Ff6.SnesClockRules.Vanilla); }
        Eq(81 - 1, PrKit.Ff6.SnesStatusClock.CondemnedCount(1, new Random(0)), "vanilla Condemned at level 1: 81 - 1");
    }

    // a mod's rules through the clock's hooks; with none, nothing changes (vanilla)
    static void StatusClockHooks()
    {
        string Run(Func<int, int> f, Func<PrKit.Ff6.SnesStatusClock, char, char> kind, PrKit.Ff6.SnesStatus s) =>
            string.Join(";", RunClock(120, 3, s, f, kind).Select(x => $"{x.T:0.0000}{x.Kind}"));
        Eq(Run(null, null, Po | Re), Run(a => a, (c, k) => k, Po | Re), "hooks that change nothing: the same events");
        double fps = PrKit.Ff6.SnesStatusClock.FramesPerSecond;
        // Time Font (x1.25: 64 -> 80) and Time Sink (x0.75: 64 -> 48) on the add; Regen is 4 steps
        Near(4 * 256.0 / 80 * 32 / fps, MeanGap(RunClock(400, 0, Re, a => Math.Min(255, a * 5 / 4)), "Regen"), 0.02, "Time Font's Regen");
        Near(4 * 256.0 / 48 * 32 / fps, MeanGap(RunClock(400, 0, Re, a => Math.Min(255, a * 3 / 4)), "Regen"), 0.02, "Time Sink's Regen");
        Eq(Run(a => 255, null, Re), Run(a => 1000, null, Re), "the add is kept to 255 (a byte)");
        Eq(0, RunClock(60, 0, Re, a => -5).Count, "an add under 0 is 0: no steps");

        // the ticks each step sends: step m's send carries the kind step m-1 read from the table (C2/5AD6)
        Dictionary<int, string> Sends(List<(double T, string Kind)> ev)
        {
            var sends = new Dictionary<int, string>();
            int m = 0;
            foreach (var e in ev)
                if (e.Kind == "step") m++;
                else sends[m] = sends.TryGetValue(m, out var was) ? was + "+" + e.Kind : e.Kind;
            return sends;
        }
        // a forced 'P' at one step whose table kind is 'R': Poison at the next step's send, and that Regen never comes
        int n = 0, forcedAt = -1;
        var natural = Sends(RunClock(60, 0, Po | Re));
        var forced = Sends(RunClock(60, 0, Po | Re, null, (c, k) =>
        {
            n++;
            if (forcedAt < 0 && n > 8 && k == 'R') { forcedAt = n; return 'P'; }
            return k;
        }));
        Eq(true, forcedAt > 0, "a step with the table's 'R' to force");
        Eq("Regen", natural.GetValueOrDefault(forcedAt + 1), $"without the hook, step {forcedAt + 1} sends the table's Regen");
        Eq("Poison", forced.GetValueOrDefault(forcedAt + 1), $"a 'P' forced at step {forcedAt}: Poison at step {forcedAt + 1}'s send, in place of Regen");
        Eq(natural.GetValueOrDefault(forcedAt), forced.GetValueOrDefault(forcedAt), "the forcing step's own send unchanged");
        // Miasma every step (the kind 'P' for a Poisoned fighter) and Regenerator every step ('R'): a tick every step,
        // the other kind's table slots lost
        EveryGap(RunClock(100, 0, Po | Re, null, (c, k) => (c.Statuses & Po) != 0 ? 'P' : k), "Poison", 128 / fps, "Miasma every step: Poison every step");
        Eq(0, RunClock(100, 0, Po | Re, null, (c, k) => 'P').Count(x => x.Kind == "Regen"), "Miasma every step: the Regen slots lost");
        EveryGap(RunClock(100, 0, Po | Re, null, (c, k) => 'R'), "Regen", 128 / fps, "Regenerator every step: Regen every step");
        Eq(0, RunClock(100, 0, Po | Re, null, (c, k) => 'R').Count(x => x.Kind == "Poison"), "Regenerator every step: the Poison slot lost");
        // once a step, the step index moving on as usual, never while stopped
        int calls = 0;
        var steps = new List<int>();
        var ev = RunClock(60, 5, Re, null, (c, k) => { calls++; steps.Add(c.Step); return k; });
        Eq(ev.Count(x => x.Kind == "step"), calls, "StepKind once a step");
        Eq(true, steps.Count > 10 && steps.Zip(steps.Skip(1), (x, y) => y == ((x + 1) & 0xFF)).All(b => b), "the step index moves on as usual");
        calls = 0;
        RunClock(60, 0, Re | St, null, (c, k) => { calls++; return k; });
        Eq(0, calls, "no StepKind while stopped");
    }

    static void Ff5ReequipRules()
    {
        Eq(true, PrKit.Ff5.ReequipRules.PutsOnTheBest(true, true), "Optimal after a job change");
        Eq(false, PrKit.Ff5.ReequipRules.PutsOnTheBest(true, false), "Optimal after an ability change: kept");
        Eq(false, PrKit.Ff5.ReequipRules.PutsOnTheBest(false, true), "Keep after a job change");
        Eq(true, PrKit.Ff5.ReequipRules.Fits(true, true, false), "the job wears it");
        Eq(true, PrKit.Ff5.ReequipRules.Fits(true, false, true), "an ability (Equip Swords) lets the job wear it");
        Eq(false, PrKit.Ff5.ReequipRules.Fits(true, false, false), "neither does");
        Eq(false, PrKit.Ff5.ReequipRules.Fits(false, true, true), "a second weapon without Dual-Wield");
        Eq(true, PrKit.Ff5.ReequipRules.Asks(true, 1), "the box before something comes off");
        Eq(false, PrKit.Ff5.ReequipRules.Asks(true, 0), "no box when all stays");
        Eq(false, PrKit.Ff5.ReequipRules.Asks(false, 0), "nor where the game has none");
    }

    static void WorldTravelFactors()
    {
        var none = new PrKit.WorldTravelRules();
        for (int state = 0; state <= 7; state++)
            foreach (bool held in new[] { false, true })
                Near(1, none.Factor(state, held, false), 1e-6, $"no rules: the game's own speed (state {state})");
        var r = new PrKit.WorldTravelRules { FootRun = 2, Vehicle = 3, VehicleSlow = 0.5f, AirshipSlow = 0.25f };
        Near(1, r.Factor(PrKit.WorldTravelRules.Walk, false, false), 1e-6, "walking");
        Near(2, r.Factor(PrKit.WorldTravelRules.Walk, true, false), 1e-6, "the button runs");
        Near(2, r.Factor(PrKit.WorldTravelRules.Walk, false, true), 1e-6, "Default Speed: Run");
        Near(1, r.Factor(PrKit.WorldTravelRules.Walk, true, true), 1e-6, "... and the button walks");
        Near(1, r.Factor(PrKit.WorldTravelRules.Run, true, false), 1e-6, "the run state has its own speed");
        foreach (int v in new[] { PrKit.WorldTravelRules.Airship, PrKit.WorldTravelRules.Ship, PrKit.WorldTravelRules.LowFlying, PrKit.WorldTravelRules.Chocobo })
        {
            Near(3, r.Factor(v, false, true), 1e-6, $"vehicle {v}: Default Speed doesn't matter");
            Near(v == PrKit.WorldTravelRules.Airship ? 0.25 : 0.5, r.Factor(v, true, false), 1e-6, $"vehicle {v}: slow while held");
        }
        Near(1, r.Factor(6, true, true), 1e-6, "a sliding floor stays");
        Near(1, r.Factor(7, true, true), 1e-6, "a speed of its own stays");
    }

    // FF V's SNES ATB (PrKit/Ff5/OriginalAtbRules.cs): the SNES's wait 120 - Agility + Weight / 8, turned into the PR's
    // gauge (127 of 255 = full), by hand from the formula
    static void Ff5AtbRules()
    {
        Eq(100, PrKit.Ff5.OriginalAtbRules.Wait(25, 40, 1f, 0), "Agility 25, Weight 40: 120 - 25 + 5");
        Eq(50, PrKit.Ff5.OriginalAtbRules.Wait(25, 40, 2f, 0), "Haste halves the wait");
        Eq(200, PrKit.Ff5.OriginalAtbRules.Wait(25, 40, 0.5f, 0), "Slow doubles it");
        Eq(160, PrKit.Ff5.OriginalAtbRules.Wait(25, 40, 1f, 60), "a back attack's 60 on top");
        Eq(1, PrKit.Ff5.OriginalAtbRules.Wait(200, 0, 1f, 0), "kept to 1..255");
        Eq(255, PrKit.Ff5.OriginalAtbRules.Wait(0, 2040, 1f, 90), "kept to 1..255 (top)");
        Eq(100, PrKit.Ff5.OriginalAtbRules.Wait(25, 40, 0f, 0), "no magnification (0) leaves the wait");
        Near(28 * 100.0 / 127, PrKit.Ff5.OriginalAtbRules.StartGauge(100, 100f), 1e-4, "wait 100 starts 28 of 127 up");
        Near(-72 * 100.0 / 127, PrKit.Ff5.OriginalAtbRules.StartGauge(200, 100f), 1e-4, "wait 200 starts below empty");
        Near(100, PrKit.Ff5.OriginalAtbRules.StartGauge(1, 100f), 1e-4, "wait 1: full");
        Near(0.01, PrKit.Ff5.OriginalAtbRules.StartGauge(128, 100f), 1e-6, "exactly empty is kept off 0");
        Eq(60, PrKit.Ff5.OriginalAtbRules.OpeningWait(true, false, false, true, false), "back attack: the party waits 60");
        Eq(0, PrKit.Ff5.OriginalAtbRules.OpeningWait(true, false, false, false, true), "back attack: the monsters don't");
        Eq(90, PrKit.Ff5.OriginalAtbRules.OpeningWait(false, true, false, false, true), "the party's preemptive strike: the monsters wait 90");
        Eq(90, PrKit.Ff5.OriginalAtbRules.OpeningWait(false, false, true, true, false), "the enemies' preemptive strike: the party waits 90");
        Eq(0, PrKit.Ff5.OriginalAtbRules.OpeningWait(false, false, false, true, false), "a normal opening: none");
        Near(60 * 100.0 / 127, PrKit.Ff5.OriginalAtbRules.FillPerSecond(60f, 1f), 1e-4, "one fill rate for every unit");
        Near(5, PrKit.Ff5.OriginalAtbRules.SecondsToTurn(50f, 100f, 10f), 1e-6, "half a gauge at 10 a second");
        Eq(0f, PrKit.Ff5.OriginalAtbRules.SecondsToTurn(100f, 100f, 10f), "full: no wait");
        Near(75, PrKit.Ff5.OriginalAtbRules.Rescale(50f, 100f, 2f), 1e-4, "Haste mid-wait: half the rest");
        Near(0, PrKit.Ff5.OriginalAtbRules.Rescale(50f, 100f, 0.5f), 1e-4, "Slow mid-wait: twice the rest");
        Near(-100, PrKit.Ff5.OriginalAtbRules.Rescale(-80f, 100f, 0.5f), 1e-4, "kept to -max");
        Eq(100f, PrKit.Ff5.OriginalAtbRules.Rescale(100f, 100f, 2f), "a full gauge stays full");
        Eq(1f, PrKit.Ff5.OriginalAtbRules.Delay(2), "the default battle speed's turn pause: 1 s");
        Eq(4f, PrKit.Ff5.OriginalAtbRules.Delay(0), "slowest: 4 s");
        Eq(0.25f, PrKit.Ff5.OriginalAtbRules.Delay(9), "past the fastest: 0.25 s");
        Near(2f / 3f, PrKit.Ff5.OriginalAtbRules.ChantTime[13], 1e-6, "Jump's take-off");
        Near(0, PrKit.Ff5.OriginalAtbRules.SongExtra(1f, 0.1f, 1f), 1e-9, "no Haste or Slow: no extra song count");
        Near(0.2, PrKit.Ff5.OriginalAtbRules.SongExtra(1f, 0.1f, 2f), 1e-6, "Haste: an extra 2 x dt");
    }
}
