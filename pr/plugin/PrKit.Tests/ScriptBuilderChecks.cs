using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using PrKit.Events;

// The PR scripts the event VM writes (PrScriptBuilder): who walks beside whom.
static class ScriptBuilderChecks
{
    static void Is(bool ok, string what) { if (!ok) throw new Exception(what); }

    // the main code's instructions, and each puppet block's (track, entity, not waited for)
    static (string Main, string Blocks) Read(PrScriptBuilder script)
    {
        using var doc = JsonDocument.Parse(script.ToJson());
        var ops = doc.RootElement.GetProperty("Mnemonics").EnumerateArray()
            .Select(o => (Name: o.GetProperty("mnemonic").GetString(), Kind: o.GetProperty("type").GetInt32(),
                          I: o.GetProperty("operands").GetProperty("iValues").EnumerateArray().Select(v => v.GetInt32()).ToArray())).ToList();
        var blocks = new List<string>();
        for (int n = 0; n < ops.Count; n++)
            if (ops[n].Name == "SetPuppet") blocks.Add($"{ops[n].I[0]},{ops[n].I[1]},{ops.Skip(n).First(o => o.Name == "ExecPuppet").I[0]}");
        return (string.Join(" ", ops.Where(o => o.Kind == 1 && o.Name != "Nop").Select(o => o.Name)), string.Join(" ", blocks));
    }

    static List<PrScriptBuilder.Op> Walk() => new List<PrScriptBuilder.Op> { PrScriptBuilder.Make("Move", new object[] { 1, 2 }) };

    static void Reads(PrScriptBuilder script, string main, string blocks, string what)
    {
        var got = Read(script);
        Is(got.Main == main && got.Blocks == blocks, $"{what}: {got.Main} | {got.Blocks}");
    }

    public static void Walks()
    {
        var s = new PrScriptBuilder("t");
        s.Puppet(3, Walk(), false); s.Puppet(4, Walk(), false); s.Puppet(-1001, Walk(), true); s.Add("Msg"); s.Add("ChangeMap");
        Reads(s, "Call Call Call Msg ChangeMap Exit", "0,3,1 1,4,1 2,-1001,0", "the last one is waited for, with everybody");
        s.Clear();
        s.Puppet(3, Walk(), false); s.Add("Msg"); s.Puppet(3, Walk(), false);
        Reads(s, "Call Msg FinishPuppet Call FinishPuppet Exit", "0,3,1 0,3,1", "somebody's next order, and the scene's end");
        s.Clear();
        s.Puppet(3, Walk(), false); s.Add("EncountBoss");
        Reads(s, "Call FinishPuppet EncountBoss Exit", "0,3,1", "a battle");
        s.Clear();
        s.Puppet(-1001, Walk(), false); s.Puppet(-3, Walk(), true);
        Reads(s, "Call FinishPuppet Call Exit", "0,-1001,1 1,-3,0", "a place in the party may be that character");
        s.Clear();
        s.Jolt(0.033); s.Jolt(0.033); s.Add("Msg"); s.Jolt(0.033);
        Reads(s, "Shake Wait Wait Shake Msg Shake Wait Shake Exit", "", "jolts in a row are one shake");
        s.Clear();
        s.Puppet(-1001, Walk(), false, view: Walk()); s.Puppet(3, Walk(), false); s.Puppet(-1001, Walk(), true, view: Walk());
        Reads(s, "Call Call FinishPuppet Call Exit", "0,-1001,1 1,0,1 2,3,1 0,-1001,0 1,0,0", "the view goes with the party, on a track of its own");
        s.Clear();
        s.Add("Msg"); s.Puppet(3, Walk(), false); s.First(PrScriptBuilder.View, Walk());
        Reads(s, "Call Msg Call FinishPuppet Exit", "0,3,1 1,0,0", "a block put first: who walks at the end is waited for all the same");
        s.Clear();
        for (int e = 1; e <= 33; e++) s.Puppet(e, Walk(), false);
        Is(Read(s).Main.Split(' ').Count(o => o == "FinishPuppet") == 2, "33 people: a track is free again before the 33rd takes it");
    }
}
