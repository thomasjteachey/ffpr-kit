using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using PrKit.Events;

// The commands of an SNES event the game shows as scenes of its own (SnesEventPackage.Ops.Scenes, SnesEventVm's
// "unsupported" and ISnesEventScenes; the game plays them in SnesEventScenes.cs), and the vehicles by the story.
static class SceneChecks
{
    static void Eq(string want, string got, string what) { if (want != got) throw new Exception($"{what}: {got}, not {want}"); }

    const string Row = "\"ops\":[{\"mnemonic\":\"SetVehicle\",\"operands\":{\"iValues\":[3,1,10,20,2,3],\"rValues\":[],\"sValues\":[]}}]";

    // the host's half without the game: what it is asked for, in order; a scene ends at once
    sealed class Stage : ISnesEventHost, ISnesEventScenes
    {
        public readonly List<string> Did = new List<string>();
        public bool Back;                                  // the party's room is to be loaded again first
        public SnesEventPackage.PrRoom Room;
        public SnesEventWait Run(SnesEventVm vm, SnesEventInstr ins)
        {
            if (ins.Prim == "tiles") { Did.Add(vm.TileScript(Room) ?? "-"); return null; }
            Did.Add(ins.Prim == "battle" ? $"battle {ins.Arg("pack")}" : ins.Prim + (ins.Prim == "fade" ? "" : $" {ins.Addr}"));
            return null;
        }
        public int CaseWord(SnesEventVm vm, SnesEventInstr ins) => 0;
        public SnesEventWait Before(SnesEventVm vm, SnesEventInstr ins)
        {
            if (!Back || ins.Prim != "wait") return null;
            Back = false;
            Did.Add("back");
            return new SnesEventWait(() => true);
        }
        public SnesEventWait Scene(SnesEventVm vm, SnesEventInstr ins)
        {
            if (!vm.Package.TryOps(ins.Addr, -1, out var ops) || ops.For(vm.State) is not { } row || row.Scenes.Count == 0) return null;
            Did.Add(string.Join("+", row.Scenes.Select(s => s.Script)));
            Back = row.Scenes[^1].Lands < 0;
            return new SnesEventWait(() => true) { Value = Back ? 0 : 1 };
        }
    }

    static SnesEventDialect Dialect()
    {
        using var d = JsonDocument.Parse("{\"game\":\"t\",\"bit_count\":1024,\"word_count\":1,\"ops\":{" +
            "\"CD\":{\"name\":\"call\",\"prim\":\"call\",\"size\":3,\"args\":[[\"event\",\"e\"]]}," +
            "\"F3\":{\"name\":\"tiles\",\"prim\":\"tiles\",\"size\":1,\"args\":[]}," +
            "\"E9\":{\"name\":\"wait\",\"prim\":\"wait\",\"size\":2,\"args\":[[\"frames\",\"b\"]]}," +
            "\"FD\":{\"name\":\"special\",\"prim\":\"unsupported\",\"size\":2,\"args\":[[\"which\",\"b\"]],\"leaves_dark\":[4,5],\"leaves_lit\":[6]}," +
            "\"FF\":{\"name\":\"end\",\"prim\":\"return\",\"size\":1,\"args\":[]}}}");
        return SnesEventDialect.Parse(d.RootElement);
    }

    static SnesEventPackage Package(string code, string more)
    {
        using var p = JsonDocument.Parse("{\"code\":\"" + Convert.ToBase64String(Convert.FromHexString(code)) + "\"," + more + "}");
        return SnesEventPackage.Parse(p.RootElement);
    }

    static (Stage Host, bool Dark) Play(string code, string rows, int bit = -1)
    {
        var d = Dialect();
        var state = new SnesEventState(d.BitCount, d.WordCount);
        if (bit >= 0) state.SetBit(bit, true);
        var host = new Stage();
        var vm = new SnesEventVm(d, Package(code, "\"pr_ops\":{" + rows + "}"), state, host) { SnesMap = 5 };
        vm.Start(0);
        for (int i = 0; i < 50 && vm.Running; i++) vm.Tick();
        if (vm.Running || vm.Error != null) throw new Exception("the event did not end: " + vm.Error);
        return (host, vm.Dark);
    }

