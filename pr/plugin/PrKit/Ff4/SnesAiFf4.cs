#if PRKIT_PORTS   // the SNES port hosts' parts (FF IV-VI builds: PrKit.props)
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using PrKit.Ai;

namespace PrKit.Ff4
{
    // FF IV's SNES monster AI as a SnesAiPort dialect (battle/ai.asm, ai_cond.asm, retal.asm in the FF IV disassembly;
    // tools/ff4_ai.py writes the data). Per monster: a script of (condition script, action script) pairs; a turn takes the
    // first pair whose conditions hold (condition script 0: always) and plays its action script one chunk per turn
    // (a chunk ends at FE; FF ends the script and it starts over; changing pairs restarts the new one). A chunk's first
    // command is the act (attacks < C0 are C2 "magic" with the attack id, the last attack byte naming it); E8-EF change
    // stats, F4-F7 the battle's four shared variables, F9 the target, F1/F2 show a battle line. Counters: the counter
    // script's first passing pair, its whole action script at once, after every hit. Every hit a monster takes goes on
    // its retaliation record (attacker, command, element), which main and counter conditions read all battle.
    // Simplified (logged in the trace, docs/one-button-porting.md): stat changes (E8-EF), graphics (F0), songs (F3) are
    // not applied; an FD..FC chain plays its segments on the monster's next turns; default targets are the PR's own
    // pick for the ability (the SNES's: a random character, or by the attack's target type).
    public sealed class SnesAiFf4 : ISnesAiDialect
    {
        public static void Register() => SnesAiPort.Register("ff4", () => new SnesAiFf4());

        byte[][] scripts, condScripts, conds, actions, actionsMoon;
        int[] condHp;
        readonly Dictionary<int, (int Snes, int Main, int Counter)> monsters = new Dictionary<int, (int, int, int)>();
        readonly Dictionary<int, int> abilities = new Dictionary<int, int>();   // SNES attack -> PR ability
        readonly Dictionary<int, int> commands = new Dictionary<int, int>();    // SNES command byte -> PR ability
        readonly Dictionary<int, string> lines = new Dictionary<int, string>(); // battle dialog -> message key
        readonly Dictionary<int, int> charIds = new Dictionary<int, int>();     // PR character status -> SNES character id
        readonly HashSet<int> runs = new HashSet<int>(), moonMaps = new HashSet<int>();
        readonly int[][] status = new int[4][];                                  // status byte, bit -> PR condition (-1)
        int nothing = 226, fight = 1;
        public Func<int, int> ElementOf = _ => 0;                                // PR ability -> SNES element bits

        public string Game => "ff4";

        static byte[] Hex(string h)
        {
            var b = new byte[h.Length / 2];
            for (int i = 0; i < b.Length; i++) b[i] = Convert.ToByte(h.Substring(2 * i, 2), 16);
            return b;
        }

        static byte[][] Rows(JsonElement d, string k) =>
            d.TryGetProperty(k, out var a) ? a.EnumerateArray().Select(x => Hex(x.GetString() ?? "")).ToArray() : Array.Empty<byte[]>();

        static int Condition(string name) =>
            Enum.TryParse<Last.Defaine.ConditionType>(name, true, out var c) ? (int)c : -1;

        public void Load(JsonElement d)
        {
            scripts = Rows(d, "scripts"); condScripts = Rows(d, "cond_scripts"); conds = Rows(d, "conds");
            actions = Rows(d, "actions"); actionsMoon = Rows(d, "actions_moon");
            condHp = d.GetProperty("cond_hp").EnumerateArray().Select(x => x.GetInt32()).ToArray();
            foreach (var p in d.GetProperty("monsters").EnumerateObject())
                monsters[int.Parse(p.Name)] = (p.Value[0].GetInt32(), p.Value[1].GetInt32(), p.Value[2].GetInt32());
            foreach (var p in d.GetProperty("abilities").EnumerateObject()) abilities[int.Parse(p.Name)] = p.Value.GetInt32();
            if (d.TryGetProperty("commands", out var cm)) foreach (var p in cm.EnumerateObject()) commands[int.Parse(p.Name)] = p.Value.GetInt32();
            foreach (var p in d.GetProperty("lines").EnumerateObject()) lines[int.Parse(p.Name)] = p.Value.GetString();
            if (d.TryGetProperty("characters", out var ch)) foreach (var p in ch.EnumerateObject()) charIds[int.Parse(p.Name)] = p.Value.GetInt32();
            foreach (var x in d.GetProperty("run").EnumerateArray()) runs.Add(x.GetInt32());
            if (d.TryGetProperty("moon_maps", out var mm)) foreach (var x in mm.EnumerateArray()) moonMaps.Add(x.GetInt32());
            nothing = d.TryGetProperty("nothing", out var n) ? n.GetInt32() : nothing;
            fight = d.TryGetProperty("fight", out var f) ? f.GetInt32() : fight;
            for (int k = 0; k < 4; k++) status[k] = Enumerable.Repeat(-1, 8).ToArray();
            if (d.TryGetProperty("status", out var st))
                foreach (var p in st.EnumerateObject())   // "byte.bit": condition name
                {
                    var parts = p.Name.Split('.');
                    if (parts.Length == 2 && int.TryParse(parts[0], out int sb) && int.TryParse(parts[1], out int bit) && sb >= 0 && sb < 4 && bit >= 0 && bit < 8)
                        status[sb][bit] = Condition(p.Value.GetString());
                }
            ElementOf = ability =>
            {
                try
                {
                    int attr = PrKit.Master.Get<Last.Data.Master.Ability>(ability)?.AttributeId ?? 0;
                    return attr switch { 1 => 0x01, 2 => 0x02, 3 => 0x04, 8 => 0x08, 5 => 0x10, 4 => 0x20, _ => 0 };
                }
                catch { return 0; }
            };
        }

