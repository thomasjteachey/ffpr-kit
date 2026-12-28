using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using PrKit.Ai;
using PrKit.Ff5;

// PrKit/Ff5/SnesAiFf5.cs: FF V's monster scripts on the kit's AI host.
static class SnesAiFf5Checks
{
    static void Eq<T>(T want, T got, string what)
    {
        if (!EqualityComparer<T>.Default.Equals(want, got)) throw new Exception($"{what}: want {want}, got {got}");
    }

    // ---- a small package: monsters 1 (scripted), 2 (its other form), 3 (one that keeps the PR's script) --------------------
    // attacks are PR abilities of their number plus 1000; status conditions their "byte * 8 + bit" plus 100
    static SnesAiFf5 Dialect(string turns, string reactions = "[]")
    {
        string all = string.Join(",", Enumerable.Range(0, 256).Select(a => $"\"{a}\":{(a == 0xEE ? 0 : 1000 + a)}"));
        string status = string.Join(",", from b in Enumerable.Range(0, 4) from k in Enumerable.Range(0, 8) where b != 3 || k is 0 or 5 or 7
                                         select $"\"{b}.{k}\":{100 + 8 * b + k}") + ",\"jump\":200";
        var d = new SnesAiFf5();
        using var doc = JsonDocument.Parse($@"{{""script"":255,""nothing"":608,""fight"":381,""charmed_fight"":721,
            ""monsters"":{{""11"":1,""12"":2,""13"":3}},""run"":[11,12],""scripts"":{{""1"":{{""t"":{turns},""r"":{reactions}}},""2"":{{""t"":{turns},""r"":[]}}}},
            ""control"":{{""1"":[255,255,36,255]}},""attacks"":{{{all}}},""aim"":{{""36"":8,""18"":0,""37"":72,""38"":0}},""special"":{{""1"":[500,501]}},
            ""own"":{{""1"":{{""t0:40"":[601,602]}}}},""stage"":{{""11"":{{""0540"":[[700]]}},""12"":{{""0580"":[[701]]}}}},""forms"":{{""700"":12,""701"":11}},""adds"":{{}},
            ""leaves"":[],""lines"":{{""7"":[""MSG_A"",""MSG_B""]}},""formations"":{{""9"":[[1,2,3,-1,-1,-1,-1,-1],160]}},""status"":{{{status}}},
            ""elements"":{{""1"":1,""5"":128}},""people"":{{""21"":0,""22"":1,""23"":2,""24"":3}},""hits"":{{""1036"":36}},""items"":{{""4"":227}},
            ""commands"":{{""1036"":43,""1"":4}}}}");
        d.Load(doc.RootElement);
        return d;
    }

    static SnesAiBattle Fight(SnesAiFf5 d, params int[] monsters)
    {
        var b = new SnesAiBattle { Party = 9, Rng = new Random(3) };
        for (int k = 0; k < 4; k++) b.Units.Add(new SnesAiUnit { Party = true, Slot = k, PrId = 21 + k, Hp = 100, MaxHp = 100, Alive = true, Present = true, BackRow = k > 1 });
        for (int k = 0; k < monsters.Length; k++) b.Units.Add(new SnesAiUnit { Slot = k, PrId = monsters[k], Hp = 800, MaxHp = 800, Alive = true, Present = true });
        d.Start(b);
        return b;
    }

    static string Say(SnesAiPlan p) => p == null ? "none" : string.Join(" ", p.Acts.Select(a => a.Ability));

    public static void Turns()
    {
        // set 0 while its HP is under 400, else set 1: two attacks, a group with a variable and a flag, a choice
        var d = Dialect("[[\"010D0002FE\",\"33FE\"],[\"020D9001FE\",\"32FE\"],[\"03000005FE\",\"34FE\"],[\"00FE\",\"2425FDF40005FDF703F0263028FD303030FF\"]]"
            );
        var b = Fight(d, 11, 13);
        var me = b.Monsters.First();
        Eq("1036", Say(d.Turn(b, me)), "the first step");
        Eq("1037", Say(d.Turn(b, me)), "the second");
        Eq(0, (int)SnesAiFf5.S(b).Vars[0], "a variable not set yet");
        Eq("1038 1048 601 602", Say(d.Turn(b, me)).Replace("1040", "601 602"), "a group, after the variable");
        Eq(5, (int)SnesAiFf5.S(b).Vars[0], "the variable");
        Eq("1052", Say(d.Turn(b, me)), "a set that asks for the variable comes first");
        SnesAiFf5.S(b).Vars[0] = 0;
        Eq("1036", Say(d.Turn(b, me)), "back in the set: from its start");
        me.Hp = 399;
        Eq("1050", Say(d.Turn(b, me)), "under 400 HP");
        me.Conditions.Add(101);
        Eq("1051", Say(d.Turn(b, me)), "a status of its own");
        Eq(null, d.Turn(b, b.Monsters.Last()), "a monster that keeps the PR's script");
        Eq(false, d.Runs(13), "it isn't the host's");
        Eq(255, d.Shim, "the shim's script");
    }

    public static void Acts()
    {
        var d = Dialect("[[\"00FE\",\"FDF31500FD242424FDF60007FDF31200242581FDF20540EEFE\"]]");
        var b = Fight(d, 11, 12);
        var me = b.Monsters.First();
        var p = d.Turn(b, me);
        Eq("1036", Say(p), "one attack");
        Eq(true, p.Acts[0].Targets.Count == 1 && p.Acts[0].Targets[0].BackRow, "at one in the back row");
        p = d.Turn(b, me);
        Eq("char0(21) char1(22)", string.Join(" ", p.Acts[0].Targets), "at the whole front row");
        Eq("MSG_A MSG_B", string.Join(" ", p.LinesOf(0)), "its line's keys");
        Eq(4, d.Turn(b, me).Acts[0].Targets.Count, "an attack that hits all");
        Eq("500", Say(d.Turn(b, me)), "its own attack");
        p = d.Turn(b, me);
        Eq("700", Say(p), "another form comes in by the PR's ability");
        me.Conditions.Add(100 + 8 + 4);
        p = d.Turn(b, me);
        Eq("1036", Say(p), "confused: one of its control attacks");
        Eq(false, p.Acts[0].Targets[0].Party, "at its own side");
        me.Conditions.Add(100 + 8 + 3);
        Eq("1128", Say(d.Turn(b, me)), "berserk: Fight");
        foreach (var u in b.PartyUnits.Where(u => u.Slot != 2)) u.Conditions.Add(200);
        me.Conditions.Clear();
        for (int n = 0; n < 8; n++)
            foreach (var a in d.Turn(b, me).Acts.Where(a => a.Targets != null))
                Eq("char2(23)", string.Join(" ", a.Targets), "the ones who jumped can't be hit");
    }

    public static void Reactions()
    {
        // magic with fire in it; an item; its fall when it is alone; damage
        var d = Dialect("[[\"00FE\",\"24FF\"]]", "[[\"06002B01FE\",\"24FE\"],[\"0900E300FE\",\"25FE\"],[\"0F00000004000000FE\",\"2426FE\"],[\"0E000000FE\",\"27FF\"]]");
        var b = Fight(d, 11, 13);
        var me = b.Monsters.First();
        SnesAiHit Hit(int ability = -1, int item = -1, int[] elements = null, bool damaged = false) =>
            new SnesAiHit { Attacker = b.PartyUnits.First(), Ability = ability, Item = item, Elements = elements, Damaged = damaged };
        Eq("1036", Say(d.Counter(b, me, Hit(1036, elements: new[] { 1 }))), "a fire spell");
        Eq("none", Say(d.Counter(b, me, Hit(1036, elements: new[] { 5 }))), "another element");
        Eq("none", Say(d.Counter(b, me, Hit(1, elements: new[] { 1 }))), "a fire blade");
        Eq("1037", Say(d.Counter(b, me, Hit(item: 4))), "an item");
        Eq("1039", Say(d.Counter(b, me, Hit(1, damaged: true))), "damage");
        me.Conditions.Add(100 + 8 + 6);
        Eq("none", Say(d.Counter(b, me, Hit(1, damaged: true))), "asleep");
        me.Conditions.Clear();
        me.Hp = 0; me.Alive = false;
        Eq("1039", Say(d.Counter(b, me, Hit(1, damaged: true))), "it falls beside another: once 0F was asked, the sets after it count too");
        Eq("none", Say(d.Counter(b, me, Hit(1))), "and without damage none holds");
        b.Monsters.Last().Alive = false;
        Eq("1036", Say(d.Counter(b, me, Hit(1, damaged: true))), "the last one falls: the first step of that set");
    }

    // ---- against the ROM's own code: tools/romjudge/ai_ff5.py wrote the battles and what the ROM did in each --------------
    const int Tries = 200;      // the dialect's own rolls of a battle
    const double Often = 0.45;  // of them: what the ROM's own rolls show too, when it had enough (Enough of its sixteen)
    const int Enough = 12;

    sealed class Case { public SnesAiBattle Battle; public SnesAiUnit Self; public SnesAiHit Hit; }

    static int[] Ints(JsonElement e) => e.EnumerateArray().Select(x => x.GetInt32()).ToArray();

    static Case Make(SnesAiFf5 d, JsonElement c, Dictionary<int, int> status)
    {
        var b = new SnesAiBattle { Party = c.GetProperty("formation").GetInt32(), Rng = new Random(1) };
        SnesAiUnit self = null;
        foreach (var u in c.GetProperty("units").EnumerateArray())
        {
            bool party = u.TryGetProperty("person", out var person);
            var bits = Ints(u.GetProperty("status"));
            var x = new SnesAiUnit
            {
                Party = party, Slot = u.GetProperty("slot").GetInt32(), PrId = 1 + (party ? person : u.GetProperty("monster")).GetInt32(),
                Hp = u.GetProperty("hp").GetInt32(), MaxHp = u.GetProperty("max").GetInt32(), Present = true, Alive = u.GetProperty("alive").GetBoolean(),
                BackRow = party && u.GetProperty("back").GetBoolean(),
            };
            foreach (var (bit, condition) in status)
                if (bit >= 0 && (bits[bit / 8] >> (bit % 8) & 1) != 0) x.Conditions.Add(condition);
            if (u.GetProperty("jump").GetBoolean()) x.Conditions.Add(status[-1]);
            b.Units.Add(x);
            if (!party && x.Slot == c.GetProperty("self").GetInt32()) self = x;
        }
        d.Start(b);
        Ints(c.GetProperty("vars")).Select(v => (byte)v).ToArray().CopyTo(SnesAiFf5.S(b).Vars, 0);
        Ints(c.GetProperty("flags")).Select(v => (byte)v).ToArray().CopyTo(SnesAiFf5.S(b).Flags, 0);
        var made = new Case { Battle = b, Self = self };
        if (c.TryGetProperty("hit", out var h))
            made.Hit = new SnesAiHit
            {
                Command = h.GetProperty("command").GetInt32(), Ability = h.GetProperty("attack").GetInt32(), Item = h.GetProperty("item").GetInt32(),
                Damaged = h.GetProperty("damaged").GetBoolean(),
                Elements = Enumerable.Range(0, 8).Select(k => 1 << k).Where(e => (h.GetProperty("elements").GetInt32() & e) != 0).ToArray(),
            };
        else
        {
            var m = SnesAiFf5.M(b, self);
            m.Set = c.GetProperty("set").GetInt32();
            m.At = c.GetProperty("at").GetInt32();
        }
        return made;
    }

    // an act as the ROM's two bytes of targets have it, the first member of a side in bit 7
    static string Act(int attack, int party, int monsters) => $"{attack:X2}>{party:X2}/{monsters:X2}";
    static string Act(SnesAiAct a) => Act(a.Ability - 1000, (a.Targets ?? new List<SnesAiUnit>()).Where(t => t.Party).Aggregate(0, (m, t) => m | 0x80 >> t.Slot),
                                          (a.Targets ?? new List<SnesAiUnit>()).Where(t => !t.Party).Aggregate(0, (m, t) => m | 0x80 >> t.Slot));

    // What the ROM's attack comes to once it is made (CheckRetarget): one at a fighter that can't be hit goes to any other of
    // its side (null here), one at a whole side reaches those who can.
    static string Made(JsonElement a, JsonElement c)
    {
        int party = 0, monsters = 0;
        foreach (var u in c.GetProperty("units").EnumerateArray())
        {
            var s = Ints(u.GetProperty("status"));
            if (!u.GetProperty("alive").GetBoolean() || (s[0] & 0xC0) != 0 || (s[3] & 0x81) != 0 || u.GetProperty("jump").GetBoolean()) continue;
            if (u.TryGetProperty("person", out _)) party |= 0x80 >> u.GetProperty("slot").GetInt32();
            else monsters |= 0x80 >> u.GetProperty("slot").GetInt32();
        }
        int p = a[1].GetInt32() & party, m = a[2].GetInt32() & monsters;
        return p == 0 && m == 0 && (party != 0 || a[1].GetInt32() == 0) && (monsters != 0 || a[2].GetInt32() == 0) ? null : Act(a[0].GetInt32(), p, m);
    }

    static string Turn(SnesAiFf5 d, JsonElement c, Dictionary<int, int> status)
    {
        var rom = c.GetProperty("rom").EnumerateArray().ToList();
        if (rom.Any(r => r.TryGetProperty("error", out _))) return "the ROM's turn has no end: " + rom.First(r => r.TryGetProperty("error", out _)).GetProperty("error");
        int length = rom[0].GetProperty("acts").GetArrayLength();
        var mine = new List<Dictionary<string, int>>();
        SnesAiPlan plan = null;
        for (int n = 0; n < Tries; n++)
        {
            var t = Make(d, c, status);
            t.Battle.Rng = new Random(n);
            plan = d.Turn(t.Battle, t.Self);
            if (n == 0)
            {
                var m = SnesAiFf5.M(t.Battle, t.Self);
                if (plan.Trace.Contains("no set holds")) return rom[0].GetProperty("set").GetInt32() >= 10 ? null : $"no set holds; the ROM: {rom[0].GetProperty("set")}";
                string At(int set, int at, IEnumerable<int> vars, IEnumerable<int> flags) => $"set {set} next {at} vars {string.Join(" ", vars)} flags {string.Join(" ", flags)}";
                string want = At(rom[0].GetProperty("set").GetInt32(), rom[0].GetProperty("next").GetInt32(), Ints(rom[0].GetProperty("vars")), Ints(rom[0].GetProperty("flags")));
                string got = At(m.Set, m.At, SnesAiFf5.S(t.Battle).Vars.Select(v => (int)v), SnesAiFf5.S(t.Battle).Flags.Select(v => (int)v));
                if (want != got) return $"{got}; the ROM: {want}";
            }
            var acts = plan.Acts.Where(a => a.Ability != 608).ToList();
            if (acts.Count != length) return $"{acts.Count} attacks; the ROM: {length}";
            for (int k = 0; k < acts.Count; k++)
            {
                if (mine.Count <= k) mine.Add(new Dictionary<string, int>());
                string a = Act(acts[k]);
                mine[k][a] = mine[k].GetValueOrDefault(a) + 1;
            }
        }
        for (int k = 0; k < length; k++)
        {
            var theirs = rom.Select(r => Made(r.GetProperty("acts")[k], c)).Where(a => a != null).ToList();
            var moved = rom.Select(r => r.GetProperty("acts")[k]).Where(a => Made(a, c) == null).Select(a => $"{a[0].GetInt32():X2}>").ToHashSet();
            var strange = theirs.Distinct().Where(a => !mine[k].ContainsKey(a)).ToList();
            var extra = mine[k].Where(p => theirs.Count >= Enough && p.Value > Tries * Often && !theirs.Contains(p.Key) && !moved.Contains(p.Key.Substring(0, 3))).Select(p => p.Key).ToList();
            if (strange.Count > 0 || extra.Count > 0)
                return $"attack {k}: {string.Join(" ", mine[k].Keys.OrderBy(x => x))}; the ROM: {string.Join(" ", theirs.Distinct().OrderBy(x => x))}";
        }
        return null;
    }

    static string Reaction(SnesAiFf5 d, JsonElement c, Dictionary<int, int> status)
    {
        var rom = c.GetProperty("rom")[0];
        if (rom.TryGetProperty("error", out var e)) return "the ROM's check has no end: " + e;
        var t = Make(d, c, status);
        var why = new List<string>();
        int got = d.Reacts(t.Battle, t.Self, t.Hit, why), want = rom.GetProperty("set").GetInt32();
        return got == want ? null : $"set {got}; the ROM: {want}";
    }

    public static int Judge(string path)
    {
        using var doc = JsonDocument.Parse(File.ReadAllBytes(path));
        var dialect = new SnesAiFf5();
        dialect.Load(doc.RootElement.GetProperty("dialect"));
        var status = doc.RootElement.GetProperty("dialect").GetProperty("status").EnumerateObject()
            .ToDictionary(p => p.Name == "jump" ? -1 : int.Parse(p.Name.Split('.')[0]) * 8 + int.Parse(p.Name.Split('.')[1]), p => p.Value.GetInt32());
        int n = 0, bad = 0;
        foreach (var c in doc.RootElement.GetProperty("cases").EnumerateArray())
        {
            n++;
            bool reaction = c.GetProperty("reaction").GetBoolean();
            string wrong;
            try { wrong = reaction ? Reaction(dialect, c, status) : Turn(dialect, c, status); }
            catch (Exception e) { wrong = e.ToString(); }
            if (wrong == null) continue;
            if (++bad <= 40) Console.WriteLine($"battle {n - 1}: monster {c.GetProperty("monster")} {(reaction ? "reacts" : $"turn (set {c.GetProperty("set")} at {c.GetProperty("at")})")}: {wrong}");
        }
        Console.WriteLine($"{n - bad} of {n} battles as the ROM's own code plays them");
        return bad == 0 ? 0 : 1;
    }
}