    public static void TileChanges()
    {
        // A guard calls the gate, which calls the animation. The guard's next write is unrelated.
        var d = Dialect();
        var p = Package("CD0100F3FFCD0200FFF3F3FFCD0200FFCD0200F3FF", "\"events\":[0,5,9,12,16]");
        var stage = new Stage { Room = new SnesEventPackage.PrRoom() };
        var vm = new SnesEventVm(d, p, new SnesEventState(d.BitCount, d.WordCount), stage);
        string Run()
        {
            stage.Did.Clear();
            vm.Start(0);
            for (int i = 0; i < 50 && vm.Running; i++) vm.Tick();
            if (vm.Running || vm.Error != null) throw new Exception("tile event failed: " + vm.Error);
            return string.Join(",", stage.Did);
        }
        Eq("-,-,-", Run(), "no room binding");
        stage.Room.Shows[3] = ("open", new HashSet<int> { 1 });
        stage.Room.Shows[4] = ("open", new HashSet<int> { 1 });
        Eq("open,open,-", Run(), "shared script while the gate runs");
        stage.Room.Shows[5] = ("close", new HashSet<int> { 1 });
        Eq("-,-,-", Run(), "an ambiguous switch needs its own object");
        stage.Room.Shows.Clear();
        stage.Room.Shows[6] = ("other", new HashSet<int> { 4 });
        Eq("-,-,-", Run(), "do not borrow a script with another write of its own");
        stage.Room.Shows[7] = ("slide", new HashSet<int> { 3 });
        Eq("slide,slide,-", Run(), "the switch delegates to the same helper");
    }

    public static void Curtain()
    {
        static SnesEventInstr Act(int who, params string[] acts) => new SnesEventInstr
        {
            Op = new SnesEventOp { Name = "actor", Prim = "actor", Cls = "" }, Prim = "actor", Object = who,
            Actions = acts.Select(a => new SnesEventAction { Name = a, Args = Array.Empty<int>() }).ToArray(),
        };
        static SnesEventInstr Do(string prim) => new SnesEventInstr { Op = new SnesEventOp { Name = prim, Prim = prim, Cls = "" }, Prim = prim };
        var c = new SnesEventCurtain();
        Eq("False", c.Down.ToString(), "nothing is hidden without a warp");
        c.Lower();
        bool[] setup = { c.Shows(Act(1, "hide")), c.Shows(Act(2, "face_left", "show")), c.Shows(Act(1, "pose")),
                         c.Shows(Do("set")), c.Shows(Do("song")), c.Shows(Act(3, "walk_anim_toggle")) };
        Eq("False,False,False,False,False,False", string.Join(",", setup), "setting up is not seen");
        Eq("True", c.Shows(Act(1, "show")).ToString(), "who is hidden and shown again blinks");
        Eq("True", c.Shows(Act(2, "face_right")).ToString(), "who turns twice looks around");
        c.Lift();
        c.Lower();
        Eq("False", c.Shows(Act(1, "hide")).ToString(), "the next room starts anew");
        foreach (var move in new[] { "move", "jump", "spin", "spin_fast" }) Eq("True", c.Shows(Act(5, move)).ToString(), move);
        foreach (var seen in new[] { "message", "choice", "battle", "wait", "shake", "flash" }) Eq("True", c.Shows(Do(seen)).ToString(), seen);
        Eq("True,False", $"{SnesEventCurtain.Asks(Do("message"))},{SnesEventCurtain.Asks(Do("wait"))}", "only what is answered shows a black screen");
    }

