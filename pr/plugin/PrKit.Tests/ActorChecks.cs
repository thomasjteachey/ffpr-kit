using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using PrKit.Events;

// What the people of a scene do and how long it takes, where the dialect says ("actors": SnesEventVm, SnesActorPlan; the
// game plays it in SnesActors).
static class ActorChecks
{
    static void Eq(string want, string got, string what) { if (want != got) throw new Exception($"{what}: {got}, not {want}"); }

    // keeps what it is asked to do as the plan the game's host would gather
    sealed class PlanHost : ISnesEventHost
    {
        public readonly SnesActorPlan Plan = new SnesActorPlan();
        public SnesEventWait Run(SnesEventVm vm, SnesEventInstr ins)
        {
            if (ins.Prim == "wait") Plan.Wait(ins.Arg("frames"));
            if (ins.Prim == "actor")
                Plan.Add(ins.Actions.Select(a => new SnesAct { Entity = vm.Dialect.IsParty(ins.Object) ? SnesActorPlan.Party : 9000 + ins.Object,
                                                              Name = a.Name, Args = a.Args, Frames = a.Frames, Still = a.Still }),
                         ins.Actions.Max(a => a.Frames), ins.Wait);
            return null;
        }
        public int CaseWord(SnesEventVm vm, SnesEventInstr ins) => 0;
    }

    static string Play(string code)
    {
        const string npc = "[[\"move\",0,1],[\"move\",1,1],[\"move\",2,1],[\"move\",3,1],[\"face_up\"],[\"face_right\"],[\"face_down\"],[\"face_left\"]," +
                           "[\"toggle\"],[\"jump\"],[\"spin\"],[\"spin_fast\"],[\"pose\",5],[\"pose\",4],[\"pose\",6],[\"pose\",7]]";
        const string party = "[[\"move\",0,1],[\"move\",1,1],[\"move\",2,1],[\"move\",3,1],[\"face_up\"],[\"face_right\"],[\"face_down\"],[\"face_left\"]," +
                             "[\"hide\"],[\"show\"],[\"pose\",5],[\"pose\",4],[\"pose\",6],[\"pose\",7],[\"walk_anim_toggle\"],[\"spin_toggle\"]]";
        using var dd = JsonDocument.Parse("{\"game\":\"t\",\"bit_count\":1024,\"word_count\":1,\"npc_switches_at_load\":true," +
            "\"queue\":{\"first\":-1,\"last\":-1,\"party_first\":12,\"camera\":-1,\"npc_first\":0}," +
            "\"byte_actions\":{\"first\":0,\"last\":207,\"obj_shift\":4,\"action_mask\":15,\"tables\":{\"default\":" + npc + ",\"12\":" + party + "}}," +
            "\"actors\":{\"npc\":64,\"party\":16,\"party_fast\":8,\"poses\":{\"4\":[\"HandUp\",0],\"7\":[\"Down\",0]}}," +
            "\"ops\":{\"EB\":{\"name\":\"block\",\"prim\":\"block\",\"size\":3,\"args\":[[\"count\",\"b\"],[\"length\",\"b\"]]}," +
            "\"D7\":{\"name\":\"speed_toggle\",\"prim\":\"party_hurry\",\"size\":1,\"args\":[]}," +
            "\"E9\":{\"name\":\"wait\",\"prim\":\"wait\",\"size\":2,\"args\":[[\"frames\",\"b\"]]}," +
            "\"FE\":{\"name\":\"warp\",\"prim\":\"warp\",\"size\":2,\"args\":[[\"map\",\"b\"]]}," +
            "\"FF\":{\"name\":\"end\",\"prim\":\"return\",\"size\":1,\"args\":[]}}}");
        using var pd = JsonDocument.Parse("{\"code\":\"" + Convert.ToBase64String(Convert.FromHexString(code)) + "\",\"maps\":{" +
            "\"5\":{\"npcs\":[[0,1,1,100,600,0],[1,2,1,101,601,2]]},\"6\":{\"npcs\":[[0,1,1,100,602,3]]}}}");
        var d = SnesEventDialect.Parse(dd.RootElement);
        if (d.Poses[7] != ("Down", 0f)) throw new Exception("the poses");
        var state = new SnesEventState(d.BitCount, d.WordCount);
        state.SetBit(600, true);
        var host = new PlanHost();
        var vm = new SnesEventVm(d, SnesEventPackage.Parse(pd.RootElement), state, host) { SnesMap = 5 };
        vm.Start(0);
        for (int i = 0; i < 100 && vm.Running; i++) vm.Tick();
        if (vm.Running || vm.Error != null) throw new Exception("the event did not end: " + vm.Error);
        return host.Plan.ToString();
    }