        public bool Runs(int prMonster) => runs.Contains(prMonster);

        // ---- per battle ----------------------------------------------------------------------------------------
        sealed class Mon
        {
            public int Pair = -1, Ptr, ChainRest = -1;
            public readonly List<(SnesAiUnit Attacker, int Command, int Element)> Retal = new List<(SnesAiUnit, int, int)>();
            public bool Damaged;
        }

        sealed class State
        {
            public readonly byte[] Vars = new byte[4];
            public readonly Dictionary<SnesAiUnit, Mon> Mons = new Dictionary<SnesAiUnit, Mon>();
            public bool Moon;
        }

        State S(SnesAiBattle b) => b.Get<State>("ff4");
        Mon M(SnesAiBattle b, SnesAiUnit u)
        {
            var s = S(b);
            if (!s.Mons.TryGetValue(u, out var m)) s.Mons[u] = m = new Mon();
            return m;
        }

        public void Start(SnesAiBattle b)
        {
            S(b).Moon = moonMaps.Contains(b.PrMap);
        }

        int SnesId(SnesAiUnit u) => monsters.TryGetValue(u.PrId, out var m) ? m.Snes : -1;
        int CharId(SnesAiUnit u) => charIds.TryGetValue(u.PrId, out var c) ? c : -1;

        bool Status(SnesAiUnit u, int b, int mask)
        {
            for (int bit = 0; bit < 8; bit++)
            {
                if ((mask & (1 << bit)) == 0) continue;
                int c = status[b][bit];
                if (b == 3 && bit == 0 && u.Alive && u.Hp * 8 <= u.MaxHp) return true;   // Critical: low HP
                if (b == 0 && bit == 7 && !u.Alive) return true;                          // Swoon
                if (c >= 0 && u.Has(c)) return true;
            }
            return false;
        }

        bool Valid(SnesAiUnit u) => u != null && u.Present && u.Alive && !Status(u, 0, 0xC0) && !Status(u, 2, 0x82) && !Status(u, 3, 0x80);

        List<SnesAiUnit> Chars(SnesAiBattle b) => b.PartyUnits.Where(Valid).OrderBy(u => u.Slot).ToList();
        List<SnesAiUnit> Mons(SnesAiBattle b) => b.Monsters.Where(Valid).OrderBy(u => u.Slot).ToList();

        // the battle's monster groups: each SNES monster type in the order it first appears
        int Group(SnesAiBattle b, SnesAiUnit u)
        {
            var ids = b.Monsters.OrderBy(x => x.Slot).Select(x => x.PrId).Distinct().ToList();
            return ids.IndexOf(u.PrId);
        }

        int LivingOfGroup(SnesAiBattle b, int g) => b.Monsters.Count(x => x.Alive && Group(b, x) == g);
        int Living(SnesAiBattle b) => b.Monsters.Count(x => x.Alive);