    public static void WarpFromBlack()
    {
        // on a black screen: a warp that fades in by itself, then one that doesn't
        static string Go(string code, bool curtain)
        {
            using var j = JsonDocument.Parse("{\"game\":\"t\",\"bit_count\":8,\"word_count\":1," + (curtain ? "\"rooms_open_black\":true," : "") +
                "\"ops\":{\"FE\":{\"name\":\"map\",\"prim\":\"warp\",\"size\":3,\"args\":[[\"map\",\"b\"],[\"fades\",\"b\"]]}," +
                "\"FF\":{\"name\":\"end\",\"prim\":\"return\",\"size\":1,\"args\":[]}}}");
            var d = SnesEventDialect.Parse(j.RootElement);
            var host = new Stage();
            var vm = new SnesEventVm(d, Package(code, "\"pr_ops\":{}"), new SnesEventState(d.BitCount, d.WordCount), host) { SnesMap = 5 };
            vm.Start(0);
            vm.OnBlack();
            for (int i = 0; i < 50 && vm.Running; i++) vm.Tick();
            if (vm.Running || vm.Error != null) throw new Exception("the event did not end: " + vm.Error);
            return string.Join(",", host.Did) + (vm.Dark ? " dark" : " lit");
        }
        Eq("warp 0,fade lit", Go("FE0701FF", false), "without a curtain the picture comes on with the warp");
        Eq("warp 0 lit", Go("FE0701FF", true), "with one the room is lit once it is set up");
        Eq("warp 0 dark", Go("FE0700FF", true), "a warp that doesn't fade leaves the screen black");
    }

    public static void LightByCommand()
    {
        // FF V's way: each command says what it does to the light ("light")
        static string Go(string code)
        {
            using var j = JsonDocument.Parse("{\"game\":\"t\",\"bit_count\":8,\"word_count\":1,\"rooms_open_black\":{\"set_up\":[\"tiles\"]}," +
                "\"ops\":{\"E0\":{\"name\":\"map\",\"prim\":\"warp\",\"size\":2,\"light\":\"in\",\"args\":[[\"map\",\"b\"]]}," +
                "\"E1\":{\"name\":\"map_cut\",\"prim\":\"warp\",\"size\":2,\"light\":\"keep\",\"args\":[[\"map\",\"b\"]]}," +
                "\"E3\":{\"name\":\"map_fade_out\",\"prim\":\"warp\",\"size\":2,\"light\":\"out\",\"args\":[[\"map\",\"b\"]]}," +
                "\"C3\":{\"name\":\"fade_in\",\"prim\":\"fade\",\"size\":1,\"light\":\"in\",\"args\":[]}," +
                "\"C4\":{\"name\":\"fade_out\",\"prim\":\"fade\",\"size\":1,\"light\":\"out\",\"args\":[]}," +
                "\"EA\":{\"name\":\"map_title\",\"prim\":\"nop\",\"size\":1,\"light\":\"in\",\"args\":[]}," +
                "\"FF\":{\"name\":\"end\",\"prim\":\"return\",\"size\":1,\"args\":[]}}}");
            var d = SnesEventDialect.Parse(j.RootElement);
            Eq("True,True", $"{d.RoomsOpenBlack},{d.SetUp.Contains("tiles")}", "the dialect's own list");
            var host = new Stage();
            var vm = new SnesEventVm(d, Package(code, "\"pr_ops\":{}"), new SnesEventState(d.BitCount, d.WordCount), host) { SnesMap = 5 };
            vm.Start(0);
            for (int i = 0; i < 50 && vm.Running; i++) vm.Tick();
            if (vm.Running || vm.Error != null) throw new Exception("the event did not end: " + vm.Error);
            return string.Join(",", host.Did) + (vm.Dark ? " dark" : " lit");
        }
        Eq("warp 0 lit", Go("E007FF"), "fades out and in");
        Eq("warp 0 dark", Go("E307FF"), "leaves the room black");
        Eq("warp 0,fade lit", Go("E307C3FF"), "until the event lights it");
        Eq("fade,warp 1 dark", Go("C4E107FF"), "a room cut to on a black screen");
        Eq("warp 0 lit", Go("E107FF"), "and on a lit one");
        Eq("warp 0,fade lit", Go("E307EAFF"), "a map's title is seen");
        Eq("fade,warp 1 lit", Go("C4E007FF"), "the warp that lights the room does so from black too");
        var tiles = new SnesEventInstr { Op = new SnesEventOp { Name = "tiles", Prim = "tiles", Cls = "" }, Prim = "tiles" };
        var c = new SnesEventCurtain();
        c.Lower();
        Eq("True,False", $"{c.Shows(tiles)},{c.Shows(tiles, new[] { "tiles" })}", "tiles that take no time are setting up");
    }