    public static void Times()
    {
        Eq("64f e9000 move(1,1), e9001 move(2,1); 64f e9000 move(1,1), e9001 move(2,1); 30f",
           Play("EB020201" + "12" + "E91E" + "FF"), "a block run twice, by the slower of the two, and a wait");
        Eq("16f e9001 face_left; 32f e9001 jump; 16f e9001 spin; 32f e9001 spin_fast; 16f e9001 pose(7); 0f e9002 spin; 16f party move(1,1); 1f party face_up",
           Play("17191A1B1F2AC1C4FF"), "each alone, by the figure's pace; nobody has slot 2");
        Eq("16f party move(1,1); 8f party move(1,1); 16f party move(1,1)", Play("C1D7C1D7C1FF"), "the party hurries");
        Eq("1f party walk_anim_toggle; 64f e9000 move(0,1) still; 16f party move(3,1) still; 1f party walk_anim_toggle; 64f e9000 move(0,1)",
           Play("CE00C3CE00FF"), "steps that turn nobody");
        Eq("1f party whirl(1); 1f party whirl(0)", Play("CFCFFF"), "round and round, and no more");
        Eq("64f e9000 hide; 16f e9001 show; 64f e9000 show", Play("081808FF"), "each shown or hidden by how it stands");
        Eq("1f party walk_anim_toggle; 8f party move(0,1) still; 8f e9000 move(0,1); 16f party move(0,1)", Play("CED7C0FE0600C0FF"),
           "a new map ends the hurry and the steps that turn nobody; its people have their own pace");
    }

    public static void Numbers()
    {
        Eq("-1 1 -1 3 -1 1 -1 3", string.Join(" ", Enumerable.Range(0, 8).Select(SnesActorPlan.JumpTo)), "where each facing jumps");
        Eq("0 3 6 8 11 13 15 17 19 20 21 23 23 24 25 25 25 25 25 24 23 23 21 20 19 17 15 13 11 8 6 3",
           string.Join(" ", Enumerable.Range(0, 32).Select(i => Near(SnesActorPlan.Height(i / 32.0), i))), "the height of a jump, a row of the game's table");
        Eq("3 0 1 2", string.Join(" ", Enumerable.Range(0, 4).Select(i => SnesActorPlan.Side(false, (i + .5) / 4))), "a turn");
        Eq("2 2 3 0 1 2 2 2", string.Join(" ", Enumerable.Range(0, 8).Select(i => SnesActorPlan.Side(true, (i + .5) / 8))), "a fast one");
        Eq("2 3 0 1 2", string.Join(" ", Enumerable.Range(0, 5).Select(i => SnesActorPlan.Whirl(8 * i))), "the party's");
    }

    // the table's own number where the curve is within a pixel of it
    static int Near(double height, int i)
    {
        int[] table = { 0, 3, 6, 8, 11, 13, 15, 17, 19, 20, 21, 23, 23, 24, 25, 25, 25, 25, 25, 24, 23, 23, 21, 20, 19, 17, 15, 13, 11, 8, 6, 3 };
        return Math.Abs(height - table[i]) <= 1 ? table[i] : (int)Math.Round(height);
    }
}