        // GetAICondTarget
        List<SnesAiUnit> CondTargets(SnesAiBattle b, SnesAiUnit self, int code)
        {
            int c = code & 0x7F;
            if (c <= 0x15)
            {
                if ((code & 0x80) != 0) return new List<SnesAiUnit>();
                var x = Chars(b).FirstOrDefault(u => CharId(u) == code);
                return x == null ? new List<SnesAiUnit>() : new List<SnesAiUnit> { x };
            }
            switch (c)
            {
                case 0x16: return b.Monsters.Where(u => u.Alive && Group(b, u) == Group(b, self)).ToList();
                case 0x17: return new List<SnesAiUnit> { self };
                case 0x18: case 0x19: case 0x2E: return Chars(b);
                case 0x1A: case 0x25: return Mons(b).Where(u => Group(b, u) == 0).ToList();
                case 0x1B: case 0x26: return Mons(b).Where(u => Group(b, u) == 1).ToList();
                case 0x1C: case 0x27: return Mons(b).Where(u => Group(b, u) == 2).ToList();
                case 0x1D: return Chars(b).Concat(Mons(b)).ToList();
                case 0x1E: return Chars(b).Concat(Mons(b)).Where(u => u != self).ToList();
                case 0x1F: case 0x24: case 0x2F: return Mons(b);
                case 0x20: case 0x23: return Mons(b).Where(u => u != self).ToList();
                case 0x21: case 0x28: return Chars(b).Where(u => !u.BackRow).ToList();
                case 0x22: case 0x29: return Chars(b).Where(u => u.BackRow).ToList();
                default: return new List<SnesAiUnit>();
            }
        }

        bool Check(SnesAiBattle b, SnesAiUnit self, byte[] r, List<string> why)
        {
            int t = r[0], tgt = r[1], b2 = r[2], b3 = r[3];
            bool all = (tgt & 0x80) != 0;
            bool Set(Func<SnesAiUnit, bool> match)
            {
                var set = CondTargets(b, self, tgt);
                if (set.Count == 0) return false;
                return all ? set.All(match) : set.Any(match);
            }
            var me = M(b, self);
            bool ok;
            switch (t)
            {
                case 0: ok = b2 < 4 && Set(u => Status(u, b2, b3)); break;
                case 1:
                    {
                        int thr = b3 < condHp.Length ? condHp[b3] : 0;
                        ok = Set(u => thr == 0xFFFF ? u.Hp != u.MaxHp : u.Hp <= thr);
                        break;
                    }
                case 2: ok = b2 < 4 && S(b).Vars[b2] == b3; break;
                case 3:
                    {
                        var set = CondTargets(b, self, tgt);
                        ok = b2 == 0 ? set.Count > 0 : b2 == 1 ? set.Count == 0 : set.Count > 0 && Chars(b).Count == 1;
                        break;
                    }
                case 4:
                    {
                        var of = b.Monsters.Where(u => u.Alive && SnesId(u) == b3).ToList();
                        int rr = of.Count == 0 ? 1 : of.Count == Living(b) ? 2 : 0;
                        ok = b2 == rr;
                        break;
                    }
                case 5: ok = b.Party - 1 == (b2 << 8 | b3); break;
                case 6: ok = LivingOfGroup(b, Group(b, self)) == Living(b); break;
                case 7:
                    {
                        if (me.Retal.Count == 0) { ok = false; break; }
                        var e = me.Retal[me.Retal.Count - 1];
                        var set = CondTargets(b, self, tgt);
                        ok = e.Attacker != null && set.Contains(e.Attacker) && e.Command == b2 && (b3 == 0 || (e.Element & b3) != 0);
                        break;
                    }
                case 8:
                    {
                        int first = me.Retal.FindIndex(e => e.Command == b2);
                        ok = first >= 0 && (b3 == 0 || me.Retal.Skip(first).Any(e => (e.Element & b3) != 0));
                        break;
                    }
                case 9: ok = false; break;
                case 10: ok = me.Damaged; break;
                case 11: ok = Living(b) == 1; break;
                default: ok = false; break;
            }
            why.Add($"c{t}:{tgt:X2},{b2:X2},{b3:X2}={(ok ? 1 : 0)}");
            return ok;
        }

        // the first pair of a script whose conditions all hold (main: condition script 0 always holds)
        int Choose(SnesAiBattle b, SnesAiUnit self, int script, bool main, List<string> why)
        {
            var s = script < scripts.Length ? scripts[script] : Array.Empty<byte>();
            for (int k = 0; 2 * k + 1 < s.Length && s[2 * k] != 0xFF; k++)
            {
                int cs = s[2 * k];
                if (main && cs == 0) return k;
                var list = cs < condScripts.Length ? condScripts[cs] : Array.Empty<byte>();
                bool pass = true;
                int n = 0;
                for (; n < 4 && n < list.Length && list[n] != 0xFF; n++)
                {
                    int id = list[n];
                    if (id >= conds.Length || !Check(b, self, conds[id], why)) { pass = false; break; }
                }
                if (pass && n > 0) return k;
            }
            return -1;
        }