    public static void Plays()
    {
        const string flight = "\"0\":{\"scenes\":[{\"map\":1,\"point\":2,\"script\":\"up\"},{\"map\":3,\"script\":\"over\"}]}";
        var (host, dark) = Play("FD04E905FF", flight);
        Eq("up+over,back,wait 2", string.Join(",", host.Did), "the scenes, then the room again for what needs it");
        Eq("True", dark.ToString(), "a scene that ends black");
        (host, dark) = Play("FD05FD06E905FF", "\"2\":{\"lit\":true,\"scenes\":[{\"script\":\"a\"}]},\"0\":{\"scenes\":[{\"script\":\"b\"}]}");
        Eq("b,a,back,wait 4", string.Join(",", host.Did), "one after the other: the room only once");
        Eq("False", dark.ToString(), "the second ends with the picture on");
        (host, dark) = Play("FD04E905FF", "\"0\":{\"scenes\":[{\"script\":\"rise\",\"lands\":9}]}");
        Eq("rise,wait 2", string.Join(",", host.Did), "a scene that leaves the party somewhere: no way back");
        Eq("False", dark.ToString(), "where the picture is on");
        (host, _) = Play("FD04E905FF", "\"0\":{\"fight\":236,\"scenes\":[{\"script\":\"after\"}]}");
        Eq("battle 236,after,back,wait 2", string.Join(",", host.Did), "a fight begins it");
    }

    public static void ByTheStory()
    {
        const string rows = "\"0\":{\"when\":[[700,0]],\"scenes\":[{\"script\":\"there\"}],\"bits\":[[700,1]],\"else\":{\"scenes\":[{\"script\":\"back\"}]}}";
        Eq("there,back,wait 2", string.Join(",", Play("FD04E905FF", rows).Host.Did), "the row that holds");
        Eq("back,back,wait 2", string.Join(",", Play("FD04E905FF", rows, 700).Host.Did), "the other one");

        var d = Dialect();
        var state = new SnesEventState(d.BitCount, d.WordCount);
        var p = Package("FF", "\"vehicle_rows\":[[3,600,10],[4,601,8],[4,602,9]],\"vehicle_calls\":{\"3\":\"on it\"},\"vehicles_stay\":[6],\"scene_back\":{\"40\":2}," +
                              "\"pr_ops\":{\"0\":{" + Row + ",\"ride\":4,\"left\":true,\"ahead\":true,\"skip\":true,\"lit\":true}}");
        if (!p.TryOps(0, -1, out var row) || row.Ride != 4 || !row.Left || !row.Ahead || !row.Skip || !row.Lit || row.Fight != -1) throw new Exception("a row's words");
        if (p.VehicleCalls[3] != "on it" || !p.VehiclesStay.Contains(6) || p.SceneBack[40] != 2) throw new Exception("the package's words");
        Eq("3 4", $"{p.Vehicle(state, 3)} {p.Vehicle(state, 4)}", "each as it is at first");
        Eq("3", p.Meant(state, row.Main[0]).I[0].ToString(), "and in an op");
        state.SetBit(600, true); state.SetBit(601, true);
        Eq("10 8", $"{p.Vehicle(state, 3)} {p.Vehicle(state, 4)}", "fitted out");
        state.SetBit(602, true);
        Eq("10 9 6", $"{p.Vehicle(state, 3)} {p.Vehicle(state, 4)} {p.Vehicle(state, 6)}", "the last that holds");
        var op = p.Meant(state, row.Main[0]);
        Eq("10 10 20, 3 10 20", $"{op.I[0]} {op.I[2]} {op.I[3]}, {row.Main[0].I[0]} {row.Main[0].I[2]} {row.Main[0].I[3]}", "the op of the story, the row as it was");
    }
}