        int ActionOf(int script, int pair) => scripts[script][2 * pair + 1];

        byte[] Action(SnesAiBattle b, int id)
        {
            var t = S(b).Moon ? actionsMoon : actions;
            return id < t.Length ? t[id] : new byte[] { 0xFF };
        }

        int Ability(int attack)
        {
            if (attack >= 0x31 && attack < 0x5F) attack -= 0x30;   // the all-target forms of spells 1-0x2E
            return abilities.TryGetValue(attack, out int a) ? a : -1;
        }

        // F9: GetAITarget (null: the turn is skipped)
        List<SnesAiUnit> AiTarget(SnesAiBattle b, SnesAiUnit self, int p)
        {
            var chars = Chars(b);
            var mons = Mons(b);
            SnesAiUnit Pick(List<SnesAiUnit> l) => l.Count == 0 ? null : l[b.Rng.Next(l.Count)];
            List<SnesAiUnit> One(SnesAiUnit u) => u == null ? null : new List<SnesAiUnit> { u };
            List<SnesAiUnit> NonEmpty(List<SnesAiUnit> l) => l.Count == 0 ? null : l;
            if (p == 0) return null;
            if (p <= 0x15) return One(chars.FirstOrDefault(u => CharId(u) == p));
            switch (p)
            {
                case 0x16: return One(self);
                case 0x17: return mons;
                case 0x18: return Living(b) <= 1 ? null : NonEmpty(mons.Where(u => u != self).ToList());
                case 0x19: case 0x1A: case 0x1B: return NonEmpty(b.Monsters.Where(u => u.Alive && Group(b, u) == p - 0x19).ToList());
                case 0x1C: return NonEmpty(chars.Where(u => !u.BackRow).ToList());
                case 0x1D: return NonEmpty(chars.Where(u => u.BackRow).ToList());
                case 0x1E: return One(mons.FirstOrDefault(u => Status(u, 1, 0x20)));
                case 0x1F: return One(mons.FirstOrDefault(u => Status(u, 1, 0x10)));
                case 0x20: return One(mons.FirstOrDefault(u => Status(u, 1, 0x08)));
                case 0x21: return One(mons.FirstOrDefault(u => Status(u, 3, 0x01)));
                case 0x22: return One(Pick(chars.Concat(mons).ToList()));
                case 0x23: return One(Pick(chars.Concat(mons).Where(u => u != self).ToList()));
                case 0x24: return One(Pick(mons));
                case 0x25: return Living(b) <= 1 ? null : One(Pick(mons.Where(u => u != self).ToList()));
                case 0x26: return One(Pick(chars.Where(u => !u.BackRow).ToList()));
                case 0x27: return One(Pick(chars.Where(u => u.BackRow).ToList()));
                case 0x28: return chars;
                case 0x29: return NonEmpty(b.Monsters.Where(u => u.Present && !u.Alive).ToList());
                default: return null;
            }
        }

        // a chunk of action bytes -> the plan (ops applied now, as the SNES does at choose time)
        void Play(SnesAiBattle b, SnesAiUnit self, byte[] chunk, SnesAiPlan plan, List<string> why, bool counter)
        {
            int cmd = -1, attack = -1;
            List<SnesAiUnit> target = null;
            bool skipped = false;
            for (int i = 0; i < chunk.Length; i++)
            {
                int x = chunk[i];
                if (x == 0xFF || (!counter && x == 0xFE)) break;
                if (x < 0xC0) { attack = x; if (cmd < 0 || counter) cmd = 0xC2; continue; }
                if (x < 0xE8) { if (cmd < 0 || counter) cmd = x; continue; }
                if (x >= 0xFA) continue;   // FA, FB-FD (chain marks), FE in a counter
                int p = i + 1 < chunk.Length ? chunk[i + 1] : 0;
                i++;
                if (x >= 0xF4 && x <= 0xF7)
                {
                    var v = S(b).Vars;
                    int k = x - 0xF4, val = p & 0x3F;
                    v[k] = (byte)((p & 0xC0) == 0 ? v[k] + val : (p & 0xC0) == 0x40 ? v[k] - val : val);
                    why.Add($"var{k + 1}={v[k]}");
                }
                else if (x == 0xF9)
                {
                    target = AiTarget(b, self, p);
                    if (target == null) { skipped = true; why.Add($"target {p:X2}: none, turn skipped"); break; }
                }
                else if (x == 0xF1 || x == 0xF2)
                {
                    if (lines.TryGetValue(p, out var key) && !string.IsNullOrEmpty(key)) plan.Lines.Add(key);
                }
                else why.Add($"{x:X2} {p:X2} not applied");   // stats, graphics, song
            }
            if (skipped || cmd < 0 || cmd == 0xE1) { plan.Acts.Add(new SnesAiAct { Ability = nothing }); return; }
            int ability;
            if (cmd == 0xC2) ability = Ability(attack);
            else if (cmd == 0xC0) ability = fight;
            else ability = commands.TryGetValue(cmd, out int a) ? a : fight;
            if (ability < 0) { why.Add($"attack {attack:X2}: no PR ability"); ability = fight; }
            plan.Acts.Add(new SnesAiAct { Ability = ability, Targets = target });
            why.Add(cmd == 0xC2 ? $"attack {attack:X2} -> {ability}" : $"command {cmd:X2} -> {ability}");
        }

        public SnesAiPlan Turn(SnesAiBattle b, SnesAiUnit self)
        {
            if (!monsters.TryGetValue(self.PrId, out var mon) || !runs.Contains(self.PrId)) return null;
            var plan = new SnesAiPlan();
            var why = new List<string>();
            var me = M(b, self);
            if (Status(self, 1, 0x04))   // Berserk: Fight a random character
            {
                plan.Acts.Add(new SnesAiAct { Ability = fight });
                plan.Trace = "berserk";
                return plan;
            }
            int script = mon.Main;
            byte[] act;
            if (me.ChainRest >= 0 && me.Pair >= 0)   // an FD..FC chain's next segment
            {
                act = Action(b, ActionOf(script, me.Pair));
                me.Ptr = me.ChainRest;
                me.ChainRest = -1;
            }
            else
            {
                int k = Choose(b, self, script, true, why);
                if (k < 0) { plan.Trace = "no pair: " + string.Join(" ", why); plan.Acts.Add(new SnesAiAct { Ability = nothing }); return plan; }
                if (k != me.Pair) { me.Pair = k; me.Ptr = 0; why.Add($"pair {k}"); }
                act = Action(b, ActionOf(script, k));
            }
            if (me.Ptr >= act.Length || act[me.Ptr] == 0xFF)   // the script's end: a "nothing" turn, then it starts over
            {
                me.Ptr = 0;
                plan.Acts.Add(new SnesAiAct { Ability = nothing });
                plan.Trace = $"monster {mon.Snes} script {script} pair {me.Pair}: end, starts over";
                return plan;
            }
            int start = me.Ptr, end = start;
            while (end < act.Length && act[end] != 0xFE && act[end] != 0xFF && act[end] != 0xFB && act[end] != 0xFC)
                end += act[end] >= 0xE8 && act[end] <= 0xF9 ? 2 : 1;
            int stop = Math.Min(end, act.Length - 1);
            var chunk = act.Skip(start).Take(stop - start).ToArray();
            int mark = stop < act.Length ? act[stop] : 0xFF;
            if (mark == 0xFE) me.Ptr = stop + 1;
            else if (mark == 0xFF) me.Ptr = 0;
            else { me.ChainRest = stop + 1; me.Ptr = stop + 1; }   // FB/FC: the chain goes on next turn
            Play(b, self, chunk, plan, why, false);
            plan.Trace = $"monster {mon.Snes} script {script} pair {me.Pair} @{start}: {BitConverter.ToString(chunk)} | {string.Join(" ", why)}";
            return plan;
        }

        public SnesAiPlan Counter(SnesAiBattle b, SnesAiUnit self, SnesAiHit hit)
        {
            if (!monsters.TryGetValue(self.PrId, out var mon) || !runs.Contains(self.PrId)) return null;
            var me = M(b, self);
            // the hit goes on the record first (counters see "this attack")
            int command = hit.Ability == fight || hit.Ability <= 0 ? 0xC0 : 0xC2;
            me.Retal.Add((hit.Attacker, command, hit.Ability > 0 ? ElementOf(hit.Ability) : 0));
            if (me.Retal.Count > 4) me.Retal.RemoveAt(0);
            me.Damaged = hit.Damaged;
            if (mon.Counter == 0 || Status(self, 0, 0xC0) || Status(self, 1, 0x3C) || Status(self, 2, 0x40)) return null;
            var why = new List<string>();
            int k = Choose(b, self, mon.Counter, false, why);
            if (k < 0) return null;
            var plan = new SnesAiPlan();
            var act = Action(b, ActionOf(mon.Counter, k));
            Play(b, self, act, plan, why, true);
            plan.Trace = $"monster {mon.Snes} counter {mon.Counter} pair {k}: {BitConverter.ToString(act)} | {string.Join(" ", why)}";
            return plan;
        }
    }
}
#endif
